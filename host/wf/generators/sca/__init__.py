"""SCA backend: SCA-targeting descriptors, interface code and a traceability starter.

`plan(ir)` is a pure function of the resolved IR. It emits nothing unless the model's
standard is "sca". Output goes under gen/sca/:

  *.spd.xml, *.scd.xml, *.prf.xml   one set per component definition in use
  <Model>.sad.xml                   the application assembly
  <Board>_<domain>.dcd.xml          platform (device and service) components per CPU domain
  idl/                              the SCA base application interfaces and the model's interfaces
  include/, src/, components/       the same interfaces as heap-free C++ and one adapter per
                                    software component onto the runtime's wf_component
  sca_mapping.md, platform.md, traceability.csv, traceability.md, README.md

Nothing here is validated against the official SCA 4.1 DTDs, IDL or requirement list; the
generated README.md says so and lists what is uncertain.
"""
from __future__ import annotations

from wf.artifacts import Artifact
from wf.generators.sca import code, descriptors, reports
from wf.generators.sca.common import View

BACKEND = "sca"


def plan(ir: dict, backends: list[str] | tuple[str, ...] | None = None) -> list[Artifact]:
    """`backends` names the backends of this generate run; it decides the unit-of-functionality
    attribute corba_provider of the DMD and DCDs (true where gen/sca_corba serves the domain).
    None (a direct call) means the sca backend alone."""
    if ir.get("standard", {}).get("name") != "sca":
        return []
    view = View(ir)
    if backends is not None and "sca_corba" in backends:
        from wf.generators.sca_corba import served_domains
        view.corba_domains = set(served_domains(ir))
    view.framework_files = True   # the framework facade (owner D) is hooked in below
    artifacts = descriptors.plan(view) + code.plan(view)
    artifacts += reports.plan(view, artifacts)
    from wf.generators.sca import framework   # owner D: gen/sca/framework/** and DPD/DMD/PDD/ADD
    artifacts = framework.extend(view, artifacts)   # owner D (the one hook; see framework/__init__.py)
    from wf.generators.sca import appendix_c   # SCA-FINAL (S-10): Appendix C declarations of every IDL file above
    artifacts += appendix_c.plan(view, artifacts)
    return sorted(artifacts, key=lambda a: a.path)


__all__ = ["plan"]
