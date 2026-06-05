from sqlmodel import create_engine, Session
from app.core.config import settings

# Create engine for synchronous database connections
engine = create_engine(
    settings.DATABASE_URL,
    echo=False # Set to True to debug SQL queries in console
)

def get_session():
    # Provide a database session context for requests
    with Session(engine) as session:
        yield session
