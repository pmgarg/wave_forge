"""SCA 4.1-aligned core framework facade and the platform/deployment descriptors (owner D).

A sub-package of the SCA backend. `extend(view, artifacts)` is called once by the backend's
entry module and returns the backend's artifacts plus:

  gen/sca/framework/include/CF/CFFramework.hpp     framework control interfaces (C++ mapping)
  gen/sca/framework/include/wf_sca/Framework.hpp   the static in-process facade over wf_app
  gen/sca/framework/src/Framework.cpp, src/framework_tables.cpp
  gen/sca/framework/demo/sca_demo.cpp              the SCA sequence on the generated waveform
  gen/sca/framework/idl/CF_framework.idl           IDL of the framework control interfaces
  gen/sca/framework/CMakeLists.txt, README.md
  gen/sca/framework/DomainManager.spd.xml, DeviceManager.spd.xml
  gen/sca/framework/ExecutableDevice.spd.xml, ComponentFactory.spd.xml
  gen/sca/<Board>.dpd.xml, <Model>.dmd.xml, <Board>_<deployment>.pdd.xml, <Model>.add.xml

It also appends an `add_subdirectory(framework)` block to the text of gen/sca/CMakeLists.txt.
Everything is a pure function of the IR and of the backend's own artifacts (the SAD is read
for its assembly controller, the IDL files for the names they already declare).
"""
from __future__ import annotations

from dataclasses import replace

from wf.artifacts import Artifact
from wf.generators.sca.common import View
from wf.generators.sca.framework import code, descriptors, idl, readme
from wf.generators.sca.framework import events   # WP-B
from wf.generators.sca.framework import lifecycle   # B1: the life cycle through the adapters
from wf.generators.sca.framework import files   # WP-E
from wf.generators.sca.framework import split   # WP-F: multi-node control plane (sca_split_demo)
from wf.generators.sca.framework import plan as deployment_plan   # WP-D
from wf.generators.sca.framework.model import (COMPONENT_FACTORY_SPD, EXECUTABLE_DEVICE_SPD, FwView,  # noqa: F401
                                               component_factory_id, executable_device_id)

BACKEND = "sca"
PREFIX = "gen/sca/"
DESCRIPTOR_SUFFIXES = (".dpd.xml", ".dmd.xml", ".pdd.xml", ".add.xml")

# Where the structure of the descriptors and the names in the IDL were compared.
REFERENCE = "https://github.com/Geontech/sca-jtnc (commit 9059fc29fb33, xml/dtd/*.4.1.dtd and idl/sca/CF/*.idl)"


def owns(path: str) -> bool:
    """True for the artifacts this sub-package produces (paths as in Artifact.path)."""
    return path.startswith(PREFIX + "framework/") or (
        path.startswith(PREFIX) and "/" not in path[len(PREFIX):] and path.endswith(DESCRIPTOR_SUFFIXES))


def _art(path: str, content: str, origin: str) -> Artifact:
    return Artifact(path=PREFIX + path, content=content, backend=BACKEND, origin=origin)


def plan(view: View, backend_artifacts: list[Artifact]) -> list[Artifact]:
    by_path = {a.path: a.content for a in backend_artifacts}
    dcd_texts = {p[len(PREFIX):]: t for p, t in by_path.items()
                 if p.endswith(".dcd.xml") and "/" not in p[len(PREFIX):]}
    fw = FwView(view, by_path.get(PREFIX + view.sad_name()) if view.has_sad else None, dcd_texts)
    backend_idl = {p: t for p, t in by_path.items() if p.startswith(PREFIX + "idl/") and p.endswith(".idl")}
    model = f"model:{view.model}"
    out = [
        _art(fw.dpd_name, descriptors.dpd(fw), f"board:{view.board}"),
        _art(fw.dmd_name, descriptors.dmd(fw), model),
        _art(fw.pdd_name, descriptors.pdd(fw), f"deployment:{view.deployment}"),
        _art(fw.domain_manager_spd, descriptors.manager_spd(fw, "DomainManager"), "standard:sca"),
        _art(fw.device_manager_spd, descriptors.manager_spd(fw, "DeviceManager"), "standard:sca"),
        _art(EXECUTABLE_DEVICE_SPD, descriptors.manager_spd(fw, "ExecutableDevice"), "standard:sca"),
        _art(COMPONENT_FACTORY_SPD, descriptors.manager_spd(fw, "ComponentFactory"), "standard:sca"),
    ]
    if fw.has_application:
        out.append(_art(fw.add_name, descriptors.add(fw), model))
    idl_text, skipped = idl.framework_idl(fw.tool, REFERENCE, backend_idl)
    out.append(_art("framework/idl/CF_framework.idl", idl_text, "standard:sca"))
    out.append(_art("framework/include/CF/CFFramework.hpp", code.template("CFFramework.hpp.tmpl", fw), "standard:sca"))
    has_code = fw.process is not None
    if has_code:
        out += [
            _art("framework/include/wf_sca/Framework.hpp", code.template("Framework.hpp.tmpl", fw), "standard:sca"),
            _art("framework/src/Framework.cpp", code.template("Framework.cpp.tmpl", fw), "standard:sca"),
            _art("framework/src/framework_tables.cpp", code.tables_cpp(fw), f"deployment:{view.deployment}"),
            _art("framework/CMakeLists.txt", code.cmakelists(fw), model),
            # WP-A: the static application component factories (ComponentFactory, SCA 4.1 3.1.3.1.1.1)
            _art("framework/include/wf_sca/ComponentFactory.hpp", code.template("ComponentFactory.hpp.tmpl", fw),
                 "standard:sca"),
            _art("framework/src/ComponentFactory.cpp", code.template("ComponentFactory.cpp.tmpl", fw), "standard:sca"),
        ]
        if fw.single_process:
            out.append(_art("framework/demo/sca_demo.cpp", code.demo_cpp(fw), f"process:{fw.process_id}"))
            out.append(_art("framework/demo/sca_demo_factories.inc",   # WP-A: the demo's factory steps
                            code.template("sca_demo_factories.inc.tmpl", fw), f"process:{fw.process_id}"))
    if has_code:   # WP-D hook: create() checks, their tables and the deployment plan verifier
        out += [_art(path, text, f"deployment:{view.deployment}") for path, text in deployment_plan.files(fw).items()]
        if fw.single_process:
            out += [_art(path, text, f"process:{fw.process_id}") for path, text in deployment_plan.demo_files(fw).items()]
    if has_code:   # WP-E hook: file services and the domain profile as a read-only file system
        out += files.plan(fw, list(backend_artifacts) + out, f"deployment:{view.deployment}")
    out += events.plan(fw, has_code, lambda path, text, origin: _art(path, text, origin))   # WP-B: events, log
    out += lifecycle.plan(fw, has_code, lambda path, text, origin: _art(path, text, origin))   # B1 hook
    out += split.plan(fw, has_code, lambda path, text, origin: _art(path, text, origin))   # WP-F hook
    from wf.generators.sca.framework import event_conns   # SCA-REST hook: SAD/DCD event-channel connections
    out += event_conns.plan(fw, has_code, by_path, lambda path, text, origin: _art(path, text, origin))
    from wf.generators.sca.framework import platform_deploy   # SCA-REST hook: platform devices, exec params
    out += platform_deploy.plan(fw, has_code, by_path, lambda path, text, origin: _art(path, text, origin))
    from wf.generators.sca.framework import platform_factory   # SCA-REST hook: PlatformComponentFactory (row 28)
    out.append(_art(platform_factory.FACTORY_SPD, descriptors.manager_spd(fw, "PlatformComponentFactory"),
                    "standard:sca"))
    out += platform_factory.plan(fw, has_code, by_path, lambda path, text, origin: _art(path, text, origin))
    from wf.generators.sca.framework import time_service   # WINNF-TIME2 hook: TS-3004-aligned time queries
    out += time_service.plan(fw, has_code, lambda path, text, origin: _art(path, text, origin))
    from wf.generators.sca.framework import runtime_ports   # FIX-SCA S-08 hook: run-time connection steps
    out += runtime_ports.plan(fw, has_code, lambda path, text, origin: _art(path, text, origin))
    from wf.generators.sca.framework import model_tests   # FIX-SCA S-09 hook: the model's declared tests
    out += model_tests.plan(fw, has_code, lambda path, text, origin: _art(path, text, origin))
    from wf.generators.sca.framework import domain_registration   # SCA-FINAL hook (S-06): the DCD's domainmanager
    out += domain_registration.plan(fw, has_code, by_path, lambda path, text, origin: _art(path, text, origin))
    from wf.generators.sca.framework import exec_options   # SCA-LAST hook: STACK_SIZE / PRIORITY (SCA75, SCA226)
    out += exec_options.plan(fw, has_code, by_path, lambda path, text, origin: _art(path, text, origin))
    out.append(_art("framework/README.md", readme.readme(fw, [a.path for a in out], skipped, REFERENCE), model))
    return out


def extend(view: View, artifacts: list[Artifact]) -> list[Artifact]:
    """The backend's artifacts plus this sub-package's, sorted by path."""
    mine = plan(view, artifacts)
    result = []
    hooked = any(a.path == PREFIX + "framework/CMakeLists.txt" for a in mine)
    for art in artifacts:
        if hooked and art.path == PREFIX + "CMakeLists.txt":
            art = replace(art, content=code.hook_cmake(art.content))
        result.append(art)
    return sorted(result + mine, key=lambda a: a.path)


__all__ = ["extend", "plan", "owns", "REFERENCE"]
