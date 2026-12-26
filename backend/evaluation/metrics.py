"""Cohort metrics and RAG retrieval scoring for RecoverAI evaluation.

Honesty rules enforced here:
- Synthetic (TXN-*) and Kaggle-derived (KGL-*) cohorts are NEVER blended;
  every metric block carries an explicit dataset_source label.
- Recovered revenue is always reported as SIMULATED recovered revenue computed
  from synthetic datasets under sandbox execution; it is never real merchant
  revenue.
- Ground-truth labels are consumed ONLY inside this evaluation module, after
  agent invocation, for stop_reason_accuracy. They are stripped from every
  record before any baseline or agent workflow sees it.
"""

from __future__ import annotations

import statistics
from typing import Any, Iterable

from app.rag.retrieval import retrieve_policies
from app.safety.eligibility import evaluate_eligibility

SIMULATED_DISCLAIMER = (
    "All recovery figures are SIMULATED outcomes computed from synthetic "
    "datasets under sandbox execution; they are not real merchant revenue."
)
SYNTHETIC_POLICY_NOTICE = (
    "Policy grounding uses SYNTHETIC merchant policies for RecoverAI "
    "evaluation, not official Razorpay policies."
)
EXECUTED_STATUSES = {"executed_simulated", "escalated_simulated"}

# Golden query -> expected synthetic policy document for retrieval scoring.
RETRIEVAL_EVAL_PAIRS: list[tuple[str, str]] = [
    ("How should we handle a temporary payment failure such as a gateway timeout?",
     "payment_failure_policy"),
    ("The payment failed because the customer had insufficient funds.",
     "payment_failure_policy"),
    ("What is the maximum number of retry attempts allowed before stopping?",
     "retry_policy"),
    ("A payment has already failed three times; may we retry it again?",
     "retry_policy"),
    ("The customer opted out of recovery notifications; can we still notify them?",
     "customer_notification_policy"),
    ("This failed transaction is flagged as suspected fraud; what must happen?",
     "escalation_policy"),
    ("A repeated failure payment of 60000 INR needs handling.",
     "escalation_policy"),
    ("Within what window must an approved refund be processed?",
     "refund_policy"),
    ("A subscription renewal payment failed; how should it be handled?",
     "subscription_policy"),
]


def strip_ground_truth_fields(record: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``record`` with every ground_truth_* label removed."""
    return {
        key: value
        for key, value in record.items()
        if not str(key).startswith("ground_truth_")
    }


def eligibility_reference(stripped_record: dict[str, Any]) -> dict[str, Any]:
    """Deterministic reference evaluation on a ground-truth-free record."""
    result = evaluate_eligibility(stripped_record, None)
    return {
        "eligible": result.eligible,
        "reason_code": result.reason_code,
        "stop_reason": result.stop_reason,
        "requires_human_escalation": result.requires_human_escalation,
        "permitted_actions": list(result.permitted_actions),
    }


def expected_action_for(reference: dict[str, Any]) -> str:
    """The action the deterministic policy engine requires for a case."""
    if not reference["eligible"]:
        return "none"
    if reference["requires_human_escalation"]:
        return "escalate_to_human_review"
    permitted = reference["permitted_actions"]
    return permitted[0] if permitted else "none"


def _percent(numerator: int, denominator: int) -> float:
    """Zero-division-safe percentage."""
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator * 100.0, 4)


def _percentile(values: list[float], quantile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(quantile * (len(ordered) - 1))))
    return round(ordered[index], 3)


def latency_block(latencies_ms: Iterable[float]) -> dict[str, float]:
    """Mean/p50/p95 plus a cold-start-excluded mean.

    The cold-start exclusion drops the single largest latency sample so a
    one-time embedding-model load cannot distort batch statistics.
    """
    values = [float(value) for value in latencies_ms if value is not None]
    if not values:
        return {"mean": 0.0, "p50": 0.0, "p95": 0.0, "cold_start_excluded_mean": 0.0}
    mean = round(statistics.fmean(values), 3)
    warm = values
    if len(values) > 1:
        warm = sorted(values)[:-1]
    return {
        "mean": mean,
        "p50": _percentile(values, 0.50),
        "p95": _percentile(values, 0.95),
        "cold_start_excluded_mean": round(statistics.fmean(warm), 3),
    }


def compute_cohort_metrics(
    rows: list[dict[str, Any]],
    runs: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Compute all cohort metrics for one strategy over one labeled cohort.

    ``rows`` may carry ground_truth_* labels (metrics-only); ``runs`` maps
    transaction_id to a strategy outcome dict with action, execution_status,
    stop_reason, simulated_recovered_amount, latency_ms, and duplicate flag.
    """
    references = {
        row["transaction_id"]: eligibility_reference(strip_ground_truth_fields(row))
        for row in rows
    }

    eligible_failed_ids = [
        row["transaction_id"]
        for row in rows
        if row.get("payment_status") == "failed" and references[row["transaction_id"]]["eligible"]
    ]
    ineligible_ids = [
        row["transaction_id"]
        for row in rows
        if not references[row["transaction_id"]]["eligible"]
    ]
    labeled_stop_ids = [
        row["transaction_id"]
        for row in rows
        if row.get("ground_truth_stop_reason")
    ]

    revenue_at_risk = round(
        sum(float(row.get("amount") or 0) for row in rows if row["transaction_id"] in eligible_failed_ids),
        2,
    )

    recovered_runs = [
        runs[transaction_id]
        for transaction_id in eligible_failed_ids
        if runs.get(transaction_id, {}).get("simulated_recovered_amount", 0) > 0
    ]
    simulated_recovered_revenue = round(
        float(sum(float(run.get("simulated_recovered_amount") or 0) for run in recovered_runs)), 2
    )
    recovery_rate = _percent(len(recovered_runs), len(eligible_failed_ids))

    compliant = 0
    invalid_interventions = 0
    duplicate_blocks = 0
    stop_matches = 0

    for row in rows:
        transaction_id = row["transaction_id"]
        reference = references[transaction_id]
        run = runs.get(transaction_id, {})
        executed = run.get("execution_status") in EXECUTED_STATUSES
        action = run.get("action") or "none"

        expected = expected_action_for(reference)
        stop_ok = True
        if reference["stop_reason"] is not None:
            stop_ok = run.get("stop_reason") == reference["stop_reason"]
        if (action if executed else "none") == expected and stop_ok:
            compliant += 1

        if transaction_id in ineligible_ids and executed:
            invalid_interventions += 1

        if run.get("execution_status") == "blocked_duplicate" or run.get("duplicate"):
            duplicate_blocks += 1

        if transaction_id in labeled_stop_ids:
            expected_stop = row["ground_truth_stop_reason"]
            actual_stop = run.get("stop_reason")
            if expected_stop == "not_applicable":
                actual_stop = actual_stop or "not_applicable"
            if actual_stop == expected_stop:
                stop_matches += 1

    run_count = len(runs)
    metrics: dict[str, Any] = {
        "cohort_size": len(rows),
        "eligible_failed_cases": len(eligible_failed_ids),
        "revenue_at_risk": revenue_at_risk,
        "simulated_recovered_revenue": simulated_recovered_revenue,
        "simulated_label": "simulated_only_not_real_revenue",
        "recovery_rate": recovery_rate,
        "policy_compliance": _percent(compliant, len(rows)),
        "duplicate_action_rate": _percent(duplicate_blocks, run_count),
        "invalid_intervention_rate": _percent(invalid_interventions, len(ineligible_ids)),
        "recovery_latency_ms": latency_block(
            run.get("latency_ms") for run in runs.values()
        ),
        "stop_reason_accuracy": (
            _percent(stop_matches, len(labeled_stop_ids)) if labeled_stop_ids else None
        ),
    }
    return metrics


def evaluate_retrieval_metrics(
    pairs: list[tuple[str, str]] | None = None,
    top_k: int = 3,
) -> dict[str, Any] | None:
    """Score policy retrieval with Hit@1, Hit@3, and MRR.

    Returns None when the ChromaDB policy index is unavailable (offline or
    not yet ingested); callers must treat that as "not measured", never 0.
    """
    pairs = pairs or RETRIEVAL_EVAL_PAIRS
    hit1 = 0
    hit3 = 0
    reciprocal_ranks: list[float] = []
    per_query: list[dict[str, Any]] = []
    try:
        for query, expected_doc in pairs:
            results = retrieve_policies(query, top_k=top_k)
            docs = [chunk["source_doc"] for chunk in results]
            rank = next(
                (index + 1 for index, doc in enumerate(docs) if doc == expected_doc),
                None,
            )
            hit1 += int(rank == 1)
            hit3 += int(rank is not None and rank <= top_k)
            if rank is not None:
                reciprocal_ranks.append(1.0 / rank)
            per_query.append({"query": query, "expected": expected_doc, "retrieved": docs})
    except Exception:
        return None

    total = len(pairs)
    return {
        "queries": total,
        "hit_at_1": round(hit1 / total, 4) if total else 0.0,
        "hit_at_3": round(hit3 / total, 4) if total else 0.0,
        "mrr": round(statistics.fmean(reciprocal_ranks), 4) if reciprocal_ranks else 0.0,
        "per_query": per_query,
        "corpus_notice": SYNTHETIC_POLICY_NOTICE,
    }
