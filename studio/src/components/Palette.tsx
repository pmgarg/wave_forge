import { useMemo } from "react";
import type { DragEvent } from "react";
import { useStudio } from "../studio";
import { autoLayout, componentInUse } from "../modelOps";
import { DRAG_MIME, dropComponent } from "./Canvas";
import { Button } from "../widgets";
import type { Component } from "../types";

function summary(component: Component): string {
  const provides = component.ports.filter((p) => p.direction === "provides").length;
  const uses = component.ports.filter((p) => p.direction === "uses").length;
  const targets = [...new Set(component.implementations.map((i) => i.target_kind))].join(", ");
  return `${provides} in · ${uses} out · ${targets}`;
}

function PaletteItem({ component, source, title, onAdd, onEdit, onRemove }: {
  component: Component; source: "model" | "library"; title?: string; onAdd: () => void; onEdit?: () => void; onRemove?: () => void;
}) {
  const onDragStart = (event: DragEvent) => {
    event.dataTransfer.setData(DRAG_MIME, JSON.stringify({ source, id: component.id }));
    event.dataTransfer.setData("text/plain", component.id);
    event.dataTransfer.effectAllowed = "copy";
  };
  return (
    <div
      className="palette-item"
      draggable
      onDragStart={onDragStart}
      onDoubleClick={onAdd}
      title={(title ?? component.description ?? "") + "\n\nDrag onto the canvas (or double-click) to create an instance."}
      data-testid={`palette-${source}-${component.id}`}
    >
      <div className="palette-item-main">
        <div className="palette-item-head">
          <span className="palette-item-id">{component.id}</span>
          <span className={`badge kind-${component.kind}`}>{component.kind}</span>
        </div>
        <div className="palette-item-sub">{summary(component)}</div>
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
  const { model, session, layout } = studio;
  const positions = useMemo(
    () => autoLayout(model.assembly.instances, model.assembly.connections, layout.nodes),
    [model.assembly.instances, model.assembly.connections, layout.nodes],
  );
  const library = session.library.filter((entry) => !model.components.some((c) => c.id === entry.component.id));
  return (
    <div className="palette" data-testid="palette">
      <div className="panel-section-head">
        <span>In this model</span>
        <Button small onClick={() => studio.setComponentDialog({ id: null })} testId="new-component">New component</Button>
      </div>
      <div className="palette-list">
        {model.components.map((component) => (
          <PaletteItem
            key={component.id}
            component={component}
            source="model"
            onAdd={() => dropComponent(studio, { source: "model", id: component.id }, null, positions)}
            onEdit={() => studio.setComponentDialog({ id: component.id })}
            onRemove={componentInUse(model, component.id) || model.components.length <= 1 ? undefined : () =>
              studio.edit((draft) => {
                draft.components = draft.components.filter((c) => c.id !== component.id);
              })}
          />
        ))}
      </div>
      <div className="panel-section-head"><span>Library</span><span className="muted">{library.length} of {session.library.length}</span></div>
      <div className="palette-list">
        {library.map((entry) => (
          <PaletteItem
            key={entry.file}
            component={entry.component}
            source="library"
            title={`${entry.title}: ${entry.summary}`}
            onAdd={() => dropComponent(studio, { source: "library", id: entry.component.id }, null, positions)}
          />
        ))}
        {session.library.length === 0 ? <div className="empty">No library components found in library/components.</div> : null}
        {session.library.length > 0 && library.length === 0 ? <div className="empty">Every library component is already in the model.</div> : null}
        {session.library_errors.map((problem) => (
          <div className="empty warn" key={problem.file}>Skipped {problem.file}: {problem.message}</div>
        ))}
      </div>
      <div className="palette-foot">Drag a component onto the canvas to create an instance. Connect a uses port (right) to a provides port (left) of the same interface.</div>
    </div>
  );
}
