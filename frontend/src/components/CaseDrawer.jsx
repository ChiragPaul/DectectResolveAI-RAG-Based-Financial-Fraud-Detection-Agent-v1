import React, { useEffect, useState } from "react";
import { getRecoveryAudit } from "../api.js";

export default function CaseDrawer({ transactionId, onClose }) {
  const [audit, setAudit] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    setAudit(null);
    setError("");
    if (!transactionId) return;
    const controller = new AbortController();
    getRecoveryAudit(transactionId, { signal: controller.signal })
      .then((body) => {
        setAudit(body);
      })
      .catch((fetchError) => {
        if (fetchError.name !== "AbortError") {
          setError(fetchError.message);
        }
      });
    return () => {
      controller.abort();
    };
  }, [transactionId]);

  if (!transactionId) return null;

  const decision = audit?.latest_decision;
  const citations = decision?.policy_citations || [];

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-slate-900/30">
      <div className="h-full w-full max-w-xl overflow-y-auto bg-white p-5 shadow-2xl">
        <div className="flex items-start justify-between gap-4">
          <div>
            <h2 className="text-lg font-semibold">Case Inspection</h2>
            <p className="font-mono text-xs text-slate-600">{transactionId}</p>
            <p className="mt-1 text-xs text-amber-700">
              Simulated / sandbox data — not real merchant revenue; citations reference
              synthetic merchant policies (not official Razorpay policy).
            </p>
          </div>
          <button className="btn-secondary" onClick={onClose}>
            Close
          </button>
        </div>

        {error ? (
          <div className="card mt-4 border-rose-300 bg-rose-50 text-rose-800">
            Could not load audit: {error}
          </div>
        ) : !audit ? (
          <div className="card mt-4">Loading audit trail…</div>
        ) : (
          <>
            <div className="card mt-4">
              <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
                Latest Decision
              </h3>
              {decision ? (
                <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-sm">
                  <dt className="text-slate-500">Action</dt>
                  <dd>{decision.action}</dd>
                  <dt className="text-slate-500">Eligibility</dt>
                  <dd>{decision.eligibility_status}</dd>
                  <dt className="text-slate-500">Approval</dt>
                  <dd>{decision.approval_status}</dd>
                  <dt className="text-slate-500">Stop reason</dt>
                  <dd>{decision.stop_reason || "—"}</dd>
                  <dt className="text-slate-500">Idempotency key</dt>
                  <dd className="font-mono text-xs">{decision.idempotency_key || "—"}</dd>
                  <dt className="text-slate-500">Outcome</dt>
                  <dd>{decision.outcome_status}</dd>
                </dl>
              ) : (
                <p className="mt-2 text-sm text-slate-500">
                  No recovery run recorded for this transaction yet.
                </p>
              )}
            </div>

            <div className="card mt-4">
              <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
                Retrieved Policy Citations
              </h3>
              {citations.length === 0 ? (
                <p className="mt-2 text-sm text-slate-500">
                  No citations stored for this case (run recovery to populate them).
                </p>
              ) : (
                <ul className="mt-2 space-y-2 text-sm">
                  {citations.map((citation, index) => (
                    <li key={index} className="rounded-lg border border-slate-200 p-2">
                      <span className="font-mono text-xs text-brand-700">
                        {citation.source_doc}
                      </span>
                      <span className="text-slate-400"> :: </span>
                      <span className="font-medium">{citation.section}</span>
                      <p className="text-[11px] text-slate-500">
                        Synthetic merchant policy excerpt (not official Razorpay policy).
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="card mt-4">
              <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
                Chronological Audit Log
              </h3>
              <ol className="mt-2 space-y-2 text-sm">
                {(audit.records || []).map((record) => (
                  <li key={record.log_id} className="rounded-lg border border-slate-200 p-2">
                    <p className="text-xs text-slate-500">
                      #{record.log_id} · {record.created_at}
                    </p>
                    <p>
                      action <span className="font-medium">{record.action}</span> · eligibility{" "}
                      {record.eligibility_status || "—"} · approval{" "}
                      {record.approval_status || "—"}
                    </p>
                    <p>
                      stop_reason <span className="font-medium">{record.stop_reason || "—"}</span>{" "}
                      · outcome {record.outcome_status}
                    </p>
                    <p className="font-mono text-[11px] text-slate-500">
                      key: {record.idempotency_key || "(blocked duplicate: recorded in detail)"}
                    </p>
                  </li>
                ))}
                {(audit.records || []).length === 0 ? (
                  <li className="text-sm text-slate-500">No audit records yet.</li>
                ) : null}
              </ol>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
