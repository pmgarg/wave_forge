import { useEffect, useRef, useState } from "react";
import { ReactFlowProvider } from "@xyflow/react";
import { api } from "./api";
import { StudioProvider, useStudio } from "./studio";
import { Toolbar } from "./components/Toolbar";
import { Palette } from "./components/Palette";
import { TypesPanel } from "./components/TypesPanel";
import { Canvas } from "./components/Canvas";
import { Inspector } from "./components/Inspector";
import { BottomPanel } from "./components/BottomPanel";
import { ComponentDialog } from "./components/ComponentDialog";
import type { Session } from "./types";

function isTextTarget(target: EventTarget | null): boolean {
  return target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement
    || (target instanceof HTMLElement && target.isContentEditable);
}

function Workspace() {
  const studio = useStudio();
  const { leftTab, pack, deployment, componentDialog, externalChange, dirty, readOnlyReason } = studio;
  const [bottomHeight, setBottomHeight] = useState(248);
  const drag = useRef<{ startY: number; startHeight: number } | null>(null);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const mod = event.ctrlKey || event.metaKey;
      if (!mod) return;
      const key = event.key.toLowerCase();
      if (key === "s") {
        event.preventDefault();
        void studio.save();
      } else if (key === "z" && !isTextTarget(event.target)) {
        event.preventDefault();
        if (event.shiftKey) studio.redo(); else studio.undo();
      } else if (key === "y" && !isTextTarget(event.target)) {
        event.preventDefault();
        studio.redo();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [studio.save, studio.undo, studio.redo]);

  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (dirty) event.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  useEffect(() => {
    const move = (event: PointerEvent) => {
      if (!drag.current) return;
      const next = drag.current.startHeight + (drag.current.startY - event.clientY);
      setBottomHeight(Math.max(120, Math.min(window.innerHeight - 260, next)));
    };
    const up = () => { drag.current = null; };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
  }, []);

  return (
    <div className="app" style={{ gridTemplateRows: `auto 1fr ${bottomHeight}px` }}>
      <Toolbar />
      <aside className="left">
        <div className="tabs" role="tablist">
          <button type="button" role="tab" aria-selected={leftTab === "components"} className={"tab" + (leftTab === "components" ? " active" : "")}
            onClick={() => studio.setLeftTab("components")} data-testid="tab-components">Components</button>
          <button type="button" role="tab" aria-selected={leftTab === "types"} className={"tab" + (leftTab === "types" ? " active" : "")}
            onClick={() => studio.setLeftTab("types")} data-testid="tab-types">Types</button>
        </div>
        <div className="panel-scroll">{leftTab === "components" ? <Palette /> : <TypesPanel />}</div>
      </aside>
      <main className="center">
        {readOnlyReason ? <div className="banner banner-warn" role="status">{readOnlyReason}</div> : null}
        {externalChange ? (
          <div className="banner banner-warn" role="status" data-testid="external-change">
            The model file changed on disk.
            <button type="button" className="link-btn" onClick={() => {
              if (!dirty || window.confirm("Discard the unsaved changes in the editor and reload the file?")) void studio.reload();
            }}>Reload</button>
          </div>
        ) : null}
        {pack?.qualification === "illustrative" ? (
          <div className="banner banner-illustrative" role="status" data-testid="illustrative-banner">
            <strong>Illustrative pack:</strong> generated code has not run on hardware. <span className="mono">{deployment?.board}</span> describes structure only.
          </div>
        ) : null}
        <Canvas />
      </main>
      <Inspector />
      <div className="bottom-wrap">
        <div className="resize-handle" role="separator" aria-orientation="horizontal" title="Drag to resize"
          onPointerDown={(event) => { drag.current = { startY: event.clientY, startHeight: bottomHeight }; event.preventDefault(); }} />
        <BottomPanel />
      </div>
      {componentDialog ? <ComponentDialog key={componentDialog.id ?? "(new)"} componentId={componentDialog.id} /> : null}
    </div>
  );
}

export function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.session().then(setSession).catch((err) => setError(String(err.message ?? err)));
  }, []);
  if (error) {
    return (
      <div className="splash" data-testid="splash-error">
        <h1>WaveForge Studio</h1>
        <p className="problem">{error}</p>
        <p>Start the service with <code>wf studio MODEL</code> and reload this page.</p>
      </div>
    );
  }
  if (!session) return <div className="splash"><h1>WaveForge Studio</h1><p className="muted">Loading the model…</p></div>;
  if (!session.model) {
    return (
      <div className="splash" data-testid="splash-invalid">
        <h1>WaveForge Studio</h1>
        <p>The model file could not be opened: <span className="mono">{session.model_path}</span></p>
        <ul>{session.diagnostics.map((d, i) => <li key={i} className="problem"><span className="mono">{d.rule_id}</span> {d.message}</li>)}</ul>
        <p className="muted">Fix the file in a text editor (or run <code>wf validate</code> on it) and reload this page.</p>
      </div>
    );
  }
  return (
    <StudioProvider session={session}>
      <ReactFlowProvider>
        <Workspace />
      </ReactFlowProvider>
    </StudioProvider>
  );
}
