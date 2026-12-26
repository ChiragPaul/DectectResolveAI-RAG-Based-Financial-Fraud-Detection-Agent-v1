"""RecoverAI agent tool belt: read tools, safety wrapper, simulated actions.

Every action tool here is a SIMULATED / sandbox side effect. Nothing in this
module moves real money, contacts a real customer, or creates real merchant
revenue; all outcomes must be reported as simulated evaluation results.

Each action tool requires an idempotency_key and acquires it through
IDEMPOTENCY_STORE before executing, so the same transaction/action/attempt
can never execute twice.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.rag.retrieval import retrieve_policies
from app.safety.eligibility import evaluate_eligibility
from app.safety.idempotency import IDEMPOTENCY_STORE
from app.services import transaction_service

SIMULATED = True  # constant flag for every action outcome in this module

KNOWN_ACTIONS = (
    "retry_payment",
    "send_payment_reminder",
    "request_payment_method_update",
    "create_payment_link",
    "escalate_to_human_review",
    "none",
)


# --------------------------------------------------------------------------
# Read tools
# --------------------------------------------------------------------------

def get_transaction_record(db: Session, transaction_id: str) -> dict[str, Any] | None:
    """Load one transaction and strip ground_truth_* evaluation labels."""
    transaction = transaction_service.get_transaction(db, transaction_id)
    if transaction is None:
        return None
    occurred_at = transaction.occurred_at
    return {
        "transaction_id": transaction.transaction_id,
        "customer_id": transaction.customer_id,
        "merchant_id": transaction.merchant_id,
        "payment_status": transaction.payment_status,
        "failure_category": transaction.failure_category,
        "amount": float(transaction.amount or 0),
        "currency": transaction.currency,
        "payment_method": transaction.payment_method,
        "attempt_count": int(transaction.attempt_count or 0),
        "customer_opted_out": bool(transaction.customer_opted_out),
        "occurred_at": occurred_at.isoformat() if occurred_at is not None else None,
    }


def get_customer_history_record(db: Session, customer_id: str) -> dict[str, Any]:
    """Load recovery-relevant customer history, or an empty default."""
    from sqlalchemy import select

    from app.database.models import CustomerHistory

    history = db.scalar(
        select(CustomerHistory).where(CustomerHistory.customer_id == customer_id)
    )
    if history is None:
        return {
            "customer_id": customer_id,
            "lifetime_value": 0.0,
            "total_failed_payments": 0,
            "total_recovered_payments": 0,
            "successful_retry_count": 0,
            "prior_failures_30d": 0,
            "chargeback_count": 0,
            "customer_opted_out": False,
            "preferred_payment_method": None,
        }
    return {
        "customer_id": history.customer_id,
        "lifetime_value": float(history.lifetime_value or 0),
        "total_failed_payments": int(history.total_failed_payments or 0),
        "total_recovered_payments": int(history.total_recovered_payments or 0),
        "successful_retry_count": int(history.successful_retry_count or 0),
        "prior_failures_30d": int(history.prior_failures_30d or 0),
        "chargeback_count": int(history.chargeback_count or 0),
        "customer_opted_out": bool(history.customer_opted_out),
        "preferred_payment_method": history.preferred_payment_method,
    }


def retrieve_policy_chunks(query: str, top_k: int = 3) -> list[dict[str, Any]]:
    """Wrap RAG policy retrieval; degrade to [] when the index is missing."""
    try:
        return retrieve_policies(query, top_k=top_k)
    except Exception:
        return []


def run_eligibility_check(
    transaction_record: dict[str, Any],
    customer_history_record: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Wrap the deterministic eligibility engine on plain-dict inputs."""
    result = evaluate_eligibility(transaction_record, customer_history_record)
    return {
        "eligible": result.eligible,
        "reason_code": result.reason_code,
        "stop_reason": result.stop_reason,
        "requires_human_escalation": result.requires_human_escalation,
        "permitted_actions": list(result.permitted_actions),
    }


# --------------------------------------------------------------------------
# Simulated action tools (all idempotency-guarded)
# --------------------------------------------------------------------------

def _guard_and_execute(
    db: Session,
    *,
    transaction_id: str,
    action: str,
    attempt_count: int,
    idempotency_key: str,
    effect: dict[str, Any],
) -> dict[str, Any]:
    """Acquire the idempotency key, run the simulated effect, finalize it."""
    if not idempotency_key:
        raise ValueError("idempotency_key is required before any action executes")
    IDEMPOTENCY_STORE.check_or_acquire(db, idempotency_key, transaction_id, action)
    IDEMPOTENCY_STORE.mark_completed(
        db,
        idempotency_key,
        status="completed",
        response_json={"simulated": True, **effect},
    )
    return {
        "action": action,
        "simulated": SIMULATED,
        "idempotency_key": idempotency_key,
        "transaction_id": transaction_id,
        "attempt_count": attempt_count,
        **effect,
    }


def schedule_retry_action(
    db: Session,
    *,
    transaction_id: str,
    attempt_count: int,
    idempotency_key: str,
    amount: float = 0.0,
) -> dict[str, Any]:
    """Simulated retry scheduling for retry_payment decisions."""
    effect = {
        "status": "executed_simulated",
        "detail": "Simulated retry scheduled with backoff; outcome simulated for evaluation.",
        "simulated_recovered_amount": float(amount),
    }
    return _guard_and_execute(
        db,
        transaction_id=transaction_id,
        action="retry_payment",
        attempt_count=attempt_count,
        idempotency_key=idempotency_key,
        effect=effect,
    )


def create_payment_link_action(
    db: Session,
    *,
    transaction_id: str,
    attempt_count: int,
    idempotency_key: str,
    amount: float = 0.0,
) -> dict[str, Any]:
    """Simulated payment-link / method-update link creation."""
    effect = {
        "status": "executed_simulated",
        "detail": "Simulated payment link created for method update; sandbox only.",
        "link_reference": f"SIMLINK-{uuid.uuid4().hex[:12]}",
        "simulated_recovered_amount": float(amount),
    }
    return _guard_and_execute(
        db,
        transaction_id=transaction_id,
        action="request_payment_method_update",
        attempt_count=attempt_count,
        idempotency_key=idempotency_key,
        effect=effect,
    )


def send_notification_action(
    db: Session,
    *,
    transaction_id: str,
    attempt_count: int,
    idempotency_key: str,
    amount: float = 0.0,
) -> dict[str, Any]:
    """Simulated payment reminder dispatch (never a real customer contact)."""
    effect = {
        "status": "executed_simulated",
        "detail": "Simulated payment reminder dispatched in sandbox; no real notification sent.",
        "channel": "email",
        "simulated_recovered_amount": 0.0,
    }
    return _guard_and_execute(
        db,
        transaction_id=transaction_id,
        action="send_payment_reminder",
        attempt_count=attempt_count,
        idempotency_key=idempotency_key,
        effect=effect,
    )


def escalate_case_action(
    db: Session,
    *,
    transaction_id: str,
    attempt_count: int,
    idempotency_key: str,
    trigger_reason: str = "policy_escalation",
) -> dict[str, Any]:
    """Simulated human-review queue entry for mandatory escalations."""
    effect = {
        "status": "escalated_simulated",
        "detail": "Simulated escalation ticket queued for human review; sandbox only.",
        "trigger_reason": trigger_reason,
        "review_ticket": f"SIMESC-{uuid.uuid4().hex[:12]}",
        "simulated_recovered_amount": 0.0,
    }
    return _guard_and_execute(
        db,
        transaction_id=transaction_id,
        action="escalate_to_human_review",
        attempt_count=attempt_count,
        idempotency_key=idempotency_key,
        effect=effect,
    )


ACTION_TO_TOOL = {
    "retry_payment": schedule_retry_action,
    "request_payment_method_update": create_payment_link_action,
    "send_payment_reminder": send_notification_action,
    "escalate_to_human_review": escalate_case_action,
}
