import logging
from datetime import datetime, timezone
from typing import Dict, Any, Tuple

import joblib
import pandas as pd

from app.config import settings

logger = logging.getLogger("baramati_twin.ml.manager")


class ModelManager:
    """Optional production ML loader.

    The CPCB LSTM/OCSVM pilot is intentionally not loaded as production until
    cross-city and live Baramati shadow validation has been completed.
    """

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance.model = None
            cls._instance.version = settings.MODEL_VERSION
            cls._instance.features = ["PM2.5", "PM10", "NO2", "CO", "OZONE"]
            cls._instance.last_inference_time = None
            cls._instance.load_model()
        return cls._instance

    def load_model(self):
        # The inherited Delhi artifact and unvalidated CPCB pilot are not production models.
        if (
            not settings.MODEL_ENABLED
            or not settings.MODEL_VERSION.startswith("baramati_validated_")
        ):
            self.model = None
            logger.info(
                "Production ML disabled; confirmed rule-based screening remains available."
            )
            return
        try:
            self.model = (
                joblib.load(settings.MODEL_PATH)
                if settings.MODEL_PATH.exists()
                else None
            )
        except Exception:
            logger.exception("Could not load configured anomaly model")
            self.model = None

    def is_loaded(self) -> bool:
        return self.model is not None

    def prepare_features(self, pollutants: Dict[str, Any]) -> pd.DataFrame:
        """Build the CPCB training feature order; CO must already be mg/m3."""
        values = {
            "PM2.5": pollutants.get("PM2.5"),
            "PM10": pollutants.get("PM10"),
            "NO2": pollutants.get("NO2"),
            "CO": pollutants.get("CO"),
            "OZONE": pollutants.get("OZONE", pollutants.get("O3")),
        }
        if any(value is None for value in values.values()):
            raise ValueError("All five CPCB model features are required")
        row = {key: [float(value)] for key, value in values.items()}
        return pd.DataFrame(row)[self.features]

    def predict(self, pollutants: Dict[str, Any]) -> Tuple[int, float]:
        if not self.is_loaded():
            raise RuntimeError("No production-validated Baramati anomaly model is configured.")
        df = self.prepare_features(pollutants)
        prediction = int(self.model.predict(df)[0])
        score = float(self.model.decision_function(df)[0])
        self.last_inference_time = datetime.now(timezone.utc)
        return prediction, score


model_manager = ModelManager()
