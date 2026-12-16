"""Native backend: C code for every software process of a deployment.

`plan(ir)` is a pure function of the resolved IR. It returns the generated tree described
in docs/contracts.md (sections 4 to 7) plus component test harnesses and the user-owned
starting templates. Same IR in, same bytes out: no timestamps, no host paths.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from wf.artifacts import Artifact
from wf.generators.native import view
from wf.generators.native.view import NativeGenerationError

BACKEND = "native"
TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"

__all__ = ["plan", "NativeGenerationError", "BACKEND"]


@lru_cache(maxsize=1)
def _env() -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=False,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    env.globals["ctypes"] = view.C_TYPES
    return env


def _render(template: str, **context) -> str:
    text = _env().get_template(template).render(**context)
    lines = [line.rstrip() for line in text.split("\n")]
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines) + "\n"


def plan(ir: dict) -> list[Artifact]:
    m = view.build(ir)
    out: list[Artifact] = []

    def gen(path: str, template: str, origin: str, **ctx) -> None:
        out.append(Artifact(path=path, content=_render(template, m=m, **ctx), ownership="generated",
                            backend=BACKEND, origin=origin))

    def user(path: str, template: str, origin: str, **ctx) -> None:
        out.append(Artifact(path=path, content=_render(template, m=m, **ctx), ownership="user",
                            backend=BACKEND, origin=origin))

    # The IR itself: `wf build` and `wf run` read it instead of re-resolving the model.
    out.append(Artifact(path="gen/wf-ir.json", content=json.dumps(ir, indent=2, sort_keys=False) + "\n",
                        backend=BACKEND, origin=f"deployment:{ir['deployment']}"))

    if not m["processes"]:
        return out   # nothing runs in software in this deployment

    # common --------------------------------------------------------------
    for msg in m["messages"]:
        gen(f"gen/common/{msg['name']}.h", "message.h.j2", f"message:{msg['id']}", msg=msg)
        gen(f"gen/common/{msg['name']}_codec.c", "message_codec.c.j2", f"message:{msg['id']}", msg=msg)
    gen("gen/common/wf_model.h", "wf_model.h.j2", f"model:{m['model_id']}")
    gen("gen/common/wf_support.h", "wf_support.h.j2", "backend:native")
    gen("gen/common/wf_support.c", "wf_support.c.j2", "backend:native")
    if m["target_transports"]:
        gen("gen/common/wf_target_transports.h", "target_transports.h.j2", f"board:{m['board']['id']}")
        gen("gen/target_stubs/wf_target_transports.c", "target_transports.c.j2", f"board:{m['board']['id']}")

    # components ----------------------------------------------------------
    state_done: set[str] = set()
    logic_done: set[str] = set()
    test_done: set[str] = set()
    any_tests = any(v["testable"] for v in m["variants"])
    for c in m["variants"]:
        origin = f"component:{c['id']}"
        gen(f"{c['dir']}/{c['id']}.h", "component.h.j2", origin, c=c)
        gen(f"{c['dir']}/{c['id']}_internal.h", "component_internal.h.j2", origin, c=c)
        gen(f"{c['dir']}/{c['id']}_gen.c", "component_gen.c.j2", origin, c=c)
        if c["cpp_class"]:   # PMR hook (REQ-07): C++ class API over the C glue
            gen(f"{c['dir']}/{c['id']}.hpp", "component.hpp.j2", origin, c=c)
        if c["id"] not in state_done:
            state_done.add(c["id"])
            user(f"user/{c['id']}/{c['id']}_state.h", "user_state.h.j2", origin, c=c)
        if c["language"] == "c" and c["id"] not in logic_done:
            # Shared by every C implementation of the component (review 01, F-12); created once.
            logic_done.add(c["id"])
            user(f"user/{c['id']}/{c['id']}_logic.h", "user_logic.h.j2", origin, c=c)
        user(f"user/{c['user_source']}", "user_impl_class.cpp.j2" if c["cpp_class"] else "user_impl.c.j2", origin, c=c)
        if c["testable"]:
            msgs = [m["messages_by_name"][name] for name in c["messages"]]
            gen(f"{c['test_dir']}/{c['id']}_harness.h", "test_harness.h.j2", origin, c=c)
            gen(f"{c['test_dir']}/{c['id']}_harness.c", "test_harness.c.j2", origin, c=c, msgs=msgs)
            gen(f"{c['test_dir']}/test_{c['id']}_gen.c", "test_component_gen.c.j2", origin, c=c, msgs=msgs)
            if c["user_test"] not in test_done:   # one per component and language (PMR hook: .cpp for the class API)
                test_done.add(c["user_test"])
                user(f"user/{c['user_test']}", "user_test.cpp.j2" if c["cpp_class"] else "user_test.c.j2", origin, c=c)
    if any_tests:
        gen("gen/tests/wf_test.h", "wf_test.h.j2", "backend:native")
        gen("gen/tests/wf_test.c", "wf_test.c.j2", "backend:native")

    # processes -----------------------------------------------------------
    for p in m["processes"]:
        origin = f"process:{p['id']}"
        gen(f"{p['dir']}/assembly.h", "assembly.h.j2", origin, p=p)
        gen(f"{p['dir']}/assembly.c", "assembly.c.j2", origin, p=p)
        gen(f"{p['dir']}/wf_main.c", "wf_main.c.j2", origin, p=p)

    gen("gen/CMakeLists.txt", "CMakeLists.txt.j2", f"deployment:{m['deployment']}")
    gen("gen/README.md", "README.md.j2", f"deployment:{m['deployment']}")
    return out
