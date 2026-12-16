"""High-level compile API used by the CLI, the service and the agent tools."""
from __future__ import annotations

from pathlib import Path

from wf import generators
from wf.artifacts import write_artifacts
from wf.diagnostics import Diagnostics
from wf.model import load_model, load_pack
from wf.resolve import resolve, validate


def validate_model_file(model_path: Path, deployment: str | None = None,
                        pack_dirs: list[Path] | None = None) -> tuple[dict | None, Diagnostics]:
    """Validate a model; with a deployment, also validate it against its board pack."""
    diags = Diagnostics()
    model = load_model(model_path, diags)
    if model is None:
        return None, diags
    targets = [deployment] if deployment else [d["id"] for d in model["deployments"]]
    if not targets:
        validate(model, diags)
    for dep_id in targets:
        plan_ir(model, dep_id, diags, pack_dirs)
    return model, diags


def plan_ir(model: dict, deployment: str, diags: Diagnostics, pack_dirs: list[Path] | None = None) -> dict | None:
    """The resolved IR of one deployment, or None with the errors added to `diags`.

    The deployment is judged on its own: errors already in `diags` (for example those of another
    deployment) do not stop it, so a caller that loops over the deployments reports all of them.
    """
    local = Diagnostics()
    ir = _plan_ir(model, deployment, local, pack_dirs)
    diags.extend(local)
    return ir


def _plan_ir(model: dict, deployment: str, diags: Diagnostics, pack_dirs: list[Path] | None = None) -> dict | None:
    dep = next((d for d in model["deployments"] if d["id"] == deployment), None)
    if dep is None:
        diags.error("E-DEP-01", "/deployments", f"unknown deployment '{deployment}'",
                    "available: " + ", ".join(d["id"] for d in model["deployments"]))
        return None
    pack = load_pack(dep["board"], diags, pack_dirs)
    if pack is None:
        return None
    return resolve(model, deployment, pack, diags)


def compile_file(model_path: Path, deployment: str, pack_dirs: list[Path] | None = None) -> tuple[dict | None, Diagnostics]:
    diags = Diagnostics()
    model = load_model(model_path, diags)
    if model is None:
        return None, diags
    return plan_ir(model, deployment, diags, pack_dirs), diags


def generate(ir: dict, out_dir: Path, backends: list[str] | None = None, force: bool = False,
             user_dir: Path | None = None, prune: bool = False) -> dict:
    names = backends or generators.available_backends()
    artifacts = generators.plan(ir, names)
    # The writer is told which backends ran: a subset leaves the files of the others alone.
    summary = write_artifacts(out_dir, artifacts, ir, force=force, user_dir=user_dir, backends=names, prune=prune)
    summary["backends"] = names
    return summary
