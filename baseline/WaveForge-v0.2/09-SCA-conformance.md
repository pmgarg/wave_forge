# 09 — SCA 4.1: targeting strategy, generated output and matrix

Version 0.2 · 2026-12-16

**Wording rule.** This document is about SCA-targeting output and the path to an assessment. It is
not a compliance claim. Nothing WaveForge generates is called compliant, conformant or certified.
The file keeps its v0.1 name so the two document sets line up.

**Purpose.** It states which SCA 4.1 material the design rests on, what the SCA backend generates
(domain profile files and SCA interface code), how the runtime realises the lifecycle operations,
how RTOS and FPGA parts are represented, what stays outside WaveForge, and how the matrix in
`verification/sca-matrix.csv` is used on the way to an independent assessment.

> **Changes from v0.1**
> - SCA is now the first target (v0.1 had it behind the native profile). The model carries
>   `standard {name, version, profile}` and SCA concepts: component kind, uses and provides ports
>   typed by interfaces, properties with access mode.
> - A backend exists in the design and is being implemented: SPD, SCD, PRF, SAD and DCD files, IDL
>   for the base application interfaces and the port interfaces, C++ abstract interfaces, and one
>   adapter class per component.
> - The C++ mapping is WaveForge's own, without heap and without exceptions. v0.1 required the
>   exact signatures and exceptions; this is a deliberate, declared deviation (section 3.7).
> - The official IDL and DTDs could not be downloaded, so the generated IDL and descriptors are
>   transcribed from knowledge of the specification and are unchecked against the official files.
> - The matrix keeps all 91 v0.1 rows unchanged and adds three columns with the v0.2 disposition,
>   plus 21 rows for capabilities v0.2 introduced. Every row is still `UNDETERMINED` and `NOT_RUN`.
> - RTOS and FPGA parts are stated to be inside the product boundary and reached through device
>   proxies; they are not claimed as independent SCA components.
> - IRSA is recorded as the second profile over the same model. It is not started.

![Model to SCA mapping](diagrams/06-sca-mapping.svg)

## 1. Normative basis

Unchanged from v0.1: SCA v4.1 (20 August 2015) with its appendices and errata from JTNC [R17], the
WInnForum specifications and the verification plan and procedure [R18], the JTEL application
requirements (24 September 2019) [R19], and the WInnForum requirements allocation and criteria
[R20]. Reference numbers are those of `reference/sources.md`.

What changed is what could be read. From the environment in which v0.2 was written, the hosts
that publish these documents were not reachable.

| Material | State in v0.2 |
|---|---|
| SCA 4.1 main specification | Not obtained. v0.1 reviewed section 4; v0.2 added nothing |
| Appendix C, core framework IDL | Not obtained. `idl/CF_base.idl` is a transcription from knowledge |
| Appendix D, domain profile DTDs | Not obtained. Descriptors carry no `DOCTYPE` and are not validated |
| Appendix B, application environment profiles | Not obtained. No audit of OS calls has been done |
| Appendix F, profiles and units of functionality | Not obtained. The profile name in the model is a label, not a resolved set of units |
| JTEL application requirements list | Not obtained again. The matrix rows are those v0.1 extracted |
| WInnForum verification plan and procedure | Catalogue only, as in v0.1 |

Conformance in SCA 4.1 is relative to a declared scope, and platform-independent, platform-specific
and operating-environment obligations differ. The matrix cannot establish completeness. The
authoritative corpus has to be imported and reconciled before any assessment.

## 2. Product and profile selection

| Item | v0.2 position |
|---|---|
| Product types | Three, kept separate: the WaveForge tool, the generated application (components and assembly), and an external operating environment with a core framework |
| What WaveForge is called | An SCA-targeting generator, until independently assessed |
| Edition | SCA 4.1. Errata not pinned |
| Profile | The model field `standard.profile`. The reference waveform says `lightweight`. The backend writes it into its reports; it does not yet change which files or interfaces are generated |
| Units of functionality | Not resolved. Appendix F has to be imported first |
| Application environment profile | Not selected |
| Transfer mechanism and platform-specific model | Not selected. No CORBA. The transports are WaveForge transports |
| Core framework | Not selected. None is used or emulated |
| `standard.name == "native"` | The SCA backend emits nothing. A native model makes no SCA statement |

A claim would have to name the product type, the edition and errata, the component types, the
profile or units of functionality, the environment profile, the transfer technology, the platform
and toolchain, and the external core framework with its own evidence. If a vendor core framework
is used, its conformance statement is acquired and the integration is verified; the claim is not
inherited.

## 3. Backend architecture

The SCA backend is a pure function of the resolved plan, like every backend: the same model and
board pack give the same bytes. It writes under `gen/sca/`. It reads nothing but the plan.

```
model.json -> resolved plan (IR) -> SCA backend -> gen/sca/
                                                   descriptors      *.spd.xml *.scd.xml *.prf.xml *.sad.xml *.dcd.xml
                                                   interface code   idl/  include/CF/  include/wf_sca/  src/  components/
                                                   reports          README.md sca_mapping.md platform.md traceability.csv
```

### 3.1 Model-to-SCA mapping

| Model | SCA 4.1 | Written to |
|---|---|---|
| Component kind `application`, `device`, `service` | Component type `resource`, `device`, `service` | SCD |
| Component definition and its deployed implementations | Software package with one implementation per deployed implementation; OS, processor and compiler from the board pack domain | SPD |
| Port, `uses` or `provides`, typed by an interface | Uses or provides port with an interface repository id | SCD, IDL |
| Interface, style `push`, one message | Interface with one operation `push(in <Message> msg)` | `idl/<Interface>.idl` |
| Message fields | IDL struct: `octet`, `unsigned short`, `unsigned long`, `unsigned long long`, `short`, `long`, `long long`, `boolean`, `float`, `double`; `bytes` as a bounded octet sequence; `array` as a fixed array | `idl/<Interface>.idl` |
| Property, `readwrite` or `readonly` | Simple property; read-write is configurable, read-only is query-only | PRF |
| Property type `u8`, `u16`, `u32`, `u64`, `i16`, `i32`, `i64`, `bool`, `f32`, `f64` | `octet`, `ushort`, `ulong`, `ulonglong`, `short`, `long`, `longlong`, `boolean`, `float`, `double` | PRF |
| Property type `i8` | `short` with a range of -128 to 127; SCA has no signed 8-bit simple type | PRF |
| Instance and its property overrides | Component placement and instantiation with component properties; `usagename` is the model instance id | SAD |
| Connection | `connectinterface` with uses port and provides port | SAD |
| Start order (devices, services, applications) | Assembly controller: the first application instance in start order | SAD |
| Device and service instances and FPGA proxies on a CPU domain | Device configuration, one per CPU domain that hosts them | DCD |
| Lifecycle hooks `on_initialize`, `on_release` | `LifeCycle::initialize`, `LifeCycle::releaseObject` | Adapter |
| Hooks `on_start`, `on_stop` | `ControllableInterface::start`, `stop`, attribute `started` | Adapter |
| Property configure and query, hook `on_configure` | `PropertySet::configure`, `query` | Adapter |
| Component test operation | `TestableInterface::runTest` | Adapter |
| Port tables | `PortAccessor::connectUsesPorts`, `disconnectPorts`, `getProvidesPorts` | Adapter |
| Instance id | `ComponentIdentifier::identifier` | Adapter |
| Connection class, queue depth, overflow, deadline, transport | No SCA equivalent. Reported in `sca_mapping.md` as a WaveForge transport, not a standard transfer mechanism | Report |

### 3.2 Domain profile files

| File | Content | One per |
|---|---|---|
| `<Component>.spd.xml` | Software package descriptor: identity, implementations, references to the SCD and PRF | Component definition in use |
| `<Component>.scd.xml` | Software component descriptor: component type, supported interfaces, ports | Component definition in use |
| `<Component>.prf.xml` | Properties descriptor: one simple property per model property | Component definition in use |
| `<Model>.sad.xml` | Software assembly descriptor: component files, placements with property overrides, assembly controller, connections | Model |
| `<Board>_<domain>.dcd.xml` | Device configuration descriptor: device and service instances and FPGA proxies of one CPU domain | CPU domain that hosts any |

Rules the backend follows:

- Identifiers are derived (UUID version 5 from model id and element id), so they are stable across runs.
- XML is written with a fixed attribute order. Tests parse every file with external entities disabled.
- The SPD attributes that state compliance are written with their negative values on purpose
  (`sca_non_compliant`, `aep_non_compliant`). Leaving them out would default to the positive value.
- No `DOCTYPE` is written: the official public identifiers are not known here.
- The deployment descriptors SCA 4.x introduced and the domain manager configuration descriptor
  are not generated. v0.1 listed an application deployment descriptor; it is an open item.

### 3.3 SCA interface code

| File | Content |
|---|---|
| `idl/CF_base.idl` | Module `CF`: `ComponentIdentifier`, `LifeCycle`, `ControllableInterface`, `PropertySet`, `TestableInterface`, `PortAccessor`, with their types and exceptions. Transcribed, not the official file |
| `idl/<Interface>.idl` | The message struct and a one-operation interface for each model interface |
| `idl/<Model>.components.idl` | One interface per component that inherits the base interfaces it realises; defines the repository id used in the SCD |
| `include/CF/CF.hpp` | The same base interfaces as C++ pure abstract classes in namespace `CF` |
| `include/wf_sca/Resource.hpp`, `src/Resource.cpp` | The adapter from the `CF` interfaces to the runtime component object |
| `components/<Component>/<Component>_sca.hpp`, `.cpp` | `<Component>_Resource`: a final class that implements all six interfaces for one software component, with its port, connection and property tables |
| `CMakeLists.txt` | Static library `wf_sca_adapters`, built when the runtime target exists |

The C++ classes use no heap and no exceptions, because the product rule is zero dynamic memory.
Operations return `CF::Status`. Property lists are fixed-capacity spans of id, type and value.
Strings are `const char *`. The files compile with `-std=c++17 -fno-exceptions -fno-rtti`.

Software components get an adapter. FPGA components do not: they have no runtime component object.

### 3.4 How the runtime realises the operations

Each generated component exposes a table of operations (`wf_component_ops`) and a property
descriptor table. Two callers can drive it. Only one may drive a component at a time.

| SCA operation | Adapter call | Runtime operation |
|---|---|---|
| `ComponentIdentifier::identifier` | `identifier()` | `wf_component.identifier` |
| `LifeCycle::initialize` | `initialize()` | `wf_component_ops.initialize`, then the user hook `on_initialize` |
| `LifeCycle::releaseObject` | `releaseObject()` | `wf_component_ops.release_object`, after `stop` when running |
| `ControllableInterface::start`, `stop` | `start()`, `stop()` | `wf_component_ops.start`, `stop` |
| `ControllableInterface::started` | `started()` | Lifecycle state is running |
| `PropertySet::configure` | `configure(CF::Properties &)` | `wf_component_ops.configure` per property; unknown, read-only and wrongly typed entries are rejected before any is applied |
| `PropertySet::query` | `query(CF::Properties &)` | `wf_component_ops.query` per property |
| `TestableInterface::runTest` | `runTest(testid, CF::Properties &)` | `wf_component_ops.run_test` |
| `PortAccessor::connectUsesPorts`, `disconnectPorts` | Same names | None. Ids are checked against the static tables and `STATICALLY_CONNECTED` is returned |
| `PortAccessor::getProvidesPorts` | Same name | None. Returns the repository id of each provides port with a null handle |

The application manager (`wf_app`) is the in-house caller. It initialises all components in start
order and rolls back in reverse on failure, starts them the same way, stops and releases in
reverse order, and rejects invalid transitions. It plays the part a core framework's application
plays for lifecycle and control. It does not install, register, name, log or deliver events.

### 3.5 RTOS and FPGA parts

| Part | Representation |
|---|---|
| Component on the RTOS domain | An SPD implementation with the RTOS as its OS and `wf_main` as entry point. It is driven by the application manager inside the RTOS image. No core framework runs there |
| Component on the FPGA domain | Described in the SCD and SPD, and listed in the DCD of the CPU domain that reaches it as a device proxy. Its properties are AXI4-Lite registers; its ports are AXI4-Stream. It has no adapter |
| Connection that crosses domains | A connection in the SAD. The transport underneath (shared-memory ring, AXI stream) is reported in `sca_mapping.md` and `platform.md` |

Both are inside the product boundary. Neither is claimed as an independent SCA component: they
have no object reference a core framework could hold, and what a framework would see is the proxy
on the CPU domain. `platform.md` says this in the generated output.

### 3.6 Outside WaveForge

| Outside | Why |
|---|---|
| Core framework: installation, registration, naming, domain and device management | WaveForge is a generator and a runtime for the application, not an operating environment |
| Log service and event channels | Generated components are not log or event producers in v0.2; `wf_log` is a local bounded log |
| A standardised transfer mechanism | The transports are WaveForge's own |
| Conformance of user code to an application environment profile | User hooks can call anything; the analysers flag allocation and blocking calls but are not an AEP check |
| Component factories | Instances are static; no factory is generated |
| Backward compatibility with SCA 2.2.2 | Excluded, as in v0.1 |

### 3.7 Declared deviations from the v0.1 backend intent

| v0.1 said | v0.2 does | Consequence |
|---|---|---|
| Generate or consume official IDL | Transcribes the base IDL from knowledge | Type names, exception members and signatures must be checked against Appendix C |
| The adapter must preserve exact signatures and exceptions; runtime error enums are not a replacement for SCA exceptions | Returns `CF::Status`, no exceptions | A standard PSM binding would need a second, thin layer that turns statuses into the specified exceptions |
| Validate file lists and references against Appendix D with a pinned local DTD | Checks well-formedness and cross-references; DTD validation is a test that skips until `WF_SCA_DTD_DIR` is set | Descriptors are unvalidated |
| Port rollback and partial-configuration behaviour preserved | Connections are static; configure rejects the whole list on the first bad entry | To be reconciled with the requirement text |
| No automatic claim for native shared memory, socket, AXI or proxy | Same. The boundary is documented in the output | None |

## 4. Key trace categories

The v0.1 families, with the v0.2 disposition of their rows. Tags and groupings are v0.1's; no tag
was added, removed or renumbered. Ranges denote groupings, not a claim that every number between
exists.

| Family | Tags (v0.1 matrix) | v0.2 disposition | Realised by |
|---|---|---|---|
| Identification and registration | SCA6, 426 | Generated interface code | `ComponentIdentifier` adapter |
| | SCA82, 168, 455–456, 541 | External core framework | None in WaveForge |
| Connectability | SCA7–8, 10–14, 519, 547 | Generated interface code, partial | `PortAccessor` adapter over static tables |
| Lifecycle and control | SCA15–18, 32–37, 432–433, 518, 549–550, 574 | Generated interface code | `LifeCycle` and `ControllableInterface` adapter; application manager |
| Properties and testability | SCA19, 21, 23–31, 428–429, 545–546 | Generated interface code | `PropertySet` and `TestableInterface` adapter; PRF |
| Assembly and descriptors | SCA155–156, 169, 427, 430, 463, 494–496, 501–503, 548 | Generated descriptor | SPD, SCD, PRF, SAD, DCD |
| | SCA500 | Undetermined | Deployment descriptor not generated |
| | SCA175–176 | Undetermined | Controller named in the SAD; behaviour toward a framework not realised |
| | SCA520, 551 | Generated interface code | Per-component IDL interface and adapter |
| AEP and PSM | SCA166–167, 173, 457, 471 | Undetermined | No environment profile or PSM selected; signal handling to reconcile |
| | SCA506 | Not applicable, rationale to review | No CORBA |
| Logging and events | SCA420–425, 444 | Not applicable, rationale to review | No log or event producer generated |
| Factory | SCA386–389, 413–415, 521–522, 540 | Not applicable, rationale to review | No factory generated |
| Operating environment | SCA1, 3, 451–453 | External core framework | None in WaveForge |

Disposition counts over the 91 v0.1 rows: generated interface code 43, generated descriptor 13,
not applicable 17, external core framework 10, undetermined 8. Over the 21 added rows: generated
descriptor 7, generated interface code 5, runtime 4, undetermined 3, user 1, external core
framework 1.

A disposition says where the capability would be realised. It is not a result. "Not applicable"
in the disposition column is a proposed rationale; the `applicability` column stays
`UNDETERMINED` until a reviewer signs the rationale against the official text.

## 5. Matrix process and gates

There are two artefacts.

**`verification/sca-matrix.csv`** is the project matrix, keyed by official tag. Its first twelve
columns and its 91 rows are those of v0.1, byte for byte, so the two files diff cleanly. v0.2
appends three columns and 21 rows.

| Column | Meaning |
|---|---|
| `tag` … `evidence` | As in v0.1 |
| `v02_disposition` | One of: generated descriptor, generated interface code, runtime, user, external core framework, not applicable, undetermined |
| `v02_realised_by` | The generated file, adapter operation or runtime function |
| `v02_note` | Limits, and what must be reconciled with the requirement text |

Added rows have ids `WFX-SCA-01` to `WFX-SCA-21` and the source "WaveForge v0.2 design (not an
official tag)". They are not SCA requirements.

**`gen/sca/traceability.csv`** is generated per model and deployment, keyed by capability family
and component, with columns `family, capability, sca_interface_or_descriptor, applies_to,
realised_by, responsibility, official_tag, applicability, status, evidence`. The `official_tag`
column is empty by design: the tool does not invent tag numbers. During an assessment it is filled
from the official list, using the project matrix as the bridge.

States are unchanged: `UNDETERMINED` to `APPLICABLE` or `NOT_APPLICABLE` with a reviewed rationale,
then `NOT_RUN`, `PASS`, `FAIL` or `BLOCKED`. No `PASS` without an evidence digest and an
independent sign-off. At the SCA gate (gate D in v0.1; see `11-Implementation-roadmap.md` for the
v0.2 numbering) the imported tags are compared with the authoritative corpus, the official methods
are applied, and a signed declaration lists scope and limits. Internal automated checks supplement
official methods and never replace them.

## 6. Path to an assessment

| Step | What it needs | State |
|---|---|---|
| 1. Obtain the official corpus | Specification, appendices B to F, errata, JTEL list, WInnForum plan and procedure | Open |
| 2. Validate descriptors against the official DTDs | DTD files; set `WF_SCA_DTD_DIR`; fix what fails | Open; the test skips today |
| 3. Check the IDL against Appendix C | Diff `CF_base.idl` with the official IDL | Open |
| 4. Reconcile the matrix | Every official tag present once; rationale for each not-applicable row | Open |
| 5. Choose the operating environment | Core framework, environment profile, transfer mechanism | Open decision |
| 6. Bind to the chosen platform-specific model | A thin layer from `CF::Status` to the specified exceptions and object references | Not designed in detail |
| 7. Run on a real operating environment | Board, core framework, the generated application | Not possible in simulation |
| 8. Independent assessment | An accredited laboratory; whether a non-US organisation can obtain JTEL testing was not established | Open |

Steps 2 to 4 need only the documents. Steps 5 to 8 need decisions and hardware.

## 7. IRSA, the second profile

IRSA is the second priority after SCA 4.1. The research reported it as built on SCA 4.1; the
specification and its test process were not obtained. The design intent is a second value of
`standard.name` over the same model.

| Aspect | Expected to stay | Expected to differ |
|---|---|---|
| Model: components, ports, properties, assembly, deployments | The same model | Possibly extra required properties or component types |
| Runtime and generated C code | Unchanged | Nothing known |
| Descriptors | The backend structure | File set, element names or required attributes, to be read from the IRSA text |
| Interface code | The adapter pattern | Interface names and operations where IRSA differs from SCA 4.1 |
| Matrix | The process | A separate matrix against IRSA requirements and its own test authority |

Nothing for IRSA is implemented. No statement about IRSA is made by any generated file.

## 8. Unknowns

1. Whether the transcribed base IDL matches Appendix C: type names, exception members, operation signatures.
2. Whether the descriptors match the Appendix D DTDs: the `DOCTYPE` identifiers; `softpkg` `type` and `aepcompliance`; whether `corbaversion` still exists; the `componenttype` values; the read-only property form; `ulonglong` and `longlong` as simple types.
3. How SCA 4.1 expects registration to be written in the SAD (component registry versus naming service) and how endpoints on platform components are referenced.
4. The structure of the deployment descriptors introduced in SCA 4.x and of the domain manager configuration descriptor.
5. Which units of functionality the profile named in the model implies, and therefore which interfaces are mandatory per component.
6. What release requires of a component whose storage is static.
7. What the requirements say about signal handlers and file access, given that the POSIX platform handles termination signals.
8. Whether rejecting a whole property list on the first bad entry satisfies the partial-configuration rules.
9. Whether static connections can satisfy the connectable requirements, or run-time connect and disconnect must be provided.
10. Which platform-specific model and transfer mechanism an assessor would accept for this product, and whether a non-CORBA binding of the application interfaces is assessable.
11. Whether the model's `event` connection class should map to SCA event channels.
12. Which core framework and operating environment will be used.
13. Whether the 91 tags are the complete and current application list, including the corrections and exclusion v0.1 noted for 155, 156, 471, 506 and 557.
14. The IRSA requirements, descriptors and test authority.
15. Whether and how an organisation outside the United States obtains JTEL testing.

## 9. Status

The mapping, file set and adapter design above are specified, and the SCA backend package was
generating them for the reference waveform when this document was written: three SPD, SCD and PRF
sets, one SAD, one DCD, four IDL files, the C++ interfaces and three adapters. Whether its tests
pass and whether the adapters are built into the delivered application is recorded in
`docs/status.md` in the repository, not here. Every matrix row is `NOT_RUN`.
