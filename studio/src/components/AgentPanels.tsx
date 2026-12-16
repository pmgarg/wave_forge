// The optional agent layer in the Studio. Everything here is off until the AI switch is on.
// Checks and proposals are deterministic (no language model); only the Assistant can use one,
// and only when a provider was configured in the environment before `wf studio` started.
import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { api, ApiFailure } from "../api";
import { useStudio } from "../studio";
import { Button } from "../widgets";
import type { AssistantReply, ChecksResponse, Diagnostic, Finding, Proposal } from "../types";

const text = (err: unknown) => (err instanceof ApiFailure ? err.message : String((err as Error)?.message ?? err));
const SEVERITY_LABEL = { error: "error", warning: "warning", info: "note" } as const;

function OffState({ what }: { what: string }) {
  const studio = useStudio();
  return (
    <div className="bottom-body" data-testid="agent-off">
      <div className="empty agent-off">
        <p><strong>The agent layer is off.</strong> {what}</p>
        <p className="muted">While it is off, the layer is not loaded and nothing is sent anywhere. Checks and proposals never use a language model; the assistant uses one only if a provider was configured before the Studio started.</p>
        <Button kind="primary" onClick={() => void studio.setAgentEnabled(true)} testId="agent-enable">Turn AI on</Button>
      </div>
    </div>
  );
}

function DiffView({ diff }: { diff: string }) {
  return (
    <pre className="log diff" data-testid="proposal-diff">
      {diff.split("\n").map((line, index) => (
        <span key={index} className={line.startsWith("+") && !line.startsWith("+++") ? "diff-add" : line.startsWith("-") && !line.startsWith("---") ? "diff-del" : line.startsWith("@@") ? "diff-hunk" : ""}>{line + "\n"}</span>
      ))}
    </pre>
  );
}

function Counts({ label, counts }: { label: string; counts?: Record<string, number> }) {
  return (
    <span className="proposal-counts"><span className="muted">{label}</span>
      <span className={"count sev-error" + (counts?.error ? "" : " zero")}>{counts?.error ?? 0}</span>
      <span className={"count sev-warning" + (counts?.warning ? "" : " zero")}>{counts?.warning ?? 0}</span>
      <span className={"count sev-info" + (counts?.info ? "" : " zero")}>{counts?.info ?? 0}</span>
    </span>
  );
}

type Card = Proposal & { before?: Record<string, number>; after?: Record<string, number>; new_diagnostics?: Diagnostic[]; resolved_diagnostics?: Diagnostic[]; target?: string };

/** One proposal: what it changes, what the compiler says before and after, and the two decisions a person can take. */
export function ProposalCard({ proposal, onDone }: { proposal: Card; onDone: (outcome: "applied" | "discarded") => void }) {
  const studio = useStudio();
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [accepted, setAccepted] = useState(false);
  const pending = proposal.status === "pending";
  const shared = proposal.shared_state ?? [];
  const needsAck = proposal.needs_acknowledgement === "shared_state" || shared.length > 0;
  const blocked = studio.dirty ? "Save or undo the unsaved changes first: a proposal is applied to the model file."
    : proposal.stale ? "The model changed since this proposal was made."
    : needsAck && !accepted ? "Tick the box above first: this change makes callbacks that share state run concurrently." : null;
  const apply = async () => {
    setWorking(true);
    setError(null);
    try {
      const result = await api.agentApply(proposal.id, needsAck && accepted, proposal.content_sha256);
      if (!result.applied) {
        setError(result.message ?? "The proposal was not applied.");
        return;
      }
      await studio.adoptDiskModel(`Applied proposal ${proposal.id} (approved in the Studio)`);
      onDone("applied");
    } catch (err) {
      setError(text(err));
    } finally {
      setWorking(false);
    }
  };
  const discard = async () => {
    setWorking(true);
    try {
      await api.agentDiscard(proposal.id);
      onDone("discarded");
    } catch (err) {
      setError(text(err));
    } finally {
      setWorking(false);
    }
  };
  return (
    <div className={"proposal" + (proposal.stale ? " stale" : "")} data-testid="proposal-card" data-proposal={proposal.id}>
      <div className="proposal-head">
        <span className="mono">{proposal.id}</span>
        <span className={`badge ${proposal.status === "applied" ? "sev-ok" : proposal.stale ? "sev-warning" : "sev-info"}`}>{proposal.stale ? "stale" : proposal.status}</span>
        <span className="proposal-summary mono">{proposal.summary}</span>
        {proposal.caller ? <span className="muted">from {proposal.caller}</span> : null}
      </div>
      <div className="proposal-check">
        <Counts label="compiler before" counts={proposal.before} />
        <span className="muted">→</span>
        <Counts label="after" counts={proposal.after} />
        {proposal.new_errors ? <span className="problem">{proposal.new_errors} new error(s)</span> : <span className="ok-text">no new errors</span>}
        {(proposal.resolved_diagnostics ?? []).length > 0 ? <span className="ok-text">resolves {(proposal.resolved_diagnostics ?? []).map((d) => d.rule_id).join(", ")}</span> : null}
      </div>
      {(proposal.new_diagnostics ?? []).length > 0 ? (
        <ul className="out-lines">{(proposal.new_diagnostics ?? []).slice(0, 8).map((d, i) => <li key={i}><span className="mono">{d.rule_id}</span> {d.message}</li>)}</ul>
      ) : null}
      {needsAck ? (
        <div className="proposal-shared" role="alert" data-testid="proposal-shared-state">
          <div className="problem"><strong>Warning:</strong> {proposal.warning?.replace(/^WARNING:?\s*/, "")
            ?? "this change puts callbacks that share user state on different contexts; they will then run concurrently."}</div>
          <ul className="out-lines" data-testid="shared-state-list">
            {shared.map((item, i) => (
              <li key={i}><span className="mono">{item.rule_id}</span> {item.message}
                {item.lines && item.lines.length ? <span className="muted small mono"> ({item.lines.slice(0, 3).join("; ")})</span> : null}</li>
            ))}
          </ul>
          {pending ? (
            <label className="check">
              <input type="checkbox" checked={accepted} onChange={(e) => setAccepted(e.target.checked)} data-testid="proposal-accept-shared" />
              <span>I have made this state safe or accept the risk</span>
            </label>
          ) : null}
        </div>
      ) : null}
      {error ? <div className="problem" data-testid="proposal-error">{error}</div> : null}
      {pending ? (
        <div className="proposal-actions">
          <Button kind="primary" disabled={working || !!blocked} onClick={() => void apply()} testId="proposal-apply"
            title={blocked ?? "Approve and apply: the kernel re-validates, keeps a backup and writes the model file. One undo step in the editor."}>Apply</Button>
          <Button disabled={working} onClick={() => void discard()} testId="proposal-discard" title="Remove this proposal; the model is not touched">Discard</Button>
          <span className="muted">{blocked ?? "Nothing is applied until you click Apply. Your click is recorded in the audit log as the approval."}</span>
        </div>
      ) : null}
      {proposal.diff ? <DiffView diff={proposal.diff} /> : null}
    </div>
  );
}

function selectSubject(studio: ReturnType<typeof useStudio>, subject: string): boolean {
  const [kind, rest = ""] = subject.split(":", 2);
  const id = rest.split(/[./]/)[0];
  if (kind === "connection" && studio.model.assembly.connections.some((c) => c.id === id)) {
    studio.select({ kind: "connection", id });
  } else if ((kind === "instance" || kind === "context") && studio.model.assembly.instances.some((i) => i.id === id)) {
    studio.select({ kind: "instance", id });
  } else if (kind === "component" && studio.model.components.some((c) => c.id === id)) {
    studio.setComponentDialog({ id });
    return true;
  } else if (kind === "board" || kind === "deployment") {
    studio.setInspectorTab("deployment");
    return true;
  } else {
    return false;
  }
  studio.setInspectorTab("selection");
  return true;
}

export function ChecksPanel() {
  const studio = useStudio();
  const { agent, deploymentId, dirty } = studio;
  const [report, setReport] = useState<ChecksResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  const [explained, setExplained] = useState<Record<string, string>>({});
  const [proposals, setProposals] = useState<Record<number, Card>>({});
  const run = useCallback(async () => {
    if (!deploymentId) return;
    setWorking(true);
    setError(null);
    try {
      setReport(await api.agentChecks(deploymentId));
      setProposals({});
    } catch (err) {
      setError(text(err));
    } finally {
      setWorking(false);
    }
  }, [deploymentId]);
  useEffect(() => {
    if (agent.enabled) void run();
  }, [agent.enabled, run]);
  if (!agent.enabled) return <OffState what="Checks are deterministic analysers over the model, the selected deployment and your code (rules A-ARCH and A-CODE). No language model is involved." />;
  const explain = async (rule: string) => {
    if (explained[rule]) {
      setExplained(({ [rule]: _gone, ...rest }) => rest);
      return;
    }
    try {
      const row = await api.agentExplain(rule);
      setExplained((prev) => ({ ...prev, [rule]: row.found ? [row.fields.title, row.fields.rationale, row.fields.fix ? `Fix: ${row.fields.fix}` : ""].filter(Boolean).join(" ") : row.text }));
    } catch (err) {
      setExplained((prev) => ({ ...prev, [rule]: text(err) }));
    }
  };
  const propose = async (index: number, finding: Finding) => {
    if (!finding.fix) return;
    try {
      const result = await api.agentPropose(finding.fix.action, finding.fix.args);
      setProposals((prev) => ({ ...prev, [index]: result.proposal }));
    } catch (err) {
      setError(text(err));
    }
  };
  return (
    <div className="bottom-body" data-testid="checks-panel">
      <div className="bottom-bar">
        <Button small kind="primary" disabled={working} onClick={() => void run()} testId="checks-run">{working ? "Checking…" : "Run checks"}</Button>
        <span className="muted">Deterministic rules for <span className="mono">{deploymentId}</span>; no language model.</span>
        {dirty ? <span className="warn-text">Checks read the saved model file: save to include your latest edits.</span> : null}
        {report ? <span className="muted">{report.notes.join(" · ")}</span> : null}
      </div>
      {error ? <div className="problem code-pad" data-testid="checks-error">{error}</div> : null}
      {report && report.findings.length === 0 ? <div className="empty">No findings for {deploymentId}.</div> : null}
      {report && report.findings.length > 0 ? (
        <div className="table-wrap">
          <table className="table checks" data-testid="checks-table">
            <colgroup><col style={{ width: 84 }} /><col style={{ width: 104 }} /><col style={{ width: 200 }} /><col /><col style={{ width: 250 }} /></colgroup>
            <thead><tr><th>severity</th><th>rule</th><th>subject</th><th>finding</th><th>actions</th></tr></thead>
            <tbody>
              {report.findings.map((finding, index) => (
                <FindingRows key={index} finding={finding} explanation={explained[finding.rule_id]} proposal={proposals[index]}
                  onExplain={() => void explain(finding.rule_id)} onPropose={() => void propose(index, finding)}
                  onSelect={() => selectSubject(studio, finding.subject)}
                  onDone={(outcome) => { setProposals(({ [index]: _gone, ...rest }) => rest); if (outcome === "applied") void run(); }} />
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  );
}

function FindingRows({ finding, explanation, proposal, onExplain, onPropose, onSelect, onDone }: {
  finding: Finding; explanation?: string; proposal?: Card; onExplain: () => void; onPropose: () => void; onSelect: () => void;
  onDone: (outcome: "applied" | "discarded") => void;
}) {
  const extra: ReactNode[] = [];
  if (explanation) extra.push(<div key="e" className="finding-explain" data-testid="finding-explanation">{explanation}</div>);
  if (proposal) extra.push(<ProposalCard key="p" proposal={proposal} onDone={onDone} />);
  return (
    <>
      <tr className={`diag sev-row-${finding.severity} clickable`} data-testid="finding" data-rule={finding.rule_id}>
        <td><span className={`badge sev-${finding.severity}`}>{SEVERITY_LABEL[finding.severity] ?? finding.severity}</span></td>
        <td className="mono">{finding.rule_id}</td>
        <td><button type="button" className="link-btn mono" onClick={onSelect} title="Select on the canvas">{finding.subject}</button></td>
        <td>
          {finding.message}
          {finding.suggestion ? <div className="muted">{finding.suggestion}</div> : null}
          {finding.evidence ? <div className="finding-evidence mono" title={finding.evidence}>evidence: {finding.evidence}</div> : null}
        </td>
        <td className="finding-actions">
          <button type="button" className="link-btn" onClick={onExplain} data-testid="finding-explain">{explanation ? "Hide" : "Explain"}</button>
          {finding.fix ? <button type="button" className="link-btn strong" onClick={onPropose} data-testid="finding-propose" title="Creates a proposal; nothing is applied until you approve it">{finding.fix.label}</button> : null}
        </td>
      </tr>
      {extra.length > 0 ? <tr className="finding-extra"><td colSpan={5}>{extra}</td></tr> : null}
    </>
  );
}

export function ProposalsPanel() {
  const studio = useStudio();
  const { agent } = studio;
  const [list, setList] = useState<Card[]>([]);
  const [audit, setAudit] = useState<Record<string, unknown>[]>([]);
  const [open, setOpen] = useState<Card | null>(null);
  const [error, setError] = useState<string | null>(null);
  const refresh = useCallback(async () => {
    try {
      const result = await api.agentProposals();
      setList(result.proposals as Card[]);
      setAudit(result.audit);
      setError(null);
    } catch (err) {
      setError(text(err));
    }
  }, []);
  useEffect(() => {
    if (agent.enabled) void refresh();
  }, [agent.enabled, refresh, studio.model]);
  if (!agent.enabled) return <OffState what="Proposals are typed edits waiting for a person's decision. They are created by the Checks panel, the assistant, `wf agent call` or an MCP client working on the same project." />;
  const show = async (id: string) => {
    try {
      setOpen((await api.agentProposal(id)).proposal as Card);
    } catch (err) {
      setError(text(err));
    }
  };
  const pending = list.filter((p) => p.status === "pending");
  return (
    <div className="bottom-body proposals" data-testid="proposals-panel">
      <div className="bottom-bar">
        <Button small onClick={() => void refresh()} testId="proposals-refresh">Refresh</Button>
        <span className="muted">{pending.length} pending, {list.length - pending.length} other. Stored in <span className="mono">.wf/proposals</span>; nothing is applied without your approval.</span>
      </div>
      {error ? <div className="problem code-pad">{error}</div> : null}
      <div className="proposals-split">
        <div className="proposals-list">
          {list.length === 0 ? <div className="empty">No proposals yet. Use "Propose fix" in the Checks panel, ask the assistant, or let an MCP client propose an edit.</div> : null}
          {list.map((p) => (
            <button type="button" key={p.id} className={"proposal-item" + (open?.id === p.id ? " active" : "")} onClick={() => void show(p.id)} data-testid="proposal-item">
              <span className="mono">{p.id}</span>
              <span className={`badge ${p.status === "applied" ? "sev-ok" : p.stale ? "sev-warning" : "sev-info"}`}>{p.stale ? "stale" : p.status}</span>
              <span className="proposal-summary mono">{p.summary}</span>
            </button>
          ))}
          {open ? <ProposalCard proposal={open} onDone={() => { setOpen(null); void refresh(); }} /> : null}
        </div>
        <div className="audit" data-testid="audit-log">
          <div className="report-caption">Audit log (latest first, read-only)</div>
          <table className="table">
            <thead><tr><th>time</th><th>tool</th><th>effect</th><th>caller</th><th>result</th></tr></thead>
            <tbody>
              {audit.map((row, index) => (
                <tr key={index}>
                  <td className="mono">{String(row.ts ?? "").slice(11, 19)}</td>
                  <td className="mono">{String(row.tool ?? "")}</td>
                  <td>{String(row.effect ?? "")}</td>
                  <td>{String(row.caller ?? "")}{row.approved_by ? ` · approved by ${String(row.approved_by)}` : ""}</td>
                  <td>{row.ok === false ? <span className="problem">{String(row.error_code ?? "failed")}</span> : "ok"}{row.proposal_id ? <span className="mono muted"> {String(row.proposal_id)}</span> : null}</td>
                </tr>
              ))}
              {audit.length === 0 ? <tr><td colSpan={5} className="muted">No tool calls recorded yet.</td></tr> : null}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

export function AssistantPanel() {
  const studio = useStudio();
  const { agent, deploymentId } = studio;
  const [question, setQuestion] = useState("");
  const [reply, setReply] = useState<AssistantReply | null>(null);
  const [cards, setCards] = useState<Card[]>([]);
  const [working, setWorking] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [description, setDescription] = useState("");
  const [name, setName] = useState("");
  const [suggestion, setSuggestion] = useState<{ template: string | null; matched: string[]; title?: string } | null>(null);
  const [draft, setDraft] = useState<{ model_path?: string; diagnostics: Diagnostic[]; notes?: string[]; message?: string; created: boolean } | null>(null);
  if (!agent.enabled) return <OffState what="The assistant answers questions about this project with the deterministic tools, and with a language model only when one is configured." />;
  const ask = async (q: string) => {
    if (!q.trim()) return;
    setWorking("Asking");
    setError(null);
    setCards([]);
    try {
      const result = await api.agentAsk(q, deploymentId);
      setReply(result);
      const loaded: Card[] = [];
      for (const id of result.proposals.slice(0, 6)) loaded.push((await api.agentProposal(id)).proposal as Card);
      setCards(loaded);
    } catch (err) {
      setError(text(err));
    } finally {
      setWorking(null);
    }
  };
  const nameOk = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(name);
  const suggest = async () => {
    setError(null);
    try {
      const result = await api.suggestTemplate(description);
      setSuggestion({ template: result.template, matched: result.matched, title: result.ranking.find((r) => r.template === result.template)?.title });
    } catch (err) {
      setError(text(err));
    }
  };
  const draftNow = async () => {
    if (studio.dirty && !window.confirm("The open model has unsaved changes. Draft a new model and leave this one?")) return;
    setWorking("Drafting");
    setError(null);
    try {
      setDraft(await api.agentDraft(description, name));
    } catch (err) {
      setError(text(err));
    } finally {
      setWorking(null);
    }
  };
  const usage = reply?.usage ?? {};
  return (
    <div className="bottom-body assistant" data-testid="assistant-panel">
      <div className="assistant-cols">
        <div className="assistant-col">
          <div className="assistant-status" data-testid="assistant-status">
            {agent.provider
              ? <>Language model: <span className="mono">{agent.provider}{agent.model ? ` · ${agent.model}` : ""}</span>. Questions the deterministic tools cannot answer are sent to it, with the tool results it asks for.</>
              : <><strong>The language model is off.</strong> Answers come from the deterministic tools (validate, checks, summary, explain a rule id). To enable free-form questions set <span className="mono">WF_AGENT_PROVIDER</span> and the provider's key in the environment before starting <span className="mono">wf studio</span>.</>}
          </div>
          <form className="assistant-ask" onSubmit={(e) => { e.preventDefault(); void ask(question); }}>
            <input className="input" value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={4000}
              placeholder={agent.provider ? "Ask about this model, deployment or your code" : "validate · checks · summary · explain E-LINK-01"} aria-label="question" data-testid="assistant-question" />
            <Button kind="primary" disabled={!!working || !question.trim()} onClick={() => void ask(question)} testId="assistant-ask">{working === "Asking" ? "Asking…" : "Ask"}</Button>
          </form>
          <div className="assistant-quick">
            {["validate", "checks", "summary", "explain E-LINK-02"].map((q) => (
              <button type="button" key={q} className="filter-chip" onClick={() => { setQuestion(q); void ask(q); }}>{q}</button>
            ))}
          </div>
          {error ? <div className="problem" data-testid="assistant-error">{error}</div> : null}
          {reply ? (
            <div className="assistant-reply" data-testid="assistant-reply" data-mode={reply.mode}>
              {reply.note ? <div className="assistant-note" data-testid="assistant-note">{reply.note}</div> : null}
              <pre className="log answer" data-testid="assistant-answer">{reply.answer}</pre>
              <div className="muted assistant-usage" data-testid="assistant-usage">
                {reply.mode === "loop" || (usage.steps ?? 0) > 0
                  ? <>budget used: {usage.steps ?? 0} of {reply.budgets?.max_steps ?? "?"} steps · {usage.input_tokens ?? 0} of {reply.budgets?.max_input_tokens ?? "?"} input tokens · {usage.output_tokens ?? 0} of {reply.budgets?.max_output_tokens ?? "?"} output tokens{reply.stopped && reply.stopped !== "ok" ? ` · stopped: ${reply.stopped}` : ""}</>
                  : "budget used: 0 steps, 0 tokens (no language model call)"}
              </div>
              {cards.map((card) => <ProposalCard key={card.id} proposal={card} onDone={() => setCards((prev) => prev.filter((c) => c.id !== card.id))} />)}
            </div>
          ) : null}
        </div>
        <div className="assistant-col">
          <div className="report-caption">Draft an architecture from a description</div>
          <textarea className="input textarea" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={4000} rows={3}
            placeholder="For example: a Linux application that sends PDUs through an FPGA accelerator and counts what comes back" aria-label="architecture description" data-testid="draft-description" />
          {agent.provider ? (
            <div className="assistant-ask">
              <input className={"input mono" + (name && !nameOk ? " invalid" : "")} placeholder="new-project-name" value={name} onChange={(e) => setName(e.target.value)} aria-label="new project directory name" data-testid="draft-name" />
              <Button kind="primary" disabled={!!working || !description.trim() || !nameOk} onClick={() => void draftNow()} testId="draft-run"
                title="The language model picks catalogue components by id; the kernel builds the model and the compiler validates it. Written as a new file only.">{working === "Drafting" ? "Drafting…" : `Draft with ${agent.provider}`}</Button>
            </div>
          ) : null}
          <div className="assistant-ask">
            <Button disabled={!description.trim()} onClick={() => void suggest()} testId="draft-suggest">Template suggestion (no language model)</Button>
            <span className="muted">Picks the closest template by keywords in your text.</span>
          </div>
          {suggestion ? (
            <div className="assistant-note" data-testid="draft-suggestion">
              {suggestion.template
                ? <>Template suggestion (no language model): <strong>{suggestion.title}</strong>, matched on <span className="mono">{suggestion.matched.join(", ")}</span>. <button type="button" className="link-btn" onClick={() => studio.setGallery(true, suggestion.template)} data-testid="draft-open-gallery">Open it in the gallery</button></>
                : <>No template matches these words. <button type="button" className="link-btn" onClick={() => studio.setGallery(true)}>Browse the gallery</button></>}
            </div>
          ) : null}
          {draft && !draft.created ? <div className="assistant-note" data-testid="draft-result">{draft.message}</div> : null}
        </div>
      </div>
      {draft?.created ? (
        <div className="modal-backdrop">
          <div className="modal modal-small" role="dialog" aria-modal="true" aria-label="Drafted model" data-testid="draft-created">
            <header className="modal-head"><h2>Draft written to a new model file</h2></header>
            <div className="modal-body">
              <div className="mono">{draft.model_path}</div>
              <div className="assistant-note">{draft.message} The language model chose components and wiring by catalogue id; every definition was copied from the catalogue and checked by the compiler.</div>
              {draft.diagnostics.length === 0 ? <div className="ok-text">The compiler reports no diagnostics.</div> : (
                <ul className="out-lines">{draft.diagnostics.slice(0, 20).map((d, i) => <li key={i} className={d.severity === "error" ? "problem" : ""}><span className="mono">{d.rule_id}</span> {d.message}</li>)}</ul>
              )}
              {(draft.notes ?? []).length > 0 ? <ul className="out-lines muted">{(draft.notes ?? []).map((n, i) => <li key={i}>{n}</li>)}</ul> : null}
            </div>
            <footer className="modal-foot"><Button kind="primary" onClick={() => window.location.reload()} testId="draft-open">Open the drafted model</Button></footer>
          </div>
        </div>
      ) : null}
    </div>
  );
}
