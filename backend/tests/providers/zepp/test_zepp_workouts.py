"""Fixture-based tests for ZeppWorkouts (fixtures follow the Zepp Web API reference; no live calls)."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models import EventRecord
from app.schemas.enums import WorkoutType
from app.schemas.providers.zepp import ZeppSportJSON
from app.services.providers.zepp.oauth import ZeppOAuth
from app.services.providers.zepp.workouts import ZeppWorkouts, decode_heart_rate
from tests.factories import UserFactory

# Payloads follow the Zepp Web API reference (`/users/-/sports`, `/users/-/sportDetail`).
SPORTS = {
    "items": [
        {
            "trackId": "1496744715",
            "startTime": 1496744715,
            "endTime": 1496748315,
            "sportTime": 3500,
            "distance": 10120.5,
            "calories": 640.0,
            "averagePace": 2.9,
            "averageStepFrequency": 168,
            "averageStrideLength": 105,
            "averageHeartRate": 152,
            "altitudeAscend": 64,
            "altitudeDescend": 60,
            "device": "AMAZFIT_SPORTS_WATCH2",
            "deviceName": '{"zh-CN":"Amazfit智能运动手表2","en-WW":"Amazfit Sports Watch 2"}',
            "type": "OUTDOOR_RUN",
        }
    ]
}
DETAIL = {
    "trackId": "1496744715",
    "startTime": 1496744715,
    "heartRate": "11,140;,10;7,15;4,10;,-5;3,0",
    "kilometerPace": "0,263,wx4ey4yqd7zt,130,79,264;1,157,wx4ey4457nym,208,82,421",
}


@pytest.fixture
def workouts() -> ZeppWorkouts:
    oauth = ZeppOAuth(
        user_repo=MagicMock(),
        connection_repo=MagicMock(),
        provider_name="zepp",
        api_base_url="https://api-open.huami.com",
    )
    return ZeppWorkouts(
        workout_repo=MagicMock(),
        connection_repo=MagicMock(),
        provider_name="zepp",
        api_base_url="https://api-open.huami.com",
        oauth=oauth,
    )


def test_decode_heart_rate_applies_deltas_and_empty_dt_means_one_second() -> None:
    samples = decode_heart_rate(DETAIL["startTime"], DETAIL["heartRate"])

    assert [bpm for _, bpm in samples] == [140, 150, 165, 175, 170, 170]
    start = DETAIL["startTime"]
    assert [int(ts.timestamp()) - start for ts, _ in samples] == [11, 12, 19, 23, 24, 27]


def test_decode_heart_rate_drops_zero_readings_and_handles_missing_series() -> None:
    assert [bpm for _, bpm in decode_heart_rate(0, "1,70;1,-70;1,5")] == [70, 5]
    assert decode_heart_rate(0, None) == []


def test_normalize_workout_maps_run_with_hr(workouts: ZeppWorkouts) -> None:
    raw = ZeppSportJSON(**SPORTS["items"][0])
    hr_series = decode_heart_rate(DETAIL["startTime"], DETAIL["heartRate"])

    record, detail = workouts._normalize_workout(raw, uuid4(), hr_series)

    assert record.type == WorkoutType.RUNNING.value
    assert record.source == "zepp"
    assert record.external_id == "1496744715"
    assert record.device_model == "Amazfit Sports Watch 2"
    assert record.duration_seconds == 3600
    assert record.start_datetime == datetime.fromtimestamp(1496744715, tz=timezone.utc)
    assert detail.heart_rate_avg == 152
    assert detail.heart_rate_max == 175
    assert detail.distance == 10120.5
    assert detail.moving_time_seconds == 3500
    assert detail.total_elevation_gain == 64


def test_normalize_workout_without_hr_sensor_or_unknown_type(workouts: ZeppWorkouts) -> None:
    item = {**SPORTS["items"][0], "type": "SOMETHING_NEW", "deviceName": None}
    del item["averageHeartRate"]

    record, detail = workouts._normalize_workout(ZeppSportJSON(**item), uuid4())

    assert record.type == WorkoutType.OTHER.value
    assert record.device_model == "AMAZFIT_SPORTS_WATCH2"
    assert detail.heart_rate_avg is None
    assert detail.heart_rate_max is None


def test_load_data_saves_workout_with_hr(workouts: ZeppWorkouts, db: Session) -> None:
    user = UserFactory()

    def fake_request(_db: Session, _user_id: object, endpoint: str, **kwargs: object) -> dict:
        if endpoint == "/users/-/sports":
            assert kwargs["params"]["sportCategory"] == "all"
            return SPORTS
        assert endpoint == "/users/-/sportDetail"
        assert kwargs["params"] == {"trackId": "1496744715", "device": "AMAZFIT_SPORTS_WATCH2"}
        return DETAIL

    with patch.object(ZeppWorkouts, "_make_api_request", side_effect=fake_request):
        count = workouts.load_data(db, user.id, start_date="2017-06-01T00:00:00Z", end_date="2017-06-10T00:00:00Z")

    assert count == 1
    record = db.query(EventRecord).filter(EventRecord.external_id == "1496744715").one()
    assert record.external_id == "1496744715"
    assert record.workout_detail.heart_rate_max == 175


def test_load_data_keeps_workout_when_detail_call_fails(workouts: ZeppWorkouts, db: Session) -> None:
    user = UserFactory()

    def fake_request(_db: Session, _user_id: object, endpoint: str, **_kwargs: object) -> dict:
        if endpoint == "/users/-/sports":
            return SPORTS
        raise RuntimeError("detail unavailable")

    with patch.object(ZeppWorkouts, "_make_api_request", side_effect=fake_request):
        count = workouts.load_data(db, user.id)

    assert count == 1
    record = db.query(EventRecord).filter(EventRecord.external_id == "1496744715").one()
    assert record.workout_detail.heart_rate_avg == 152
    assert record.workout_detail.heart_rate_max is None


def test_load_data_skips_malformed_item_and_saves_the_rest(workouts: ZeppWorkouts, db: Session) -> None:
    user = UserFactory()
    sports = {"items": [{"trackId": "broken"}, *SPORTS["items"]]}

    def fake_request(_db: Session, _user_id: object, endpoint: str, **_kwargs: object) -> dict:
        return sports if endpoint == "/users/-/sports" else DETAIL

    with patch.object(ZeppWorkouts, "_make_api_request", side_effect=fake_request):
        count = workouts.load_data(db, user.id)

    assert count == 1
    assert db.query(EventRecord).filter(EventRecord.external_id == "1496744715").one()
