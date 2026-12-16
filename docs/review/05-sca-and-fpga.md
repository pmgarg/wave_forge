# Review 05: SCA output and FPGA interface shells

Independent domain review of WaveForge v0.2. Purpose: find errors and gaps. Nothing in the
repository was changed; the only files written are this report and `docs/review/assets/05/`.

## 0. Read this first

**The repository moved under the review.** Other sessions committed at least nine times while I
worked (HEAD went from 6ebadfc to 8ed8dc3). I checked the SCA output at five of those commits:
813b70c, b698521, eaea3ee, 28da5e3 and 8ed8dc3. The SCA generator was reworked twice in that time. Every result below names the commit it was measured at. The final state I checked is
**commit 8ed8dc3**; anything committed after it is unreviewed. The FPGA generator, `hdl/` and the
generated FPGA output are byte-identical from 813b70c to 8ed8dc3 apart from a hash in file
headers, so every FPGA result applies to 8ed8dc3.

One more commit, 6ab57b5, landed while this report was being written. On it I repeated only the
descriptor validation and the IDL comparison: same result (85 of 85 valid, 163 of 166 identical;
`assets/05/sca/logs/recheck_6ab57b5.log`). Its changes to the SCA generator are header comments
and one report line; `hdl/` and the FPGA generator are unchanged. The driver, `sca_demo` and
CORBA runs were not repeated on it.

**The two blockers I found in the SCA output are gone at 8ed8dc3.** Up to and including 28da5e3,
every SCD, SAD and DCD was invalid against the SCA 4.1 DTD text (they were SCA 2.2.2-shaped), and
`examples/sca_showcase` could not be generated at all. At 8ed8dc3 all 85 generated descriptors
validate and the showcase generates. The demo must therefore be run from 8ed8dc3 or later, and
the commit should be pinned (tag it): two of the intermediate commits did not build (section 1.6).

**Counts of open findings at 8ed8dc3**

| Section | Blocker | Major | Minor | Note |
|---|---|---|---|---|
| SCA | 0 | 3 | 8 | 5 |
| FPGA | 0 | 3 | 6 | 4 |

Found during the review and verified fixed at 8ed8dc3 (not in the counts): 2 blockers, 2 majors,
2 minors (section 1.6).

**Reference material obtained (one attempt, as instructed)**

| What | From | Version | Licence / status as stated in the files | Used for |
|---|---|---|---|---|
| 9 DTD files `*.4.1.dtd` (SPD, SCD, PRF, SAD, DCD, DMD, DPD, PDD, ADD) and 56 IDL files `idl/sca/CF/*.idl` | `https://raw.githubusercontent.com/Geontech/sca-jtnc/9059fc29fb333d81d2e39a83995ff13c7460b431/` (GitHub repository Geontech/sca-jtnc, that commit) | File headers: "JTNC Standard: Software Communications Architecture, Appendix D-1: PSM DTD" / "Appendix C: Core Framework IDL", "Version: 4.1, 20 August 2015" | File headers: "UNLIMITED RIGHTS", "Distribution Statement A - Approved for public release; distribution is unlimited (27 August 2015)". The repository's COPYRIGHT file names Geon Technologies (2019) and says portions are US Government / REDHAWK (LGPL) | DTD validation, IDL signature comparison, coverage checklist |
| 5 DTD files of REDHAWK (SCA 2.2.2-derived) | `raw.githubusercontent.com/RedhawkSDR/core-framework` (master) | REDHAWK 2.x, derived from SCA 2.2.2 | LGPLv3 or later | Only to tell 2.2.2 forms from 4.1 forms |

Limits of this material, stated plainly:

- It is a **third-party copy**, not the official distribution. The official PDFs and archives on
  the JTNC / media.defense.gov sites were not reachable (proxy answered 403). I could not compare
  the copy with the official files.
- 37 of the 56 IDL files carry the JTNC Appendix C header. The copy also contains composite
  interfaces (`CF::ResourceComponent`, `CF::DeviceComponent`, ...) whose presence in the official
  appendix I cannot confirm.
- `softpkg.4.1.dtd` of the copy contains four lines of PDF page header that make it unparsable.
  I removed exactly those four lines in a scratch copy
  (`assets/05/sca/tools/clean_dtd.py`); nothing else was altered.
- I did **not** obtain: the main SCA 4.1 specification text, Appendix B (AEP), Appendix E
  (transfer mechanisms and PSMs), Appendix F (units of functionality and profiles) and the
  requirements list. Everything I say about those rests on my own knowledge and is marked so.
- None of the downloaded files is in the repository. They are in my scratch area
  `/tmp/claude-0/s/343991668916/scratchpad/review5/ref/` (a scratch directory: it can disappear;
  the URL above reproduces them). sha256 prefixes of the DTDs as fetched: applicationdeployment
  d2fb4551, deviceconfiguration 1af82247, devicepkg a89171f4, domainmanagerconfiguration 2523b084,
  platformdeployment 6e522b25, properties dfc13c4b, softpkg 9a3460ee, softwareassembly b0c753dd,
  softwarecomponent a84436dd.

My own memory was wrong in three places and the copy corrected it: the DMD does carry the
unit-of-functionality attributes in 4.1; `longlong` / `ulonglong` are not PRF simple types in the
4.1 DTD; `CF::PortAccessor::InvalidPort` carries `invalidConnections`. Treat my "from memory"
statements with that in mind.

---

# Part 1: SCA

## 1.1 What was verified, and against what

| Check | Against | Commit | Result | Evidence (`docs/review/assets/05/`) |
|---|---|---|---|---|
| DTD validation of every generated descriptor: reference model x 3 deployments, `sca_showcase` x 2 | obtained 4.1 DTD copy, `xmllint --dtdvalid` | 8ed8dc3 | **85 valid, 0 invalid** (SPD 25, SCD 15, PRF 15, SAD 5, DCD 5, DMD 5, DPD 5, PDD 5, ADD 5) | `sca/logs/dtd41_validation_8ed8dc3.log`, `sca/logs/recheck_8ed8dc3.log` |
| Same, plus my all-types model (every scalar type, 64-bit) | same | 8ed8dc3 | 11 of 11 valid, but see S-02 | `sca/logs/alltypes_prf_u64_excerpt_8ed8dc3.xml` |
| Same, earlier commits | same | b698521, eaea3ee, 28da5e3 | 36 valid, **15 invalid** of 51 (SCD 0/9, SAD 0/3, DCD 0/3) | `sca/logs/dtd41_validation_28da5e3.log` |
| IDL compiles | omniidl 4.3.2 | 8ed8dc3 | 8 of 8 files of the reference model and 9 of 9 of the showcase compile; 2 warnings (`CF::FileSystem` forward-declared, never defined) | `sca/logs/recheck_8ed8dc3.log` |
| CF IDL signatures, declaration by declaration | obtained Appendix C copy (247 declarations) | 8ed8dc3 | 166 generated; **163 identical, 3 differ**, 81 of the copy not generated | `sca/logs/idl_compare_8ed8dc3.txt` |
| C++ adapters build; my driver calls every operation of the three reference components in a running assembly, including invalid sequences | my expectations of SCA behaviour (own knowledge) | 8ed8dc3 | 112 checks, 111 as expected, 1 differs in the better direction; 2000 of 2000 PDUs | `sca/driver/driver2.cpp`, `sca/logs/driver_normal_8ed8dc3.log` |
| Same driver, control calls while traffic runs; ThreadSanitizer | own knowledge | 8ed8dc3 | stop findings (S-01); 6 TSan reports | `sca/logs/driver_race_8ed8dc3.log`, `driver_race_tsan_8ed8dc3.log` |
| Generated `sca_demo` (framework facade) | its own expectations | 8ed8dc3 | 22 steps OK, `heap_violations` 0 | `sca/logs/sca_demo_8ed8dc3.log` |
| Generated CORBA server and client (`gen/sca_corba`, omniORB 4.3.2), scenarios full, per-component, negative | the generated client's own expectations, not mine | 8ed8dc3 | 3 of 3 `RESULT ok`, server exit 0 | `sca/logs/corba_client_*_8ed8dc3.log` |

Not verified: anything against the official files; any behaviour against a real core framework;
interoperability of the CORBA server with another ORB; string, struct and sequence properties
through a driver of my own (they are exercised only by the project's tests and the generated
CORBA client, which I ran but did not write).

## 1.2 Open findings at 8ed8dc3

### Major

**S-01 (major) Component-level `stop()` does not stop the component; a failed `stop()` leaves it unusable; user `on_stop` races with the timer context.**

- Where: `runtime/src/wf_app.c` (`wf_app_component_stop`, `state_set` line 132, `comp_do` line 307);
  `gen/sca/src/Resource.cpp:194-203` (`Resource::stop` calls only `wf_app_component_stop`);
  generated `sca_mapping.md` marks `CF::ControllableInterface` as "Supported".
- Evidence (`sca/logs/driver_race_8ed8dc3.log`, lines 154-163): with traffic running,
  `app.stop()` returns `STOP_ERROR` and `started()` reads 0; `mac.stop()` returns OK but
  `mac.slots` goes 554 to 740 in the next 100 ms (the MAC timer still fires) and `app.pdus_ok`
  goes 344 to 1092 in 200 ms (traffic continues). After the run `app.stop()` still returns
  `STOP_ERROR` and a later `start()` returns `START_ERROR`. ThreadSanitizer
  (`driver_race_tsan_8ed8dc3.log`): `AppSource_on_stop` (`AppSource_linux_c.c:69`, control thread)
  against the timer context writing the same state. This race needs only one control thread.
- What is correct (own knowledge of SCA 4.1 ControllableInterface): `stop` puts the component in
  a state where it does no processing; `started` reflects it; a failed `stop` raises `StopError`
  and leaves the component in its previous, usable state.
- Why the demo does not show it: application-level stop (`framework::Application::stop`,
  `sca_demo` step 15, and the CORBA server) deactivates timers and contexts first, then stops the
  components. Only the per-component operation is affected. The CORBA server works around it
  differently: the first `stop` on any component stops the timers and contexts of the whole
  process (`gen/sca_corba/README.md`), which is also not per-component behaviour.
- Fix: in `wf_app_component_stop`, quiesce the execution contexts and timers that belong to the
  instance before calling `on_stop` (or run `on_stop` on the owning context); on failure restore
  the previous state. Until then mark the row "Partial" in `sca_mapping.md` and say that
  per-component stop is a state change only.

**S-02 (major) A 64-bit property is declared as a 32-bit PRF type and its value is written unchecked.**

- Where: `host/wf/generators/sca/common.py` (`PRF_SIMPLE_TYPES`: `u64` to `ulong`, `i64` to `long`);
  `host/wf/generators/sca/descriptors.py:115-121` (`_simple` writes the value).
- Evidence (my all-types model, `assets/05/fpga/model2/model.json`, generated at 8ed8dc3 with
  0 errors, 0 warnings; excerpt in `sca/logs/alltypes_prf_u64_excerpt_8ed8dc3.xml`):
  `<simple id="w_u64" type="ulong" ...><value>81985529216486895</value>` and
  `<simple id="w_i64" type="long" ...><value>-1234567890123456789</value>`. The file is DTD-valid
  (the value is character data) and wrong: neither value is a `ulong` / `long`.
- Second consequence, read from `gen/sca_corba/README.md` and not run: the CORBA servant carries
  a `u64` as `unsigned long long` and "there is no implicit conversion", so a client that follows
  the PRF and sends `unsigned long` is refused with `InvalidConfiguration`.
- Verified against the obtained DTD copy: the 4.1 simple types are boolean, char, double, float,
  short, long, objref, octet, string, ulong, ushort. There is no 64-bit integer. The generator's
  comment says this correctly; the handling of the value is what is missing.
- Fix: make `wf validate` report an error (or at least a warning) when a `u64` / `i64` default,
  range bound or instance value does not fit the PRF type; or carry such a property as two
  `ulong` members of a struct, or as `string`, and say so. Make the CORBA any type follow the
  type the PRF declares.

**S-03 (major) The descriptors describe a deployment that no core framework could perform, and for an FPGA device they list interfaces that nothing implements.**

Three related gaps, all at 8ed8dc3:

1. No executable device anywhere. No DCD contains an executable device (GPP) for a CPU domain,
   and a CPU domain that hosts only application components gets no DCD at all: for `zcu102` the
   SAD places `app` in host collocation `zcu102_apu`, and the only DCD is `zcu102_rpu.dcd.xml`.
   An application factory has nothing to deploy `app` on.
2. One executable for every component. Every SPD of a process names the same file
   (`<code type="Executable"><localfile name="wf_apu_main"/><entrypoint>wf_main</entrypoint>`).
   This is now stated honestly in each SPD and in `gen/sca/README.md` ("static single-image launch
   model"), which is the right thing to do. It remains a design that an SCA reader will question:
   the SCA way to express "already linked, created on request" is a component factory
   (`componentfactoryref` in the SAD, `CF::ComponentFactory::createComponent`), which is absent.
3. FPGA device without a software object. In `zcu102`, `zcu102_rpu.dcd.xml` instantiates device
   `phy` with `processcollocation="rpu_main"`, and `PhyLoopback.scd.xml` lists nine CF interfaces
   for it. `gen/components/` and `gen/sca/components/` of that deployment contain only AppSource
   and MacScheduler: there is no object in `wf_rpu_main` that implements `PropertySet`,
   `LifeCycle` or `CapacityManagement` for `phy`, and no code that maps `configure` / `query` to
   the generated AXI4-Lite register header. `platform.md` says "whether configure and query reach
   the FPGA registers is decided there" (in the other backends); they do not decide it.

- What is correct (own knowledge): an SCA device in a DCD is a software component (the proxy)
  that realises the interfaces its SCD lists; application components are deployed on an
  executable device listed in a DCD of the node.
- Fix: (a) generate a DCD for every CPU domain with one static executable device entry;
  (b) generate one static component factory per process and reference it from the SAD;
  (c) generate a CPU-side proxy component for an FPGA-domain device whose property operations
  use `<component>_regs.h`, or reduce the SCD of such a device to what exists and say so.

### Minor

**S-04 (minor) Statements in generated and repository documents that are wrong or stronger than the evidence.**

| Where | Statement | What is correct |
|---|---|---|
| `gen/sca/sca_mapping.md`, coverage table | `CF::ControllableInterface` "Supported" | Partial: see S-01 |
| same | "`CF::ResourceComponent` per component: Supported, `idl/<Model>.components.idl`" | The component interface inherits the six base interfaces one by one, not `CF::ResourceComponent`, and the SCD does not list it. A reference to the component cannot be narrowed to `CF::ResourceComponent`. Either inherit it or drop the row. Whether that composite is in the official Appendix C is unverified |
| same, Concepts | "CPU domain of a board: a node: `hostcollocation` in the SAD" | `hostcollocation` only says that its members must be on one host. It does not name a node (own knowledge). Device assignment and the PDD / ADD do that |
| `docs/status.md:33-36` | "The four descriptors new in SCA 4.1 (platform deployment, application deployment, domain manager configuration, device package) are not generated" | They are generated since b698521. DMD and DPD are not new in 4.1: both exist in 2.2.2 (confirmed by the 2.2.2-derived DTD set). New in 4.1 are PDD and ADD |
| `docs/status.md:33-35` | "not been validated against the official SCA 4.1 DTDs" | Still true, and should stay. Add what is now true: validated against a third-party copy |

**S-05 (minor) `standard.profile` and the unit-of-functionality attributes are echoed, not acted on.**
`oe_profile="lightweight"` is now written consistently in DMD and DCD (it was a contradiction
before, see 1.6). It still changes nothing: every component gets all six base interfaces, no
check depends on it. The DMD says `app_installable="true"`, `app_releasable="true"`,
`channel_extension="true"`, `app_deployment_data="true"` for a facade whose operations are table
look-ups in one process. DMD and DCD say `corba_provider="false"` although `gen/sca_corba` is
generated by default. Fix: derive the attributes from what is generated, or state that they
describe the facade only.

**S-06 (minor) WaveForge-specific values in standard attributes.** `domainmanager/@type="in_process"`
(`descriptors.py:529`), the pseudo allocation property `wf.instance` (`descriptors.py:29, 362, 402`)
used so that `usesdevice` can name one device instance, `usesdevice/@type` = the component name.
All three are DTD-valid and are disclosed in `gen/sca/README.md` items 3 and 8. A core framework
would not know `in_process`, and would treat `wf.instance` as a real capacity. Keep the
disclosure; before integration replace `wf.instance` by a real allocation property of the device.

**S-07 (minor) The adapter library can only be linked from code compiled with `-fno-rtti`.**
`host/wf/generators/sca/code.py:868` builds `wf_sca_adapters` with `-fno-exceptions -fno-rtti` as
PRIVATE options, while `<Component>_Device` is defined inline in a public header. A consumer file
compiled with default flags fails to link: "undefined reference to `typeinfo for wf_sca::Device`"
(`sca/logs/rtti_link_error_8ed8dc3.log`). Fix: make the options INTERFACE / PUBLIC, or give
`Resource` and `Device` an out-of-line key function in a file compiled with RTTI, or document it.

**S-08 (minor) Port and property operations: behaviour that differs from what an SCA user expects** (own knowledge; driver log, lines quoted in `driver_normal_8ed8dc3.log`):

- `disconnectPorts` with an empty sequence on a component also drops the connections for which
  that component is the provides end; they can only be re-made from the uses end.
- `connectUsesPorts` cannot create a connection: it enables a connection the model already has.
  A new connection id, a provides port or an unknown port gives `InvalidPort`. This is documented
  ("the set of connections that can be made is the model's"); say "static PortAccessor" in the
  presentation.
- `query` before `initialize` returns `UNKNOWN_PROPERTIES` (the properties are known; the state is
  wrong), `runTest` before `initialize` returns `TEST_FAILED`, `query` after `releaseObject`
  returns OK with the last value.
- `getProvidesPorts` returns a pointer to a port record, not an object reference (documented).

**S-09 (minor) `runTest` has one test that tests nothing, and the PRF has no `test` element.**
`gen/components/<C>/<C>_gen.c` `op_run_test`: `return (test_id == 0u) ? WF_OK : WF_INVALID;`.
`runTest(0)` returns OK without doing anything; input and output properties are not carried.
`sca_mapping.md` says "Partial", which is fair. Fix: model tests explicitly (id, inputs, results),
write PRF `test` elements, call a user hook.

**S-10 (minor) IDL differences from the Appendix C copy.** At 8ed8dc3
(`sca/logs/idl_compare_8ed8dc3.txt`):

- `CF::DeviceComponent` is generated without `CF::AggregateDeviceAttributes` in its inheritance.
- `CF::OctetSequence` and `CF::ULongSeq` are written as direct sequences; the copy defines them
  through `CF::OctetSeq` and `sequence<CF::ULongType>`. Same wire type, different declaration.
- 81 declarations of the copy are not generated (aggregate devices, `StandardEvent`, most
  primitive sequence types, port types, several constants). The per-declaration list is in the
  coverage CSV.
- `CF::FileSystem` is forward-declared in `idl/CF_device.idl` and never defined there (omniidl
  warning); the CORBA backend adds an empty placeholder definition (`WFPlaceholders.idl`).
- Port interfaces: a push operation is `void push(in <Msg> message)`, not `oneway`, and the
  overflow result of the transport (`return_full`) has no representation in the IDL.

**S-11 (minor) Nothing in the default test run would catch a regression of the kind fixed today.**
`tests/sca/test_sca_descriptors.py:492` validates against DTDs only when `WF_SCA_DTD_DIR` is set
and skips otherwise. During this review two commits were broken for SCA users: at b698521 the
generated adapters did not compile (`Resource.hpp` included a missing header) and at eaea3ee
`framework/idl/CF_framework.idl` did not compile (`FileSystem` undefined). Fix: before the demo
run `sca/tools/recheck.sh` (or the project's test with the DTD directory set) on the pinned
commit; add an omniidl compile and a DTD validation to CI where the tools exist.

### Notes

**S-12 (note) Thread safety.** The adapters do no locking; README and header say to call them
from one thread. With two caller threads ThreadSanitizer reports races on `last_status_`
(`Resource.cpp:211, 239`) and on the component state (`wf_app.c:132` against
`Resource::started`). Consistent with the documentation; the CORBA server serialises calls with
one lock. The one race that needs no second caller is in S-01.

**S-13 (note) Identifier.** `CF::ComponentIdentifier::identifier` is the model instance id
(`app`, `mac`, `phy`) and equals the `componentinstantiation` id. In SCA the identifier of a
deployed component must be unique in the domain (own knowledge: it is formed from the
instantiation id and the application instance). Two instances of the same waveform cannot be told
apart. Acceptable for a static single-application image; say so.

**S-14 (note) CORBA backend (`gen/sca_corba`).** Builds without warnings and its client passes.
Its README is candid about the limits (no core framework over CORBA, no port object references,
no data plane, one ORB, plain IIOP, transient references, heap use outside the zero-heap claim).
Two things are WaveForge-specific and labelled so: the `components` attribute of
`WFRemote::WaveformApplication` and the `wf.*` process properties. I did not write an independent
client and did not test against another ORB.

**S-15 (note) Things only the official text can settle.** (a) The DOCTYPE public identifiers
(`-//JTRS//DTD SCA V4.1 SCD//EN`) and file names. (b) The allowed values of SCD `componenttype`:
the generator writes `resource`, `device`, `service` (the 2.2.2 vocabulary); the 4.1 IDL copy has
`CF::ComponentEnumType` with `APPLICATION_COMPONENT`, `MANAGEABLE_APPLICATION_COMPONENT`,
`DEVICE_COMPONENT`, ... and the 4.1 text may expect those names. The DTD says only `#PCDATA`.
(c) Whether the composite interfaces of the copy are official. All three are listed as uncertain
in `gen/sca/README.md`, which is correct.

**S-16 (note) `traceability.csv`.** The `official_tag` column is empty on purpose and every row
says `UNDETERMINED` / `NOT_RUN`. That is honest. It is a starter, not a traceability matrix.

## 1.3 Descriptors, element by element: 2.2.2 form against 4.1 form

The 4.1 column is verified against the obtained DTD copy and is what 8ed8dc3 writes. The 2.2.2
column is verified against the 2.2.2-derived REDHAWK DTDs where marked (R) and is otherwise from
my own knowledge. Rows marked (W) are forms WaveForge itself wrote up to 28da5e3.

| Descriptor | SCA 2.2.2 form | SCA 4.1 form (written at 8ed8dc3) |
|---|---|---|
| SCD (W)(R) | `<corbaversion>` first child; `provides` / `uses` without `maxconnections` | no `corbaversion`; `maxconnections` REQUIRED on `provides` and `uses`; `porttype` values data, control, responses, test |
| SAD root (W)(R) | `<softwareassembly id= name=>` | attributes `name`, `sca_version` (default "V4.1"), `version`; no `id` |
| SAD `componentinstantiation` (W)(R) | `usagename`, `componentproperties`, `findcomponent` with `namingservice` | content `componentproperties?`, `coreaffinity*`, `deploymentdependencies?`, `componentfactoryref?`; attributes `id`, `processcollocation`, `stringifiedobjectref`. No naming service: components register (push model) |
| SAD connections (W)(R) | `usesidentifier` / `providesidentifier`; ends located with `findby` / `namingservice` | `identifier` inside `usesport` / `providesport`, followed by `componentinstantiationref`, `assemblyinstantiationref`, `devicethatloadedthiscomponentref`, `deviceusedbythiscomponentref` or `domainfinder`. `usesidentifier` / `providesidentifier` remain only under `externalports/port` |
| SAD tail | no reference to deployment preferences | `deploymentprefs` pointing at the ADD |
| DCD root (R) | no unit-of-functionality attributes | `corba_provider`, `log_capable`, `log_producer`, `oe_profile`, `devicemgr_deployment_data`, `platformcomponentfactorydeployment`. The DTD defaults are `corba_provider="true"`, `oe_profile="medium"`, `platformcomponentfactorydeployment="true"`: an omitted attribute claims the capability, so they must be written |
| DCD `domainmanager` (W)(R) | `<domainmanager><namingservice name=/></domainmanager>` | EMPTY element with REQUIRED `name` and `type` |
| DCD placement | `devicepkgfile` exists in both versions; WaveForge did not write it before 8ed8dc3 | `devicepkgfile` pointing at the DPD |
| SPD (R) | `type` is optional free text; `aepcompliance` has two values, without `lw_aep_compliant`; `usesdevice` exists | `type` (sca_compliant / sca_non_compliant, default compliant), `aepcompliance` (aep_compliant / lw_aep_compliant / aep_non_compliant, default compliant): written with the negative values on purpose, which is right; `usesdevice` with `propertyref` |
| PRF | same simple types; REDHAWK adds `longlong` / `ulonglong`, which WaveForge wrote for `u64` / `i64` up to 28da5e3 (in neither SCA DTD) | `kindtype`: allocation, configure, test, execparam, factoryparam. There is no query kind: query-only is `mode="readonly"` with kind `configure`. No 64-bit integer type |
| DMD (R) | no unit-of-functionality attributes, no `deploymentlayout` | `accardinality`, `app_*`, `corba_provider`, `channel_extension`, `event_channel`, `log_producer`, `nested_deployment`, `oe_profile`; `deploymentlayout` pointing at the PDD |
| PDD, ADD | do not exist | generated |

Elements of the DTDs that no generated output uses (full list per element in the CSV): SPD
`stacksize`, `priority`, `dependency`, `runtime`, `humanlanguage`; PRF `test`, `structsequence`,
`enumerations`; SAD `externalports`, `componentfactoryref`, `coreaffinity`,
`assemblyinstantiation`; DCD `deployondevice`, `filesystemnames`, `coreaffinity`; DMD `services`;
PDD `servicelist`.

## 1.4 C++ mapping, reviewed as code (8ed8dc3)

- Lifetime: adapters are constructed from `(wf_app&, identifier)` and hold a pointer into the
  static assembly; `apu_main_ScaAssembly` has static storage. No ownership problems found. Use
  after `releaseObject` is refused for every operation except `query` (S-08).
- Error mapping: status codes instead of exceptions, with `Raising.hpp` wrappers that throw the
  IDL exceptions. `configure` with a mix of valid and read-only ids gives `PARTIAL_CONFIGURATION`
  and applies the valid ones; only invalid ids gives `INVALID_CONFIGURATION`; unknown id in
  `query` gives `UNKNOWN_PROPERTIES` and flags the entry. All as I expect from SCA (own knowledge)
  and all in the driver log.
- State: the adapters keep no life-cycle state; they read the runtime's. The only member written
  is `last_status_`, also from `query`, which is why two reader threads race (S-12).
- Not the CORBA C++ mapping: `const char*` strings, fixed-capacity spans. Documented.

## 1.5 What an SCA assessor (JTEL or equivalent) would need that is absent

Own knowledge of the assessment process; no official checklist was available.

1. A statement of the claimed scope: which component types, which units of functionality and
   which profile, per component. Today the profile is a label (S-05).
2. A requirements traceability matrix against the official requirement identifiers with evidence
   per requirement. `traceability.csv` has the shape and no tags.
3. Validation of every descriptor against the official DTDs and of the IDL against the official
   Appendix C.
4. An operating environment: a core framework (domain manager, device manager, application
   factory as separate deployable components with object references), an AEP-conformant OS, and
   a transfer mechanism described by a platform-specific model. The facade is in-process and
   static; the native transports have no PSM document.
5. AEP evidence for application code: the list of OS calls of each component checked against
   Appendix B. Commit 8ed8dc3 adds an agent rule (A-CODE-10) that calls its own function list
   "indicative"; I did not test it. SPDs correctly say `aep_non_compliant`.
6. Deployability evidence: install, create, start, stop, release, uninstall through the core
   framework interfaces on the target, with a device manager per node and an executable device
   (S-03).
7. Test procedures and results for the base application interfaces on the target, including the
   error cases; behaviour of `stop` (S-01).
8. Port objects: a uses port that can be connected to an object reference it has never seen.
   The static PortAccessor cannot do this.
9. Security-related requirements of the specification and of the platform. Nothing exists.

## 1.6 Found during the review and fixed by other sessions (verified at 8ed8dc3)

| Id | Severity when found | Finding | Found at | State at 8ed8dc3 |
|---|---|---|---|---|
| R-1 | blocker | Every SCD, SAD and DCD invalid against the 4.1 DTD copy: `corbaversion`, missing `maxconnections`, SAD `id`, `usagename`, `findcomponent`, `namingservice`, `findby`, `usesidentifier` / `providesidentifier` in connections, DCD `domainmanager` content | b698521, eaea3ee, 28da5e3 (15 of 51 files invalid each time) | fixed: 85 of 85 valid |
| R-2 | blocker | `examples/sca_showcase` could not be generated: "internal error in a generator backend: KeyError: 'string'" (`descriptors.py:44` at that commit); PRF handled scalars only | b698521, eaea3ee, 28da5e3 | fixed: generates, PRF has string, struct, simplesequence, units, range, allocation with action |
| R-3 | major | Device SCD listed six interfaces while the generated IDL made the device inherit `DeviceAttributes`, `AdministratableInterface`, `CapacityManagement`; a comment said `PortAccessor` "is not listed" directly under the line listing it | 28da5e3 | fixed: SCD lists nine; comment gone |
| R-4 | major | DCD wrote none of the UOF attributes, so the DTD defaults applied (`corba_provider="true"`, `oe_profile="medium"`, `platformcomponentfactorydeployment="true"`) and contradicted the DMD | 28da5e3 | fixed: all six written |
| R-5 | minor | `gen/sca/README.md` said PDD / ADD / DMD "are not generated" and that the DTDs "could not be obtained" while the framework descriptors cited the copy | 28da5e3 | fixed in the generated README; `docs/status.md` still says it (S-04) |
| R-6 | minor | SAD and DCD did not point at the ADD and DPD; DCD named an external device manager package | 28da5e3 | fixed: `deploymentprefs`, `devicepkgfile`, `framework/DeviceManager.spd.xml` |

The earlier 2.2.2-shaped output did validate against the 2.2.2-derived REDHAWK DTDs (33 of 33 at
813b70c, `sca/logs/dtd222_redhawk_validation_813b70c.log`): it was consistent 2.2.2, not 4.1.

## 1.7 For the presenter

Accurate sentences (each is backed by a check in 1.1, at commit 8ed8dc3):

1. "From one JSON model WaveForge generates the nine SCA 4.1 domain profile descriptor types
   (SPD, SCD, PRF, SAD, DCD, DMD, DPD, PDD, ADD); all generated files validate against a
   third-party copy of the SCA 4.1 Appendix D-1 DTDs. They have not been checked against the
   official distribution."
2. "The base application interfaces and the base device interfaces are generated as IDL that
   compiles with omniidl; of 166 generated CF declarations, 163 are identical to that copy of
   Appendix C and the three differences are known."
3. "Each component gets a C++ adapter that implements ComponentIdentifier, LifeCycle,
   ControllableInterface, PropertySet, TestableInterface and PortAccessor over our static C
   runtime, without dynamic memory; a generated program drives install, create, configure,
   start, stop and release through an in-process stand-in for the core framework."
4. "The structure is SCA 4.1-aligned so that an assessment can start from it. It is not
   compliant, conformant or certified, the SPDs say `sca_non_compliant` and `aep_non_compliant`
   on purpose, and there is no core framework product, no standard transfer mechanism on the data
   path and no AEP evidence."
5. "Deployment is static: all components of a process are one executable, the set of
   connections is fixed by the model, and PortAccessor enables or disables those connections."

Claims to avoid:

1. "SCA compliant", "SCA 4.1 conformant", "validated against the SCA DTDs" without "third-party
   copy", or anything that suggests an assessment took place.
2. "A core framework" or "can be deployed by an SCA core framework". The facade is a static
   in-process table; there is no executable device, no component factory, no loading (S-03).
3. "The FPGA block is an SCA device" or "configure reaches the FPGA registers through the SCA
   interface". For the FPGA deployment the device exists in the descriptors only (S-03, point 3).
   Also avoid demonstrating per-component `stop` under traffic (S-01).

## 1.8 What the model cannot yet express, ranked by what an SCA audience will ask for first

State of `model.json` schema and generator at 8ed8dc3. Already expressible and generated:
string, struct and sequence properties; kinds configure, query, allocation, execparam,
factoryparam; request/reply and multi-operation interfaces (lowered to one-way connections in the
runtime, one IDL operation each); component kinds application, device, service.

| Rank | Missing | Why it matters | SCA item |
|---|---|---|---|
| 1 | External ports of the assembly | The application's interface to the rest of the radio; first thing a waveform integrator looks for | SAD `externalports`, `ApplicationManager::getProvidesPorts` |
| 2 | Device kinds (loadable, executable) and a real `usesdevice` relation with capacities | Without an executable device nothing is deployable; FPGA bitstream loading is the natural loadable device | DCD, `LoadableInterface`, `ExecutableInterface`, SPD `usesdevice`, `deployondevice` |
| 3 | Choice of assembly controller and of start order | Today: first application instance in start order | SAD `assemblycontroller` |
| 4 | Tests | `runTest` has nothing to run | PRF `test`, `TestableInterface` |
| 5 | Sequence of structs, enumerations, 64-bit values that survive the PRF | Common in real waveform property sets | PRF `structsequence`, `enumerations`; S-02 |
| 6 | Services with a reference model that uses one; event channels; log | Kind `service` exists and `domainfinder` code exists, but no model I generated exercises them; kind `event` has no mapping at all | DCD services, `domainfinder`, DMD `services`, event channel UOF, log UOF |
| 7 | Domain manager interactions with real effect (install / uninstall, create with device assignments, several application instances) | Static tables today | `DomainManager`, `ApplicationFactory`, `DeploymentAttributes` |
| 8 | Component factory, nested assemblies, core affinity; context priority and stack size written into the SPD | The model has priorities and stack sizes for contexts; the descriptors do not carry them | SAD `componentfactoryref`, `assemblyinstantiation`, `coreaffinity`; SPD `priority`, `stacksize` |

## 1.9 SCA 4.1 coverage checklist

Requested by the coordinator as an exhaustive list. The full list is
`docs/review/assets/05/sca-coverage.csv` (527 rows), generated by
`assets/05/sca/tools/mk_coverage.py` for commit 8ed8dc3. Columns: section; SCA item; where
defined; source of the definition ("from obtained reference" or "from memory"); WaveForge status;
where realised in the repository; what exactly is missing; priority; suggestion.

How it was built, so that its completeness can be judged:

- Appendix C: one row for **every declaration** of the obtained IDL copy (247: interfaces,
  operations, attributes, exceptions, types, constants), status computed by comparing signatures
  with the generated IDL.
- Appendix D-1: one row per descriptor and one row for **every element** of the nine obtained
  DTDs (201), status computed from the elements and attributes actually present in the generated
  outputs of the reference model (three deployments), `sca_showcase` (two) and my all-types model.
- Main specification (components, framework control, framework services, behaviour), Appendix B
  (AEP), Appendix E (transfer mechanisms, PSMs), Appendix F (units of functionality, profiles),
  operating environment, security, naming and registration: 79 rows written by hand, 63 of them
  **from memory** because those documents were not obtained (the other 16 are anchored in
  attributes of the obtained DTDs). This part is as complete as my memory of the
  structure, not as complete as the specification. It contains no requirement identifiers; I
  invented none. It must be redone against the official requirements list.

| Section | Rows | GENERATED | RUNTIME | PARTIAL | MODEL-ONLY | ABSENT | EXTERNAL | NOT APPLICABLE |
|---|---|---|---|---|---|---|---|---|
| 1 Main specification (components, services, behaviour) | 30 | 0 | 9 | 13 | 1 | 6 | 0 | 1 |
| 2 Appendix C, per declaration | 247 | 83 | 37 | 46 | 0 | 81 | 0 | 0 |
| 3 Appendix D-1, per descriptor and element | 201 | 115 | 0 | 1 | 0 | 85 | 0 | 0 |
| 4 Appendix B (AEP) | 6 | 1 | 0 | 1 | 0 | 4 | 0 | 0 |
| 5 Appendix E (PSMs, transfer mechanisms) | 5 | 0 | 1 | 4 | 0 | 0 | 0 | 0 |
| 6 Appendix F (UOFs, profiles) | 26 | 3 | 7 | 9 | 0 | 1 | 1 | 5 |
| 7 OE, security, naming, registration | 12 | 3 | 2 | 4 | 0 | 2 | 1 | 0 |
| Total | 527 | 205 | 56 | 78 | 1 | 179 | 2 | 6 |

Priorities: P1 33 rows, P2 99, P3 395. The P1 rows reduce to these subjects:

1. `ControllableInterface` at component level (S-01): the interface, its two operations and its
   attribute, the Controllable unit of functionality, ManageableApplicationComponent.
2. Executable device and deployment (S-03): ExecutableDeviceComponent, `ExecutableInterface`,
   the loadable / executable device unit of functionality.
3. Device component for an FPGA domain without a software object (S-03).
4. External ports: SAD `externalports` / `port`, `ApplicationManager` (1.8 rank 1).
5. BaseComponent interface set fixed instead of selected by profile (S-05).
6. `PropertySet` with 64-bit values (S-02).
7. Rows kept at P1 because the demo depends on them and they work: `LifeCycle`, `PropertySet`,
   `PortAccessor` (static), `ComponentIdentifier`, the Configurable, Connectable and Releasable
   units of functionality.

What "lightweight" implies (from memory of Appendix F): a lightweight operating environment
offers the LwAEP and need not offer file system, log, event or naming services; components
realise only the units of functionality they need. WaveForge matches the first half by absence
(none of those services exists) and does not implement the second half (S-05).

---

# Part 2: FPGA

Generator `host/wf/generators/fpga`, library `hdl/`, generated output `gen/fpga`. Identical at
every commit of the review. Tools: Verilator 5.020, Icarus Verilog 12, Yosys 0.33 with
yosys-smtbmc and z3. **SymbiYosys could not be installed** (no package reachable); the formal runs
use yosys-smtbmc directly with the same engine SymbiYosys would drive
(`assets/05/fpga/formal/run.sh`). Vivado is not available: the TCL was reviewed by reading only.

## 2.1 What held up under test

| Subject | Method | Volume | Result | Evidence (`assets/05/fpga/`) |
|---|---|---|---|---|
| PhyLoopback wrapper (32-bit) and a second model `Dut` with every property type and two stream ports per direction, at stream widths 8, 32, 64, 128 | my constrained-random testbench: AXI4-Lite master with random ordering of AW / W, random back-pressure on B and R, AXI4-Stream sources and sinks with random valid / ready, scoreboard on packets, register model, protocol checks (valid stable, payload stable, one response per request) | 5 designs x seeds 11, 22, 33, 44, 55 x 1.2 million cycles = **30 million cycles**, no reset during the run | 25 of 25 PASS | `tb/tb.cpp`, `tb/gen_harness.py`, `logs/<design>_s<seed>.log` (designs phy, m2w8, m2w32, m2w64, m2w128) |
| Same, with hard resets of 2 to 6 cycles at random times | same | 5 designs x seeds 1011, 1022, 1033, 1044, 1055 x 1.2 million cycles | 25 of 25 PASS | `logs/<design>_s<seed>_resets2to6.log` |
| Does the testbench detect faults? | 8 mutations of the RTL: skid register dropped, valid dropped, write strobes ignored, write to a read-only register accepted, early B response, combinational ready path, unstable read data, wrong FIFO full flag | 8 runs | 8 of 8 detected | `tb/mutations.diff`, `logs/mut_*.log` |
| `wf_sync_fifo` alone | random push / pop, scoreboard, flags, resets | 6 configurations x 3 seeds x 1 million cycles | 18 of 18 PASS | `unit/tb_fifo.cpp`, `unit/unit_fifo.log` |
| `wf_axis_register_slice` alone | widths 8, 16, 32, 64, 128; scoreboard, stability, check that no combinational path crosses it, random resets | 5 widths x 3 seeds x 1 million cycles | 15 of 15 PASS | `unit/tb_slice.cpp`, `unit/unit_slice.log` |
| Register slice, formal | BMC depth 40 and k-induction: no loss, no duplication, order, payload stable while stalled, `s_tready` registered | DATA_W 8 and 32 | PASS; covers reached; a mutant with the skid register bypassed FAILS as it should | `formal/mk.py`, `formal/results.txt` |
| FIFO, formal | BMC 40 and induction: flags exact, no overflow or underflow, data integrity and order, output held while stalled | DEPTH 2, 4, 16 | PASS (one property fails by design, see F-04) | same |
| AXI4-Lite register block of PhyLoopback, formal | BMC 40 and induction: response held until accepted, exactly one B per AW / W pair in either arrival order, one R per AR, WSTRB per byte, SLVERR outside the map, read data per register, writes to read-only registers ignored with OKAY, B at most one cycle after both halves are latched | one design | PASS | `formal/mk_regs.py`, `formal/results.txt` |
| Register map consistency | read and write probe of the whole 4 KiB window in simulation, compared with the model, the JSON map, the C header, the SystemVerilog package and the Markdown table | PhyLoopback: 6 mapped, 1018 unmapped words; Dut: 32 mapped, 992 unmapped | 0 mismatches | `regmap/cmp_map.py`, `regmap/probe_*.json` |
| C register header | compiled, every accessor called against a memory-backed `wf_reg_io` | all accessors | 0 failed | `regmap/t.c` |
| Lint | `verilator --lint-only -Wall`; `iverilog -g2012 -Wall` | generated RTL and `hdl/` | clean with both | - |
| Synthesis | Yosys `synth` after rewriting the package import (F-06) | PhyLoopback top | no latches, no multiple drivers; about 2030 cells, 910 flip-flops | `logs/yosys_synth_tail.log` |
| Verilated bridge `wf_pl_sim`, malformed input | my injector writes frames straight into the shared-memory ring: 10-byte and 0-byte frames, wrong type hash, payload length 200, 8, 0 and 0xFFFFFFFF, a sequence gap, an oversized frame | 100 valid frames mixed with 8 bad ones | 100 of 100 valid frames returned intact; bad frames counted (malformed 6, version mismatch 1, seq_gaps 1); process exits 1 with status failed; oversized frame refused by the ring | `bridge/inject.c`, `bridge/inj_*.log` |
| Bridge, back-pressure | reader stalled | 400 frames | 400 of 400 intact; ring full 12 times; no loss | same |

## 2.2 Findings

### Major

**F-01 (major) A one-cycle `rst_n` pulse does not reset the core: data from before the reset is emitted after it.**

- Where: `host/wf/generators/fpga/templates/wrapper.sv.j2:112-115`
  (`core_rst_n_q <= rst_n && !ctrl_soft_reset;`) and `:162` (`.rst_n(core_rst_n_q)`).
  The core's reset is a registered copy of `rst_n`; the wrapper's own logic uses `rst_n`
  directly. A pulse of one clock is seen by the core for one cycle, one cycle late, while the
  slices around it have already left reset.
- Evidence: the campaign of 2.1 repeated with one-cycle resets: **25 of 25 FAIL**, for example
  `logs/phy_s1011_resets1.log`: "m0 packet 5045 differs: got 7 bytes, expected 3" (a stale beat
  joined to the first packet after reset). Seeds 1011 to 1055, all five designs.
- Reachability: a Xilinx `proc_sys_reset` holds reset for many cycles, so a standard block design
  will not hit this. The AXI specifications set no minimum reset length; a hand-written reset or
  a testbench can.
- Fix verified in scratch: `.rst_n(core_rst_n_q && rst_n)`. 5 seeds x 600 000 cycles with 71
  one-cycle resets, 0 errors (`tb/scratch_fix_core_reset.diff`, `logs/fix_phy_*.log`).
  Alternatively state a minimum reset length of two cycles in the generated README and assert it.

**F-02 (major) `CONTROL.SOFT_RESET` during traffic produces spliced and truncated packets that are delivered as valid.**

- Where: same lines. Soft reset clears the core (its FIFO) but not the register slices on either
  side, and the FIFO keeps `s_ready` high while in reset (F-04), so beats in flight are partly
  dropped and partly kept.
- Evidence (`softreset/sr.cpp`, `softreset/softreset.log`, directed test): scenario 1, soft reset
  asserted in the middle of packet A and released before packet B: the output is one 28-byte
  packet made of 20 bytes of A and 8 bytes of B with a valid TLAST. Scenario 2: a 64-byte packet
  is delivered as 44 bytes. `loop_count` reads 1; no protocol error is raised anywhere.
- Not tested: whether the CPU-side transport rejects such a packet by the length field of its
  frame header. At the AXI4-Stream boundary it is a well-formed packet with wrong content.
- The generated README and `regs.md` describe the bit ("a level: assert it, then release it") and
  not the conditions for using it.
- Fix: on soft reset also flush the slices; make the input side drop up to and including the next
  TLAST after release (resynchronise on a packet boundary); or document that traffic must be
  stopped (ENABLE = 0 and the pipeline drained) before SOFT_RESET, and gate it in the wrapper.

**F-03 (major) The Verilated bridge reports `status ok`, exit 0, with frames lost at shutdown, and two of its counters do not measure what their names say.**

- Where: `host/wf/generators/fpga/templates/pl_sim_main.cpp.j2`: drain loop at `:589-600`
  (gives up after 256 quiet cycles or about one second), result line at `:637-640`
  (`"delivered"` is `l.source->packets`, the number handed to the simulated stream source, not
  the number that left the design), `:253` (deadline counting on the receive side only; the
  transmit side reports a constant 0).
- Evidence (`bridge/inj_sigterm_*.log`, `bridge/pl_sim_result_*.txt`): SIGTERM with 32 frames in
  the ring: the bridge reports received 0, status ok. SIGTERM while the reader is stalled: 67
  frames accepted from the CPU, 35 read by the bridge, 33 delivered, 2 undelivered, 32 sent and
  never read by the peer, 1 unsent, **status ok, exit code 0**.
- `wf run` does not compare what one side sent with what the other received, so a run can end
  "ok" with loss between the processes.
- Fix: at shutdown count what is left in each ring and in each queue and report a non-ok status
  (or a distinct "ok, N frames abandoned at stop") when the numbers do not reconcile; rename
  `delivered` or count at the stream handshake; implement or remove the transmit-side
  `deadline_miss`; make `wf run` reconcile sent against received per link.

### Minor

**F-04 (minor) FIFO and slice accept a beat during reset.** `hdl/wf_sync_fifo.sv:45`
(`assign s_ready = !level[ADDR_W];`) and `hdl/wf_axis_register_slice.sv:50`
(`assign s_tready = !skid_valid_q;`) are high while `rst_n` is low. A master that is not reset by
the same signal loses the beat it sends then. The formal property "no beat accepted in reset"
fails, as expected from the code (`formal/results.txt`). Xilinx IP drives `tready` low in reset.
Fix: gate both with a registered "out of reset" flag. This is also half of F-02.

**F-05 (minor) Parameter guards depend on the tool.** `wf_sync_fifo.sv:34` (`$error` for a DEPTH
that is not a power of two) and `wf_axis_register_slice.sv:35`: Verilator rejects DEPTH 3, 12, 1,
0 and DATA_W 12, 4, 0; Icarus silently accepts DEPTH 3 and 12; Yosys only warns for 1 and 0. A
depth of 12 under Icarus gives a FIFO that corrupts data without a message. Fix: add a
synthesizable guard that every tool honours (for example a deliberately illegal construct under
`generate if`), and validate the values in the generator, where they come from.

**F-06 (minor) Yosys cannot read the generated RTL as written.** `module x import pkg::*; (...)`
in the module header is not accepted by Yosys 0.33 (`formal/depkg.py` rewrites it to qualified
names for my runs). No open-source synthesis or formal flow works out of the box. Fix: use
package-qualified names in generated code, or state the tool support in the README.

**F-07 (minor) The Vivado TCL creates a project and no more; for a simulation deployment it is wrong.**
`create_project.tcl.j2:40` writes `set part "{{ d.fpga.get('part', '') }}"`: the `host_full`
deployment yields `set part "verilator"`, and `create_project -part verilator` (`:64`) fails.
For `zcu102` the part `xczu9eg-ffvb1156-2-e` is plausible. The top is the bare RTL wrapper with
every AXI signal as a port, which cannot be placed as device I/O. See 2.3. Fix: do not emit the
TCL for a deployment without a real part; say in the file that it creates a source project for
packaging, not an implementable design.

**F-08 (minor) C register header: usable on one thread and one endianness only.**
`templates/regs.h.j2:98-102`: CONTROL updates are read-modify-write without a lock; 64-bit
accessors share one HI shadow register; values are passed to `wf_reg_io` in host byte order with
no conversion. Correct on a little-endian single-threaded caller, which is the only case tested.
Fix: document the constraints in the header; add a lock hook or say that the caller serialises.

**F-09 (minor) Bridge build hides Verilator warnings.** The simulation build passes `-Wno-fatal`
(`sim_CMakeLists.txt.j2:105`, `sim_Makefile.j2:37`), so a new width or unused-signal warning will not
stop the build although the same sources are lint-clean today. Fix: drop `-Wno-fatal` for the
generated RTL.

### Notes

**F-10 (note)** A 64-bit read-write register is written as two 32-bit writes and is not atomic
for the core; the generated README says so.

**F-11 (note)** Writes to read-only registers return OKAY and are ignored; unmapped addresses
return SLVERR on read and write; the two low address bits are ignored (an unaligned access is
treated as aligned). All consistent between RTL, map and documents; a matter of choice.

**F-12 (note)** In the reference run (`wf run`, 3 s) the bridge reported `deadline_miss` 4 with
2000 of 2000 messages delivered. The deadlines are wall-clock checks inside a simulator; the
number says nothing about hardware timing and should not be shown as if it did.

**F-13 (note)** The FIFO read is asynchronous (`m_data` straight from the memory array), so
Vivado will infer distributed RAM, not block RAM. Fine at the generated depths; a deep FIFO would
need a registered read.

## 2.3 What a real ZCU102 build still needs (by reading; nothing was run in Vivado)

1. A block design with the Zynq UltraScale+ PS, `proc_sys_reset` (which also removes F-01 in
   practice), SmartConnect, and address assignment for the AXI4-Lite slave.
2. A way to instantiate the wrapper in it: IP packaging with `X_INTERFACE_INFO` attributes for
   the AXI4-Lite and AXI4-Stream interfaces. A SystemVerilog top cannot be a module reference in
   IP Integrator; a thin Verilog wrapper or packaged IP is needed.
3. Stream plumbing to the processor: AXI DMA (or AXI4-Stream FIFO) with interrupts. The model
   says `axi_dma`; nothing generates or configures it.
4. Constraints: clock definition and any I/O in an XDC. None is generated.
5. CPU side: the `wf_reg_io` implementation for the target (`/dev/mem`, UIO or bare-metal MMIO),
   the DMA transport of the runtime on Linux and on the RPU, a device-tree fragment, and the
   device proxy of S-03.
6. Out-of-context synthesis settings if the wrapper is to be built alone.
7. Timing closure evidence. The register slices give registered `tready`; nothing has been
   through static timing.

---

# Appendix: files

Supporting files are under `docs/review/assets/05/` and indexed in its `README.md`. Scratch
material that is not in the repository (third-party reference files, build trees, snapshots of
the commits) is under `/tmp/claude-0/s/343991668916/scratchpad/review5/` and is not durable.

Note on the repository history: I made no commit. Commit 8ed8dc3, made by another session,
includes the asset files I had written by then (they were untracked in the working tree when
that session committed).
