# FIX-FPGA: review 05 findings F-10, F-11, F-13 (previously WONT FIX)

Status: IN PROGRESS (started 20:25 UTC).

| Finding | Plan |
|---|---|
| F-10 64-bit registers not atomic | shadow LO word, commit on HI write; LO read latches HI (RO and RW) |
| F-13 asynchronous FIFO read | registered-read variant of wf_sync_fifo, chosen by depth or parameter |
| F-11 register-access responses | review against AXI4-Lite; SLVERR for read-only writes as a generation option |
