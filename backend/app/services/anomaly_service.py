import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.models import AnomalyEvent, Observation
from app.ml.manager import model_manager

logger = logging.getLogger("baramati_twin.services.anomaly")


def evaluate_and_persist_anomaly(db: Session, obs: Observation) -> Optional[AnomalyEvent]:
    """Evaluate with a validated model when available, plus transparent spike rules."""
    pm25 = obs.pm25 or 0
    pm10 = obs.pm10 or 0
    spike = pm25 > 220 or pm10 > 400
    prediction = 1  # Required non-null DB value; anomaly_status carries Unknown.
    score = None
    model_anomaly = False

    if model_manager.is_loaded():
        try:
            prediction, score = model_manager.predict(obs.to_pollutants_dict())
            model_anomaly = prediction == -1
        except Exception:
            logger.exception("Anomaly inference failed")

    obs.prediction = prediction
    obs.anomaly_score = round(score, 4) if score is not None else None
    obs.is_anomaly = bool(model_anomaly or spike)
    obs.anomaly_status = (
        "Anomaly" if obs.is_anomaly
        else ("Normal" if model_manager.is_loaded() else "Unknown")
    )

    if not obs.is_anomaly:
        return None

    model_version = "rule_based_spike_v1" if spike else settings.MODEL_VERSION
    anomaly_type = "sudden_spike_rule" if spike else "baramati_model_outlier"
    existing = (
        db.query(AnomalyEvent)
        .filter(
            AnomalyEvent.station_name == obs.station_name,
            AnomalyEvent.observation_timestamp == obs.observation_timestamp,
            AnomalyEvent.model_version == model_version,
        )
        .first()
    )
    if existing:
        return existing

    event = AnomalyEvent(
        station_name=obs.station_name,
        detection_timestamp=datetime.now(timezone.utc),
        observation_timestamp=obs.observation_timestamp,
        anomaly_type=anomaly_type,
        affected_parameter="PM2.5/PM10" if spike else "MULTIVARIATE",
        observed_value=pm25 if spike else float(obs.aqi or 0),
        baseline_value=None,
        anomaly_score=score if score is not None else 0.0,
        model_version=model_version,
        event_status="ACTIVE",
    )
    db.add(event)
    return event
