from datetime import datetime, timezone, timedelta
from unittest.mock import patch

import requests

from app.models import Observation, Forecast, AnomalyEvent
from app.services.ingestion import (
    run_ingestion_pipeline,
    validate_and_normalize_measurement,
    update_freshness_statuses,
    MONITORING_LOCATIONS,
)
from app.services.anomaly_service import evaluate_and_persist_anomaly


def test_ingestion_persists_valid_observations(db_session, mock_open_meteo_payload):
    with patch("app.services.ingestion.fetch_open_meteo_data", return_value=mock_open_meteo_payload):
        result = run_ingestion_pipeline(db_session)
        assert result["status"] == "success"
        assert result["records_ingested"] == len(MONITORING_LOCATIONS)

    assert db_session.query(Observation).count() == len(MONITORING_LOCATIONS)
    assert db_session.query(Forecast).count() == len(MONITORING_LOCATIONS) * 4


def test_duplicate_records_not_processed_twice(db_session, mock_open_meteo_payload):
    with patch("app.services.ingestion.fetch_open_meteo_data", return_value=mock_open_meteo_payload):
        first = run_ingestion_pipeline(db_session)
        assert first["records_ingested"] == len(MONITORING_LOCATIONS)
        second = run_ingestion_pipeline(db_session)
        assert second["records_ingested"] == 0

    assert db_session.query(Observation).count() == len(MONITORING_LOCATIONS)


def test_external_api_failures_preserve_existing_data(db_session, mock_open_meteo_payload):
    with patch("app.services.ingestion.fetch_open_meteo_data", return_value=mock_open_meteo_payload):
        run_ingestion_pipeline(db_session)

    initial = db_session.query(Observation).all()
    initial_values = {obs.station_name: (obs.aqi, obs.pm25) for obs in initial}

    with patch("app.services.ingestion.fetch_open_meteo_data", side_effect=requests.RequestException("Network timeout")):
        failed = run_ingestion_pipeline(db_session)
        assert failed["status"] == "failed"
        assert failed["records_ingested"] == 0

    observations = db_session.query(Observation).all()
    assert len(observations) == len(MONITORING_LOCATIONS)
    for obs in observations:
        expected_aqi, expected_pm25 = initial_values[obs.station_name]
        assert (obs.aqi, obs.pm25) == (expected_aqi, expected_pm25)
        assert obs.aqi is not None and obs.aqi > 0


def test_invalid_measurements_sanitized_or_flagged():
    current = {
        "us_aqi": -50,
        "pm2_5": 9999.0,
        "pm10": -20.0,
        "nitrogen_dioxide": 45.0,
        "sulphur_dioxide": 12.0,
        "carbon_monoxide": 500.0,
        "ozone": 30.0,
    }
    normalized = validate_and_normalize_measurement(current)
    assert normalized["pm25"] is None
    assert normalized["pm10"] is None
    assert normalized["quality_status"] == "SUSPICIOUS"


def test_anomaly_events_deduplicated(db_session):
    now = datetime.now(timezone.utc)
    previous = Observation(
        station_name="Baramati Central",
        latitude=18.1758,
        longitude=74.6038,
        observation_timestamp=now - timedelta(hours=1),
        ingestion_timestamp=now - timedelta(hours=1),
        pm25=350.0,
        pm10=550.0,
        no2=85.0,
        so2=35.0,
        co=3.5,
        o3=60.0,
        aqi=410,
        aqi_status="Hazardous",
        quality_status="VALID",
        freshness_status="LIVE",
    )
    observation = Observation(
        station_name="Baramati Central",
        latitude=18.1758,
        longitude=74.6038,
        observation_timestamp=now,
        ingestion_timestamp=now,
        pm25=350.0,
        pm10=550.0,
        no2=85.0,
        so2=35.0,
        co=3.5,
        o3=60.0,
        aqi=410,
        aqi_status="Hazardous",
        quality_status="VALID",
        freshness_status="LIVE",
    )
    db_session.add_all([previous, observation])
    db_session.commit()

    first_event = evaluate_and_persist_anomaly(db_session, observation)
    db_session.commit()
    assert first_event is not None
    assert first_event.anomaly_type == "confirmed_particulate_spike"
    assert db_session.query(AnomalyEvent).count() == 1

    second_event = evaluate_and_persist_anomaly(db_session, observation)
    db_session.commit()
    assert second_event is not None
    assert db_session.query(AnomalyEvent).count() == 1

def test_stale_data_state_calculated_correctly(db_session):
    old_timestamp = datetime.now(timezone.utc) - timedelta(hours=3)
    observation = Observation(
        station_name="Baramati MIDC",
        latitude=18.1970,
        longitude=74.6145,
        observation_timestamp=old_timestamp,
        ingestion_timestamp=old_timestamp,
        pm25=50.0,
        pm10=90.0,
        no2=30.0,
        so2=10.0,
        co=0.9,
        o3=25.0,
        aqi=140,
        freshness_status="LIVE",
    )
    db_session.add(observation)
    db_session.commit()

    update_freshness_statuses(db_session)
    db_session.commit()

    refreshed = (
        db_session.query(Observation)
        .filter(Observation.station_name == "Baramati MIDC")
        .first()
    )
    assert refreshed is not None
    assert refreshed.freshness_status == "STALE"


def test_open_meteo_carbon_monoxide_always_converts_ug_to_mg():
    base = {
        "us_aqi": 50,
        "pm2_5": 10.0,
        "pm10": 20.0,
        "nitrogen_dioxide": 5.0,
        "sulphur_dioxide": 2.0,
        "ozone": 15.0,
    }
    high = validate_and_normalize_measurement({**base, "carbon_monoxide": 650.0})
    low = validate_and_normalize_measurement({**base, "carbon_monoxide": 10.0})
    assert high["co"] == 0.65
    assert low["co"] == 0.01
