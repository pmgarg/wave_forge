import { useState } from "react";
import { useStudio } from "../studio";
import type { Step } from "../studio";
import { Button, NumberField, QualBadge, Select } from "../widgets";

function Icon({ d }: { d: string }) {
  return (
    <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
      <path d={d} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

type StepState = "idle" | "done" | "failed" | "stale" | "todo";
const STATE_TEXT: Record<StepState, string> = {
  idle: "not done yet", done: "done for the model as shown", failed: "failed", stale: "out of date: the model changed since", todo: "needs attention",
};

function StepButton({ label, state, onClick, disabled, title, testId, last }: {
  label: string; state: StepState; onClick: () => void; disabled?: boolean; title: string; testId: string; last?: boolean;
}) {
  return (
    <>
      <button type="button" className={`step step-${state}`} onClick={onClick} disabled={disabled} data-testid={testId} data-state={state}
        title={`${title}\nStatus: ${STATE_TEXT[state]}`}>
        <span className="step-dot" aria-hidden="true">{state === "done" ? "✓" : state === "failed" ? "!" : state === "stale" ? "↻" : ""}</span>
        <span>{label}</span>
      </button>
      {last ? null : <span className="step-arrow" aria-hidden="true">›</span>}
    </>
  );
}

export function Toolbar() {
  const studio = useStudio();
  const { model, session, deployment, deploymentId, pack, dirty, busy, diagnostics, readOnlyReason, steps, outputState, agent } = studio;
  // The heap guard (--strict) is on by default: a run without it measures nothing about allocation.
  const [strict, setStrict] = useState(true);
  // A waveform that asks to stop ends sooner; one without stop logic ends normally after this time.
  const [duration, setDuration] = useState<number | undefined>(3000);
  // Boards whose domains execute on a target cannot be run or tested from here: there is no board.
  const targetOnly = Boolean(pack?.domains?.some((d) => d.execution === "target"));
  const targetTip = "cross-build only: nothing runs on a board from here";
  const errors = diagnostics.filter((d) => d.severity === "error");
  const working = busy !== null;
  const depIndex = model.deployments.findIndex((d) => d.id === deploymentId);
  const depErrors = errors.filter((d) => d.path.startsWith(`/deployments/${depIndex}/`) || d.path === `/deployments/${depIndex}`).length;
  const designErrors = errors.filter((d) => !d.path.startsWith("/deployments/")).length;
  const unplaced = deployment ? model.assembly.instances.filter((i) => !deployment.placements.some((p) => p.instance === i.id)).length : 0;
  const unbound = deployment ? model.assembly.connections.filter((c) => !deployment.bindings.some((b) => b.connection === c.id)).length : 0;
  const stepState = (step: Step): StepState => {
    const rec = steps[step];
    if (rec) return rec.model === model ? (rec.ok ? "done" : "failed") : "stale";
    if (step === "generate" && outputState?.generated) return outputState.stale || dirty ? "stale" : "done";
    return "idle";
  };
  const design: StepState = designErrors > 0 ? "failed" : model.assembly.instances.length === 0 ? "todo" : "done";
  const deploy: StepState = !deployment ? "todo" : depErrors > 0 ? "failed" : unplaced + unbound > 0 ? "todo" : "done";
  const blocked = errors.length > 0 || !!readOnlyReason;
  return (
    <header className="toolbar" data-testid="toolbar">
      <div className="toolbar-row">
        <div className="brand">
          <span className="brand-name">WaveForge Studio</span>
          <span className="brand-model mono" title={session.model_path}>{model.id}</span>
          <span className={"dirty" + (dirty ? " on" : "")} data-testid="dirty-indicator" data-dirty={dirty ? "true" : "false"}
            title={dirty ? "There are unsaved changes" : "All changes are saved"}>
            {dirty ? "unsaved" : "saved"}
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
          <Button onClick={() => studio.setGallery(true)} testId="btn-templates" title="Start a new project from a template, or insert a template into this model">Templates</Button>
        </div>
        <div className="tool-group">
          <span className="tool-label">Deployment</span>
          <Select value={deploymentId} testId="deployment-select" ariaLabel="deployment"
            options={model.deployments.map((d) => ({ value: d.id, label: `${d.id} · ${d.board}` }))}
            onChange={(next) => studio.setDeploymentId(next)} />
          <QualBadge value={pack?.qualification} />
        </div>
        <div className="tool-spacer" />
        <div className="tool-group tool-status">
          {busy ? <span className="busy" data-testid="busy">{busy}…</span> : null}
          <button type="button" role="switch" aria-checked={agent.enabled} className={"ai-switch" + (agent.enabled ? " on" : "")} data-testid="ai-switch"
            onClick={() => void studio.setAgentEnabled(!agent.enabled)}
            title={agent.enabled
              ? `The agent layer is on: checks, proposals and the assistant are available. Language model: ${agent.provider ?? "none configured (deterministic answers only)"}.`
              : "The agent layer is off: it is not loaded and nothing is sent to a language model. Click to turn it on."}>
            <span className="ai-knob" aria-hidden="true" />
            <span>AI: {agent.enabled ? "on" : "off"}</span>
          </button>
          <span className="muted version">wf {session.tool_version}</span>
        </div>
      </div>
      <div className="toolbar-row workflow" data-testid="workflow">
        <StepButton label="Design" state={design} testId="btn-validate" onClick={() => void studio.validateNow()} disabled={working}
          title={designErrors > 0 ? `${designErrors} error(s) in the architecture; click to run the compiler's checks` : "Blocks, ports and links. Click to run the compiler's checks now."} />
        <StepButton label="Deploy" state={deploy} testId="btn-deploy" onClick={() => studio.setInspectorTab("deployment")}
          title={deploy === "todo" ? `${unplaced} instance(s) not placed, ${unbound} link(s) without a transport in ${deploymentId}` : `Placement and transports of ${deploymentId}. Click to open the Deployment tab.`} />
        <StepButton label="Generate" state={stepState("generate")} testId="btn-generate" onClick={() => void studio.generate()} disabled={working || blocked}
          title={errors.length > 0 ? "Fix the errors first" : `Save, then generate code for ${deploymentId} into out/${deploymentId}`} />
        <StepButton label="Build" state={stepState("build")} testId="btn-build" onClick={() => void studio.build(strict)} disabled={working}
          title={session.capabilities.build ? `wf build out/${deploymentId}` : "wf build is not installed; the result will say so"} />
        <StepButton label="Test" state={stepState("test")} testId="btn-test" onClick={() => void studio.test(strict)} disabled={working || targetOnly}
          title={targetOnly ? targetTip : session.capabilities.test ? `wf test out/${deploymentId}: component tests and the system run` : "wf test is not installed; the result will say so"} />
        <StepButton label="Run" state={stepState("run")} testId="btn-run" onClick={() => void studio.run(duration ?? null)} disabled={working || targetOnly} last
          title={targetOnly ? targetTip : session.capabilities.run ? `wf run out/${deploymentId}; counters appear on the links` : "wf run is not installed; the result will say so"} />
        <Button kind="primary" small onClick={() => void studio.runAll(strict, duration ?? null, !targetOnly)} disabled={working || blocked} testId="btn-run-all"
          title={targetOnly ? `Generate and build; ${targetTip}` : "Generate, build, test and run in order; stops at the first step that fails"}>Run all</Button>
        <label className={"check tool-check" + (strict ? "" : " off")} data-testid="strict-toggle"
          title="Heap guard (wf build --strict, wf test --strict): allocator calls made by framework and user code in strict contexts are counted and fail the run. When it is off, allocation is not measured.">
          <input type="checkbox" checked={strict} onChange={(e) => setStrict(e.target.checked)} data-testid="strict-input" /><span>heap guard{strict ? "" : " off"}</span>
        </label>
        <span className="tool-duration" title="Stop the run after this many milliseconds; empty runs until the waveform stops itself (at most 60 s)">
          <span className="muted">run for</span>
          <NumberField value={duration} min={0} max={600000} optional placeholder="until done" onCommit={setDuration} ariaLabel="run duration in milliseconds" />
          <span className="muted">ms</span>
        </span>
        <span className="workflow-note muted">
          {targetOnly ? "target board: generate and cross-build only, nothing runs on a board from here" : outputState?.generated && stepState("generate") === "stale" ? "generated code is older than the model" : ""}
        </span>
      </div>
    </header>
  );
}
