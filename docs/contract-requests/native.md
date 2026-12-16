# Contract requests from package K (native generator)

## K-1: a result line longer than the `wf_log` line buffer (runtime, `wf.h`)

**What.** `wf_log` formats into one static buffer of `WF_LOG_LINE_MAX` bytes and truncates longer
lines. The process contract (section 7) requires exactly one `WF_RESULT {json}` line per process,
and that line grows with the model: about 1.6 kB for the reference waveform in `host_linux`
(3 instances, 4 connections, 4 contexts), more for larger assemblies. A truncated line is not
valid JSON, so `wf run` would have to report the process as failed.

**Why it matters.** The generated `wf_main` builds the line in a static buffer whose size is
computed from the model (`WF_RESULT_BYTES` in `gen/processes/<p>/assembly.h`), without heap use.
It only needs a way to write that buffer to the console unformatted.

**Requested change (either one).**

1. Add to `wf.h` (an addition, no existing signature changes):
   `void wf_write_line(const char *text, size_t len);  /* writes text and a newline under the console lock; no length limit, no formatting, no allocation */`
2. Or guarantee in `wf.h` that `wf_log("%s", text)` never truncates (format straight to the console).

**What the generator does meanwhile.** It prints the result with `wf_log("%s", line)` when the
line fits `WFGEN_LOG_SAFE_BYTES` and otherwise writes it with `wf_osal_console_write()` from
`wf/wf_osal.h` under `wf_osal_console_lock()`. That header ships with the runtime but is not part
of the frozen contract, so this is a workaround, not a design.
