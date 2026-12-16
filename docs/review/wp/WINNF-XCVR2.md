# WINNF-XCVR2: Transceiver facility, second slice (status)

Follows docs/review/wp/WINNF-XCVR.md. Rows T1-T15 of docs/review/07-winnf-facilities-gap-analysis.md
section 2. WaveForge names; concepts aligned with WInnForum TS-0008 (section numbers only).

Status (20:50 UTC): in progress. Software items only (the FPGA transceiver is another package).

Progress (by the end of the first hour): T10 strobed creation, T1/T2 channel counts, T13 RESETTING
and state events, T8 error policy, T6 AGC implemented in the shared C model with 31 unit tests
(host_linux and host_split `wf test --strict` PASS, 0 heap violations); T11 rule E-XCVR-01
(host/wf/rules_xcvr.py, tests/core/test_xcvr_rules.py, 19 passed). T12 and T3 in progress.
