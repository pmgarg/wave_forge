# SCA 4.1 output checked against the official release

Date: 16 December 2026. Scope: the SCA backend (`host/wf/generators/sca/`, output `gen/sca/`) and
its framework facade (`gen/sca/framework/`), against the official SCA 4.1 final release
(JTNC, version 4.1, 20 August 2015) that the owner supplied.

The official files stay out of the repository. The PDFs are in the git-ignored
`third_party/sca41-official/pdf/`; the DTD and IDL text reconstructed from them is in the
git-ignored `third_party/sca41-official/dtd/` and `.../idl/`. This file quotes element,
attribute and declaration names, section numbers and requirement ids only. Nothing here says
that WaveForge output is compliant, conformant or certified; no assessment has taken place.

## 1. Reconstructing the DTD and IDL text

`third_party/import_sca41_official.sh SRC_DIR` (committed) takes the release's `Xml/` and
`Idl/` folders of PDFs, runs `pdftotext -layout`, drops the running page header
(`<file> UNCLASSIFIED n / m`), the running footer (`Distribution Statement A ...`), the blank
padding and form feeds, and removes the left margin that `-layout` adds.

| Input | Reconstructed | Check |
|---|---|---|
| `Xml/*.dtd.pdf` (9) | 9 DTD files | every one parses with `lxml.etree.DTD` |
| `Idl/*.idl.pdf` (49) | 49 IDL files | balanced braces; 48 compile with omniidl 4.3.2 file by file, 0 errors |
| `Idl/*.h.pdf` (14) | 14 C++ headers (Appendix E-3 language mapping) | not used |

`CFSequenceTemplates.idl.pdf` holds C++ text (a template class `CF::Sequence`, file comment
`CFSequenceTemplates.h`), not IDL; it is written as delivered and left out of the IDL checks.

## 2. Official DTDs against the third-party copy

The tests used to validate against a third-party copy (GitHub Geontech/sca-jtnc at 9059fc2,
`third_party/sca41/dtd`). Every `ELEMENT`, `ATTLIST` and `ENTITY` declaration of the nine
official DTDs was compared with the copy after normalising white space and removing comments.

| DTD | Elements | Attributes / defaults | Result |
|---|---|---|---|
| applicationdeployment.4.1.dtd | same | same | identical |
| deviceconfiguration.4.1.dtd | same | same | identical |
| devicepkg.4.1.dtd | same | same | identical |
| domainmanagerconfiguration.4.1.dtd | same | same | identical |
| platformdeployment.4.1.dtd | same | same | identical |
| properties.4.1.dtd | same | same | identical |
| softpkg.4.1.dtd | one difference | same | the copy's content model of `implementation` contains the PDF page header and footer text between `programminglanguage?` and `humanlanguage?` (a transcription error of the copy; the tests had to strip it). The official model is the sequence `description?, propertyfile?, code, compiler?, programminglanguage?, humanlanguage?, runtime?, (os \| processor \| dependency)+, usesdevice*` |
| softwareassembly.4.1.dtd | same | same | identical |
| softwarecomponent.4.1.dtd | same | same | identical |

No element, attribute, enumeration or default value differs. The copy is therefore a faithful
transcription of the official DTDs apart from the one corrupted content model.

## 3. Generated descriptors against the official DTDs

`wf generate --backends native,sca` for each deployment, then `xmllint --noout --dtdvalid`
against the official DTD of each descriptor kind (16 December 2026, after the fixes of section 5).

| Model, deployment | Descriptors | Valid | Of which in `gen/sca/framework/` |
|---|---|---|---|
| `examples/ref_waveform`, host_linux | 19 | 19 | 4 |
| `examples/ref_waveform`, host_split | 19 | 19 | 4 |
| `examples/ref_waveform`, host_full | 19 | 19 | 4 |
| `examples/ref_waveform`, zcu102 | 19 | 19 | 4 |
| `examples/sca_showcase`, host_linux | 19 | 19 | 4 |
| `examples/sca_showcase`, host_split | 19 | 19 | 4 |
| **Total** | **114** | **114** | 24 |

By kind: SPD 42 of 42, SCD 18 of 18, PRF 18 of 18, SAD 6 of 6, DCD 6 of 6, DMD 6 of 6,
DPD 6 of 6, PDD 6 of 6, ADD 6 of 6. They also remain valid against the third-party copy
(`WF_SCA_DTD_DIR=third_party/sca41/dtd`, tests/sca and tests/sca_framework DTD tests pass).

The tests now prefer the official DTDs: `WF_SCA_OFFICIAL_DIR`, then an explicit
`WF_SCA_DTD_DIR`, then `third_party/sca41-official/dtd` when it exists, then the third-party
copy. The copy used is printed at the end of the run ("SCA 4.1 DTDs used by tests/sca: ...").

## 4. Generated CF IDL against the official Appendix C IDL

Method: the review's omniidl back end (`docs/review/assets/05/sca/tools/sigdump.py`), one
canonical line per declaration; generated side = every `.idl` under `gen/sca` of
`examples/ref_waveform` host_linux (backend IDL and `framework/idl/CF_framework.idl`);
official side = the 48 reconstructed IDL files; compared with `cmp_sig.py`.

| Compared with | Generated CF declarations | Identical | Differ | Not in the reference | Reference not generated |
|---|---|---|---|---|---|
| third-party copy (review 05, at 8ed8dc3) | 166 | 163 | 3 | 0 | 81 |
| official Appendix C, before the fix | 166 | 161 | 2 | 3 | 50 |
| official Appendix C, after the fix | 169 | **166** | **0** | 3 | 47 |

- The two differences before the fix were typedef aliasing: the generator declared
  `CF::ULongSeq` as `sequence<unsigned long>` and `CF::OctetSequence` as `sequence<octet>`;
  the official IDL declares `CF::ULongType` / `CF::OctetType` and `CF::OctetSeq` and builds the
  two on them. The generator now does the same (3 more declarations, all identical).
- The 3 declarations not in the official IDL are `CF::ResourceComponent`, `CF::DeviceComponent`
  and `CF::ExecutableDeviceComponent`. The official Appendix C has no such interfaces: the
  official text defines these components in UML (specification 3.1.3.2.2, 3.1.3.4.2) as
  realising the individual interfaces. The third-party copy's `Component.idl` and
  `DeviceComponent.idl` define them; WaveForge keeps them as its own composites and the
  generated README says so.
- Official against third-party IDL, compiled the same way: all 213 official declarations are
  identical in the copy. The copy has 44 more (`AdditionalTypes.idl` complex types,
  `AggregateDevices.idl`, `Component.idl`, `DeviceComponent.idl`, `Port.idl`, `NegotiablePort.idl`,
  `QueryablePort.idl`, `UTCTime.idl`), none of which is in the official Appendix C IDL.
- Test: `tests/sca_corba/test_sca_corba_reference_idl.py::test_generated_cf_idl_matches_the_official_appendix_c_idl`
  (runs when `third_party/sca41-official/idl` exists): generated CF declarations of the
  adapter IDL 84, of which 81 in the official IDL, 3 WaveForge composites, 0 other differences.

## 5. What the official text settled (review 05, S-15)

| Question | Official text | Generator before | Generator now |
|---|---|---|---|
| (a) DOCTYPE | Appendix D-1, D-1.1, SCA502: the first two lines are an XML declaration (stating version and whether the document is standalone) and a DOCTYPE; the example uses a SYSTEM identifier that is the DTD file name. No public identifiers are defined | `<?xml version="1.0" encoding="UTF-8"?>`; `PUBLIC "-//JTRS//DTD SCA V4.1 <kind>//EN"` (from the copy's catalog; PDD and ADD by SYSTEM only) | `<?xml version="1.0" encoding="UTF-8" standalone="no"?>`; `<!DOCTYPE <root> SYSTEM "<root>.4.1.dtd">` for every descriptor, backend and framework |
| (b) SCD `componenttype` | D-1.9.1.2 lists the `CF::ComponentEnumType` names (APPLICATION_COMPONENT, DEVICE_COMPONENT, ..., MANAGEABLE_SERVICE_COMPONENT, SERVICE_COMPONENT, ...); D-1.9 names ManageableApplicationComponent among the components an SCD describes | `resource`, `device`, `service` (2.2.2 vocabulary) | `MANAGEABLE_APPLICATION_COMPONENT`, `DEVICE_COMPONENT`, `MANAGEABLE_SERVICE_COMPONENT`, the same values the C++ adapters report |
| (c) Composite interfaces | Not in Appendix C (section 4) | `CF::ResourceComponent` etc. | unchanged, stated as WaveForge's in the generated README item 9 |

File names: D-1 SCA494 to SCA500, SCA503, SCA504 give the extensions (`.prf.xml`, `.scd.xml`,
`.sad.xml`, `.dcd.xml`, `.dmd.xml`, `.pdd.xml`, `.add.xml`, `.spd.xml`, `.dpd.xml`); the
generated names use them.

## 6. Requirement ids in `traceability.csv` (S-16)

The generator (`host/wf/generators/sca/reports.py`, `OFFICIAL_TAGS`) now fills `official_tag`
with the SCAnnn ids of the specification section (3.1.3) or Appendix D-1 section of the
row's interface, operation or descriptor, cross-checked with Appendix F Attachment 1. Examples:
`CF::PropertySet::configure` SCA26 to SCA28, `CF::LifeCycle::releaseObject` SCA16 to SCA18,
`CF::CapacityManagement::allocateCapacity` SCA250 to SCA255, SAD SCA496 and SCA502, transfer
mechanism SCA452 and SCA457, AEP SCA173 and SCA451. Only ids are written, no requirement text.

`status` is now `EXERCISED` when a named WaveForge test exercises the row (the test names are in
`evidence`), else `NOT_ASSESSED` with the reason in `evidence` (external core framework, not
realised, depends on user code, or no id maps). `applicability` stays `UNDETERMINED`.
`examples/ref_waveform` host_linux: 113 rows, 109 with ids (119 distinct ids), 82 `EXERCISED`,
31 `NOT_ASSESSED`; `examples/sca_showcase` host_linux: 115 rows, 82 and 33.

The mapping is WaveForge's reading of where each requirement sits; it has not been reviewed
against the requirement text by an assessor.

## 7. S-03 and the official text

The official text confirms the gaps the review listed; it does not remove them:

- `componentfactoryref` (D-1.10.1.3.1.2.4, optional) refers to an ApplicationComponentFactoryComponent
  `componentinstantiation` in the same SAD; ApplicationComponentFactoryComponent requirements are
  SCA415, SCA521 and SCA522 (3.1.3.2.2.4.4). The generated SADs still place no factory.
- The DCD content model (D-1.11.1) allows a DCD per node; the generator still writes none for
  a CPU domain that hosts only application components (`zcu102`).
- The FPGA device `phy` still has no CPU-side object.

## 8. Reproduce

```
third_party/import_sca41_official.sh third_party/sca41-official/pdf
python3 -m pytest tests/sca tests/sca_framework tests/sca_corba -q -p no:cacheprovider
```

Run of 16 December 2026, 19:38 UTC: 512 passed, 0 skipped; both summary lines name the official
DTDs. End to end, `examples/sca_showcase` host_linux: `wf generate` twice gives identical `gen/`
(a third run reports 117 unchanged); `wf build --strict` and `wf test --strict` pass (heap
violations 0); its 19 descriptors are valid against the official DTD each one names.
