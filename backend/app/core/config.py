from pydantic import computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    # Application
    PROJECT_NAME: str
    API_V1_STR: str

    # Database
    DATABASE_URL: str

    # Cache
    REDIS_HOST: str
    REDIS_PORT: int

    # LLM
    GROQ_KEY: str
    GROQ_MODEL: str

    # Data sources 
    OPENTRIPMAP_KEY: str | None = None
    FOURSQUARE_KEY: str | None = None
    SERPAPI_KEY: str | None = None

    @computed_field
    def REDIS_URL(self) -> str:
        return f"redis://{self.REDIS_HOST}:{self.REDIS_PORT}/0"

    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        case_sensitive=True,
        extra="ignore",
    )

settings = Settings()