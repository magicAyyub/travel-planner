from datetime import datetime, date
from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session
import uuid
from typing import List, Dict, Any, Optional
from app.api.deps import get_db
from app.models import TripRequest, User
from app.services.intent_service import intent_service
from app.services.input_validator import input_validator
from app.services.ai_graph import planner_graph
from pydantic import BaseModel

router = APIRouter()


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class TripExtractInput(BaseModel):
    user_input: str
    user_id: Optional[uuid.UUID] = None


class TripRequestRead(BaseModel):
    id: uuid.UUID
    user_id: Optional[uuid.UUID]
    budget: float
    currency: str
    departure_date: date
    return_date: date
    origin_city: str
    travelers: int
    interests: Optional[List[str]]
    constraints: Optional[Dict[str, Any]]
    created_at: datetime

    class Config:
        from_attributes = True


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.post("/extract", response_model=TripRequestRead, status_code=status.HTTP_201_CREATED)
async def extract_trip_intent(trip_in: TripExtractInput, db: Session = Depends(get_db)):
    """
    Extrait les détails d'un voyage depuis une phrase en langage naturel.
    Valide d'abord que l'input contient les informations minimales nécessaires.
    """
    if trip_in.user_id is not None:
        user = db.get(User, trip_in.user_id)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found."
            )

    # Validation de l'input avant tout traitement
    validation = await input_validator.validate(trip_in.user_input)
    if not validation.valid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "type": "input_incomplete",
                "message": validation.message,
            }
        )

    extracted = await intent_service.extract_intent(trip_in.user_input)

    db_trip = TripRequest(
        user_id=trip_in.user_id,
        budget=extracted.budget,
        currency=extracted.currency,
        departure_date=extracted.departure_date,
        return_date=extracted.return_date,
        origin_city=extracted.origin_city,
        travelers=extracted.travelers,
        interests=extracted.interests,
        constraints=extracted.constraints,
    )
    db.add(db_trip)
    db.commit()
    db.refresh(db_trip)
    return db_trip


@router.post("/{trip_id}/plan", response_model=Dict[str, Any])
async def plan_trip_itinerary(trip_id: uuid.UUID, db: Session = Depends(get_db)):
    """Lance le pipeline LangGraph pour générer l'itinéraire jour par jour."""
    try:
        return await planner_graph.generate_itinerary(trip_request_id=trip_id, db=db)
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.get("/{trip_id}", response_model=TripRequestRead)
def read_trip_request(trip_id: uuid.UUID, db: Session = Depends(get_db)):
    """Récupère les détails d'une demande de voyage."""
    db_trip = db.get(TripRequest, trip_id)
    if not db_trip:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Trip request not found."
        )
    return db_trip