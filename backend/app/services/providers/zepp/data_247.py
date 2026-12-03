"""Zepp 24/7 data: sleep, continuous HR, resting HR (PAI summary) and steps.

HRV is not in Zepp's public API reference, so it is not synced.
"""

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, NoReturn
from uuid import UUID, uuid4

from app.config import settings
from app.database import DbSession
from app.repositories import UserConnectionRepository
from app.schemas.enums import SeriesType, daily_total_flag
from app.schemas.model_crud.activities import EventRecordCreate, EventRecordDetailCreate, TimeSeriesSampleCreate
from app.services.event_record_service import event_record_service
from app.services.providers.api_client import make_authenticated_request
from app.services.providers.templates.base_247_data import Base247DataTemplate
from app.services.timeseries_service import timeseries_service
from app.utils.dates import parse_datetime_or_default
from app.utils.sentry_helpers import log_and_capture_error

CHUNK_DAYS = 7
DEFAULT_WINDOW = timedelta(days=7)
_TWO_DAY_MINUTES = 2880


def _midnight(day: str) -> datetime:
    return datetime.combine(datetime.fromisoformat(day[:10]).date(), time.min, tzinfo=timezone.utc)


class Zepp247Data(Base247DataTemplate):
    """Zepp implementation of the 24/7 template; sync runs through `load_and_save_all`."""

    def __init__(self, provider_name: str, api_base_url: str, oauth: Any) -> None:
        super().__init__(provider_name, api_base_url, oauth)
        self.connection_repo = UserConnectionRepository()

    def _fetch(
        self, db: DbSession, user_id: UUID, endpoint: str, start: datetime, end: datetime, **params: str
    ) -> list[dict[str, Any]]:
        """Fetch `items` over [start, end] in CHUNK_DAYS windows (Zepp documents no range cap)."""
        items: list[dict[str, Any]] = []
        cursor = start
        while cursor <= end:
            chunk_end = min(cursor + timedelta(days=CHUNK_DAYS - 1), end)
            response = make_authenticated_request(
                db=db,
                user_id=user_id,
                connection_repo=self.connection_repo,
                oauth=self.oauth,
                api_base_url=self.api_base_url,
                provider_name=self.provider_name,
                endpoint=endpoint,
                method="GET",
                params={"startDate": cursor.strftime("%Y-%m-%d"), "endDate": chunk_end.strftime("%Y-%m-%d"), **params},
            )
            items.extend(response.get("items", []))
            cursor = chunk_end + timedelta(days=1)
        return items

    def _write_series(
        self, db: DbSession, user_id: UUID, series_type: SeriesType, rows: list[tuple[datetime, float]], daily: bool
    ) -> Any:
        samples = [
            TimeSeriesSampleCreate(
                id=uuid4(),
                user_id=user_id,
                source=self.provider_name,
                recorded_at=recorded_at,
                value=Decimal(str(value)),
                series_type=series_type,
                is_daily_total=daily_total_flag(series_type, is_daily=daily),
            )
            for recorded_at, value in rows
        ]
        return timeseries_service.bulk_create_samples(db, samples) if samples else 0

    def save_sleep(self, db: DbSession, user_id: UUID, start: datetime, end: datetime) -> int:
        saved = 0
        for item in self._fetch(db, user_id, "/users/-/sleep", start, end, interval="daily"):
            # Amazfit: minute index over two days (0 = midnight of the day before `date`); Mi Fit: epoch seconds.
            origin = _midnight(item["date"]) - timedelta(days=1)

            def at(value: int) -> datetime:
                if value > _TWO_DAY_MINUTES:
                    return datetime.fromtimestamp(value, tz=timezone.utc)
                return origin + timedelta(minutes=value)

            start_dt, end_dt = at(item["start"]), at(item["stop"])
            deep, light, awake = item["deepSleepTime"], item["shallowSleepTime"], item["wakeTime"]
            if end_dt <= start_dt or deep + light == 0:
                continue
            sleep_id = uuid4()
            record = EventRecordCreate(
                id=sleep_id,
                category="sleep",
                type="sleep_session",
                source_name="Zepp",
                duration_seconds=int((end_dt - start_dt).total_seconds()),
                start_datetime=start_dt,
                end_datetime=end_dt,
                external_id=item["date"],
                source=self.provider_name,
                user_id=user_id,
            )
            detail = EventRecordDetailCreate(
                record_id=sleep_id,
                sleep_total_duration_minutes=deep + light,
                sleep_time_in_bed_minutes=deep + light + awake,
                sleep_deep_minutes=deep,
                sleep_light_minutes=light,
                sleep_awake_minutes=awake,
                sleep_efficiency_score=Decimal(item["sleepScore"]) if item.get("sleepScore") is not None else None,
                is_nap=False,
            )
            event_record_service.create_or_merge_sleep(db, user_id, record, detail, settings.sleep_end_gap_minutes)
            saved += 1
        return saved

    def save_heart_rate(self, db: DbSession, user_id: UUID, start: datetime, end: datetime) -> Any:
        items = self._fetch(db, user_id, "/users/-/heartrates", start, end, type="AUTO", timezone="UTC")
        rows = [
            (datetime.fromtimestamp(i["timestamp"], tz=timezone.utc), i["heartRateData"])
            for i in items
            if i["heartRateData"] > 0
        ]
        return self._write_series(db, user_id, SeriesType.heart_rate, rows, daily=False)

    def save_resting_heart_rate(self, db: DbSession, user_id: UUID, start: datetime, end: datetime) -> Any:
        items = self._fetch(db, user_id, "/users/-/openData/PaiSummary", start, end)
        rows = [(_midnight(i["calendarDay"]), i["restHr"]) for i in items if i.get("restHr")]
        return self._write_series(db, user_id, SeriesType.resting_heart_rate, rows, daily=True)

    def save_steps(self, db: DbSession, user_id: UUID, start: datetime, end: datetime) -> Any:
        items = self._fetch(db, user_id, "/users/-/activities", start, end, interval="daily")
        rows = [(_midnight(i["date"]), i["steps"]) for i in items]
        return self._write_series(db, user_id, SeriesType.steps, rows, daily=True)

    def load_and_save_all(
        self,
        db: DbSession,
        user_id: UUID,
        start_time: datetime | str | None = None,
        end_time: datetime | str | None = None,
        is_first_sync: bool = False,
    ) -> dict[str, Any]:
        """Sync-task entry point; each data type runs on its own so one failure keeps the rest."""
        end = parse_datetime_or_default(end_time, datetime.now(timezone.utc))
        start = parse_datetime_or_default(start_time, end - DEFAULT_WINDOW)
        enabled = {t.strip() for t in settings.zepp_247_data_types.split(",")}
        savers = {
            "sleep": self.save_sleep,
            "heart_rate": self.save_heart_rate,
            "resting_heart_rate": self.save_resting_heart_rate,
            "steps": self.save_steps,
        }
        results: dict[str, Any] = {}
        for name, save in savers.items():
            if name not in enabled:
                continue
            try:
                results[name] = save(db, user_id, start, end)
            except Exception as exc:
                results[name] = 0
                db.rollback()
                log_and_capture_error(
                    exc,
                    self.logger,
                    f"Zepp {name} sync failed: {exc}",
                    extra={"provider": "zepp", "data_type": name, "user_id": str(user_id)},
                )
        return results

    # The template's single-domain hooks are unused: this provider syncs through load_and_save_all().

    def _unsupported(self, feature: str) -> NoReturn:
        raise NotImplementedError(f"Zepp 24/7 data uses load_and_save_all(); {feature} is not used")

    def get_sleep_data(self, db: DbSession, user_id: UUID, start_time: datetime, end_time: datetime) -> list[dict]:
        self._unsupported("get_sleep_data")

    def normalize_sleep(self, raw_sleep: dict[str, Any], user_id: UUID) -> dict[str, Any]:
        self._unsupported("normalize_sleep")

    def get_recovery_data(self, db: DbSession, user_id: UUID, start_time: datetime, end_time: datetime) -> list[dict]:
        self._unsupported("get_recovery_data")

    def normalize_recovery(self, raw_recovery: dict[str, Any], user_id: UUID) -> dict[str, Any]:
        self._unsupported("normalize_recovery")

    def get_activity_samples(
        self, db: DbSession, user_id: UUID, start_time: datetime, end_time: datetime
    ) -> list[dict]:
        self._unsupported("get_activity_samples")

    def normalize_activity_samples(self, raw_samples: list[dict], user_id: UUID) -> dict[str, list[dict]]:
        self._unsupported("normalize_activity_samples")

    def get_daily_activity_statistics(
        self, db: DbSession, user_id: UUID, start_date: datetime, end_date: datetime
    ) -> list[dict]:
        self._unsupported("get_daily_activity_statistics")

    def normalize_daily_activity(self, raw_stats: dict[str, Any], user_id: UUID) -> dict[str, Any]:
        self._unsupported("normalize_daily_activity")
