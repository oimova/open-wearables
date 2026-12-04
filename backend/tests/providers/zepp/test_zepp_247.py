"""Fixture-based tests for Zepp 24/7 data and the push webhook (no live calls)."""

import base64
from collections.abc import Callable, Generator
from datetime import datetime, timezone
from typing import Any
from unittest.mock import MagicMock, patch
from urllib.parse import quote
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import EventRecord
from app.schemas.enums import SeriesType
from app.services.providers.zepp.data_247 import Zepp247Data
from app.services.providers.zepp.webhook_handler import ZeppWebhookHandler
from tests.factories import UserFactory
from tests.providers.zepp.fixtures import ACTIVITIES, HEARTRATES, PAI_SUMMARY, SLEEP

RESPONSES = {
    "/users/-/sleep": SLEEP,
    "/users/-/heartrates": HEARTRATES,
    "/users/-/openData/PaiSummary": PAI_SUMMARY,
    "/users/-/activities": ACTIVITIES,
}
START = datetime(2016, 8, 1, tzinfo=timezone.utc)
END = datetime(2016, 8, 2, tzinfo=timezone.utc)


@pytest.fixture
def data_247() -> Zepp247Data:
    return Zepp247Data(provider_name="zepp", api_base_url="https://api-open.huami.com", oauth=MagicMock())


@pytest.fixture
def zepp_api() -> Generator[MagicMock, None, None]:
    with patch(
        "app.services.providers.zepp.data_247.make_authenticated_request",
        side_effect=lambda **kw: RESPONSES[kw["endpoint"]],
    ) as mock:
        yield mock


def _saved_samples(data_247: Zepp247Data, save: Callable[..., Any], db: Session) -> list:
    with patch("app.services.providers.zepp.data_247.timeseries_service.bulk_create_samples") as bulk:
        save(db, uuid4(), START, END)
    return bulk.call_args.args[1]


@pytest.mark.usefixtures("zepp_api")
def test_save_sleep_decodes_minute_index_window_and_stages(data_247: Zepp247Data, db: Session) -> None:
    user = UserFactory()

    assert data_247.save_sleep(db, user.id, START, END) == 1

    record = (
        db.query(EventRecord).filter(EventRecord.external_id == "2016-08-01", EventRecord.category == "sleep").one()
    )
    assert record.start_datetime == datetime(2016, 7, 31, 23, 0, tzinfo=timezone.utc)
    assert record.end_datetime == datetime(2016, 8, 1, 7, 0, tzinfo=timezone.utc)
    detail = record.sleep_detail
    assert (detail.sleep_deep_minutes, detail.sleep_light_minutes, detail.sleep_awake_minutes) == (155, 322, 3)
    assert detail.sleep_total_duration_minutes == 477
    assert detail.sleep_time_in_bed_minutes == 480


@pytest.mark.usefixtures("zepp_api")
def test_resting_hr_comes_from_pai_summary_and_skips_zero(data_247: Zepp247Data, db: Session) -> None:
    samples = _saved_samples(data_247, data_247.save_resting_heart_rate, db)

    assert [(s.series_type, int(s.value), s.recorded_at) for s in samples] == [
        (SeriesType.resting_heart_rate, 52, START)
    ]


@pytest.mark.usefixtures("zepp_api")
def test_heart_rate_drops_empty_minutes_and_steps_are_daily(data_247: Zepp247Data, db: Session) -> None:
    hr = _saved_samples(data_247, data_247.save_heart_rate, db)
    steps = _saved_samples(data_247, data_247.save_steps, db)

    assert [(s.series_type, int(s.value)) for s in hr] == [(SeriesType.heart_rate, 60)]
    assert [(s.series_type, int(s.value), s.is_daily_total) for s in steps] == [(SeriesType.steps, 5000, True)]


@pytest.mark.usefixtures("zepp_api")
def test_load_and_save_all_skips_disabled_types_and_isolates_failures(data_247: Zepp247Data, db: Session) -> None:
    with (
        patch("app.services.providers.zepp.data_247.settings.zepp_247_data_types", "steps,resting_heart_rate"),
        patch.object(Zepp247Data, "save_steps", side_effect=RuntimeError("scope not granted")),
        patch.object(Zepp247Data, "save_resting_heart_rate", return_value=1),
    ):
        results = data_247.load_and_save_all(db, uuid4(), start_time=START, end_time=END)

    assert results == {"resting_heart_rate": 1, "steps": 0}


@pytest.fixture
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _signature(key: rsa.RSAPrivateKey, body: bytes) -> str:
    return quote(base64.b64encode(key.sign(body, padding.PKCS1v15(), hashes.SHA1())).decode(), safe="")


def _handler() -> ZeppWebhookHandler:
    handler = ZeppWebhookHandler(workouts=MagicMock(), data_247=MagicMock())
    handler.connection_repo = MagicMock()
    return handler


def test_verify_signature_accepts_only_huami_rsa_sha1(signing_key: rsa.RSAPrivateKey) -> None:
    pem = signing_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    body = b'[{"userId":"1","eventType":"activityDataUpdated","eventTime":1}]'
    request = MagicMock(headers={"Huami-Signature": _signature(signing_key, body)})

    with patch("app.services.providers.zepp.webhook_handler.settings.zepp_webhook_public_key", pem.decode()):
        handler = _handler()
        assert handler.verify_signature(request, body)
        assert not handler.verify_signature(request, body + b" ")
        assert not handler.verify_signature(MagicMock(headers={}), body)


def test_verify_signature_rejects_everything_without_configured_key() -> None:
    request = MagicMock(headers={"Huami-Signature": "abc"})
    assert not _handler().verify_signature(request, b"[]")


def test_parse_payload_requires_event_array() -> None:
    assert _handler().parse_payload(b'[{"userId":"1"}]') == {"events": [{"userId": "1"}]}
    with pytest.raises(HTTPException):
        _handler().parse_payload(b'{"userId":"1"}')


def test_process_payload_resyncs_workouts_and_24_7_for_the_touched_day() -> None:
    handler = _handler()
    user_id = uuid4()
    handler.connection_repo.get_by_provider_user_id.return_value = MagicMock(user_id=user_id)
    event = {
        "userId": "1000000296",
        "eventType": "activityDataUpdated",
        "eventTime": 1470100000,
        "resourceTime": 1470038400,
    }

    result = handler.process_payload(MagicMock(), {"events": [event]}, "trace")

    assert result["status"] == "saved"
    kwargs = handler.workouts.load_data.call_args.kwargs
    assert (kwargs["start_date"], kwargs["end_date"]) == (
        datetime(2016, 7, 31, 8, tzinfo=timezone.utc),
        datetime(2016, 8, 2, 8, tzinfo=timezone.utc),
    )
    handler.data_247.load_and_save_all.assert_called_once()


def test_process_payload_ignores_unrelated_events_and_unknown_users() -> None:
    handler = _handler()
    ignored = {"userId": "1", "eventType": "userNotificationStateChange", "eventTime": 1}
    assert handler.process_payload(MagicMock(), {"events": [ignored]}, "t")["status"] == "ignored"

    handler.connection_repo.get_by_provider_user_id.return_value = None
    unknown = {"userId": "2", "eventType": "activityDataUpdated", "eventTime": 1}
    assert handler.process_payload(MagicMock(), {"events": [unknown]}, "t")["status"] == "user_not_found"
    handler.workouts.load_data.assert_not_called()
