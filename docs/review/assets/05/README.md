# Supporting files of review 05 (SCA output and FPGA interface shells)

Report: `docs/review/05-sca-and-fpga.md`. Everything here was written by the reviewer. No
downloaded third-party file is in this directory; the reference files are named in the report.
Commit ids in file names say which commit of the repository the result was measured at.

| Path | Content |
|---|---|
| `sca-coverage.csv` | SCA 4.1 coverage checklist, 527 rows, state of commit 8ed8dc3 |
| `sca/tools/mk_coverage.py` | builds the CSV from the IDL signature dump, the DTDs and the generated descriptors |
| `sca/tools/resnap.sh`, `recheck.sh` | read-only snapshot of HEAD; generate, validate every descriptor against the 4.1 DTD copy, compile and compare the IDL |
| `sca/tools/clean_dtd.py` | removes the four PDF page-header lines from the copy of `softpkg.4.1.dtd` |
| `sca/tools/sigdump.py`, `cmp_sig.py`, `repoids.py`, `omniidl.sh` | omniidl back end that prints one line per IDL declaration, and the comparison |
| `sca/driver/driver2.cpp`, `CMakeLists.txt` | driver that calls every operation of the three reference components (current adapter interface) |
| `sca/driver/driver_813b70c.cpp` | the same for the adapter interface of commit 813b70c |
| `sca/logs/dtd41_validation_<commit>.log` | xmllint result per descriptor |
| `sca/logs/recheck_<commit>.log`, `idl_compare_<commit>.txt` | summary of a recheck run; IDL declarations that differ or are missing |
| `sca/logs/driver_*_8ed8dc3.log` | driver runs: normal, control calls under traffic, the same under ThreadSanitizer |
| `sca/logs/run3_*`, `run_*_813b70c.log` | the same at 28da5e3 and 813b70c |
| `sca/logs/sca_demo_<commit>.log` | output of the generated `sca_demo` |
| `sca/logs/corba_*_8ed8dc3.log` | generated CORBA client, three scenarios, and the server result line |
| `sca/logs/alltypes_prf_u64_excerpt_8ed8dc3.xml` | 64-bit properties in a generated PRF (finding S-02) |
| `sca/logs/rtti_link_error_*.log` | link error of finding S-07 |
| `sca/logs/sca_showcase_generate_28da5e3.log`, `dtd41_alltypes_prf_eaea3ee.log`, `dtd222_redhawk_validation_813b70c.log`, `idl_repoids_813b70c.txt` | results at earlier commits (report section 1.6) |
| `fpga/tb/` | constrained-random testbench, harness generator, build script, the eight mutations, the scratch fix for F-01 |
| `fpga/logs/` | one log per design, seed and reset mode; mutation runs; runs with the fix; Yosys synthesis summary |
| `fpga/unit/` | FIFO and register-slice testbenches and their logs |
| `fpga/formal/` | property generators, run script, results |
| `fpga/softreset/` | directed soft-reset test and its log (F-02) |
| `fpga/bridge/` | injector for the shared-memory rings, its logs and the bridge result lines (F-03) |
| `fpga/regmap/` | register map probe comparison and the C header test |
| `fpga/model2/` | the second model (every property type, two stream ports) and its board packs for widths 8, 32, 64, 128 |
