import { useState } from "react";
import { useStudio } from "../studio";
import { Button, NumberField, QualBadge, Select } from "../widgets";

function Icon({ d }: { d: string }) {
  return (
    <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
      <path d={d} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function Toolbar() {
  const studio = useStudio();
  const { model, session, deploymentId, pack, dirty, busy, diagnostics, readOnlyReason } = studio;
  const [strict, setStrict] = useState(false);
  const [duration, setDuration] = useState<number | undefined>(2000);
  const errors = diagnostics.filter((d) => d.severity === "error").length;
  const working = busy !== null;
  return (
    <header className="toolbar" data-testid="toolbar">
      <div className="brand">
        <span className="brand-name">WaveForge Studio</span>
        <span className="brand-model mono" title={session.model_path}>{model.id}</span>
        <span className={"dirty" + (dirty ? " on" : "")} data-testid="dirty-indicator" data-dirty={dirty ? "true" : "false"}
          title={dirty ? "There are unsaved changes" : "All changes are saved"}>
          {dirty ? "unsaved changes" : "saved"}
        </span>
      </div>
      <div className="tool-group">
        <Button kind="primary" onClick={() => void studio.save()} disabled={working || !dirty || !!readOnlyReason} testId="btn-save"
          title={readOnlyReason ?? "Write the model file (Ctrl+S)"}>Save</Button>
        <button type="button" className="btn btn-icon" onClick={studio.undo} disabled={!studio.canUndo} title="Undo (Ctrl+Z)" aria-label="Undo" data-testid="btn-undo">
          <Icon d="M6 3.5L2.5 7 6 10.5M3 7h6.5a4 4 0 010 8H8" />
        </button>
        <button type="button" className="btn btn-icon" onClick={studio.redo} disabled={!studio.canRedo} title="Redo (Ctrl+Shift+Z)" aria-label="Redo" data-testid="btn-redo">
          <Icon d="M10 3.5L13.5 7 10 10.5M13 7H6.5a4 4 0 000 8H8" />
        </button>
      </div>
      <div className="tool-group">
        <span className="tool-label">Deployment</span>
        <Select value={deploymentId} testId="deployment-select" ariaLabel="deployment"
          options={model.deployments.map((d) => ({ value: d.id, label: `${d.id} · ${d.board}` }))}
          onChange={(next) => studio.setDeploymentId(next)} />
        <QualBadge value={pack?.qualification} />
      </div>
      <div className="tool-group">
        <Button onClick={() => void studio.validateNow()} disabled={working} testId="btn-validate" title="Run the compiler's checks now">Validate</Button>
        <Button onClick={() => void studio.generate()} disabled={working || errors > 0 || !!readOnlyReason} testId="btn-generate"
          title={errors > 0 ? "Fix the errors first" : `Save, then generate code for ${deploymentId} into out/${deploymentId}`}>Generate</Button>
        <Button onClick={() => void studio.build(strict)} disabled={working} testId="btn-build"
          title={session.capabilities.build ? `wf build out/${deploymentId}` : "wf build is not installed; the result will say so"}>Build</Button>
        <label className="check tool-check" title="Link the heap-guard wrappers (wf build --strict)">
          <input type="checkbox" checked={strict} onChange={(e) => setStrict(e.target.checked)} /><span>strict</span>
        </label>
        <Button onClick={() => void studio.run(duration ?? null)} disabled={working} testId="btn-run"
          title={session.capabilities.run ? `wf run out/${deploymentId} --json` : "wf run is not installed; the result will say so"}>Run</Button>
        <span className="tool-duration" title="Stop the run after this many milliseconds; empty runs until the waveform stops itself">
          <NumberField value={duration} min={0} max={600000} optional placeholder="until done" onCommit={setDuration} ariaLabel="run duration in milliseconds" />
          <span className="muted">ms</span>
        </span>
      </div>
      <div className="tool-spacer" />
      <div className="tool-group tool-status">
        {busy ? <span className="busy" data-testid="busy">{busy}…</span> : null}
        <span className="ai-chip" data-testid="ai-indicator" title="The agent layer is optional and off. Nothing in this session is sent to a language model.">AI: off</span>
        <span className="muted version">wf {session.tool_version}</span>
      </div>
    </header>
  );
}
