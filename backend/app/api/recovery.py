"""REST endpoints for running the recovery agent and reading its audit trail."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.services import recovery_service

router = APIRouter(prefix="/recovery", tags=["recovery"])


@router.post("/run/{transaction_id}")
def run_recovery_endpoint(
    transaction_id: str,
    db: Session = Depends(get_db),
) -> Any:
    """Run the policy-aware recovery workflow for one transaction.

    Returns the decision, policy citations, audit log, and a simulated-data
    disclaimer. A repeated run whose idempotency key already executed answers
    409 with the blocked decision payload.
    """
    try:
        result = recovery_service.run_recovery(db, transaction_id)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    if result.get("execution_status") == "blocked_duplicate":
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content=result)
    return result


@router.get("/audit/{transaction_id}")
def recovery_audit_endpoint(
    transaction_id: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return the latest decision and chronological recovery audit log."""
    try:
        audit = recovery_service.get_recovery_audit(db, transaction_id)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    return {
        "transaction_id": transaction_id,
        "data_source": (
            "kaggle_derived_simulated_transactions"
            if transaction_id.startswith("KGL-")
            else "synthetic_simulated_transactions"
        ),
        "simulated_data": True,
        "latest_decision": audit.get("latest_decision"),
        "records": audit.get("records", []),
    }
