import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict

from sqlalchemy.orm import Session

from app.models import AnomalyEvent, Observation

logger = logging.getLogger("baramati_twin.services.anomaly")

# These are deliberately conservative screening thresholds, not CPCB compliance limits.
SPIKE_THRESHOLDS = {"pm25": 220.0, "pm10": 400.0}
CONFIRMATION_WINDOW = timedelta(hours=2)
RULE_VERSION = "confirmed_spike_rules_v2"


def _exceeded_parameters(obs: Observation) -> Dict[str, float]:
    values = {"pm25": obs.pm25, "pm10": obs.pm10}
    return {
        key: float(value)
        for key, value in values.items()
        if value is not None and float(value) > SPIKE_THRESHOLDS[key]
    }


def _previous_observation_confirms(
    db: Session, obs: Observation, parameters: Dict[str, float]
) -> bool:
    """Require the same pollutant to exceed its screening threshold twice."""
    previous = (
        db.query(Observation)
        .filter(
            Observation.station_name == obs.station_name,
            Observation.observation_timestamp < obs.observation_timestamp,
            Observation.quality_status == "VALID",
            Observation.freshness_status == "LIVE",
        )
        .order_by(Observation.observation_timestamp.desc())
        .first()
    )
    if previous is None:
        return False

    current_time = obs.observation_timestamp
    previous_time = previous.observation_timestamp
    if current_time.tzinfo is None and previous_time.tzinfo is not None:
        previous_time = previous_time.replace(tzinfo=None)
    elif current_time.tzinfo is not None and previous_time.tzinfo is None:
        previous_time = previous_time.replace(tzinfo=current_time.tzinfo)

    gap = current_time - previous_time
    if gap <= timedelta(0) or gap > CONFIRMATION_WINDOW:
        return False

    return any(
        getattr(previous, parameter) is not None
        and float(getattr(previous, parameter)) > SPIKE_THRESHOLDS[parameter]
        for parameter in parameters
    )


def evaluate_and_persist_anomaly(db: Session, obs: Observation) -> Optional[AnomalyEvent]:
    """
    Conservative live rule screening.

    A single extreme reading is only a Watch. An alert is persisted only when
    the same pollutant remains above its screening threshold in the next distinct,
    valid, live observation within the confirmation window. Experimental ML
    scores are intentionally not used as authoritative alerts.
    """
    obs.prediction = 1  # Legacy DB compatibility only; not an ML prediction.
    obs.anomaly_score = None
    obs.is_anomaly = False

    if obs.quality_status != "VALID" or obs.freshness_status != "LIVE":
        obs.anomaly_status = "Unknown"
        return None

    exceeded = _exceeded_parameters(obs)
    if not exceeded:
        obs.anomaly_status = "Unknown"  # ML models are not production-validated.
        return None

    if not _previous_observation_confirms(db, obs, exceeded):
        obs.anomaly_status = "Watch"
        return None

    confirmed = [
        key for key in exceeded
        if getattr(obs, key) is not None
        and float(getattr(obs, key)) > SPIKE_THRESHOLDS[key]
    ]
    if not confirmed:
        obs.anomaly_status = "Watch"
        return None

    score = max(
        (float(getattr(obs, key)) / SPIKE_THRESHOLDS[key]) - 1.0
        for key in confirmed
    )
    obs.prediction = 1
    obs.anomaly_score = round(score, 4)
    obs.is_anomaly = True
    obs.anomaly_status = "Rule-based alert"

    existing = (
        db.query(AnomalyEvent)
        .filter(
            AnomalyEvent.station_name == obs.station_name,
            AnomalyEvent.observation_timestamp == obs.observation_timestamp,
            AnomalyEvent.model_version == RULE_VERSION,
        )
        .first()
    )
    if existing:
        return existing

    event = AnomalyEvent(
        station_name=obs.station_name,
        detection_timestamp=datetime.now(timezone.utc),
        observation_timestamp=obs.observation_timestamp,
        anomaly_type="confirmed_particulate_spike",
        affected_parameter="/".join(key.upper() for key in confirmed),
        observed_value=max(float(getattr(obs, key)) for key in confirmed),
        baseline_value=None,
        anomaly_score=score,
        model_version=RULE_VERSION,
        event_status="ACTIVE",
    )
    db.add(event)
    return event
