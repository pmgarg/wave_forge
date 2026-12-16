"""WINNF-XCVR2 (gap row T12): declared message field ranges in the native backend.

<Message>_range_violation() is generated for every message with a range, the receive shim of every
provides port that carries one checks it and sends an out-of-range message to
on_<port>_out_of_range instead of on_<port>, for C components and for C++ class components. The
fixture's driver sends eight cases in a cycle (both bounds inside, each field just outside, a NaN,
two fields outside at once) and checks the field the checker was told about for each."""
from __future__ import annotations

import json
import shutil
import struct
import subprocess
from pathlib import Path

import pytest
from native_support import (
    GEN_FLAGS,
    compile_jobs,
    generate,
    need_runtime,
    need_tools,
    plan_ir,
    wf,
)
from wf.generators.native.view import field_range_view

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "field_ranges"
MODEL = FIXTURE / "model.json"
USER = FIXTURE / "user"


def _gen(tmp: Path, deployment: str, user_src: Path | None = USER) -> tuple[Path, Path]:
    out, user = tmp / "out", tmp / "user"
    if user_src is not None:
        shutil.copytree(user_src, user)
    generate(MODEL, deployment, out, user)
    return out, user


# ------------------------------------------------------------------ the view of one field
def _view(elem: str, rng: dict | None, kind: str = "scalar") -> dict:
    return field_range_view({"id": "x", "kind": kind, "elem": elem}, rng)


def test_view_of_integer_ranges():
    v = _view("u8", {"min": 1, "max": 9})
    assert v["range_checks"] == ["m->x < 1u", "m->x > 9u"]
    assert (v["range_min"], v["range_max"], v["outside"], v["nan_fix"]) == ("1u", "9u", "0u", None)
    v = _view("i16", {"max": 100})
    assert v["range_checks"] == ["m->x > 100"] and v["range_min"] is None and v["outside"] == "101"
    v = _view("u16", {"max": 500}, kind="array")
    assert v["range_checks"] == ["m->x[i] > 500u"]


def test_view_leaves_out_a_bound_at_the_limit_of_the_type():
    """No always-false comparison (a -Wtype-limits warning, an error with -Werror)."""
    assert _view("u8", {"min": 0, "max": 255})["range_checks"] == []
    assert _view("u32", {"min": 0, "max": 7})["range_checks"] == ["m->x > 7u"]
    v = _view("i8", {"min": -128, "max": 5})
    assert v["range_checks"] == ["m->x > 5"] and v["outside"] == "6"


def test_view_of_float_ranges_rejects_nan():
    v = _view("f32", {"min": 0.0, "max": 2.0})
    assert v["range_checks"] == ["m->x < 0.0f", "m->x > 2.0f", "m->x != m->x"]
    assert v["outside"] == "-1.0f" and v["nan_fix"] == "0.0f"
    v = _view("f64", {"max": 1.5})
    assert v["range_checks"] == ["m->x > 1.5", "m->x != m->x"] and v["nan_fix"] == "1.5"


def test_view_steps_outside_a_large_float_bound():
    """bound - 1.0 rounds back to the bound in f32 above 2**24: the step grows with the bound."""
    v = _view("f32", {"min": 1e9})
    outside = float(v["outside"].rstrip("f"))
    as_f32 = struct.unpack("f", struct.pack("f", outside))[0]
    assert as_f32 < struct.unpack("f", struct.pack("f", 1e9))[0]


@pytest.mark.parametrize("elem, kind", [("bool", "scalar"), ("bool", "array"), ("u8", "bytes")])
def test_view_of_fields_without_a_check(elem, kind):
    assert _view(elem, {"min": 0, "max": 1}, kind=kind)["range_checks"] == []
    assert _view("u8", None)["range_checks"] == []


# ------------------------------------------------------------------ generated code
def test_generated_check_header_and_shim(tmp_path):
    out, _ = _gen(tmp_path, "c")
    common = out / "gen" / "common"
    header = (common / "Cmd.h").read_text()
    assert "const char *Cmd_range_violation(const Cmd *m);" in header
    assert " *   gain: 0.0f .. 2.0f (NaN is outside)" in header
    assert " *   stamp: UINT64_C(1000) .. -" in header and " *   taps[]: - .. 500u" in header
    assert " wide:" not in header, "a range over the whole type needs no check"
    assert "range_violation" not in (common / "Tally.h").read_text(), "no range, no check"
    codec = next(p for p in common.glob("Cmd*.c") if "Cmd_range_violation(const Cmd *m)" in p.read_text()).read_text()
    assert "if (m->gain < 0.0f || m->gain > 2.0f || m->gain != m->gain) {" in codec
    check = codec[codec.index("const char *Cmd_range_violation(const Cmd *m)"):]
    assert "m->wide" not in check[:check.index("\n}\n")]

    checker = (out / "gen" / "components" / "Checker" / "Checker_gen.c").read_text()
    shim = checker[checker.index("void Checker_handle_in("):]
    shim = shim[:shim.index("\n}\n")]
    # the stop gate first, then the range check, then the user hook
    assert shim.index("gate_enter") < shim.index("Cmd_range_violation") < shim.index("Checker_on_in(self")
    assert "Checker_on_in_out_of_range(self, (const Cmd *)msg, field);" in shim
    assert "uint64_t Checker_out_of_range_messages(const Checker *self)" in checker
    assert "void Checker_on_in_out_of_range(Checker *self, const Cmd *msg, const char *field);" in \
        (out / "gen" / "components" / "Checker" / "Checker.h").read_text()

    driver_dir = out / "gen" / "components" / "Driver"
    assert not any("out_of_range" in p.read_text() for p in driver_dir.iterdir() if p.is_file()), \
        "Driver only sends Cmd and receives the unranged Tally: no hook"

    tests = (out / "gen" / "tests" / "Checker" / "test_Checker_gen.c").read_text()
    assert '"range_Cmd"' in tests and '"out_of_range"' in tests
    assert '"out_of_range"' not in (out / "gen" / "tests" / "Driver" / "test_Driver_gen.c").read_text()


def test_cpp_class_glue_routes_the_hook(tmp_path):
    out, _ = _gen(tmp_path, "cpp")
    hpp = (out / "gen" / "components" / "Checker" / "Checker.hpp").read_text()
    assert "o->on_in_out_of_range(*msg, field);" in hpp


@pytest.mark.parametrize("deployment", ["c", "cpp"])
def test_fresh_templates_declare_the_hook_and_compile(tmp_path, deployment):
    """The user templates written for a new user directory have the out-of-range hook and,
    like every generated file, pass a strict syntax check."""
    need_tools("gcc", "g++")
    out, user = _gen(tmp_path, deployment, user_src=None)
    impl = "linux_cpp" if deployment == "cpp" else "linux_c"
    template = (user / "Checker" / f"Checker_{impl}.{'cpp' if deployment == 'cpp' else 'c'}").read_text()
    if deployment == "cpp":
        assert "void on_in_out_of_range(const Cmd &msg, const char *field) noexcept" in template
    else:
        assert "void Checker_on_in_out_of_range(Checker *self, const Cmd *msg, const char *field)" in template
    assert "out_of_range" not in (user / "Driver" / "Driver_linux_c.c").read_text()
    failures = []
    for src, includes in compile_jobs(out, user, plan_ir(MODEL, deployment)):
        inc = [f"-I{d}" for d in dict.fromkeys(includes)]
        if src.suffix == ".cpp":
            cmd = ["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-fsyntax-only", *inc, str(src)]
        else:
            cmd = ["gcc", *GEN_FLAGS, "-fsyntax-only", *inc, str(src)]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            failures.append(f"{src.name}:\n{proc.stderr[-1500:]}")
    assert not failures, "\n".join(failures)


# ------------------------------------------------------------------ build and run
@pytest.mark.parametrize("deployment", ["c", "cpp"])
def test_out_of_range_commands_are_counted_by_field(tmp_path, deployment):
    """64 commands, 8 cases: 16 inside, 48 refused (16 by level: case 2 and case 7, which also has
    trim out, names the first field), 8 each by trim, gain (NaN), stamp and taps."""
    need_runtime()
    out, _ = _gen(tmp_path, deployment)
    proc = wf("build", out, "--strict", "-j", "2")
    assert proc.returncode == 0, proc.stderr[-6000:]
    proc = wf("test", out, "--strict", "--json")
    report = json.loads(proc.stdout)
    assert proc.returncode == 0 and report["verdict"] == "PASS", json.dumps(report)[:6000]
    assert report["heap_violations"] == 0
    tests = report["component_tests"]
    assert tests["failed"] == 0 and tests["passed"] == 2 and tests["heap_violations"] == 0
    summary = report["system"]["run"]["summary"]
    assert summary["dropped"] == 0
    chk, drv = summary["instances"]["chk"]["properties"], summary["instances"]["drv"]["properties"]
    assert drv == {"count": 64, "tallies": 64, "mismatches": 0, "done": True}
    assert chk == {"accepted": 16, "rejected": 48, "bad_level": 16, "bad_trim": 8, "bad_gain": 8,
                   "bad_stamp": 8, "bad_taps": 8}
    for conn in ("c_cmd", "c_tally"):
        assert summary["connections"][conn]["sent"] == summary["connections"][conn]["delivered"] == 64
