from typing import Generator
from sqlmodel import Session
from app.db.database import get_session

def get_db() -> Generator[Session, None, None]:
    # Dependency wrapper to provide DB session to API routes
    yield from get_session()
