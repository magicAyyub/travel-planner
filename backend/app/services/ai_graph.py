import json
import uuid
import logging
from datetime import datetime
from typing import List, Dict, Any, TypedDict, Optional
from sqlmodel import Session, select

from langchain_openai import ChatOpenAI
from langgraph.graph import StateGraph, START, END

from app.core.config import settings
from app.models import TripRequest
from app.services.ai_tools import retrieve_candidates_tool, save_itinerary_to_db_tool
from app.services.trace_service import trace_service

logger = logging.getLogger("app.services.ai_graph")


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

class PlanState(TypedDict):
    trip_request_id: uuid.UUID
    city: str
    duration: int
    budget: float
    currency: str
    travelers: int
    interests: List[str]
    city_description: str
    candidates: List[Dict[str, Any]]
    itinerary: Dict[str, Any]
    error: Optional[str]           # None = tout va bien, str = message d'erreur
    trace_id: uuid.UUID
    steps: List[Dict[str, Any]]


# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------

async def fetch_request_node(state: PlanState) -> Dict[str, Any]:
    start_time = datetime.now()
    from app.db.database import engine

    with Session(engine) as db:
        trip_req = db.exec(
            select(TripRequest).where(TripRequest.id == state["trip_request_id"])
        ).first()

        if not trip_req:
            return _error(state, "fetch_request", start_time,
                          f"TripRequest {state['trip_request_id']} introuvable en base.")

        city = (trip_req.constraints or {}).get("destination")
        if not city or not city.strip():
            return _error(state, "fetch_request", start_time,
                          "Aucune destination trouvée dans les contraintes du voyage.")

        duration = (trip_req.return_date - trip_req.departure_date).days + 1
        if duration <= 0:
            return _error(state, "fetch_request", start_time,
                          "La date de retour est antérieure ou égale à la date de départ.")

    duration_seconds = (datetime.now() - start_time).total_seconds()
    trace_service.add_step("fetch_request", "success", duration_seconds,
                           city=city, duration_days=duration)

    return {
        "city": city,
        "duration": duration,
        "budget": trip_req.budget,
        "currency": trip_req.currency,
        "travelers": trip_req.travelers,
        "interests": trip_req.interests or [],
        "error": None,
        "steps": state["steps"] + [{
            "node": "fetch_request",
            "status": "success",
            "started_at": start_time.isoformat(),
            "duration_seconds": duration_seconds,
        }],
    }


async def retrieve_node(state: PlanState) -> Dict[str, Any]:
    start_time = datetime.now()

    result = await retrieve_candidates_tool.ainvoke({
        "city": state["city"],
        "interests": state["interests"],
        "budget": state["budget"],
        "opentripmap_key": getattr(settings, "OPENTRIPMAP_KEY", "") or "",
    })

    candidates = result.get("candidates", [])
    city_description = result.get("city_description", "")

    # Seuil minimum : 3 activités par jour
    min_required = state["duration"] * 3
    if len(candidates) < min_required:
        msg = (
            f"Pas assez de lieux trouvés pour {state['city']} : "
            f"{len(candidates)} candidats pour {state['duration']} jours "
            f"(minimum requis : {min_required}). "
            f"OSM ne couvre peut-être pas suffisamment cette ville."
        )
        return _error(state, "retrieve", start_time, msg,
                      candidates_found=len(candidates), min_required=min_required)

    duration_seconds = (datetime.now() - start_time).total_seconds()
    trace_service.add_step("retrieve", "success", duration_seconds,
                           candidates_count=len(candidates),
                           cache_hit=result.get("cache_hit", False))

    return {
        "candidates": candidates,
        "city_description": city_description,
        "error": None,
        "steps": state["steps"] + [{
            "node": "retrieve",
            "status": "success",
            "candidates_count": len(candidates),
            "started_at": start_time.isoformat(),
            "duration_seconds": duration_seconds,
        }],
    }


async def compile_itinerary_node(state: PlanState) -> Dict[str, Any]:
    start_time = datetime.now()

    if not settings.GROQ_KEY or settings.GROQ_KEY == "YOUR_GROQ_KEY":
        return _error(state, "compile_itinerary", start_time,
                      "GROQ_KEY non configurée — impossible de générer l'itinéraire.")

    llm = ChatOpenAI(
        openai_api_base="https://api.groq.com/openai/v1",
        openai_api_key=settings.GROQ_KEY,
        model_name=settings.GROQ_MODEL,
        temperature=0.7,
    )

    city_context = (
        f"\nÀ propos de {state['city']} : {state['city_description']}\n"
        if state["city_description"] else ""
    )

    system_prompt = (
        f"Tu es un ami local passionné de voyages qui connaît {state['city']} comme sa poche. "
        f"Tu ne fais pas du tourisme de masse : tu cherches les vraies expériences, "
        f"les pépites cachées, les endroits que les guides oublient.\n"
        f"{city_context}\n"
        f"Le voyageur part {state['duration']} jours à {state['city']} "
        f"avec un budget de {state['budget']} {state['currency']} "
        f"pour {state['travelers']} personne(s). "
        f"Ses centres d'intérêt : {', '.join(state['interests'])}.\n\n"
        "Ta mission :\n"
        "- Propose 3 à 5 activités par jour, variées et complémentaires.\n"
        "- Mélange les incontournables ET des pépites locales moins connues.\n"
        "- Respecte ABSOLUMENT les intérêts : si le voyageur aime la plage, "
        "  il DOIT y avoir des plages. Si culture, des musées/sites historiques.\n"
        "- Pour chaque activité, écris un 'tip' court et concret (pas générique) "
        "  et un 'why' enthousiaste qui explique pourquoi c'est parfait pour CE voyageur.\n"
        "- Marque 'gem: true' pour les vraies pépites locales peu touristiques.\n"
        "- Pas d'horaires : le voyageur organise sa journée comme il veut.\n"
        "- Réponds UNIQUEMENT avec du JSON brut, sans backticks, sans explication.\n\n"
        "Format JSON attendu (respecte-le à la lettre) :\n"
        "{\n"
        '  "days": [\n'
        "    {\n"
        '      "day": 1,\n'
        '      "theme": "Une phrase courte qui donne envie",\n'
        '      "activities": [\n'
        "        {\n"
        '          "name": "Nom exact du lieu tel qu\'il apparaît dans la liste",\n'
        '          "category": "catégorie",\n'
        '          "tip": "conseil pratique et spécifique",\n'
        '          "why": "pourquoi ce lieu est parfait pour ce voyageur",\n'
        '          "gem": false\n'
        "        }\n"
        "      ]\n"
        "    }\n"
        "  ]\n"
        "}"
    )

    candidates_text = "\n".join(
        f"- {c['name']} | {c['category']}"
        + (f" | {c['description'][:200]}" if c.get("description") else "")
        for c in state["candidates"]
    )
    user_prompt = (
        f"Voici les lieux disponibles à {state['city']} :\n{candidates_text}\n\n"
        f"Construis un programme de {state['duration']} jours. "
        f"Sois enthousiaste et précis, pas générique."
    )

    try:
        response = await llm.ainvoke([
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ])
        raw = response.content.strip()

        if not raw:
            return _error(state, "compile_itinerary", start_time,
                          f"Le LLM ({settings.GROQ_MODEL}) a retourné une réponse vide.")

        # Certains modèles enrobent le JSON dans des backticks malgré l'instruction
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
            raw = raw.strip()

        itinerary = json.loads(raw)

        # Validation : tous les jours doivent avoir au moins 1 activité
        days = itinerary.get("days", [])
        if len(days) != state["duration"]:
            return _error(state, "compile_itinerary", start_time,
                          f"Le LLM a généré {len(days)} jours au lieu de {state['duration']}.")

        empty_days = [d["day"] for d in days if not d.get("activities")]
        if empty_days:
            return _error(state, "compile_itinerary", start_time,
                          f"Le LLM a laissé des jours vides : {empty_days}. "
                          f"Candidates insuffisants ou prompt rejeté.")

    except json.JSONDecodeError as e:
        return _error(state, "compile_itinerary", start_time,
                      f"Le LLM a retourné du JSON invalide : {e}. Réponse reçue : {raw[:200]}")
    except Exception as e:
        return _error(state, "compile_itinerary", start_time,
                      f"Erreur LLM inattendue : {type(e).__name__}: {e}")

    duration_seconds = (datetime.now() - start_time).total_seconds()
    trace_service.add_step("compile_itinerary", "success", duration_seconds,
                           days_generated=len(days))

    return {
        "itinerary": itinerary,
        "error": None,
        "steps": state["steps"] + [{
            "node": "compile_itinerary",
            "status": "success",
            "days_generated": len(days),
            "started_at": start_time.isoformat(),
            "duration_seconds": duration_seconds,
        }],
    }


async def save_to_db_node(state: PlanState) -> Dict[str, Any]:
    start_time = datetime.now()

    saved_days = save_itinerary_to_db_tool.invoke({
        "trip_request_id": state["trip_request_id"],
        "itinerary_data": state["itinerary"],
        "candidates": state["candidates"],
        "currency": state["currency"],
    })

    duration_seconds = (datetime.now() - start_time).total_seconds()
    trace_service.add_step("save_to_db", "success", duration_seconds)

    trace = trace_service.get_current_trace()
    result = {
        "trip_request_id": str(state["trip_request_id"]),
        "destination": state["city"],
        "duration_days": state["duration"],
        "interests": state["interests"],
        "days": saved_days,
    }
    if trace is not None:
        trace["itinerary"] = result

    return {
        "itinerary": result,
        "error": None,
        "steps": state["steps"] + [{
            "node": "save_to_db",
            "status": "success",
            "started_at": start_time.isoformat(),
            "duration_seconds": duration_seconds,
        }],
    }


async def failure_node(state: PlanState) -> Dict[str, Any]:
    """Node terminal en cas d'erreur — enregistre la trace et remonte l'erreur."""
    trace_service.add_step("failure", "failed", 0, error=state.get("error"))
    trace_service.save_trace()

    trace = trace_service.get_current_trace()
    if trace is not None:
        trace["error"] = state.get("error")

    logger.error(f"Pipeline échoué : {state.get('error')}")
    return {}


# ---------------------------------------------------------------------------
# Edges conditionnels
# ---------------------------------------------------------------------------

def route_after_fetch(state: PlanState) -> str:
    return "failure" if state.get("error") else "retrieve"

def route_after_retrieve(state: PlanState) -> str:
    return "failure" if state.get("error") else "compile_itinerary"

def route_after_compile(state: PlanState) -> str:
    return "failure" if state.get("error") else "save_to_db"


# ---------------------------------------------------------------------------
# Helper erreur
# ---------------------------------------------------------------------------

def _error(
    state: PlanState,
    node_name: str,
    start_time: datetime,
    message: str,
    **metadata
) -> Dict[str, Any]:
    duration_seconds = (datetime.now() - start_time).total_seconds()
    trace_service.add_step(node_name, "failed", duration_seconds,
                           error=message, **metadata)
    logger.error(f"[{node_name}] {message}")
    return {
        "error": message,
        "steps": state["steps"] + [{
            "node": node_name,
            "status": "failed",
            "error": message,
            "started_at": start_time.isoformat(),
            "duration_seconds": duration_seconds,
            **metadata,
        }],
    }


# ---------------------------------------------------------------------------
# Graph
# ---------------------------------------------------------------------------

builder = StateGraph(PlanState)
builder.add_node("fetch_request", fetch_request_node)
builder.add_node("retrieve", retrieve_node)
builder.add_node("compile_itinerary", compile_itinerary_node)
builder.add_node("save_to_db", save_to_db_node)
builder.add_node("failure", failure_node)

builder.add_edge(START, "fetch_request")
builder.add_conditional_edges("fetch_request", route_after_fetch,
                              {"retrieve": "retrieve", "failure": "failure"})
builder.add_conditional_edges("retrieve", route_after_retrieve,
                              {"compile_itinerary": "compile_itinerary", "failure": "failure"})
builder.add_conditional_edges("compile_itinerary", route_after_compile,
                              {"save_to_db": "save_to_db", "failure": "failure"})
builder.add_edge("save_to_db", END)
builder.add_edge("failure", END)

compiled_graph = builder.compile()


# ---------------------------------------------------------------------------
# Service wrapper
# ---------------------------------------------------------------------------

class TripPlannerGraph:
    async def generate_itinerary(
        self, trip_request_id: uuid.UUID, db: Session
    ) -> Dict[str, Any]:
        trace_id = uuid.uuid4()
        token = trace_service.start_trace(trip_request_id, trace_id)

        try:
            initial_state: PlanState = {
                "trip_request_id": trip_request_id,
                "city": "",
                "duration": 0,
                "budget": 0.0,
                "currency": "EUR",
                "travelers": 1,
                "interests": [],
                "city_description": "",
                "candidates": [],
                "itinerary": {},
                "error": None,
                "trace_id": trace_id,
                "steps": [],
            }

            final_state = await compiled_graph.ainvoke(initial_state)
            trace_service.save_trace()

            # Si erreur dans le pipeline → HTTP 422 avec le message
            if final_state.get("error"):
                from fastapi import HTTPException
                raise HTTPException(
                    status_code=422,
                    detail={
                        "error": final_state["error"],
                        "trace_id": str(trace_id),
                        "steps": final_state.get("steps", []),
                    }
                )

            response = dict(final_state["itinerary"])
            response["trace_id"] = str(trace_id)
            return response

        finally:
            trace_service.end_trace(token)


planner_graph = TripPlannerGraph()