# Contract requests from package K (native generator)

## K-1: a result line longer than the `wf_log` line buffer (runtime, `wf.h`) - RESOLVED

**What.** `wf_log` formats into one static buffer of `WF_LOG_LINE_MAX` bytes and truncates longer
lines. The process contract (section 7) requires exactly one `WF_RESULT {json}` line per process,
and that line grows with the model (about 1.6 kB for the reference waveform in `host_linux`; a
truncated line is not valid JSON).

**Requested.** An unformatted, unbounded, allocation-free line write in `wf.h`.

**Outcome.** The runtime package added `void wf_write_line(const char *text, size_t len)` to
`wf.h` (an addition; no existing signature changed). The generated `wf_main` builds the result in
a static buffer sized from the model (`WF_RESULT_BYTES`) and prints it with `wf_write_line`.
Nothing further is needed.
