import csv, sys
from pathlib import Path
from collections import Counter
sys.path.insert(0, str(Path(__file__).parent))
from reqs import R
OUT = Path("/home/user/wave_forge/baseline/WaveForge-v0.2")
FAM = [("MODEL","Model and editor"),("GEN","Generation"),("RUN","Runtime"),("MEM","Memory"),("IPC","Links and transports"),
       ("SCA","SCA"),("BUILD","Build, simulation and deployment"),("PACK","Board packs (new family)"),("SEC","Security"),
       ("AI","Optional agent layer"),("QUAL","Quality")]
def esc(s): return s.replace("|", "\\|")
c = Counter(r[4] for r in R); g = Counter(r[2] for r in R)
head = f"""# 02 — Software Requirements Specification (SRS)

**Version 0.2 | 2026-12-16 | Status: proposed, not approved**

This document states what WaveForge shall do, as numbered requirements with a priority, a release gate and an
acceptance criterion. It keeps the `WF-*` identifiers of v0.1 so the two versions can be read side by side: every
v0.1 requirement is still here and is marked unchanged, amended or deferred with the reason, and the requirements
that v0.2 introduces are marked new. All requirements are proposed normative requirements for the gate shown; none is
a statement that the work is complete.

> **Changes from v0.1**
> - All 78 v0.1 requirements are kept: {c['unchanged']} unchanged, {c['amended']} amended, {c['deferred']} deferred, none withdrawn. {c['new']} requirements are new, giving {len(R)}.
> - Gates are renumbered. v0.1 milestones A to E map to gates 1 to 5; gate 6 holds extension and hardening. The SCA requirements moved from gate D to gate 1.
> - A new family, `WF-PACK`, covers addable boards.
> - Bare metal (`WF-RUN-04`) is deferred to gate 6; the RTOS adapter (`WF-RUN-05`) is raised to mandatory at gate 2.
> - The sandboxed runner, tamper-evident audit and role separation (`WF-SEC-02`, `-05`, `-06`) moved from gate A to gate 6.
> - New requirements cover the component definition / implementation / instance split, several deployments per model, properties, link classes, the loan-based port API, the heap guard, generated tests, SCA interfaces as code, the pack SDK, typed agent tools and the MCP server.

## 1. Purpose, scope and actors

WaveForge shall turn an explicitly modelled waveform architecture into bounded infrastructure code for Linux, an RTOS
and an FPGA on one heterogeneous SoC, with SCA-targeting descriptors and interface code, build files, tests and
evidence. The user's algorithms (scheduler, routing, application, signal processing), the FPGA datapath, board
bring-up and any conformance assessment remain separate work. The generated run time contains no AI.

Target contexts in v0.2: Linux, an RTOS (FreeRTOS first, Zephyr next) and FPGA programmable logic. Bare metal is
reserved. The first SoC family is Zynq UltraScale+. A host board pack runs all three domains as processes on the
development machine.

Actors: architect, component developer, platform integrator (owns board packs), independent verifier,
administrator / security approver and the continuous-integration service.

Priority: P0 mandatory for the gate shown, P1 mandatory at a later gate, P2 optional capability whose controls are
mandatory when it is enabled.

| Gate | Scope | v0.1 milestone |
|---|---|---|
| 0 | Foundations: schemas, contracts, SCA mapping, board choice | Stage 0 |
| 1 | SCA on Linux: model, compiler, generator, runtime, memory checks, SCA descriptors and interface code, tests, guide | A (and part of D) |
| 2 | Linux to RTOS, board packs and pack SDK, emulation tier, editor | B |
| 3 | FPGA interfaces | C |
| 4 | Assessment readiness: external Core Framework, official trace | D |
| 5 | Optional agent layer | E |
| 6 | Extension: IRSA, bare metal, product hardening | F |

Change status: **unchanged** means the requirement's meaning and mapped gate are as in v0.1 (the text is restated,
not copied); **amended** means its text, priority or gate changed; **deferred** means it is kept but postponed
and lies outside the v0.2 working model; **new** means v0.2 introduced it. Verification references are in
`verification/rtm.csv`.

Requirements by gate: {", ".join(f"gate {k}: {g[k]}" for k in sorted(g))}.

## 2. Functional and quality requirements
"""
body = []
for fam, title in FAM:
    rows = [r for r in R if r[0].split("-")[1] == fam]
    body.append(f"\n### 2.{[f for f,_ in FAM].index(fam)+1} {title}\n")
    body.append("| ID | Gate | Priority | Change | Requirement | Acceptance criterion |\n|---|---|---|---|---|---|")
    for (rid, t, gate, pr, ch, why, text, acc, vg, meth, art) in rows:
        change = ch if not why else f"{ch}: {why}"
        body.append(f"| `{rid}` | {gate} | {pr} | {esc(change)} | {esc(text)} | {esc(acc)} |")
tail = """

## 3. Operating constraints and service-level targets

Proposed, to be approved at gate 1. The numbers are engineering targets, not measured results.

- **Model size.** The editor handles 100 instances and 300 connections interactively. Command-line validation of
  1,000 instances and 3,000 connections takes at most 5 s (p95 of 20 runs on a documented reference host, vendor
  builds excluded).
- **Reference waveform.** Three components, two message types of at most 264 and 266 wire bytes, queue depths from
  the model, 2,000 PDUs per run by default. A run passes only with every PDU returned intact and in order, no
  unexpected drop and zero heap violations in strict contexts.
- **Timing.** No latency figure is claimed for any target. Deadlines, rates and budgets come from the model and the
  board pack; host simulation proves function only. A real-time claim needs measured evidence on the named target.
- **Fault injection** exercises pool exhaustion, a full queue under each overflow policy, a restarted or stale peer,
  a message type mismatch, a malformed payload and a timeout.

## 4. Non-goals

- No synthesis of user algorithms, modem implementations or RF performance.
- No timing-closed FPGA datapath: the tool generates the interface shell, and timing closure and clock-domain
  sign-off stay with the FPGA engineer.
- No statement of SCA compliance or certification. The output is SCA-targeting until an accredited laboratory
  assesses a declared scope.
- No whole-process heap claim on Linux: the claim covers generated code, the runtime and checked user contexts.
- No universal hardware support: a board is supported at the qualification level its pack has earned.
- No agent access to hardware or to a shell.

## 5. Acceptance governance

The requirements baseline is fixed for a release candidate. A waiver records the requirement, scope, rationale,
risk, owner, expiry and an independent approver. User-code preservation, truthful claims and the security controls
of an enabled optional feature cannot be waived. A P2 feature may be left out with a documented scope; if it is
enabled, all its controls are mandatory. A release needs artefact digests, the platform and toolchain tuple, the
trace status and an independent review.

At the time of writing none of these requirements has acceptance evidence recorded in this package: every row of
`verification/rtm.csv` is `NOT_RUN`. The delivery status is in `docs/status.md` at the repository root.
"""
(OUT/"02-SRS.md").write_text(head + "\n".join(body) + tail)
(OUT/"verification").mkdir(exist_ok=True)
with (OUT/"verification"/"rtm.csv").open("w", newline="") as f:
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["requirement_id","title","priority","gate","change_status","verification_group","verification_method","acceptance","verifying_artefact","status","evidence_ref"])
    for (rid, t, gate, pr, ch, why, text, acc, vg, meth, art) in R:
        w.writerow([rid, t, pr, gate, ch, vg, meth, acc, art, "NOT_RUN", ""])
print("wrote", len(R), dict(c), dict(g), sorted({r[8] for r in R}))
