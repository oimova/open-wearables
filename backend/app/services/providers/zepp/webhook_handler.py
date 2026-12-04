"""Zepp push-subscription handler (invite-only partner feature).

Zepp posts a JSON array of events `{userId, eventType, eventTime, resourceTime, data}` that carry no
activity data: for a data event we re-read the touched day over REST. The body is signed with
RSA-SHA1 in the `Huami-Signature` header (URL-encoded base64).
"""

import base64
import json
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import unquote
from uuid import uuid4

from celery import current_app as celery_app
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from fastapi import HTTPException, Request

from app.config import settings
from app.database import DbSession
from app.repositories import UserConnectionRepository
from app.services.providers.templates.base_webhook_handler import BaseWebhookHandler
from app.services.providers.zepp.data_247 import Zepp247Data
from app.services.providers.zepp.workouts import ZeppWorkouts
from app.services.raw_payload_storage import store_raw_payload

# New workout/day data, and the athlete waking up (sleep session is complete).
SYNC_EVENT_TYPES = ("activityDataUpdated", "physicalActivityStateChange")

_PROCESS_PUSH_TASK = "app.integrations.celery.tasks.webhook_push_task.process_webhook_push"


class ZeppWebhookHandler(BaseWebhookHandler):
    def __init__(self, workouts: ZeppWorkouts, data_247: Zepp247Data) -> None:
        super().__init__("zepp")
        self.workouts = workouts
        self.data_247 = data_247
        self.connection_repo = UserConnectionRepository()

    def extract_user_id(self, payload: dict[str, Any]) -> str | None:
        events = payload.get("events") or [{}]
        user_id = events[0].get("userId")
        return str(user_id) if user_id is not None else None

    def verify_signature(self, request: Request, body: bytes) -> bool:
        pem = settings.zepp_webhook_public_key
        signature = request.headers.get("Huami-Signature")
        if not pem or not signature:
            return False
        try:
            key = serialization.load_pem_public_key(pem.encode())
            if not isinstance(key, RSAPublicKey):
                return False
            key.verify(base64.b64decode(unquote(signature)), body, padding.PKCS1v15(), hashes.SHA1())
        except (InvalidSignature, ValueError):
            return False
        return True

    def parse_payload(self, body: bytes) -> dict[str, Any]:
        try:
            events = json.loads(body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body") from exc
        if not isinstance(events, list):
            raise HTTPException(status_code=400, detail="Expected a JSON array of events")
        return {"events": events}

    def dispatch(self, db: DbSession, payload: dict[str, Any]) -> dict[str, Any]:
        """Enqueue processing and return fast: Zepp drops subscribers that take over 2 s."""
        trace_id = str(uuid4())[:8]
        store_raw_payload(source="webhook", provider="zepp", payload=payload, trace_id=trace_id)
        celery_app.send_task(_PROCESS_PUSH_TASK, args=["zepp", payload, trace_id], queue="webhook_sync")
        return {"status": "accepted"}

    def supported_event_types(self) -> list[str]:
        return list(SYNC_EVENT_TYPES)

    def process_payload(self, db: DbSession, payload: dict[str, Any], trace_id: str) -> dict[str, Any]:
        result: dict[str, Any] = {"status": "ignored", "saved_count": 0}
        for event in payload.get("events", []):
            if event.get("eventType") not in SYNC_EVENT_TYPES:
                continue
            connection = self.connection_repo.get_by_provider_user_id(db, "zepp", str(event.get("userId")))
            if not connection:
                result["status"] = "user_not_found"
                continue
            # `resourceTime` (epoch s) is the changed day; the window also covers the night that ends on it.
            day = datetime.fromtimestamp(event.get("resourceTime") or event["eventTime"], tz=timezone.utc)
            start, end = day - timedelta(days=1), day + timedelta(days=1)
            user_id = connection.user_id
            self.workouts.load_data(db, user_id, start_date=start, end_date=end)
            self.data_247.load_and_save_all(db, user_id, start_time=start, end_time=end)
            self.connection_repo.update_last_synced_at(db, connection)
            db.commit()
            result.update(status="saved", user_id=str(user_id), saved_count=result["saved_count"] + 1)
        return result
