from pathlib import Path
from typing import Any, Dict, List

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent

DEFAULT_MONITORING_LOCATIONS = [
    {"name": "Baramati Central", "latitude": 18.1758, "longitude": 74.6038},
    {"name": "Baramati Railway Area", "latitude": 18.1537, "longitude": 74.5782},
    {"name": "Baramati MIDC", "latitude": 18.1970, "longitude": 74.6145},
    {"name": "Baramati Bhigwan Road", "latitude": 18.1506, "longitude": 74.5754},
    {"name": "Baramati Airport Area", "latitude": 18.2286, "longitude": 74.5844},
]


class Settings(BaseSettings):
    APP_NAME: str = "Baramati Digital Twin API"
    APP_VERSION: str = "2.1.0"
    ENVIRONMENT: str = "production"
    DEBUG: bool = False

    HOST: str = "127.0.0.1"
    PORT: int = 8001

    # Separate database: Delhi's existing database is not reused or migrated.
    DATABASE_URL: str = f"sqlite:///{BASE_DIR / 'baramati_digital_twin.db'}"

    OPEN_METEO_URL: str = "https://air-quality-api.open-meteo.com/v1/air-quality"
    REQUEST_TIMEOUT_SECONDS: int = 25

    INGESTION_INTERVAL_SECONDS: int = 300
    STALE_THRESHOLD_MINUTES: int = 120
    DELAYED_THRESHOLD_MINUTES: int = 30

    # Override with a JSON array in the environment or backend/.env.
    MONITORING_LOCATIONS: List[Dict[str, Any]] = DEFAULT_MONITORING_LOCATIONS

    # Existing Isolation Forest artifact is retained pending Baramati model validation.
    MODEL_PATH: Path = BASE_DIR / "model" / "isolation_forest.pkl"
    MODEL_VERSION: str = "isolation_forest_v1.0"
    FORECAST_MODEL_VERSION: str = "trend_ar_v1.0"

    CORS_ORIGINS: List[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "*",
    ]

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
