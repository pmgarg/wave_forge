# WaveForge runtime

A C11 runtime library for generated waveform code. It implements every function declared in
`include/wf/wf.h` (ABI 1) for two platforms:

| Platform | CMake target | What it is |
|---|---|---|
| POSIX / Linux | `wf_platform_posix` | pthreads, `CLOCK_MONOTONIC`, real signals. Builds natively and for aarch64 Linux. |
| FreeRTOS simulator | `wf_platform_freertos_sim` | FreeRTOS-Kernel V11.2.0 with its POSIX/Linux simulator port. Each context is a FreeRTOS task. |

The runtime never calls `malloc`, `calloc`, `realloc` or `free`. Every object lives in storage
the caller provides (static storage in generated code). The only exception is the test-only
allocator wrapper file `src/wf_heap_guard.c`, which forwards to the real allocator.

Status: the FreeRTOS platform is a **functional simulation on a Linux host**. There is no port
to a real Cortex-R5 target yet, and nothing here measures target timing. See [Limits](#limits).

## Layout

```
include/wf/wf.h        public API (contract with generated code)
include/wf/wf_osal.h   OS abstraction the core is written against (internal to the runtime)
src/                   OS-neutral core: pool, contexts and timers, connections, ingress,
                       application manager, heap accounting, wf_log
platform/posix/        OS abstraction for Linux + main()
platform/freertos/     OS abstraction for FreeRTOS, FreeRTOSConfig.h, main() + start-up task
transports/            shm_ring and unix_socket (host implementations)
tests/                 C tests, driven by CTest
../third_party/fetch_freertos.sh   fetches the pinned FreeRTOS kernel (not vendored)
```

## Building and testing

```sh
third_party/fetch_freertos.sh                 # once; optional, enables the simulator platform
cmake -S runtime -B <build> -G Ninja
cmake --build <build>
(cd <build> && ctest --output-on-failure)
```

Without the FreeRTOS checkout the POSIX platform builds alone (14 tests). With it, the eight
portable tests and the signal test are also built as FreeRTOS programs and a two-process test
is added (24 tests).

CTest gives every test its own `WF_RUN_ID` (`ctest.<8 hex digits of the build directory>.<test>`),
so the shared memory objects and sockets of two build trees tested at the same time on one
machine have different names. Run a test binary by hand with a `WF_RUN_ID` of your own.

Options:

| Option | Meaning |
|---|---|
| `-DWF_SANITIZE=address` | AddressSanitizer + UndefinedBehaviorSanitizer |
| `-DWF_SANITIZE=thread` | ThreadSanitizer |
| `-DWF_SANITIZE=undefined` | UndefinedBehaviorSanitizer alone |
| `-DWF_PLATFORM=posix\|freertos_sim` | platform of this directory's own portable tests (default `posix`; the `_freertos` variants are built in addition whenever the kernel is present and no sanitizer is selected) |
| `-DWF_BUILD_TESTS=ON\|OFF` | default ON standalone, OFF under `add_subdirectory` |
| `-DWF_FREERTOS_DIR=<dir>` | kernel checkout, default `../third_party/freertos` |

The sanitizer flags are interface flags of `wf_runtime`, so everything that links the runtime
is instrumented too. Sanitizer builds cover the POSIX platform only: the FreeRTOS simulator
port switches tasks with signals and is not built with sanitizers.

Cross compilation:

```sh
CC=aarch64-linux-gnu-gcc cmake -S runtime -B <build> -G Ninja \
    -DCMAKE_SYSTEM_NAME=Linux -DCMAKE_SYSTEM_PROCESSOR=aarch64
arm-none-eabi-gcc -mcpu=cortex-r5 -std=c11 -Iruntime/include -Iruntime/src -c runtime/src/<file>.c
```

The second line is a compile-only check of the OS-neutral core. It proves the core has no host
dependency; it does not produce something that runs on an R5.

`python3 -m pytest tests/runtime -q` (from the repository root) runs all of the above: default
build and CTest, POSIX-only configuration, ASan+UBSan, TSan, the aarch64 cross build (and the
tests under `qemu-aarch64` when it is installed), the Cortex-R5 compile check, an
`add_subdirectory` consumer, and a check that no runtime object references the allocator. Each
test is skipped with a reason when its tool is missing.

Warnings: all first-party code builds clean with
`-std=c11 -Wall -Wextra -Wpedantic -Wshadow -Wconversion`. The FreeRTOS kernel is third-party
code and is compiled with warnings off.

## Using the runtime from a generated project

```cmake
add_subdirectory(${WF_RUNTIME_DIR} ${CMAKE_BINARY_DIR}/wf_runtime)

add_executable(wf_apu_main ...)
target_link_libraries(wf_apu_main PRIVATE wf_runtime wf_platform_posix)

if(TARGET wf_platform_freertos_sim)
    add_executable(wf_rpu_main ...)
    target_link_libraries(wf_rpu_main PRIVATE wf_runtime wf_platform_freertos_sim)
endif()

# strict build: count allocator calls
target_link_libraries(wf_apu_main PRIVATE wf_heap_guard)
```

The executable defines `int wf_main(int argc, char **argv)` and no `main()`. It links exactly
one `wf_platform_*` target. `wf_runtime` is the same library for both platforms, so one project
can build Linux and simulator processes side by side. `wf_osal_posix` is the POSIX platform
without `main()`, for programs that bring their own.

`BUILD_READY` and `FREERTOS_READY` in this directory hold the same snippets plus a short list
of rules for the code generator.

## API semantics

`wf.h` states the signatures. This section states the behaviour chosen where the header leaves
room.

Compatibility rule of the header: structs grow only by appended fields, and a field an
initialiser leaves out is zero, which always selects the earlier behaviour. `wf.h` switches
`-Wmissing-field-initializers` off for files that include it, so tables written with positional
initialisers before a field was appended still compile under `-Wextra -Werror`. New code should
use designated initialisers. Sequence in a process: `wf_runtime_init()` → initialise pools, contexts, timers,
transports, connections, ingresses → `wf_app_initialize` → configure → start contexts →
`wf_app_start` → `wf_app_wait` → `wf_app_stop` → stop contexts → `wf_app_release` →
`wf_runtime_shutdown()`.

### Pool

- `wf_pool_init` needs `WF_POOL_STORAGE_BYTES(block_bytes, count)` bytes of `storage`,
  aligned to at least 8 bytes (`WF_INVALID` otherwise). Declare it with `WF_ALIGNAS(16)`:
  blocks are then aligned to 16 bytes. `WF_TOO_SMALL` when the storage is too short.
- `wf_pool_acquire` and `wf_pool_release` are lock-free and safe from any thread
  (a tagged free list, so ABA cannot corrupt it).
- `wf_pool_release` returns `WF_INVALID` and counts `invalid_release` for a pointer that is
  not a block of this pool, for a block that is already free, and for a block that has been
  committed to a connection. Nothing is changed in those cases.
- Loan ownership (review 02, R14). Every block carries a 24-bit loan tag that goes up each
  time the block is handed out (`wf_pool_acquire`, `wf_conn_loan`, and the reuse of an evicted
  block by `drop_oldest` / `keep_latest`). The tagged calls `wf_pool_acquire_loan` /
  `wf_pool_release_loan` and `wf_conn_loan_tagged` / `wf_conn_commit_loan` /
  `wf_conn_cancel_loan` take a `wf_loan` handle (`msg` plus `tag`): a release, commit or cancel
  through the handle of an earlier loan of a block that has been handed out again since returns
  `WF_INVALID`, changes nothing and counts `stale_loan_refused` (`wf_pool_stats`,
  `wf_conn_stats`, WF_RESULT connection entry). A handle of a block that is back in the pool and
  not yet handed out again counts as an invalid (double) release. Generated components have
  `<component>_<port>_loan_tagged`, `_commit_loan` and `_cancel_loan` next to the pointer calls.
- The pointer calls (`wf_pool_release`, `wf_conn_commit`, `wf_conn_cancel`) are unchanged for
  source compatibility and cannot tell one loan of a block from the next: a pointer kept after
  its block went back and was handed out again is the new holder's block, and a late call with
  it acts on that holder. Use the tagged calls where a handle can outlive its loan.
- The tag is 24 bits: a handle exactly 2^24 loans of the same block old is not recognised.
- The free-list head is one 64-bit word: the block index in as many bits as the pool needs,
  the version in the rest (48 bits or more for pools of up to 65535 blocks), so the version
  cannot realistically wrap between a thread's read and its compare-and-swap.
- `WF_POOL_STORAGE_BYTES` is plain `size_t` arithmetic and can wrap for absurd sizes on a
  32-bit target. `wf_pool_init` checks the bytes it is given by division, so an array declared
  with a wrapped size is refused with `WF_TOO_SMALL`; nothing is written outside it.
- Blocks are not cleared when they are loaned. A sender that fills only part of a message
  sends what the block held before in the other fields.

### Execution contexts

- One thread (Linux) or task (FreeRTOS) per context. The loop runs due timers first, then up
  to 8 queued events, then sleeps until the next timer deadline or the next post.
- `wf_context_post` never blocks and may be called from any thread, including before
  `wf_context_start` (events wait in the queue). It returns `WF_FULL` when the queue holds
  `queue_capacity` events (`post_full` is counted) and `WF_UNAVAILABLE` while the context is
  stopping or stopped. When the event carries `msg_pool`, the context releases `msg` to that
  pool after the handler returns.
- `wf_context_stop(ctx, timeout_us)` stops accepting posts, lets the context handle what is
  queued for at most `timeout_us`, then joins the thread. Events still queued when the window
  closes are discarded (blocks with `msg_pool` are released). Timers do not fire during the
  drain. It returns `WF_OK` once the thread has ended, whether or not the drain was complete;
  compare `posted` and `dispatched` in the stats to tell. It returns `WF_OK` for a context
  that never started or is already stopped, and `WF_STATE` when called from the context
  itself. A stopped context may be started again.
- A handler that never returns cannot be stopped: the join waits `timeout_us` plus 2 s and
  then returns `WF_TIMEOUT`, leaving the thread behind. Handlers must be bounded.
- Stats: `dispatched` counts handler calls for events, `timer_fired` counts timer calls,
  `timer_overruns` counts missed timer periods (the sum over the context's timers),
  `max_handler_us` is the longest single handler or timer call.
- `priority` 0..99. On Linux it is applied as `SCHED_FIFO` priority only when the environment
  variable `WF_RT_SCHED=1` is set (and the process is allowed to); otherwise threads use the
  default policy. On FreeRTOS it maps onto task priorities 1..30. `affinity` is applied on
  Linux when possible and not otherwise.
- A priority or affinity that cannot be applied never stops a context, and it is not silent:
  `wf_context_get_sched` returns what was requested and what is in effect (policy, priority,
  number of CPUs) with a result per request: `APPLIED`, `NOT_ENABLED` (`WF_RT_SCHED` not set),
  `DENIED` (no permission), `UNSUPPORTED` (no such CPU; single-core RTOS configuration),
  `PARTIAL` (only some of the CPUs exist), `NOT_STARTED`. `wf_context_sched_str` formats one
  line for a run report, for example
  `rx: requested FIFO 99, got OTHER 0 (WF_RT_SCHED not set); affinity 1 cpu(s) requested, not applied (not possible on this target), runs on 4 cpu(s)`.
  The values stay readable after the context has stopped. The runtime prints no report of its
  own; the generated `wf_main` prints the line (one per context).

### Timers

- `period_us` must be 1 .. `UINT64_MAX / 4` µs (146000 years); `wf_timer_init` returns
  `WF_INVALID` outside that range, so `deadline + period` cannot wrap.
- `wf_timer_init` before the context starts. A timer is inactive until `wf_timer_start`,
  which arms it one period from now (a timer started before its context gets its first
  deadline one period after the context starts). Start and stop are allowed from any thread
  at any time.
- Deadlines are absolute and stay on the original grid: after a call the next deadline is the
  previous one plus a whole number of periods. Timer lateness does not accumulate.
- When the context reaches a timer `k` whole periods late (`k` ≥ 1):
  - `WF_OVERRUN_SKIP`: the function is called once. The `k` missed periods are dropped.
  - `WF_OVERRUN_COALESCE`: the function is called twice back to back, once standing for all
    `k` missed periods and once for the current period. It is never called more than twice,
    however large `k` is.
  - In both modes `wf_timer_missed` and the context's `timer_overruns` grow by `k`.
- The function is called as `fn(instance, NULL, now_us)`. Inside it, `wf_timer_call_missed()`
  returns how many missed periods the running call accounts for: 0 for a call that is on time;
  `k` for the single late call under SKIP; `k` for the catch-up call under COALESCE and 0 for
  the current-period call that follows it. Every missed period is reported to exactly one
  call, so the values add up to `wf_timer_missed`. Outside a timer function it returns 0.
- One-shot timers and absolute first deadlines (WINNF-TIME):
  - `wf_timer_config.oneshot = true` (an appended field; zero keeps the periodic behaviour)
    makes the timer fire once and become inactive. Its `period_us` may be 0; it is the delay
    `wf_timer_start` uses (0: fire at once). A one-shot is never "missed": a late one-shot
    fires late, with `wf_timer_call_missed() == 0`. The periodic path still refuses
    `period_us == 0`.
  - `wf_timer_start_at(timer, &t)` arms the first deadline at the absolute time `t`, in any
    known timebase (see "Time service"). It is converted once, when armed, to this domain's
    clock (rounded up to the next µs), so a later jump of TAI, UTC or a specific time does
    not move it. A periodic timer keeps its grid of `period_us` from that instant.
  - A deadline in the past fires at once with a missed count of 0 (a periodic grid is moved
    forward by whole periods to the last grid point not after now).
  - It works before and after the context starts: `wf_context_start` keeps a deadline armed
    by `wf_timer_start_at`, where it gives `wf_timer_start`ed timers a fresh one.
  - `WF_UNAVAILABLE` when the timebase has no reference yet; nothing is armed.

### Time service (WINNF-TIME)

The time service follows the concepts of WInnForum TS-3004 (Time Service Facility PIM) with
WaveForge names. It is implemented in `src/wf_time.c`, uses no allocation, and its table is
static memory of the process.

- Timebases (`wf_timebase`): `WF_TB_MONOTONIC` (this domain's clock, the one `wf_now_us` and
  the timers read), `WF_TB_TERMINAL` (terminal time: monotonic, never stepped), `WF_TB_TAI`
  and `WF_TB_UTC` (one joint system-time estimate, ns since 2000-01-01T00:00:00 on that
  scale, UTC = TAI − `wf_time_tai_utc_offset()` s, 37 until set), `WF_TB_SPECIFIC0 + n`
  (16 application-specific times) and `WF_TB_XCVR0 + n` (16 transceiver times).
- Terminal time on POSIX and on the FreeRTOS simulator is `CLOCK_MONOTONIC` in ns
  (`wf_osal_now_ns`); on a FreeRTOS target it is the tick count, and
  `wf_time_resolution_ns()` is then one tick. On the current platforms MONOTONIC and
  TERMINAL are the same clock. Reads never go backwards.
- Every other timebase is a linear map from terminal time, set by `wf_time_provide(tb, &ref,
  source_id)`: `value = ref.value.ns + d + d × rate_ppb / 10⁹` with `d = terminal −
  ref.stamp_terminal_ns`. The rate is 0 unless a reference carries
  `WF_TIME_F_RATE_ESTIMATE`, which estimates it from the previous reference (±1000 ppm).
  Before its first reference a timebase is unknown: `wf_time_now` and `wf_time_convert`
  return `WF_UNAVAILABLE` with `uncertainty_ns = WF_TIME_UNCERTAINTY_UNKNOWN`. Terminal and
  monotonic time cannot be provided (`WF_INVALID`).
- Uncertainty (ns, a 95 % bound): reference uncertainty + stamping uncertainty (the terminal
  resolution) + terminal rate uncertainty (ppb, `wf_time_set_rate_uncertainty_ppb`, from the
  board pack's `timebases[].rate_uncertainty_ppb`) × time since the reference. While the rate
  uncertainty is not stated, reads carry `WF_TIME_F_RATE_UNKNOWN` and include no growth.
  Values above `WF_TIME_UNCERTAINTY_MAX_NS` read as `WF_TIME_UNCERTAINTY_BEYOND`.
  `wf_time_convert` adds the uncertainty of both maps; TAI ↔ UTC is an exact shift.
- Readers are lock-free (a seqlock per timebase); concurrent providers of one timebase are
  serialised. Not callable from an interrupt handler. `wf_time_subscribe` registers up to
  `WF_TIME_SUBSCRIBERS_MAX` callbacks that run in the providing thread after each reference.
- Hardware-dependent and not implemented: a terminal time shared by A53, R5 and PL (the PL
  counter `hdl/wf_time_counter.sv` exists and is simulated, but no software reads it yet),
  PPS capture into software, and GNSS, PTP or NTP sources. On the host, references come from
  user code, tests or a simulated source.

#### Time service, package 2 (WINNF-TIME2): `wf/wf_time_ext.h`

- **One time table per deployment** (`wf_time_shared_open(deployment, owner, wait_ms)`,
  generated when the deployment has `"time": {"shared": true}`): the mapped timebases (TAI/UTC,
  specific, transceiver) and the TAI-UTC offset live in the POSIX shared-memory object
  `/wf.time.<deployment>.<WF_RUN_ID>`, read and written through the same seqlocks. The first
  Linux process owns it (creates it, copies its references in, removes it at the end); the
  others, the FreeRTOS-simulator processes included, attach as peers. A reference provided in
  one process is read by `wf_time_now` in every other. Terminal time stays each process's
  clock; on the host all processes read `CLOCK_MONOTONIC`, so the table means the same
  everywhere. Not shared: the terminal rate uncertainty and the subscribers. **Trust model:**
  mode 0600 (same user only), no authentication: any attached process may write any entry, and
  a wrong reference makes every process read a wrong time. A writer that dies inside a write
  is detected after about 1 s (readers then see the entry as unknown, the next writer takes it
  over). Only for processes on one host: `E-TIME-02` refuses the option when a process runs on
  a target.
- **Offset and rate between two timebases** (`wf_time_sync_estimate`, `wf_time_sync_apply`):
  least squares over paired reads (terminal before, other counter, terminal after); reads with
  a window above twice the smallest (+100 ns) are dropped; uncertainty = half the window of
  the last read used + the largest residual; the rate needs three samples. `wf_time_sim_domain_set` /
  `wf_time_sim_sample` simulate another domain's counter (offset, drift in ppb, read latency,
  jitter) to test it on the host. The software half of a PS-PL or APU-RPU synchronisation;
  reading the PL counter (`hdl/wf_time_counter.sv`) over MMIO and its latency need the board.
- **Nanosecond stamps**: remote connections send their commit time in ns in the frame (see
  "Frame"); the ingress and the handler get it unchanged across processes, and
  `wf_time_msg_stamp(&t)` gives the stamp of the message being handled in TERMINAL time with
  its uncertainty (WF_UNAVAILABLE outside a handler, in a timer handler and in a DIRECT
  handler called from a thread that is no context). A frame without the flag gives µs, with
  an uncertainty of 1000 ns (or the clock resolution, if coarser).

### Connections

All three kinds share one loan pool of `queue_depth` blocks. A block is in exactly one place:
free, on loan to the sender, waiting (committed, not yet handled or sent), or in the
destination handler.

**Backpressure is reported by `wf_conn_loan`** (and so by `wf_conn_send`), when no block is
free:

| `overflow` | `wf_conn_loan` when no block is free |
|---|---|
| `WF_OVF_RETURN_FULL` | returns `WF_FULL`, `full` is counted. Nothing is lost; the sender retries later. |
| `WF_OVF_DROP_NEW` | returns `WF_DROPPED`, `dropped` is counted. The new message is the one given up. |
| `WF_OVF_DROP_OLDEST` | discards the oldest waiting message, counts `dropped`, and loans that block: returns `WF_OK`. If nothing is waiting (all blocks are on loan or in a handler) it returns `WF_FULL`. |
| `WF_OVF_KEEP_LATEST` | as `DROP_OLDEST` at loan time. In addition, at commit time a waiting message is replaced by the new one, so at most one message waits. Each replacement counts `dropped`. |

`queue_depth` is the number of blocks, wherever they are. A message in its handler still holds
its block, so with `queue_depth` 1 nothing can be loaned while the handler runs, and there is
nothing waiting that `DROP_OLDEST` or `KEEP_LATEST` could evict: loan returns `WF_FULL` and the
newest value is **not** kept. With these two policies use a `queue_depth` of at least 2 when
the newest message must survive a running handler (2 is enough for `KEEP_LATEST`: one block in
the handler, one for the latest value). The runtime accepts depth 1 and behaves as described;
`test_review02_local` pins both cases.

**`wf_conn_commit` always takes ownership of the block**, whatever it returns. The caller must
not touch or cancel the block afterwards. It returns `WF_OK` when the new message was
accepted, also when accepting it evicted an older one (that shows in `dropped`).
It returns `WF_INVALID` (and counts `errors`) for a pointer that is not an outstanding loan
of this connection.

Per kind:

- `WF_CONN_DIRECT`: commit calls the destination handler in the calling thread, nested inside
  commit, and frees the block when it returns. No queue, so the overflow policy only matters
  when more than `queue_depth` loans are outstanding at once. `dst_ctx` is not used, which
  means the handler is **not** serialised with the other handlers and timers of the receiving
  component. Use DIRECT only into a component that has no context of its own and a single
  caller. Two components that answer each other over DIRECT connections recurse; each level
  holds a loan until it returns, so the pools run out.
- `WF_CONN_LOCAL_QUEUE`: commit queues the block for `dst_ctx`. The handler runs there, in
  commit order, and the block is freed when it returns. If the destination context's own
  event queue has no room for the wake-up event this message needs, commit returns `WF_FULL`
  (`RETURN_FULL`, counted in `full`) or `WF_DROPPED` (other policies, counted in `dropped`)
  and the message of **this call** is discarded; the context counts `post_full`. A message
  that was accepted earlier is never affected: every waiting message owns a queued wake-up
  event (the event is posted while the connection's lock is held, and a refused post takes
  the message back out), so `sent == delivered + evicted + pending` stays exact however small
  the context queue is. Size `queue_capacity` of a context to the sum of the `queue_depth` of
  everything that feeds it and the refusal cannot happen. If the context is stopping or
  stopped, commit returns `WF_UNAVAILABLE`.
- `WF_CONN_REMOTE`: commit encodes the message, adds the 24-byte frame header and calls the
  transport's `try_send`. If the transport is full or the peer is not ready, the message
  stays in the connection (at most `queue_depth` of them, in order) and commit still returns
  `WF_OK`. Waiting messages are retried on every later loan, commit and send, by the context
  that committed them (every 500 µs while any are waiting), and by `wf_conn_flush`. So
  messages committed before the peer exists are not lost. With `WF_OVF_DROP_NEW` nothing is
  kept: commit returns `WF_DROPPED` when the transport cannot take the frame.
  An encode failure or a hard transport error discards the message, counts `errors` and is
  returned from commit when it happens there.

`wf_conn_cancel` returns an unused loan. `wf_conn_send` is loan + `memcpy` + commit.
`wf_conn_flush` (REMOTE) returns `WF_OK` when nothing is waiting, else `WF_FULL`.
`wf_conn_pending` is the number of waiting messages.

Handler argument: the destination handler is called as `fn(instance, msg, ref_time_us)` where
`ref_time_us` is the commit time. `msg` is valid until the handler returns.

Deadline: with `deadline_us` ≠ 0, a LOCAL_QUEUE message whose handler starts more than
`deadline_us` after commit counts `deadline_miss`. It is still delivered. DIRECT never misses.
A REMOTE connection does not count deadline misses on the sending side; the receiving ingress
does.

Stats, one definition for every kind:

| Counter | Meaning |
|---|---|
| `sent` | messages the connection accepted (`wf_conn_commit` / `wf_conn_send` returned `WF_OK`) |
| `delivered` | accepted messages that left the connection: handler returned (DIRECT, LOCAL_QUEUE), or the transport took the frame (REMOTE; the receiving process counts its side in `wf_ingress_stats`) |
| `dropped` | discarded by the overflow policy: a new message that was not accepted (`drop_new`, not in `sent`) or an accepted one that was evicted before it left (`drop_oldest`, `keep_latest`; in `sent`, never in `delivered`); and accepted messages given up when the destination context stopped |
| `dropped_at_stop` | the part of `dropped` that was still waiting when the destination context stopped (LOCAL_QUEUE; appended field) |
| `full` | calls that returned `WF_FULL`; nothing was lost |
| `errors` | messages lost to an encode or transport error, and invalid commits |
| `refused` | calls that returned `WF_ERR_NOT_CONNECTED` |
| `high_water` | most blocks in use at once |

`sent == delivered + evicted + wf_conn_pending()` at any time (plus errors after acceptance on
REMOTE). The same traffic gives the same `sent` on a local and on a remote link; until this
definition REMOTE counted `sent` only when the transport took the frame.

Depth of a remote link: three stages, each bounded by its own `queue_depth`: the sending
connection (frames the transport could not take yet), the transport (shm_ring: `queue_depth`
frames; unix_socket: the kernel socket buffer instead) and the receiving ingress (messages
waiting for the destination context). With `return_full` a sender sees `WF_FULL` only after up
to three times `queue_depth` messages are under way (a burst that the receiver does not poll
in between sees two times: ring plus sending connection). With a dropping policy the stage
that fills first discards: the sending connection when the ring is full, the ingress when the
destination is slow. A local connection has exactly one stage of `queue_depth`.

Disconnect: `wf_conn_set_enabled(conn, false)` makes `wf_conn_loan`, `wf_conn_commit` and
`wf_conn_send` return `WF_ERR_NOT_CONNECTED` and count `refused`. No block stays out of the
pool: a block loaned before the switch and committed after it is put back by commit.
Messages accepted before the switch are still delivered (local queue) or sent (frames waiting
for a shm_ring or unix_socket). The switch is an atomic flag and may be flipped from any
thread while another thread sends; `wf_conn_set_enabled(conn, true)` reconnects. A new
connection is enabled.

Threading: any thread may use a connection, but the loan/commit order of one connection is
only meaningful with one sender. FIX-RT R15: a REMOTE connection has two locks. The short
lock (`wf_osal_lock`; a critical section on FreeRTOS and bare metal) is held only to push,
peek or pop its FIFO. The user encoder, the frame scratch buffer, the wire sequence number
and the transport's `try_send` are under the connection's sending mutex (`wf_osal_mutex`),
so a second committer, a flush or a loan that has to evict waits for it, sleeping, while the
first one encodes. The lock order is mutex, then short lock. A message keeps its place at
the head of the FIFO while it is sent, and is popped after the transport took it, so the
order of messages, the wire sequence and every overflow policy are what they were;
`wf_conn_pending` takes only the short lock and counts a message that is being sent.
The mutex is a priority-inheritance pthread mutex on POSIX and a FreeRTOS mutex on the
simulator. On bare metal (one core, run-to-completion tasks) two tasks never contend for it,
so it is an ownership flag: a second acquire can only come from an interrupt handler or a
nested use, which is not allowed; it is counted in `wf_bm_stats.mutex_reentries` and not
waited for. `wf_bm_stats.max_lock_held_us` records the longest critical section.
Size: `WF_CONN_OPAQUE_BYTES` is 768 (was 640). A connection uses 640 bytes on 64-bit hosts,
160 of them for the sending mutex, and 592 on Cortex-R5; a static assert in `wf_conn.c`
stops the build when it no longer fits. The size is a compile-time contract only: the
runtime and the code that declares connections must be built from the same `wf.h` (generated
projects build the runtime from source); frames, shared memory and `WF_RUNTIME_ABI` are
unchanged.

Stopping the destination context: `wf_context_stop` lets the context deliver what is queued
for `timeout_us`. Every message that is still waiting in a LOCAL_QUEUE connection when the
context thread ends is discarded there and then: its block goes back to the pool and it counts
in `dropped` and in `dropped_at_stop` (an ingress counts it in `dropped`). Afterwards
`wf_conn_pending` is 0, all `queue_depth` blocks can be loaned, and
`sent == delivered + dropped (evicted or at stop) + pending` still holds. While the context is
stopped, commit returns `WF_UNAVAILABLE` and puts the block back. After `wf_context_start` the
connection is used as before: nothing from before the stop is delivered, nothing has to be
re-initialised. The exception is a stop that returned `WF_TIMEOUT` (a handler that never
returned): the thread is still there and nothing is accounted.

### Ingress

- `wf_ingress_poll(in, max_msgs, &done)` never blocks. For each frame it validates the header,
  decodes into a pool block and queues it for `dst_ctx`, exactly like a LOCAL_QUEUE connection.
  `done` is the number of messages queued by this call.
- Return value: `WF_OK` when the transport ran empty or `max_msgs` frames were handled;
  `WF_UNAVAILABLE` while the peer is not there; `WF_FULL` when the policy is `RETURN_FULL` and
  all `queue_depth` blocks are still waiting for the destination. In that case **the frame is
  left in the transport**, so the sender's transport fills and the sender sees the
  backpressure. `WF_FULL` is returned in this state even if the transport happens to be empty.
- With the dropping policies the frame is always taken from the transport: `DROP_NEW` discards
  it, `DROP_OLDEST` and `KEEP_LATEST` discard the oldest waiting message instead. Each counts
  `dropped`.
- `malformed`: short frame, length field that disagrees with the frame, payload above
  `max_wire_bytes`, decode failure, or a frame the transport itself rejected.
  `version_mismatch`: `type_hash32` differs. `seq_gaps`: the sequence number is not the
  previous one plus one (sender-side drops do not create gaps; lost or reordered frames do).
  `seq_backwards`: the part of `seq_gaps` where the number is the same as or older than the
  previous one (modulo 2^32): a replayed or reordered frame, or a sender that restarted. These
  frames are counted and still delivered; `wf run` shows both counters per connection.
- Deadline and handler argument use the sender's commit time carried in the frame
  (`send_time_us`, and its sub-µs rest when the frame has `WF_FRAME_F_STAMP_NS`; see "Frame").
  Sender and receiver must therefore share a clock, which holds for processes on one Linux
  host and does not hold across real processors.
- Somebody has to call poll. `wf_ingress_poll_handler` is a `wf_handler_fn` for that: use it
  as the function of a timer in the destination context with `instance` = the ingress.
  Concurrent polls of one ingress are safe; the second caller returns `WF_OK` at once.

### Application manager

```
NEW --initialize--> INITIALIZED --start--> RUNNING --stop--> STOPPED --release--> RELEASED
                         |                                     | ^
                         +------------- release ---------------+ +-- start again
```

- `wf_app_initialize`: components in table order. On a failure the failing component becomes
  `FAILED`, those this call initialised are released in reverse order, and the failing status
  is returned. It initialises the components that are still `NEW`; `WF_STATE` when none is,
  or when any is `RELEASED` or `FAILED`.
- `wf_app_start`: table order, the components that are `INITIALIZED` or `STOPPED`. `WF_STATE`
  when none is, or when any is `NEW`, `RELEASED` or `FAILED`. On a failure the failing
  component becomes `FAILED` and those this call started are stopped in reverse order.
- Per component: `wf_app_component_initialize` / `_start` / `_stop` / `_release` / `_run_test`
  apply the same state rules to one component and may be mixed with the whole-application
  calls, which then act on the components that still need the step. `WF_INVALID` for an
  unknown identifier; `WF_STATE` for a wrong state (no operation is called) or while another
  life-cycle call on the same component is in progress. `run_test` is allowed in
  `INITIALIZED`, `RUNNING` and `STOPPED`, never changes the state, and returns
  `WF_UNAVAILABLE` when the component has no such operation. Life-cycle calls belong to one
  control thread; they are refused, not queued, when they collide on a component.
- `wf_app_stop`: reverse order, running components only. `WF_STATE` when none is running.
  All are attempted; the first failure is returned.
- **A stop operation that fails changes nothing.** The component is `RUNNING` as before (the
  state is written once, after the operation, and only on success), `wf_component_running`
  stays true, and the status of the operation is returned. The stop can be repeated, and
  stop → start → stop can be repeated any number of times. The stop operation itself must
  leave the component working when it returns an error (the generated one resumes what it
  had quiesced).
- `wf_app_release`: reverse order. `WF_STATE` while any component is running, and when there
  is nothing to release. `FAILED` components are released too, and so is a component that is
  still `RUNNING` because its last stop failed: a shutdown (`wf_app_stop`, then
  `wf_app_release`) always ends with every component `RELEASED`. The same holds for
  `wf_app_component_release`.
- An operation that is NULL in `wf_component_ops` counts as success.
- `RELEASED` is final and `FAILED` can only be released. A component is not initialised a
  second time in the same process; that includes the components of an application whose
  `wf_app_initialize` failed. To run it again, start the process again.
- A component table with a NULL entry is refused with `WF_INVALID` by `wf_app_initialize`,
  `wf_app_start`, `wf_app_stop` and `wf_app_release`, before any operation is called.
- `wf_component_state(c)` reads the recorded state from any thread;
  `wf_component_running(c)` is the same test for `RUNNING`. `wf_component_stop_failed(c)` is
  true while the component is `RUNNING` because its last stop failed, i.e. while it may be
  released without a stop; the SCA adapters (`Resource::releaseObject`,
  `ApplicationManager::releaseObject`) and the CORBA server use it to release such a
  component instead of refusing the release.
- A stop operation's error means "this component cannot stop", not "the run failed": a
  component that wants to fail the run says so with `wf_app_report_result` (see "Verdict of a
  run" below) and lets the stop succeed. The generated stop operation reports which of the
  two made a stop fail: the component's `on_stop` refused it, or the drain of its running
  handlers and timer hooks timed out.
- **Stop does not gate delivery.** Stopping a component calls its `stop` operation and
  records `STOPPED`; nothing else. Contexts belong to the process, so messages already
  queued or still arriving reach the handlers of a stopped component, and its timers keep
  firing, until the contexts are stopped. A component that must be silent while stopped has
  to do it itself: stop its timers in `stop`, and return early from its handlers when
  `wf_component_running()` is false. To cut off a sender, disconnect the connection.
- `wf_app_configure`: allowed in `INITIALIZED`, `RUNNING` and `STOPPED`. `WF_INVALID` for an
  unknown component or property, a read-only property, a property without the configure kind
  or a wrong size. `WF_UNAVAILABLE` when the component has no `configure` operation.
- `wf_app_query`: allowed in every state except `NEW`, so results can still be read after
  release. `WF_INVALID` for a property without the query kind. `WF_TOO_SMALL` when `cap` is
  below the property size.
- Property kinds: `wf_property_desc.kinds` is a mask of `WF_PK_CONFIGURE`, `QUERY`,
  `ALLOCATION`, `EXECPARAM`, `FACTORYPARAM`, `TEST`, `EVENT`. 0 means what `readonly` implied
  before the field existed (read-only: query; otherwise configure and query). `readonly`
  wins over the mask.
- Property types `WF_T_STRING`, `WF_T_STRUCT`, `WF_T_SEQUENCE`: the value is a fixed-size
  buffer of `desc.bytes` (`char[max_length + 1]`; the C struct;
  `struct { uint32_t count; elem items[max_count]; }`). The runtime hands it to the
  component's operation unchanged. It checks that a configured string has a NUL inside its
  buffer, that a sequence count does not exceed `desc.max_count` (when that is not 0), and it
  terminates a queried string.
- Connection table (`wf_app.connections`, optional): one `wf_connection` per model connection
  with an end in the process. The manager connects an entry when the components at its local
  ends are all initialised (so `wf_app_initialize` connects everything) and disconnects the
  entries of a component before it is released. `wf_app_connect` / `wf_app_disconnect` do it
  by connection id at any time in between and are idempotent; connect returns `WF_STATE`
  when a local end is not initialised. An entry whose `conn` is NULL (only the receiving end
  is here) just records the state: the traffic is cut at the sending end.
- Capacity (`wf_app_allocate_capacity` / `wf_app_deallocate_capacity`): for integer properties
  with `WF_PK_ALLOCATION`. The property value, read through the component's `query`
  operation, is the total; the manager keeps the allocated amount in the `wf_component`
  (at most `WF_CAPACITY_SLOTS` = 16 allocation properties per component, lock-free, any
  thread). `WF_ERR_CAPACITY` when less than the amount is left (allocate) or more than is
  allocated is given back (deallocate); nothing changes then. Allocation needs an initialised
  component, admin state `UNLOCKED` and operational state `ENABLED` (`WF_STATE` otherwise).
  Release clears the allocations.
- Usage state: `IDLE` nothing allocated; `BUSY` something allocated and no allocation property
  has capacity left; `ACTIVE` otherwise. Admin state: `UNLOCKED` at start; setting `LOCKED`
  while capacity is allocated gives `SHUTTING_DOWN`, which becomes `LOCKED` with the last
  deallocation; it gates allocation only. Operational state: `DISABLED` for a `FAILED`
  component or after `wf_app_set_operational_state(..., WF_OPER_DISABLED)`.
- Verdict of a run: `wf_app_report_result(app, ok, reason)` lets a component say whether the
  run did what it should, from any hook or handler, without returning an error from a
  life-cycle operation. A failure is final and keeps its first reason; without a failure the
  result is OK once anybody reported ok. `wf_app_result` reads it. Both platform entry points
  return `wf_exit_code(wf_main(...))`: the process exits with 1 when `wf_main` returned 0 but
  a failure was reported. Printing the verdict in a report line is left to the generated
  `wf_main`.
- `wf_app_request_stop` may be called from any handler or thread. `wf_app_wait` returns
  `WF_OK` when a stop was requested, when SIGINT or SIGTERM arrived (both platforms; the
  stop flag is set as well) or when `duration_ms` elapsed. `wf_app_wait_reason` tells which.
  One `wf_app_wait` at a time per process.

### Console output

- `wf_log(fmt, ...)` formats into one static line buffer of `WF_LOG_LINE_MAX` (8192) bytes
  and writes it with one newline at the end (added only when the text has none). Longer output
  is truncated. Lines from different threads do not interleave. FIX-RT R15: the line is
  formatted under a sleeping mutex (`wf_osal_mutex`, set up by `wf_runtime_init` or by the
  first `wf_log`); only the write is under the console lock, which is a critical section on
  FreeRTOS. A second caller waits asleep while a line is formatted. A caller that finds the
  mutex still being set up by another thread (possible only before `wf_runtime_init`) formats
  into a 160-byte buffer on its own stack instead. Do not call `wf_log` from an interrupt
  handler.
- `wf_write_line(text, len)` writes `len` bytes followed by a newline under the same lock,
  with no length limit, no formatting and no allocation. Partial writes are retried until
  everything is written. Use it for lines that may exceed the `wf_log` bound, such as the
  `WF_RESULT` line.
- Both write to file descriptor 1 directly; stdio buffers are not involved, so do not mix
  them with unflushed `printf` output on the same stream.

### Heap guard

Linking the `wf_heap_guard` target adds `src/wf_heap_guard.c` and
`-Wl,--wrap=malloc,calloc,realloc,free,aligned_alloc,posix_memalign` to the executable. Every
call to those functions **from code linked into the executable** (the runtime, generated
code, user code, static libraries, the FreeRTOS kernel in a simulator build) is then counted
by `wf_heap_guard_calls()`. After `wf_heap_freeze()`, such a call made by a thread marked
strict (`wf_context_config.strict_heap`, or `wf_heap_thread_strict(true)`) also counts in
`wf_heap_guard_violations()`. `free(NULL)` is not counted. Without the target,
`wf_heap_guard_active()` is false and the counters stay 0. `wf_heap_alloc_count()` and
`wf_heap_violations()` are the older names of the same two counters.

The two numbers are statements about the code in the executable, not about the process.
Not seen:

- calls made inside shared libraries on their own behalf (`--wrap` only rewrites references
  in the objects being linked): `pthread_create` allocating thread-local storage, stdio
  buffers, a C++ runtime;
- memory that does not come from these functions: `mmap`, `brk`. libc maps the thread stack
  when a context has no usable static stack (see "POSIX / Linux" below);
- calls by threads that are not marked strict are counted but are never violations.

WF_RESULT therefore names them as what the guard saw: `heap_calls_seen_by_guard`
(`wf_heap_guard_calls()`) and `heap_violations` (`wf_heap_guard_violations()`). The older key
`heap_allocs` stays, with the same value as `heap_calls_seen_by_guard`, for readers written
against v0.2. Start contexts before `wf_heap_freeze()`.

To measure the whole process, shared libraries included, preload the optional recorder
`tools/wf_alloc_recorder.c` (review 02, R11; Linux/glibc, host test runs only):

```sh
gcc -shared -fPIC -O2 -o libwf_alloc_recorder.so runtime/tools/wf_alloc_recorder.c
WF_ALLOC_RECORDER_OUT=alloc.txt LD_PRELOAD=$PWD/libwf_alloc_recorder.so OUT/build/wf_apu_main --duration-ms 500
```

It counts `malloc`, `calloc`, `realloc` and `free` per thread, before and after a marker.
`wf_heap_freeze()` calls the marker `wf_alloc_recorder_mark()` through a weak reference that
only resolves when the recorder is preloaded. At exit it appends
`WF_ALLOC_RECORDER ... marker=wf_heap_freeze marked=1 before=N after=N threads_after=N` and one
`WF_ALLOC_THREAD tid=... malloc=... calloc=... realloc=... free=...` line per thread that
allocated after the marker. It still does not see `mmap` or `brk` made by libc itself (use
`strace` for those). On `ref_waveform` `host_linux` it shows 4 calls before the freeze (thread
start-up in libc) and 0 after.

## Transports

Both implement `wf_transport_v1`. `init(state, cfg)` must be called by the wiring code.
`start()` may be called by the wiring code (`wf_transport_wait_ready` wraps the retry loop)
but need not be: connections and ingresses start their transport on first use.

Names: the transport derives the system name from the endpoint as
`wf.<endpoint>.<WF_RUN_ID>`, with `WF_RUN_ID` taken from the environment (`0` when unset).
**Callers pass the plain link name; the runtime appends the run id itself.** Every byte
outside `[A-Za-z0-9._-]` is written as `%XX` (two upper-case hex digits), `%` included, so two
different endpoints never get the same name: `a/b` is `wf.a%2Fb.<run>`, `a_b` is
`wf.a_b.<run>`. A name that does not fit (the runtime keeps shared memory names within 159 bytes
and socket names within 95) becomes `wf.<start of the endpoint>~<16 hex digits>.<run>`, where
the digits are the 64-bit FNV-1a hash of the complete endpoint and run id; a long run id is
left out of the visible part (it is in the hash). Both ends compute the same name. Two
different long endpoints get the same name only if that hash collides.
Whoever looks for a run's objects by name (as `wf run` does when it cleans up) must expect the
`%XX` form for endpoints with other characters.

### `wf_transport_shm_ring`

- Single producer, single consumer ring of fixed-size slots in a POSIX shared memory object
  (`/dev/shm/wf.<endpoint>.<run id>`). One direction per ring, one process per end.
- The owner creates the object in `init()` and unlinks it in `release()`. The other end
  attaches in `start()` or on first use, retrying once per millisecond. Initialise all
  transports of a process before waiting for any peer.
- **One owner.** `init()` creates the object exclusively and holds a lock on it for as long
  as the transport is initialised (a Linux open-file-description lock on byte 0 of the
  object; the kernel drops it when the process ends, however it ends). A second owner for the
  same endpoint and run id, in the same or another process, gets `WF_STATE` from `init()` and
  one log line (`... already has a live owner (pid N); a second owner is refused`); the first
  owner and its object are not touched. Starting a process twice with the same `WF_RUN_ID`
  therefore fails for the second one. An object left behind by an owner that died (SIGKILL, a
  second SIGTERM, a crash) holds no lock: the next owner removes it and creates its own, and
  the peers move over to the new object. Where the kernel has no such locks the owner's pid in
  the header is probed with `kill(pid, 0)` instead; that is weaker (pid reuse, pid namespaces).
- `release()` unlinks the name only while the name still refers to the object this owner
  created (device and inode are compared). It never removes somebody else's object.
- **One peer per end.** The attaching end takes a second lock (byte 1) when it attaches and
  keeps it until `stop()`, `release()` or the end of its process. A second sender or receiver
  for the same ring gets `WF_STATE` from `start()`, `wf_transport_wait_ready` (at once, not
  after the timeout), `try_send` and `try_recv`, with one log line per second (`another live
  process (pid N) is attached to this end; a second sender is refused`). A connection counts
  such a send in `errors`. When the first one has gone, the next attach succeeds.
  A child created with `fork()` shares its parent's locks: do not use a transport in both.
- Data path: a few atomic loads, one `memcpy`, one atomic store. No system call, no lock, no
  blocking, so it is usable from a FreeRTOS simulator task. The receiver polls.
- Capacity is `queue_depth` frames of up to `max_frame_bytes`. `try_send` returns
  `WF_UNAVAILABLE` until the other end is attached, `WF_FULL`
  when the ring is full, `WF_TOO_SMALL` for an oversized frame; `try_recv` returns `WF_EMPTY`
  when there is nothing, `WF_TOO_SMALL` when the caller's buffer is too small (the frame is
  discarded and counted `malformed`).
- Both ends must agree on `max_frame_bytes`, `queue_depth`, direction, runtime ABI and ring
  layout (layout 2); the attaching end checks this against the object and returns
  `WF_VERSION` from `start()` and the data calls when it differs. **The owner never returns
  `WF_VERSION`**: while its peer attaches, and whenever the peer part of the header does not
  match, it returns `WF_UNAVAILABLE`, so a REMOTE connection keeps the messages it holds and
  retries. (Until layout 2 an owner could see a half-written attach as a mismatch and a
  connection then discarded one accepted message.)
- Restart: the header carries an epoch chosen by the owner. A peer whose owner closed, or
  whose mapping no longer belongs to the name (checked every 100 ms when idle or blocked),
  detaches, counts `resets` and attaches to the new object. The owner counts `resets` when a
  new peer generation attaches. Frames already in the ring when the sender leaves are still
  delivered. Frames in a ring that is replaced are lost (the sender counted them as sent).
- A frame becomes visible to the receiver only when the sender publishes the new head after
  the copy, so a sender that dies in the middle of a write loses that one frame and nothing
  else. There is no wake-up of the receiver: latency is the receiver's poll period.
- **What is read from the shared header is checked.** Each end keeps its own index in private
  memory and only publishes it; it never reads its own index back, and it repairs the
  published copy when that was overwritten. The other end's index is accepted only if it
  leaves between 0 and `queue_depth` frames in the ring. Every slot carries its length and the
  index it was written for; a slot whose length is above `max_frame_bytes`, or that was
  written for another position, or that changed during the copy, is skipped. Each such
  observation counts `malformed` once (not once per poll) and is logged at most once per
  second; `try_recv` returns `WF_INVALID` for a skipped slot. Indices only move forward: a
  frame that was delivered is never delivered again, frames are never delivered out of order,
  and no index is ever used to address memory outside the ring. What a damaged header can
  cost is frames (they are skipped) and time (the link reports `WF_UNAVAILABLE` or `WF_FULL`
  until both ends have published their indices again), not memory safety.
  The content of a frame is not authenticated: see "Trust model".

### `wf_transport_unix_socket`

- One `SOCK_SEQPACKET` connection per link; the owner listens, the other end connects; all
  calls are non-blocking. Linux only: do not bind it to a link that ends in an RTOS domain.
- Default address is in the abstract namespace. `plugin_config` may point to a
  `wf_unix_socket_config` with a directory for a filesystem socket (removed on release).
  A second owner of an abstract address gets `WF_STATE` from `init()` (address in use). A second owner of
  a filesystem socket removes the first one's socket file and takes the name: the path form
  has no protection against two owners.
- `queue_depth` is not enforced: the kernel socket buffer bounds what is in flight.
  `try_send` returns `WF_FULL` on `EAGAIN` and `WF_UNAVAILABLE` without a peer. When the peer
  disconnects, `resets` is counted and the owner accepts a new connection. Records that were
  sent to a peer which then went away without reading them were counted in `sent`.
- **Heartbeat (R20).** Each end sends an 8-byte control record to the other, at most every
  20 ms and only once its previous records have been read (beats never pile up in the
  socket buffer). The sender's records travel with the data and are skipped by `try_recv`
  (they never reach the caller and are not counted in `received`); the receiver's travel in
  the otherwise unused reverse direction and are read by the sender's `heartbeat()`. A data
  frame counts as a beat of the sender too. `stop()` and `release()` send a goodbye record
  first, so the other end tells an orderly close (`closed`) from a hang-up (`peer_lost` at
  once, `heartbeat()` returns `WF_IO`). The sender's `heartbeat()` also accepts (or makes) a
  new connection while no data is sent, so a restarted receiver is `alive` again
  (`peer_back`) without waiting for traffic. While records wait unread on the receiving end
  (its ingress pool is full), `heartbeat()` returns `WF_FULL`: the peer's latest beat may be
  among them, so the watch gives no verdict and restarts its timeout; a hung sender behind
  a stalled receiver is reported once the receiver reads again. An 8-byte frame that would
  read as a control record is refused by `try_send` (`WF_INVALID`); no framed message is
  that short. A goodbye that cannot be sent because the peer's buffer is full reads as a
  hang-up. Every use of the socket is under one lock, as `heartbeat()` runs on the thread in
  `wf_app_wait`, concurrently with the data path.
- One direction per link, as on the ring: `try_send` on the receiving end and `try_recv` on
  the sending end return `WF_INVALID`.
- An empty record from a connected peer is not the end of the stream: `try_recv` returns
  `WF_INVALID`, counts `malformed` and keeps the connection; the record behind it is
  delivered by the next call. The connection is closed when the peer has really hung up.
- `stop()` closes the connection and stays stopped: the data calls return `WF_UNAVAILABLE`
  and accept or connect nothing until `start()` is called again. A second process that
  connects to a listening owner while the first is connected waits in the kernel's queue and
  is accepted when the first has gone.

### Frame

`u32 type_hash32 | u32 seq | u32 payload_len | u32 flags | u64 send_time_us`, little endian,
followed by the encoded payload. `seq` counts frames accepted by the transport on one
connection, starting at 0. `flags` was 0 until WINNF-TIME2 and every receiver ignored it;
now bit 31 (`WF_FRAME_F_STAMP_NS`) says that bits 0..9 (`WF_FRAME_STAMP_SUBUS_MASK`) hold the
sub-microsecond rest of the commit time, 0..999 ns: the commit time is `send_time_us * 1000 +
rest`. The runtime's remote connections always set it. An older receiver ignores the flag and
reads `send_time_us` as before; a frame of an older sender (no flag) is read in µs; a rest
above 999 is ignored (µs only). Other bits stay 0. `wf_frame_stamp_write` /
`wf_frame_stamp_read` (`wf/wf_time_ext.h`) write and read it.

### Trust model

The transports connect the processes of one deployment, started by one user on one machine.
They detect mistakes and faults (a second instance, a dead process, a damaged header, a
malformed frame); they are not a security boundary against a hostile local process.

- **Frame content.** The ingress rejects, counts (`malformed`, `version_mismatch`) and never
  delivers: a frame shorter than the header, a length field that disagrees with the frame, a
  payload above `max_wire_bytes`, a wrong type hash, a payload the decoder refuses. It does
  not reject a replayed frame, an older frame or a frame with `flags` other than 0: those are
  delivered. `seq_gaps` grows whenever `seq` is not the expected next value, forwards or
  backwards; `seq_backwards` counts the backward ones (same or older number) on their own, so a
  replay is visible in the stats and the `wf run` report. Replay is flagged, not rejected: the
  header has no authentication that would tell a replay from a sender that restarted at 0, and
  rejecting would cut that sender off. The expected value follows every frame that was read,
  malformed ones included. There is no checksum and no authentication: whoever can write to the ring or the
  socket can deliver any well-formed message.
- **Who can open the objects.** The ring object is created with mode 0600 in `/dev/shm`. The
  attaching end checks the size, geometry and epoch of whatever has the name, not its owner
  (`st_uid`) or mode. Another local user who creates the name first cannot be removed by the
  real owner in a sticky directory: `init()` fails (`WF_STATE` or `WF_IO`), which is a denial
  of service, not a takeover. Abstract-namespace unix
  sockets have no access control at all, and the peer's credentials (`SO_PEERCRED`) are not
  checked; use the filesystem form in a directory with suitable permissions to restrict it.
- **Liveness (review 02, R20).** The locks tell a starting process whether an owner or a
  peer is alive; they are not used on the data path, so a killed peer still counts as
  attached there (a sending owner fills the ring and then reports `WF_FULL`, a receiving owner
  reads `WF_EMPTY`; a peer that comes back attaches again, `resets` on the owner). Peer
  liveness is detected next to the data path: the ring header holds a heartbeat counter per
  end (`owner_beat`, `peer_beat`, layout ABI 3), advanced by `wf_transport_v1.heartbeat`.
  A `wf_link_watch` per link (generated for every link of a process, ticked by `wf_app_wait`
  about every 10 ms) notes on its own clock when the peer's counter last moved. A peer that
  is still attached but whose counter has not moved for the timeout is `peer_lost` (counted
  once per loss, logged once; `peer_back` when it beats again); a peer that stopped the link
  in an orderly way is `closed`, not lost. The timeout is `WF_PEER_TIMEOUT_MS` (environment,
  POSIX; or the build definition), default 2000 ms. WF_RESULT reports `links` with
  `peer_state`, `peer_lost`, `peer_back`, `beats_seen`, `last_seen_ms` and `timeout_ms`, and
  `wf run` totals `peer_lost` and puts the gap of a link whose peer was lost down to that
  loss (`reconciliation.status = "peer_lost"`) instead of "unaccounted". This is detection
  of a dead or hung process, **not security**: any local process that can open the ring can
  keep a beat going. `unix_socket` links are watched the same way (see
  `wf_transport_unix_socket` above): a hung peer is `peer_lost` after the timeout, and a peer
  whose connection ends without a goodbye record (end of stream, `ECONNRESET` or `EPIPE`: its
  process died) is `peer_lost` at once; a restarted peer that connects again is `alive`
  (`peer_back`). Every built-in transport has a heartbeat; `unsupported` is left for a
  plug-in transport without one. A process stopped in a debugger also stops beating and is
  reported lost. Supervising processes is
  still the job of `wf run`, which ends the run when a process exits.
- **Run id.** Everything is keyed by `WF_RUN_ID`. Two runs with the same id on one machine
  are the "second owner" case above: the second fails to start. In containers with separate
  pid namespaces that share `/dev/shm` the locks still work; the pid shown in the log line
  is the other namespace's number.

## Platform notes

### POSIX / Linux

- `wf_context_config.stack` is used as the thread stack when it is at least
  `PTHREAD_STACK_MIN` + 48 KiB. Otherwise (NULL, which is what generated Linux processes pass,
  or too small) `pthread_create` maps a stack of `stack_bytes`, raised to that same floor
  (64 KiB with glibc on x86-64) and rounded up to a page: the model's `stack_bytes` is the real
  stack, so a context that needs more than the model declares crashes on Linux as it would on
  a target (R11 of review 02). Small sizes meant for an RTOS (8 KiB) get the floor. Builds with
  AddressSanitizer or ThreadSanitizer keep at least 256 KiB, because the instrumentation
  multiplies stack use.
- Locks are priority-inheritance mutexes. Events are a mutex and a condition variable on
  `CLOCK_MONOTONIC`.
- SIGINT and SIGTERM are caught by `wf_runtime_init`. The first one only sets a flag;
  `wf_app_wait` and `wf_transport_wait_ready` observe it, and the program stops in order.
  `wf_termination_requested()` reads the flag, and `wf_app_stop_requested()` is true from
  that moment on, also before `wf_app_wait` is entered, so a start-up loop that polls either
  of them (the generated wait for the links of a process does) ends at the first signal
  instead of after its timeout.
  If the program is still alive when another SIGINT or SIGTERM arrives one second or more
  after the first, that signal ends the process at once with its default action: nothing is
  cleaned up, and a `shm_ring` owner leaves its object in `/dev/shm` (the next owner with the
  same name finds no live owner behind it and replaces it). Signals less than a second apart count as one request, because
  `timeout` and process supervisors signal the process and its group in the same instant.
  So a program that is not in `wf_app_wait`, or that hangs, can be stopped with two Ctrl-C
  or `kill` a second apart, without SIGKILL. `wf_runtime_shutdown` restores the handlers
  that were installed before.

### FreeRTOS simulator

- Kernel: FreeRTOS-Kernel V11.2.0, commit `0adc196d4bd52a2d91102b525b0aafc1e14a2386` (MIT),
  fetched by `third_party/fetch_freertos.sh` into `third_party/freertos/` (git-ignored).
  The script verifies the commit id.
- `FreeRTOSConfig.h`: static allocation only (`configSUPPORT_DYNAMIC_ALLOCATION 0`),
  32 priorities, 10 kHz nominal tick, software timers off. All kernel objects the runtime
  creates live in the caller's opaque storage.
- `main()` creates a start-up task at the highest priority, starts the scheduler and runs
  `wf_main` in that task. When `wf_main` returns, the scheduler ends and the process exits
  with its return value.
- Every context needs `stack` and `stack_bytes`: NULL is refused with `WF_INVALID`, fewer
  than 64 stack words (512 bytes on the 64-bit host) with `WF_TOO_SMALL`. The simulator port runs each task on a host thread stack, so stack sizing is
  **not** exercised here.
- Locks are critical sections, kept to a few instructions. FIX-RT R15: the REMOTE path no
  longer encodes or calls the transport inside one; that work is under the connection's
  sending mutex, a FreeRTOS mutex (priority inheritance) that other tasks wait on asleep, with
  interrupts and the tick running (see Connections, Threading). `wf_log` formats its line
  under a mutex too and holds the console's critical section for the write only (see Console
  output). `wf_osal.h` lists no exception left.
- The simulator port itself calls `malloc` when a task is created and `free` when it is
  deleted. That is third-party host emulation, outside the runtime. With `wf_heap_guard`
  linked those calls are counted; they are violations only if a strict thread makes them
  after `wf_heap_freeze()`. Create and stop contexts from `wf_main`.
- Handlers must not call blocking host functions (`printf`, `sleep`, file I/O): a host call
  that blocks the thread of the running task stalls the whole simulated scheduler. Use
  `wf_log`, `wf_write_line` and the runtime's own calls.
- Timing: the tick is produced by a host thread and delivered with a signal. A sleeping
  context wakes within about one tick of its deadline on an idle host (0.1 to 0.2 ms), so
  1 ms timers work, with occasional overruns counted in `timer_overruns`. This says nothing
  about a real R5.
- SIGINT and SIGTERM end `wf_app_wait` as on Linux, and a later second signal ends the
  process, by the same rule.

## Tests

| CTest name | Covers |
|---|---|
| `test_pool` | geometry, exhaustion, foreign and double release, concurrent acquire/release |
| `test_context` | posting, ordering, full queue, stop/drain/timeout, restart, timers (period, SKIP, COALESCE, start/stop, the missed count seen by the handler), stats, requested versus effective scheduling |
| `test_conn` | DIRECT, LOCAL_QUEUE and REMOTE; all four overflow policies; ownership; deadline counting; pending/flush/retry; multi-thread stress |
| `test_ingress` | decode and delivery, malformed frames, hash mismatch, sequence gaps, overflow policies, deadline, poll handler |
| `test_app` | lifecycle order, failure roll-back, configure/query rules, stop request, wait reasons |
| `test_shm_ring` | geometry checks, wrap-around, full/empty, mismatch (`WF_VERSION`), owner and peer restart, a second owner refused while the first process lives and accepted after it was killed, two processes exchanging 100000 frames |
| `test_unix_socket` | abstract and filesystem sockets, reconnect, limits |
| `test_heap_guard` | no allocator call during a 20000-message run after freeze, nor during connect / disconnect, life-cycle and capacity calls; injected `malloc`/`free` are detected |
| `test_*_freertos` | the eight portable tests (`test_pool`, `test_context`, `test_conn`, `test_ingress`, `test_app`, `test_sca`, `test_verdict`, `test_review02_local`) as FreeRTOS tasks |
| `test_review02_local` | regressions for review 02: exact accounting when the destination context queue (2 events) is smaller than what four producers commit, for all four overflow policies (80000 messages each; `WF_REVIEW02_LONG=1`: 800000); a context stopped with messages in flight (`dropped_at_stop`, all blocks back, clean restart); a timer period near `UINT64_MAX` is refused; `queue_depth` 1 and 2 with `DROP_OLDEST` and `KEEP_LATEST` |
| `test_review02_transports` | regressions for review 02 (Linux only): a REMOTE connection that commits while its peer attaches for the first time loses nothing (2000 attaches of 64 messages; `WF_REVIEW02_LONG=1`: 200000) and the owner never reports `WF_VERSION` meanwhile; a second sender, receiver or owner process is refused and the first is undisturbed; `release()` leaves a foreign object alone; forged head, tail, slot length, slot index and peer epoch plus 20000 rounds of random index damage never produce a duplicate, reordered or invented frame; index wrap through 2^32; endpoint names that used to collide; an empty unix-socket record |
| `test_sca` | disconnect and reconnect of DIRECT, LOCAL_QUEUE and REMOTE connections, also while a sender runs in another context; the connection table; per-component life cycle mixed with the whole-application calls; property kinds; string, struct and sequence properties; capacity, usage, admin and operational state, including two contexts competing for one unit |
| `test_sca_remote` | the same disconnect / reconnect under a running sender with real shm_ring and unix_socket sending ends and an ingress on the other side (Linux only) |
| `test_verdict` | a failure reported from a handler is final, keeps its reason, and the process exits with 1 although `wf_main` returns 0 |
| `test_signal` | a program that ignores the first SIGINT or SIGTERM survives a second one in the same second and is ended by one that comes later; a program in `wf_app_wait` stops on the first. `test_signal_freertos` runs the same checks against a FreeRTOS-simulator program |
| `test_freertos_sim` | a FreeRTOS-simulator process and a Linux process exchange 20000 request/response frames over two shm rings; clean exit on a stop request and on SIGTERM |
| `test_time` (and `test_time_freertos`) | WINNF-TIME: terminal time never decreases over 10^6 reads and matches `wf_now_us`; unknown timebases before the first reference; conversion golden vectors (rate estimate, TAI ↔ terminal ↔ UTC round trips, leap second); uncertainty = base + resolution + ppb × elapsed, saturation; specific and transceiver times advance; one seqlock writer against two readers (20000 writes, no torn read; clean under ThreadSanitizer); one-shot timers, `wf_timer_start_at` before and after the context starts, in the past, and in TAI |
| `test_loan_tag` (also `_freertos`, `_baremetal`) | R14 of review 02: a late release, commit or cancel through the `wf_loan` handle of an earlier loan of a re-loaned block (pool, DIRECT connection, eviction by `drop_oldest`) is refused and counted in `stale_loan_refused`, the new holder keeps its block; NULL and foreign handles are invalid, not stale; the 24-bit tag wraps after 2^24 loans; the pointer calls are unchanged |
| `test_remote_lock` (also `_freertos`, `_baremetal`) | R15 of review 02 (FIX-RT): `wf_osal_mutex` exclusion (bare metal: a re-entry is counted in `mutex_reentries`); while a REMOTE commit runs a 30 ms encoder, another context takes the connection's short lock many times, each time in microseconds (bare metal: `max_lock_held_us` stays below 2 ms); four committers with a transport that refuses every 7th frame: every sender's messages arrive in order, the wire sequence has no gap, `try_send` never overlaps; while a flush is sending, a loan under `drop_oldest` waits and evicts nothing, under `return_full` it still gets `WF_FULL` with nothing lost; `drop_new` still drops at commit. Against the earlier `wf_conn.c` the lock-time checks fail on all three platforms |
| `test_log_lock` (also `_freertos`, `_baremetal`) | R15 of review 02 (FIX-RT), logging: for 6 KB lines of 300 `%.17g` conversions the console lock is held for the write only, several times shorter than the formatting (POSIX and FreeRTOS; bare metal has no console critical section); four contexts logging at once: every line whole and in order per logger; `wf_log` before `wf_runtime_init` works; bare metal: no mutex re-entry |
| `test_peer_liveness` | R20 of review 02 (Linux only): a shm_ring peer that stops beating while attached is `peer_lost` after the timeout and counted once, `alive` again when it beats (`peer_back`), `closed` (not lost) after an orderly stop; a forked peer process killed with SIGKILL is reported lost; unix_socket at either end: a hung peer is lost after the timeout and back when it runs again, a data frame counts as a beat, an orderly stop by either end is `closed`, records waiting unread give no verdict, a killed peer process is lost at once (well inside a 30 s timeout) and a restarted one is back (`peer_back`) with no data sent, control records never reach the caller, and heartbeat ticks alongside sending and receiving threads lose or reorder nothing (TSan build); a transport without heartbeat is `unsupported` |
| `test_log_console` | n5 of review 04 (Linux only): a `wf_logl` console line carries a `[seconds.microseconds]` time stamp and the level; levels above `wf_log_set_level` are not printed but stay in the log service |

## Limits

- **No real RTOS target.** The FreeRTOS platform runs on the Linux simulator port only. A
  target port needs: a tick- or timer-based `wf_osal_now_us`, a console writer (UART), a
  shared-memory or mailbox transport driven by the target's IPC, and a review of every
  critical section. `wf_osal_freertos.c` contains simulator-specific parts under
  `WF_FREERTOS_POSIX_SIM`.
- **No timing claims.** Tests check function and counters. They do not measure latency or
  jitter, and simulator numbers do not transfer to hardware.
- The Cortex-R5 check is compile-only, for the OS-neutral core.
- `shm_ring` is single producer, single consumer, polled. `unix_socket` is Linux only.
- Ingress deadlines assume sender and receiver share a monotonic clock.
- One process-wide `wf_app_wait` at a time; `wf_log` lines are limited to 8192 bytes.
- `wf_app_disconnect` acts on the sending end. In a process that holds only the receiving end
  of a connection it records the state and the frames keep arriving until the sending process
  disconnects.
- Capacity is tracked for at most 16 allocation properties per component, one property per
  call. A set of allocations is not atomic: the caller undoes the earlier ones if a later one
  fails.
- The SCA-shaped operations here are an in-house, SCA 4.1-aligned life cycle. Nothing in this
  directory has been checked against the official specification text, IDL or DTDs.
- The heap guard counts allocator calls made by code linked into the executable. It does not
  see allocations inside shared libraries, `mmap` or `brk` (see "Heap guard").
- Sanitizer runs cover the POSIX platform, not the FreeRTOS simulator.
