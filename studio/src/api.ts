// Thin client of the local service. All validation and all legality rules live behind
// these calls; nothing here (or anywhere in the UI) re-implements them.
import type {
  AgentStatus, AssistantReply, ChecksResponse, Diagnostic, FileContent, FileEntry, GenerateResponse, JobResponse, Layout, Model,
  OutputState, Proposal, ProposalSummary, SaveResponse, Session, Template, TransportsResponse,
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
  test: (deployment: string, strict: boolean) => call<JobResponse>("POST", "/api/test", { deployment, strict }),
  outputState: (deployment: string) => call<OutputState>("GET", `/api/output?deployment=${encodeURIComponent(deployment)}`),
  templates: () => call<{ templates: Template[]; errors: { file: string; message: string }[] }>("GET", "/api/templates"),
  newModel: (template: string, name?: string) =>
    call<{ created: boolean; model_path?: string; message?: string; diagnostics: Diagnostic[] }>("POST", "/api/new", { template, name }),
  suggestTemplate: (description: string) =>
    call<{ method: string; template: string | null; matched: string[]; ranking: { template: string; title: string; score: number; matched: string[] }[] }>(
      "POST", "/api/templates/suggest", { description }),
  agentSwitch: (enabled: boolean) => call<AgentStatus>("POST", "/api/agent/switch", { enabled }),
  agentChecks: (deployment: string) => call<ChecksResponse>("POST", "/api/agent/checks", { deployment }),
  agentExplain: (ruleId: string) => call<{ rule_id: string; found: boolean; text: string; fields: Record<string, string> }>("POST", "/api/agent/explain", { rule_id: ruleId }),
  agentPropose: (action: string, args: Record<string, unknown>) => call<{ proposal: Proposal }>("POST", "/api/agent/propose", { action, args }),
  agentProposals: () => call<{ proposals: ProposalSummary[]; audit: Record<string, unknown>[] }>("POST", "/api/agent/proposals", {}),
  agentProposal: (id: string) => call<{ proposal: Proposal }>("POST", "/api/agent/proposal", { id }),
  agentApply: (id: string, acceptSharedState = false, contentSha256?: string) => call<{ applied: boolean; message?: string; code?: string; model_sha256?: string | null }>(
    "POST", "/api/agent/apply", {
      id, approved: true, ...(acceptSharedState ? { accept_shared_state: true } : {}),
      // WF-SEC-06: the approval is bound to the content this card showed; a changed proposal is refused.
      ...(contentSha256 ? { content_sha256: contentSha256 } : {}),
    }),
  agentDiscard: (id: string) => call<{ discarded: boolean }>("POST", "/api/agent/discard", { id }),
  agentAsk: (question: string, deployment: string) => call<AssistantReply>("POST", "/api/agent/ask", { question, deployment }),
  agentDraft: (description: string, name: string) =>
    call<{ created: boolean; model_path?: string; message?: string; diagnostics: Diagnostic[]; notes?: string[]; usage?: Record<string, number> }>(
      "POST", "/api/agent/draft", { description, name }),
  tree: (root?: string) => call<{ files: FileEntry[]; truncated: boolean }>("GET", "/api/tree" + (root ? `?root=${encodeURIComponent(root)}` : "")),
  file: (path: string) => call<FileContent>("GET", `/api/file?path=${encodeURIComponent(path)}`),
};
