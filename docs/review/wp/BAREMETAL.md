# BAREMETAL: bare-metal target kind (review finding M6, plan item REQ-02)

Status: IN PROGRESS (started 20:22 UTC). This file is updated as work lands.

## Plan
- Runtime: runtime/platform/baremetal (run-to-completion superloop OSAL, host build + arm-none-eabi target build).
- Schema: target kind / domain kind `baremetal`, execution `baremetal_host_sim`.
- Compiler rules E-BM-01..03 (blocking contexts, affinity across cores, unsupported transport).
- Example deployment `host_baremetal` of examples/ref_waveform.
