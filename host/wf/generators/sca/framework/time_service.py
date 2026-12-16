"""WINNF-TIME2: time service queries for SCA-side code (TS-3004-aligned).

  gen/sca/framework/include/wf_sca/TimeService.hpp   header-only queries over wf_time_*
                                                      (every deployment with a Linux process)
  gen/sca/framework/demo/sca_demo_time.inc           the steps of sca_demo (one-process Linux
                                                      deployments)

The README section is `readme_lines`. Hooked into the facade's plan (framework/__init__.py) and
README (readme.py) with marked one-line hooks.
"""
from __future__ import annotations

from wf.generators.sca.framework.code import template

HEADER = "framework/include/wf_sca/TimeService.hpp"
DEMO = "framework/demo/sca_demo_time.inc"

DESCRIPTIONS = {
    "TimeService.hpp": "Time service queries shaped after the WInnForum Time Service PIM (TS-3004-aligned): "
                       "terminal time, TAI and UTC with time stamp and uncertainty, provision, specific times; "
                       "header only, over `wf_time_*`",
    "sca_demo_time.inc": "The steps of `sca_demo` for the time service queries (TAI and UTC with their uncertainty)",
}


def plan(fw, has_code: bool, make) -> list:
    if not has_code:
        return []
    out = [make(HEADER, template("TimeService.hpp.tmpl", fw), "standard:sca")]
    if fw.process is not None and fw.single_process:
        out.append(make(DEMO, template("sca_demo_time.inc.tmpl", fw), f"process:{fw.process_id}"))
    return out


def readme_lines(fw, paths: list[str]) -> list[str]:
    """The README section, when the header is generated."""
    if "gen/sca/" + HEADER not in paths:
        return []
    shared = bool(fw.ir.get("time", {}).get("shared"))
    lines = [
        "## Time service (TS-3004-aligned queries)",
        "",
        "`wf_sca/TimeService.hpp` gives SCA-side code the queries of the WInnForum Time Service Facility "
        "(WINNF-TS-3004) with its types: `TimeValue` (32-bit seconds and nanoseconds), `TimeUncertainty` (ns, with "
        "the Unknown and Beyond codes) and `RateUncertainty` (ppb). It is a header over the runtime's time service "
        "(`wf_time_*`, runtime/README.md \"Time service\"); it does not allocate and may be called from any thread, "
        "also after the freeze point.",
        "",
        "```cpp",
        '#include "wf_sca/TimeService.hpp"',
        "namespace tsf = wf_sca::framework::tsf;",
        "tsf::TimeValue tai, stamp;",
        "tsf::TimeUncertainty uncertainty;",
        "if (tsf::TimeService::getCurrentTAI(tai, stamp, uncertainty) == WF_OK) {",
        "    // tai: TAI since 2000-01-01, stamp: the terminal time it was read at, uncertainty: ns (95 %)",
        "}",
        "```",
        "",
    ]
    rows = [
        ["TerminalTimeAccess", "`getTerminalTime`, `getTerminalTimeRateUncertainty`",
         "`wf_time_now(WF_TB_TERMINAL)`, `wf_time_rate_uncertainty_ppb`"],
        ["SystemTimeAccess", "`getCurrentTAI`, `getCurrentUTC`, `getLastUpdateTAI`, `getLastUpdateUTC`",
         "one terminal read converted with `wf_time_convert`; `wf_time_last_reference`"],
        ["StandardTimeProvision", "`provideTAI`, `provideUTC`",
         "`wf_time_provide`, only when the reference is better than the current estimate"],
        ["SpecificTimeHandling", "`setSpecificTime`, `getSpecificTime` (ids 0..15)", "`WF_TB_SPECIFIC0 + id`"],
        ["ReferencesNotification, SettingsNotification", "not wrapped",
         "`wf_time_subscribe` (callbacks in the providing thread)"],
    ]
    from wf.generators.sca.common import md_table
    lines += md_table(["TS-3004 service interface", "Here", "Runtime"], rows)
    lines += [
        "",
        "Every primitive returns the runtime's `wf_status` (the PIM's are `void`): `WF_UNAVAILABLE` while the time "
        "has no reference, with the outputs set to `UndefinedTime` and `UnknownTimeUncertainty`. Not assessed "
        "against TS-3004; the names and parameter lists follow its PIM.",
        "",
        ("This deployment shares one time table between its processes (`\"time\": {\"shared\": true}`): TAI, UTC "
         "and the specific times read here are those every process of the deployment reads."
         if shared else
         "Each process of this deployment has its own time table; with `\"time\": {\"shared\": true}` in the "
         "deployment the processes on the host share one."),
        "",
        "On the host no standard time source exists. `sca_demo` reads terminal time, then TAI and UTC with their "
        "uncertainty: when TAI has no reference it provides one from the host clock (CLOCK_REALTIME read between "
        "two terminal reads, an assumed 1 ms accuracy, source `WF_TIME_SOURCE_SIMULATED`) and forgets it at the "
        "end. GNSS, PTP and PPS sources and a terminal time shared with the FPGA need hardware.",
        "",
    ]
    return lines


__all__ = ["plan", "readme_lines", "DESCRIPTIONS", "HEADER", "DEMO"]
