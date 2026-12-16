import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useStudio } from "../studio";
import { checkScalar, uniqueId, upsertComponent } from "../modelOps";
import type { ComponentRenames } from "../modelOps";
import { Button, NumberField, RemoveButton, Select, TextField, idCheck } from "../widgets";
import { SCALARS } from "../types";
import type { Component, ComponentKind, Diagnostic, Implementation, Model, Port, Property, Scalar, TargetKind } from "../types";

interface Draft { comp: Component; portOrigin: (string | null)[]; implOrigin: (string | null)[] }

const softwareDefaults = (kind: TargetKind) => (kind === "rtos"
  ? { priority: 5, stack_bytes: 8192, memory_profile: "NO_HEAP" as const }
  : { priority: 20, stack_bytes: 65536, memory_profile: "NO_HEAP" as const });

function newImplementation(kind: TargetKind, comp: Component): Implementation {
  const taken = comp.implementations.map((i) => i.id);
  if (kind === "fpga") return { id: uniqueId("fpga_sv", taken), target_kind: "fpga", language: "sv", memory_profile: "STATIC_ONLY" };
  const defaults = softwareDefaults(kind);
  return {
    id: uniqueId(`${kind}_c`, taken), target_kind: kind, language: "c", memory_profile: defaults.memory_profile,
    contexts: [{ id: "main", priority: defaults.priority, stack_bytes: defaults.stack_bytes }],
    timers: [],
    handlers: comp.ports.filter((p) => p.direction === "provides").map((p) => ({ port: p.id, context: "main" })),
  };
}

function initialDraft(model: Model, id: string | null): Draft {
  const existing = id === null ? undefined : model.components.find((c) => c.id === id);
  if (existing) {
    const comp = structuredClone(existing);
    return { comp, portOrigin: comp.ports.map((p) => p.id), implOrigin: comp.implementations.map((i) => i.id) };
  }
  const comp: Component = { id: uniqueId("NewComponent", model.components.map((c) => c.id)), kind: "application", ports: [], properties: [], implementations: [] };
  comp.implementations.push(newImplementation("linux", comp));
  return { comp, portOrigin: [], implOrigin: [null] };
}

/** The component as it will be written: FPGA implementations carry no contexts, timers or handlers. */
function finished(comp: Component): Component {
  const out = structuredClone(comp);
  if (!out.description) delete out.description;
  for (const impl of out.implementations) {
    if (impl.target_kind === "fpga") {
      delete impl.contexts;
      delete impl.timers;
      delete impl.handlers;
    } else {
      impl.contexts ??= [];
      impl.timers ??= [];
      impl.handlers = (impl.handlers ?? []).filter((h) => h.context !== "");
    }
  }
  for (const prop of out.properties) if (!prop.description) delete prop.description;
  for (const port of out.ports) if (!port.optional) delete port.optional;
  return out;
}

function renamesOf(draft: Draft): ComponentRenames {
  const ports: Record<string, string> = {};
  draft.portOrigin.forEach((origin, index) => {
    if (origin !== null && draft.comp.ports[index] && origin !== draft.comp.ports[index].id) ports[origin] = draft.comp.ports[index].id;
  });
  const implementations: Record<string, string> = {};
  draft.implOrigin.forEach((origin, index) => {
    if (origin !== null && draft.comp.implementations[index] && origin !== draft.comp.implementations[index].id) implementations[origin] = draft.comp.implementations[index].id;
  });
  return { ports, implementations };
}

function ImplementationCard({ impl, comp, onChange, onRemove, canRemove }: {
  impl: Implementation; comp: Component; onChange: (fn: (impl: Implementation) => void) => void; onRemove: () => void; canRemove: boolean;
}) {
  const software = impl.target_kind !== "fpga";
  const contexts = impl.contexts ?? [];
  const timers = impl.timers ?? [];
  const provides = comp.ports.filter((p) => p.direction === "provides");
  const contextOptions = contexts.map((c) => ({ value: c.id }));
  return (
    <div className="impl-card" data-testid={`impl-${impl.id}`}>
      <div className="impl-head">
        <label className="stack"><span className="cap">implementation id</span>
          <TextField value={impl.id} mono check={idCheck(comp.implementations.filter((i) => i !== impl).map((i) => i.id), "implementation")}
            onCommit={(next) => onChange((i) => { i.id = next; })} /></label>
        <label className="stack"><span className="cap">target</span>
          <Select value={impl.target_kind} testId="impl-target" options={[{ value: "linux" }, { value: "rtos" }, { value: "fpga" }]}
            onChange={(next) => onChange((i) => {
              const kind = next as TargetKind;
              const wasFpga = i.target_kind === "fpga";
              i.target_kind = kind;
              if (kind === "fpga") {
                i.language = "sv";
                i.memory_profile = "STATIC_ONLY";
                delete i.contexts;
                delete i.timers;
                delete i.handlers;
              } else if (wasFpga) {
                const fresh = newImplementation(kind, { ...comp, implementations: [] });
                i.language = "c";
                i.memory_profile = fresh.memory_profile;
                i.contexts = fresh.contexts;
                i.timers = [];
                i.handlers = fresh.handlers;
              }
            })} /></label>
        <label className="stack"><span className="cap">language</span>
          <Select value={impl.language}
            options={software ? [{ value: "c", label: "C" }, { value: "cpp", label: "C++" }] : [{ value: "sv", label: "SystemVerilog" }]}
            onChange={(next) => onChange((i) => { i.language = next as Implementation["language"]; })} /></label>
        <label className="stack"><span className="cap">memory profile</span>
          <Select value={impl.memory_profile}
            options={[
              { value: "STATIC_ONLY", title: "no heap at all; everything is static" },
              { value: "NO_HEAP", title: "static pools only; heap calls are violations" },
              { value: "INIT_ONLY", title: "heap allowed during initialisation, frozen before start" },
              { value: "MANAGED", title: "heap allowed (not for real-time contexts)" },
            ]}
            onChange={(next) => onChange((i) => { i.memory_profile = next as Implementation["memory_profile"]; })} /></label>
        <RemoveButton title="remove implementation" disabled={!canRemove} onClick={onRemove} />
      </div>
      {!software ? (
        <p className="muted small">An FPGA implementation is an RTL wrapper: it has no threads, timers or handlers. Its ports become AXI interfaces chosen in the deployment.</p>
      ) : (
        <div className="impl-grid">
          <div>
            <div className="sub-head"><span>Execution contexts (threads / tasks)</span>
              <button type="button" className="link-btn" onClick={() => onChange((i) => {
                const defaults = softwareDefaults(i.target_kind);
                (i.contexts ??= []).push({ id: uniqueId("ctx", (i.contexts ?? []).map((c) => c.id)), priority: defaults.priority, stack_bytes: defaults.stack_bytes });
              })}>Add context</button></div>
            <table className="table edit-table">
              <thead><tr><th>id</th><th>priority</th><th>stack bytes</th><th /></tr></thead>
              <tbody>
                {contexts.map((ctx, index) => (
                  <tr key={index}>
                    <td><TextField value={ctx.id} mono check={idCheck(contexts.filter((c) => c !== ctx).map((c) => c.id), "context")}
                      onCommit={(next) => onChange((i) => {
                        const old = i.contexts![index].id;
                        i.contexts![index].id = next;
                        for (const t of i.timers ?? []) if (t.context === old) t.context = next;
                        for (const h of i.handlers ?? []) if (h.context === old) h.context = next;
                      })} /></td>
                    <td><NumberField value={ctx.priority} min={0} max={99} onCommit={(next) => onChange((i) => { if (next !== undefined) i.contexts![index].priority = next; })} /></td>
                    <td><NumberField value={ctx.stack_bytes} min={1024} max={16777216} onCommit={(next) => onChange((i) => { if (next !== undefined) i.contexts![index].stack_bytes = next; })} /></td>
                    <td><RemoveButton title="remove context" onClick={() => onChange((i) => { i.contexts!.splice(index, 1); })} /></td>
                  </tr>
                ))}
                {contexts.length === 0 ? <tr><td colSpan={4} className="muted">A software implementation needs at least one context.</td></tr> : null}
              </tbody>
            </table>
            <div className="sub-head"><span>Port handlers (which context runs each provides port)</span></div>
            <table className="table edit-table">
              <thead><tr><th>provides port</th><th>runs in context</th></tr></thead>
              <tbody>
                {provides.map((port) => {
                  const handler = (impl.handlers ?? []).find((h) => h.port === port.id);
                  return (
                    <tr key={port.id}>
                      <td className="mono">{port.id}</td>
                      <td><Select value={handler?.context ?? ""} placeholder="choose…" options={contextOptions} testId={`handler-${port.id}`}
                        onChange={(next) => onChange((i) => {
                          const list = (i.handlers ??= []);
                          const existing = list.find((h) => h.port === port.id);
                          if (existing) existing.context = next; else list.push({ port: port.id, context: next });
                        })} /></td>
                    </tr>
                  );
                })}
                {provides.length === 0 ? <tr><td colSpan={2} className="muted">No provides ports.</td></tr> : null}
              </tbody>
            </table>
          </div>
          <div>
            <div className="sub-head"><span>Timers</span>
              <button type="button" className="link-btn" disabled={contexts.length === 0} onClick={() => onChange((i) => {
                (i.timers ??= []).push({ id: uniqueId("tick", (i.timers ?? []).map((t) => t.id)), period_us: 1000, overrun: "skip", context: i.contexts?.[0]?.id ?? "" });
              })}>Add timer</button></div>
            <table className="table edit-table">
              <thead><tr><th>id</th><th>period µs</th><th>overrun</th><th>context</th><th /></tr></thead>
              <tbody>
                {timers.map((timer, index) => (
                  <tr key={index}>
                    <td><TextField value={timer.id} mono check={idCheck(timers.filter((t) => t !== timer).map((t) => t.id), "timer")}
                      onCommit={(next) => onChange((i) => { i.timers![index].id = next; })} /></td>
                    <td><NumberField value={timer.period_us} min={1} max={1000000000} onCommit={(next) => onChange((i) => { if (next !== undefined) i.timers![index].period_us = next; })} /></td>
                    <td><Select value={timer.overrun} options={[{ value: "skip", title: "a late tick is skipped" }, { value: "coalesce", title: "late ticks merge into one" }]}
                      onChange={(next) => onChange((i) => { i.timers![index].overrun = next as "skip" | "coalesce"; })} /></td>
                    <td><Select value={timer.context} options={contextOptions} onChange={(next) => onChange((i) => { i.timers![index].context = next; })} /></td>
                    <td><RemoveButton title="remove timer" onClick={() => onChange((i) => { i.timers!.splice(index, 1); })} /></td>
                  </tr>
                ))}
                {timers.length === 0 ? <tr><td colSpan={5} className="muted">No timers.</td></tr> : null}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}

export function ComponentDialog({ componentId }: { componentId: string | null }) {
  const studio = useStudio();
  const { model } = studio;
  const [draft, setDraft] = useState<Draft>(() => initialDraft(model, componentId));
  const [diagnostics, setDiagnostics] = useState<Diagnostic[] | null>(null);
  const { comp } = draft;
  const isNew = componentId === null;
  const change = (fn: (draft: Draft) => void) => setDraft((prev) => {
    const next = structuredClone(prev);
    fn(next);
    return next;
  });
  const close = () => studio.setComponentDialog(null);

  // The dialog shows what the compiler says about the definition before it is applied.
  const candidate = useMemo(() => {
    const next = structuredClone(model);
    upsertComponent(next, componentId, finished(comp), renamesOf(draft));
    return next;
  }, [model, componentId, comp, draft]);
  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      api.validate(candidate, controller.signal).then((result) => {
        const index = candidate.components.findIndex((c) => c.id === comp.id);
        const prefix = `/components/${index}`;
        setDiagnostics(result.diagnostics.filter((d) => d.severity !== "info" && (d.path === prefix || d.path.startsWith(prefix + "/") || (d.path === "/components" && d.rule_id === "E-REF-01"))));
      }).catch(() => undefined);
    }, 300);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [candidate, comp.id]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !(event.target instanceof HTMLInputElement)) studio.setComponentDialog(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [studio.setComponentDialog]);

  const [idNote, setIdNote] = useState<string | null>(null);
  const apply = () => {
    if (model.components.some((c) => c.id === comp.id && c.id !== componentId)) {
      setIdNote(`A component with the id '${comp.id}' already exists in this model. Choose another id.`);
      return;
    }
    studio.edit((target) => upsertComponent(target, componentId, finished(comp), renamesOf(draft)));
    close();
  };
  const errors = diagnostics?.filter((d) => d.severity === "error") ?? [];
  const otherIds = model.components.filter((c) => c.id !== componentId).map((c) => c.id);
  const instances = componentId ? model.assembly.instances.filter((i) => i.component === componentId).length : 0;

  const setPort = (index: number, fn: (port: Port) => void) => change((d) => {
    const before = d.comp.ports[index].id;
    fn(d.comp.ports[index]);
    const after = d.comp.ports[index];
    for (const impl of d.comp.implementations) {
      if (impl.target_kind === "fpga") continue;
      impl.handlers = (impl.handlers ?? []).flatMap((h) => {
        if (h.port !== before) return [h];
        return after.direction === "provides" ? [{ ...h, port: after.id }] : [];
      });
      if (after.direction === "provides" && !impl.handlers.some((h) => h.port === after.id) && impl.contexts?.[0]) {
        impl.handlers.push({ port: after.id, context: impl.contexts[0].id });
      }
    }
  });
  const setProperty = (index: number, fn: (property: Property) => void) => change((d) => fn(d.comp.properties[index]));

  return (
    <div className="modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) close(); }}>
      <div className="modal" role="dialog" aria-modal="true" aria-label={isNew ? "New component" : `Component ${componentId}`} data-testid="component-dialog">
        <header className="modal-head">
          <h2>{isNew ? "New component" : `Component ${componentId}`}</h2>
          {instances > 0 ? <span className="muted">{instances} instance{instances === 1 ? " uses" : "s use"} this definition; renames are carried into {instances === 1 ? "it" : "them"}</span> : null}
        </header>
        <div className="modal-body">
          <div className="dialog-identity">
            <label className="stack"><span className="cap">id</span>
              <TextField value={comp.id} mono testId="component-id" check={idCheck(otherIds, "component")}
                onReject={(text, reason) => setIdNote(`The id '${text}' was not applied: ${reason}. The component keeps the id '${comp.id}'.`)}
                onCommit={(next) => { setIdNote(null); change((d) => { d.comp.id = next; }); }} /></label>
            <label className="stack"><span className="cap">kind</span>
              <Select value={comp.kind} testId="component-kind"
                options={[{ value: "application", title: "waveform logic" }, { value: "device", title: "hardware abstraction, started first" }, { value: "service", title: "shared service, started after devices" }]}
                onChange={(next) => change((d) => { d.comp.kind = next as ComponentKind; })} /></label>
            <label className="stack grow"><span className="cap">description</span>
              <TextField value={comp.description ?? ""} onCommit={(next) => change((d) => { d.comp.description = next; })} /></label>
          </div>

          <div className="dialog-columns">
            <div>
              <div className="sub-head"><span>Ports</span>
                <button type="button" className="link-btn" data-testid="add-port" onClick={() => change((d) => {
                  const id = uniqueId("port", d.comp.ports.map((p) => p.id));
                  d.comp.ports.push({ id, direction: "uses", interface: model.interfaces[0]?.id ?? "" });
                  d.portOrigin.push(null);
                })}>Add port</button></div>
              <table className="table edit-table">
                <thead><tr><th>id</th><th>direction</th><th>interface</th><th title="an optional port may stay unconnected">optional</th><th /></tr></thead>
                <tbody>
                  {comp.ports.map((port, index) => (
                    <tr key={index}>
                      <td><TextField value={port.id} mono check={idCheck(comp.ports.filter((p) => p !== port).map((p) => p.id), "port")}
                        onCommit={(next) => setPort(index, (p) => { p.id = next; })} /></td>
                      <td><Select value={port.direction} options={[{ value: "uses", label: "uses (sends)" }, { value: "provides", label: "provides (receives)" }]}
                        onChange={(next) => setPort(index, (p) => { p.direction = next as Port["direction"]; })} /></td>
                      <td><Select value={port.interface} options={model.interfaces.map((i) => ({ value: i.id, label: `${i.id} (${i.message})` }))}
                        onChange={(next) => setPort(index, (p) => { p.interface = next; })} /></td>
                      <td className="center"><input type="checkbox" checked={!!port.optional} aria-label="optional"
                        onChange={(e) => setPort(index, (p) => { p.optional = e.target.checked; })} /></td>
                      <td><RemoveButton title="remove port" onClick={() => change((d) => {
                        const gone = d.comp.ports[index].id;
                        d.comp.ports.splice(index, 1);
                        d.portOrigin.splice(index, 1);
                        for (const impl of d.comp.implementations) if (impl.handlers) impl.handlers = impl.handlers.filter((h) => h.port !== gone);
                      })} /></td>
                    </tr>
                  ))}
                  {comp.ports.length === 0 ? <tr><td colSpan={5} className="muted">No ports yet.</td></tr> : null}
                </tbody>
              </table>
            </div>
            <div>
              <div className="sub-head"><span>Properties</span>
                <button type="button" className="link-btn" data-testid="add-property" onClick={() => change((d) => {
                  d.comp.properties.push({ id: uniqueId("property", d.comp.properties.map((p) => p.id)), type: "u32", default: 0, access: "readwrite" });
                })}>Add property</button></div>
              <table className="table edit-table">
                <thead><tr><th>id</th><th>type</th><th>default</th><th>access</th><th /></tr></thead>
                <tbody>
                  {comp.properties.map((property, index) => (
                    <tr key={index} title={property.description}>
                      <td><TextField value={property.id} mono check={idCheck(comp.properties.filter((p) => p !== property).map((p) => p.id), "property")}
                        onCommit={(next) => setProperty(index, (p) => { p.id = next; })} /></td>
                      <td><Select value={property.type} options={SCALARS.map((t) => ({ value: t }))}
                        onChange={(next) => setProperty(index, (p) => {
                          p.type = next as Scalar;
                          if (next === "bool") p.default = Boolean(p.default);
                          else if (typeof p.default === "boolean" || !checkScalar(p.type, String(p.default)).ok) p.default = 0;
                        })} /></td>
                      <td>{property.type === "bool" ? (
                        <input type="checkbox" checked={Boolean(property.default)} aria-label="default" onChange={(e) => setProperty(index, (p) => { p.default = e.target.checked; })} />
                      ) : (
                        <NumberField value={typeof property.default === "number" ? property.default : 0} parse={(text) => checkScalar(property.type, text)}
                          onCommit={(next) => setProperty(index, (p) => { if (next !== undefined) p.default = next; })} />
                      )}</td>
                      <td><Select value={property.access} options={[{ value: "readwrite", label: "configure" }, { value: "readonly", label: "status" }]}
                        onChange={(next) => setProperty(index, (p) => { p.access = next as Property["access"]; })} /></td>
                      <td><RemoveButton title="remove property" onClick={() => change((d) => { d.comp.properties.splice(index, 1); })} /></td>
                    </tr>
                  ))}
                  {comp.properties.length === 0 ? <tr><td colSpan={5} className="muted">No properties yet.</td></tr> : null}
                </tbody>
              </table>
            </div>
          </div>

          <div className="sub-head impl-title"><span>Implementations</span>
            <span className="inline">
              {(["linux", "rtos", "fpga"] as TargetKind[]).map((kind) => (
                <button type="button" className="link-btn" key={kind} data-testid={`add-impl-${kind}`} onClick={() => change((d) => {
                  d.comp.implementations.push(newImplementation(kind, d.comp));
                  d.implOrigin.push(null);
                })}>Add {kind}</button>
              ))}
            </span></div>
          {comp.implementations.map((impl, index) => (
            <ImplementationCard
              key={index}
              impl={impl}
              comp={comp}
              canRemove={comp.implementations.length > 1}
              onChange={(fn) => change((d) => fn(d.comp.implementations[index]))}
              onRemove={() => change((d) => {
                d.comp.implementations.splice(index, 1);
                d.implOrigin.splice(index, 1);
              })}
            />
          ))}
        </div>
        <footer className="modal-foot">
          <div className="dialog-diags" data-testid="dialog-diagnostics">
            {idNote ? <div className="problem" role="alert" data-testid="component-id-note">{idNote}</div> : null}
            {diagnostics === null ? <span className="muted">checking…</span>
              : diagnostics.length === 0 ? <span className="ok-text">The compiler accepts this definition.</span>
              : diagnostics.slice(0, 4).map((d, i) => (
                <div key={i} className={d.severity === "error" ? "problem" : "warn-text"}><span className="mono">{d.rule_id}</span> {d.message}{d.hint ? ` (${d.hint})` : ""}</div>
              ))}
            {diagnostics && diagnostics.length > 4 ? <div className="muted">and {diagnostics.length - 4} more</div> : null}
          </div>
          <Button onClick={close} testId="dialog-cancel">Cancel</Button>
          <Button kind="primary" onClick={apply} testId="dialog-apply" title={errors.length ? "The definition has errors; you can still apply it and fix them later" : undefined}>
            {isNew ? "Add to model" : "Apply"}{errors.length ? ` (${errors.length} error${errors.length === 1 ? "" : "s"})` : ""}
          </Button>
        </footer>
      </div>
    </div>
  );
}
