import { useStudio } from "../studio";
import { endpoint, messageOfConnection, renameConnection, renameInstance } from "../modelOps";
import { Button, NumberField, QualBadge, Row, Section, Select, TextField, idCheck } from "../widgets";
import { DeploymentPanel } from "./DeploymentPanel";
import { PropertyMeta, ValueEditor, defaultOf, formatValue } from "./PropertyEditors";
import type { Connection, Instance, LinkClass, Overflow, Property, PropertyValue } from "../types";

const OVERFLOW_HELP: Record<Overflow, string> = {
  return_full: "the sender gets WF_FULL and decides",
  drop_new: "the new message is dropped and counted",
  drop_oldest: "the oldest queued message is dropped and counted",
  keep_latest: "only the newest message is kept",
};

function PropertyRow({ instance, property }: { instance: Instance; property: Property }) {
  const { edit } = useStudio();
  const override = instance.properties?.[property.id];
  const overridden = override !== undefined;
  const fallback = defaultOf(property);
  const setOverride = (value: PropertyValue | undefined) => edit((draft) => {
    const target = draft.assembly.instances.find((i) => i.id === instance.id);
    if (!target) return;
    if (value === undefined || JSON.stringify(value) === JSON.stringify(property.default)) {
      if (target.properties) {
        delete target.properties[property.id];
        if (Object.keys(target.properties).length === 0) delete target.properties;
      }
    } else {
      target.properties = { ...(target.properties ?? {}), [property.id]: value };
    }
  });
  const readonly = property.access === "readonly";
  const shape = property.type === "sequence" ? `sequence of ${property.elem ?? "?"}${property.max_count ? `, at most ${property.max_count}` : ""}`
    : property.type === "string" ? `string${property.max_length ? `, at most ${property.max_length}` : ""}`
    : property.type;
  const struct = property.type === "struct";
  const fieldCount = property.fields?.length ?? 0;
  const setCount = override !== undefined && typeof override === "object" && !Array.isArray(override) ? Object.keys(override).length : 0;
  return (
    <>
      <tr className={(overridden ? "overridden" : "") + (struct ? " struct-head" : "") || undefined} data-testid={`prop-${property.id}`}>
        <td>
          <div className="mono prop-id" title={property.description}>{property.id}</div>
          <div className="muted prop-type">{shape}{struct ? ` of ${fieldCount} field${fieldCount === 1 ? "" : "s"}` : ""}{readonly ? " · status" : ""}</div>
          <PropertyMeta property={property} />
        </td>
        {struct ? (
          <td colSpan={2} className="muted small">{readonly ? "set at run time" : setCount ? `${setCount} of ${fieldCount} fields set for this instance, below` : "every field at its default, below"}</td>
        ) : (
          <>
            <td className="mono muted prop-default">{formatValue(fallback)}</td>
            <td>
              {readonly ? (
                <span className="muted" title="read-only properties are status values set by the component">set at run time</span>
              ) : (
                <ValueEditor property={property} value={override} onChange={setOverride} testId={`prop-input-${property.id}`} />
              )}
            </td>
          </>
        )}
      </tr>
      {struct && !readonly ? (
        <tr className={"struct-row" + (overridden ? " overridden" : "")}>
          <td colSpan={3}>
            <ValueEditor property={property} value={override} onChange={setOverride} testId={`prop-input-${property.id}`} withDefaults />
          </td>
        </tr>
      ) : null}
    </>
  );
}

function InstanceInspector({ instance }: { instance: Instance }) {
  const studio = useStudio();
  const { model, edit, deployment, pack } = studio;
  const component = model.components.find((c) => c.id === instance.component);
  const placement = deployment?.placements.find((p) => p.instance === instance.id);
  const domain = pack?.domains?.find((d) => d.id === placement?.domain);
  return (
    <div data-testid="inspector-instance">
      <Section title="Instance">
        <Row label="id">
          <TextField
            value={instance.id}
            mono
            testId="instance-id"
            check={idCheck(model.assembly.instances.filter((i) => i.id !== instance.id).map((i) => i.id), "instance")}
            onCommit={(next) => {
              edit((draft) => renameInstance(draft, instance.id, next));
              studio.renameLayoutNode(instance.id, next);
              studio.select({ kind: "instance", id: next });
            }}
          />
        </Row>
        <Row label="component">
          <span className="inline">
            <span className="mono">{instance.component}</span>
            {component ? <span className={`badge kind-${component.kind}`}>{component.kind}</span> : <span className="badge sev-error">unknown</span>}
            {component ? <button type="button" className="link-btn" onClick={() => studio.setComponentDialog({ id: component.id })}>Edit definition</button> : null}
          </span>
        </Row>
        {component?.description ? <p className="description">{component.description}</p> : null}
        <Row label="placement">
          {placement ? (
            <span className="inline">
              <span className={`chip domain-${domain?.kind ?? "none"}`}>{placement.domain}</span>
              <span className="mono">{placement.implementation}</span>
              <button type="button" className="link-btn" onClick={() => studio.setInspectorTab("deployment")}>Change</button>
            </span>
          ) : (
            <span className="inline">
              <span className="muted">not placed in {deployment?.id ?? "any deployment"}</span>
              <button type="button" className="link-btn" onClick={() => studio.setInspectorTab("deployment")}>Place</button>
            </span>
          )}
        </Row>
      </Section>
      <Section title="Properties">
        {component && component.properties.length > 0 ? (
          <table className="table props-table" data-testid="instance-properties">
            <thead><tr><th>property</th><th>default</th><th>value for this instance</th></tr></thead>
            <tbody>
              {component.properties.map((property) => <PropertyRow key={property.id} instance={instance} property={property} />)}
            </tbody>
          </table>
        ) : (
          <div className="empty">{component ? "This component has no properties." : "The component definition is missing."}</div>
        )}
        <p className="muted small">Leave a value empty to use the default. Values are checked against the property type here and again by the compiler.</p>
      </Section>
      <Section title="Ports">
        <table className="table">
          <thead><tr><th>port</th><th>direction</th><th>interface</th><th>connected to</th></tr></thead>
          <tbody>
            {(component?.ports ?? []).map((port) => {
              const ref = `${instance.id}.${port.id}`;
              const links = model.assembly.connections.filter((c) => c.from === ref || c.to === ref);
              return (
                <tr key={port.id}>
                  <td className="mono">{port.id}</td>
                  <td>{port.direction}{port.optional ? " (optional)" : ""}</td>
                  <td className="mono">{port.interface}</td>
                  <td>
                    {links.length === 0 ? <span className="muted">not connected</span> : links.map((c) => (
                      <button type="button" className="link-btn mono" key={c.id} onClick={() => studio.select({ kind: "connection", id: c.id })}>
                        {c.from === ref ? c.to : c.from}
                      </button>
                    ))}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Section>
      <div className="inspector-actions">
        <Button kind="danger" small onClick={() => edit((draft) => {
          const doomed = draft.assembly.connections.filter((c) => endpoint(c.from)[0] === instance.id || endpoint(c.to)[0] === instance.id).map((c) => c.id);
          draft.assembly.connections = draft.assembly.connections.filter((c) => !doomed.includes(c.id));
          draft.assembly.instances = draft.assembly.instances.filter((i) => i.id !== instance.id);
          for (const dep of draft.deployments) {
            dep.placements = dep.placements.filter((p) => p.instance !== instance.id);
            dep.bindings = dep.bindings.filter((b) => !doomed.includes(b.connection));
          }
        })}>Delete instance</Button>
      </div>
    </div>
  );
}

function ConnectionInspector({ connection }: { connection: Connection }) {
  const studio = useStudio();
  const { model, edit, deployment, transports } = studio;
  const patch = (fn: (conn: Connection) => void) => edit((draft) => {
    const target = draft.assembly.connections.find((c) => c.id === connection.id);
    if (target) fn(target);
  });
  const binding = deployment?.bindings.find((b) => b.connection === connection.id);
  const info = transports?.deployment === deployment?.id ? transports?.connections[connection.id] : undefined;
  const chosen = info?.transports.find((t) => t.id === binding?.transport);
  return (
    <div data-testid="inspector-connection">
      <Section title="Connection">
        <Row label="id">
          <TextField
            value={connection.id}
            mono
            testId="connection-id"
            check={idCheck(model.assembly.connections.filter((c) => c.id !== connection.id).map((c) => c.id), "connection")}
            onCommit={(next) => {
              edit((draft) => renameConnection(draft, connection.id, next));
              studio.select({ kind: "connection", id: next });
            }}
          />
        </Row>
        <Row label="from"><button type="button" className="link-btn mono" onClick={() => studio.select({ kind: "instance", id: endpoint(connection.from)[0] })}>{connection.from}</button></Row>
        <Row label="to"><button type="button" className="link-btn mono" onClick={() => studio.select({ kind: "instance", id: endpoint(connection.to)[0] })}>{connection.to}</button></Row>
        <Row label="message"><span className="mono">{messageOfConnection(model, connection) ?? "unresolved"}</span></Row>
      </Section>
      <Section title="Link behaviour">
        <Row label="class" hint="control, data and event links may use different transports">
          <Select value={connection.class} testId="connection-class" options={["data", "control", "event"].map((v) => ({ value: v }))}
            onChange={(next) => patch((c) => { c.class = next as LinkClass; })} />
        </Row>
        <Row label="queue depth" hint="messages the receiver can hold; sized statically">
          <NumberField value={connection.queue_depth} min={1} max={65535} testId="connection-queue-depth"
            onCommit={(next) => patch((c) => { if (next !== undefined) c.queue_depth = next; })} />
        </Row>
        <Row label="when full">
          <Select value={connection.overflow} testId="connection-overflow"
            options={(Object.keys(OVERFLOW_HELP) as Overflow[]).map((v) => ({ value: v, label: v, title: OVERFLOW_HELP[v] }))}
            onChange={(next) => patch((c) => { c.overflow = next as Overflow; })} />
        </Row>
        <p className="muted small">{connection.overflow}: {OVERFLOW_HELP[connection.overflow]}.</p>
        <Row label="deadline (µs)" hint="optional; a late delivery is counted as a deadline miss">
          <NumberField value={connection.deadline_us} min={1} max={1000000000} optional placeholder="none" testId="connection-deadline"
            onCommit={(next) => patch((c) => { if (next === undefined) delete c.deadline_us; else c.deadline_us = next; })} />
        </Row>
      </Section>
      <Section title={`Transport in ${deployment?.id ?? "deployment"}`}>
        {binding ? (
          <div className="inline">
            <span className="mono">{binding.transport}</span>
            <QualBadge value={chosen?.qualification} />
            {info?.link ? <span className="muted">{info.link.from_domain} → {info.link.to_domain} · {info.link.scope.replace("_", " ")}</span> : null}
          </div>
        ) : (
          <div className="muted">No transport binding in this deployment.</div>
        )}
        {chosen && !chosen.legal ? <p className="problem">{chosen.reason}</p> : null}
        {binding && info && !chosen && info.selected_reason ? <p className="problem">{info.selected_reason}</p> : null}
        <button type="button" className="link-btn" onClick={() => studio.setInspectorTab("deployment")}>Choose a transport in the Deployment tab</button>
      </Section>
      <div className="inspector-actions">
        <Button kind="danger" small onClick={() => edit((draft) => {
          draft.assembly.connections = draft.assembly.connections.filter((c) => c.id !== connection.id);
          for (const dep of draft.deployments) dep.bindings = dep.bindings.filter((b) => b.connection !== connection.id);
        })}>Delete connection</Button>
      </div>
    </div>
  );
}

function ModelInspector() {
  const { model, edit, session } = useStudio();
  return (
    <div data-testid="inspector-model">
      <Section title="Model">
        <Row label="id">
          <TextField value={model.id} mono check={idCheck([], "model")} onCommit={(next) => edit((draft) => { draft.id = next; })} />
        </Row>
        <Row label="description">
          <TextField value={model.description ?? ""} testId="model-description" onCommit={(next) => edit((draft) => {
            if (next) draft.description = next; else delete draft.description;
          })} />
        </Row>
        <Row label="standard">
          <Select value={model.standard.name} options={[{ value: "sca", label: "sca (SCA-targeting)" }, { value: "native" }]}
            onChange={(next) => edit((draft) => { draft.standard.name = next as "sca" | "native"; })} />
        </Row>
        <Row label="version">
          <TextField value={model.standard.version ?? ""} mono placeholder="e.g. 4.1"
            check={(v) => (v.length > 16 ? "at most 16 characters" : null)}
            onCommit={(next) => edit((draft) => { if (next) draft.standard.version = next; else delete draft.standard.version; })} />
        </Row>
        <Row label="profile">
          <Select value={model.standard.profile ?? ""} options={[{ value: "", label: "not set" }, { value: "lightweight" }, { value: "medium" }, { value: "full" }]}
            onChange={(next) => edit((draft) => {
              if (next) draft.standard.profile = next as "lightweight" | "medium" | "full"; else delete draft.standard.profile;
            })} />
        </Row>
        <p className="muted small">Generated SCA output is SCA-targeting. Nothing produced by this tool is certified or claimed to be compliant.</p>
      </Section>
      <Section title="Contents">
        <table className="table">
          <tbody>
            <tr><td>messages</td><td className="num">{model.messages.length}</td></tr>
            <tr><td>interfaces</td><td className="num">{model.interfaces.length}</td></tr>
            <tr><td>component definitions</td><td className="num">{model.components.length}</td></tr>
            <tr><td>instances</td><td className="num">{model.assembly.instances.length}</td></tr>
            <tr><td>connections</td><td className="num">{model.assembly.connections.length}</td></tr>
            <tr><td>deployments</td><td className="num">{model.deployments.length}</td></tr>
          </tbody>
        </table>
      </Section>
      <Section title="File">
        <p className="mono small path">{session.model_path}</p>
        <p className="muted small">The model file is the source of truth. Node positions are kept beside it in {session.layout_path.split("/").pop()}.</p>
      </Section>
    </div>
  );
}

export function Inspector() {
  const studio = useStudio();
  const { selection, model, inspectorTab } = studio;
  const instance = selection?.kind === "instance" ? model.assembly.instances.find((i) => i.id === selection.id) : undefined;
  const connection = selection?.kind === "connection" ? model.assembly.connections.find((c) => c.id === selection.id) : undefined;
  const selectionLabel = instance ? "Instance" : connection ? "Connection" : "Model";
  return (
    <aside className="inspector" data-testid="inspector">
      <div className="tabs" role="tablist">
        <button type="button" role="tab" aria-selected={inspectorTab === "selection"} className={"tab" + (inspectorTab === "selection" ? " active" : "")}
          onClick={() => studio.setInspectorTab("selection")} data-testid="tab-selection">{selectionLabel}</button>
        <button type="button" role="tab" aria-selected={inspectorTab === "deployment"} className={"tab" + (inspectorTab === "deployment" ? " active" : "")}
          onClick={() => studio.setInspectorTab("deployment")} data-testid="tab-deployment">Deployment</button>
      </div>
      <div className="panel-scroll">
        {inspectorTab === "deployment" ? <DeploymentPanel /> : instance ? <InstanceInspector instance={instance} />
          : connection ? <ConnectionInspector connection={connection} /> : <ModelInspector />}
      </div>
    </aside>
  );
}
