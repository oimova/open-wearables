import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from pydantic import ValidationError

from app.config import settings
from app.constants.workout_types import get_unified_zepp_workout_type
from app.database import DbSession
from app.schemas.enums import SeriesType
from app.schemas.model_crud.activities import (
    EventRecordCreate,
    EventRecordDetailCreate,
    EventRecordMetrics,
    TimeSeriesSampleCreate,
)
from app.schemas.providers.zepp import ZeppSportDetailJSON, ZeppSportJSON
from app.services.event_record_service import event_record_service
from app.services.providers.templates.base_workouts import BaseWorkoutsTemplate
from app.services.timeseries_service import timeseries_service
from app.utils.sentry_helpers import log_and_capture_error
from app.utils.structured_logging import log_structured

DEFAULT_LOOKBACK_DAYS = 30


def decode_heart_rate(start_time: int, encoded: str | None) -> list[tuple[datetime, int]]:
    """Decode Zepp's delta-encoded sportDetail `heartRate` into (timestamp, bpm) samples.

    Format: "dt,dHR;dt,dHR;..." where each entry is a delta from the previous one (the first from
    `start_time` and 0 bpm) and an empty `dt` means 1 second. Zero readings are dropped.
    """
    samples: list[tuple[datetime, int]] = []
    ts, bpm = start_time, 0
    for entry in filter(None, (encoded or "").split(";")):
        dt, _, dhr = entry.partition(",")
        ts += int(dt) if dt else 1
        bpm += int(dhr) if dhr else 0
        if bpm > 0:
            samples.append((datetime.fromtimestamp(ts, tz=timezone.utc), bpm))
    return samples


def _to_datetime(value: Any, default: datetime) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    return default


class ZeppWorkouts(BaseWorkoutsTemplate):
    """Zepp implementation of workouts template: `/sports` list + `/sportDetail` for the HR series."""

    def get_workouts(
        self,
        db: DbSession,
        user_id: UUID,
        start_date: datetime,
        end_date: datetime,
    ) -> list[Any]:
        # `sportCategory` defaults to run-only, so always ask for all.
        params = {
            "startDate": start_date.strftime("%Y-%m-%d"),
            "endDate": end_date.strftime("%Y-%m-%d"),
            "sportCategory": "all",
            "timezone": "UTC",
        }
        response = self._make_api_request(db, user_id, "/users/-/sports", params=params)
        return response.get("items", [])

    def get_workout_detail(self, db: DbSession, user_id: UUID, track_id: str, device: str) -> dict:
        return self._make_api_request(
            db, user_id, "/users/-/sportDetail", params={"trackId": track_id, "device": device}
        )

    def get_workouts_from_api(self, db: DbSession, user_id: UUID, **kwargs: Any) -> Any:
        now = datetime.now(timezone.utc)
        start = _to_datetime(kwargs.get("start_date"), now - timedelta(days=DEFAULT_LOOKBACK_DAYS))
        return {"items": self.get_workouts(db, user_id, start, _to_datetime(kwargs.get("end_date"), now))}

    def _build_metrics(self, raw: ZeppSportJSON, hr_series: list[tuple[datetime, int]]) -> EventRecordMetrics:
        metrics: EventRecordMetrics = {"moving_time_seconds": raw.sportTime}
        if raw.averageHeartRate is not None:
            metrics["heart_rate_avg"] = Decimal(str(raw.averageHeartRate))
        if hr_series:
            metrics["heart_rate_max"] = max(bpm for _, bpm in hr_series)
        if raw.distance is not None:
            metrics["distance"] = Decimal(str(raw.distance))
        if raw.calories is not None:
            metrics["energy_burned"] = Decimal(str(raw.calories))
        if raw.altitudeAscend is not None:
            metrics["total_elevation_gain"] = Decimal(str(raw.altitudeAscend))
        if raw.averageStepFrequency is not None:
            metrics["average_cadence"] = Decimal(str(raw.averageStepFrequency))
        return metrics

    def _device_name(self, raw: ZeppSportJSON) -> str | None:
        """`deviceName` is a JSON map of locale -> name; prefer English, fall back to the device code."""
        try:
            names = json.loads(raw.deviceName or "{}")
        except ValueError:
            names = {}
        return names.get("en-WW") or raw.device

    def _normalize_workout(
        self,
        raw_workout: ZeppSportJSON,
        user_id: UUID,
        hr_series: list[tuple[datetime, int]] | None = None,
    ) -> tuple[EventRecordCreate, EventRecordDetailCreate]:
        workout_id = uuid4()
        device_name = self._device_name(raw_workout)

        record = EventRecordCreate(
            category="workout",
            type=get_unified_zepp_workout_type(raw_workout.type).value,
            source_name=device_name or "Zepp",
            device_model=device_name,
            duration_seconds=raw_workout.endTime - raw_workout.startTime,
            start_datetime=datetime.fromtimestamp(raw_workout.startTime, tz=timezone.utc),
            end_datetime=datetime.fromtimestamp(raw_workout.endTime, tz=timezone.utc),
            id=workout_id,
            external_id=raw_workout.trackId,
            source=self.provider_name,
            user_id=user_id,
        )
        detail = EventRecordDetailCreate(record_id=workout_id, **self._build_metrics(raw_workout, hr_series or []))
        return record, detail

    def _fetch_hr_series(self, db: DbSession, user_id: UUID, raw: ZeppSportJSON) -> list[tuple[datetime, int]]:
        """HR series from sportDetail; a failed detail call only costs max HR and samples, not the workout."""
        try:
            detail = ZeppSportDetailJSON(**self.get_workout_detail(db, user_id, raw.trackId, raw.device or ""))
            return decode_heart_rate(detail.startTime, detail.heartRate)
        except Exception as exc:
            log_and_capture_error(
                exc,
                self.logger,
                "Failed to fetch Zepp sport detail, skipping HR series",
                extra={"track_id": raw.trackId},
            )
            return []

    def _ingest_hr_samples(
        self,
        db: DbSession,
        user_id: UUID,
        record: EventRecordCreate,
        hr_series: list[tuple[datetime, int]],
    ) -> None:
        """Persist the HR series as timeseries samples, flag-gated and failure-isolated (like Strava streams)."""
        if not settings.ingest_workout_samples or not hr_series:
            return
        samples = [
            TimeSeriesSampleCreate(
                id=uuid4(),
                user_id=user_id,
                source=self.provider_name,
                device_model=record.device_model,
                recorded_at=ts,
                value=Decimal(bpm),
                series_type=SeriesType.heart_rate,
            )
            for ts, bpm in hr_series
        ]
        nested = db.begin_nested()
        try:
            timeseries_service.bulk_create_samples(db, samples)
            nested.commit()
        except Exception as exc:
            nested.rollback()
            log_and_capture_error(
                exc,
                self.logger,
                "Zepp HR sample ingestion failed; continuing",
                extra={"track_id": record.external_id, "sample_count": len(samples)},
            )

    def load_data(self, db: DbSession, user_id: UUID, **kwargs: Any) -> int:
        now = datetime.now(timezone.utc)
        start = _to_datetime(kwargs.get("start_date"), now - timedelta(days=DEFAULT_LOOKBACK_DAYS))
        end = _to_datetime(kwargs.get("end_date"), now)

        count = 0
        for item in self.get_workouts(db, user_id, start, end):
            try:
                raw = ZeppSportJSON(**item)
            except ValidationError as exc:
                log_structured(
                    self.logger,
                    "warning",
                    "Failed to parse Zepp sport item",
                    provider="zepp",
                    action="zepp_parse_error",
                    user_id=str(user_id),
                    error=str(exc),
                )
                continue
            hr_series = self._fetch_hr_series(db, user_id, raw)
            record, detail = self._normalize_workout(raw, user_id, hr_series)
            created_record = event_record_service.create(db, record)
            event_record_service.create_detail(db, detail.model_copy(update={"record_id": created_record.id}))
            self._ingest_hr_samples(db, user_id, record, hr_series)
            count += 1
        return count
