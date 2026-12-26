import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict

from sqlalchemy.orm import Session

from app.models import AnomalyEvent, Observation

logger = logging.getLogger("baramati_twin.services.anomaly")

# Conservative screening thresholds, not CPCB compliance limits.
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


def _latest_previous_observation(db: Session, obs: Observation) -> Optional[Observation]:
    return (
        db.query(Observation)
        .filter(
            Observation.station_name == obs.station_name,
            Observation.observation_timestamp < obs.observation_timestamp,
        )
        .order_by(Observation.observation_timestamp.desc())
        .first()
    )


def _within_confirmation_window(current: Observation, previous: Observation) -> bool:
    current_time = current.observation_timestamp
    previous_time = previous.observation_timestamp
    if current_time.tzinfo is None and previous_time.tzinfo is not None:
        previous_time = previous_time.replace(tzinfo=None)
    elif current_time.tzinfo is not None and previous_time.tzinfo is None:
        previous_time = previous_time.replace(tzinfo=current_time.tzinfo)
    gap = current_time - previous_time
    return timedelta(0) < gap <= CONFIRMATION_WINDOW


def _confirmed_parameters(
    db: Session, obs: Observation, parameters: Dict[str, float]
) -> list[str]:
    previous = _latest_previous_observation(db, obs)
    if previous is None or not _within_confirmation_window(obs, previous):
        return []
    if previous.quality_status != "VALID" or previous.freshness_status != "LIVE":
        return []
    return [
        parameter for parameter in parameters
        if getattr(previous, parameter) is not None
        and float(getattr(previous, parameter)) > SPIKE_THRESHOLDS[parameter]
    ]


def _active_rule_event(db: Session, station_name: str) -> Optional[AnomalyEvent]:
    return (
        db.query(AnomalyEvent)
        .filter(
            AnomalyEvent.station_name == station_name,
            AnomalyEvent.model_version == RULE_VERSION,
            AnomalyEvent.event_status == "ACTIVE",
        )
        .order_by(AnomalyEvent.detection_timestamp.desc())
        .first()
    )


def _resolve_recovered_event(db: Session, obs: Observation) -> None:
    active = _active_rule_event(db, obs.station_name)
    if active is None:
        return
    previous = _latest_previous_observation(db, obs)
    if (
        previous is None
        or previous.quality_status != "VALID"
        or previous.freshness_status != "LIVE"
        or not _within_confirmation_window(obs, previous)
    ):
        return

    parameter_map = {"PM25": "pm25", "PM10": "pm10"}
    parameters = [
        parameter_map.get(item)
        for item in active.affected_parameter.split("/")
    ]
    parameters = [item for item in parameters if item]
    recovered = bool(parameters) and all(
        getattr(reading, parameter) is not None
        and float(getattr(reading, parameter)) <= SPIKE_THRESHOLDS[parameter]
        for reading in (obs, previous)
        for parameter in parameters
    )
    if recovered:
        active.event_status = "RESOLVED"


def evaluate_and_persist_anomaly(db: Session, obs: Observation) -> Optional[AnomalyEvent]:
    """
    Conservative live rule screening. One exceedance is a Watch. A persisted
    alert requires the same pollutant to exceed its threshold in two consecutive
    distinct valid LIVE observations within two hours. Active events are
    deduplicated and resolved after two consecutive valid readings recover.
    Experimental ML scores are not authoritative alerts.
    """
    obs.prediction = 1  # Legacy DB compatibility only; not an ML prediction.
    obs.anomaly_score = None
    obs.is_anomaly = False

    if obs.quality_status != "VALID" or obs.freshness_status != "LIVE":
        obs.anomaly_status = "Unknown"
        return None

    exceeded = _exceeded_parameters(obs)
    if not exceeded:
        _resolve_recovered_event(db, obs)
        active = _active_rule_event(db, obs.station_name)
        if active:
            # Keep the live banner active during the first recovery observation.
            obs.is_anomaly = True
            obs.anomaly_score = active.anomaly_score
            obs.anomaly_status = "Rule-based alert"
            return active
        obs.anomaly_status = "Unknown"  # ML models are not production-validated.
        return None

    confirmed = _confirmed_parameters(db, obs, exceeded)
    if not confirmed:
        obs.anomaly_status = "Watch"
        return None

    score = max(
        (float(getattr(obs, key)) / SPIKE_THRESHOLDS[key]) - 1.0
        for key in confirmed
    )
    obs.anomaly_score = round(score, 4)
    obs.is_anomaly = True
    obs.anomaly_status = "Rule-based alert"

    active = _active_rule_event(db, obs.station_name)
    if active:
        return active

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
