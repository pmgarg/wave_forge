"""Every generated C file, and the user code next to it, passes a strict syntax check.

`-fsyntax-only` needs a compiler and wf.h, but no runtime library and nothing to link, so
these tests also cover the deployments that cannot run on this machine (zcu102) and the
ones whose simulator is not available.
"""
from __future__ import annotations

import shutil
import subprocess

import pytest

from native_support import (GEN_FLAGS, REF_MODEL, REF_USER, RELAY_MODEL, RELAY_USER, RUNTIME, SHOW_MODEL, SHOW_USER,
                            compile_jobs, generate, need_tools, plan_ir)

R5_FLAGS = ["-mcpu=cortex-r5", "-mfloat-abi=hard", "-mfpu=vfpv3-d16"]
CASES = [
    # (id, model, deployment, user code or None for fresh templates, C compiler, extra flags)
    ("ref-host_linux-templates", REF_MODEL, "host_linux", None, "gcc", []),
    ("ref-host_split-templates", REF_MODEL, "host_split", None, "gcc", []),
    ("ref-host_full-templates", REF_MODEL, "host_full", None, "gcc", []),
    ("ref-zcu102-templates", REF_MODEL, "zcu102", None, "gcc", []),
    ("ref-host_linux-user", REF_MODEL, "host_linux", REF_USER, "gcc", []),
    ("ref-host_split-user", REF_MODEL, "host_split", REF_USER, "gcc", []),
    ("ref-host_full-user", REF_MODEL, "host_full", REF_USER, "gcc", []),
    ("ref-zcu102-user-aarch64", REF_MODEL, "zcu102", REF_USER, "aarch64-linux-gnu-gcc", []),
    ("ref-zcu102-user-cortex-r5", REF_MODEL, "zcu102", REF_USER, "arm-none-eabi-gcc", R5_FLAGS),
    ("ref-zcu102-templates-cortex-r5", REF_MODEL, "zcu102", None, "arm-none-eabi-gcc", R5_FLAGS),
    ("relay-one-templates", RELAY_MODEL, "one", None, "gcc", []),
    ("relay-split-user", RELAY_MODEL, "split", RELAY_USER, "gcc", []),
    ("relay-cpp-templates", RELAY_MODEL, "cpp", None, "gcc", []),
    ("relay-cpp-user", RELAY_MODEL, "cpp", RELAY_USER, "gcc", []),
    # string, struct and sequence properties, a device component, lowered request/reply and operations
    ("showcase-host_linux-templates", SHOW_MODEL, "host_linux", None, "gcc", []),
    ("showcase-host_linux-user", SHOW_MODEL, "host_linux", SHOW_USER, "gcc", []),
    ("showcase-host_split-user", SHOW_MODEL, "host_split", SHOW_USER, "gcc", []),
    ("showcase-host_split-user-cortex-r5", SHOW_MODEL, "host_split", SHOW_USER, "arm-none-eabi-gcc", R5_FLAGS),
]


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_generated_c_passes_strict_syntax_check(case, tmp_path):
    _, model, deployment, user_src, cc, extra = case
    need_tools(cc)
    out, user = tmp_path / "out", tmp_path / "user"
    if user_src is not None:
        shutil.copytree(user_src, user)
    generate(model, deployment, out, user)
    jobs = compile_jobs(out, user, plan_ir(model, deployment))

    generated = {p for p in (out / "gen").rglob("*") if p.suffix in (".c", ".cpp")
                 and "fpga" not in p.relative_to(out / "gen").parts}
    covered = {src for src, _ in jobs}
    assert generated <= covered, f"sources nobody compiles: {sorted(map(str, generated - covered))}"

    cxx = cc[:-3] + "g++" if cc.endswith("gcc") else None
    failures = []
    for src, includes in jobs:
        assert src.is_file(), f"{src} is expected by the build but was not generated"
        inc = [f"-I{d}" for d in dict.fromkeys(includes)]
        own = (out / "gen") in src.parents
        if src.suffix == ".cpp":
            if cxx is None or shutil.which(cxx) is None:
                continue
            cmd = [cxx, *extra, "-std=c++17", "-Wall", "-Wextra", "-fsyntax-only", *inc, str(src)]
        else:
            # Generated code: warnings are errors. User code: the same warnings, also as errors here,
            # because the reference user code and the templates are ours and must be clean.
            cmd = [cc, *extra, *GEN_FLAGS, "-fsyntax-only", *inc, str(src)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            failures.append(f"{'generated' if own else 'user'} {src.name}:\n{proc.stderr[-1500:]}")
    assert not failures, "\n".join(failures)


def test_generated_headers_are_valid_cpp(tmp_path):
    """The component and message headers are included by C++ user code."""
    need_tools("g++")
    out, user = tmp_path / "out", tmp_path / "user"
    generate(REF_MODEL, "host_linux", out, user)
    for header in sorted((out / "gen" / "common").glob("*.h")) + sorted((out / "gen" / "components").rglob("*.h")):
        if header.name.endswith("_internal.h"):
            continue    # private to the generated C file (uses C11 atomics)
        probe = tmp_path / "probe.cpp"
        probe.write_text(f'#include "{header.name}"\nint main() {{ return 0; }}\n')
        proc = subprocess.run(["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-fsyntax-only",
                               f"-I{RUNTIME / 'include'}", f"-I{out / 'gen' / 'common'}", f"-I{header.parent}",
                               f"-I{user / header.parent.name}", str(probe)], capture_output=True, text=True)
        assert proc.returncode == 0, f"{header.name}:\n{proc.stderr[-1500:]}"
