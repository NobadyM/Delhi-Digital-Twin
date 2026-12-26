from app.models import Observation
from app.ml.forecaster import generate_forecasts_for_observation


def test_repeated_get_does_not_create_observations(client, seed_stations, db_session):
    initial_count = db_session.query(Observation).count()
    assert initial_count == 5

    for _ in range(5):
        assert client.get("/api/live").status_code == 200
    for _ in range(5):
        assert client.get("/api/map-data").status_code == 200

    assert db_session.query(Observation).count() == initial_count


def test_unchanged_database_records_produce_identical_responses(client, seed_stations):
    assert client.get("/api/live").json() == client.get("/api/live").json()
    assert client.get("/api/map-data").json() == client.get("/api/map-data").json()


def test_repeated_forecast_requests_return_stored_forecast(client, seed_stations, db_session):
    central_obs = (
        db_session.query(Observation)
        .filter(Observation.station_name == "Baramati Central")
        .first()
    )
    forecasts = generate_forecasts_for_observation(central_obs)
    for forecast in forecasts:
        db_session.add(forecast)
    db_session.commit()

    res1 = client.get("/api/forecasts?station=Baramati+Central").json()
    res2 = client.get("/api/forecasts?station=Baramati+Central").json()

    assert len(res1) == 4
    assert res1 == res2
    assert res1[0]["forecast_horizon_hours"] == 6
    assert "predicted_aqi" in res1[0]
    assert "confidence_lower" in res1[0]


def test_legacy_contracts_compatibility(client, seed_stations):
    live_res = client.get("/api/live")
    assert live_res.status_code == 200
    live_data = live_res.json()
    assert live_data["status"] == "success"
    assert live_data["location"]["name"] in {
        "Baramati Central", "Baramati Railway Area", "Baramati MIDC",
        "Baramati Bhigwan Road", "Baramati Airport Area",
    }
    assert "aqi" in live_data
    assert live_data["aqi_scale"] == "US AQI"
    assert "pollutants" in live_data
    for pollutant in ["PM2.5", "PM10", "NO2", "SO2", "CO", "O3"]:
        assert pollutant in live_data["pollutants"]
    assert "is_anomaly" in live_data
    assert "anomaly_score" in live_data
    assert "measurement_timestamp" in live_data

    map_res = client.get("/api/map-data")
    assert map_res.status_code == 200
    map_data = map_res.json()
    assert map_data["status"] == "success"
    assert map_data["monitored_locations"] == 5
    assert len(map_data["locations"]) == 5
    assert all("hotspot_rank" in loc for loc in map_data["locations"])
    assert all("relative_to_average_percent" in loc for loc in map_data["locations"])
    assert all("hotspot" in loc for loc in map_data["locations"])
    assert all(loc["prediction"] is None for loc in map_data["locations"])

    pred_res = client.post(
        "/api/predict",
        json={"PM2_5": 85.0, "PM10": 150.0, "NO2": 32.0, "SO2": 14.0, "CO": 1.2, "O3": 28.0},
    )
    assert pred_res.status_code == 503
    assert "Baramati-validated" in pred_res.json()["detail"]


def test_health_and_model_status_endpoints(client, seed_stations):
    health = client.get("/api/health")
    assert health.status_code == 200
    health_data = health.json()
    assert health_data["database_connected"] is True
    assert health_data["active_stations_count"] == 5
    assert health_data["data_freshness"] == "LIVE"

    status = client.get("/api/model/status")
    assert status.status_code == 200
    status_data = status.json()
    assert "Isolation Forest" in status_data["algorithm"]
    assert status_data["is_loaded"] is False
    assert status_data["features"] == ["PM2.5", "PM10", "NO2", "CO", "OZONE"]
