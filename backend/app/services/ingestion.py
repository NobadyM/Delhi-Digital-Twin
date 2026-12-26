import logging
import time
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any, Optional

import requests
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Observation, Forecast, WorkerLog
from app.services.anomaly_service import evaluate_and_persist_anomaly
from app.ml.forecaster import generate_forecasts_for_observation

logger = logging.getLogger("baramati_twin.services.ingestion")

MONITORING_LOCATIONS = settings.MONITORING_LOCATIONS

POLLUTANT_FIELDS = [
    "pm2_5",
    "pm10",
    "nitrogen_dioxide",
    "sulphur_dioxide",
    "carbon_monoxide",
    "ozone",
]

CURRENT_FIELDS = ["us_aqi"] + POLLUTANT_FIELDS


def map_aqi_status(aqi: Optional[int]) -> str:
    if aqi is None:
        return "Unknown"
    if aqi <= 50:
        return "Good"
    if aqi <= 100:
        return "Moderate"
    if aqi <= 150:
        return "Unhealthy for Sensitive Groups"
    if aqi <= 200:
        return "Unhealthy"
    if aqi <= 300:
        return "Very Unhealthy"
    return "Hazardous"


def parse_timestamp(ts_str: Optional[str]) -> datetime:
    if not ts_str:
        return datetime.now(timezone.utc)
    try:
        dt = datetime.fromisoformat(ts_str)
        if dt.tzinfo is None:
            dt = dt.replace(
                tzinfo=timezone(timedelta(hours=5, minutes=30))
            ).astimezone(timezone.utc)
        return dt
    except Exception:
        return datetime.now(timezone.utc)


def validate_monitoring_locations(locations: List[Dict[str, Any]]) -> None:
    if not locations:
        raise ValueError("MONITORING_LOCATIONS must contain at least one location")

    names = set()
    for location in locations:
        name = str(location.get("name", "")).strip()
        if not name:
            raise ValueError("Every monitoring location must have a non-empty name")
        if name in names:
            raise ValueError(f"Duplicate monitoring location name: {name}")
        names.add(name)

        latitude = float(location["latitude"])
        longitude = float(location["longitude"])
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            raise ValueError(f"Invalid coordinates for monitoring location: {name}")


def fetch_open_meteo_data(retries: int = 2) -> List[Dict[str, Any]]:
    validate_monitoring_locations(MONITORING_LOCATIONS)
    latitudes = [loc["latitude"] for loc in MONITORING_LOCATIONS]
    longitudes = [loc["longitude"] for loc in MONITORING_LOCATIONS]

    params = {
        "latitude": ",".join(map(str, latitudes)),
        "longitude": ",".join(map(str, longitudes)),
        "current": ",".join(CURRENT_FIELDS),
        "timezone": "Asia/Kolkata",
    }

    last_error = None
    for attempt in range(retries):
        try:
            response = requests.get(
                settings.OPEN_METEO_URL,
                params=params,
                timeout=settings.REQUEST_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            data = response.json()
            if isinstance(data, dict):
                data = [data]
            if isinstance(data, list) and len(data) == len(MONITORING_LOCATIONS):
                return data
            received = len(data) if isinstance(data, list) else "non-list response"
            raise ValueError(
                f"Unexpected response length: expected {len(MONITORING_LOCATIONS)}, got {received}"
            )
        except Exception as exc:
            last_error = exc
            logger.warning("Fetch attempt %s/%s failed: %s", attempt + 1, retries, exc)
            if attempt < retries - 1:
                time.sleep(2 ** attempt)

    raise last_error or RuntimeError("Failed to fetch data from Open-Meteo")


def validate_and_normalize_measurement(current: Dict[str, Any]) -> Dict[str, Any]:
    """Validate pollutant values and normalize the existing CO convention."""
    def sanitize(val, min_val, max_val):
        if val is None:
            return None
        try:
            num = float(val)
            if num < min_val or num > max_val:
                return None
            return round(num, 2)
        except (ValueError, TypeError):
            return None

    pm25 = sanitize(current.get("pm2_5"), 0, 1500)
    pm10 = sanitize(current.get("pm10"), 0, 2500)
    no2 = sanitize(current.get("nitrogen_dioxide"), 0, 1000)
    so2 = sanitize(current.get("sulphur_dioxide"), 0, 1000)
    raw_co = sanitize(current.get("carbon_monoxide"), 0, 100000)
    o3 = sanitize(current.get("ozone"), 0, 1000)
    co = round(raw_co / 1000.0, 2) if raw_co and raw_co > 15 else raw_co

    # US AQI is bounded to the standard 0–500 scale. Invalid values
    # are discarded rather than persisted as apparently valid observations.
    aqi_value = sanitize(current.get("us_aqi"), 0, 500)
    aqi = int(round(aqi_value)) if aqi_value is not None else None

    # Flag records where a core measurement was supplied but rejected, as
    # well as records with no usable core PM/AQI measurements at all.
    invalid_core_measurement = any(
        current.get(raw_key) is not None and normalized is None
        for raw_key, normalized in (
            ("pm2_5", pm25),
            ("pm10", pm10),
            ("us_aqi", aqi),
        )
    )
    quality = "SUSPICIOUS" if (
        invalid_core_measurement or (pm25 is None and pm10 is None and aqi is None)
    ) else "VALID"

    return {
        "pm25": pm25,
        "pm10": pm10,
        "no2": no2,
        "so2": so2,
        "co": co,
        "o3": o3,
        "aqi": aqi,
        "quality_status": quality,
    }


def update_freshness_statuses(db: Session):
    cutoff = datetime.now(timezone.utc) - timedelta(
        minutes=settings.STALE_THRESHOLD_MINUTES
    )
    db.query(Observation).filter(
        Observation.observation_timestamp < cutoff,
        Observation.freshness_status == "LIVE",
    ).update({"freshness_status": "STALE"}, synchronize_session=False)


def run_ingestion_pipeline(db: Session) -> Dict[str, Any]:
    """Fetch, validate, deduplicate and persist one Baramati grid ingestion cycle."""
    worker_log = WorkerLog(
        job_name="open_meteo_ingestion",
        started_at=datetime.now(timezone.utc),
        status="RUNNING",
    )
    db.add(worker_log)
    db.commit()

    records_ingested = 0
    try:
        api_data = fetch_open_meteo_data()
        now_utc = datetime.now(timezone.utc)

        for loc_cfg, loc_data in zip(MONITORING_LOCATIONS, api_data):
            current = loc_data.get("current", {})
            obs_time = parse_timestamp(current.get("time"))
            norm = validate_and_normalize_measurement(current)

            existing = db.query(Observation).filter(
                Observation.station_name == loc_cfg["name"],
                Observation.observation_timestamp == obs_time,
            ).first()
            if existing:
                logger.debug(
                    "Observation for %s at %s already exists. Skipping.",
                    loc_cfg["name"], obs_time,
                )
                continue

            age = now_utc - obs_time
            freshness = "LIVE"
            if age > timedelta(minutes=settings.STALE_THRESHOLD_MINUTES):
                freshness = "STALE"
            elif age > timedelta(minutes=settings.DELAYED_THRESHOLD_MINUTES):
                freshness = "DELAYED"

            obs = Observation(
                station_name=loc_cfg["name"],
                latitude=loc_cfg["latitude"],
                longitude=loc_cfg["longitude"],
                observation_timestamp=obs_time,
                ingestion_timestamp=now_utc,
                pm25=norm["pm25"],
                pm10=norm["pm10"],
                no2=norm["no2"],
                so2=norm["so2"],
                co=norm["co"],
                o3=norm["o3"],
                aqi=norm["aqi"],
                aqi_status=map_aqi_status(norm["aqi"]),
                data_source="Open-Meteo Air Quality API",
                quality_status=norm["quality_status"],
                freshness_status=freshness,
                raw_data=current,
            )
            db.add(obs)
            db.flush()

            evaluate_and_persist_anomaly(db, obs)
            forecasts = generate_forecasts_for_observation(obs)
            for forecast in forecasts:
                db.query(Forecast).filter(
                    Forecast.station_name == forecast.station_name,
                    Forecast.target_timestamp == forecast.target_timestamp,
                    Forecast.model_version == forecast.model_version,
                ).delete()
                db.add(forecast)

            records_ingested += 1

        update_freshness_statuses(db)
        worker_log.status = "SUCCESS"
        worker_log.records_ingested = records_ingested
        worker_log.completed_at = datetime.now(timezone.utc)
        db.commit()

        logger.info(
            "Baramati ingestion completed successfully. %s new records committed.",
            records_ingested,
        )
        return {"status": "success", "records_ingested": records_ingested}

    except Exception as exc:
        db.rollback()
        logger.error("Ingestion pipeline failed: %s", exc, exc_info=True)
        worker_log.status = "FAILED"
        worker_log.error_message = str(exc)
        worker_log.completed_at = datetime.now(timezone.utc)
        db.commit()
        return {"status": "failed", "error": str(exc), "records_ingested": 0}
