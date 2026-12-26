"""Recovery orchestration service: run the agent workflow and persist logs."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.workflow import run_recovery_workflow, workflow_result_summary
from app.database.models import RecoveryActionLog, Transaction
from app.services import transaction_service

SIMULATED_DISCLAIMER = (
    "Simulated evaluation outcome computed from synthetic datasets and synthetic "
    "merchant policies; not real merchant revenue and not an official Razorpay "
    "policy decision."
)


def run_recovery(db: Session, transaction_id: str) -> dict[str, Any]:
    """Run the full recovery workflow for one transaction and log the outcome."""
    if transaction_service.get_transaction(db, transaction_id) is None:
        raise KeyError(f"Transaction {transaction_id!r} not found")

    state = run_recovery_workflow(db, transaction_id)
    summary = workflow_result_summary(state)

    log_payload = dict(state.get("recovery_log_payload") or {})
    attempted_key = log_payload.get("idempotency_key") or summary.get("idempotency_key")
    blocked_duplicate = summary.get("execution_status") == "blocked_duplicate"
    detail = {
        "disclaimer": SIMULATED_DISCLAIMER,
        "policy_notice": (
            "Policy citations reference synthetic merchant policies (not official Razorpay policy)."
        ),
        "policy_citations": summary.get("policy_citations", []),
        "simulated": True,
        "strategy": "recoverai_agent",
    }
    if blocked_duplicate:
        detail["attempted_idempotency_key"] = attempted_key
    db.add(
        RecoveryActionLog(
            transaction_id=transaction_id,
            action=log_payload.get("action") or summary.get("recommended_action") or "none",
            eligibility_status=log_payload.get("eligibility_status") or summary.get("eligibility_status"),
            approval_status=log_payload.get("approval_status") or summary.get("approval_status"),
            stop_reason=log_payload.get("stop_reason") or summary.get("stop_reason"),
            # Only executed attempts own the unique idempotency_key; blocked
            # duplicates record the attempted key inside outcome_detail instead.
            idempotency_key=None if blocked_duplicate else attempted_key,
            outcome_status=log_payload.get("outcome_status") or summary.get("execution_status"),
            outcome_detail=json.dumps(detail, sort_keys=True),
        )
    )
    db.commit()

    summary["simulated_data"] = True
    summary["disclaimer"] = SIMULATED_DISCLAIMER
    summary["data_source"] = (
        "kaggle_derived_simulated_transactions"
        if transaction_id.startswith("KGL-")
        else "synthetic_simulated_transactions"
    )
    summary["policy_notice"] = (
        "Policy citations reference synthetic merchant policies (not official "
        "Razorpay policy)."
    )
    return summary


def get_recovery_audit(db: Session, transaction_id: str) -> dict[str, Any]:
    """Return chronological RecoveryActionLog records plus the latest decision."""
    if db.get(Transaction, transaction_id) is None:
        raise KeyError(f"Transaction {transaction_id!r} not found")

    rows = list(
        db.scalars(
            select(RecoveryActionLog)
            .where(RecoveryActionLog.transaction_id == transaction_id)
            .order_by(RecoveryActionLog.created_at, RecoveryActionLog.log_id)
        )
    )
    records = [
        {
            "log_id": row.log_id,
            "transaction_id": row.transaction_id,
            "action": row.action,
            "eligibility_status": row.eligibility_status,
            "approval_status": row.approval_status,
            "stop_reason": row.stop_reason,
            "idempotency_key": row.idempotency_key,
            "outcome_status": row.outcome_status,
            "outcome_detail": row.outcome_detail,
            "created_at": row.created_at.isoformat() if row.created_at is not None else None,
        }
        for row in rows
    ]

    latest_decision: dict[str, Any] | None = None
    if records:
        newest = records[-1]
        detail: dict[str, Any] = {}
        try:
            detail = json.loads(newest["outcome_detail"] or "{}")
        except (TypeError, ValueError):
            detail = {}
        attempted_key = detail.get("attempted_idempotency_key")
        latest_decision = {
            "transaction_id": newest["transaction_id"],
            "action": newest["action"],
            "eligibility_status": newest["eligibility_status"],
            "approval_status": newest["approval_status"],
            "stop_reason": newest["stop_reason"],
            "idempotency_key": newest["idempotency_key"] or attempted_key,
            "outcome_status": newest["outcome_status"],
            "policy_citations": detail.get("policy_citations", []),
            "policy_notice": detail.get(
                "policy_notice",
                "Policy citations reference synthetic merchant policies (not official Razorpay policy).",
            ),
            "disclaimer": detail.get("disclaimer", SIMULATED_DISCLAIMER),
            "simulated_data": True,
        }

    return {"records": records, "latest_decision": latest_decision}
