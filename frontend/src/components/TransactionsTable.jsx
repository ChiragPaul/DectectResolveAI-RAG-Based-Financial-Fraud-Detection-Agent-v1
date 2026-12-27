import React, { useCallback, useEffect, useRef, useState } from "react";
import { listTransactions, runRecovery } from "../api.js";

const SOURCE_OPTIONS = [
  { value: "", label: "All sources" },
  { value: "synthetic", label: "Synthetic (TXN-*)" },
  { value: "kaggle", label: "Kaggle-derived (KGL-*)" },
];
const STATUS_OPTIONS = [
  { value: "", label: "Any status" },
  { value: "failed", label: "failed" },
  { value: "recovered", label: "recovered" },
];
const CATEGORY_OPTIONS = [
  { value: "", label: "Any category" },
  "temporary_failure",
  "insufficient_funds",
  "invalid_payment_method",
  "suspected_fraud",
  "repeated_failure",
].map((value) => ({ value, label: value || "Any category" }));

const PAGE_SIZE = 25;

function statusPill(status) {
  const color =
    status === "executed_simulated"
      ? "bg-emerald-100 text-emerald-800"
      : status === "escalated_simulated"
        ? "bg-sky-100 text-sky-800"
        : status === "blocked_duplicate"
          ? "bg-amber-100 text-amber-900"
          : "bg-slate-200 text-slate-700";
  return <span className={`pill ${color}`}>{status || "—"}</span>;
}

export default function TransactionsTable({ onInspect }) {
  const [source, setSource] = useState("synthetic");
  const [paymentStatus, setPaymentStatus] = useState("");
  const [failureCategory, setFailureCategory] = useState("");
  const [offset, setOffset] = useState(0);
  const [rows, setRows] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [runStatus, setRunStatus] = useState({ transactionId: "", message: "", kind: "" });
  const listAbortRef = useRef(null);

  const fetchPage = useCallback(async () => {
    listAbortRef.current?.abort();
    const controller = new AbortController();
    listAbortRef.current = controller;

    setLoading(true);
    setLoadError("");
    try {
      const body = await listTransactions(
        {
          source: source || undefined,
          paymentStatus: paymentStatus || undefined,
          failureCategory: failureCategory || undefined,
          limit: PAGE_SIZE,
          offset,
        },
        { signal: controller.signal },
      );
      setRows(body.transactions || []);
      setTotal(body.total || 0);
    } catch (error) {
      if (error.name === "AbortError") return;
      setRows([]);
      setTotal(0);
      setLoadError(error.message);
    } finally {
      if (listAbortRef.current === controller) {
        setLoading(false);
      }
    }
  }, [source, paymentStatus, failureCategory, offset]);

  useEffect(() => {
    fetchPage();
    return () => {
      listAbortRef.current?.abort();
    };
  }, [fetchPage]);

  async function handleRunRecovery(transactionId) {
    setRunStatus({ transactionId, message: "Running simulated workflow…", kind: "pending" });
    try {
      const { status, body } = await runRecovery(transactionId);
      if (status === 200) {
        setRunStatus({
          transactionId,
          message: `Executed (${body.execution_status}) action “${body.recommended_action}” — simulated outcome only.`,
          kind: "ok",
        });
      } else if (status === 409) {
        setRunStatus({
          transactionId,
          message: `Blocked as duplicate (${body.stop_reason || "duplicate_action_blocked"}); idempotency guard prevented a second execution.`,
          kind: "blocked",
        });
      } else if (status === 404) {
        setRunStatus({
          transactionId,
          message: `Transaction not found: ${body.detail || transactionId}`,
          kind: "error",
        });
      } else {
        setRunStatus({
          transactionId,
          message: `Unexpected HTTP ${status}: ${body.detail || "no detail"}`,
          kind: "error",
        });
      }
    } catch (error) {
      setRunStatus({ transactionId, message: `Network error: ${error.message}`, kind: "error" });
    }
    fetchPage();
  }

  const statusColor =
    runStatus.kind === "ok"
      ? "text-emerald-700"
      : runStatus.kind === "blocked"
        ? "text-amber-700"
        : runStatus.kind === "error"
          ? "text-rose-700"
          : "text-slate-600";

  return (
    <section>
      <div className="mb-4 grid gap-3 sm:grid-cols-4">
        <label className="text-sm">
          <span className="block text-slate-600">Dataset source</span>
          <select
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5"
            value={source}
            onChange={(event) => {
              setOffset(0);
              setSource(event.target.value);
            }}
          >
            {SOURCE_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          <span className="block text-slate-600">Payment status</span>
          <select
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5"
            value={paymentStatus}
            onChange={(event) => {
              setOffset(0);
              setPaymentStatus(event.target.value);
            }}
          >
            {STATUS_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          <span className="block text-slate-600">Failure category</span>
          <select
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5"
            value={failureCategory}
            onChange={(event) => {
              setOffset(0);
              setFailureCategory(event.target.value);
            }}
          >
            {CATEGORY_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <div className="flex items-end justify-end gap-2">
          <button
            className="btn-secondary"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
          >
            Prev
          </button>
          <button
            className="btn-secondary"
            disabled={offset + PAGE_SIZE >= total}
            onClick={() => setOffset(offset + PAGE_SIZE)}
          >
            Next
          </button>
        </div>
      </div>

      {loadError ? (
        <div className="card mb-3 border-rose-300 bg-rose-50 text-rose-800">{loadError}</div>
      ) : null}
      {runStatus.message ? (
        <div className={`card mb-3 ${statusColor}`}>
          [{runStatus.transactionId}] {runStatus.message}
        </div>
      ) : null}

      <div className="card overflow-x-auto">
        <table className="min-w-full text-sm">
          <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
            <tr>
              <th className="px-3 py-2">Transaction</th>
              <th className="px-3 py-2">Source</th>
              <th className="px-3 py-2">Status</th>
              <th className="px-3 py-2">Category</th>
              <th className="px-3 py-2">Amount (₹)</th>
              <th className="px-3 py-2">Attempts</th>
              <th className="px-3 py-2">Opted out</th>
              <th className="px-3 py-2">Actions</th>
            </tr>
          </thead>
          <tbody>
            {loading && rows.length === 0 ? (
              <tr>
                <td className="px-3 py-3 text-slate-500" colSpan={8}>
                  Loading transactions (simulated data)…
                </td>
              </tr>
            ) : rows.length === 0 ? (
              <tr>
                <td className="px-3 py-3 text-slate-500" colSpan={8}>
                  No transactions match the current filters.
                </td>
              </tr>
            ) : (
              rows.map((row) => (
                <tr key={row.transaction_id} className="border-t border-slate-100">
                  <td className="px-3 py-2 font-mono text-xs">{row.transaction_id}</td>
                  <td className="px-3 py-2">{row.source}</td>
                  <td className="px-3 py-2">{row.payment_status}</td>
                  <td className="px-3 py-2">{row.failure_category || "—"}</td>
                  <td className="px-3 py-2">
                    {Number(row.amount || 0).toLocaleString("en-IN")}
                  </td>
                  <td className="px-3 py-2">{row.attempt_count}</td>
                  <td className="px-3 py-2">{row.customer_opted_out ? "yes" : "no"}</td>
                  <td className="flex gap-2 px-3 py-2">
                    <button className="btn" onClick={() => handleRunRecovery(row.transaction_id)}>
                      Run Recovery
                    </button>
                    <button
                      className="btn-secondary"
                      onClick={() => onInspect(row.transaction_id)}
                    >
                      Inspect
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
        <p className="mt-2 text-xs text-slate-500">
          Showing {rows.length} of {total} simulated transactions (offset {offset}).
        </p>
      </div>

      <div className="mt-2 text-xs text-slate-500">
        Latest run outcome: {statusPill(runStatus.kind === "ok" ? "executed_simulated" : runStatus.kind === "blocked" ? "blocked_duplicate" : "")}
      </div>
    </section>
  );
}
