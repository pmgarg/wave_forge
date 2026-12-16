import { useState } from "react";
import { useStudio } from "../studio";
import { implementationsFor, newDeployment, setBoard, uniqueId } from "../modelOps";
import { Button, QualBadge, Row, Section, Select, TextField, idCheck } from "../widgets";
import type { ConnectionTransports, Deployment, Placement, TransportOption } from "../types";

function transportLabel(option: TransportOption): string {
  return option.legal ? option.id : `${option.id} (not legal here)`;
}

function TransportDetails({ info, selected, onPick }: { info: ConnectionTransports; selected: string | undefined; onPick: (id: string) => void }) {
  return (
    <div className="transport-options" data-testid={`transport-options-${info.connection}`}>
      {info.link ? (
        <div className="muted small">
          {info.link.from_domain} → {info.link.to_domain} · {info.link.scope.replace("_", " ")} · {info.class} link
          {info.message ? <> · {info.message.id} up to {info.message.max_wire_bytes} bytes</> : null}
        </div>
      ) : null}
      {info.transports.map((option) => (
        <label key={option.id} className={"transport-option" + (option.legal ? "" : " illegal") + (option.id === selected ? " chosen" : "")}>
          <input type="radio" name={`transport-${info.connection}`} checked={option.id === selected} disabled={!option.legal}
            onChange={() => onPick(option.id)} />
          <span className="transport-main">
            <span className="transport-line">
              <span className="mono transport-id">{option.id}</span>
              <QualBadge value={option.qualification} />
              <span className="muted">{option.classes.join(", ")}</span>
              <span className="muted">{option.max_payload_bytes ? `≤ ${option.max_payload_bytes} B` : "in process"}</span>
              {option.implementation ? <span className="muted mono">{option.implementation}</span> : null}
            </span>
            {!option.legal ? <span className="transport-reason">{option.reason}</span> : null}
            {option.legal ? option.notes.filter((n) => n.severity === "warning").map((n) => <span className="transport-note" key={n.rule_id}>{n.message}</span>) : null}
          </span>
        </label>
      ))}
    </div>
  );
}

export function DeploymentPanel() {
  const studio = useStudio();
  const { model, deployment, pack, session, edit, transports } = studio;
  const [expanded, setExpanded] = useState<string | null>(null);
  const packs = session.packs.filter((p) => p.valid);
  const transportsCurrent = transports?.deployment === deployment?.id ? transports : null;

  const withDeployment = (fn: (dep: Deployment) => void) => edit((draft) => {
    const target = draft.deployments.find((d) => d.id === deployment?.id);
    if (target) fn(target);
  });

  // Adding a deployment asks for its id first: the id names the output directory out/<id>.
  const [adding, setAdding] = useState<{ copyFrom?: Deployment; id: string } | null>(null);
  const takenIds = model.deployments.map((d) => d.id);
  const startAdding = (copyFrom?: Deployment) => setAdding({
    copyFrom, id: uniqueId(copyFrom ? `${copyFrom.id}_copy` : `${(deployment?.board ?? packs[0]?.id ?? "host").replace(/[^A-Za-z0-9_]/g, "_")}_new`, takenIds),
  });
  const addingProblem = adding ? idCheck(takenIds, "deployment")(adding.id) : null;
  const addDeployment = (copyFrom: Deployment | undefined, id: string) => {
    setAdding(null);
    edit((draft) => {
      if (copyFrom) draft.deployments.push({ ...structuredClone(copyFrom), id });
      else draft.deployments.push(newDeployment(draft, id, deployment?.board ?? packs[0]?.id ?? "host_sim", session.packs));
    });
    studio.setDeploymentId(id);
    if (!copyFrom) void studio.autoBind([id], undefined, true);
  };

  if (!deployment) {
    return (
      <div className="empty">
        This model has no deployment. <Button small onClick={() => addDeployment(undefined, uniqueId("host_linux", takenIds))} testId="add-first-deployment">Add deployment</Button>
      </div>
    );
  }

  const domains = pack?.domains ?? [];
  const setPlacement = (instanceId: string, fn: (placement: Placement) => void) => withDeployment((dep) => {
    let placement = dep.placements.find((p) => p.instance === instanceId);
    if (!placement) {
      placement = { instance: instanceId, domain: "", implementation: "" };
      dep.placements.push(placement);
    }
    fn(placement);
  });
  const setBinding = (connectionId: string, transport: string) => withDeployment((dep) => {
    const binding = dep.bindings.find((b) => b.connection === connectionId);
    if (binding) {
      if (binding.transport !== transport) delete binding.config;
      binding.transport = transport;
    } else {
      dep.bindings.push({ connection: connectionId, transport });
    }
  });
  const needsBinding = model.assembly.connections.filter((conn) => {
    const info = transportsCurrent?.connections[conn.id];
    const binding = deployment.bindings.find((b) => b.connection === conn.id);
    const chosen = info?.transports.find((t) => t.id === binding?.transport);
    return !binding || (info?.available && !chosen?.legal);
  }).length;

  return (
    <div data-testid="deployment-panel">
      <Section
        title="Deployment"
        actions={<>
          <button type="button" className="link-btn" onClick={() => startAdding()} data-testid="add-deployment">Add</button>
          <button type="button" className="link-btn" onClick={() => startAdding(deployment)} data-testid="duplicate-deployment">Duplicate</button>
          <button type="button" className="link-btn danger" disabled={model.deployments.length <= 1}
            onClick={() => edit((draft) => { draft.deployments = draft.deployments.filter((d) => d.id !== deployment.id); })}>Remove</button>
        </>}
      >
        {adding ? (
          <form className="add-deployment" data-testid="add-deployment-form"
            onSubmit={(e) => { e.preventDefault(); if (!addingProblem) addDeployment(adding.copyFrom, adding.id); }}>
            <span className="muted">{adding.copyFrom ? `Copy of ${adding.copyFrom.id}, new id` : "New deployment id"}</span>
            <input className={"input mono" + (addingProblem ? " invalid" : "")} value={adding.id} autoFocus spellCheck={false} aria-label="new deployment id"
              data-testid="add-deployment-id" onChange={(e) => setAdding({ ...adding, id: e.target.value })}
              onKeyDown={(e) => { if (e.key === "Escape") setAdding(null); e.stopPropagation(); }} />
            <Button small kind="primary" onClick={() => { if (!addingProblem) addDeployment(adding.copyFrom, adding.id); }} disabled={Boolean(addingProblem)} testId="add-deployment-create">Create</Button>
            <Button small onClick={() => setAdding(null)}>Cancel</Button>
            {addingProblem ? <span className="problem small" role="alert">{addingProblem}</span> : <span className="muted small">names the output directory out/{adding.id}</span>}
          </form>
        ) : null}
        <Row label="deployment">
          <Select value={deployment.id} testId="deployment-panel-select" options={model.deployments.map((d) => ({ value: d.id }))}
            onChange={(next) => studio.setDeploymentId(next)} />
        </Row>
        <Row label="id">
          <TextField value={deployment.id} mono testId="deployment-id"
            check={idCheck(model.deployments.filter((d) => d.id !== deployment.id).map((d) => d.id), "deployment")}
            onCommit={(next) => {
              withDeployment((dep) => { dep.id = next; });
              studio.setDeploymentId(next);
            }} />
        </Row>
        <Row label="board">
          <span className="inline tight">
            <Select value={deployment.board} testId="deployment-board"
              options={packs.map((p) => ({ value: p.id, label: p.id, title: `${p.name} (${p.qualification})` }))}
              onChange={(next) => withDeployment((dep) => {
                const draftModel = { ...model, deployments: [dep] };
                setBoard(draftModel, dep, next, session.packs);
              })} />
            <QualBadge value={pack?.qualification} />
          </span>
        </Row>
        {pack ? <p className="description">{pack.name}</p> : <p className="problem">Board pack '{deployment.board}' is not available.</p>}
        {pack?.qualification === "illustrative" ? (
          <p className="banner-inline" data-testid="illustrative-note">Illustrative pack: generated code has not run on hardware.</p>
        ) : null}
        <Row label="description">
          <TextField value={deployment.description ?? ""} onCommit={(next) => withDeployment((dep) => {
            if (next) dep.description = next; else delete dep.description;
          })} />
        </Row>
      </Section>

      <Section title="Placement">
        <table className="table placement-table" data-testid="placement-table">
          <thead><tr><th>instance</th><th>domain</th><th>implementation</th><th>process</th></tr></thead>
          <tbody>
            {model.assembly.instances.map((instance) => {
              const placement = deployment.placements.find((p) => p.instance === instance.id);
              const component = model.components.find((c) => c.id === instance.component);
              const domain = domains.find((d) => d.id === placement?.domain);
              const offered = implementationsFor(component, domain?.kind);
              return (
                <tr key={instance.id} data-testid={`placement-${instance.id}`}>
                  <td>
                    <button type="button" className="link-btn mono" onClick={() => studio.select({ kind: "instance", id: instance.id })}>{instance.id}</button>
                  </td>
                  <td>
                    <span className="inline tight">
                      <span className={`swatch domain-${domain?.kind ?? "none"}`} />
                      <Select
                        value={placement?.domain ?? ""}
                        placeholder="place…"
                        testId={`placement-domain-${instance.id}`}
                        ariaLabel={`domain of ${instance.id}`}
                        options={domains.map((d) => {
                          const possible = implementationsFor(component, d.kind).length > 0;
                          return { value: d.id, label: `${d.id} · ${d.kind}`, disabled: !possible, title: possible ? undefined : `${instance.component} has no ${d.kind} implementation` };
                        })}
                        onChange={(next) => {
                          const changed = setPlacement(instance.id, (p) => {
                            p.domain = next;
                            const kind = domains.find((d) => d.id === next)?.kind;
                            const fits = implementationsFor(component, kind);
                            if (!fits.some((i) => i.id === p.implementation) && fits.length > 0) p.implementation = fits[0].id;
                            delete p.process;
                          });
                          // A move to another domain changes which transports are legal: rebind the links of this instance.
                          if (changed) {
                            const touched = model.assembly.connections
                              .filter((c) => c.from.split(".")[0] === instance.id || c.to.split(".")[0] === instance.id).map((c) => c.id);
                            void studio.autoBind([deployment.id], touched, true);
                          }
                        }}
                      />
                    </span>
                  </td>
                  <td>
                    <Select
                      value={placement?.implementation ?? ""}
                      placeholder={placement ? "none fits" : "—"}
                      disabled={!placement}
                      testId={`placement-impl-${instance.id}`}
                      ariaLabel={`implementation of ${instance.id}`}
                      options={offered.map((i) => ({ value: i.id, title: `${i.target_kind}, ${i.language}, ${i.memory_profile}` }))}
                      onChange={(next) => setPlacement(instance.id, (p) => { p.implementation = next; })}
                    />
                  </td>
                  <td>
                    <TextField
                      value={placement?.process ?? ""}
                      mono
                      disabled={!placement}
                      placeholder="default"
                      ariaLabel={`process of ${instance.id}`}
                      check={(v) => (v === "" ? null : idCheck([], "process")(v))}
                      onCommit={(next) => setPlacement(instance.id, (p) => { if (next) p.process = next; else delete p.process; })}
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <p className="muted small">Only implementations whose target kind matches the domain are offered. Instances that share a process name run in one executable.</p>
      </Section>

      <Section
        title="Transports"
        actions={needsBinding > 0 ? (
          <button type="button" className="link-btn" data-testid="auto-bind" onClick={() => void studio.autoBind([deployment.id])}>
            Bind {needsBinding} automatically
          </button>
        ) : undefined}
      >
        {model.assembly.connections.length === 0 ? <div className="empty">No connections yet.</div> : null}
        <div className="binding-list" data-testid="binding-table">
          {model.assembly.connections.map((conn) => {
            const binding = deployment.bindings.find((b) => b.connection === conn.id);
            const info = transportsCurrent?.connections[conn.id];
            const chosen = info?.transports.find((t) => t.id === binding?.transport);
            const problem = !binding ? "no transport chosen"
              : info && info.available && !chosen ? info.selected_reason ?? "not offered by the board"
              : chosen && !chosen.legal ? chosen.reason : null;
            const open = expanded === conn.id;
            return (
              <div className={"binding" + (problem ? " has-problem" : "")} key={conn.id} data-testid={`binding-${conn.id}`}>
                <div className="binding-row">
                  <button type="button" className="link-btn mono binding-id" title={`${conn.from} → ${conn.to}`}
                    onClick={() => studio.select({ kind: "connection", id: conn.id })}>{conn.id}</button>
                  <Select
                    value={binding?.transport ?? ""}
                    placeholder="choose…"
                    invalid={!!problem}
                    testId={`binding-transport-${conn.id}`}
                    ariaLabel={`transport of ${conn.id}`}
                    disabled={!info?.available}
                    options={(info?.transports ?? []).map((t) => ({ value: t.id, label: transportLabel(t), disabled: !t.legal, title: t.legal ? undefined : t.reason }))}
                    onChange={(next) => setBinding(conn.id, next)}
                  />
                  <QualBadge value={chosen?.qualification} />
                  <button type="button" className="link-btn" aria-expanded={open} onClick={() => setExpanded(open ? null : conn.id)}
                    data-testid={`binding-expand-${conn.id}`}>{open ? "Hide" : "Options"}</button>
                </div>
                {problem ? <div className="binding-problem" data-testid={`binding-problem-${conn.id}`}>{problem}</div> : null}
                {info && !info.available && info.reason ? <div className="binding-problem">{info.reason}</div> : null}
                {open && info ? <TransportDetails info={info} selected={binding?.transport} onPick={(id) => setBinding(conn.id, id)} /> : null}
              </div>
            );
          })}
        </div>
        <p className="muted small">
          Legality comes from the compiler ({transportsCurrent?.source === "pack_rules" ? "board pack rules; the model does not resolve yet" : "resolved against the board pack"}).
          Options that cannot carry a link are disabled and say why.
        </p>
      </Section>
    </div>
  );
}
