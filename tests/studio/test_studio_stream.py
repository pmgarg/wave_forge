"""XCVR2 hook: the interface style ``stream`` in the Studio.

- studio/src/modelOps.ts: setInterfaceStyle, streamLabel / streamDetail, checkBlockSamples / checkSampleRate,
  streamProblems, onlyStreams, handlerIdsOfPort and editInterface on a stream (run with node, TypeScript
  loaded directly, as in test_studio_library_record.py);
- the service: validate, save, transports (the generated block message and its wire size) and generate
  for a model with a stream interface and for one whose messages all come from streams.
The compiler side is tested in tests/core/test_stream_rules.py and tests/native/test_streams.py."""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
from pathlib import Path

import pytest
from studio_support import REPO
from wf import service as studio_service

MODEL_OPS = REPO / "studio" / "src" / "modelOps.ts"
STREAM_MODEL = REPO / "tests" / "native" / "fixtures" / "stream" / "model.json"
STREAM_ONLY = STREAM_MODEL.with_name("stream_only.json")

SCRIPT = r"""
const ops = await import(process.argv[2]);
const model = JSON.parse((await import("node:fs")).readFileSync(process.argv[3], "utf-8"));
const out = {};
const clone = (x) => JSON.parse(JSON.stringify(x));

// style changes
const push = { id: "P", version: "1.0.0", style: "push", message: "Ctl" };
ops.setInterfaceStyle(push, "stream", "Ctl");
out.push_to_stream = push;
const stream = clone(push);
stream.block_samples = 64;
ops.setInterfaceStyle(stream, "push", "Ctl");
out.stream_to_push = stream;
const kept = clone(push);
kept.block_samples = 64;
ops.setInterfaceStyle(kept, "stream", "Ctl");
out.stream_to_stream_keeps = kept.block_samples;
const opsIface = { id: "O", version: "1.0.0", style: "push", message: "Ctl" };
ops.setInterfaceStyle(opsIface, "operations", "Ctl");
ops.setInterfaceStyle(opsIface, "stream", "Ctl");
out.ops_to_stream_keys = Object.keys(opsIface).sort();

// labels
const rx = model.interfaces.find((i) => i.id === "RxIq");
out.label = ops.interfaceLabel(rx);
out.detail = ops.interfaceDetail(rx);
out.block = ops.streamBlockId(rx);
out.messages = ops.interfaceMessages(rx);
out.operations = ops.operationsOf(rx);

// handlers: a stream port is handled like a push port, under its own id
const sink = model.components.find((c) => c.id === "Sink");
const radio = model.components.find((c) => c.id === "Radio");
out.sink_handlers = ops.handlerIdsOfPort(model.interfaces, sink.ports.find((p) => p.id === "iq"));
out.radio_handlers = ops.handlerIdsOfPort(model.interfaces, radio.ports.find((p) => p.id === "iq"));

// switching the used interface between push and stream keeps the handler and its context
const edited = clone(model);
ops.editInterface(edited, "RxIq", (t) => ops.setInterfaceStyle(t, "push", "Ctl"));
out.after_push = edited.components.find((c) => c.id === "Sink").implementations[0].handlers;
ops.editInterface(edited, "RxIq", (t) => ops.setInterfaceStyle(t, "stream", "Ctl"));
out.after_stream = edited.components.find((c) => c.id === "Sink").implementations[0].handlers;
out.after_stream_iface = edited.interfaces.find((i) => i.id === "RxIq");

// field checks
out.block_checks = ["1", "256", "32767", "0", "32768", "2.5", "", "x"].map((t) => ops.checkBlockSamples(t));
out.rate_checks = ["1920000", "1.92e6", "0", "-5", "fast", ""].map((t) => ops.checkSampleRate(t));

// problems as the compiler would report them
out.problems_ok = ops.streamProblems(model, rx);
out.problems_push = ops.streamProblems(model, model.interfaces.find((i) => i.id === "CtlPush"));
const clash = clone(model);
clash.messages.push({ id: "RxIqBlock", version: "1.0.0", fields: [{ id: "x", type: "u8" }] });
out.problems_clash = ops.streamProblems(clash, rx);
out.problems_bad = ops.streamProblems(model, { ...rx, sample_type: "cs8", block_samples: 0, rate_hz: 0 });
out.problems_long = ops.streamProblems(model, { ...rx, id: "S".repeat(60) });

// a model needs no hand-written message when all its interfaces are streams
out.only_streams = ops.onlyStreams(model);
const only = clone(model);
only.interfaces = only.interfaces.filter((i) => i.style === "stream");
out.only_streams_after = ops.onlyStreams(only);
out.only_streams_empty = ops.onlyStreams({ ...only, interfaces: [] });
console.log(JSON.stringify(out));
"""


def _run_model_ops(tmp_path: Path) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    script = tmp_path / "stream.mjs"
    script.write_text(SCRIPT)
    proc = subprocess.run([node, "--no-warnings", str(script), MODEL_OPS.as_uri(), str(STREAM_MODEL)],
                          capture_output=True, text=True, timeout=60, check=False)
    if proc.returncode != 0 and ("ERR_UNKNOWN_FILE_EXTENSION" in proc.stderr or "strip-types" in proc.stderr):
        pytest.skip("this node cannot load TypeScript directly")
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def ops(tmp_path_factory) -> dict:
    return _run_model_ops(tmp_path_factory.mktemp("stream_ops"))


def test_style_changes_to_and_from_stream(ops):
    assert ops["push_to_stream"] == {"id": "P", "version": "1.0.0", "style": "stream", "sample_type": "ci16",
                                     "block_samples": 256, "rate_hz": 1000000}
    assert ops["stream_to_push"] == {"id": "P", "version": "1.0.0", "style": "push", "message": "Ctl"}
    assert ops["stream_to_stream_keeps"] == 64
    assert ops["ops_to_stream_keys"] == ["block_samples", "id", "rate_hz", "sample_type", "style", "version"]


def test_labels_and_generated_message(ops):
    assert ops["label"] == "ci16 ×64 @ 1.92 MHz"
    assert ops["detail"].startswith("stream of ci16 samples at 1.92 MHz, up to 64 per block")
    assert "RxIqBlock" in ops["detail"]
    assert ops["block"] == "RxIqBlock"
    assert ops["messages"] == [] and ops["operations"] == [], "the block message is not part of the model"


def test_a_stream_port_is_handled_like_a_push_port(ops):
    assert ops["sink_handlers"] == [{"id": "iq", "note": "RxIqBlock"}]
    assert ops["radio_handlers"] == []
    assert ops["after_push"] == ops["after_stream"] == [{"port": "iq", "context": "main"}]
    assert ops["after_stream_iface"]["style"] == "stream" and "message" not in ops["after_stream_iface"]


def test_field_checks(ops):
    assert [c["ok"] for c in ops["block_checks"]] == [True, True, True, False, False, False, False, False]
    assert ops["block_checks"][4]["error"] == "1..32767 samples per block"
    assert [c["ok"] for c in ops["rate_checks"]] == [True, True, False, False, False, False]
    assert ops["rate_checks"][1]["value"] == 1920000
    assert ops["rate_checks"][2]["error"] == "the sample rate must be above 0 Hz"


def test_problems_match_the_compiler(ops):
    assert ops["problems_ok"] == [] and ops["problems_push"] == []
    assert ops["problems_clash"] == ["message 'RxIqBlock' already exists: the stream generates it (E-STREAM-01)"]
    assert len(ops["problems_bad"]) == 3
    assert any("longer than 64" in p for p in ops["problems_long"])


def test_only_streams(ops):
    assert ops["only_streams"] is False and ops["only_streams_after"] is True and ops["only_streams_empty"] is False


def test_studio_sources_offer_the_stream_style():
    """The interface editor lists the style and its fields; the canvas names stream links."""
    types_panel = (REPO / "studio" / "src" / "components" / "TypesPanel.tsx").read_text()
    assert '{ value: "stream", label: "stream (sample blocks, one way)"' in types_panel
    for test_id in ("interface-sample-type-", "interface-block-samples-", "interface-rate-", "interface-stream-message-"):
        assert test_id in types_panel, test_id
    assert '"stream"' in (REPO / "studio" / "src" / "types.ts").read_text()
    assert 'stream: "Stream"' in (REPO / "studio" / "src" / "components" / "ConnectionEdge.tsx").read_text()


# ---------------------------------------------------------------- the service


def _model(path: Path) -> dict:
    return json.loads(path.read_text())


def test_validate_a_stream_model_and_report_e_stream_01(studio):
    _, result = studio.post("/api/validate", {"model": _model(STREAM_MODEL)})
    assert result["schema_valid"] is True and result["counts"]["error"] == 0, result["diagnostics"]
    clash = _model(STREAM_MODEL)
    clash["messages"].append({"id": "RxIqBlock", "version": "1.0.0", "fields": [{"id": "x", "type": "u8"}]})
    _, result = studio.post("/api/validate", {"model": clash})
    assert {d["rule_id"] for d in result["diagnostics"] if d["severity"] == "error"} == {"E-STREAM-01"}
    bad = _model(STREAM_MODEL)
    bad["interfaces"][0]["block_samples"] = 0
    _, result = studio.post("/api/validate", {"model": bad})
    assert result["schema_valid"] is False


def test_save_and_generate_a_model_without_hand_written_messages(studio, workdir):
    model = _model(STREAM_ONLY)
    assert model["messages"] == []
    status, result = studio.put("/api/model", {"model": model})
    assert status == 200 and result["saved"] is True and result["counts"]["error"] == 0, result
    assert studio.model() == model
    _, result = studio.post("/api/generate", {"deployment": "one", "backends": ["native"]})
    assert result["ok"] is True, result
    status, tree = studio.request("GET", "/api/tree")
    assert status == 200
    header = next(f["path"] for f in tree["files"] if f["path"].endswith("common/RxIqBlock.h"))
    status, content = studio.request("GET", f"/api/file?path={header}")
    assert status == 200 and "int16_t iq[128];" in json.dumps(content)


def test_transports_name_the_block_message_of_a_stream(studio):
    model = _model(STREAM_MODEL)
    _, result = studio.post("/api/transports", {"model": model, "deployment": "one", "connection": "c_iq"})
    assert result["message"] == {"id": "RxIqBlock", "max_wire_bytes": 1 + 1 + 4 + 4 + 8 + 8 + 2 + 64 * 2 * 2}
    assert result["interface"] == {"id": "RxIq", "style": "stream", "sample_type": "ci16", "block_samples": 64,
                                   "rate_hz": 1920000}
    options = {t["id"]: t for t in result["transports"]}
    assert options["local_queue"]["legal"] is True


# ---------------------------------------------------------------- in a browser

BROWSER_SCRIPT = Path(__file__).with_name("browser_stream.cjs")
STUDIO = REPO / "studio"


def test_stream_style_in_a_browser(tmp_path):
    """browser_stream.cjs on a build of the current studio/src, made into a temporary directory
    (studio/dist, the committed build, is left alone)."""
    node = shutil.which("node")
    vite = STUDIO / "node_modules" / ".bin" / "vite"
    if node is None or not vite.is_file():
        pytest.skip("node and the Studio's npm packages (studio/node_modules) are needed to build the UI")
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True, text=True, check=False)
    if probe.returncode != 0:
        pytest.skip("the Playwright package is not available to node (require('playwright') failed)")
    dist = tmp_path / "dist"
    build = subprocess.run([str(vite), "build", "--outDir", str(dist), "--emptyOutDir", "--logLevel", "warn"],
                           cwd=STUDIO, capture_output=True, text=True, timeout=600, check=False)
    assert build.returncode == 0 and (dist / "index.html").is_file(), build.stdout[-3000:] + build.stderr[-3000:]

    workdir = tmp_path / "waveform"
    workdir.mkdir()
    shutil.copyfile(STREAM_MODEL, workdir / "model.json")
    server = studio_service.make_server(workdir / "model.json", host="127.0.0.1", port=0, dist_dir=dist)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        proc = subprocess.run([node, str(BROWSER_SCRIPT), server.url], capture_output=True, text=True, timeout=600,
                              check=False)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    lines = [line for line in proc.stdout.splitlines() if line.startswith("{")]
    assert lines, f"the browser script printed no result (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
    result = json.loads(lines[-1])
    if result.get("unavailable"):
        pytest.skip(f"browser not available: {result['failure']}")
    assert result["ok"], f"{result.get('failure')}\nsteps passed: {result.get('steps')}\nconsole: {result.get('console_errors')}"
    assert result["console_errors"] == []
    assert len(result["steps"]) == 5

    saved = json.loads((workdir / "model.json").read_text())
    assert saved["messages"] == []
    styles = {i["id"]: (i["style"], i.get("sample_type"), i.get("block_samples")) for i in saved["interfaces"]}
    assert styles == {"RxIq": ("stream", "cf32", 128), "CtlPush": ("stream", "ci16", 256)}
    assert all("message" not in i for i in saved["interfaces"])
