const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";

async function getJson(path, { signal } = {}) {
  const response = await fetch(`${API_BASE_URL}${path}`, { signal });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message =
      body.detail || `Request failed with HTTP ${response.status}`;
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return body;
}

export const api = { base: API_BASE_URL, getJson };

export function listTransactions(
  { source, paymentStatus, failureCategory, limit = 25, offset = 0 },
  { signal } = {},
) {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (source) params.set("source", source);
  if (paymentStatus) params.set("payment_status", paymentStatus);
  if (failureCategory) params.set("failure_category", failureCategory);
  return getJson(`/transactions?${params.toString()}`, { signal });
}

export async function runRecovery(transactionId, { signal } = {}) {
  const response = await fetch(`${API_BASE_URL}/recovery/run/${transactionId}`, {
    method: "POST",
    signal,
  });
  const body = await response.json().catch(() => ({}));
  return { status: response.status, body };
}

export function getRecoveryAudit(transactionId, { signal } = {}) {
  return getJson(`/recovery/audit/${transactionId}`, { signal });
}

export function getEvaluationReport({ signal } = {}) {
  return getJson("/evaluation/report", { signal });
}

export async function getEvaluationSummaryCsv({ signal } = {}) {
  const response = await fetch(`${API_BASE_URL}/evaluation/summary`, { signal });
  const text = await response.text();
  if (!response.ok) {
    let message = `Request failed with HTTP ${response.status}`;
    try {
      const parsed = JSON.parse(text);
      message = parsed.detail || message;
    } catch (_) {
      /* plain-text error */
    }
    throw new Error(message);
  }
  return text;
}
