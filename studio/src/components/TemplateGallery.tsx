import { useEffect, useState } from "react";
import { api, ApiFailure } from "../api";
import { KIND_LABEL } from "./InstanceNode";
import { Button } from "../widgets";
import type { Template } from "../types";

/** A small picture of a template: its chain of blocks and the domains it uses. */
function Thumbnail({ template }: { template: Template }) {
  return (
    <div className="tpl-thumb" aria-hidden="true">
      <div className="tpl-chain">
        {template.thumbnail.chain.map((block, index) => (
          <span key={index} className="tpl-chain-item">
            {index > 0 ? <span className="tpl-arrow">→</span> : null}
            <span className="tpl-block">{block}</span>
          </span>
        ))}
      </div>
      <div className="tpl-domains">
        {template.thumbnail.domains.map((kind) => <span key={kind} className={`tpl-domain lane-${kind}`}>{KIND_LABEL[kind]}</span>)}
      </div>
    </div>
  );
}

/**
 * Template gallery. `mode="start"`: the model file does not exist yet and one choice creates it.
 * `mode="open"`: a model is open; a template can start a new project beside it or be inserted into it.
 */
export function TemplateGallery({ mode, modelPath, dirty, onInsert, onClose, suggestion }: {
  mode: "start" | "open"; modelPath: string; dirty?: boolean; onInsert?: (template: Template) => void; onClose?: () => void; suggestion?: string | null;
}) {
  const [templates, setTemplates] = useState<Template[] | null>(null);
  const [problems, setProblems] = useState<string[]>([]);
  const [picked, setPicked] = useState<string | null>(suggestion ?? null);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  useEffect(() => {
    api.templates().then((result) => {
      setTemplates(result.templates);
      setProblems(result.errors.map((e) => `${e.file}: ${e.message}`));
    }).catch((err) => setError(String(err.message ?? err)));
  }, []);
  const nameOk = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(name);
  const create = async (template: Template) => {
    if (mode === "open" && dirty && !window.confirm("The open model has unsaved changes. Leave it and open the new project?")) return;
    setWorking(true);
    setError(null);
    try {
      const result = await api.newModel(template.id, mode === "open" ? name : undefined);
      if (!result.created) {
        setError(result.message ?? "the model was not created");
        return;
      }
      window.location.reload();
    } catch (err) {
      setError(err instanceof ApiFailure ? err.message : String(err));
    } finally {
      setWorking(false);
    }
  };
  const body = (
    <div className="gallery" data-testid="template-gallery">
      <div className="gallery-head">
        <div>
          <h2>{mode === "start" ? "Start from a template" : "Templates"}</h2>
          <p className="muted">
            {mode === "start"
              ? <>The model file <span className="mono">{modelPath}</span> does not exist yet. Choose a starting architecture; it is written to that file and opened.</>
              : "Each template is a complete model that validates and generates. Start a new project from one, or insert its blocks into the open model."}
          </p>
        </div>
        {onClose ? <Button onClick={onClose} testId="gallery-close">Close</Button> : null}
      </div>
      {error ? <div className="banner banner-warn" data-testid="gallery-error">{error}</div> : null}
      {templates === null && !error ? <div className="empty">Loading templates…</div> : null}
      {templates?.length === 0 ? <div className="empty">No templates found in library/templates.</div> : null}
      <div className="gallery-grid">
        {(templates ?? []).map((template) => (
          <div key={template.id} className={"tpl-card" + (picked === template.id ? " picked" : "")} data-testid={`template-${template.id}`}
            onClick={() => setPicked(template.id)}>
            <Thumbnail template={template} />
            <h3>{template.title}{suggestion === template.id ? <span className="badge sev-ok">suggested</span> : null}</h3>
            <p>{template.description}</p>
            <div className="tpl-meta muted">
              {template.counts.instances} blocks · {template.counts.connections} links · deployments: <span className="mono">{template.deployments.map((d) => d.id).join(", ")}</span>
            </div>
            <div className="tpl-actions">
              {mode === "start" ? (
                <Button kind="primary" disabled={working} onClick={() => void create(template)} testId={`template-create-${template.id}`}>Create model</Button>
              ) : (
                <>
                  <Button kind="primary" disabled={working} onClick={() => onInsert?.(template)} testId={`template-insert-${template.id}`}
                    title="Add this template's blocks, links and definitions to the open model (one undo step)">Insert into this model</Button>
                  {picked === template.id ? (
                    <span className="tpl-new">
                      <input className={"input mono" + (name && !nameOk ? " invalid" : "")} placeholder="new-project-name" value={name} onChange={(e) => setName(e.target.value)}
                        aria-label="new project directory name" data-testid="template-name" />
                      <Button disabled={working || !nameOk} onClick={() => void create(template)} testId={`template-create-${template.id}`}
                        title="Create ../<name>/model.json beside the open project and open it">Create project</Button>
                    </span>
                  ) : <button type="button" className="link-btn" onClick={() => setPicked(template.id)}>New project from this…</button>}
                </>
              )}
            </div>
          </div>
        ))}
      </div>
      {problems.map((problem) => <div key={problem} className="empty warn">Skipped {problem}</div>)}
      <p className="muted gallery-foot">Each template comes with working example logic: it is copied into the project's user/ directory when the model is created (existing files are never overwritten), so Generate, Build and Run show real traffic. Boards labelled illustrative describe structure only; code generated for them has not run on hardware.</p>
    </div>
  );
  if (mode === "start") return body;
  return (
    <div className="modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose?.(); }}>
      <div className="modal modal-gallery" role="dialog" aria-modal="true" aria-label="Templates">{body}</div>
    </div>
  );
}
