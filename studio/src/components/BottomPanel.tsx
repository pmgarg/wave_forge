import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useStudio } from "../studio";
import type { OutputEntry } from "../studio";
import { deploymentOfPath, resolvePath } from "../paths";
import type { PathTarget } from "../paths";
import { CodePanel } from "./CodePanel";
import { AssistantPanel, ChecksPanel, ProposalsPanel } from "./AgentPanels";
import type { Diagnostic, FileContent, FileEntry } from "../types";

const SEVERITY_LABEL = { error: "error", warning: "warning", info: "note" } as const;

function DiagnosticsTab() {
  const studio = useStudio();
  const { diagnostics, diagnosticsModel, deploymentId, validating, serviceError } = studio;
  const [onlyCurrent, setOnlyCurrent] = useState(false);
  const shown = useMemo(() => diagnostics.filter((d) => {
    if (!onlyCurrent) return true;
    const dep = deploymentOfPath(diagnosticsModel, d.path);
    return dep === null || dep === deploymentId;
  }), [diagnostics, diagnosticsModel, deploymentId, onlyCurrent]);

  const go = (target: PathTarget | null) => {
    if (!target) return;
    if (target.kind === "instance" || target.kind === "connection") {
      studio.select(target);
      studio.setInspectorTab("selection");
    } else if (target.kind === "component") {
      studio.setComponentDialog({ id: target.id });
    } else if (target.kind === "types") {
      studio.setLeftTab("types");
    } else if (target.kind === "deployment") {
      studio.setDeploymentId(target.id);
      studio.setInspectorTab("deployment");
      if (target.instance) studio.select({ kind: "instance", id: target.instance });
      else if (target.connection) studio.select({ kind: "connection", id: target.connection });
    } else {
      studio.select(null);
      studio.setInspectorTab("selection");
    }
  };

  return (
    <div className="bottom-body" data-testid="diagnostics-panel">
      <div className="bottom-bar">
        <label className="check"><input type="checkbox" checked={onlyCurrent} onChange={(e) => setOnlyCurrent(e.target.checked)} />
          <span>only model-wide and <span className="mono">{deploymentId}</span></span></label>
        <span className="muted">{validating ? "checking…" : "checked by the compiler on every change"}</span>
        {serviceError ? <span className="problem">{serviceError}</span> : null}
      </div>
      {shown.length === 0 ? (
        <div className="empty" data-testid="diagnostics-empty">{diagnostics.length === 0 ? "No diagnostics. The model resolves for every deployment." : "No diagnostics for this deployment."}</div>
      ) : (
        <div className="table-scroll">
          <table className="table diag-table">
            <thead><tr><th>severity</th><th>rule</th><th>where</th><th>message</th></tr></thead>
            <tbody>
              {shown.map((diag: Diagnostic, index) => {
                const resolved = resolvePath(diagnosticsModel, diag.path);
                return (
                  <tr
                    key={`${diag.rule_id}|${diag.path}|${index}`}
                    className={`diag sev-row-${diag.severity}` + (resolved.target ? " clickable" : "")}
                    onClick={() => go(resolved.target)}
                    data-testid="diagnostic"
                    data-rule={diag.rule_id}
                    data-severity={diag.severity}
                  >
                    <td><span className={`badge sev-${diag.severity}`}>{SEVERITY_LABEL[diag.severity]}</span></td>
                    <td className="mono">{diag.rule_id}</td>
                    <td title={diag.path}>{resolved.label}</td>
                    <td>{diag.message}{diag.hint ? <span className="muted"> — {diag.hint}</span> : null}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// --- WF_RESULT report -------------------------------------------------------------------

type Json = Record<string, unknown>;
const isObject = (value: unknown): value is Json => typeof value === "object" && value !== null && !Array.isArray(value);

/** Finds the per-process WF_RESULT objects wherever the run report keeps them. */
function processResults(report: unknown, depth = 0): Json[] {
  if (depth > 4) return [];
  if (Array.isArray(report)) return report.flatMap((item) => processResults(item, depth + 1));
  if (!isObject(report)) return [];
  if (typeof report.process === "string" && ("instances" in report || "status" in report)) return [report];
  return Object.values(report).flatMap((value) => processResults(value, depth + 1));
}

/** A value in a report table: a struct property as {a=1, b=2}, a sequence as [1, 2], an empty string as "". */
function reportValue(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(reportValue).join(", ")}]`;
  if (isObject(value)) return `{${Object.entries(value).map(([k, v]) => `${k}=${reportValue(v)}`).join(", ")}}`;
  if (value === "") return '""';
  return String(value);
}

function StatTable({ title, rows, columns, first }: { title: string; rows: Json; columns?: string[]; first: string }) {
  const entries = Object.entries(rows).filter(([, value]) => isObject(value)) as [string, Json][];
  if (entries.length === 0) return null;
  const cols = columns ?? [...new Set(entries.flatMap(([, value]) => Object.keys(value)))];
  return (
    <table className="table report-table">
      <caption>{title}</caption>
      <thead><tr><th>{first}</th>{cols.map((c) => <th key={c} className="num">{c.replace(/_/g, " ")}</th>)}</tr></thead>
      <tbody>
        {entries.map(([name, value]) => (
          <tr key={name}>
            <td className="mono">{name}</td>
            {cols.map((c) => {
              const cell = value[c];
              const bad = typeof cell === "number" && cell > 0 && ["dropped", "deadline_miss", "timer_overruns", "full"].includes(c);
              return <td key={c} className={"num mono" + (bad ? " bad" : "")}>{cell === undefined ? "" : isObject(cell) ? Object.entries(cell).map(([k, v]) => `${k}=${reportValue(v)}`).join("  ") : String(cell)}</td>;
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** What `wf run` says about one process besides its WF_RESULT: how it ran, what went wrong, its log lines. */
function ProcessNotes({ wrapper }: { wrapper: unknown }) {
  if (!isObject(wrapper)) return null;
  const log = Array.isArray(wrapper.log) ? wrapper.log.filter((line): line is string => typeof line === "string") : [];
  const facts = [
    typeof wrapper.execution === "string" ? wrapper.execution.replace(/_/g, " ") : null,
    typeof wrapper.exit_code === "number" ? `exit code ${wrapper.exit_code}` : null,
    typeof wrapper.stopped_by === "string" ? `stopped by ${wrapper.stopped_by}` : null,
  ].filter(Boolean);
  return (
    <div className="report-notes" data-testid="report-notes">
      {facts.length > 0 ? <div className="muted">{facts.join(" · ")}</div> : null}
      {typeof wrapper.problem === "string" && wrapper.problem ? <div className="problem">{wrapper.problem}</div> : null}
      {log.length > 0 ? <pre className="log report-log">{log.join("\n")}</pre> : null}
    </div>
  );
}

/** Plain words for the two results a first run usually gives: it never stopped, or nothing was sent. */
export function runExplanations(report: unknown): { kind: "problem" | "note"; text: string }[] {
  if (!isObject(report)) return [];
  const out: { kind: "problem" | "note"; text: string }[] = [];
  const duration = typeof report.duration_ms === "number" ? report.duration_ms : 0;
  if (report.timed_out === true) {
    out.push({ kind: "problem", text: `The run was ended by the ${String(report.timeout_s ?? "")} s time limit: no component requested stop and no duration was given. `
      + "Set \"run for\" in the toolbar so that a waveform without stop logic ends normally, or call <Component>_request_stop(self) in your code when the work is done." });
  } else if (duration > 0 && typeof report.elapsed_s === "number" && report.elapsed_s * 1000 >= duration * 0.95) {
    out.push({ kind: "note", text: `Ended normally after the requested ${duration} ms; no component requested stop earlier.` });
  }
  const summary = isObject(report.summary) && isObject(report.summary.connections) ? Object.values(report.summary.connections).filter(isObject) : [];
  if (summary.length > 0 && summary.every((c) => !c.sent && !c.delivered)) {
    out.push({ kind: "problem", text: "No message crossed any connection. Freshly generated skeletons contain no logic yet: select a block, open the Code tab and fill in \"Your code\". "
      + "Templates and library components come with reference logic that sends and counts messages." });
  }
  return out;
}

function HeapFacts({ proc }: { proc: Json }) {
  if (!("heap_guard" in proc)) return null;
  if (!proc.heap_guard) return <span className="warn-text" data-testid="heap-fact">heap guard off: not measured</span>;
  const violations = Number(proc.heap_violations ?? 0);
  return <span className={violations > 0 ? "problem" : "ok-text"} data-testid="heap-fact">heap guard on: {violations} violation{violations === 1 ? "" : "s"}</span>;
}

function ReportView({ report }: { report: unknown }) {
  const processes = processResults(report);
  const explained = runExplanations(report);
  const top = isObject(report) ? Object.entries(report).filter(([, v]) => ["string", "number", "boolean"].includes(typeof v)) : [];
  if (processes.length === 0) {
    return <pre className="log" data-testid="report-raw">{JSON.stringify(report, null, 2)}</pre>;
  }
  return (
    <div className="report" data-testid="report">
      {explained.map((e, i) => <div key={i} className={e.kind === "problem" ? "explain explain-problem" : "explain"} data-testid="run-explanation">{e.text}</div>)}
      {top.length > 0 ? <div className="report-top">{top.map(([k, v]) => <span key={k}><span className="muted">{k.replace(/_/g, " ")}</span> <span className="mono">{String(v)}</span></span>)}</div> : null}
      {processes.map((proc, index) => (
        <div className="report-process" key={index}>
          <div className="report-head">
            <span className="mono">{String(proc.process)}</span>
            <span className={`badge ${proc.status === "ok" ? "sev-ok" : "sev-error"}`}>{String(proc.status ?? "?")}</span>
            <HeapFacts proc={proc} />
          </div>
          <ProcessNotes wrapper={isObject(report) && isObject(report.processes) ? report.processes[String(proc.process)] : undefined} />
          {isObject(proc.instances) ? <StatTable title="Instances" first="instance" rows={proc.instances} columns={["state", "properties"]} /> : null}
          {isObject(proc.connections) ? <StatTable title="Connections" first="connection" rows={proc.connections} /> : null}
          {isObject(proc.contexts) ? <StatTable title="Execution contexts" first="context" rows={proc.contexts} /> : null}
        </div>
      ))}
    </div>
  );
}

/** `wf test --json`: the verdict, the component-test table, then the system run. */
function TestReportView({ report }: { report: unknown }) {
  if (!isObject(report)) return null;
  const component = isObject(report.component_tests) ? report.component_tests : {};
  const tests = isObject(component.tests) ? Object.entries(component.tests).filter(([, v]) => isObject(v)) as [string, Json][] : [];
  const system = isObject(report.system) ? report.system : {};
  const acceptance = isObject(system.acceptance) ? Object.entries(system.acceptance) : [];
  const notes = [...(Array.isArray(report.notes) ? report.notes : []), ...(Array.isArray(component.notes) ? component.notes : [])].filter((n): n is string => typeof n === "string");
  return (
    <div className="report" data-testid="test-report">
      <div className="report-top">
        <span className={`badge ${report.verdict === "PASS" ? "sev-ok" : "sev-error"}`} data-testid="test-verdict">{String(report.verdict ?? "?")}</span>
        <span><span className="muted">component tests</span> <span className="mono">{String(component.passed ?? 0)} passed, {String(component.failed ?? 0)} failed</span></span>
        {acceptance.map(([k, v]) => <span key={k}><span className="muted">{k.replace(/_/g, " ")}</span> <span className={"mono" + (v === true ? " ok-text" : " problem")}>{v === true ? "yes" : "no"}</span></span>)}
        {report.strict === true
          ? <span data-testid="test-heap"><span className="muted">heap guard on, violations</span> <span className={"mono" + (Number(report.heap_violations ?? 0) > 0 ? " problem" : " ok-text")}>{String(report.heap_violations ?? 0)}</span></span>
          : <span className="warn-text" data-testid="test-heap">heap guard off: not measured</span>}
      </div>
      {tests.length > 0 ? (
        <table className="table report-table" data-testid="component-tests">
          <caption>Component tests</caption>
          <thead><tr><th>test program</th><th>result</th><th className="num">test cases</th><th className="num">checks</th><th>detail</th></tr></thead>
          <tbody>
            {tests.map(([name, t]) => (
              <tr key={name}>
                <td className="mono">{name}</td>
                <td><span className={`badge ${t.status === "passed" ? "sev-ok" : "sev-error"}`}>{String(t.status ?? "?")}</span></td>
                <td className="num mono">{isObject(t.result) ? `${String(t.result.tests ?? "?")} (${String(t.result.failed ?? 0)} failed)` : ""}</td>
                <td className="num mono">{isObject(t.result) ? `${String(t.result.checks ?? "?")} (${String(t.result.checks_failed ?? 0)} failed)` : ""}</td>
                <td>{String(t.message ?? t.detail ?? (t.status === "passed" ? "" : t.verdict ?? "")).slice(0, 240)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : <div className="muted">No component tests ran.</div>}
      {notes.length > 0 ? <ul className="out-lines">{notes.map((n, i) => <li key={i}>{n}</li>)}</ul> : null}
      {isObject(system.run) ? <ReportView report={system.run} /> : null}
    </div>
  );
}

function FileLinks({ label, base, files }: { label: string; base: string; files: string[] }) {
  const studio = useStudio();
  if (files.length === 0) return null;
  return (
    <details className="file-links">
      <summary>{label} ({files.length})</summary>
      <ul>
        {files.map((file) => (
          <li key={file}>
            <button type="button" className="link-btn mono" onClick={() => {
              studio.setOpenFile(`${base}/${file}`);
              studio.setBottomTab("files");
            }}>{file}</button>
          </li>
        ))}
      </ul>
    </details>
  );
}

function OutputEntryView({ entry }: { entry: OutputEntry }) {
  const studio = useStudio();
  return (
    <div className={`out-entry out-${entry.status}`} data-testid="output-entry" data-kind={entry.kind}>
      <div className="out-head">
        <span className="out-time mono">{entry.time}</span>
        <span className={`badge sev-${entry.status === "ok" ? "ok" : entry.status === "fail" ? "error" : "info"}`}>{entry.status === "ok" ? "ok" : entry.status === "fail" ? "failed" : "note"}</span>
        <span className="out-title">{entry.title}</span>
      </div>
      {entry.kind === "note" && entry.lines ? <ul className="out-lines">{entry.lines.map((line, i) => <li key={i}>{line}</li>)}</ul> : null}
      {entry.kind === "generate" ? (
        <div className="out-detail">
          {entry.result.summary ? (
            <>
              <div className="muted">
                {/* DEMO-AUDIT: the backends that wrote files, as `wf generate` prints them (fpga only with FPGA parts) */}
                backends: {(entry.result.summary.backends_with_files ?? entry.result.summary.backends).length
                  ? (entry.result.summary.backends_with_files ?? entry.result.summary.backends).join(", ") : "none installed"} ·
                {" "}{entry.result.summary.kept_user_files.length} user file(s) kept · {entry.result.summary.removed.length} removed
                {entry.result.summary.orphan_user_files.length ? ` · ${entry.result.summary.orphan_user_files.length} orphan user file(s)` : ""}
              </div>
              {entry.result.message ? <div className="problem">{entry.result.message}</div> : null}
              {(entry.result.seeded ?? []).filter((s) => s.files.length > 0).map((s) => (
                <div key={s.component} className="explain" data-testid="seeded-logic">
                  Reference logic copied for <span className="mono">{s.component}</span> ({s.source}) into <span className="mono">{s.dir}</span>: {s.files.join(", ")}. The files are yours now and are never overwritten.
                </div>
              ))}
              {entry.result.board_qualification === "illustrative" ? <div className="banner-inline">Illustrative pack: generated code has not run on hardware.</div> : null}
              <FileLinks label="written" base={entry.result.out ?? ""} files={entry.result.summary.written.filter((f) => !f.startsWith("user/"))} />
              <FileLinks label="user files created" base={entry.result.user_dir ?? "user"} files={entry.result.summary.written.filter((f) => f.startsWith("user/")).map((f) => f.slice(5))} />
            </>
          ) : null}
          {entry.result.conflict ? (
            <div>
              <div className="problem">{entry.result.conflict}</div>
              <button type="button" className="link-btn danger" onClick={() => {
                if (window.confirm("Overwrite generated files that were edited by hand? User-owned files are never touched.")) void studio.generate(true);
              }}>Regenerate and discard hand edits to generated files</button>
            </div>
          ) : null}
          {!entry.result.ok && entry.result.diagnostics.length > 0 ? (
            <ul className="out-lines">{entry.result.diagnostics.filter((d) => d.severity === "error").slice(0, 10).map((d, i) => <li key={i}><span className="mono">{d.rule_id}</span> {d.message}</li>)}</ul>
          ) : null}
        </div>
      ) : null}
      {entry.kind === "job" ? (
        <div className="out-detail">
          {entry.result.message ? <div className={entry.result.available ? "problem" : "muted"}>{entry.result.message}</div> : null}
          {entry.result.command ? <div className="mono muted">$ {entry.result.command}</div> : null}
          {entry.result.report !== undefined && entry.job === "test" ? <TestReportView report={entry.result.report} /> : null}
          {entry.result.report !== undefined && entry.job !== "test" ? <ReportView report={entry.result.report} /> : null}
          {entry.result.stderr_tail ? <details open={entry.status === "fail"}><summary>stderr{entry.result.stderr_truncated ? " (tail)" : ""}</summary><pre className="log">{entry.result.stderr_tail}</pre></details> : null}
          {entry.result.stdout_tail ? <details open={entry.status === "fail" && !entry.result.stderr_tail}><summary>stdout{entry.result.stdout_truncated ? " (tail)" : ""}</summary><pre className="log">{entry.result.stdout_tail}</pre></details> : null}
        </div>
      ) : null}
    </div>
  );
}

function OutputTab() {
  const { output, busy } = useStudio();
  return (
    <div className="bottom-body output" data-testid="output-panel">
      {busy ? <div className="out-busy">{busy}…</div> : null}
      {output.length === 0 && !busy ? <div className="empty">Results of Save, Generate, Build and Run appear here.</div> : null}
      {[...output].reverse().map((entry) => <OutputEntryView key={entry.id} entry={entry} />)}
    </div>
  );
}

function FilesTab() {
  const studio = useStudio();
  const { deploymentId, openFile, filesVersion } = studio;
  const [files, setFiles] = useState<FileEntry[]>([]);
  const [truncated, setTruncated] = useState(false);
  const [content, setContent] = useState<FileContent | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api.tree().then((result) => {
      if (!live) return;
      setFiles(result.files);
      setTruncated(result.truncated);
    }).catch(() => live && setFiles([]));
    return () => { live = false; };
  }, [filesVersion]);
  useEffect(() => {
    if (!openFile) {
      setContent(null);
      return undefined;
    }
    let live = true;
    setError(null);
    api.file(openFile).then((result) => live && setContent(result)).catch((err) => {
      if (!live) return;
      setContent(null);
      setError(String(err.message ?? err));
    });
    return () => { live = false; };
  }, [openFile, filesVersion]);
  const groups = useMemo(() => {
    const prefix = `out/${deploymentId}/`;
    return [
      { title: `out/${deploymentId}`, items: files.filter((f) => f.path.startsWith(prefix)), strip: prefix.length },
      { title: "user", items: files.filter((f) => f.path.startsWith("user/")), strip: 5 },
    ];
  }, [files, deploymentId]);
  return (
    <div className="bottom-body files" data-testid="files-panel">
      <div className="files-list">
        {groups.map((group) => (
          <div key={group.title}>
            <div className="files-group mono">{group.title} <span className="muted">({group.items.length})</span></div>
            {group.items.length === 0 ? <div className="empty small">{group.title === "user" ? "No user files yet." : "Nothing generated for this deployment yet."}</div> : null}
            {group.items.map((file) => (
              <button type="button" key={file.path} className={"file-item mono" + (file.path === openFile ? " active" : "")}
                onClick={() => studio.setOpenFile(file.path)} title={`${file.size} bytes`}>{file.path.slice(group.strip)}</button>
            ))}
          </div>
        ))}
        {truncated ? <div className="muted small">The list is truncated.</div> : null}
      </div>
      <div className="files-view">
        {error ? <div className="problem">{error}</div> : null}
        {content ? (
          <>
            <div className="files-path mono">{content.path} <span className="muted">· {content.size} bytes{content.truncated ? " · truncated" : ""} · read-only</span></div>
            {content.binary ? <div className="empty">Binary file.</div> : <pre className="log code" data-testid="file-content">{content.content}</pre>}
          </>
        ) : !error ? <div className="empty">Select a generated file to view it. Generated files are disposable; put your logic in the user files.</div> : null}
      </div>
    </div>
  );
}

function JsonTab() {
  const { model, dirty } = useStudio();
  const text = useMemo(() => JSON.stringify(model, null, 2), [model]);
  return (
    <div className="bottom-body" data-testid="json-panel">
      <div className="bottom-bar"><span className="muted">Read-only view of the model as it will be saved{dirty ? " (unsaved changes)" : ""}.</span></div>
      <pre className="log code json" data-testid="model-json">{text}</pre>
    </div>
  );
}

export function BottomPanel() {
  const studio = useStudio();
  const { diagnostics, bottomTab, output, agent } = studio;
  const counts = useMemo(() => ({
    error: diagnostics.filter((d) => d.severity === "error").length,
    warning: diagnostics.filter((d) => d.severity === "warning").length,
    info: diagnostics.filter((d) => d.severity === "info").length,
  }), [diagnostics]);
  const tab = (id: typeof bottomTab, label: React.ReactNode) => (
    <button type="button" role="tab" aria-selected={bottomTab === id} className={"tab" + (bottomTab === id ? " active" : "")}
      onClick={() => studio.setBottomTab(id)} data-testid={`bottom-tab-${id}`}>{label}</button>
  );
  return (
    <section className="bottom" data-testid="bottom-panel">
      <div className="tabs" role="tablist">
        {tab("diagnostics", <>
          Diagnostics
          <span className={"count sev-error" + (counts.error ? "" : " zero")} data-testid="count-errors" title="errors">{counts.error}</span>
          <span className={"count sev-warning" + (counts.warning ? "" : " zero")} data-testid="count-warnings" title="warnings">{counts.warning}</span>
          <span className={"count sev-info" + (counts.info ? "" : " zero")} data-testid="count-notes" title="notes">{counts.info}</span>
        </>)}
        {tab("output", <>Output{output.length ? <span className="count zero">{output.length}</span> : null}</>)}
        {tab("code", "Code")}
        {tab("files", "Files")}
        {tab("json", "Model JSON")}
        <span className="tab-sep" aria-hidden="true" />
        {tab("checks", <>Checks{agent.enabled ? null : <span className="tab-off">off</span>}</>)}
        {tab("proposals", "Proposals")}
        {tab("assistant", "Assistant")}
      </div>
      {bottomTab === "diagnostics" ? <DiagnosticsTab /> : bottomTab === "output" ? <OutputTab /> : bottomTab === "code" ? <CodePanel />
        : bottomTab === "files" ? <FilesTab /> : bottomTab === "json" ? <JsonTab />
        : bottomTab === "checks" ? <ChecksPanel /> : bottomTab === "proposals" ? <ProposalsPanel /> : <AssistantPanel />}
    </section>
  );
}
