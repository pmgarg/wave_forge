"""WINNF-XCVR2 (gap row T3): a model with an interface of style ``stream`` through the native
backend. The stream is lowered to a push interface and the generated message RxIqBlock
(host/wf/streams.py); the generated code, its tests and a run carry the sample blocks, and the
generated range check of ``count`` refuses a block that claims more samples than it holds.
Lowering and rules: tests/core/test_stream_rules.py."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from native_support import (
    GEN_FLAGS,
    compile_jobs,
    generate,
    need_runtime,
    need_tools,
    plan_ir,
    wf,
)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "stream"
MODEL = FIXTURE / "model.json"
USER = FIXTURE / "user"


def _gen(tmp: Path, user_src: Path | None = USER) -> tuple[Path, Path]:
    out, user = tmp / "out", tmp / "user"
    if user_src is not None:
        shutil.copytree(user_src, user)
    generate(MODEL, "one", out, user)
    return out, user


def test_plan_has_the_lowered_stream():
    ir = plan_ir(MODEL, "one")
    iface = next(i for i in ir["interfaces"] if i["id"] == "RxIq")
    assert iface["style"] == "push" and iface["message"] == "RxIqBlock"
    assert (iface["sample_type"], iface["block_samples"], iface["rate_hz"]) == ("ci16", 64, 1920000)
    block = next(m for m in ir["messages"] if m["id"] == "RxIqBlock")
    assert block["max_wire_bytes"] == 1 + 1 + 4 + 4 + 8 + 8 + 2 + 64 * 2 * 2


def test_generated_message_and_shim(tmp_path):
    out, _ = _gen(tmp_path)
    header = (out / "gen" / "common" / "RxIqBlock.h").read_text()
    assert "int16_t iq[128];" in header and "uint16_t count;" in header
    assert " *   count: 1u .. 64u" in header
    sink = (out / "gen" / "components" / "Sink" / "Sink_gen.c").read_text()
    assert "RxIqBlock_range_violation(" in sink and "Sink_on_iq_out_of_range(" in sink


def test_fresh_templates_compile(tmp_path):
    need_tools("gcc")
    out, user = _gen(tmp_path, user_src=None)
    assert "Sink_on_iq_out_of_range" in (user / "Sink" / "Sink_linux_c.c").read_text()
    failures = []
    for src, includes in compile_jobs(out, user, plan_ir(MODEL, "one")):
        cmd = ["gcc", *GEN_FLAGS, "-fsyntax-only", *[f"-I{d}" for d in dict.fromkeys(includes)], str(src)]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            failures.append(f"{src.name}:\n{proc.stderr[-1500:]}")
    assert not failures, "\n".join(failures)


def test_blocks_flow_and_the_overfull_block_is_refused(tmp_path):
    need_runtime()
    out, _ = _gen(tmp_path)
    proc = wf("build", out, "--strict", "-j", "2")
    assert proc.returncode == 0, proc.stderr[-6000:]
    proc = wf("test", out, "--strict", "--json")
    report = json.loads(proc.stdout)
    assert proc.returncode == 0 and report["verdict"] == "PASS", json.dumps(report)[:6000]
    assert report["heap_violations"] == 0
    assert report["component_tests"]["failed"] == 0 and report["component_tests"]["passed"] == 2
    summary = report["system"]["run"]["summary"]
    sink, radio = summary["instances"]["sink"]["properties"], summary["instances"]["radio"]["properties"]
    blocks = radio["blocks"]
    assert radio["done"] is True
    assert sink == {"received": blocks + 1, "refused": 1, "bad": 0}, "every block but the overfull one, intact"
    assert summary["connections"]["c_iq"]["sent"] == summary["connections"]["c_iq"]["delivered"] == blocks + 2


def test_a_model_with_only_generated_messages_builds_and_its_tests_pass(tmp_path):
    """stream_only.json has no hand-written message: the generated RxIqBlock is the only one. The
    fresh user templates build, and the generated component tests (codec, range, out_of_range)
    pass under the heap guard."""
    need_runtime()
    model = FIXTURE / "stream_only.json"
    out, user = tmp_path / "out", tmp_path / "user"
    generate(model, "one", out, user)
    assert sorted(p.name for p in (out / "gen" / "common").glob("*.h") if p.name[0].isupper()) == ["RxIqBlock.h"]
    proc = wf("build", out, "--strict", "-j", "2")
    assert proc.returncode == 0, proc.stderr[-6000:]
    for comp in ("Radio", "Sink"):
        binary = next(p for p in (out / "build").rglob(f"test_{comp}") if p.is_file())
        run = subprocess.run([str(binary)], capture_output=True, text=True, timeout=120, check=False)
        assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-3000:]
