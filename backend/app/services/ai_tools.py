import logging
import uuid
import requests
from typing import List, Dict, Any, Tuple, Optional
from sqlmodel import Session, delete
from langchain_core.tools import tool

from app.models import Recommendation, Itinerary

logger = logging.getLogger("app.services.ai_tools")

# ---------------------------------------------------------------------------
# Tags OSM : on fait plusieurs passes pour avoir suffisamment de lieux
# On sépare les tags par "bucket" pour pouvoir faire des requêtes indépendantes
# ---------------------------------------------------------------------------

# Toujours récupéré quelle que soit la destination
BASE_BUCKETS = [
    # Tourisme généraliste
    '[~"tourism"~"attraction|museum|viewpoint|artwork|gallery|zoo|aquarium|theme_park|heritage"]',
    # Lieux historiques
    '["historic"]',
    # Parcs et espaces verts
    '[~"leisure"~"park|nature_reserve|garden|beach_resort|marina"]',
    # Plages
    '["natural"="beach"]',
]

# Buckets supplémentaires selon les intérêts
INTEREST_BUCKETS: Dict[str, List[str]] = {
    "culture":     ['[~"tourism"~"museum|gallery|artwork|heritage"]', '["amenity"="arts_centre"]'],
    "histoire":    ['["historic"]', '["tourism"="museum"]'],
    "nature":      ['[~"leisure"~"park|nature_reserve|garden"]', '["natural"~"wood|water|beach"]'],
    "gastronomie": ['[~"amenity"~"restaurant|cafe|bar|marketplace|food_court"]'],
    "sport":       ['[~"leisure"~"sports_centre|stadium|swimming_pool|fitness_centre|golf_course"]'],
    "shopping":    ['[~"shop"~"mall|market|department_store|boutique|craft"]'],
    "religion":    ['["amenity"="place_of_worship"]'],
    "plage":       ['["natural"="beach"]', '["leisure"="beach_resort"]', '["tourism"="camp_site"]'],
    "nightlife":   ['[~"amenity"~"bar|nightclub|pub|jazz_pub"]'],
    "art":         ['[~"tourism"~"gallery|artwork|museum"]', '["amenity"="arts_centre"]'],
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _geocode_city(city: str) -> Optional[Tuple[float, float]]:
    """Géocode une ville via Nominatim (gratuit, sans clé)."""
    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": city, "format": "json", "limit": 1},
            headers={"User-Agent": "TravelPlannerApp/1.0 (educational project)"},
            timeout=10,
        ).json()
        if resp:
            return float(resp[0]["lat"]), float(resp[0]["lon"])
    except Exception as e:
        logger.error(f"Nominatim error for '{city}': {e}")
    return None


def _parse_osm_elements(elements: List[Dict]) -> List[Dict[str, Any]]:
    """Transforme les éléments OSM bruts en candidats structurés."""
    results = []
    for el in elements:
        tags = el.get("tags", {})
        name = tags.get("name:fr") or tags.get("name:en") or tags.get("name")
        if not name:
            continue

        lat = el.get("lat") or el.get("center", {}).get("lat")
        lon = el.get("lon") or el.get("center", {}).get("lon")

        category = (
            tags.get("tourism")
            or tags.get("amenity")
            or tags.get("leisure")
            or tags.get("historic")
            or tags.get("natural")
            or tags.get("shop")
            or "attraction"
        )

        # Récupère le max d'infos textuelles disponibles dans OSM
        description = (
            tags.get("description")
            or tags.get("description:fr")
            or tags.get("wikipedia")
            or tags.get("note")
            or ""
        )

        results.append({
            "name": name,
            "category": category,
            "description": description[:300],
            "price": 0.0,
            "rating": 4.0,
            "score": None,
            "extra_metadata": {
                "lat": lat,
                "lon": lon,
                "website": tags.get("website") or tags.get("contact:website", ""),
                "opening_hours": tags.get("opening_hours", ""),
                "fee": tags.get("fee", ""),
                "source": "openstreetmap",
            },
        })
    return results


def _run_overpass_query(query: str) -> List[Dict]:
    """Exécute une requête Overpass et retourne les éléments bruts."""
    try:
        resp = requests.post(
            "https://overpass-api.de/api/interpreter",
            data={"data": query},
            headers={"User-Agent": "TravelPlannerApp/1.0 (educational project)"},
            timeout=35,
        )
        resp.raise_for_status()
        return resp.json().get("elements", [])
    except Exception as e:
        logger.warning(f"Overpass query failed: {e}")
        return []


def _fetch_osm_places(city: str, interests: List[str], coords: Optional[Tuple[float, float]] = None) -> List[Dict[str, Any]]:
    """
    Requêtes Overpass via bbox (coordonnées GPS) — plus rapide et fiable
    que area[name=] qui nécessite une lookup area côté serveur.
    """
    import time

    if not coords:
        coords = _geocode_city(city)
    if not coords:
        logger.warning(f"Impossible de géocoder '{city}', OSM ignoré.")
        return []

    lat, lon = coords
    # Bounding box ~15km autour du centre ville
    delta = 0.15
    bbox = f"{lat - delta},{lon - delta},{lat + delta},{lon + delta}"

    all_elements: List[Dict] = []
    seen_ids: set = set()

    def _add_elements(elements: List[Dict]) -> None:
        for el in elements:
            el_id = el.get("id")
            if el_id and el_id not in seen_ids:
                seen_ids.add(el_id)
                all_elements.append(el)

    # Requête 1 : tourisme + culture + nature en bbox
    general_query = f"""
    [out:json][timeout:25];
    (
      node["tourism"]({bbox});
      node["historic"]({bbox});
      node["natural"="beach"]({bbox});
      node["leisure"~"park|nature_reserve|garden|beach_resort|marina"]({bbox});
      node["amenity"="arts_centre"]({bbox});
      way["tourism"]({bbox});
      way["historic"]({bbox});
      way["natural"="beach"]({bbox});
    );
    out center 60;
    """
    _add_elements(_run_overpass_query(general_query))

    # Requête 2 : intérêts spécifiques non couverts ci-dessus
    interest_tags = []
    for interest in interests:
        for tag in INTEREST_BUCKETS.get(interest.lower(), []):
            if "tourism" not in tag and "historic" not in tag and "natural" not in tag:
                interest_tags.append(tag)

    if interest_tags:
        time.sleep(1)
        tag_lines = "\n".join(
            f'  node{tag}({bbox});'
            for tag in list(dict.fromkeys(interest_tags))
        )
        interest_query = f"""
        [out:json][timeout:25];
        (
        {tag_lines}
        );
        out center 40;
        """
        _add_elements(_run_overpass_query(interest_query))

    candidates = _parse_osm_elements(all_elements)
    logger.info(f"OSM: {len(candidates)} lieux pour '{city}' (bbox={bbox})")
    return candidates


def _fetch_opentripmap_places(
    lat: float,
    lon: float,
    interests: List[str],
    api_key: str,
    radius: int = 15000,
    limit: int = 30,
) -> List[Dict[str, Any]]:
    """Récupère des POI via OpenTripMap. Retourne [] si pas de clé."""
    if not api_key or api_key == "YOUR_OPENTRIPMAP_KEY":
        return []

    INTEREST_TO_KINDS = {
        "culture":     "museums,galleries_and_exhibitions,cultural",
        "nature":      "natural,parks,gardens",
        "gastronomie": "foods,restaurants",
        "sport":       "sport,stadiums",
        "shopping":    "markets,malls",
        "religion":    "religion",
        "histoire":    "historic,archaeology,fortifications",
        "plage":       "beaches",
        "nightlife":   "bars_and_restaurants,clubs",
        "art":         "museums,galleries_and_exhibitions",
    }
    kinds_set = set()
    for i in interests:
        k = INTEREST_TO_KINDS.get(i.lower())
        if k:
            for part in k.split(","):
                kinds_set.add(part)
    if not kinds_set:
        kinds_set = {"interesting_places", "cultural", "natural"}
    # Toujours inclure interesting_places pour avoir des pépites
    kinds_set.add("interesting_places")
    kinds = ",".join(kinds_set)

    try:
        list_resp = requests.get(
            "https://api.opentripmap.com/0.1/en/places/radius",
            params={"radius": radius, "lon": lon, "lat": lat, "kinds": kinds, "limit": limit, "apikey": api_key},
            timeout=15,
        ).json()

        features = list_resp.get("features", [])
        candidates = []

        for feat in features[:15]:  # détails pour les 15 meilleurs
            props = feat.get("properties", {})
            xid = props.get("xid")
            if not xid:
                continue
            try:
                detail = requests.get(
                    f"https://api.opentripmap.com/0.1/en/places/xid/{xid}",
                    params={"apikey": api_key},
                    timeout=10,
                ).json()

                name = detail.get("name") or props.get("name")
                if not name:
                    continue

                description = ""
                if detail.get("wikipedia_extracts"):
                    description = detail["wikipedia_extracts"].get("text", "")[:400]
                elif detail.get("info"):
                    description = detail["info"].get("descr", "")[:400]

                coord = detail.get("point", {})
                candidates.append({
                    "name": name,
                    "category": props.get("kinds", "attraction").split(",")[0],
                    "description": description,
                    "price": 0.0,
                    "rating": min(float(props.get("rate", 4)), 5),
                    "score": None,
                    "extra_metadata": {
                        "lat": coord.get("lat"),
                        "lon": coord.get("lon"),
                        "website": detail.get("url", ""),
                        "source": "opentripmap",
                    },
                })
            except Exception as e:
                logger.warning(f"OpenTripMap detail error xid={xid}: {e}")

        logger.info(f"OpenTripMap: {len(candidates)} lieux")
        return candidates

    except Exception as e:
        logger.error(f"OpenTripMap error: {e}")
        return []


def _wikivoyage_description(city: str) -> str:
    """Résumé Wikivoyage pour enrichir le contexte du LLM."""
    for lang in ["fr", "en"]:
        try:
            resp = requests.get(
                f"https://{lang}.wikivoyage.org/api/rest_v1/page/summary/{city}",
                headers={"User-Agent": "TravelPlannerApp/1.0 (educational project)"},
                timeout=8,
            ).json()
            text = resp.get("extract", "")
            if text:
                return text[:800]
        except Exception:
            continue
    return ""


def _deduplicate(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen, result = set(), []
    for c in candidates:
        key = c["name"].strip().lower()
        if key not in seen:
            seen.add(key)
            result.append(c)
    return result


# ---------------------------------------------------------------------------
# LangGraph Tools
# ---------------------------------------------------------------------------

def _get_redis():
    """Retourne un client Redis ou None si indisponible."""
    try:
        import redis as redis_lib
        from app.core.config import settings
        r = redis_lib.from_url(settings.REDIS_URL, socket_connect_timeout=2)
        r.ping()
        return r
    except Exception:
        return None


def _cache_key(city: str, interests: List[str]) -> str:
    interests_str = ",".join(sorted(i.lower() for i in interests))
    return f"osm_candidates:{city.lower()}:{interests_str}"


@tool
async def retrieve_candidates_tool(
    city: str,
    interests: List[str],
    budget: float,
    opentripmap_key: str = "",
) -> Dict[str, Any]:
    """
    Récupère des activités candidates pour une ville donnée.
    Sources : OpenStreetMap + OpenTripMap (optionnel).
    Les résultats OSM sont mis en cache Redis 24h.
    """
    import json as _json

    redis = _get_redis()
    cache_key = _cache_key(city, interests)
    cached_candidates = None
    cache_hit = False

    # 1. Vérifie le cache Redis
    if redis:
        try:
            cached = redis.get(cache_key)
            if cached:
                cached_candidates = _json.loads(cached)
                cache_hit = True
                logger.info(f"Cache HIT pour '{city}' : {len(cached_candidates)} candidats")
        except Exception as e:
            logger.warning(f"Redis read error: {e}")

    if not cache_hit:
        # 2. Géocode une seule fois
        coords = _geocode_city(city)

        # 3. OSM via bbox
        osm_candidates = _fetch_osm_places(city, interests, coords)

        # 4. OpenTripMap si clé dispo
        otm_candidates = []
        if coords:
            lat, lon = coords
            otm_candidates = _fetch_opentripmap_places(lat, lon, interests, opentripmap_key)

        cached_candidates = _deduplicate(osm_candidates + otm_candidates)

        # 5. Mise en cache 24h
        if redis and cached_candidates:
            try:
                redis.setex(cache_key, 86400, _json.dumps(cached_candidates))
                logger.info(f"Cache SET pour '{city}' : {len(cached_candidates)} candidats (TTL 24h)")
            except Exception as e:
                logger.warning(f"Redis write error: {e}")

    # 6. Filtre budget
    all_candidates = cached_candidates or []
    if budget > 0:
        all_candidates = [c for c in all_candidates if c["price"] == 0.0 or c["price"] <= budget]

    # 7. Description Wikivoyage
    city_description = _wikivoyage_description(city)

    logger.info(
        f"retrieve_candidates_tool: {len(all_candidates)} candidats pour '{city}' "
        f"(cache={'HIT' if cache_hit else 'MISS'})"
    )

    return {
        "candidates": all_candidates,
        "city_description": city_description,
        "cache_hit": cache_hit,
    }


@tool
def save_itinerary_to_db_tool(
    trip_request_id: uuid.UUID,
    itinerary_data: Dict[str, Any],
    candidates: List[Dict[str, Any]],
    currency: str,
) -> List[Dict[str, Any]]:
    """Sauvegarde l'itinéraire jour par jour dans PostgreSQL. Sans horaires."""
    from app.db.database import engine

    saved_days = []
    candidate_map = {c["name"].lower().strip(): c for c in candidates}

    with Session(engine) as db:
        db.exec(delete(Itinerary).where(Itinerary.trip_request_id == trip_request_id))
        db.exec(delete(Recommendation).where(Recommendation.trip_request_id == trip_request_id))
        db.commit()

        for day_data in itinerary_data.get("days", []):
            day_number = day_data.get("day")
            saved_activities = []

            for idx, act_data in enumerate(day_data.get("activities", [])):
                name = act_data.get("name")
                key = name.lower().strip() if name else ""
                match = candidate_map.get(key, {
                    "category": "sightseeing",
                    "price": 0.0,
                    "rating": 4.0,
                    "score": None,
                    "extra_metadata": None,
                })

                db_rec = Recommendation(
                    trip_request_id=trip_request_id,
                    category=match.get("category", "sightseeing"),
                    name=name,
                    price=match.get("price", 0.0),
                    currency=currency,
                    score=match.get("score"),
                    extra_metadata=match.get("extra_metadata"),
                    explanation=act_data.get("why"),
                )
                db.add(db_rec)
                db.commit()
                db.refresh(db_rec)

                db_itin = Itinerary(
                    trip_request_id=trip_request_id,
                    day=day_number,
                    activity_order=idx + 1,
                    recommendation_id=db_rec.id,
                    start_time=None,
                    end_time=None,
                    notes=act_data.get("tip"),
                )
                db.add(db_itin)
                db.commit()

                saved_activities.append({
                    "recommendation_id": str(db_rec.id),
                    "name": db_rec.name,
                    "category": db_rec.category,
                    "price": db_rec.price,
                    "tip": db_itin.notes,
                    "why": db_rec.explanation,
                    "gem": act_data.get("gem", False),
                })

            saved_days.append({"day": day_number, "activities": saved_activities})

    return saved_days