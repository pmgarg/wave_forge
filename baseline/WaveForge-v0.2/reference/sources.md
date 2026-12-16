# Research references

Version 0.2 · 2026-12-16

The list of sources behind this baseline: the v0.1 references, kept with their numbers, and the sources gathered in the research for v0.2. Public documentation only. These links are not a dependency lock; pin exact copies and digests when a baseline is approved.

> **Changes from v0.1**
> - R01 to R29 are kept with their numbers. A status column says what this work could re-check.
> - No v0.1 reference was shown to be wrong, but most could not be re-opened because their hosts were blocked. One address differs from the one our research recorded (R13).
> - Added: the sources of the five research notes, grouped by note and topic, each graded verified or reported.
> - The official SCA 4.1 specification, IDL, DTDs and the JTEL requirement list were still not obtainable from the build environment. This is the largest open item.
> - Accessed dates: v0.1 references as stated by v0.1; research sources on 16 December 2026.

## 1. How to read the grades

| Grade | Meaning |
|---|---|
| verified | The page was opened and read during the research |
| reported | Taken from a search-result summary of the page; the page itself was not opened, usually because its host was blocked. Re-check before quoting |
| not re-opened | A v0.1 reference this work did not look at again |

Grading rules per note: N3 and N4 graded each finding; N1 and N5 opened no page in full, so everything from them is reported; N2 read github.com and gitlab.com pages directly and took the rest from summaries.

## 2. References carried from v0.1

| Id | Reference (as in v0.1) | Status after this work |
|---|---|---|
| R01 | VIAVI eCo Suite: https://www.viavisolutions.com/en-us/products/eco-suite | Reported again by search summary (vendor page); host blocked |
| R02 | ADLINK Spectra CX4 publication: https://www.adlinktech.com/Products/DownloadPublication.aspx?ID=608&pdNo=608 | Not re-opened |
| R03 | OpenCPI documentation: https://www.opencpi.org/documentation ; https://www.opencpi.org/ | Reported again by search summary |
| R04 | ESA TASTE: https://taste.tools/ | Not re-opened |
| R05 | NASA F Prime ports/components/topologies: https://fprime.jpl.nasa.gov/v4.0.0/docs/user-manual/overview/03-port-comp-top/ | F Prime documentation and repository cited in N3; repository pages read |
| R06 | AMD UG1186, 2026.1 OpenAMP components: https://docs.amd.com/r/2026.1-English/ug1186-zynq-openamp-gsg/Components-in-OpenAMP | OpenAMP reported from search summaries of docs.amd.com (blocked); OpenAMP repository read directly |
| R07 | AMD AXI DMA PG021: https://docs.amd.com/r/en-US/pg021_axi_dma/Introduction | Not re-opened |
| R08 | AMD UG1186 memory/configuration fields: https://docs.amd.com/r/2026.1-English/ug1186-zynq-openamp-gsg/YAML-Structure-and-Field-Reference | Not re-opened |
| R09 | C++ memory resources and null upstream: https://en.cppreference.com/cpp/memory ; https://en.cppreference.com/cpp/memory/null_memory_resource (secondary technical reference; verify selected C++ standard/library) | A cppreference mirror was read for the monotonic buffer fallback (N3) |
| R10 | Embedded Template Library: https://github.com/etlcpp/etl | ETL README read directly (N3) |
| R11 | MCP security considerations, dated 2026-07-28: https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/specification/2026-07-28/basic/authorization/security-considerations.mdx | Corroborated: the 2026-07-28 revision changelog was read from the specification repository (N4) |
| R12 | OWASP MCP Security Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet | Corroborated: cheat sheet content read (N4) |
| R13 | OWASP Top 10 for Agentic Applications 2026: https://genai.owasp.org/top-10-for-agentic-applications-2026/ | Reported only: genai.owasp.org was blocked. Our research recorded the address https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/ ; names of ASI06 to ASI08 not confirmed |
| R14 | OWASP LLM Top 10 2026: https://genai.owasp.org/resource/owasp-genai-llm-top-10-2026/ | Not re-opened: genai.owasp.org blocked |
| R15 | NIST SP 800-218 SSDF v1.1: https://csrc.nist.gov/Pubs/sp/800/218/Final | Not re-opened |
| R16 | NIST SP 800-218A GenAI SSDF profile: https://csrc.nist.gov/pubs/sp/800/218/a/final (reference guidance, not claim of direct applicability to model development) | Not re-opened |
| R17 | JTNC SCA 4.1 specification and appendices: https://www.jtnc.mil/Resources-Catalog/Category/16990/?Page=2 ; main specification https://media.defense.gov/2020/Feb/13/2002249005/-1/-1/1/SCA_4.1_SCASPECIFICATION.PDF (section 4, page 136 reviewed) | Not re-opened: media.defense.gov and jtnc.mil blocked. The specification, Appendix C IDL and Appendix D DTDs could not be downloaded |
| R18 | Wireless Innovation Forum specifications, SCA 4.1 Applications Verification Plan WINNF-TS-4002 and Procedure WINNF-TS-4001: https://winnforum.org/specifications/ (catalogue verified, complete procedures not individually reviewed) | Reported by search summary only |
| R19 | JTEL SCA 4.1 AP Requirements v1.0, 24 Sep 2019: https://media.defense.gov/2020/Feb/13/2002249245/-1/-1/1/JTEL%20SCA%20V4.1%20AP%20REQUIREMENTSV1.0.PDF (parsed text reviewed; page screenshot inaccessible) | Reported by search summary only; the requirement list could not be downloaded |
| R20 | WInnForum WINNF-16-P-0025 Requirements Allocation, Objectives and Verification Criteria: https://winnforum.org/wp-content/uploads/WInnForum/work_products/Reports/winnf-16-p-0025-v1.0.0%20sca%204.1%20requirements%20allocation_objectives.pdf (intro and selected OE examples; not full corpus review) | Not re-opened |
| R21 | Linux kernel RPMsg security considerations: https://docs.kernel.org/staging/rpmsg.html | Not re-opened |
| R22 | Linux kernel DMA mapping guide: https://docs.kernel.org/core-api/dma-api-howto.html | Not re-opened |
| R23 | Clang LibTooling and compilation database: https://clang.llvm.org/docs/LibTooling.html ; https://clang.llvm.org/docs/JSONCompilationDatabase.html | Not re-opened |
| R24 | FreeRTOS static task API: https://developer.freertos.org/Documentation/02-Kernel/04-API-references/01-Task-creation/02-xTaskCreateStatic | FreeRTOS static allocation used in the runtime design; page not re-opened |
| R25 | Zephyr memory slabs: https://docs.zephyrproject.org/latest/doxygen/html/group__mem__slab__apis.html | Not re-opened |
| R26 | Linux mlock/real-time notes: https://man7.org/linux/man-pages/man2/mlockall.2.html | Not re-opened |
| R27 | SLSA v1.2 build requirements: https://slsa.dev/spec/v1.2/build-requirements | Not re-opened |
| R28 | JSON Schema Draft 2020-12: https://json-schema.org/draft/2020-12 | Not re-opened |
| R29 | CMake cross-compilation: https://cmake.org/cmake/help/book/mastering-cmake/chapter/Cross%20Compiling%20With%20CMake.html | Not re-opened |

v0.1 also listed study still to do before a freeze: the official SCA appendices B to F and errata, the chosen core framework and ORB documentation, the exact board export and manuals, the chosen OS and C++ library allocator, and the current MCP protocol. All of it is still open, except that the MCP revision 2026-07-28 changelog was read.

## 3. Sources added by the v0.2 research

Notes are in `research_notes/SCA waveform framework architecture/`. The synthesis is `reports/SCA waveform framework architecture.md`. Each source is listed once per note, under the first topic that cites it.

### N1. SCA standard, existing frameworks and tools

File `sca_landscape.md`: 142 sources, 0 verified, 142 reported.

**What does SCA 4.1 actually require, how does it differ from SCA 2.2.2, who maintains it, and what is its status?**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [SCA 4.1 User's Guide (JTNC)](https://media.defense.gov/2020/Feb/13/2002249103/-1/-1/1/SCA4.1_USERS_GUIDE.PDF) | media.defense.gov | reported |
| [WInnForum endorsement WINNF-15-R-0085](https://www.wirelessinnovation.org/assets/Coord_SCA_Standards-Portfolio/winnf-15-r-0085-v1.0.1%20endorsement%20of%20sca%204%201.pdf) | www.wirelessinnovation.org | reported |
| [WInnForum history of the SCA](https://www.wirelessinnovation.org/what_is_the_sca) | www.wirelessinnovation.org | reported |
| [army.mil article](https://www.army.mil/article/201618/sca_v41_entered_into_the_dod_information_technology_standards_registry) | www.army.mil | reported |
| [JTNC SCA 4.1 press release 2018-02-26](https://media.defense.gov/2020/Feb/13/2002249282/-1/-1/1/SCA%204.1%20PRESS%20RELEASE%2020180226%20-%20FINAL%20(1).PDF) | media.defense.gov | reported |
| [SCA 4.1 Features and Benefits v1.0, 18 Jan 2018](https://media.defense.gov/2020/Feb/14/2002249838/-1/-1/1/SCA_4.1_FEATURES___BENEFITS%20_V1A.PDF) | media.defense.gov | reported |
| [Wikipedia: Software Communications Architecture](https://en.wikipedia.org/wiki/Software_Communications_Architecture) | en.wikipedia.org | reported |
| [VIAVI SCA Knowledge Center: SCA 4.1](https://www.viavisolutions.com/en-us/support/sca-knowledge-center/sca-41) | www.viavisolutions.com | reported |
| [SCA 4.1 App B AEP](https://media.defense.gov/2020/Feb/13/2002249009/-1/-1/1/SCA_4.1_APP_B_SCAAPPLICATIONENVIRONMENTPROFILES.PDF) | media.defense.gov | reported |
| [App C CF IDL](https://media.defense.gov/2020/Feb/13/2002249012/-1/-1/1/SCA_4.1_APP_C_COREFRAMEWORKIDL.PDF) | media.defense.gov | reported |
| [App E](https://media.defense.gov/2020/Feb/13/2002249034/-1/-1/1/SCA_4.1_APP_E_MODELDRIVENSUPPORTTECHNOLOGIES.PDF) | media.defense.gov | reported |
| [App E-2 PSM CORBA](https://media.defense.gov/2020/Feb/13/2002249053/-1/-1/1/SCA_4.1_APP_E-2_PSM_CORBA.PDF) | media.defense.gov | reported |
| [App E-2 Att 1 CORBA/e profiles](https://media.defense.gov/2020/Feb/13/2002249056/-1/-1/1/SCA_4.1_APP_E-2_ATT1_CORBA-E.PDF) | media.defense.gov | reported |
| [SCA 4.1 Features and Benefits](https://media.defense.gov/2020/Feb/13/2002249241/-1/-1/1/SCA_4.1_FEATURES___BENEFITS%20_V1A.PDF) | media.defense.gov | reported |
| [SCA 2.2.2 to 4.1 migration brief (JTNC)](https://media.defense.gov/2019/Dec/17/2002225932/-1/-1/1/SCA_222_TO_41_MIGRATION.PDF) | media.defense.gov | reported |
| [SCA 4.1 review brief](https://media.defense.gov/2020/Feb/14/2002249819/-1/-1/1/SCA4_1REVIEW_R9_FOR_DISTRO_A.PDF) | media.defense.gov | reported |
| [Migration guide v0.1](https://media.defense.gov/2020/Feb/14/2002249806/-1/-1/1/SCA_222_TO_SCA_41_MIGRATION_GUIDEV0.1.PDF) | media.defense.gov | reported |
| [Cheng et al., "Can SCA 4.1 Replace STRS in Space Applications?", WInnComm-Europe 2017](https://www.wirelessinnovation.org/assets/Proceedings/2017Europe/cheng%20paper%20rev.pdf) | www.wirelessinnovation.org | reported |
| [NordiaSoft (Zapata) WInnComm-Europe 2017](https://www.wirelessinnovation.org/assets/Proceedings/2017Europe/Zapata%20Presentation.pdf) | www.wirelessinnovation.org | reported |
| [Military Embedded Systems: WInnForum contributions to SCA 4.1](https://militaryembedded.com/comms/sdr/wireless-contributions-sca-4-1) | militaryembedded.com | reported |
| [WInnForum SCA Based Standards Library](https://sds.wirelessinnovation.org/sca-based-standards-library) | sds.wirelessinnovation.org | reported |
| [WInnForum Time Service Facility and SOSA webinar, 8 Nov 2022](https://www.wirelessinnovation.org/assets/documents/webinars/WInnForum%20Time%20Service%20Facility%20and%20SOSA%20Webinar%208%20Nov%202022.pdf) | www.wirelessinnovation.org | reported |
| [WInnForum standards news feed](https://winnf.memberclicks.net/index.php?option=com_dailyplanetblog&tag=standards) | winnf.memberclicks.net | reported |
| [SCA 4.1 draft spec](https://media.defense.gov/2020/Feb/14/2002249822/-1/-1/1/SCA_4.1_DRAFT_SCASPECIFICATION.PDF) | media.defense.gov | reported |
| [AFRL-hosted SCA 4.1 spec](https://www.vdl.afrl.af.mil/programs/arsenl/files/SCA_4.1_SCASPECIFICATION.pdf) | www.vdl.afrl.af.mil | reported |

**Which frameworks and tools implement SCA, what is their status and licence, and which already offer graphical modelling and code generation?**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [VIAVI eCo Suite product page](https://www.viavisolutions.com/en-us/products/eco-suite) | www.viavisolutions.com | reported |
| [eCo Suite brochure](https://www.JDSU.com/en-us/literature/eco-suite-brochures-en.pdf) | www.JDSU.com | reported |
| [VIAVI SCA Development Environments](https://www.viavisolutions.com/en-us/products/sca-development-environments) | www.viavisolutions.com | reported |
| [VIAVI SCA solutions page](https://www.viavisolutions.com/en-us/solutions/software-communications-architecture-sca) | www.viavisolutions.com | reported |
| [GlobeNewswire 2017-02-12](https://globenewswire.com/news-release/2017/02/12/916213/0/en/NordiaSoft-Announces-General-Availability-of-its-new-SCA-v4-1-Embedded-Components-Suite.html) | globenewswire.com | reported |
| [GlobeNewswire 2017-07-28](https://www.globenewswire.com/news-release/2017/07/28/1063839/35220/en/nordiasoft-provides-sca-4-1-solution-to-major-us-manufacturer.html) | www.globenewswire.com | reported |
| [WInnComm 2022, Bernier](https://winnf.memberclicks.net/assets/Proceedings/2022Virtual/WInnComm%20Bernier.pdf) | winnf.memberclicks.net | reported |
| [SCARI Software Suite brochure (VIAVI)](https://viavisolutions.com/en-us/literature/scari-software-suite-brochure-brochures-en.pdf) | viavisolutions.com | reported |
| [Wikipedia: SCARI](https://en.wikipedia.org/wiki/Software_Communications_Architecture_Reference_Implementation) | en.wikipedia.org | reported |
| [VIAVI SCA Devices and Services brochure](https://www.viavisolutions.com/en-us/literature/sca-devices-and-services-brochures-en.pdf) | www.viavisolutions.com | reported |
| [REDHAWK manual: Using the IDE](https://redhawksdr.github.io/2.2.6/manual/ide/) | redhawksdr.github.io | reported |
| [Creating an FEI device in the IDE](https://redhawksdr.github.io/2.2.7/manual/devices/interacting-with-hardware/creating-fei-device-ide/) | redhawksdr.github.io | reported |
| [REDHAWK manual: Working with Devices](https://redhawksdr.github.io/2.2.8/manual/devices/) | redhawksdr.github.io | reported |
| [REDHAWK 3.0.0 release notes](https://redhawksdr.github.io/release-notes/3.0-lts/release-notes-3.0.0/) | redhawksdr.github.io | reported |
| [REDHAWK Manual 3.0.1](https://redhawksdr.github.io/3.0.1/html/) | redhawksdr.github.io | reported |
| [redhawkci mirror](https://github.com/redhawkci/redhawk) | github.com | reported |
| [Geontech core-framework-docker-gpp](https://github.com/Geontech/core-framework-docker-gpp) | github.com | reported |
| [Launchpad: redhawk](https://launchpad.net/redhawk) | launchpad.net | reported |
| [OpenEmbedded layer index](https://layers.openembedded.org/layerindex/branch/pyro/layer/meta-redhawk-sdr) | layers.openembedded.org | reported |
| [github.com/Geontech/sca-jtnc](https://github.com/Geontech/sca-jtnc) | github.com | reported |
| [PRWeb 2017-12](https://www.prweb.com/releases/2017/12/prweb15008201.htm) | www.prweb.com | reported |
| [ADLINK news](https://www.adlinktech.com/en/News_18100303124796584) | www.adlinktech.com | reported |
| [BusinessWire 2012-02-13](https://businesswire.com/news/home/20120213005873/en/PrismTech-Delivers-New-Productivity-Boost-for-Software-Defined-Radio-SDR-Developers-with-GA-Release-of-Spectra-CX-v3.4-Tool) | businesswire.com | reported |
| [TMCnet 2011-06-14](https://www.tmcnet.com/usubmit/2011/06/14/5572424.htm) | www.tmcnet.com | reported |
| [Crunchbase: Zeligsoft](https://www.crunchbase.com/organization/zeligsoft) | www.crunchbase.com | reported |
| [GitHub mirror ClausKlein/OSSIE](https://github.com/ClausKlein/OSSIE) | github.com | reported |
| [VT thesis 2012](https://vtechworks.lib.vt.edu/items/8d516e6f-8093-4f7b-acc0-89c46af550bc) | vtechworks.lib.vt.edu | reported |
| [VT thesis on OSSIE Waveform Developer](https://vtechworks.lib.vt.edu/server/api/core/bitstreams/e5176e58-a10d-4dc2-93c3-0965e8910a8f/content) | vtechworks.lib.vt.edu | reported |
| [US 7,487,493](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/7487493) | image-ppubs.uspto.gov | reported |
| [Keysight: SCA-compliant design flow for SDR](https://www.keysight.com/au/en/lib/resources/technical-specifications/scacompliant-design-flow-for-sdr-1841745.html) | www.keysight.com | reported |
| [WInnForum SCA sell sheet, March 2015](https://www.wirelessinnovation.org/assets/Collateral_and_Supporting_Docs/sca%20sell%20sheet%20march%202015.pdf) | www.wirelessinnovation.org | reported |
| [Satnews 2018 on R&S SCA-based waveforms](https://satnews.com/2018/06/07/rohde-schwarzs-sca-based-waveforms-enables-communications-among-armed-forces-and-countries/) | satnews.com | reported |
| [Deployment of software components on heterogeneous SCA platforms](https://www.viavisolutions.com/en-uk/literature/deployment-software-components-heterogeneous-sca-platforms-en.pdf) | www.viavisolutions.com | reported |

**How do existing SCA tools handle non-CORBA processors (FPGA, DSP, bare-metal, RTOS), and what are the documented pain points?**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [MOCB API v1.1.5](https://media.defense.gov/2020/Feb/14/2002249799/-1/-1/1/API_1.1.5_20130626_MOCB.PDF) | media.defense.gov | reported |
| [JTNC resource catalogue: MOCB API](https://www.jtnc.mil/Resources-Catalog/Resource-Catalog-Article-View/Article/2084829/mocb-api/) | www.jtnc.mil | reported |
| [Catalog of JTNC Standards v1.1, 20 Aug 2015](https://media.defense.gov/2020/Feb/14/2002249813/-1/-1/1/CATALOG_OF_JTNC_STANDARDS_1.1_20150820.PDF) | media.defense.gov | reported |
| [US10015087B1](https://patents.google.com/patent/US10015087B1/en) | patents.google.com | reported |
| [PrismTech (Foster), SCA presentation 2009](https://winnf.memberclicks.net/assets/documents/SCA-Foster.pdf) | winnf.memberclicks.net | reported |
| [PrismTech WInnComm-Europe 2011](https://www.wirelessinnovation.org/assets/Proceedings/2011Europe/2011-europe-6a-foster-presentation.pdf) | www.wirelessinnovation.org | reported |
| [SDR Forum 2006, Humcke](https://www.wirelessinnovation.org/assets/Proceedings/2006/sdr06-2.5-2-humcke.pdf) | www.wirelessinnovation.org | reported |
| [Spectra IP Core ORB slides](https://www.slideshare.net/slideshow/spectra-ip-core-orb-highperformance-lowlatency-solution-for-fpgagpp-component-integration/7663348) | www.slideshare.net | reported |
| [OMG workshop 2007](https://www.omg.org/news/meetings/workshops/SBC_2007_Presentations/05-2_Humcke.pdf) | www.omg.org | reported |
| [US 8,689,244](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/8689244) | image-ppubs.uspto.gov | reported |
| [US 7,530,074](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/7530074) | image-ppubs.uspto.gov | reported |
| [SDR'11, Margot](https://www.wirelessinnovation.org/assets/Proceedings/2011/2011-7c-margot.pdf) | www.wirelessinnovation.org | reported |
| [WINNF-11-R-0006 ESSOR CORBA](https://SDS.wirelessinnovation.org/assets/winnf-11-r-0006-v1.0.0-essor_corba.pdf) | SDS.wirelessinnovation.org | reported |
| [PrismTech: Removing the barriers to SCA 4.0 adoption (2013)](https://www.slideshare.net/slideshow/sca4adoptionmay2013final/20862923) | www.slideshare.net | reported |
| [SDR Forum 2006, Aguayo et al.](https://www.wirelessinnovation.org/assets/Proceedings/2006/sdr06-2.4-2-aguayo.pdf) | www.wirelessinnovation.org | reported |
| [Investigation of High-Efficient Transfer Mechanisms for SCA 4.1 (2017)](https://www.researchgate.net/publication/317548891_Investigation_of_High-Efficient_Transfer_Mechanisms_for_SCA_41) | www.researchgate.net | reported |
| [J. Signal Processing Systems 2017](https://link.springer.com/article/10.1007/s11265-017-1225-y) | link.springer.com | reported |
| [automation.com](https://www.automation.com/article/isr-technologies-selects-orbexpress-middleware-for) | www.automation.com | reported |

**What national and regional SCA-derived standards exist, and what happened in 2024-2026?**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [PIB press release PRID 2175879](https://www.pib.gov.in/PressReleasePage.aspx?PRID=2175879&reg=48&lang=2) | www.pib.gov.in | reported |
| [DD News](https://ddnews.gov.in/en/drdo-releases-indian-radio-software-architecture-standard-1-0-to-boost-interoperability-in-military-communications/) | ddnews.gov.in | reported |
| [ANI](https://www.aninews.in/news/national/general-news/drdo-releases-indian-radio-software-architecture-standard-10-to-enable-interoperability-in-military-communication20251007201658/?amp=1) | www.aninews.in | reported |
| [Army Technology](https://www.army-technology.com/news/india-irsa-military-communication/) | www.army-technology.com | reported |
| [ThePrint](https://theprint.in/india/drdo-releases-indian-radio-software-architecture-standard-for-military-communication/2759310) | theprint.in | reported |
| [IRSA-001 PDF](https://ddpdos.gov.in/sites/default/files/documents/Indian%20Radio%20Software%20Architecture%20(IRSA)%20Specification.pdf) | ddpdos.gov.in | reported |
| [Directorate of Standardisation IRSA page](https://ddpdos.gov.in/node/45648) | ddpdos.gov.in | reported |
| [Adda247](https://currentaffairs.adda247.com/drdo-launches-irsa-1-0-for-military-radio-interoperability/) | currentaffairs.adda247.com | reported |
| [MP-IDSA comment](https://idsa.in/publisher/comments/irsa-1-0-and-indias-indigenous-sdr-communications-architecture) | idsa.in | reported |
| [Insights on India](https://www.insightsonindia.com/2025/10/08/indian-radio-software-architecture-irsa-standard-1-0/) | www.insightsonindia.com | reported |
| [Indian Defense News, Nov 2026](https://www.indiandefensenews.in/2026/11/drdo-releases-security-apis-completing.html) | www.indiandefensenews.in | reported |
| [idrw.org](https://idrw.org/drdo-unveils-irsa-security-apis-at-wicomm-2026-conference/) | idrw.org | reported |
| [Outlook India](https://www.outlookindia.com/national/drdo-to-unveil-irsa-20-soon-new-software-defined-radio-for-iaf-by-year-end) | www.outlookindia.com | reported |
| [idrw.org](https://idrw.org/drdo-readies-irsa-2-0-for-tri-service-communications/) | idrw.org | reported |
| [Adda247: Army SDR procurement](https://currentaffairs.adda247.com/indian-army-to-procure-first-indigenous-software%E2%80%91defined-radios/) | currentaffairs.adda247.com | reported |
| [MP-IDSA Issue Brief, 17 July 2026](https://idsa.in/wp-content/uploads/2026/07/Issue-Brief-Wg-Cdr-Ananika-Choudhary-17-July-2026.pdf) | idsa.in | reported |
| [SDR'10, Serra (a4ESSOR)](https://www.wirelessinnovation.org/assets/Proceedings/2010/2010-7f-christian.pdf) | www.wirelessinnovation.org | reported |
| [OCCAR news](https://www.occar.int/news/nato-ratifies-and-adopts-essor-high-data-rate-waveform-specification-as-stanag-5651-nato-hdrwf) | www.occar.int | reported |
| [Indra/a4ESSOR](https://www.indragroup.com/en/news/a4essor-welcomes-natos-decision-adopt-essor-high-data-rate-waveform-interoperability) | www.indragroup.com | reported |
| [Shephard](https://www.shephardmedia.com/news/digital-battlespace/nato-adopts-high-data-rate-waveform-for-tactical-communications) | www.shephardmedia.com | reported |
| [European Security & Defence, Sept 2025](https://euro-sd.com/2025/09/articles/exclusive/46379/catch-the-wave) | euro-sd.com | reported |
| [PESCO ESSOR leaflet 2025](https://www.pesco.europa.eu/wp-content/uploads/2025/10/2025-FR-European-Secure-Software-defined-Radio-ESSOR-Website-leaflet.pdf) | www.pesco.europa.eu | reported |
| [ETRI Knowledge Sharing Platform](https://ksp.etri.re.kr/ksp/article/read?id=46735) | ksp.etri.re.kr | reported |
| [NAPSTIC record, 2024](https://search.napstic.cn/literature/periodical/010hlyzhkz202407023) | search.napstic.cn | reported |

**How is SCA compliance tested and certified, and what may a tool vendor legitimately claim?**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [JTNC, WInnComm 2022: SCA Test Suite](https://winnf.memberclicks.net/assets/Proceedings/2022Virtual/WInnComm%202022%20SCA%20Test%20Suite%20JTNC.pdf) | winnf.memberclicks.net | reported |
| [JTEL SCA V4.1 AP Requirements v1.0](https://media.defense.gov/2020/Feb/13/2002249245/-1/-1/1/JTEL%20SCA%20V4.1%20AP%20REQUIREMENTSV1.0.PDF) | media.defense.gov | reported |
| [JTNC resource catalogue](https://www.jtnc.mil/Resources-Catalog/Resource-Catalog-Article-View/Article/3125893/sca-v41-test-capability-whitepaper/) | www.jtnc.mil | reported |
| [Whitepaper PDF](https://media.defense.gov/2022/Aug/12/2003055782/-1/-1/1/SCAV4.1_TESTCAPABILITYWHITEPAPER.PDF) | media.defense.gov | reported |
| [BusinessWire 2016-07-21](https://www.businesswire.com/news/home/20160721005262/en/Wireless-Innovation-Forum-Announces-Interim-Report-SCA) | www.businesswire.com | reported |
| [BusinessWire 2019-01-31](https://www.businesswire.com/news/home/20190131005801/en/SCA-4.1-Specifications-Application-Verification-Wireless-Innovation) | www.businesswire.com | reported |
| [WInnComm-Europe 2019 TS0.3](https://www.wirelessinnovation.org/assets/Proceedings/2019Europe/TS0.3_WInnF%20Certification%20-%20SCA%204.1.pdf) | www.wirelessinnovation.org | reported |
| [JTNC (Richardson), WInnComm-Europe 2018](https://www.wirelessinnovation.org/assets/Proceedings/2018Europe/13-Richardson%20presentation.PDF) | www.wirelessinnovation.org | reported |
| [PR Newswire 2015](https://prnewswire.com/news-releases/rcheck-sca-2015-delivers-more-test-coverage-and-customizability-to-sca-developers-300120534.html) | prnewswire.com | reported |
| [PR Newswire 2013](https://prnewswire.com/news-releases/reservoir-labs-delivers-powerful-advances-in-sca-compliance-testing-198487251.html) | prnewswire.com | reported |
| [SDR'11, Ezick](https://www.wirelessinnovation.org/assets/Proceedings/2011/2011-7d-ezick.pdf) | www.wirelessinnovation.org | reported |
| [vistology.com/sca-pass](https://vistology.com/sca-pass) | vistology.com | reported |
| [SBIR.gov](https://legacy.www.sbir.gov/node/1605911) | legacy.www.sbir.gov | reported |

**What are the known criticisms of SCA, the published overhead measurements, and the alternatives or complements?**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [MITRE: Strategies and Insights into SCA-Compliant Waveform Application Development (DTIC)](https://apps.dtic.mil/sti/pdfs/AD1106911.pdf) | apps.dtic.mil | reported |
| [MITRE publication page](https://mitre.org/news-insights/publication/strategies-and-insights-sca-compliant-waveform-application-development) | mitre.org | reported |
| [IEEE 5470783: Predictability of inter-component latency in an SCA OE](https://ieeexplore.ieee.org/document/5470783/) | ieeexplore.ieee.org | reported |
| [SDR'06, Balister et al.](https://winnforum.org/wp-content/uploads/WInnForum/Proceedings/2006/sdr06-1.1-4-balister.pdf) | winnforum.org | reported |
| [Scribd copy of SDR challenges survey](https://www.scribd.com/document/55264935/sdr) | www.scribd.com | reported |
| [NASA NTRS 20070022413](https://ntrs.nasa.gov/api/citations/20070022413/downloads/20070022413.pdf) | ntrs.nasa.gov | reported |
| [Cheng et al., WInnComm-Europe 2017](https://winnforum.org/wp-content/uploads/WInnForum/Proceedings/2017Europe/cheng%20paper%20rev.pdf) | winnforum.org | reported |
| [ResearchGate](https://www.researchgate.net/publication/317549118_Can_SCA_41_Replace_STRS_in_Space_Applications) | www.researchgate.net | reported |
| [militaryembedded.com](https://militaryembedded.com/comms/sdr/sca-based-vision-reality-current-status) | militaryembedded.com | reported |
| [NASA-STD-4009A w/Chg 1](https://standards.nasa.gov/sites/default/files/standards/NASA/w/Change-1/1/nasa-std-4009a_w-chg_1.pdf) | standards.nasa.gov | reported |
| [STRS FAQ](https://strs.grc.nasa.gov/?p=2069) | strs.grc.nasa.gov | reported |
| [STRS TechPort closeout](https://ntrs.nasa.gov/api/citations/20210024759/downloads/STRS_TechPort_Closeout.pdf) | ntrs.nasa.gov | reported |
| [OpenCPI Platform Development Guide](https://opencpi.github.io/OpenCPI_Platform_Development.pdf) | opencpi.github.io | reported |
| [OpenCPI HDL Development Guide](https://opencpi.github.io/OpenCPI_HDL_Development.pdf) | opencpi.github.io | reported |
| [OpenCPI list: ZynqMP support](https://lists.ettus.com/empathy/thread/T53JK3WM4UXW5BXZK3SQ2AGDFTB6FLGJ) | lists.ettus.com | reported |
| [OpenCPI list: ZRF8 RFDC](https://lists.ettus.com/empathy/thread/XVSQAYG6YBHDK6IG65FZGQVYIAZ5AKAQ) | lists.ettus.com | reported |
| [Electronic Specifier](https://electronicspecifier.com/fpgas/opencpi-for-heterogeneous-embedded-computing-of-mission-critical-applications) | electronicspecifier.com | reported |
| [AMD UG1186](https://docs.amd.com/api/khub/documents/6CML9jovMBH~GGTLzIuHgw/content) | docs.amd.com | reported |
| [MathWorks: Multiprocessor Execution](https://au.mathworks.com/help/soc/ug/multiprocessor-execution.html) | au.mathworks.com | reported |
| [MATLAB Answers](https://www.mathworks.com/matlabcentral/answers/2180480-how-is-soc-blockset-working-with-cortex-r5-processor-on-zcu111) | www.mathworks.com | reported |
| [US 6,691,298 family](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/6691298) | image-ppubs.uspto.gov | reported |

**Does any existing product or research project (2020-2026) match the proposed concept, including LLM/AI-assisted generation, and what would be new?**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [ResearchGate 385972664](https://www.researchgate.net/publication/385972664_A_Model-Driven_Development_Framework_for_Satellite_On-Board_Software) | www.researchgate.net | reported |
| [Analog Dialogue: Model-Based Design for SDR, part 1](https://www.analog.com/en/resources/analog-dialogue/articles/using-model-based-design-sdr-1.html) | www.analog.com | reported |
| [MathWorks SoC Blockset HW/SW co-design](https://ch.mathworks.com/help/soc/ug/hardware-software-co-design-overview.html) | ch.mathworks.com | reported |
| [arXiv 2307.07319](https://arxiv.org/abs/2307.07319v2) | arxiv.org | reported |
| [GRCon 2025, Paul David](https://pubs.gnuradio.org/index.php/grcon/article/download/155/133) | pubs.gnuradio.org | reported |
| [arXiv 2606.01862](https://arxiv.org/html/2606.01862) | arxiv.org | reported |
| [arXiv 2612.21219, "Think Outside the Blocks"](https://arxiv.org/html/2612.21219) | arxiv.org | reported |
| [arXiv 2611.09418, DeepRadio](https://arxiv.org/html/2611.09418v1) | arxiv.org | reported |

### N2. Heterogeneous SoC integration

File `heterogeneous_soc_integration.md`: 154 sources, 22 verified, 132 reported.

**AMP on these SoCs: OpenAMP, RPMsg, virtio, libmetal, remoteproc; status, measured performance, and alternatives**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [OpenAMP/open-amp README](https://github.com/OpenAMP/open-amp) | github.com | verified |
| [OpenAMP/open-amp releases](https://github.com/OpenAMP/open-amp/releases) | github.com | verified |
| [newreleases.io: libmetal v2026.04.0](https://newreleases.io/project/github/OpenAMP/libmetal/release/v2026.04.0) | newreleases.io | reported |
| [openamp-docs rpmsg_protocol.rst](https://github.com/OpenAMP/openamp-docs/blob/main/protocol_details/rpmsg_protocol.rst) | github.com | verified |
| [openamp-docs rpmsg.rst](https://github.com/OpenAMP/openamp-docs/blob/main/protocol_details/rpmsg.rst) | github.com | verified |
| [Linux Documentation/staging/rpmsg.rst](https://github.com/torvalds/linux/blob/master/Documentation/staging/rpmsg.rst) | github.com | verified |
| [UG1186: Introduction to the New Upstream remoteproc Driver](https://docs.amd.com/r/en-US/ug1186-zynq-openamp-gsg/Introduction-to-the-New-Upstream-remoteproc-Driver) | docs.amd.com | reported |
| [UG1186: YAML Structure and Field Reference](https://docs.amd.com/r/en-US/ug1186-zynq-openamp-gsg/YAML-Structure-and-Field-Reference) | docs.amd.com | reported |
| [Xilinx Wiki: RPMsg in Linux and OpenAMP Project](https://xilinx-wiki.atlassian.net/wiki/spaces/A/pages/2423717889/RPMsg+in+Linux+and+OpenAMP+Project) | xilinx-wiki.atlassian.net | reported |
| [Xilinx Wiki: OpenAMP](https://xilinx-wiki.atlassian.net/wiki/spaces/A/pages/18841718) | xilinx-wiki.atlassian.net | reported |
| [UG1186 2026.1: Create and Build OpenAMP Applications in Vitis Unified IDE](https://docs.amd.com/r/en-US/ug1186-zynq-openamp-gsg/Create-and-Build-OpenAMP-Applications-in-Vitis-Unified-IDE) | docs.amd.com | reported |
| [Lopper Step 4](https://docs.amd.com/r/en-US/ug1186-zynq-openamp-gsg/Lopper-Step-4-Zephyr-Domain-Formatting) | docs.amd.com | reported |
| [Deprecated Platforms](https://docs.amd.com/r/en-US/ug1186-zynq-openamp-gsg/Deprecated-Platforms-for-OpenAMP) | docs.amd.com | reported |
| [UG1186: AMD Libmetal AMP Demo](https://docs.amd.com/r/en-US/ug1186-zynq-openamp-gsg/AMD-Libmetal-AMP-Demo) | docs.amd.com | reported |
| [Zephyr 4.4 announcement](https://www.zephyrproject.org/zephyr-rtos-4-4-now-available-wireguard-wi-fi-direct-openrisc-and-more/) | www.zephyrproject.org | reported |
| [Zephyr release notes 4.4](https://docs.zephyrproject.org/latest/releases/release-notes-4.4.html) | docs.zephyrproject.org | reported |
| [Zephyr: AMD Versal RPU Cortex-R5](https://docs.zephyrproject.org/latest/boards/amd/versal_rpu/doc/index.html) | docs.zephyrproject.org | reported |
| [Zephyr ipc_service.rst](https://github.com/zephyrproject-rtos/zephyr/blob/main/doc/services/ipc/ipc_service/ipc_service.rst) | github.com | verified |
| [AMD What's New 2025.1](https://www.amd.com/en/products/software/adaptive-socs-and-fpgas/embedded-software/whats-new.html) | www.amd.com | reported |
| [2025.2 Release Notes for Open Source Components](https://xilinx-wiki.atlassian.net/wiki/spaces/A/pages/3456466945/2025.2+Release+Notes+for+Open+Source+Components) | xilinx-wiki.atlassian.net | reported |
| [EDF: Zephyr Processor Support](https://edf.docs.amd.com/en/latest/zephyr/zephyr-processor-support.html) | edf.docs.amd.com | reported |
| [Vitis 2026.2 What's New](https://www.amd.com/en/products/software/adaptive-socs-and-fpgas/vitis/vitis-whats-new/vitis-2026-2.html) | www.amd.com | reported |
| [EDF: Zephyr OpenAMP RPU Firmware Demo](https://edf.docs.amd.com/en/latest/discovery/openamp-rpu-firmware-demo-zephyr.html) | edf.docs.amd.com | reported |
| [arXiv 2209.15601, "Design and analysis of digital communication within an SoC-based control system for trapped-ion quantum computing"](https://arxiv.org/pdf/2209.15601) | arxiv.org | reported |
| [arXiv 2404.10619](https://arxiv.org/pdf/2404.10619) | arxiv.org | reported |
| [OASIcs.NG-RES.2025.2, "Low-Latency Real-Time Applications on Heterogeneous MPSoCs"](https://drops.dagstuhl.de/entities/document/10.4230/OASIcs.NG-RES.2025.2) | drops.dagstuhl.de | reported |
| [MDPI Electronics 13(9):1626](https://mdpi.com/2079-9292/13/9/1626) | mdpi.com | reported |
| [Xen Project blog](https://xenproject.org/?p=11669) | xenproject.org | reported |
| [arXiv 1705.06932, "Look Mum, no VM Exits! (Almost)"](https://arxiv.org/pdf/1705.06932) | arxiv.org | reported |
| [arXiv 2303.11186](https://www.arxiv.org/pdf/2303.11186) | www.arxiv.org | reported |
| [Phoronix](https://phoronix.com/news/Linux-6.12-Does-Real-Time) | phoronix.com | reported |
| [kernelnewbies Linux 6.12](https://kernelnewbies.org/Linux_6.12) | kernelnewbies.org | reported |
| [bao-project/bao-hypervisor](https://github.com/bao-project/bao-hypervisor) | github.com | verified |
| [ikwzm/udmabuf](https://github.com/ikwzm/udmabuf) | github.com | verified |
| [Xilinx Wiki: Linux DMA From User Space](https://xilinx-wiki.atlassian.net/wiki/spaces/A/pages/18842418/Linux+DMA+From+User+Space) | xilinx-wiki.atlassian.net | reported |
| [xilinx_axidma (fork)](https://github.com/corna/xilinx_axidma) | github.com | verified |
| [polarfire-soc-documentation: amp.md](https://github.com/polarfire-soc/polarfire-soc-documentation/blob/master/applications-and-demos/asymmetric-multiprocessing/amp.md) | github.com | verified |
| [polarfire-soc-documentation: ihc.md](https://github.com/polarfire-soc/polarfire-soc-documentation/blob/master/applications-and-demos/asymmetric-multiprocessing/ihc.md) | github.com | verified |
| [Microchip: PolarFire SoC AMP](https://www.microchip.com/en-us/products/fpgas-and-plds/system-on-chip-fpgas/polarfire-soc-fpgas/asymmetric-multiprocessing) | www.microchip.com | reported |
| [Zephyr: Agilex 5 SoC FPGA Development Kit](https://docs.zephyrproject.org/latest/boards/intel/socfpga/agilex5_socdk/doc/index.html) | docs.zephyrproject.org | reported |
| [Agilex 5 HPS Booting User Guide](https://www.intel.com/content/www/us/en/docs/programmable/813762/25-1/operating-system-35970.html) | www.intel.com | reported |

**System Device Tree, Lopper, and how current AMD tools describe multi-domain systems; what can be scripted or generated**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [OpenAMP docs: Lopper/SDT specification, chapter 1](https://openamp.readthedocs.io/en/latest/lopper/specification/source/chapter1-introduction.html) | openamp.readthedocs.io | reported |
| [OpenAMP docs: Lopper intro](https://openamp.readthedocs.io/en/latest/tools/lopper_intro.html) | openamp.readthedocs.io | reported |
| [OpenAMP docs: Lopper spec chapter 7 (domains YAML)](https://openamp.readthedocs.io/en/latest/lopper/specification/source/chapter7-domains-yaml.html) | openamp.readthedocs.io | reported |
| [OpenAMP docs: Lopper spec chapter 5 (remoteproc)](https://openamp.readthedocs.io/en/latest/lopper/specification/source/chapter5-remoteproc.html) | openamp.readthedocs.io | reported |
| [OpenAMP docs: Lopper OpenAMP demo](https://openamp.readthedocs.io/en/latest/lopper/demos/openamp/README.html) | openamp.readthedocs.io | reported |
| [devicetree-org/lopper](https://github.com/devicetree-org/lopper) | github.com | verified |
| [EDF docs: Overview of Lopper](https://edf.docs.amd.com/en/latest/shel/overview-of-lopper.html) | edf.docs.amd.com | reported |
| [EDF docs: Understanding System Device Tree vs Device Tree](https://edf.docs.amd.com/en/latest/shel/understanding-system-device-tree-vs-device-tree.html) | edf.docs.amd.com | reported |
| [OpenAMP docs: Lopper AMD Zephyr Cortex-R52](https://openamp.readthedocs.io/en/latest/lopper/docs/amd/zephyr/source/cortex-r52/index.html) | openamp.readthedocs.io | reported |
| [Xilinx/system-device-tree-xlnx](https://github.com/Xilinx/system-device-tree-xlnx) | github.com | verified |
| [UG1647: Generating a System Device Tree Using SDTGen](https://docs.amd.com/r/en-US/ug1647-porting-embeddedsw-components/Generating-a-System-Device-Tree-Using-SDTGen) | docs.amd.com | reported |
| [XD260 Vitis Tutorials: System Device Tree (SDT)](https://docs.amd.com/r/en-US/Vitis-Tutorials-Embedded-Software/System-Device-Tree-SDT) | docs.amd.com | reported |
| [UG1400 2026.1: XSCT to Python API Migration](https://docs.amd.com/r/en-US/ug1400-vitis-embedded/XSCT-to-Python-API-Migration) | docs.amd.com | reported |
| [EDF docs: Understanding the Relationship Between SDTGen and XSCT](https://edf.docs.amd.com/en/latest/shel/understanding-the-relationship-between-sdtgen-and-xsct.html) | edf.docs.amd.com | reported |
| [AMD: PetaLinux tools page](https://www.amd.com/en/products/software/adaptive-socs-and-fpgas/embedded-software/petalinux-sdk.html) | www.amd.com | reported |
| [AMD: Embedded software downloads / EDF access](https://www.amd.com/en/support/downloads/adaptive-socs-and-fpgas/embedded-software.html) | www.amd.com | reported |
| [Hackster: AMD FPGA tools 2025.1/2025.2 install](https://www.hackster.io/whitney-knitter/amd-fpga-tools-2025-1-2025-2-install-on-ubuntu-24-04-4f5b60) | www.hackster.io | reported |
| [UG1137: AMD Embedded Development Framework](https://docs.amd.com/r/en-US/ug1137-zynq-ultrascale-mpsoc-swdev/AMD-Embedded-Development-Framework) | docs.amd.com | reported |
| [EDF docs: PetaLinux to EDF Migration Guide](https://edf.docs.amd.com/en/latest/petalinux-to-edf-migration-guide.html) | edf.docs.amd.com | reported |

**PS-PL interface patterns and register-map / interface generators**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [SystemRDL/PeakRDL](https://GitHub.com/SystemRDL/PeakRDL) | GitHub.com | reported |
| [SystemRDL/PeakRDL-regblock](https://github.com/SystemRDL/PeakRDL-regblock) | github.com | verified |
| [PeakRDL gallery](https://peakrdl.readthedocs.io/en/latest/gallery.html) | peakrdl.readthedocs.io | reported |
| [PyPI: peakrdl-regblock-vhdl](https://pypi.org/project/peakrdl-regblock-vhdl) | pypi.org | reported |
| [PeakRDL-cheader docs](https://peakrdl-cheader.readthedocs.io/) | peakrdl-cheader.readthedocs.io | reported |
| [PeakRDL-ipxact importer docs](https://peakrdl-ipxact.readthedocs.io/en/latest/importer.html) | peakrdl-ipxact.readthedocs.io | reported |
| [Accellera SystemRDL 2.0](https://accellera.org/images/downloads/standards/systemrdl/SystemRDL_2.0_Jan2018.pdf) | accellera.org | reported |
| [hdl-registers/hdl-registers](https://github.com/hdl-registers/hdl-registers) | github.com | verified |
| [CERN FDF 2025 cheby slides](https://indico.cern.ch/event/1467417/contributions/6393972/attachments/3071265/5433413/cheby-fdf2025.pdf) | indico.cern.ch | reported |
| [cheby GitLab](https://gitlab.cern.ch/andreda/cheby/-/tree/master) | gitlab.cern.ch | reported |
| [rggen/rggen](https://GitHub.com/rggen/rggen) | GitHub.com | reported |
| [Corsair docs](https://corsair.readthedocs.io/en/latest/introduction.html) | corsair.readthedocs.io | reported |
| [DeepWiki: LiteX CSR export formats](https://deepwiki.com/enjoy-digital/litex/12.2-csr-export-formats) | deepwiki.com | reported |
| [DeepWiki: LiteX device tree generation](https://deepwiki.com/enjoy-digital/litex/12.1-device-tree-generation) | deepwiki.com | reported |
| [LiteX wiki: CSR Bus](https://github.com/enjoy-digital/litex/wiki/CSR-Bus) | github.com | verified |
| [MathWorks: Streaming Data from Hardware to Software](https://www.mathworks.com/help/soc/ug/hwsw-stream.html) | www.mathworks.com | reported |
| [Analog Devices: JESD204B subclasses part 1](https://www.analog.com/en/resources/technical-articles/jesd204b-subclasses-part1-an-introduction-to-jesd204b-subclasses-and-deterministic-latency.html) | www.analog.com | reported |
| [TI DAC39RF10 datasheet](https://www.ti.com/document-viewer/DAC39RF10/datasheet/GUID-502D75EF-2B22-4130-AB03-BD44312A9340) | www.ti.com | reported |
| [TI ADC08DJ5200RF datasheet](https://ti.com/document-viewer/lit/html/SLVSEO1A/GUID-1D1A6C38-5628-4F87-BA7B-20DACC8D4EE8) | ti.com | reported |

**Existing heterogeneous component frameworks that already generate glue across CPU and FPGA**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [opencpi/opencpi on GitLab](https://gitlab.com/opencpi/opencpi) | gitlab.com | verified |
| [OpenCPI LICENSE.txt](https://gitlab.com/opencpi/opencpi/-/raw/develop/LICENSE.txt) | gitlab.com | verified |
| [OpenCPI tags](https://gitlab.com/opencpi/opencpi/-/tags) | gitlab.com | verified |
| [OpenCPI v2.5.0-alpha.1 announcement](https://lists.ettus.com/empathy/thread/TXTN2UKP6AJ4XZHI7POW42HC7D3JXHOD) | lists.ettus.com | reported |
| [OpenCPI v2.5.0-beta.1 announcement](https://lists.ettus.com/empathy/thread/S6HGBJ4DE7UFCLLQR3CQYYOIRPZF742J) | lists.ettus.com | reported |
| [OpenCPI Application Development Guide](https://opencpi.github.io/OpenCPI_Application_Development.pdf) | opencpi.github.io | reported |
| [OpenCPI Component Development Guide](https://opencpi.github.io/OpenCPI_Component_Development.pdf) | opencpi.github.io | reported |
| [OpenCPI HDL Development Guide](https://opencpi.github.io/OpenCPI_HDL_Development.pdf) | opencpi.github.io | reported |
| [OpenCPI RCC Development Guide](https://opencpi.github.io/OpenCPI_RCC_Development.pdf) | opencpi.github.io | reported |
| [OpenCPI Platform Development Guide](https://opencpi.github.io/OpenCPI_Platform_Development.pdf) | opencpi.github.io | reported |
| [geontech/fins](https://github.com/geontech/fins) | github.com | verified |
| [ecosyste.ms entry for geontech/fins](https://awesome.ecosyste.ms/projects/github.com%2Fgeontech%2Ffins) | awesome.ecosyste.ms | reported |
| [UHD manual: RFNoC tools](https://uhd.readthedocs.io/en/latest/page_rfnoc_tools.html) | uhd.readthedocs.io | reported |
| [rfnoc_modtool man page](https://dyn.manpages.debian.org/testing/uhd-host/rfnoc_modtool.1.en.html) | dyn.manpages.debian.org | reported |
| [rfnoc_image_builder man page](https://man.archlinux.org/man/rfnoc_image_builder.1.en) | man.archlinux.org | reported |
| [usrp-users mailing list (UHD 4.7 changes)](https://go.mail-archive.com/usrp-users@lists.ettus.com/msg17251.html) | go.mail-archive.com | reported |
| [GNU Radio: First Release Candidate for GR4](https://www.gnuradio.org/news/2026-03-22-gr4-release-candidate-1/) | www.gnuradio.org | reported |
| [GNU Radio 4: Community Stewardship and the Road to 4.0](https://www.gnuradio.org/news/2026-05-21-gr4-community-stewardship/) | www.gnuradio.org | reported |
| [gnuradio.org](https://gnuradio.org/) | gnuradio.org | reported |
| [GNU Radio: How GR4 Can Transform Your SDR Workflows](https://www.gnuradio.org/news/2025-12-17-gr4-transform-sdr-workflows/) | www.gnuradio.org | reported |
| [Linux Foundation press release](https://www.linuxfoundation.org/press/ocudu-ecosystem-foundation-welcomes-gnu-radio-to-accelerate-open-source-wireless-innovation) | www.linuxfoundation.org | reported |
| [MathWorks: Interprocess Data Channel](https://www.mathworks.com/help/soc/ref/interprocessdatachannel.html) | www.mathworks.com | reported |
| [MathWorks: Memory Channel](https://it.mathworks.com/help/soc/ref/memorychannel.html) | it.mathworks.com | reported |
| [MATLAB Answers thread](https://www.mathworks.com/matlabcentral/answers/2184342-processor-algorithm-wrapper-not-triggered-on-zcu208-rfsoc-hardware) | www.mathworks.com | reported |
| [PYNQ v3.1 release announcement](https://discuss.pynq.io/t/pynq-v3-1-carlisle-release/8797) | discuss.pynq.io | reported |
| [PYNQ change log](https://pynq.readthedocs.io/en/v3.1/changelog.html) | pynq.readthedocs.io | reported |
| [RFSoC4x2 PYNQ v3.1 thread](https://discuss.pynq.io/t/rfsoc4x2-pynq-v3-1/8767) | discuss.pynq.io | reported |
| [OAI LDPC_OFFLOAD_SETUP.md (mirror)](https://git.yigid.dev/yigid/openairinterface5g/raw/commit/438de535fa54b00c0b11d745ac5e28b6d936df05/doc/LDPC_OFFLOAD_SETUP.md) | git.yigid.dev | reported |
| [EURECOM publication 6704](https://www.eurecom.fr/publication/6704/download/comsys-publi-6704.pdf) | www.eurecom.fr | reported |
| [arXiv 2605.07704](https://arxiv.org/abs/2605.07704) | arxiv.org | reported |
| [arXiv 2608.04338](https://arxiv.org/pdf/2608.04338) | arxiv.org | reported |
| [arXiv 2612.09502](https://arxiv.org/pdf/2612.09502) | arxiv.org | reported |

**SCA-specific hardware abstraction: MHAL, MOCB, and FPGA/DSP components in practice**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [MOCB API 1.1.5 (media.defense.gov)](https://media.defense.gov/2020/Feb/14/2002249799/-1/-1/1/API_1.1.5_20130626_MOCB.PDF) | media.defense.gov | reported |
| [MHAL API 3.0 (media.defense.gov)](https://media.defense.gov/2020/Feb/14/2002249809/-1/-1/1/API_3.0_20131002_MHAL_WITHERRATA%20(1).PDF) | media.defense.gov | reported |
| [PrismTech/Foster: SCA FPGA connectivity slides](https://winnf.memberclicks.net/assets/documents/SCA-Foster.pdf) | winnf.memberclicks.net | reported |
| [SDR'11 Europe presentation](https://www.wirelessinnovation.org/assets/Proceedings/2011Europe/2011-europe-6a-foster-presentation.pdf) | www.wirelessinnovation.org | reported |
| [Casalino, SDR'08](https://www.wirelessinnovation.org/assets/Proceedings/2008/sdr08-4.1-3-casalino.pdf) | www.wirelessinnovation.org | reported |
| [MITRE 06-0796](https://mitre.org/sites/default/files/pdf/06_0796.pdf) | mitre.org | reported |
| [PrismTech: Removing the Barriers to SCA 4.0 Adoption](https://www.slideshare.net/slideshow/sca4adoptionmay2013final/20862923) | www.slideshare.net | reported |
| [Military Embedded Systems: SCA-based SDRs](https://militaryembedded.com/articles/sca-based-vision-reality-current-status/) | militaryembedded.com | reported |
| [SCA 4.1 User's Guide](https://media.defense.gov/2020/Feb/13/2002249103/-1/-1/1/SCA4.1_USERS_GUIDE.PDF) | media.defense.gov | reported |
| [US patent 10,015,087](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/10015087) | image-ppubs.uspto.gov | reported |

**Telecom split and interface standards as layer-boundary contracts (FAPI/nFAPI, O-RAN 7.2x, eCPRI, AAL, JESD204)**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [SCF: 5G FAPI PHY API specification (scf.io/doc/222)](https://scf.io/doc/222) | scf.io | reported |
| [SCF: publication of 5G FAPI Version 10](https://www.smallcellforum.org/?p=23847) | www.smallcellforum.org | reported |
| [SCF blog](https://www.smallcellforum.org/blog/scf-releases-new-fapi-specification-to-provision-l1-socs-with-m-plane-for-7-2x-open-fronthaul/) | www.smallcellforum.org | reported |
| [NVIDIA Aerial: FAPI message details](https://docs.nvidia.com/aerial/cuda-accelerated-ran/latest/cubb/cubb_integration_guide/scf_fapi/message_details.html) | docs.nvidia.com | reported |
| [NVIDIA Aerial: PHY RAN App](https://docs.nvidia.com/aerial/framework/latest/api/ran/runtime/phy_ran_app.html) | docs.nvidia.com | reported |
| [SCF082 nFAPI and FAPI specifications (copy)](https://es.scribd.com/document/385883797/SCF082-nFAPI-and-FAPI-specifications-pdf) | es.scribd.com | reported |
| [arXiv 2202.01032, "Understanding O-RAN"](https://arxiv.org/pdf/2202.01032) | arxiv.org | reported |
| [arXiv 2512.02398, "ProtO-RU"](https://arxiv.org/pdf/2512.02398) | arxiv.org | reported |
| [ETSI TS 103 859 v7.0.2](https://www.etsi.org/deliver/etsi_TS/103800_103899/103859/07.00.02_60/ts_103859v070002p.pdf) | www.etsi.org | reported |
| [Renesas, ATIS WSTS 2023 slides](https://wsts.atis.org/wp-content/uploads/2023/02/Greg-Armstrong_ORAN-Fundamentals.pdf) | wsts.atis.org | reported |
| [Intel O-RAN FPGA IP User Guide](https://intel.com/content/www/us/en/docs/programmable/683238) | intel.com | reported |
| [arXiv 2305.09588, "Hardware Acceleration for Open Radio Access Networks: A Contemporary Overview"](https://arxiv.org/pdf/2305.09588) | arxiv.org | reported |

**RTOS options and OS abstraction layers a generator could target once**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [Zephyr releases](https://docs.zephyrproject.org/latest/releases/index.html) | docs.zephyrproject.org | reported |
| [threadx.io FAQ](https://threadx.io/faq/) | threadx.io | reported |
| [Eclipse ThreadX project](https://projects.eclipse.org/node/28988) | projects.eclipse.org | reported |
| [Eclipse threadx mailing list index](https://www.eclipse.org/lists/threadx/maillist.html) | www.eclipse.org | reported |
| [RTEMS 6.1 released](https://rtems.org/news/2025-01-22-rtems-6-1-released) | rtems.org | reported |
| [RTEMS: Xilinx ZynqMP RPU BSP](https://docs.rtems.org/docs/6.1/user/bsps/arm/xilinx-zynqmp-rpu.html) | docs.rtems.org | reported |
| [RTEMS users forum](https://users.rtems.org/t/is-zynq-mp-supported-by-rtems-6-1/261) | users.rtems.org | reported |
| [seL4 Microkit supported platforms](https://docs.sel4.systems/projects/microkit/platforms.html) | docs.sel4.systems | reported |
| [seL4 docs: ZCU102](https://docs.sel4.systems/Hardware/ZCU102.html) | docs.sel4.systems | reported |
| [DornerWorks blog](https://www.dornerworks.com/blog/sel4-xilinx-zynq-mpsoc-hardware-security/) | www.dornerworks.com | reported |
| [Arm CMSIS-RTOS2 documentation](https://arm-software.github.io/CMSIS_6/main/RTOS2/index.html) | arm-software.github.io | reported |
| [Zephyr: CMSIS RTOS v2](https://docs.zephyrproject.org/latest/services/portability/cmsis_rtos_v2.html) | docs.zephyrproject.org | reported |
| [ST: CMSIS-RTOS ThreadX wrapper README](https://github.com/STMicroelectronics/stm32_mw_cmsis_rtos_tx/blob/main/README.md) | github.com | verified |
| [Infineon abstraction-rtos](https://github.com/Infineon/abstraction-rtos) | github.com | verified |
| [Microchip Harmony OSAL](https://onlinedocs.microchip.com/oxy/GUID-EDFB1AB8-CD6B-446F-8E25-F2167287A1AF-en-US-5/GUID-118E76FF-5979-4BAE-91EF-DAE151474BB8.html) | onlinedocs.microchip.com | reported |
| [Pigweed OS abstraction layers](https://pigweed.googlesource.com/pigweed/pigweed/+/38f20f79f3bbc166c08f883755e99366cacb39ea/docs/os_abstraction_layers.rst) | pigweed.googlesource.com | reported |

**The hard problems and how mature frameworks handle them**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [ST wiki (STM32MPU)](https://wiki.st.com/stm32mpu/index.php?curid=5202) | wiki.st.com | reported |
| [TI E2E: AM6548 cache coherency between A53 and R5F](https://e2e.ti.com/support/processors/f/processors-forum/987041/am6548-cache-coherency-between-a53-and-r5f-for-ddr-msmc-sram) | e2e.ti.com | reported |
| [TI E2E: AM64x data consistency between R5 and A53 shared memory](https://e2e.ti.com/support/processors-group/processors/f/processors-forum/1454876/processor-sdk-am64x-am64x-how-to-solve-the-data-consistency-problem-between-r5-and-a53-shared-memory) | e2e.ti.com | reported |
| [BeagleBoard forum thread](https://forum.beagleboard.org/t/beagley-ai-am67a-zephyr-openamp-rpmsg-hangs-at-rproc-virtio-wait-remote-ready-on-mcu-r5f/44216) | forum.beagleboard.org | reported |
| [NXP community thread](https://community.nxp.com/t5/i-MX-Processors/RPMsg-vqueue-vring-shared-memory-overhead-and-data-buffers/m-p/832934) | community.nxp.com | reported |

### N3. Code generation and static memory

File `codegen_and_static_memory.md`: 151 sources, 38 verified, 113 reported.

**Closest analogue frameworks: status in 2026, what is generated, how user code is kept separate**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [F Prime news](https://fprime.jpl.nasa.gov/news/2025/08/07/f-prime-v400-released) | fprime.jpl.nasa.gov | reported |
| [nasa/fprime releases](https://github.com/nasa/fprime/releases) | github.com | verified |
| [nasa/fpp releases](https://github.com/nasa/fpp/releases) | github.com | verified |
| [F Prime autocoded functions](https://fprime.jpl.nasa.gov/latest/docs/user-manual/framework/autocoded-functions) | fprime.jpl.nasa.gov | reported |
| [F Prime math-component tutorial](https://fprime-community.github.io/fprime-tutorial-math-component/docs/creating-components-1.html) | fprime-community.github.io | reported |
| [F Prime memory-allocation guide](https://github.com/nasa/fprime/blob/devel/docs/user-manual/framework/memory-management/memory-allocation.md) | github.com | verified |
| [nasa/cFS releases](https://github.com/nasa/cFS/releases) | github.com | verified |
| [NASA cFS page](https://etd.gsfc.nasa.gov/capabilities/core-flight-system/) | etd.gsfc.nasa.gov | reported |
| [QuantumLeaps/qpc releases](https://github.com/QuantumLeaps/qpc/releases) | github.com | verified |
| [QuantumLeaps/qpc](https://github.com/QuantumLeaps/qpc) | github.com | verified |
| [QuantumLeaps/qm](https://github.com/QuantumLeaps/qm) | github.com | verified |
| [QM history](https://www.state-machine.com/qm/history.html) | www.state-machine.com | reported |
| [QM licence](https://state-machine.com/qm/license.html) | state-machine.com | reported |
| [QP/C QMPool reference](https://state-machine.com/qpc/struct_q_m_pool.html) | state-machine.com | reported |
| [QP/C++ qf_mem source](https://www.state-machine.com/qpcpp/qf__mem_8cpp_source.html) | www.state-machine.com | reported |
| [CP release overview](https://www.autosar.org/fileadmin/standards/R25-11/CP/AUTOSAR_CP_TR_ReleaseOverview.pdf) | www.autosar.org | reported |
| [R25-11 available](https://www.autosar.org/news-events/detail/release-r25-11-is-now-available) | www.autosar.org | reported |
| [ARXML serialization rules](https://www.autosar.org/fileadmin/standards/R25-11/FO/AUTOSAR_FO_TPS_ARXMLSerializationRules.pdf) | www.autosar.org | reported |
| [CP methodology](https://www.autosar.org/fileadmin/standards/R25-11/CP/AUTOSAR_CP_TR_Methodology.pdf) | www.autosar.org | reported |
| [Lyrical Luth release page](https://docs.ros.org/en/lyrical/Releases/Release-Lyrical-Luth.html) | docs.ros.org | reported |
| [release announcement](https://discourse.openrobotics.org/t/ros-2-lyrical-luth-released/55021) | discourse.openrobotics.org | reported |
| [zephyr releases](https://github.com/zephyrproject-rtos/zephyr/releases) | github.com | verified |
| [Zephyr 4.4 release notes](https://docs.zephyrproject.org/latest/releases/release-notes-4.4.html) | docs.zephyrproject.org | reported |
| [ST forum: lost all code](https://community.st.com/stm32cubemx-mcus-29/i-lost-all-my-code-after-regeneration-using-cubemx-29195) | community.st.com | reported |
| [ST forum: 1.14.1 deletes user block](https://community.st.com/stm32cubeide-mcus-28/stm32cubeide-1-14-1-deletes-code-from-user-code-begin-end-block-128537) | community.st.com | reported |
| [ST forum: avoiding removal](https://community.st.com/stm32cubemx-mcus-29/avoiding-cubemx-to-remove-user-changes-to-original-code-154880) | community.st.com | reported |
| [Capella 7.0.0 review](https://projects.eclipse.org/projects/polarsys.capella/releases/7.0.0/review) | projects.eclipse.org | reported |
| [Capella metrics](https://metrics.eclipse.org/projects/polarsys.capella/) | metrics.eclipse.org | reported |
| [Papyrus 7.0.0](https://projects.eclipse.org/projects/modeling.mdt.papyrus/releases/7.0.0/review) | projects.eclipse.org | reported |
| [Papyrus Designer code generation](https://gitlab.eclipse.org/eclipse/papyrus/org.eclipse.papyrus-designer/-/wikis/code-generation) | gitlab.eclipse.org | reported |
| [OpenAADL/ocarina](https://github.com/OpenAADL/ocarina) | github.com | verified |
| [SysML-v2-Release](https://github.com/Systems-Modeling/SysML-v2-Release) | github.com | verified |
| [OMG press release](https://www.omg.org/news/releases/pr2025/07-21-25.htm) | www.omg.org | reported |
| [Ansys SAM 2026 R1](https://www.ansys.com/blog/advancing-mbse-ansys-sam-2026-r1) | www.ansys.com | reported |
| [No Magic 2026x Refresh1](https://docs.nomagic.com/VN/2026x-refresh1/sysml-v2-plugin-314180114.html) | docs.nomagic.com | reported |
| [Sparx SysML v2](https://sparxsystems.com/mbse/sysml2/) | sparxsystems.com | reported |
| [OMG tool list](https://www.omg.org/sysml/sysmlv2/sysml-tool/) | www.omg.org | reported |
| [OpenSysML](https://pkg.go.dev/github.com/Open-MBEE/OpenSysML) | pkg.go.dev | reported |
| [sysml-v2-parser changelog](https://docs.rs/crate/sysml-v2-parser/latest/source/CHANGELOG.md) | docs.rs | reported |
| [eclipse-syson/syson](https://github.com/eclipse-syson/syson) | github.com | verified |
| [franca/franca](https://github.com/franca/franca) | github.com | verified |
| [lingua-franca releases](https://github.com/lf-lang/lingua-franca/releases) | github.com | verified |
| [lf-lang/lingua-franca](https://github.com/lf-lang/lingua-franca) | github.com | verified |
| [lf-lang/reactor-uc](https://github.com/lf-lang/reactor-uc) | github.com | verified |
| [cfaed publication](https://cfaed.tu-dresden.de/publications?pubId=3912) | cfaed.tu-dresden.de | reported |

**Separating generated code from hand-written code**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [Fowler: Generation Gap](https://www.martinfowler.com/dslCatalog/generationGap.html) | www.martinfowler.com | reported |
| [InfoQ: MDD best practices](https://www.infoq.com/articles/model-driven-dev-best-practices/) | www.infoq.com | reported |
| [xtext-protected-regions README](https://github.com/danieldietrich/xtext-protected-regions/blob/master/README.textile) | github.com | reported |
| [eclipsedriven blog](https://eclipsedriven.blogspot.com/2011/10/generation-gap-pattern-vs-protected.html) | eclipsedriven.blogspot.com | reported |
| [Eclipse forum thread](https://www.eclipse.org/forums/index.php/t/1086174/) | www.eclipse.org | reported |

**Single source of truth: textual DSL, JSON/YAML with schema, XML, or SysML v2; tooling in 2026**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [langium releases](https://github.com/eclipse-langium/langium/releases) | github.com | verified |
| [TypeFox: Langium 4.0](https://www.typefox.io/blog/langium-release-4.0/) | www.typefox.io | reported |
| [TypeFox: Xtext, Langium, what next](https://www.typefox.io/blog/xtext-langium-what-next/) | www.typefox.io | reported |
| [TypeFox blog feed](https://www.typefox.io/blog/rss.xml) | www.typefox.io | reported |
| [Xtext release notes](https://eclipse.dev/Xtext/releasenotes.html) | eclipse.dev | reported |
| [typespec releases](https://github.com/microsoft/typespec/releases) | github.com | verified |
| [pkl releases](https://github.com/apple/pkl/releases) | github.com | verified |
| [cue releases](https://github.com/cue-lang/cue/releases) | github.com | verified |

**Visual editor technology in 2026**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [xyflow releases](https://github.com/xyflow/xyflow/releases) | github.com | verified |
| [React Flow attribution](https://reactflow.dev/attribution) | reactflow.dev | reported |
| [React Flow Pro](https://reactflow.dev/pro) | reactflow.dev | reported |
| [glsp releases](https://github.com/eclipse-glsp/glsp/releases) | github.com | verified |
| [Eclipse GLSP](https://www.eclipse.dev/glsp) | www.eclipse.dev | reported |
| [GLSP integrations](https://eclipse.dev/glsp/documentation/integrations/) | eclipse.dev | reported |
| [KCL paper](https://kclpure.kcl.ac.uk/ws/files/384851745/main.pdf) | kclpure.kcl.ac.uk | reported |
| [TU Wien thesis](https://repositum.tuwien.at/handle/20.500.12708/197412) | repositum.tuwien.at | reported |
| [EMF Cloud Langium approach](https://eclipse.dev/emfcloud/documentation/langiumapproach/) | eclipse.dev | reported |
| [eclipse-sirius/sirius-web](https://github.com/eclipse-sirius/sirius-web) | github.com | verified |
| [Obeo: Sirius Web 2026.5 and 2026.7](https://blog.obeosoft.com/what-s-new-in-sirius-web-2026-5-and-2026-7) | blog.obeosoft.com | reported |
| [Sirius Web 2026.7.0 notes](https://docs.obeosoft.com/sirius-web/release-notes/2026.7.0.html) | docs.obeosoft.com | reported |
| [Eclipse newsletter Feb 2026](https://newsroom.eclipse.org/eclipse-newsletter/2026/february/html) | newsroom.eclipse.org | reported |
| [theia releases](https://github.com/eclipse-theia/theia/releases) | github.com | verified |
| [tauri releases](https://github.com/tauri-apps/tauri/releases) | github.com | verified |
| [tldraw LICENSE.md](https://github.com/tldraw/tldraw/blob/main/LICENSE.md) | github.com | verified |
| [JointJS pricing](https://www.jointjs.com/pricing) | www.jointjs.com | reported |
| [JointJS licensing](https://www.jointjs.com/license) | www.jointjs.com | reported |

**What safety and coding standards say about dynamic memory**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [Polyspace: MISRA C:2025 Dir 4.12](https://www.mathworks.com/help/bugfinder/ref/misrac2025d4.12.html) | www.mathworks.com | reported |
| [Polyspace: MISRA C:2025 Rule 21.3](https://www.mathworks.com/help/bugfinder/ref/misrac2025rule21.3.html) | www.mathworks.com | reported |
| [Polyspace: MISRA C:2023 Dir 4.12](https://www.mathworks.com/help/bugfinder/ref/misrac2023d4.12.html) | www.mathworks.com | reported |
| [Polyspace: MISRA C:2012 Rule 21.3](https://www.mathworks.com/help/bugfinder/ref/misrac2012rule21.3.html) | www.mathworks.com | reported |
| [Polyspace: MISRA C++:2023 Rule 21.6.1](https://www.mathworks.com/help/bugfinder/ref/misrac2023rule21.6.1.html) | www.mathworks.com | reported |
| [Sonar: M23_225](https://rules.sonarsource.com/cpp/tag/misra-advisory/M23_225) | rules.sonarsource.com | reported |
| [Polyspace: MISRA C++:2023 Rule 21.6.2](https://au.mathworks.com/help/bugfinder/ref/misrac2023rule21.6.2.html) | au.mathworks.com | reported |
| [Polyspace: A18-5-1](https://de.mathworks.com/help/bugfinder/ref/autosarc14rulea1851.html) | de.mathworks.com | reported |
| [Polyspace: A18-5-5](https://www.mathworks.com/help/bugfinder/ref/autosarc14rulea1855.html) | www.mathworks.com | reported |
| [A18-5-5 mirror](https://sbmueller.github.io/autosar_cpp_guidelines/A18-5-5.html) | sbmueller.github.io | reported |
| [Holzmann, Power of Ten](https://www.cs.otago.ac.nz/cosc345/resources/nasa-10-rules.pdf) | www.cs.otago.ac.nz | reported |
| [summary of JSF AV 206](https://aafeijoo.github.io/source/code/2015/03/10/memory-allocation-safety-critical.html) | aafeijoo.github.io | reported |
| [AdaCore DYN04](https://learn.adacore.com/courses/Guidelines_for_Safe_and_Secure_Ada_SPARK/chapters/guidelines/dynamic_storage_management/dyn04_minimal_dynamic_allocation_policy.html) | learn.adacore.com | reported |

**Static memory pool designs in C and reference implementations**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [Zephyr slabs.rst](https://github.com/zephyrproject-rtos/zephyr/blob/main/doc/kernel/memory_management/slabs.rst) | github.com | verified |
| [FreeRTOS forum: converting to static](https://forums.freertos.org/t/steps-to-convert-a-dynamic-allocation-build-into-a-static-allocation-build/19931) | forums.freertos.org | reported |
| [FreeRTOS forum: complete static application](https://forums.freertos.org/t/i-cannot-build-a-complete-static-application-bug-or-feature/9553) | forums.freertos.org | reported |
| [xTaskCreateStatic](https://FreeRTOS.org/xTaskCreateStatic.html) | FreeRTOS.org | reported |
| [FreeRTOS static allocation demo](https://freertos.org/Documentation/02-Kernel/02-Kernel-features/09-Memory-management/04-Static-allocation-demo) | freertos.org | reported |
| [ThreadX tx_block_allocate.c](https://github.com/eclipse-threadx/threadx/blob/master/common/src/tx_block_allocate.c) | github.com | verified |
| [QP/C++ QMPool](https://state-machine.com/qpcpp/class_q_p_1_1_q_m_pool.html) | state-machine.com | reported |
| [BufferManager SDD](https://fprime.jpl.nasa.gov/devel/Svc/BufferManager/docs/sdd) | fprime.jpl.nasa.gov | reported |
| [F Prime buffer pool guide](https://fprime.jpl.nasa.gov/devel/docs/user-manual/framework/memory-management/buffer-pool) | fprime.jpl.nasa.gov | reported |
| [lwIP opt.h](https://github.com/lwip-tcpip/lwip/blob/master/src/include/lwip/opt.h) | github.com | verified |
| [DPDK mempool guide](https://github.com/DPDK/dpdk/blob/main/doc/guides/prog_guide/mempool_lib.rst) | github.com | verified |
| [picolibc build.md](https://github.com/picolibc/picolibc/blob/main/doc/build.md) | github.com | verified |

**C++ approach: std::pmr, fixed-capacity containers, C++23/26, alternatives, toolchains**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [null_memory_resource](https://www.fi.muni.cz/~xvaclav/cppreference/en/cpp/memory/null_memory_resource.html) | www.fi.muni.cz | reported |
| [monotonic_buffer_resource](https://www.fi.muni.cz/~xvaclav/cppreference/en/cpp/memory/monotonic_buffer_resource.html) | www.fi.muni.cz | reported |
| [libstdc++ memory_resource source](https://gnu.googlesource.com/gcc/+/3ba1b0ac7ccbe7b01811302dc1d50dcdbd7dc2ac/libstdc++-v3/src/c++17/memory_resource.cc) | gnu.googlesource.com | reported |
| [C++ evolution podcast ep. 245](https://cppstd-evolution.pages.dev/episodes/245) | cppstd-evolution.pages.dev | reported |
| [O'Dwyer: allocator model](https://quuxplusone.github.io/blog/2023/06/02/not-so-quick-pmr) | quuxplusone.github.io | reported |
| [PVS-Studio article](https://pvs-studio.com/en/blog/posts/cpp/1212/) | pvs-studio.com | reported |
| [LWG 3637](https://wg21.link/lwg3637) | wg21.link | reported |
| [CppCon 2026 session](https://cppcon2026.sched.com/event/2RT66) | cppcon2026.sched.com | reported |
| [Sutter trip report March 2026](https://herbsutter.com/2026/03/) | herbsutter.com | reported |
| [The Register](https://theregister.com/2026/03/31/cplusplus26_approved/?td=rt-3a) | theregister.com | reported |
| [Wikipedia: C++26](https://en.wikipedia.org/wiki/C%2B%2B26) | en.wikipedia.org | reported |
| [cppreference: inplace_vector](https://www.cppreference.com/w/cpp/container/inplace_vector.html) | www.cppreference.com | reported |
| [isocpp: GCC 16.1](https://isocpp.org/blog/2026/04/gcc-16.1) | isocpp.org | reported |
| [GCC bug 120775](https://gcc.gnu.org/bugzilla/show_bug.cgi?id=120775) | gcc.gnu.org | reported |
| [libstdc++ list Sept 2026](https://gcc.gnu.org/pipermail/libstdc++/2026-September/067761.html) | gcc.gnu.org | reported |
| [libstdc++ list Oct 2026](https://gcc.gnu.org/pipermail/libstdc++/2026-October/068089.html) | gcc.gnu.org | reported |
| [libstdc++ list Nov 2026](https://gcc.gnu.org/pipermail/libstdc++/2026-November/068297.html) | gcc.gnu.org | reported |
| [xPack release note](https://xpack-dev-tools.github.io/arm-none-eabi-gcc-xpack/blog/2026/03/03/arm-none-eabi-gcc-v15-2-1-1-1-released/) | xpack-dev-tools.github.io | reported |
| [Arm community post](https://community.arm.com/support-forums/f/compilers-and-libraries-forum/57653/xpack-gnu-arm-aarch64-embedded-gcc-v15-2-1-1-1-released) | community.arm.com | reported |
| [arm-toolchain releases](https://github.com/arm/arm-toolchain/releases) | github.com | verified |
| [ETL releases](https://github.com/ETLCPP/etl/releases) | github.com | verified |
| [ETL README](https://raw.githubusercontent.com/ETLCPP/etl/master/README.md) | raw.githubusercontent.com | reported |

**Enforcement: proving no heap use**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [MCU on Eclipse: no dynamic memory](https://mcuoneclipse.com/2022/11/06/how-to-make-sure-no-dynamic-memory-is-used/) | mcuoneclipse.com | reported |
| [Launchpad: own malloc](https://answers.launchpad.net/gcc-arm-embedded/+question/246548) | answers.launchpad.net | reported |
| [picolibc 2021 notes](https://www.keithp.com/picolibc/picolibc-2021-notes.pdf) | www.keithp.com | reported |
| [picolibc linking.md](https://sources.debian.org/src/picolibc/1.8.10-3/doc/linking.md) | sources.debian.org | reported |
| [Clang RealtimeSanitizer](https://clang.llvm.org/docs/RealtimeSanitizer.html) | clang.llvm.org | reported |
| [mlock(2)](https://man7.org/linux/man-pages/man2/mlock.2.html) | man7.org | reported |
| [Red Hat RT guide](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux_for_real_time/8/html/optimizing_rhel_8_for_real_time_for_low_latency_operation/assembly_using-mlock-system-calls-on-rhel-for-real-time_optimizing-rhel8-for-real-time-for-low-latency-operation) | docs.redhat.com | reported |
| [Linux Foundation RT wiki](https://wiki.linuxfoundation.org/realtime/documentation/howto/applications/memory/mlockall_globals_sample) | wiki.linuxfoundation.org | reported |
| [Intel forum report](https://community.intel.com/t5/Intel-oneAPI-Math-Kernel-Library/How-to-Ensure-Full-MKL-Initialization-and-Memory-Allocation/m-p/1741064) | community.intel.com | reported |

**Zero-copy message passing between components**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [iceoryx2 releases](https://github.com/eclipse-iceoryx/iceoryx2/releases) | github.com | verified |
| [eclipse-iceoryx/iceoryx2](https://github.com/eclipse-iceoryx/iceoryx2) | github.com | verified |
| [iceoryx2 book: no_std targets](https://ekxide.github.io/iceoryx2-book/main/how-to/build-for-nostd-targets.html) | ekxide.github.io | reported |
| [Feedly CVE entry](https://feedly.com/cve/CVE-2026-115232) | feedly.com | reported |
| [Cyclone DDS shared memory doc](https://github.com/eclipse-cyclonedds/cyclonedds/blob/master/docs/manual/shared_memory/shared_memory.rst) | github.com | verified |
| [eclipse-zenoh/zenoh-pico](https://github.com/eclipse-zenoh/zenoh-pico) | github.com | verified |
| [rmw_iceoryx2](https://github.com/ekxide/rmw_iceoryx2) | github.com | reported |

**Should Rust be offered as a generated target alongside C and C++?**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [CISA: memory safe roadmaps](https://www.cisa.gov/case-memory-safe-roadmaps) | www.cisa.gov | reported |
| [The New Stack](https://thenewstack.io/feds-critical-software-must-drop-c-c-by-2026-or-face-risk/) | thenewstack.io | reported |
| [TechRepublic](https://techrepublic.com/article/cisa-fbi-memory-safety-recommendations) | techrepublic.com | reported |
| [CISA alert June 2025](https://www.cisa.gov/news-events/alerts/2025/06/24/new-guidance-released-reducing-memory-related-vulnerabilities) | www.cisa.gov | reported |
| [The Register](https://www.theregister.com/2025/12/04/rust_core_library_partly_polished/) | www.theregister.com | reported |
| [Ferrous Systems: libcore release](https://ferrous-systems.com/blog/ferrocene-libcore-news-release/) | ferrous-systems.com | reported |
| [Ferrous Systems: qualified Ferrocene](https://ferrous-systems.com/blog/officially-qualified-ferrocene/) | ferrous-systems.com | reported |
| [eeNews Europe](https://www.eenewseurope.com/en/ferrocene-26-02-0-automotive-core-certification) | www.eenewseurope.com | reported |
| [Arm partner catalogue](https://www.arm.com/partners/catalog/ferrous-systems-gmbh) | www.arm.com | reported |
| [embassy-rs/embassy](https://github.com/embassy-rs/embassy) | github.com | verified |
| [rust-embedded/heapless](https://github.com/rust-embedded/heapless) | github.com | verified |
| [Molloy: state of embedded Rust mid-2026](https://derekmolloy.ie/the-state-of-rust-for-embedded-development-in-mid-2026/) | derekmolloy.ie | reported |

### N4. LLM and agentic integration

File `llm_agentic_integration.md`: 82 sources, 21 verified, 61 reported.

**Model Context Protocol in 2026: revisions, changes since 2025, governance, adoption, and when MCP is the right packaging**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [MCP changelog 2025-06-18 (repo mirror)](https://raw.githubusercontent.com/modelcontextprotocol/modelcontextprotocol/main/docs/specification/2025-06-18/changelog.mdx) | raw.githubusercontent.com | verified |
| [MCP changelog 2025-11-25 (repo mirror)](https://raw.githubusercontent.com/modelcontextprotocol/modelcontextprotocol/main/docs/specification/2025-11-25/changelog.mdx) | raw.githubusercontent.com | verified |
| [MCP changelog 2026-07-28 (repo mirror)](https://raw.githubusercontent.com/modelcontextprotocol/modelcontextprotocol/main/docs/specification/2026-07-28/changelog.mdx) | raw.githubusercontent.com | verified |
| [MCP blog, 2026-07-28](https://blog.modelcontextprotocol.io/posts/2026-07-28/) | blog.modelcontextprotocol.io | verified |
| [NHIMG MCP spec version tracker](https://nhimg.org/mcp-spec-version-tracker) | nhimg.org | reported |
| [The Register, 23 Jul 2026](https://theregister.com/devops/2026/07/23/model-context-protocol-prepares-to-break-with-its-stateful-past/5276722) | theregister.com | reported |
| [MCP blog, 2026-01-26](https://blog.modelcontextprotocol.io/posts/2026-01-26-mcp-apps/) | blog.modelcontextprotocol.io | verified |
| [WorkOS, 27 Jan 2026](https://workos.com/blog/2026-01-27-mcp-apps) | workos.com | reported |
| [Thoughtworks Radar](https://www.thoughtworks.com/radar/platforms/mcp-apps) | www.thoughtworks.com | reported |
| [MCP blog, 2025-12-09](https://blog.modelcontextprotocol.io/posts/2025-12-09-mcp-joins-agentic-ai-foundation/) | blog.modelcontextprotocol.io | verified |
| [Linux Foundation press release](https://www.linuxfoundation.org/press/linux-foundation-announces-the-formation-of-the-agentic-ai-foundation) | www.linuxfoundation.org | reported |
| [modelcontextprotocol/registry README](https://raw.githubusercontent.com/modelcontextprotocol/registry/main/README.md) | raw.githubusercontent.com | verified |
| [Anthropic, Code execution with MCP](https://www.anthropic.com/engineering/code-execution-with-mcp) | www.anthropic.com | verified |
| [Anthropic, Advanced tool use](https://www.anthropic.com/engineering/advanced-tool-use) | www.anthropic.com | verified |
| [Anthropic, Agent Skills](https://www.anthropic.com/engineering/equipping-agents-for-the-real-world-with-agent-skills) | www.anthropic.com | verified |

**Tool design best practice for agents**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [Anthropic, Writing tools for agents, 11 Sep 2025](https://www.anthropic.com/engineering/writing-tools-for-agents) | www.anthropic.com | verified |
| [Anthropic, Building effective agents, 19 Dec 2024](https://www.anthropic.com/engineering/building-effective-agents) | www.anthropic.com | verified |
| [Claude docs, Structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs) | platform.claude.com | verified |
| [vLLM structured outputs docs](https://github.com/vllm-project/vllm/blob/main/docs/features/structured_outputs.md) | github.com | verified |
| [OWASP MCP Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet.html) | cheatsheetseries.owasp.org | verified |

**Cost and robustness levers, and price ranges**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [Claude pricing](https://platform.claude.com/docs/en/about-claude/pricing) | platform.claude.com | verified |
| [OpenAI pricing page](https://developers.openai.com/api/docs/pricing) | developers.openai.com | reported |
| [G2 summary](https://www.g2.com/articles/openai-api-pricing) | www.g2.com | reported |
| [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing) | ai.google.dev | reported |
| [Vertex AI pricing](https://cloud.google.com/vertex-ai/generative-ai/pricing) | cloud.google.com | reported |

**Evidence on LLM quality for embedded C/C++, RTOS, HDL, and code review / vulnerability detection**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [ChipBench, arXiv 2601.21448](https://arxiv.org/abs/2601.21448) | arxiv.org | reported |
| [CVDP, arXiv 2506.14074](https://arxiv.org/abs/2506.14074) | arxiv.org | reported |
| [NVIDIA developer blog](https://developer.nvidia.com/blog/nvidia-nemotron-3-ultra-leads-open-models-on-accuracy-and-efficiency-in-agentic-rtl-coding/) | developer.nvidia.com | reported |
| [Revisiting VerilogEval, arXiv 2408.11053](https://arxiv.org/abs/2408.11053) | arxiv.org | reported |
| [arXiv 2603.11287](https://arxiv.org/abs/2603.11287) | arxiv.org | reported |
| [RTL-BenchLS, arXiv 2606.08976](https://arxiv.org/abs/2606.08976) | arxiv.org | reported |
| [EmbedAgent, arXiv 2506.11003](https://arxiv.org/abs/2506.11003) | arxiv.org | reported |
| [RealEmbedBench, arXiv 2611.11469](https://arxiv.org/abs/2611.11469) | arxiv.org | reported |
| [EmbedGenius, arXiv 2412.09058](https://arxiv.org/abs/2412.09058) | arxiv.org | reported |
| [arXiv 2307.03817](https://arxiv.org/abs/2307.03817) | arxiv.org | reported |
| [arXiv 2601.19239](https://arxiv.org/abs/2601.19239) | arxiv.org | reported |
| [Sifting the Noise, arXiv 2601.22952](https://arxiv.org/abs/2601.22952) | arxiv.org | reported |
| [ZeroFalse, arXiv 2510.02534](https://arxiv.org/abs/2510.02534) | arxiv.org | reported |
| [arXiv 2603.01154](https://arxiv.org/abs/2603.01154) | arxiv.org | reported |
| [SWR-Bench, arXiv 2509.01494](https://arxiv.org/abs/2509.01494) | arxiv.org | reported |
| [CodeRabbit study, arXiv 2607.03316](https://arxiv.org/abs/2607.03316) | arxiv.org | reported |
| [arXiv 2603.00539](https://arxiv.org/abs/2603.00539) | arxiv.org | reported |

**Verification-in-the-loop patterns that make agent output trustworthy**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [arXiv 2305.14752](https://arxiv.org/abs/2305.14752) | arxiv.org | reported |
| [arXiv 2605.21434](https://arxiv.org/abs/2605.21434) | arxiv.org | reported |
| [arXiv 2508.00419](https://arxiv.org/abs/2508.00419) | arxiv.org | reported |
| [Vericoding benchmark, arXiv 2509.22908](https://arxiv.org/abs/2509.22908) | arxiv.org | reported |
| [AlgoVeri, arXiv 2602.09464](https://arxiv.org/abs/2602.09464) | arxiv.org | reported |
| [VerifyThisBench, arXiv 2505.19271](https://arxiv.org/abs/2505.19271) | arxiv.org | reported |
| [Claude Agent SDK overview](https://code.claude.com/docs/en/agent-sdk/overview) | code.claude.com | verified |
| [openai-agents-python README](https://github.com/openai/openai-agents-python) | github.com | verified |
| [pydantic-ai README](https://github.com/pydantic/pydantic-ai) | github.com | verified |
| [Tom's Hardware, state of agentic AI in chip design 2026](https://www.tomshardware.com/tech-industry/semiconductors/the-state-of-agentic-ai-in-chip-design-tools-in-2026-cadence-synopsys-and-siemens-all-pitch-autonomous-engineers) | www.tomshardware.com | reported |

**Security of agentic systems in 2026**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [OWASP GenAI, Top 10 for Agentic Applications](https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/) | genai.owasp.org | reported |
| [Palo Alto Networks summary](https://paloaltonetworks.com/blog/cloud-security/owasp-agentic-ai-security/) | paloaltonetworks.com | reported |
| [Speakeasy explainer](https://www.speakeasy.com/blog/owasp-agentic-top-10-explained) | www.speakeasy.com | reported |
| [NIST AI Agent Standards Initiative](https://www.nist.gov/caisi/ai-agent-standards-initiative) | www.nist.gov | reported |
| [Gibson Dunn](https://www.gibsondunn.com/eu-ai-act-omnibus-agreement-postponed-high-risk-deadlines-and-other-key-changes/) | www.gibsondunn.com | reported |
| [Orrick, Jul 2026](https://www.orrick.com/en/Insights/2026/07/EU-AI-Act-Update-Digital-Omnibus-Finalizes-8-Compliance-Changes) | www.orrick.com | reported |
| [MCP security best practices](https://modelcontextprotocol.io/specification/latest/basic/security_best_practices) | modelcontextprotocol.io | reported |
| [CSA research note, MCP security crisis](https://labs.cloudsecurityalliance.org/research/csa-research-note-mcp-security-crisis-20260504/) | labs.cloudsecurityalliance.org | reported |
| [CSA whitepaper, tool poisoning and rug pulls](https://labs.cloudsecurityalliance.org/research-rb/csa-whitepaper-mcp-security-tool-poisoning-20260506-csa-styl/) | labs.cloudsecurityalliance.org | reported |
| [arXiv 2603.21642](https://arxiv.org/abs/2603.21642) | arxiv.org | reported |
| [Anthropic, Claude Code sandboxing, 20 Oct 2025](https://www.anthropic.com/engineering/claude-code-sandboxing) | www.anthropic.com | verified |
| [Socket](https://socket.dev/blog/slopsquatting-targets-across-frontier-llms) | socket.dev | reported |
| [CSA research note, Apr 2026](https://labs.cloudsecurityalliance.org/research/csa-research-note-slopsquatting-ai-supply-chain-20260419-csa/) | labs.cloudsecurityalliance.org | reported |
| [USENIX Security paper page](https://www.usenix.org/node/309432) | www.usenix.org | reported |

**On-premises / air-gapped options and provider abstraction**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [Qwen3-Coder-Next technical report, arXiv 2603.00729](https://arxiv.org/abs/2603.00729) | arxiv.org | reported |
| [OpenRouter, open-weight models that matter, Jun 2026](https://openrouter.ai/blog/insights/the-open-weight-models-that-matter-june-2026/) | openrouter.ai | reported |
| [CloudRift, Jul 2026](https://www.cloudrift.ai/blog/state-of-open-coding-models-2026) | www.cloudrift.ai | reported |
| [AkitaOnRails benchmark, Oct 2026](https://akitaonrails.com/en/2026/10/22/llm-benchmark-v4-the-open-source-verdict-as-of-oct-2026/) | akitaonrails.com | reported |
| [Digital Applied, Jun 2026](https://www.digitalapplied.com/blog/best-open-weight-coding-models-self-host-hardware-match-2026) | www.digitalapplied.com | reported |
| [Microsoft Azure Government blog](https://devblogs.microsoft.com/azuregov/azure-openai-authorization/) | devblogs.microsoft.com | reported |
| [Claude for government](https://claude.com/government) | claude.com | reported |
| [OpenAI FedRAMP announcement](https://openai.com/index/openai-available-at-fedramp-moderate) | openai.com | reported |
| [OpenAI government page](https://openai.com/solutions/industries/government/) | openai.com | reported |
| [MathWorks Simulink Copilot release notes](https://www.mathworks.com/help/simulink-copilot/release-notes-content.html) | www.mathworks.com | verified |

**Agent frameworks/SDKs and AI assistants in adjacent engineering tools**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [LangChain framework overview](https://www.langchain.com/resources/ai-agent-frameworks) | www.langchain.com | reported |
| [Particula comparison](https://particula.tech/blog/microsoft-agent-framework-vs-google-adk-vs-smolagents) | particula.tech | reported |
| [Simulink Copilot FAQ](https://au.mathworks.com/products/simulink-copilot/faq.html) | au.mathworks.com | reported |
| [MathWorks R2026a press release](https://nl.mathworks.com/company/newsroom/matlab-and-simulink-release-2026a-features-new-generative-ai-powered-simulink-copilot-that-enhances-design-and-development-workflows-for-engineered-systems.html) | nl.mathworks.com | reported |
| [Synopsys blog](https://www.synopsys.com/blogs/chip-design/synopsys-ai-copilots-chip-design.html) | www.synopsys.com | reported |
| [Futurum analysis](https://futurumgroup.com/insights/synopsys-cadence-and-siemens-take-agentic-chip-design-autonomous-at-dac/) | futurumgroup.com | reported |

### N5. Verification, security and compliance

File `verification_security_compliance.md`: 215 sources, 0 verified, 215 reported.

**Hardware-free verification of generated multi-domain code: emulation and co-simulation options in 2026**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [UG1702 2025.1](https://docs.amd.com/r/2025.1-English/ug1702-vitis-accelerated-reference/Zynq-UltraScale-MPSoC-PS-and-PMU-Arguments-for-QEMU) | docs.amd.com | reported |
| [UG1702 current](https://docs.amd.com/r/en-US/ug1702-vitis-accelerated-reference/Zynq-UltraScale-MPSoC-PS-and-PMU-Arguments-for-QEMU) | docs.amd.com | reported |
| [Xilinx wiki, Co-simulation](https://xilinx-wiki.atlassian.net/wiki/spaces/A/pages/862421112/Co-simulation) | xilinx-wiki.atlassian.net | reported |
| [Xilinx/libsystemctlm-soc](https://github.com/Xilinx/libsystemctlm-soc) | github.com | reported |
| [ecosyste.ms index](https://awesome.ecosyste.ms/projects/github.com%2Fxilinx%2Flibsystemctlm-soc) | awesome.ecosyste.ms | reported |
| [KVM Forum 2022 slides](https://kvm-forum.qemu.org/2022/KVMForum-2022-QEMU-RTL-Cosim-v1.pdf) | kvm-forum.qemu.org | reported |
| [Linaro QEMU overview](https://linaro.atlassian.net/wiki/download/attachments/28707979324/QEMU_overview_2022_04_19_v2_public.pdf?api=v2) | linaro.atlassian.net | reported |
| [UG1169 rev (2018)](https://docs.amd.com/api/khub/documents/8atUHAwFPx91w4Xmmu0PUg/content) | docs.amd.com | reported |
| [UG1169 rev (2015)](https://docs.amd.com/api/khub/documents/OZBtgj~vvsgqXOzD7Dw6QQ/content) | docs.amd.com | reported |
| [UG1169 other rev](https://docs.amd.com/api/khub/documents/_OA64DfyN~7E~9taU3OgeA/content) | docs.amd.com | reported |
| [Xilinx wiki, QEMU Supported Platforms](https://xilinx-wiki.atlassian.net/wiki/spaces/A/pages/821821485/QEMU+Supported+Platforms) | xilinx-wiki.atlassian.net | reported |
| [Zephyr docs, QEMU Cortex-R5](https://docs.zephyrproject.org/latest/boards/qemu/cortex_r5/doc/index.html) | docs.zephyrproject.org | reported |
| [OpenAMP docs, Docker images](https://openamp.readthedocs.io/en/latest/demos/docker_images.html) | openamp.readthedocs.io | reported |
| [OpenAMP docs, echo_test](https://openamp.readthedocs.io/en/latest/openamp-system-reference/examples/linux/rpmsg-echo-test/README.html) | openamp.readthedocs.io | reported |
| [UG1186, Testing on Hardware](https://docs.amd.com/r/en-US/ug1186-zynq-openamp-gsg/Testing-on-Hardware) | docs.amd.com | reported |
| [UG1186 2025.1, OpenAMP Quick Try](https://docs.amd.com/r/2025.1-English/ug1186-zynq-openamp-gsg/OpenAMP-Quick-Try) | docs.amd.com | reported |
| [Antmicro, Testing AMP systems in Renode (2024-09)](https://antmicro.com/blog/2024/09/testing-amp-systems-in-renode) | antmicro.com | reported |
| [Antmicro, Cortex-R5/R8 in Renode (2023-11)](https://antmicro.com/blog/2023/11/initial-support-for-cortex-r5-and-r8-in-renode) | antmicro.com | reported |
| [Renode docs, Co-simulating with an HDL simulator](https://renode.readthedocs.io/en/latest/advanced/co-simulating-with-an-hdl-simulator.html) | renode.readthedocs.io | reported |
| [Renode CHANGELOG mirror](https://opensecura.googlesource.com/3p/renode/renode/+/17fa1e9e894e45a8fe7b0ead80de90aef96e04c8/CHANGELOG.rst) | opensecura.googlesource.com | reported |
| [Antmicro, Renode 1.14 release](https://antmicro.com/blog/2023/09/renode-1-14-release) | antmicro.com | reported |
| [Antmicro, Co-simulation for Zynq with Renode and Verilator](https://antmicro.com/blog/2021/09/co-simulation-for-zynq-with-renode-and-verilator/) | antmicro.com | reported |
| [UG1701, Building the System in HW Emulation (2025.2)](https://docs.amd.com/r/en-US/ug1701-vitis-accelerated-embedded/Building-the-System-in-HW-Emulation) | docs.amd.com | reported |
| [UG1701, QEMU](https://docs.amd.com/r/en-US/ug1701-vitis-accelerated-embedded/QEMU) | docs.amd.com | reported |
| [UG1701 2025.1, Simulator Support in Hardware Emulation](https://docs.amd.com/r/2025.1-English/ug1701-vitis-accelerated-embedded/Simulator-Support-in-Hardware-Emulation) | docs.amd.com | reported |
| [UG1702, launch_emulator Utility](https://docs.amd.com/r/en-US/ug1702-vitis-accelerated-reference/launch_emulator-Utility) | docs.amd.com | reported |
| [AMD blog 2026](https://www.amd.com/en/blogs/2026/a-progressive-approach-to-accelerating-systemlevel-veri.html) | www.amd.com | reported |
| [UG1701 2026.1](https://docs.amd.com/r/en-US/ug1701-vitis-accelerated-embedded/Speed-and-Accuracy-of-Hardware-Emulation) | docs.amd.com | reported |
| [Verilator revision history](https://verilator.org/guide/latest/changes.html) | verilator.org | reported |
| [cocotb 2.0.0 release notes](https://docs.cocotb.org/en/v2.0.0/release_notes.html) | docs.cocotb.org | reported |
| [cocotb 2.0 announcement](https://www.cocotb.org/2025/11/19/cocotb-2.0.html) | www.cocotb.org | reported |
| [cocotb 2.1 announcement](https://www.cocotb.org/2026/09/01/cocotb-2.1) | www.cocotb.org | reported |
| [nickg/nvc releases](https://www.github.com/nickg/nvc/releases) | www.github.com | reported |
| [CERN open-source simulation landscape slides](https://indico.cern.ch/event/1549296/contributions/7011807/attachments/3281526/5868196/os-simulation-landscape%20(1).pdf) | indico.cern.ch | reported |
| [UG900 2025.2](https://docs.amd.com/r/2025.2-English/ug900-vivado-logic-simulation/Running-VHDL-2019-in-Standalone-or-Prj-Mode) | docs.amd.com | reported |

**Generated test scaffolding: contract, loopback, golden-vector, property and fuzz tests; embedded unit-test frameworks; HIL automation; CI patterns**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [Zephyr docs, Test Framework](https://docs.zephyrproject.org/latest/develop/test/ztest.html) | docs.zephyrproject.org | reported |
| [Zephyr docs, Twister](https://docs.zephyrproject.org/latest/develop/test/twister.html) | docs.zephyrproject.org | reported |
| [Zephyr docs, Integration with pytest](https://docs.zephyrproject.org/latest/develop/test/pytest.html) | docs.zephyrproject.org | reported |
| [Golioth blog, Automated hardware testing using pytest](https://blog.golioth.io/?p=6721) | blog.golioth.io | reported |
| [DEV Community post](https://dev.to/erratahunter/the-build-passed-so-why-doesnt-it-run-automating-firmware-tests-on-real-hardware-2m5i) | dev.to | reported |
| [labgrid GitHub](https://github.com/labgrid-project/labgrid) | github.com | reported |
| [labgrid-pytest man page](https://dyn.manpages.debian.org/bookworm/labgrid/labgrid-pytest.7) | dyn.manpages.debian.org | reported |
| [labgrid on PyPI](https://pypi.org/project/labgrid/24.0.1) | pypi.org | reported |
| [FreeRTOS CBMC README mirror](https://git.cs.tu-dortmund.de/SYS-OSS/FRET-FreeRTOS/raw/branch/wcet-demo/FreeRTOS/Test/CBMC/README.md) | git.cs.tu-dortmund.de | reported |
| [FreeRTOS blog, Ensuring the memory safety of FreeRTOS part 1](https://avww.freertos.org/2020/02/ensuring-the-memory-safety-of-freertos-part-1.html) | avww.freertos.org | reported |
| [NASA STRS Compliance Tools LEW-18562-1](https://software.nasa.gov/software/LEW-18562-1) | software.nasa.gov | reported |

**Static and formal analysis that can gate generated and user code; timing analysis**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [BusinessWire, LDRA](https://www.businesswire.com/news/home/20250309882690/en) | www.businesswire.com | reported |
| [EEJournal copy](https://eejournal.com/industry_news/ldra-announces-immediate-support-for-misra-c2025-to-facilitate-compliance-for-safety-and-security-critical-systems) | eejournal.com | reported |
| [Parasoft news](https://parasoft.com/news/parasoft-expedites-support-for-new-misra-c2025-compliance-standard-reinforcing-commitment-to-advance-safety-critical-software-development/) | parasoft.com | reported |
| [Parasoft release notes](https://docs.parasoft.com/x/FAWcF) | docs.parasoft.com | reported |
| [Parasoft, best MISRA compliance tools](https://parasoft.com/blog/best-misra-compliance-tools/) | parasoft.com | reported |
| [Parasoft vs Perforce comparison](https://www.parasoft.com/blog/parasoft-vs-perforce-qac-klocwork/) | www.parasoft.com | reported |
| [Perforce, What is MISRA](https://www.perforce.com/p/resources/qac/what-misra-overview-misra-standard) | www.perforce.com | reported |
| [MathWorks](https://www.mathworks.com/help/bugfinder/misra-c-2025-reference.html) | www.mathworks.com | reported |
| [Qt Axivion MISRA check](https://www.qt.io/quality-assurance/axivion/misra-check?hsLang=ko-kr) | www.qt.io | reported |
| [NASA SWEHB](https://swehb.nasa.gov/x/1QH7) | swehb.nasa.gov | reported |
| [NASA SWEHB static analysis](https://swehb.nasa.gov/x/B4EIAw) | swehb.nasa.gov | reported |
| [Frama-C news](https://www.frama-c.com/html/news.html) | www.frama-c.com | reported |
| [Wikipedia, Frama-C](https://en.wikipedia.org/wiki/Frama-C) | en.wikipedia.org | reported |
| [Frama-C 32.0 on opam](https://ocaml.org/p/frama-c/32.0/frama-c-eva.core/Eva/index.html) | ocaml.org | reported |
| [Springer FMSD](https://link.springer.com/10.1007/s10703-020-00344-2) | link.springer.com | reported |
| [arXiv 2503.13762](https://arxiv.org/html/2503.13762v1) | arxiv.org | reported |
| [arXiv 2410.14818](https://arxiv.org/pdf/2410.14818v2) | arxiv.org | reported |
| [arXiv 0911.3784](https://arxiv.org/pdf/0911.3784) | arxiv.org | reported |
| [Google Open Source blog, 2021](https://opensource.googleblog.com/2021/09/open-source-systemverilog-tools-in-asic-design.html) | opensource.googleblog.com | reported |
| [povik/yosys-slang](https://github.com/povik/yosys-slang) | github.com | reported |
| [Tom Verbeure, Under the hood of formal verification](https://tomverbeure.github.io/rtl/2019/01/04/Under-the-Hood-of-Formal-Verification.html) | tomverbeure.github.io | reported |
| [AbsInt comparison of WCET tools](https://www.absint.com/ait/precision.htm/Comparison_of_WCET_tools.pdf) | www.absint.com | reported |
| [Univ. Augsburg TR 2013-10](https://opus.bibliothek.uni-augsburg.de/opus4/files/2474/TR_2013_10.pdf) | opus.bibliothek.uni-augsburg.de | reported |
| [Wikipedia, Worst-case execution time](https://en.wikipedia.org/wiki/Worst-case_execution_time) | en.wikipedia.org | reported |
| [NUS predictability survey](https://www.comp.nus.edu.sg/~abhik/pdf/predictability-journal.pdf) | www.comp.nus.edu.sg | reported |
| [Paperity, Towards Multicore WCET Analysis](https://paperity.org/p/160826677/towards-multicore-wcet-analysis) | paperity.org | reported |

**SCA compliance verification: what can be checked automatically, and what JTNC/JTEL, WInnForum and others publish**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [JTNC SCA v4.1 Test Capability Whitepaper (Aug 2022)](https://media.defense.gov/2022/Aug/12/2003055782/-1/-1/1/SCAV4.1_TESTCAPABILITYWHITEPAPER.PDF) | media.defense.gov | reported |
| [JTNC resource page](https://www.jtnc.mil/Resources-Catalog/Resource-Catalog-Article-View/Article/3125893/sca-v41-test-capability-whitepaper) | www.jtnc.mil | reported |
| [army.mil](https://www.army.mil/article/201618/sca_v41_entered_into_the_dod_information_technology_standards_registry) | www.army.mil | reported |
| [JTNC, JTEL SCA v4.1 AP Requirements v1.0](https://www.jtnc.mil/Resources-Catalog/Resource-Catalog-Article-View/Article/2083802/jtel-sca-v41-ap-requirements-v10) | www.jtnc.mil | reported |
| [JTEL SCA v4.1 OE Requirements v1.0](https://media.defense.gov/2020/Mar/11/2002263200/-1/-1/1/JTEL%20SCA%20V4.1%20OE%20REQUIREMENTSV1.0.PDF) | media.defense.gov | reported |
| [WInnComm 2022, SCA Test Suite JTNC](https://winnf.memberclicks.net/assets/Proceedings/2022Virtual/WInnComm%202022%20SCA%20Test%20Suite%20JTNC.pdf) | winnf.memberclicks.net | reported |
| [WInnF 2019 Europe, TS0.3](https://www.wirelessinnovation.org/assets/Proceedings/2019Europe/TS0.3_WInnF%20Certification%20-%20SCA%204.1.pdf) | www.wirelessinnovation.org | reported |
| [BusinessWire](https://www.businesswire.com/news/home/20190131005801/en/SCA-4.1-Specifications-Application-Verification-Wireless-Innovation) | www.businesswire.com | reported |
| [WInnForum SDS](https://sds.wirelessinnovation.org/sca-based-standards-library) | sds.wirelessinnovation.org | reported |
| [VIStology SCA-Pass](https://vistology.com/sca-pass) | vistology.com | reported |
| [JTNC features and benefits](https://media.defense.gov/2020/Feb/13/2002249241/-1/-1/1/SCA_4.1_FEATURES___BENEFITS%20_V1A.PDF) | media.defense.gov | reported |
| [SCA 4.1 review, Distro A](https://media.defense.gov/2019/Dec/17/2002226058/-1/-1/1/SCA4_1REVIEW_R9_FOR_DISTRO_A.PDF) | media.defense.gov | reported |
| [NASA STRS site](https://strs.grc.nasa.gov/?p=41) | strs.grc.nasa.gov | reported |
| [News On Air](https://www.newsonair.gov.in/drdo-and-tri-services-unveil-irsa-1-0-to-standardize-military-communication) | www.newsonair.gov.in | reported |
| [IDSA commentary](https://idsa.in/publisher/comments/irsa-1-0-and-indias-indigenous-sdr-communications-architecture) | idsa.in | reported |
| [Army Technology](https://www.army-technology.com/news/india-irsa-military-communication) | www.army-technology.com | reported |

**Security requirements for SDR platforms and waveform software**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [AMD UG1209, Secure Boot](https://docs.amd.com/r/en-US/ug1209-embedded-design-tutorial/Secure-Boot) | docs.amd.com | reported |
| [Xilinx embedded design tutorial](https://xilinx.github.io/Embedded-Design-Tutorials/docs/2022.2/build/html/docs/Introduction/ZynqMPSoC-EDT/9-secure-boot.html) | xilinx.github.io | reported |
| [AMD WP543, FIPS 140-3 primer, ZynqMP security](https://docs.amd.com/r/en-US/wp543-fips-140-3-primer/Zynq-UltraScale-MPSoC-Security) | docs.amd.com | reported |
| [AMD XAPP1320](https://docs.amd.com/v/u/en-US/xapp1320-isolation-methods) | docs.amd.com | reported |
| [AMD UG1137, Configuring XMPU Registers](https://docs.amd.com/r/en-US/ug1137-zynq-ultrascale-mpsoc-swdev/Configuring-XMPU-Registers) | docs.amd.com | reported |
| [UG1137, System-Level Protections](https://docs.amd.com/r/2023.2-English/ug1137-zynq-ultrascale-mpsoc-swdev/System-Level-Protections) | docs.amd.com | reported |
| [UG1137, TrustZone](https://docs.amd.com/r/en-US/ug1137-zynq-ultrascale-mpsoc-swdev/TrustZone) | docs.amd.com | reported |
| [AMD PG201, Isolation Configurations](https://docs.amd.com/r/en-US/pg201-zynq-ultrascale-plus-processing-system/Isolation-Configurations) | docs.amd.com | reported |
| [UG1283, Boot Time Security](https://docs.amd.com/r/en-US/ug1283-bootgen-user-guide/Boot-Time-Security) | docs.amd.com | reported |
| [UG1273, Security](https://docs.amd.com/r/2025.1-English/ug1273-versal-acap-design/Security) | docs.amd.com | reported |
| [USENIX Security 2020 paper](https://www.usenix.org/system/files/sec20fall_ender_prepub.pdf) | www.usenix.org | reported |
| [Max Planck press release](https://www.mpg.de/14706666/critical-starbleed-vulnerability-in-fpga-chips) | www.mpg.de | reported |
| [SecurityWeek](https://www.securityweek.com/starbleed-flaw-fpga-chips-exposes-safety-critical-devices-attacks/) | www.securityweek.com | reported |
| [IACR ePrint 2023/1913](https://eprint.iacr.org/2023/1913.pdf) | eprint.iacr.org | reported |
| [USENIX WOOT 2024](https://usenix.org/system/files/woot24-ravi.pdf) | usenix.org | reported |
| [AMD-SB-8029](https://www.amd.com/en/resources/product-security/bulletin/AMD-SB-8029.html) | www.amd.com | reported |
| [SentinelOne CVE-2026-0461](https://www.sentinelone.com/vulnerability-database/cve-2026-0461/) | www.sentinelone.com | reported |
| [AMD-SB-8008](https://www.amd.com/en/resources/product-security/bulletin/amd-sb-8008.html) | www.amd.com | reported |
| [AMD-SB-8017](https://www.amd.com/en/resources/product-security/bulletin/amd-sb-8017.html) | www.amd.com | reported |
| [AMD-SB-8003](https://www.amd.com/en/resources/product-security/bulletin/amd-sb-8003.html) | www.amd.com | reported |
| [AMD product security](https://www.amd.com/en/corporate/product-security) | www.amd.com | reported |
| [Wikipedia, Red/black concept](https://en.wikipedia.org/wiki/Red/black_concept) | en.wikipedia.org | reported |
| [NSA MSC CP v1.3.0](https://www.nsa.gov/Portals/75/documents/CSfC%20CP%20Updates%202026/(U)%20Multi-Site%20Connectivity%20Capability%20Package%20v1.3.0.pdf) | www.nsa.gov | reported |
| [NSA DAR CP v5.1.0](https://www.nsa.gov/Portals/75/documents/CSfC%20CP%20Updates%202026/(U)%20Approved%20DAR%20CP%20v5.1.0%20-%20March%202026.pdf) | www.nsa.gov | reported |
| [SDR Forum 2008, Martin](https://www.wirelessinnovation.org/assets/Proceedings/2008/sdr08-5.6-2-martin.pdf) | www.wirelessinnovation.org | reported |
| [Military Embedded Systems](https://militaryembedded.com/articles/bringing-android-military-communications-devices/) | militaryembedded.com | reported |
| [Palo Alto Networks summary](https://www.paloaltonetworks.com/blog/?p=349925) | www.paloaltonetworks.com | reported |
| [Aikido summary](https://aikido.dev/blog/owasp-top-10-agentic-applications) | aikido.dev | reported |
| [NIST CSRC 2026 presentation on agentic AI threats](https://csrc.nist.gov/csrc/media/presentations/2026/agentic-ai-emerging-threats%2C-mitigations%2C-and-cha/1.3-agentic_ai-sotiropoulos.pdf) | csrc.nist.gov | reported |

**Regulation and standards affecting the tool and its outputs**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [European Commission, CRA reporting](https://digital-strategy.ec.europa.eu/en/policies/cra-reporting) | digital-strategy.ec.europa.eu | reported |
| [NCSC Ireland](https://ncsc.gov.ie/cra/) | ncsc.gov.ie | reported |
| [Regulation text on EUR-Lex](https://eur-lex.europa.eu/eli/reg/2024/2847/2024-11-20/eng) | eur-lex.europa.eu | reported |
| [Jones Day](https://www.jonesday.com/en/insights/2026/07/eu-cyber-resilience-act-24hour-reporting-duties-start-september-11-2026) | www.jonesday.com | reported |
| [Travers Smith](https://www.traverssmith.com/knowledge/knowledge-container/the-eu-cyber-resilience-acts-vulnerability-and-incident-reporting-requirements-are-now-live/) | www.traverssmith.com | reported |
| [Skadden](https://www.skadden.com/insights/publications/2026/09/get-ready-reporting-faqs-and-checklist) | www.skadden.com | reported |
| [CMS](https://cms.law/en/esp/legal-updates/ready-respond-report-the-cyber-resilience-act-s-reporting-regime-is-here) | cms.law | reported |
| [Kirkland](https://www.kirkland.com/publications/kirkland-alert/2026/09/the-eu-cyber-resilience-act) | www.kirkland.com | reported |
| [Orrick](https://www.orrick.com/en/Insights/2026/09/EU-Cyber-Resilience-Act-New-Guidance-Clarifies-Scope-Reporting) | www.orrick.com | reported |
| [EUR-Lex C/2026/6013](https://eur-lex.europa.eu/eli/C/2026/6013) | eur-lex.europa.eu | reported |
| [CMS on software, open source and cloud](https://cms.law/en/hun/legal-updates/eu-commission-clarifies-how-cyber-resilience-act-applies-to-software-open-source-and-cloud) | cms.law | reported |
| [Penningtons](https://www.penningtonslaw.com/insights/eu-cyber-resilience-act-new-reporting-obligations-in-force/) | www.penningtonslaw.com | reported |
| [Mondaq](https://www.mondaq.com/security/1674432/exclusions-and-transitional-scope-under-the-eu-cyber-resilience-act) | www.mondaq.com | reported |
| [CMS scope explainer](https://cms.law/en/int/legal-updates/does-the-eu-cyber-resilience-act-apply-to-your-product-scope-definitions-and-the-product-classification-system-explained) | cms.law | reported |
| [BCLP](https://www.bclplaw.com/print/v2/content/1572352/the-cyber-resilience-acts-obligations-for-open-source-software.pdf) | www.bclplaw.com | reported |
| [FOSDEM 2026 slides](https://fosdem.org/2026/events/attachments/EERURR-implementing_the_cyber_resilience_act_-_engaging_with_open_source/slides/267519/slides-cr_pyebtat.pdf) | fosdem.org | reported |
| [LexisNexis, 19 Nov 2026](https://www.lexisnexis.co.uk/legal/news/commission-announces-first-standards-to-support-the-eu-cyber-resilience-act) | www.lexisnexis.co.uk | reported |
| [cyberresilienceact.eu](https://www.cyberresilienceact.eu/news/cra-standardisation-deadlines-pushed-back-two-months.html) | www.cyberresilienceact.eu | reported |
| [UK government factsheet](https://www.gov.uk/government/publications/radio-equipment-regulations-2017/regulation-eu-202230-factsheet) | www.gov.uk | reported |
| [BSI](https://www.bsigroup.com/en-US/products-and-services/assessment-and-certification/product-testing-certification/radio-equipment-directive-cybersecurity-testing-for-radio-products/) | www.bsigroup.com | reported |
| [Spanish ministry guide to EN 18031](https://digital.gob.es/content/dam/portal-mtdfp/avance-digital/telecomunicacion-e-infraestructuras-digitales/areas_interes/equipos-telecomunicacion/documents/Guia-aplicacion-EN-18031.pdf) | digital.gob.es | reported |
| [CISA](https://www.cisa.gov/case-memory-safe-roadmaps) | www.cisa.gov | reported |
| [CISA alert 2023-12-06](https://cisa.gov/news-events/alerts/2023/12/06/cisa-releases-joint-guide-software-manufacturers-case-memory-safe-roadmaps) | cisa.gov | reported |
| [TechRepublic](https://techrepublic.com/article/cisa-fbi-memory-safety-recommendations) | techrepublic.com | reported |
| [The New Stack](https://thenewstack.io/feds-critical-software-must-drop-c-c-by-2026-or-face-risk/) | thenewstack.io | reported |
| [CISA alert 2025-06-24](https://www.cisa.gov/news-events/alerts/2025/06/24/new-guidance-released-reducing-memory-related-vulnerabilities) | www.cisa.gov | reported |
| [CISA publication](https://www.cisa.gov/resources-tools/resources/memory-safe-languages-reducing-vulnerabilities-modern-software-development) | www.cisa.gov | reported |
| [NSA press release](https://www.nsa.gov/Press-Room/Press-Releases-Statements/Press-Release-View/Article/4223298/) | www.nsa.gov | reported |
| [TechRadar](https://www.techradar.com/pro/us-government-wants-businesses-to-stop-using-c-and-c) | www.techradar.com | reported |
| [CISA pledge](https://www.cisa.gov/securebydesign/pledge) | www.cisa.gov | reported |
| [CISA progress reports](https://www.cisa.gov/secure-design-progress-reports) | www.cisa.gov | reported |
| [NIST CSRC draft announcement](https://csrc.nist.gov/news/2025/draft-ssdf-version-1-2) | csrc.nist.gov | reported |
| [SP 800-218 Rev.1 IPD](https://csrc.nist.gov/pubs/sp/800/218/r1/ipd) | csrc.nist.gov | reported |
| [SP 800-218 final](https://csrc.nist.gov/Pubs/sp/800/218/Final) | csrc.nist.gov | reported |
| [EO 14306 page](https://csrc.nist.gov/topics/laws-and-regulations/executive-documents/executive-order-14306) | csrc.nist.gov | reported |
| [NIST SSDF publications](https://csrc.nist.gov/projects/ssdf/publications) | csrc.nist.gov | reported |
| [CISA 2025 minimum elements](https://www.cisa.gov/resources-tools/resources/2025-minimum-elements-software-bill-materials-sbom) | www.cisa.gov | reported |
| [Help Net Security, 30 July 2026](https://www.helpnetsecurity.com/2026/07/30/cisa-sbom-guidance-updated/) | www.helpnetsecurity.com | reported |
| [ASD/ACSC publication page](https://www.cyber.gov.au/publication/2026-minimum-elements-for-a-software-bill-of-materials-sbom) | www.cyber.gov.au | reported |
| [AdaCore/SIGAda HILT 2016 paper](https://sigada.hosting.acm.org/conf/hilt2016/paper-Taft.pdf) | sigada.hosting.acm.org | reported |
| [AdaCore code generation whitepaper](https://www.adacore.com/uploads/techPapers/Code-Generation-Whitepaper.pdf) | www.adacore.com | reported |
| [TQL-1 Qualification of a Model-Based Code Generator](https://sos-vo.org/system/files/sos_files/TQL-1_Qualification_of_a_Model-Based_Code_Generator.pdf) | sos-vo.org | reported |
| [Ansys SCADE handbook](https://www.Ansys.com/content/dam/content-creators/creative/source-files/assets-for-mvp/products/embedded/aeronautics-handbook-do-178c-scade-suite.pdf) | www.Ansys.com | reported |
| [MathWorks DO Qualification Kit](https://www.mathworks.com/products/do-178.html?s_eid=PSM_15028) | www.mathworks.com | reported |
| [AdaCore DO-330 document](https://www.adacore.com/uploads_gems/do-330-ed-215-tool-qualification-document.pdf) | www.adacore.com | reported |
| [Synopsys white paper](https://www.synopsys.com/content/dam/synopsys/solutions/documents/automotive-tool-confidence-iso-26262-wp.pdf) | www.synopsys.com | reported |
| [Siemens Verification Horizons](https://blogs.sw.siemens.com/verificationhorizons/2022/04/13/clearing-the-fog-of-iso-26262-tool-qualification/) | blogs.sw.siemens.com | reported |
| [Arm community blog](https://developer.arm.com/community/arm-community-blogs/b/automotive-blog/posts/safety-development-with-arm-tools) | developer.arm.com | reported |
| [Federal Register 2019-27438](https://www.federalregister.gov/documents/2019/12/26/2019-27438/international-traffic-in-arms-regulations-creation-of-definition-of-activities-that-are-not-exports) | www.federalregister.gov | reported |
| [eCFR 22 CFR 120.54](https://www.ecfr.gov/current/title-22/chapter-I/subchapter-M/part-120/subpart-C/section-120.54) | www.ecfr.gov | reported |
| [Akin Gump](https://akingump.com/a/web/112645/aokJj/ddtc-publishes-itar-carve-out-for-encrypted-technical-date.pdf) | akingump.com | reported |
| [Virtru](https://www.virtru.com/blog/compliance/itar/data-sharing) | www.virtru.com | reported |
| [Crowell](https://www.crowell.com/NewsEvents/AlertsNewsletters/all/State-Department-Publishes-Long-Awaited-Cloud-Computing-Rule) | www.crowell.com | reported |
| [BNL AI export-control guidance](https://www.bnl.gov/export/docs/technology-guidance/ai-export-control%20Guidance-and-risk-considerations-2.pdf) | www.bnl.gov | reported |
| [Just Security](https://justsecurity.org/126643) | justsecurity.org | reported |
| [ABA SciTech Lawyer, fall 2026](https://www.americanbar.org/groups/science_technology/resources/scitech-lawyer/2026-fall/anthropic-legal-uncertainty-under-current-export-control-regime) | www.americanbar.org | reported |
| [Federal Register 2025-00636](https://www.govinfo.gov/content/pkg/FR-2025-01-15/html/2025-00636.htm) | www.govinfo.gov | reported |
| [King & Spalding](https://www.kslaw.com/insights/articles/department-of-commerce-issues-export-controls-on-advanced-computing-chips-and-artificial-intelligence-models) | www.kslaw.com | reported |
| [Mayer Brown, June 2026](https://www.mayerbrown.com/en/insights/publications/2026/06/commerce-department-extends-export-controls-to-advanced-ai-models-authorizes-release-to-specific-trusted-partners) | www.mayerbrown.com | reported |
| [MEA/NCSTC 2025 handbook](https://www.mea.gov.in/images/NCSTC-2025-Handbook-on-Indias-Strategic-Trade-Control-System.pdf) | www.mea.gov.in | reported |
| [DGFT HBP Chapter 10 (2026)](https://content.dgft.gov.in/Website/HBP_07_2026_Chapter_10.pdf) | content.dgft.gov.in | reported |
| [ELP SCOMET update 2025](https://elplaw.in/wp-content/uploads/2025/09/SCOMET-Update-2025-Amendment-to-Appendix-3-SCOMET-items-to-Schedule-2-of-ITC-HS.pdf) | elplaw.in | reported |
| [India Briefing](https://www.india-briefing.com/news/scomet-category-7-india-export-compliance-guide-40996.html/) | www.india-briefing.com | reported |

**Feasibility and risk evidence: why comparable tooling succeeded or failed, effort, market, and a credible MVP**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [GAO-05-669](https://gao.gov/assets/a246688.html) | gao.gov | reported |
| [GAO-06-955](https://www.gao.gov/assets/a251422.html) | www.gao.gov | reported |
| [GAO-08-877](https://www.govinfo.gov/content/pkg/GAOREPORTS-GAO-08-877/html/GAOREPORTS-GAO-08-877.htm) | www.govinfo.gov | reported |
| [RAND MG-1171/5](https://www.rand.org/pubs/monographs/MG1171z5.html) | www.rand.org | reported |
| [UMD-AM-11-199](https://dair.nps.edu/bitstream/123456789/2527/1/UMD-AM-11-199.pdf) | dair.nps.edu | reported |
| [Lancaster eprints](https://eprints.lancs.ac.uk/id/eprint/69765) | eprints.lancs.ac.uk | reported |
| [draft PDF](https://staffwww.dcs.shef.ac.uk/people/A.Simons/remodel/papers/WhittleMDE_Draft.pdf) | staffwww.dcs.shef.ac.uk | reported |
| [IEEE Software PDF](https://staffwww.dcs.shef.ac.uk/people/A.Simons/remodel/papers/WhittleMDE_IEEE.pdf) | staffwww.dcs.shef.ac.uk | reported |
| [SoSyM PDF](https://staffwww.dcs.shef.ac.uk/people/A.Simons/remodel/papers/WhittleMDETools_SoSyM.pdf) | staffwww.dcs.shef.ac.uk | reported |
| [JPL news](https://www.jpl.nasa.gov/news/meet-the-open-source-software-powering-nasas-ingenuity-mars-helicopter/) | www.jpl.nasa.gov | reported |
| [F Prime overview](https://fprime.jpl.nasa.gov/overview/) | fprime.jpl.nasa.gov | reported |
| [F Prime v4.1.0 docs](https://fprime.jpl.nasa.gov/v4.1.0/) | fprime.jpl.nasa.gov | reported |
| [JPL small-sat slides](https://s3vi.ndc.nasa.gov/ssri-kb/static/resources/CL18-2993.pdf) | s3vi.ndc.nasa.gov | reported |
| [OpenCPI v2.5.0-beta.1 announcement](https://lists.ettus.com/empathy/thread/S6HGBJ4DE7UFCLLQR3CQYYOIRPZF742J) | lists.ettus.com | reported |
| [OpenCPI v2.4.5 announcement](https://lists.ettus.com/empathy/thread/APPCUWYY4AWL4HRBB7CHJEXHDKT2QVTP) | lists.ettus.com | reported |
| [REDHAWK 3.0.0 release notes](https://redhawksdr.github.io/release-notes/3.0-lts/release-notes-3.0.0/) | redhawksdr.github.io | reported |
| [REDHAWK GitHub](https://github.com/redhawksdr/redhawk) | github.com | reported |
| [ecosyste.ms index](https://awesome.ecosyste.ms/projects/github.com%2FRedhawkSDR%2Fredhawk) | awesome.ecosyste.ms | reported |
| [Tampere thesis](https://trepo.tuni.fi/bitstream/123456789/24757/4/joentakanen.pdf) | trepo.tuni.fi | reported |
| [arXiv 1408.5387](https://arxiv.org/pdf/1408.5387) | arxiv.org | reported |
| [Tampere repository](https://trepo.tuni.fi/bitstream/10024/126643/1/Are_We_There_Yet.pdf) | trepo.tuni.fi | reported |
| [MarketsandMarkets press release](https://www.marketsandmarkets.com/PressReleases/software-defined-radio.asp) | www.marketsandmarkets.com | reported |
| [Mordor Intelligence](https://www.mordorintelligence.com/industry-reports/software-defined-radio-market) | www.mordorintelligence.com | reported |
| [Grand View Research](https://www.grandviewresearch.com/industry-analysis/software-defined-radio-sdr-market/) | www.grandviewresearch.com | reported |
| [press release](https://www.grandviewresearch.com/press-release/global-software-defined-radio-sdr-market) | www.grandviewresearch.com | reported |
| [GM Insights](https://www.gminsights.com/industry-analysis/software-defined-radio-market) | www.gminsights.com | reported |
| [Research and Markets](https://www.researchandmarkets.com/reports/5332877/software-defined-radio-market-growth-trends) | www.researchandmarkets.com | reported |
| [Technavio](https://www.technavio.com/report/software-defined-radios-market-analysis) | www.technavio.com | reported |
| [Grand View, military radio](https://www.grandviewresearch.com/industry-analysis/software-defined-military-radio-market-report) | www.grandviewresearch.com | reported |
| [The Print](https://theprint.in/india/drdo-releases-indian-radio-software-architecture-standard-for-military-communication/2759310) | theprint.in | reported |

**What can and cannot be automated honestly**

| Source (supports the topic above) | Publisher (host) | Grade |
|---|---|---|
| [Columbia CICC 2020](https://www.sld.cs.columbia.edu/pubs/mantovani_cicc20.pdf) | www.sld.cs.columbia.edu | reported |
| [Red Hat Developer, 2023](https://developers.redhat.com/articles/2023/09/27/parallel-programming-when-concurrency-meets-murphys-law) | developers.redhat.com | reported |
| [glibc manual](https://sourceware.org/glibc/manual/latest/html_node/Dynamic-Linker-Hardening.html) | sourceware.org | reported |
| [Red Hat Developer, 2014](https://developers.redhat.com/index%2Ephp/blog/2014/10/02/understanding-malloc-behavior-using-systemtap-userspace-probes) | developers.redhat.com | reported |
| [Red Hat Developer, 2021](https://developers.redhat.com/articles/2021/12/17/why-glibc-234-removed-libpthread) | developers.redhat.com | reported |

## 4. Counts

| | Sources |
|---|---|
| Carried from v0.1 | 29 |
| Added, verified | 81 |
| Added, reported | 663 |
| Added, total (a source cited by two notes is counted in each) | 744 |

## 5. What still has to be obtained

- SCA 4.1 specification with Appendix B (AEP), C (IDL), D (domain profile DTDs), E and F, and errata.
- JTEL SCA 4.1 application requirements list and the WInnForum verification plan and procedure.
- IRSA specification and its test process.
- AMD documents for the chosen board: hardware export, OpenAMP guide, AXI DMA product guide.
- Primary pages for every source graded reported, before any figure from it is quoted outside this project.

No benchmark or comparative evaluation has been performed. No claim is made that the product is unprecedented.
