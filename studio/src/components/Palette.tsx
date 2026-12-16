import { useMemo, useState } from "react";
import type { DragEvent } from "react";
import { useStudio } from "../studio";
import { componentInUse } from "../modelOps";
import { DRAG_MIME, dropComponent } from "./Canvas";
import { KindIcon } from "./InstanceNode";
import { Button } from "../widgets";
import type { Component, ComponentKind, TargetKind } from "../types";

const KINDS: ComponentKind[] = ["application", "device", "service"];
const TARGETS: TargetKind[] = ["linux", "rtos", "baremetal", "fpga"];   // BAREMETAL

function PaletteItem({ component, source, title, onAdd, onEdit, onRemove }: {
  component: Component; source: "model" | "library"; title?: string; onAdd: () => void; onEdit?: () => void; onRemove?: () => void;
}) {
  const onDragStart = (event: DragEvent) => {
    event.dataTransfer.setData(DRAG_MIME, JSON.stringify({ source, id: component.id }));
    event.dataTransfer.setData("text/plain", component.id);
    event.dataTransfer.effectAllowed = "copy";
  };
  const provides = component.ports.filter((p) => p.direction === "provides").length;
  const uses = component.ports.filter((p) => p.direction === "uses").length;
  const targets = new Set(component.implementations.map((i) => i.target_kind));
  return (
    <div
      className="palette-item"
      draggable
      onDragStart={onDragStart}
      onDoubleClick={onAdd}
      title={(title ?? component.description ?? "") + "\n\nDrag onto the canvas (or double-click) to create an instance."}
      data-testid={`palette-${source}-${component.id}`}
    >
      <KindIcon kind={component.kind} />
      <div className="palette-item-main">
        <div className="palette-item-head">
          <span className="palette-item-id">{component.id}</span>
          <span className={`badge kind-${component.kind}`}>{component.kind}</span>
        </div>
        <div className="palette-item-sub">
          <span>{provides} in · {uses} out</span>
          <span className="node-targets">{TARGETS.filter((t) => targets.has(t)).map((t) => <span key={t} className={`target-chip target-${t} active`}>{t}</span>)}</span>
        </div>
      </div>
      {onEdit ? (
        <div className="palette-item-actions">
          <button type="button" className="link-btn" onClick={onEdit} data-testid={`edit-component-${component.id}`}>Edit</button>
          {onRemove ? <button type="button" className="link-btn danger" onClick={onRemove}>Remove</button> : null}
        </div>
      ) : null}
    </div>
  );
}

export function Palette() {
  const studio = useStudio();
  const { model, session } = studio;
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState<ComponentKind | null>(null);
  const [target, setTarget] = useState<TargetKind | null>(null);
  const matches = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    return (component: Component, extra = "") => {
      if (kind && component.kind !== kind) return false;
      if (target && !component.implementations.some((i) => i.target_kind === target)) return false;
      const text = `${component.id} ${component.description ?? ""} ${component.ports.map((p) => `${p.id} ${p.interface}`).join(" ")} ${extra}`.toLowerCase();
      return words.every((word) => text.includes(word));
    };
  }, [query, kind, target]);
  const filtering = query.trim() !== "" || kind !== null || target !== null;
  const mine = model.components.filter((c) => matches(c));
  const offered = session.library.filter((entry) => !model.components.some((c) => c.id === entry.component.id));
  const library = offered.filter((entry) => matches(entry.component, `${entry.title} ${entry.summary} ${entry.tags.join(" ")}`));
  return (
    <div className="palette" data-testid="palette">
      <div className="palette-search">
        <input className="input" type="search" placeholder="Search components, ports, interfaces" value={query}
          onChange={(e) => setQuery(e.target.value)} aria-label="search components" data-testid="palette-search" />
        <div className="filter-row">
          {KINDS.map((k) => (
            <button type="button" key={k} className={"filter-chip" + (kind === k ? " on" : "")} onClick={() => setKind(kind === k ? null : k)}
              aria-pressed={kind === k} data-testid={`filter-kind-${k}`}>{k}</button>
          ))}
        </div>
        <div className="filter-row">
          <span className="filter-label">runs on</span>
          {TARGETS.map((t) => (
            <button type="button" key={t} className={`filter-chip target-${t}` + (target === t ? " on" : "")} onClick={() => setTarget(target === t ? null : t)}
              aria-pressed={target === t} data-testid={`filter-target-${t}`}>{t}</button>
          ))}
          {filtering ? <button type="button" className="link-btn" onClick={() => { setQuery(""); setKind(null); setTarget(null); }}>Clear</button> : null}
        </div>
      </div>
      <div className="panel-section-head">
        <span>In this model</span>
        <Button small onClick={() => studio.setComponentDialog({ id: null })} testId="new-component">New component</Button>
      </div>
      <div className="palette-list">
        {mine.map((component) => (
          <PaletteItem
            key={component.id}
            component={component}
            source="model"
            onAdd={() => dropComponent(studio, { source: "model", id: component.id })}
            onEdit={() => studio.setComponentDialog({ id: component.id })}
            onRemove={componentInUse(model, component.id) || model.components.length <= 1 ? undefined : () =>
              studio.edit((draft) => {
                draft.components = draft.components.filter((c) => c.id !== component.id);
              })}
          />
        ))}
        {mine.length === 0 ? <div className="empty">{filtering ? "No component of this model matches the filter." : "This model has no components yet. Drag one from the library below or create one."}</div> : null}
      </div>
      <div className="panel-section-head"><span>Library</span><span className="muted">{library.length} of {session.library.length}</span></div>
      <div className="palette-list">
        {library.map((entry) => (
          <PaletteItem
            key={entry.file}
            component={entry.component}
            source="library"
            title={`${entry.title}: ${entry.summary}`}
            onAdd={() => dropComponent(studio, { source: "library", id: entry.component.id })}
          />
        ))}
        {session.library.length === 0 ? <div className="empty">No library components found in library/components.</div> : null}
        {session.library.length > 0 && offered.length === 0 ? <div className="empty">Every library component is already in the model.</div> : null}
        {offered.length > 0 && library.length === 0 ? <div className="empty">No library component matches the filter.</div> : null}
        {session.library_errors.map((problem) => (
          <div className="empty warn" key={problem.file}>Skipped {problem.file}: {problem.message}</div>
        ))}
      </div>
      <div className="palette-foot">Drag onto the canvas, or double-click, to create an instance.</div>
    </div>
  );
}
