"""REST endpoints serving generated evaluation artifacts to the dashboard.

Both artifacts are simulation outputs over synthetic datasets; responses carry
explicit simulated-data notices and never claim real merchant revenue.
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import PlainTextResponse

BACKEND_DIR = Path(__file__).resolve().parents[2]
EVAL_DIR = BACKEND_DIR / "evaluation"
REPORT_PATH = EVAL_DIR / "evaluation_report.json"
SUMMARY_PATH = EVAL_DIR / "evaluation_summary.csv"

NOT_GENERATED_DETAIL = (
    "Evaluation artifacts not generated yet; run "
    "`python -m evaluation.run_evaluation --source both` from backend/ first."
)

router = APIRouter(prefix="/evaluation", tags=["evaluation"])


def _load_report() -> dict[str, Any]:
    if not REPORT_PATH.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_GENERATED_DETAIL)
    try:
        return json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Evaluation report is unreadable: {exc}",
        ) from exc


@router.get("/report")
def evaluation_report_endpoint() -> dict[str, Any]:
    """Serve evaluation_report.json content with dashboard-ready notices."""
    report = _load_report()
    report.setdefault(
        "disclaimer",
        "All figures are SIMULATED outcomes from synthetic datasets; not real merchant revenue.",
    )
    report.setdefault(
        "policy_notice",
        "Policy grounding uses synthetic merchant policies (not official Razorpay policies).",
    )
    return report


@router.get("/summary", response_class=PlainTextResponse)
def evaluation_summary_endpoint() -> PlainTextResponse:
    """Serve evaluation_summary.csv as text/csv content."""
    if not SUMMARY_PATH.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_GENERATED_DETAIL)
    rows: list[dict[str, str]] = []
    with SUMMARY_PATH.open("r", newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            rows.append(row)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0].keys()) if rows else ["dataset_source"])
    writer.writeheader()
    writer.writerows(rows)
    return PlainTextResponse(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"X-Data-Notice": "simulated-evaluation-output"},
    )
