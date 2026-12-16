// Editor state. The model is the document; every change goes through edit() as one
// transaction with undo/redo. Diagnostics and transport legality always come from the service.
import { createContext, useCallback, useContext, useEffect, useMemo, useReducer, useRef, useState } from "react";
import type { ReactNode } from "react";
import { api, ApiFailure } from "./api";
import { packOf } from "./modelOps";
import type {
  AgentStatus, Deployment, Diagnostic, GenerateResponse, JobResponse, Layout, LayoutMode, Model, OutputState, PackSummary, Positions,
  RunSummary, Selection, Session, TransportsResponse,
} from "./types";

const HISTORY_LIMIT = 200;
/** Preference among legal transports when the editor proposes a binding (a default, not a rule). */
const TRANSPORT_PREFERENCE = ["local_queue", "shm_ring", "axi_stream", "axi_lite", "rpmsg", "unix_socket", "direct"];

interface History { past: Model[]; present: Model; future: Model[] }
type HistoryAction =
  | { type: "commit"; model: Model; amend: boolean }
  | { type: "undo" }
  | { type: "redo" }
  | { type: "reset"; model: Model };

function historyReducer(state: History, action: HistoryAction): History {
  switch (action.type) {
    case "commit":
      if (action.amend && state.past.length > 0) return { ...state, present: action.model };
      return { past: [...state.past.slice(-HISTORY_LIMIT + 1), state.present], present: action.model, future: [] };
    case "undo":
      if (state.past.length === 0) return state;
      return { past: state.past.slice(0, -1), present: state.past[state.past.length - 1], future: [state.present, ...state.future] };
    case "redo":
      if (state.future.length === 0) return state;
      return { past: [...state.past, state.present], present: state.future[0], future: state.future.slice(1) };
    case "reset":
      return { past: [], present: action.model, future: [] };
  }
}

export type OutputEntry =
  | { id: number; time: string; kind: "note"; status: "ok" | "fail" | "info"; title: string; lines?: string[] }
  | { id: number; time: string; kind: "generate"; status: "ok" | "fail"; title: string; result: GenerateResponse }
  | { id: number; time: string; kind: "job"; status: "ok" | "fail" | "info"; title: string; job: JobKind; result: JobResponse };
// Distributive Omit so each variant keeps its own fields.
type NewEntry = OutputEntry extends infer E ? (E extends OutputEntry ? Omit<E, "id" | "time"> : never) : never;

export type JobKind = "build" | "run" | "test";
export type Step = "generate" | "build" | "test" | "run";
export type StepRecord = { ok: boolean; model: Model };
export interface Toast { id: number; kind: "info" | "warn"; text: string; actionLabel?: string; action?: () => void }
export type BottomTab = "diagnostics" | "output" | "code" | "files" | "json" | "checks" | "proposals" | "assistant";
export type InspectorTab = "selection" | "deployment";
export type LeftTab = "components" | "types";

export interface Studio {
  session: Session;
  model: Model;
  layout: Layout;
  selection: Selection;
  deployment: Deployment | undefined;
  deploymentId: string;
  pack: PackSummary | undefined;
  dirty: boolean;
  readOnlyReason: string | null;
  canUndo: boolean;
  canRedo: boolean;
  diagnostics: Diagnostic[];
  diagnosticsModel: Model | null;
  validating: boolean;
  serviceError: string | null;
  transports: TransportsResponse | null;
  output: OutputEntry[];
  busy: string | null;
  externalChange: boolean;
  bottomTab: BottomTab;
  inspectorTab: InspectorTab;
  leftTab: LeftTab;
  componentDialog: { id: string | null } | null;
  openFile: string | null;
  filesVersion: number;
  edit: (fn: (draft: Model) => void, options?: { amend?: boolean }) => boolean;
  undo: () => void;
  redo: () => void;
  select: (selection: Selection) => void;
  setDeploymentId: (id: string) => void;
  layoutMode: LayoutMode;
  setLayoutMode: (mode: LayoutMode) => void;
  /** Store positions for the current layout mode (written to the sidecar). */
  setNodePositions: (positions: Positions, replace?: boolean) => void;
  adoptPositions: (positions: Positions) => void;
  results: RunSummary | null;
  steps: Partial<Record<Step, StepRecord>>;
  outputState: OutputState | null;
  toasts: Toast[];
  toast: (text: string, options?: { kind?: "info" | "warn"; actionLabel?: string; action?: () => void }) => void;
  dismissToast: (id: number) => void;
  gallery: { suggestion: string | null } | null;
  setGallery: (open: boolean, suggestion?: string | null) => void;
  agent: AgentStatus;
  setAgentEnabled: (enabled: boolean) => Promise<void>;
  /** Take the model that another tool wrote to the file (an applied proposal) as one undoable step. */
  adoptDiskModel: (title: string) => Promise<boolean>;
  test: (strict: boolean) => Promise<boolean>;
  runAll: (strict: boolean, durationMs: number | null, runnable?: boolean) => Promise<void>;
  renameLayoutNode: (oldId: string, newId: string) => void;
  setBottomTab: (tab: BottomTab) => void;
  setInspectorTab: (tab: InspectorTab) => void;
  setLeftTab: (tab: LeftTab) => void;
  setComponentDialog: (dialog: { id: string | null } | null) => void;
  setOpenFile: (path: string | null) => void;
  note: (status: "ok" | "fail" | "info", title: string, lines?: string[]) => void;
  save: () => Promise<boolean>;
  validateNow: () => Promise<void>;
  generate: (force?: boolean) => Promise<boolean>;
  build: (strict: boolean) => Promise<boolean>;
  run: (durationMs: number | null) => Promise<boolean>;
  autoBind: (deploymentIds?: string[], onlyConnections?: string[], amend?: boolean) => Promise<void>;
  reload: () => Promise<void>;
}

const StudioContext = createContext<Studio | null>(null);

export function useStudio(): Studio {
  const studio = useContext(StudioContext);
  if (!studio) throw new Error("useStudio outside StudioProvider");
  return studio;
}

const NO_STEPS: Partial<Record<Step, StepRecord>> = {};
const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

/** The merged per-instance and per-connection results of `wf run --json` (also found inside a `wf test` report). */
export function runSummaryOf(report: unknown): RunSummary | null {
  if (!isObj(report)) return null;
  const run = isObj(report.system) && isObj(report.system.run) ? report.system.run : report;
  const summary = run.summary;
  if (!isObj(summary) || !isObj(summary.instances) || !isObj(summary.connections)) return null;
  return { ok: run.ok === true, instances: summary.instances as RunSummary["instances"], connections: summary.connections as RunSummary["connections"] };
}

function testBuildOk(report: unknown): boolean {
  return isObj(report) && isObj(report.build) && report.build.exit_code === 0;
}

const clock = () => new Date().toLocaleTimeString([], { hour12: false });
const failureText = (err: unknown) => (err instanceof ApiFailure ? err.message : String((err as Error)?.message ?? err));

export function StudioProvider({ session: initialSession, children }: { session: Session; children: ReactNode }) {
  const [session, setSession] = useState(initialSession);
  const [history, dispatch] = useReducer(historyReducer, { past: [], present: initialSession.model as Model, future: [] });
  const model = history.present;
  const modelRef = useRef(model);
  modelRef.current = model;

  const [savedJson, setSavedJson] = useState(() => JSON.stringify(initialSession.model));
  const [baseSha, setBaseSha] = useState(initialSession.model_sha256);
  const baseShaRef = useRef(baseSha);
  baseShaRef.current = baseSha;
  const [layout, setLayout] = useState<Layout>(initialSession.layout);
  const layoutRef = useRef(layout);
  layoutRef.current = layout;
  const [rawSelection, setSelection] = useState<Selection>(null);
  const [rawDeploymentId, setDeploymentId] = useState(model.deployments[0]?.id ?? "");
  const [diagnostics, setDiagnostics] = useState<Diagnostic[]>([]);
  const [diagnosticsModel, setDiagnosticsModel] = useState<Model | null>(null);
  const [validating, setValidating] = useState(false);
  const [serviceError, setServiceError] = useState<string | null>(null);
  const [transports, setTransports] = useState<TransportsResponse | null>(null);
  const [output, setOutput] = useState<OutputEntry[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const busyRef = useRef<string | null>(null);
  const [externalChange, setExternalChange] = useState(false);
  const [bottomTab, setBottomTab] = useState<BottomTab>("diagnostics");
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("selection");
  const [leftTab, setLeftTab] = useState<LeftTab>("components");
  const [componentDialog, setComponentDialog] = useState<{ id: string | null } | null>(null);
  const [openFile, setOpenFile] = useState<string | null>(null);
  const [filesVersion, setFilesVersion] = useState(0);
  const entryId = useRef(0);
  const [runRecord, setRunRecord] = useState<{ model: Model; deploymentId: string; summary: RunSummary } | null>(null);
  const [stepRecords, setStepRecords] = useState<Record<string, Partial<Record<Step, StepRecord>>>>({});
  const [outputState, setOutputState] = useState<OutputState | null>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [gallery, setGalleryState] = useState<{ suggestion: string | null } | null>(null);
  const setGallery = useCallback((open: boolean, suggestion: string | null = null) => setGalleryState(open ? { suggestion } : null), []);
  const [agent, setAgent] = useState<AgentStatus>(initialSession.agent ?? { enabled: false, provider: null, model: null });
  const toastId = useRef(0);

  const deployment = model.deployments.find((d) => d.id === rawDeploymentId) ?? model.deployments[0];
  const deploymentId = deployment?.id ?? "";
  const pack = packOf(session.packs, deployment);
  const selection: Selection = useMemo(() => {
    if (!rawSelection) return null;
    const exists = rawSelection.kind === "instance"
      ? model.assembly.instances.some((i) => i.id === rawSelection.id)
      : model.assembly.connections.some((c) => c.id === rawSelection.id);
    return exists ? rawSelection : null;
  }, [rawSelection, model]);
  const dirty = useMemo(() => JSON.stringify(model) !== savedJson, [model, savedJson]);
  const readOnlyReason = session.warnings.find((w) => w.code === "unsafe_integer")?.message ?? null;

  const push = useCallback((entry: NewEntry) => {
    entryId.current += 1;
    setOutput((prev) => [...prev.slice(-49), { ...entry, id: entryId.current, time: clock() } as OutputEntry]);
  }, []);
  const note = useCallback((status: "ok" | "fail" | "info", title: string, lines?: string[]) => {
    push({ kind: "note", status, title, lines });
  }, [push]);

  const edit = useCallback((fn: (draft: Model) => void, options?: { amend?: boolean }) => {
    const draft = structuredClone(modelRef.current);
    fn(draft);
    if (JSON.stringify(draft) === JSON.stringify(modelRef.current)) return false;
    modelRef.current = draft;
    dispatch({ type: "commit", model: draft, amend: options?.amend ?? false });
    return true;
  }, []);
  const undo = useCallback(() => dispatch({ type: "undo" }), []);
  const redo = useCallback(() => dispatch({ type: "redo" }), []);
  const select = useCallback((next: Selection) => {
    setSelection((prev) => (prev?.kind === next?.kind && prev?.id === next?.id ? prev : next));
  }, []);

  // --- layout sidecar: positions are not model edits and are saved on their own ----------
  const layoutTimer = useRef<number | undefined>(undefined);
  const scheduleLayoutSave = useCallback(() => {
    window.clearTimeout(layoutTimer.current);
    layoutTimer.current = window.setTimeout(() => {
      api.saveLayout(layoutRef.current).catch(() => undefined);
    }, 600);
  }, []);
  const layoutMode: LayoutMode = layout.mode ?? "free";
  const keyOf = (prev: Layout) => ((prev.mode ?? "free") === "lanes" ? "lane_nodes" : "nodes") as "lane_nodes" | "nodes";
  const setNodePositions = useCallback((positions: Positions, replace = false) => {
    setLayout((prev) => ({ ...prev, [keyOf(prev)]: replace ? positions : { ...(prev[keyOf(prev)] ?? {}), ...positions } }));
    scheduleLayoutSave();
  }, [scheduleLayoutSave]);
  /** Remember automatic positions for this session without writing the sidecar. */
  const adoptPositions = useCallback((positions: Positions) => {
    setLayout((prev) => ({ ...prev, [keyOf(prev)]: { ...positions, ...(prev[keyOf(prev)] ?? {}) } }));
  }, []);
  const setLayoutMode = useCallback((mode: LayoutMode) => {
    setLayout((prev) => ({ ...prev, mode }));
    scheduleLayoutSave();
  }, [scheduleLayoutSave]);
  const renameLayoutNode = useCallback((oldId: string, newId: string) => {
    setLayout((prev) => {
      const move = (map: Positions | undefined) => {
        if (!map?.[oldId]) return map;
        const next = { ...map, [newId]: map[oldId] };
        delete next[oldId];
        return next;
      };
      return { ...prev, nodes: move(prev.nodes) ?? {}, lane_nodes: move(prev.lane_nodes) };
    });
    scheduleLayoutSave();
  }, [scheduleLayoutSave]);

  const dismissToast = useCallback((id: number) => setToasts((prev) => prev.filter((t) => t.id !== id)), []);
  const toast = useCallback((text: string, options?: { kind?: "info" | "warn"; actionLabel?: string; action?: () => void }) => {
    toastId.current += 1;
    const id = toastId.current;
    setToasts((prev) => [...prev.slice(-2), { id, kind: options?.kind ?? "info", text, actionLabel: options?.actionLabel, action: options?.action }]);
    window.setTimeout(() => dismissToast(id), options?.action ? 12000 : 4500);
  }, [dismissToast]);

  // --- live validation (debounced; the service runs the real compiler) -------------------
  const validationSeq = useRef(0);
  const runValidation = useCallback(async (target: Model, signal?: AbortSignal) => {
    const seq = ++validationSeq.current;
    setValidating(true);
    try {
      const result = await api.validate(target, signal);
      if (seq !== validationSeq.current) return;
      setDiagnostics(result.diagnostics);
      setDiagnosticsModel(target);
      setServiceError(null);
    } catch (err) {
      if ((err as Error).name === "AbortError" || seq !== validationSeq.current) return;
      setServiceError(failureText(err));
    } finally {
      if (seq === validationSeq.current) setValidating(false);
    }
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => void runValidation(model, controller.signal), 250);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [model, runValidation]);

  // --- transports offered by the board for the selected deployment -----------------------
  useEffect(() => {
    if (!deploymentId) {
      setTransports(null);
      return undefined;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      api.transports(model, deploymentId, controller.signal)
        .then((result) => setTransports(result))
        .catch((err) => {
          if ((err as Error).name !== "AbortError") setTransports(null);
        });
    }, 250);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [model, deploymentId]);

  // --- notice edits made to the file by other tools --------------------------------------
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.hidden || busyRef.current) return;
      api.status().then((status) => {
        if (busyRef.current) return;
        setExternalChange(status.model_sha256 !== null && status.model_sha256 !== baseShaRef.current);
      }).catch(() => undefined);
    }, 4000);
    return () => window.clearInterval(timer);
  }, []);

  // --- what is on disk for the selected deployment (generated? stale?) -------------------
  useEffect(() => {
    if (!deploymentId) {
      setOutputState(null);
      return undefined;
    }
    let live = true;
    api.outputState(deploymentId).then((state) => live && setOutputState(state)).catch(() => live && setOutputState(null));
    return () => { live = false; };
  }, [deploymentId, filesVersion, baseSha]);

  const record = useCallback((step: Step, ok: boolean) => {
    const dep = deploymentIdRef.current;
    const at = modelRef.current;
    setStepRecords((prev) => ({ ...prev, [dep]: { ...(prev[dep] ?? {}), [step]: { ok, model: at } } }));
  }, []);

  const begin = (what: string) => {
    if (busyRef.current) return false;
    busyRef.current = what;
    setBusy(what);
    return true;
  };
  const end = () => {
    busyRef.current = null;
    setBusy(null);
  };

  const saveInner = useCallback(async (): Promise<boolean> => {
    const target = modelRef.current;
    let result = await api.saveModel(target, layoutRef.current, baseShaRef.current);
    if (result.conflict) {
      if (!window.confirm("The model file changed on disk since it was loaded.\n\nOverwrite it with the version in the editor? The previous content is kept as a .bak file.")) {
        push({ kind: "note", status: "fail", title: "Not saved: the model file changed on disk", lines: ["Reload to pick up the other change, or save again and choose to overwrite."] });
        return false;
      }
      result = await api.saveModel(target, layoutRef.current, baseShaRef.current, true);
    }
    setDiagnostics(result.diagnostics);
    setDiagnosticsModel(target);
    if (!result.saved) {
      push({ kind: "note", status: "fail", title: result.message ?? "Not saved", lines: result.diagnostics.filter((d) => d.severity === "error").slice(0, 8).map((d) => `${d.rule_id} ${d.path}: ${d.message}`) });
      return false;
    }
    setSavedJson(JSON.stringify(target));
    setBaseSha(result.model_sha256);
    baseShaRef.current = result.model_sha256;
    setExternalChange(false);
    const errors = result.diagnostics.filter((d) => d.severity === "error").length;
    push({ kind: "note", status: "ok", title: `Saved ${session.model_name}` + (errors ? ` (${errors} error${errors === 1 ? "" : "s"} remain)` : "") });
    return true;
  }, [push, session.model_name]);

  const save = useCallback(async () => {
    if (!begin("Saving")) return false;
    try {
      return await saveInner();
    } catch (err) {
      push({ kind: "note", status: "fail", title: `Save failed: ${failureText(err)}` });
      return false;
    } finally {
      end();
    }
  }, [saveInner, push]);

  const validateNow = useCallback(async () => {
    await runValidation(modelRef.current);
    setBottomTab("diagnostics");
  }, [runValidation]);

  const generate = useCallback(async (force = false, quiet = false) => {
    if (!begin("Generating")) return false;
    if (!quiet) setBottomTab("output");
    try {
      if (JSON.stringify(modelRef.current) !== savedJsonRef.current && !(await saveInner())) return false;
      const result = await api.generate(deploymentIdRef.current, force);
      record("generate", result.ok);
      const summary = result.summary;
      push({
        kind: "generate", status: result.ok ? "ok" : "fail", result,
        title: result.ok && summary
          ? `Generated ${summary.written.length} file${summary.written.length === 1 ? "" : "s"} for ${result.deployment} into ${result.out}`
          : `Generate ${result.deployment ?? ""}: ${result.message ?? "failed"}`,
      });
      setFilesVersion((v) => v + 1);
      return result.ok;
    } catch (err) {
      record("generate", false);
      push({ kind: "note", status: "fail", title: `Generate failed: ${failureText(err)}` });
      return false;
    } finally {
      end();
    }
  }, [saveInner, push, record]);

  const job = useCallback(async (kind: JobKind, start: () => Promise<JobResponse>, quiet = false): Promise<boolean> => {
    const label = kind === "build" ? "Build" : kind === "test" ? "Test" : "Run";
    if (!begin(kind === "build" ? "Building" : kind === "test" ? "Testing" : "Running")) return false;
    if (!quiet) setBottomTab("output");
    const at = modelRef.current;
    const dep = deploymentIdRef.current;
    try {
      const result = await start();
      let status: "ok" | "fail" | "info" = "fail";
      let title = `${label} ${deploymentIdRef.current}: `;
      if (!result.available) {
        status = "info";
        title += "not available";
      } else if (result.exit_code === null || result.exit_code === undefined) {
        title += result.timed_out ? "timed out" : "not started";
      } else if (result.exit_code === 0) {
        status = "ok";
        title += `exit code 0 in ${result.duration_s ?? "?"} s`;
      } else {
        title += `exit code ${result.exit_code}` + (result.timed_out ? " (timed out)" : "");
      }
      const run = kind === "test" && isRecord(result.report) && isRecord(result.report.system) ? result.report.system.run : result.report;
      if (kind !== "build" && isRecord(run) && run.timed_out === true) title = `${label} ${deploymentIdRef.current}: stopped by the ${String(run.timeout_s ?? "")} s time limit`;
      push({ kind: "job", status, title, job: kind, result });
      if (result.available) record(kind, status === "ok");
      if (kind === "test" && result.available && result.exit_code !== null && result.exit_code !== undefined) record("build", testBuildOk(result.report));
      const summary = kind === "build" ? null : runSummaryOf(result.report);
      if (summary) setRunRecord({ model: at, deploymentId: dep, summary });
      setFilesVersion((v) => v + 1);
      return status === "ok";
    } catch (err) {
      record(kind, false);
      push({ kind: "note", status: "fail", title: `${label} failed: ${failureText(err)}` });
      return false;
    } finally {
      end();
    }
  }, [push, record]);
  const build = useCallback((strict: boolean) => job("build", () => api.build(deploymentIdRef.current, strict)), [job]);
  const run = useCallback((durationMs: number | null) => job("run", () => api.run(deploymentIdRef.current, durationMs)), [job]);
  const test = useCallback((strict: boolean) => job("test", () => api.test(deploymentIdRef.current, strict)), [job]);
  /** Generate, build, test and run in order; stops at the first step that fails. */
  const runAll = useCallback(async (strict: boolean, durationMs: number | null, runnable = true) => {
    setBottomTab("output");
    if (!(await generate(false, true))) return;
    if (!(await job("build", () => api.build(deploymentIdRef.current, strict), true))) return;
    if (!runnable) {
      push({ kind: "note", status: "info", title: `${deploymentIdRef.current} targets a board: generated and cross-built only; nothing runs on a board from here.` });
      return;
    }
    if (session.capabilities.test && !(await job("test", () => api.test(deploymentIdRef.current, strict), true))) return;
    await job("run", () => api.run(deploymentIdRef.current, durationMs), true);
  }, [generate, job, session.capabilities.test]);

  const setAgentEnabled = useCallback(async (enabled: boolean) => {
    try {
      setAgent(await api.agentSwitch(enabled));
    } catch (err) {
      push({ kind: "note", status: "fail", title: `Agent layer: ${failureText(err)}` });
    }
  }, [push]);

  const adoptDiskModel = useCallback(async (title: string) => {
    try {
      const next = await api.session();
      if (!next.model) return false;
      modelRef.current = next.model;
      dispatch({ type: "commit", model: next.model, amend: false });
      setSavedJson(JSON.stringify(next.model));
      setBaseSha(next.model_sha256);
      baseShaRef.current = next.model_sha256;
      setExternalChange(false);
      push({ kind: "note", status: "ok", title });
      return true;
    } catch (err) {
      push({ kind: "note", status: "fail", title: `Reload failed: ${failureText(err)}` });
      return false;
    }
  }, [push]);

  const savedJsonRef = useRef(savedJson);
  savedJsonRef.current = savedJson;
  const deploymentIdRef = useRef(deploymentId);
  deploymentIdRef.current = deploymentId;

  /** Bind connections that have no binding (or an illegal one) to the first legal transport the service reports. */
  const autoBind = useCallback(async (deploymentIds?: string[], onlyConnections?: string[], amend = false) => {
    const targets = deploymentIds ?? modelRef.current.deployments.map((d) => d.id);
    const picks: Record<string, Record<string, string>> = {};
    for (const depId of targets) {
      try {
        const result = await api.transports(modelRef.current, depId);
        for (const [connId, info] of Object.entries(result.connections)) {
          if (onlyConnections && !onlyConnections.includes(connId)) continue;
          const current = info.transports.find((t) => t.selected);
          if (current?.legal) continue;
          const legal = info.transports.filter((t) => t.legal);
          legal.sort((a, b) => TRANSPORT_PREFERENCE.indexOf(a.id) - TRANSPORT_PREFERENCE.indexOf(b.id));
          if (legal.length > 0) (picks[depId] ??= {})[connId] = legal[0].id;
        }
      } catch {
        // The diagnostics panel already reports why a deployment cannot be judged.
      }
    }
    edit((draft) => {
      for (const dep of draft.deployments) {
        for (const [connId, transport] of Object.entries(picks[dep.id] ?? {})) {
          if (!draft.assembly.connections.some((c) => c.id === connId)) continue;
          const binding = dep.bindings.find((b) => b.connection === connId);
          if (binding) {
            binding.transport = transport;
            delete binding.config;
          } else {
            dep.bindings.push({ connection: connId, transport });
          }
        }
      }
    }, { amend });
  }, [edit]);

  const reload = useCallback(async () => {
    try {
      const next = await api.session();
      if (!next.model) {
        push({ kind: "note", status: "fail", title: "Reload failed: the model file on disk does not parse", lines: next.diagnostics.map((d) => d.message) });
        return;
      }
      setSession(next);
      modelRef.current = next.model;
      dispatch({ type: "reset", model: next.model });
      setSavedJson(JSON.stringify(next.model));
      setBaseSha(next.model_sha256);
      baseShaRef.current = next.model_sha256;
      setLayout(next.layout);
      setStepRecords({});
      setRunRecord(null);
      setExternalChange(false);
      push({ kind: "note", status: "info", title: `Reloaded ${next.model_name} from disk` });
    } catch (err) {
      push({ kind: "note", status: "fail", title: `Reload failed: ${failureText(err)}` });
    }
  }, [push]);

  const results = runRecord && runRecord.model === model && runRecord.deploymentId === deploymentId ? runRecord.summary : null;
  const steps = stepRecords[deploymentId] ?? NO_STEPS;
  const studio: Studio = {
    layoutMode, setLayoutMode, results, steps, outputState, toasts, toast, dismissToast, gallery, setGallery,
    agent, setAgentEnabled, adoptDiskModel, test, runAll,
    session, model, layout, selection, deployment, deploymentId, pack, dirty, readOnlyReason,
    canUndo: history.past.length > 0, canRedo: history.future.length > 0,
    diagnostics, diagnosticsModel, validating, serviceError, transports, output, busy, externalChange,
    bottomTab, inspectorTab, leftTab, componentDialog, openFile, filesVersion,
    edit, undo, redo, select, setDeploymentId, setNodePositions, adoptPositions, renameLayoutNode,
    setBottomTab, setInspectorTab, setLeftTab, setComponentDialog, setOpenFile, note,
    save, validateNow, generate, build, run, autoBind, reload,
  };
  return <StudioContext.Provider value={studio}>{children}</StudioContext.Provider>;
}
