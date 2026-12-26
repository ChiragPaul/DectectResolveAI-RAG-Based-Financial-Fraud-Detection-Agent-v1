"""Idempotency store guarding recovery side effects in RecoverAI.

Contract mirrored from docs/safety_rules.md and AGENTS.md: the idempotency
key must be stored BEFORE any simulated or sandbox action executes, and a
duplicate key for the same transaction/action/attempt blocks the action with
stop_reason duplicate_action_blocked.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import IdempotencyRecord

STATUS_IN_FLIGHT = "in_flight"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"

STOP_DUPLICATE = "duplicate_action_blocked"


class DuplicateActionError(RuntimeError):
    """Raised when an idempotency key was already acquired or completed."""

    def __init__(self, key: str, existing_status: str) -> None:
        self.key = key
        self.existing_status = existing_status
        super().__init__(
            f"Duplicate idempotency key {key!r} already recorded with status "
            f"{existing_status!r}; action blocked ({STOP_DUPLICATE})"
        )


def build_idempotency_key(transaction_id: str, action: str, attempt_count: int) -> str:
    """Build the deterministic idempotency key for a recovery action."""
    if not transaction_id or not action:
        raise ValueError("transaction_id and action must be non-empty")
    return f"{transaction_id}:{action}:{int(attempt_count) + 1}"


class IdempotencyStore:
    """Database-backed idempotency guard for recovery side effects."""

    def check_or_acquire(
        self,
        db: Session,
        key: str,
        transaction_id: str,
        action: str,
    ) -> bool:
        """Acquire ``key`` atomically; True when newly acquired.

        Raises DuplicateActionError when the key already exists (in flight or
        completed), so callers never execute the side effect twice.
        """
        if not key:
            raise ValueError("key must be non-empty")

        existing = db.get(IdempotencyRecord, key)
        if existing is not None:
            db.rollback()
            raise DuplicateActionError(key, existing.status)

        db.add(
            IdempotencyRecord(
                key=key,
                transaction_id=transaction_id,
                action=action,
                status=STATUS_IN_FLIGHT,
            )
        )
        db.commit()
        return True

    def mark_completed(
        self,
        db: Session,
        key: str,
        status: str = STATUS_COMPLETED,
        response_json: str | dict[str, Any] | None = None,
    ) -> None:
        """Finalize an acquired key with a terminal status and payload."""
        if status not in {STATUS_COMPLETED, STATUS_FAILED}:
            raise ValueError(f"Unsupported terminal status {status!r}")
        record = db.get(IdempotencyRecord, key)
        if record is None:
            db.rollback()
            raise KeyError(f"Idempotency key {key!r} was never acquired")
        record.status = status
        record.response_json = (
            response_json
            if isinstance(response_json, str) or response_json is None
            else json.dumps(response_json, sort_keys=True)
        )
        db.commit()

    def acquire(
        self,
        db: Session,
        transaction_id: str,
        action: str,
        attempt_count: int,
    ) -> str:
        """Convenience: build the key, then check_or_acquire it."""
        key = build_idempotency_key(transaction_id, action, attempt_count)
        self.check_or_acquire(db, key, transaction_id, action)
        return key


IDEMPOTENCY_STORE = IdempotencyStore()
