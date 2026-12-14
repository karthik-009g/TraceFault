/** Same-origin bearer client. Never store tokens or put them in URLs. */
export type Page<T> = { items: T[]; offset: number; limit: number; has_more: boolean };
export type Project = { id: string; name: string; slug: string; role: string };
export type Access = { role: string; permissions: string[] };
export type Dataset = { dataset_id: string; name: string; domain: string; version_id: string; version: string; content_sha256: string };
export type Definition = { case_key: string; split: string; prompt: string; accepted_outputs: unknown[] };
export type Version = { version_id: string; sha256: string; version: string; domain: string; cases: { id: string; definition: Definition }[] };
export type Experiment = { id: string; name: string; dataset_version_id: string; profile: string | null };
export type Run = { run_id: string; status: string; mode: string; revision: number; experiment_id?: string; expected_cases?: number; job?: { status: string; attempt: number; max_attempts: number; last_error: string | null } | null };
export type Metrics = { expected: number | null; recorded: number; assessed: number; passed: number; failed: number; unassessed: number; behavioral_pass_rate: number | null; assessment_coverage: number | null; cost_usd: string | null; counts: { execution_status: string; evaluation_status: string; oracle_verdict: string; count: number }[]; scope: string };
export type Case = { id: string; case_key: string; execution_status: string; evaluation_status: string; oracle_verdict: string; retry_count: number };
export type Evidence = { id: string; content_sha256: string; media_type: string; grade: string };
export type CaseDetail = { id: string; run_id: string; execution_status: string; evaluation_status: string; oracle_verdict: string; retry_count: number; latency_ms: string | null; missing_evidence: { field: string; reason: string }[]; evidence: Evidence[]; correlation_ids: string[] };
export type Span = { id: string; parent_span_id: string | null; stage: string; status: string; start_ns: number; end_ns: number; missing_evidence: string[]; correlation_id: string };
export type ReviewCase = { id: string; case_key: string; split: string; annotation_count: number };
export type Audit = { id: string; action: string; correlation_id: string; created_at: string };
export class ApiError extends Error {
  constructor(public status: number, public correlation: string | null) {
    super(status === 401 ? "Authentication required" : status === 403 ? "Project permission denied" : status === 409 ? "Request conflicts with persisted state" : status === 422 ? "Invalid request" : "API request failed");
  }
}
async function request(token: string, path: string, signal: AbortSignal, method = "GET", body?: unknown, key?: string) {
  if (!path.startsWith("/api/v1/projects") || path.startsWith("//")) throw new Error("Invalid API path");
  const headers: Record<string, string> = { Authorization: "Bearer " + token, Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (key) headers["Idempotency-Key"] = key;
  const response = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), credentials: "omit", cache: "no-store", redirect: "error", signal });
  if (!response.ok) throw new ApiError(response.status, response.headers.get("X-Correlation-ID"));
  signal.throwIfAborted();
  return response;
}
export async function get<T>(token: string, path: string, signal: AbortSignal): Promise<T> {
  const response = await request(token, path, signal);
  const value = await response.json() as T;
  signal.throwIfAborted();
  return value;
}
export async function post<T>(token: string, path: string, body: unknown, signal: AbortSignal, key?: string): Promise<T> {
  const response = await request(token, path, signal, "POST", body, key);
  const value = await response.json() as T;
  signal.throwIfAborted();
  return value;
}
export async function download(token: string, path: string, filename: string, signal: AbortSignal) {
  const response = await request(token, path, signal);
  const blob = await response.blob();
  signal.throwIfAborted();
  const digest = response.headers.get("X-Content-SHA256");
  if (!digest || !/^[0-9a-f]{64}$/.test(digest)) throw new Error("Evidence digest missing");
  const hash = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", await blob.arrayBuffer())), v => v.toString(16).padStart(2, "0")).join("");
  if (hash !== digest) throw new Error("Evidence digest mismatch");
  signal.throwIfAborted();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = filename; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
