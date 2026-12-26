"""REST endpoints for synthetic/kaggle-derived failed-payment transactions.

Every payload is tagged with its dataset source. All rows served here are
synthetic or kaggle-derived SIMULATED evaluation data, never real merchant
revenue.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.services import transaction_service

router = APIRouter(prefix="/transactions", tags=["transactions"])

DATA_SOURCE_LABELS = {
    "synthetic": "synthetic_simulated_transactions",
    "kaggle": "kaggle_derived_simulated_transactions",
}


@router.get("")
def list_transactions_endpoint(
    payment_status: str | None = Query(default=None, description="Filter: 'failed' or 'recovered'"),
    failure_category: str | None = Query(default=None, description="Filter by failure category"),
    source: str | None = Query(
        default=None,
        pattern="^(synthetic|kaggle)$",
        description="Dataset source filter: synthetic (TXN-*) or kaggle (KGL-*).",
    ),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """List transactions with optional status/category/source filters and pagination."""
    rows, total = transaction_service.list_transactions(
        db,
        payment_status=payment_status,
        failure_category=failure_category,
        source=source,
        limit=limit,
        offset=offset,
    )
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "source": source or "all",
        "data_source": "synthetic_and_kaggle_simulated_transactions",
        "note": "Simulated evaluation data only; not real merchant revenue.",
        "transactions": [transaction_service.serialize_transaction(row) for row in rows],
    }


@router.get("/{transaction_id}")
def get_transaction_endpoint(
    transaction_id: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Fetch one transaction by ID, 404 when absent."""
    row = transaction_service.get_transaction(db, transaction_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Transaction {transaction_id!r} not found",
        )
    payload = transaction_service.serialize_transaction(row)
    payload["data_source"] = (
        "kaggle_derived_simulated_transactions"
        if payload["source"] == "kaggle"
        else "synthetic_simulated_transactions"
    )
    return payload


@router.post("/seed")
def seed_transactions_endpoint(
    source: str = Query(
        default="synthetic",
        pattern="^(synthetic|kaggle)$",
        description="Dataset to seed: 'synthetic' (TXN-*) or 'kaggle' (KGL-*).",
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Idempotently load the selected CSV into the database.

    Rows whose transaction_id already exists are skipped, so repeated calls
    never duplicate data. CustomerHistory aggregates are upserted per call.
    Both sources are simulated evaluation datasets, never real payments.
    """
    try:
        result = transaction_service.seed_from_csv(db, source=source)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return {
        "status": "completed",
        "source": source,
        "data_source": DATA_SOURCE_LABELS[source],
        "note": "Simulated evaluation data only; not real merchant revenue.",
        "csv_rows": result["csv_rows"],
        "inserted": result["inserted"],
        "skipped": result["skipped"],
        "customers_upserted": result["customers_upserted"],
    }
