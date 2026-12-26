from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.services.anomaly_service import (
    _exceeded_parameters,
    _confirmed_parameters,
)


def observation(**overrides):
    values = {
        "pm25": 10.0,
        "pm10": 20.0,
        "station_name": "Baramati Central",
        "observation_timestamp": datetime(2026, 12, 26, 8, tzinfo=timezone.utc),
        "quality_status": "VALID",
        "freshness_status": "LIVE",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeQuery:
    def __init__(self, result):
        self.result = result

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return self.result


class FakeDB:
    def __init__(self, previous):
        self.previous = previous

    def query(self, model):
        return FakeQuery(self.previous)


def test_missing_pollutants_are_not_treated_as_zero_or_spikes():
    current = observation(pm25=None, pm10=None)
    assert _exceeded_parameters(current) == {}


def test_only_values_above_conservative_screening_threshold_are_candidates():
    current = observation(pm25=221, pm10=400)
    assert _exceeded_parameters(current) == {"pm25": 221.0}


def test_spike_requires_same_pollutant_in_previous_observation():
    current = observation(pm25=250, pm10=50)
    previous = observation(
        pm25=240,
        pm10=50,
        observation_timestamp=current.observation_timestamp - timedelta(hours=1),
    )
    assert _previous_observation_confirms(
        FakeDB(previous), current, {"pm25": 250.0}
    )


def test_different_previous_pollutant_does_not_confirm_spike():
    current = observation(pm25=250, pm10=50)
    previous = observation(
        pm25=50,
        pm10=450,
        observation_timestamp=current.observation_timestamp - timedelta(hours=1),
    )
    assert not _previous_observation_confirms(
        FakeDB(previous), current, {"pm25": 250.0}
    )


def test_old_previous_observation_does_not_confirm_spike():
    current = observation(pm25=250)
    previous = observation(
        pm25=240,
        observation_timestamp=current.observation_timestamp - timedelta(hours=3),
    )
    assert not _previous_observation_confirms(
        FakeDB(previous), current, {"pm25": 250.0}
    )


def test_suspicious_previous_observation_does_not_confirm_spike():
    current = observation(pm25=250)
    previous = observation(
        pm25=240,
        quality_status="SUSPICIOUS",
        observation_timestamp=current.observation_timestamp - timedelta(hours=1),
    )
    assert not _previous_observation_confirms(
        FakeDB(previous), current, {"pm25": 250.0}
    )

def test_only_pollutants_confirmed_twice_are_included_in_alert():
    current = observation(pm25=250, pm10=450)
    previous = observation(
        pm25=240,
        pm10=100,
        observation_timestamp=current.observation_timestamp - timedelta(hours=1),
    )
    assert _confirmed_parameters(
        FakeDB(previous), current, {"pm25": 250.0, "pm10": 450.0}
    ) == ["pm25"]
