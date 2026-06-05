from typing import List, Dict, Any, Optional
from datetime import datetime, date, time
import uuid
from sqlmodel import SQLModel, Field, Relationship
from sqlalchemy import Column, DateTime, String, func, UniqueConstraint, Index
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

class User(SQLModel, table=True):
    __tablename__ = "users"
    
    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True
    )
    email: str = Field(unique=True, index=True, nullable=False)
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    )

    # Establish relationship to trip requests
    trip_requests: List["TripRequest"] = Relationship(back_populates="user")

class TripRequest(SQLModel, table=True):
    __tablename__ = "trip_requests"

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True
    )
    user_id: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)
    budget: float = Field(nullable=False)
    currency: str = Field(nullable=False)
    departure_date: date = Field(nullable=False)
    return_date: date = Field(nullable=False)
    origin_city: str = Field(nullable=False)
    travelers: int = Field(nullable=False)
    
    # Store interests using Postgres-specific ARRAY type
    interests: Optional[List[str]] = Field(
        sa_column=Column(ARRAY(String))
    )
    
    # Store dynamic constraints using JSONB
    constraints: Optional[Dict[str, Any]] = Field(
        sa_column=Column(JSONB)
    )
    
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    )

    # Establish relations to user, recommendations, and itineraries
    user: Optional[User] = Relationship(back_populates="trip_requests")
    recommendations: List["Recommendation"] = Relationship(back_populates="trip_request")
    itineraries: List["Itinerary"] = Relationship(back_populates="trip_request")

    __table_args__ = (
        Index("idx_trip_requests_dates", "departure_date", "return_date"),
    )

class Recommendation(SQLModel, table=True):
    __tablename__ = "recommendations"

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True
    )
    trip_request_id: uuid.UUID = Field(foreign_key="trip_requests.id", nullable=False, index=True)
    category: str = Field(nullable=False, index=True) # e.g. accommodation, transport, activity
    provider_id: Optional[str] = Field(default=None)
    name: str = Field(nullable=False)
    price: Optional[float] = Field(default=None)
    currency: Optional[str] = Field(default=None)
    score: Optional[float] = Field(default=None)
    
    # Custom metadata stored in JSONB
    extra_metadata: Optional[Dict[str, Any]] = Field(
        default=None,
        sa_column=Column("metadata", JSONB)
    )
    
    explanation: Optional[str] = Field(default=None)
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    )

    # Establish relations back to trip request and itinerary items
    trip_request: TripRequest = Relationship(back_populates="recommendations")
    itinerary_items: List["Itinerary"] = Relationship(back_populates="recommendation")

class Itinerary(SQLModel, table=True):
    __tablename__ = "itineraries"

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True
    )
    trip_request_id: uuid.UUID = Field(foreign_key="trip_requests.id", nullable=False, index=True)
    day: int = Field(nullable=False)
    activity_order: int = Field(nullable=False)
    recommendation_id: Optional[uuid.UUID] = Field(default=None, foreign_key="recommendations.id")
    start_time: Optional[time] = Field(default=None)
    end_time: Optional[time] = Field(default=None)
    notes: Optional[str] = Field(default=None)

    # Establish relations to parent requests and associated recommendation details
    trip_request: TripRequest = Relationship(back_populates="itineraries")
    recommendation: Optional[Recommendation] = Relationship(back_populates="itinerary_items")

    __table_args__ = (
        # Ensure only one activity can occupy a specific order index within a single trip day
        UniqueConstraint("trip_request_id", "day", "activity_order", name="uq_trip_day_order"),
    )
