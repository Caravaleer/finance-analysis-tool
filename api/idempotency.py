"""Idempotency-Key handling for mutating ledger endpoints (replay, conflict, expiry)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from api.config import get_settings
from api.errors import AxiomAPIError
from api.models import IdempotencyRecord

MAX_IDEMPOTENCY_KEY_LEN = 255


def validate_idempotency_key(raw_key: str | None) -> str | None:
    """Validate optional Idempotency-Key header value."""
    if raw_key is None:
        return None
    key = raw_key.strip()
    if not key:
        raise AxiomAPIError(
            400,
            error_type="invalid_request_error",
            code="invalid_idempotency_key",
            message="Idempotency-Key header cannot be blank.",
            param="Idempotency-Key",
        )
    if len(key) > MAX_IDEMPOTENCY_KEY_LEN:
        raise AxiomAPIError(
            400,
            error_type="invalid_request_error",
            code="invalid_idempotency_key",
            message=f"Idempotency-Key must be at most {MAX_IDEMPOTENCY_KEY_LEN} characters.",
            param="Idempotency-Key",
        )
    return key


def _canonicalize(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return f"{obj:.2f}"
    if isinstance(obj, dict):
        return {str(k): _canonicalize(v) for k, v in sorted(obj.items(), key=lambda kv: str(kv[0]))}
    if isinstance(obj, list):
        return [_canonicalize(v) for v in obj]
    return jsonable_encoder(obj)


def compute_payload_hash(payload: Any) -> str:
    """Return deterministic SHA-256 hex digest of a request payload."""
    canonical = json.dumps(_canonicalize(payload), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _is_expired(created_at: datetime, ttl: timedelta) -> bool:
    # SQLite hands back naive datetimes; every timestamp is written in UTC.
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    return datetime.now(UTC) - created_at > ttl


def lookup_idempotency_replay(
    db: Session,
    *,
    user_id: int,
    idempotency_key: str,
    endpoint: str,
    payload_hash: str,
) -> tuple[int, dict[str, Any]] | None:
    """Check whether an Idempotency-Key was previously processed.

    - Matching key + matching endpoint & payload_hash -> returns (status_code, body) for replay.
    - Matching key + mismatched payload_hash or endpoint -> raises 409 Conflict.
    - Unseen key, or a key older than the retention window -> returns None.
    """
    existing = db.execute(
        select(IdempotencyRecord).where(
            IdempotencyRecord.user_id == user_id,
            IdempotencyRecord.idempotency_key == idempotency_key,
        )
    ).scalar_one_or_none()

    if existing is None:
        return None

    ttl = timedelta(hours=get_settings().idempotency_ttl_hours)
    if _is_expired(existing.created_at, ttl):
        # Expired keys are released so the client may reuse them; the delete
        # commits together with the new ledger write.
        db.delete(existing)
        db.flush()
        return None

    if existing.payload_hash != payload_hash or existing.endpoint != endpoint:
        raise AxiomAPIError(
            409,
            error_type="idempotency_error",
            code="idempotency_key_conflict",
            message=(
                "The provided Idempotency-Key was already used for a different request payload or endpoint."
            ),
            param="Idempotency-Key",
        )

    return existing.status_code, json.loads(existing.response_json)


def store_idempotency_record(
    db: Session,
    *,
    user_id: int,
    idempotency_key: str,
    endpoint: str,
    payload_hash: str,
    status_code: int,
    response_body: dict[str, Any],
) -> None:
    """Persist an idempotency record inside the active transaction."""
    record = IdempotencyRecord(
        user_id=user_id,
        idempotency_key=idempotency_key,
        endpoint=endpoint,
        payload_hash=payload_hash,
        status_code=status_code,
        response_json=json.dumps(jsonable_encoder(response_body), separators=(",", ":")),
    )
    db.add(record)


def resolve_idempotency_race(
    db: Session,
    *,
    user_id: int,
    idempotency_key: str,
    endpoint: str,
    payload_hash: str,
    exc: IntegrityError,
) -> tuple[int, dict[str, Any]]:
    """Handle concurrent insert races on (user_id, idempotency_key)."""
    db.rollback()
    replay = lookup_idempotency_replay(
        db,
        user_id=user_id,
        idempotency_key=idempotency_key,
        endpoint=endpoint,
        payload_hash=payload_hash,
    )
    if replay is not None:
        return replay
    raise exc
