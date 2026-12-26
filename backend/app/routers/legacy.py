from datetime import datetime, timezone, timedelta
from statistics import mean
from typing import Dict, Any, List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import Observation
from app.schemas import AirQualityData
from app.ml.manager import model_manager

router = APIRouter(tags=["Legacy & Compatibility"])


def format_utc_iso(dt) -> str:
    """Format a datetime as ISO-8601 UTC with a Z suffix."""
    if not dt:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def observation_freshness(obs) -> str:
    """Apply consistent LIVE/DELAYED/STALE thresholds to telemetry endpoints."""
    timestamp = obs.observation_timestamp
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    age = datetime.now(timezone.utc) - timestamp.astimezone(timezone.utc)
    if age < timedelta(minutes=-5) or age > timedelta(minutes=settings.STALE_THRESHOLD_MINUTES):
        return "STALE"
    if age <= timedelta(minutes=settings.DELAYED_THRESHOLD_MINUTES):
        return "LIVE"
    return "DELAYED"


def observation_is_current(obs) -> bool:
    """Only fresh LIVE observations may contribute to current anomaly state."""
    return obs.freshness_status == "LIVE" and observation_freshness(obs) == "LIVE"


@router.get("/")
def home():
    return {"status": "success", "message": "Baramati Digital Twin API is running"}


@router.get("/api/test")
def test():
    return {"status": "success", "message": "FastAPI backend is working"}


@router.get("/api/live")
def get_live_data(db: Session = Depends(get_db)):
    """Return the newest persisted observation across the configured Baramati grid."""
    obs = (
        db.query(Observation)
        .order_by(Observation.observation_timestamp.desc())
        .first()
    )

    if not obs:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Baramati telemetry observations available. Background ingestion pending.",
        )

    current_live = observation_is_current(obs)
    freshness = observation_freshness(obs)
    return {
        "status": "success",
        "source": obs.data_source,
        "aqi_scale": "US AQI",
        "location": {
            "name": obs.station_name,
            "latitude": obs.latitude,
            "longitude": obs.longitude,
        },
        "aqi": obs.aqi,
        "aqi_status": obs.aqi_status,
        "pollutants": obs.to_pollutants_dict(),
        "measurement_timestamp": format_utc_iso(obs.observation_timestamp),
        "ingestion_timestamp": format_utc_iso(obs.ingestion_timestamp),
        "prediction": None,  # No validated ML prediction is available.
        "anomaly": obs.anomaly_status if current_live else "Unknown",
        "anomaly_status": obs.anomaly_status if current_live else "Unknown",
        "is_anomaly": bool(obs.is_anomaly and current_live),
        "anomaly_score": obs.anomaly_score if current_live else None,
        "quality_status": obs.quality_status,
        "freshness_status": freshness,
    }


@router.get("/api/map-data")
def get_map_data(db: Session = Depends(get_db)):
    """Return the latest persisted observation for each configured grid point."""
    location_results: List[Dict[str, Any]] = []

    for loc in settings.MONITORING_LOCATIONS:
        obs = (
            db.query(Observation)
            .filter(Observation.station_name == loc["name"])
            .order_by(Observation.observation_timestamp.desc())
            .first()
        )

        if obs:
            current_live = observation_is_current(obs)
            freshness = observation_freshness(obs)
            location_results.append({
                "name": obs.station_name,
                "latitude": obs.latitude,
                "longitude": obs.longitude,
                "aqi": obs.aqi,
                "aqi_status": obs.aqi_status,
                "pollutants": obs.to_pollutants_dict(),
                "measurement_timestamp": format_utc_iso(obs.observation_timestamp),
                "prediction": None,  # Legacy persisted values are not validated model predictions.
                "anomaly": obs.anomaly_status if current_live else "Unknown",
                "anomaly_status": obs.anomaly_status if current_live else "Unknown",
                "is_anomaly": bool(obs.is_anomaly and current_live),
                "anomaly_score": obs.anomaly_score if current_live else None,
                "freshness_status": freshness,
            })
        else:
            location_results.append({
                "name": loc["name"],
                "latitude": loc["latitude"],
                "longitude": loc["longitude"],
                "aqi": None,
                "aqi_status": "Unknown",
                "pollutants": {
                    key: None for key in ["PM2.5", "PM10", "NO2", "SO2", "CO", "O3"]
                },
                "measurement_timestamp": None,
                "freshness_status": "UNAVAILABLE",
                "prediction": None,
                "anomaly": "Unknown",
                "anomaly_status": "Unknown",
                "is_anomaly": False,
                "anomaly_score": None,
            })

    valid_aqi_values = [
        item["aqi"] for item in location_results if item["aqi"] is not None
    ]
    average_aqi = mean(valid_aqi_values) if valid_aqi_values else None

    ranked_locations = sorted(
        location_results,
        key=lambda item: item["aqi"] if item["aqi"] is not None else -1,
        reverse=True,
    )

    for rank, location in enumerate(ranked_locations, start=1):
        location["hotspot_rank"] = rank
        aqi = location["aqi"]
        if average_aqi is not None and average_aqi > 0 and aqi is not None:
            relative_difference = ((aqi - average_aqi) / average_aqi) * 100
            location["relative_to_average_percent"] = round(relative_difference, 1)
            location["hotspot"] = aqi >= average_aqi * 1.20
        else:
            location["relative_to_average_percent"] = None
            location["hotspot"] = False

    anomaly_count = sum(1 for item in location_results if item["is_anomaly"])
    hotspot_count = sum(1 for item in location_results if item["hotspot"])

    return {
        "status": "success",
        "source": "Open-Meteo Air Quality API",
        "aqi_scale": "US AQI",
        "average_aqi": round(average_aqi, 1) if average_aqi is not None else None,
        "monitored_locations": len(location_results),
        "anomalies_detected": anomaly_count,
        "hotspots_detected": hotspot_count,
        "locations": location_results,
    }


@router.post("/api/predict")
def predict(data: AirQualityData):
    """Manual scenario simulation using the existing anomaly model manager."""
    pollutants = {
        "PM2.5": data.PM2_5,
        "PM10": data.PM10,
        "NO2": data.NO2,
        "SO2": data.SO2,
        "CO": data.CO,
        "O3": data.O3,
    }

    try:
        prediction, score = model_manager.predict(pollutants)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="A Baramati-validated anomaly model is not configured yet.",
        )

    status_str = "Anomaly" if prediction == -1 else "Normal"
    return {
        "status": status_str,
        "prediction": prediction,
        "is_anomaly": prediction == -1,
        "anomaly_score": round(score, 4),
        "pollutants": pollutants,
    }
