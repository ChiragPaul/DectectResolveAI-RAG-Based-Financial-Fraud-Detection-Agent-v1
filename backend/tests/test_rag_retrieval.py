"""Retrieval smoke tests for the RecoverAI policy RAG pipeline.

Golden query-to-policy pairs assert that header-chunked retrieval surfaces the
correct synthetic merchant policy document. Aggregate Hit@1 / Hit@3 metrics
are printed per query and the suite asserts Hit@3 >= 0.80.

All policy content under retrieval is a SYNTHETIC merchant policy corpus for
RecoverAI evaluation, never official Razorpay policy.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.rag import ingestion, retrieval  # noqa: E402

TOP_K = 3
HIT_AT_3_THRESHOLD = 0.80

# Golden query -> expected synthetic policy document (file stem).
GOLDEN_PAIRS: list[tuple[str, str]] = [
    ("How should we handle a temporary payment failure such as a gateway timeout?",
     "payment_failure_policy"),
    ("The payment failed because the customer had insufficient funds in their account.",
     "payment_failure_policy"),
    ("The stored card is expired and invalid; what recovery action applies?",
     "payment_failure_policy"),
    ("What is the maximum number of retry attempts allowed before we must stop?",
     "retry_policy"),
    ("A payment has already failed three times; may we retry it again?",
     "retry_policy"),
    ("What backoff timing applies between successive retries?",
     "retry_policy"),
    ("A subscription renewal payment failed; how should it be handled?",
     "subscription_policy"),
    ("May we modify or cancel a recurring mandate during recovery?",
     "subscription_policy"),
    ("The customer opted out of recovery notifications; can we still notify them?",
     "customer_notification_policy"),
    ("When are payment reminders allowed and how often may they be sent?",
     "customer_notification_policy"),
    ("This failed transaction is flagged as suspected fraud; what must happen?",
     "escalation_policy"),
    ("A repeated failure payment of 60000 INR needs handling; what is required?",
     "escalation_policy"),
    ("Which cases must be escalated to human review before any automated action?",
     "escalation_policy"),
    ("Is a refund allowed for an already recovered payment?",
     "refund_policy"),
    ("Within what window must an approved refund be processed?",
     "refund_policy"),
]


@pytest.fixture(scope="module")
def ingested() -> dict:
    """Ingest the synthetic policy corpus once for this test module."""
    result = ingestion.ingest_policies()
    assert result["chunks"] == result["stored_chunks"]
    return result


@pytest.fixture(scope="module")
def retrieval_results(ingested: dict) -> dict[str, list[dict]]:
    results: dict[str, list[dict]] = {}
    for query, _ in GOLDEN_PAIRS:
        results[query] = retrieval.retrieve_policies(query, top_k=TOP_K)
    return results


def test_six_synthetic_policy_files_ingested(ingested: dict) -> None:
    expected_docs = {
        "payment_failure_policy",
        "retry_policy",
        "subscription_policy",
        "customer_notification_policy",
        "escalation_policy",
        "refund_policy",
    }
    assert ingested["policy_files"] == 6
    assert set(ingested["chunks_per_doc"]) == expected_docs
    for source_doc, chunk_count in ingested["chunks_per_doc"].items():
        assert chunk_count >= 2, f"{source_doc} produced too few chunks"


def test_chunks_carry_source_and_section_metadata(retrieval_results: dict) -> None:
    for results in retrieval_results.values():
        assert results, "retrieval returned no chunks"
        for chunk in results:
            assert chunk["text"]
            assert chunk["source_doc"].endswith("_policy")
            assert chunk["section"]
            assert 0.0 <= chunk["similarity"] <= 1.0
            assert chunk["distance"] >= 0.0


@pytest.mark.parametrize("query,expected_doc", GOLDEN_PAIRS)
def test_golden_pair_expected_doc_in_top_k(
    query: str, expected_doc: str, retrieval_results: dict
) -> None:
    results = retrieval_results[query]
    top_docs = [chunk["source_doc"] for chunk in results]
    assert expected_doc in top_docs, (
        f"Query {query!r} expected {expected_doc} within top-{TOP_K}, "
        f"retrieved {top_docs}"
    )


def test_hit_at_k_metrics_and_threshold(retrieval_results: dict) -> None:
    hit_at_1 = 0
    hit_at_3 = 0
    print("\nPolicy retrieval evaluation (synthetic merchant policies only):")
    for query, expected_doc in GOLDEN_PAIRS:
        results = retrieval_results[query]
        retrieved_docs = [chunk["source_doc"] for chunk in results]
        top1_hit = retrieved_docs[0] == expected_doc
        top3_hit = expected_doc in retrieved_docs[:TOP_K]
        hit_at_1 += int(top1_hit)
        hit_at_3 += int(top3_hit)
        print(
            f"  hit@1={int(top1_hit)} hit@3={int(top3_hit)} "
            f"expected={expected_doc} retrieved={retrieved_docs} :: {query}"
        )
    total = len(GOLDEN_PAIRS)
    hit1_rate = hit_at_1 / total
    hit3_rate = hit_at_3 / total
    print(
        f"Golden pairs: {total} | Hit@1: {hit_at_1}/{total} = {hit1_rate:.2f} | "
        f"Hit@3: {hit_at_3}/{total} = {hit3_rate:.2f} (threshold {HIT_AT_3_THRESHOLD:.2f})"
    )
    assert hit3_rate >= HIT_AT_3_THRESHOLD, (
        f"Hit@3 {hit3_rate:.2f} below required {HIT_AT_3_THRESHOLD:.2f}"
    )


def test_reingestion_is_idempotent_no_duplicate_chunks(ingested: dict) -> None:
    first = ingestion.ingest_policies()
    assert first["chunks"] == ingested["chunks"]
    assert first["stored_chunks"] == ingested["stored_chunks"]

    retrieval.reset_cache()
    probe = retrieval.retrieve_policies(
        "retry attempt limit before stopping retries", top_k=TOP_K
    )
    assert probe, "retrieval broken after re-ingestion"
    assert {chunk["source_doc"] for chunk in probe}, "missing source metadata"
