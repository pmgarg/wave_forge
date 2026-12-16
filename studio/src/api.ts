// Thin client of the local service. All validation and all legality rules live behind
// these calls; nothing here (or anywhere in the UI) re-implements them.
import type {
  FileContent, FileEntry, GenerateResponse, JobResponse, Layout, Model, SaveResponse, Session, TransportsResponse,
  Diagnostic,
} from "./types";

let token = "";

export class ApiFailure extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
  }
}

async function call<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    headers["X-WF-Token"] = token;
  }
  let response: Response;
  try {
    response = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal });
  } catch (err) {
    if ((err as Error).name === "AbortError") throw err;
    throw new ApiFailure(0, "unreachable", "the WaveForge service is not reachable; is `wf studio` still running?");
  }
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    const error = (payload as { error?: { code?: string; message?: string } } | null)?.error;
    throw new ApiFailure(response.status, error?.code ?? "http_error", error?.message ?? `HTTP ${response.status}`);
  }
  return payload as T;
}

export interface ValidateResponse {
  diagnostics: Diagnostic[]; counts: { error: number; warning: number; info: number }; schema_valid: boolean; ok: boolean;
}

export const api = {
  async session(): Promise<Session> {
    const session = await call<Session>("GET", "/api/session");
    token = session.token;
    return session;
  },
  status: () => call<{ model_sha256: string | null }>("GET", "/api/status"),
  saveModel: (model: Model, layout: Layout, baseSha: string | null, force = false) =>
    call<SaveResponse>("PUT", "/api/model", { model, layout, base_sha256: baseSha, force }),
  saveLayout: (layout: Layout) => call<{ layout_saved: boolean }>("PUT", "/api/layout", { layout }),
  validate: (model: Model, signal?: AbortSignal) => call<ValidateResponse>("POST", "/api/validate", { model }, signal),
  transports: (model: Model, deployment: string, signal?: AbortSignal) =>
    call<TransportsResponse>("POST", "/api/transports", { model, deployment }, signal),
  generate: (deployment: string, force = false) => call<GenerateResponse>("POST", "/api/generate", { deployment, force }),
  build: (deployment: string, strict: boolean) => call<JobResponse>("POST", "/api/build", { deployment, strict }),
  run: (deployment: string, durationMs: number | null) =>
    call<JobResponse>("POST", "/api/run", durationMs === null ? { deployment } : { deployment, duration_ms: durationMs }),
  tree: (root?: string) => call<{ files: FileEntry[]; truncated: boolean }>("GET", "/api/tree" + (root ? `?root=${encodeURIComponent(root)}` : "")),
  file: (path: string) => call<FileContent>("GET", `/api/file?path=${encodeURIComponent(path)}`),
};
