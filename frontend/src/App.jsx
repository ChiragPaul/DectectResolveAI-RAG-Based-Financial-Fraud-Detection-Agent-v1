import React, { useEffect, useState } from "react";
import { getEvaluationReport } from "./api.js";
import Banner from "./components/Banner.jsx";
import KpiCards from "./components/KpiCards.jsx";
import TransactionsTable from "./components/TransactionsTable.jsx";
import CaseDrawer from "./components/CaseDrawer.jsx";
import EvaluationView from "./components/EvaluationView.jsx";

const TABS = [
  { id: "kpi", label: "KPI Cards" },
  { id: "transactions", label: "Transactions" },
  { id: "evaluation", label: "Evaluation Comparison" },
];

export default function App() {
  const [tab, setTab] = useState("kpi");
  const [report, setReport] = useState(null);
  const [reportError, setReportError] = useState("");
  const [drawerTransactionId, setDrawerTransactionId] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    getEvaluationReport({ signal: controller.signal })
      .then((body) => {
        setReport(body);
      })
      .catch((error) => {
        if (error.name !== "AbortError") {
          setReportError(error.message);
        }
      });
    return () => {
      controller.abort();
    };
  }, []);

  return (
    <div className="min-h-screen bg-slate-100 text-slate-900">
      <Banner />
      <header className="mx-auto max-w-7xl px-4 pt-6">
        <h1 className="text-2xl font-semibold">RecoverAI Monitoring Dashboard</h1>
        <p className="text-sm text-slate-600">
          Policy-aware failed-payment recovery evaluation (sandbox data only).
        </p>
        <nav className="mt-4 flex gap-2">
          {TABS.map((entry) => (
            <button
              key={entry.id}
              onClick={() => setTab(entry.id)}
              className={
                tab === entry.id
                  ? "btn"
                  : "btn-secondary"
              }
            >
              {entry.label}
            </button>
          ))}
        </nav>
      </header>

      <main className="mx-auto max-w-7xl px-4 py-6">
        {tab === "kpi" && (
          <KpiCards report={report} error={reportError} />
        )}
        {tab === "transactions" && (
          <TransactionsTable onInspect={setDrawerTransactionId} />
        )}
        {tab === "evaluation" && (
          <EvaluationView report={report} error={reportError} />
        )}
      </main>

      <CaseDrawer
        transactionId={drawerTransactionId}
        onClose={() => setDrawerTransactionId("")}
      />
    </div>
  );
}
