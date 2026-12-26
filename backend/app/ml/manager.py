import logging
from datetime import datetime, timezone
from typing import Dict, Any, Tuple
import joblib
import pandas as pd
from app.config import settings

logger = logging.getLogger("baramati_twin.ml.manager")
class ModelManager:
    _instance = None
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance.model = None
            cls._instance.version = settings.MODEL_VERSION
            cls._instance.features = ["PM2.5","PM10","NO2","SO2","CO","O3"]
            cls._instance.last_inference_time = None
            cls._instance.load_model()
        return cls._instance
    def load_model(self):
        # Do not load the inherited Delhi-trained artifact for Baramati.
        if not settings.MODEL_ENABLED:
            self.model = None
            logger.info("Anomaly ML disabled until a Baramati-validated model is configured.")
            return
        try:
            self.model = joblib.load(settings.MODEL_PATH) if settings.MODEL_PATH.exists() else None
        except Exception:
            logger.exception("Could not load configured anomaly model")
            self.model = None
    def is_loaded(self) -> bool:
        return self.model is not None
    def prepare_features(self, pollutants: Dict[str, Any]) -> pd.DataFrame:
        raw_co=float(pollutants.get("CO",0) or 0)
        data={"PM2.5":[float(pollutants.get("PM2.5",0) or 0)],"PM10":[float(pollutants.get("PM10",0) or 0)],"NO2":[float(pollutants.get("NO2",0) or 0)],"SO2":[float(pollutants.get("SO2",0) or 0)],"CO":[raw_co/1000 if raw_co>15 else raw_co],"O3":[float(pollutants.get("O3",0) or 0)]}
        return pd.DataFrame(data)[self.features]
    def predict(self, pollutants: Dict[str, Any]) -> Tuple[int,float]:
        if not self.is_loaded():
            raise RuntimeError("No Baramati-validated anomaly model is available.")
        df=self.prepare_features(pollutants)
        prediction=int(self.model.predict(df)[0])
        score=float(self.model.decision_function(df)[0])
        self.last_inference_time=datetime.now(timezone.utc)
        return prediction,score
model_manager=ModelManager()
