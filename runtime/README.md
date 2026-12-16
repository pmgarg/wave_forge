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

Without the FreeRTOS checkout the POSIX platform builds alone (11 tests). With it, the seven
portable tests are also built as FreeRTOS tasks and a two-process test is added (19 tests).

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
  event queue is full, commit returns `WF_FULL` (`RETURN_FULL`) or `WF_DROPPED` (other
  policies) and the message is discarded; size `queue_capacity` of a context to the sum of
  the `queue_depth` of everything that feeds it and this cannot happen. If the context is
  stopping, commit returns `WF_UNAVAILABLE`.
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
| `dropped` | discarded by the overflow policy: a new message that was not accepted (`drop_new`, not in `sent`) or an accepted one that was evicted before it left (`drop_oldest`, `keep_latest`; in `sent`, never in `delivered`) |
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
only meaningful with one sender. The REMOTE frame scratch buffer is guarded by the
connection's lock.

A message still waiting in a connection when its destination context is stopped is abandoned
(it is neither delivered nor counted). Re-initialise the connection before reusing it.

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
- Deadline and handler argument use the sender's commit time carried in the frame
  (`send_time_us`). Sender and receiver must therefore share a clock, which holds for
  processes on one Linux host and does not hold across real processors.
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
- `wf_app_release`: reverse order. `WF_STATE` while any component is running, and when there
  is nothing to release. `FAILED` components are released too.
- An operation that is NULL in `wf_component_ops` counts as success.
- `RELEASED` is final and `FAILED` can only be released. A component is not initialised a
  second time in the same process; that includes the components of an application whose
  `wf_app_initialize` failed. To run it again, start the process again.
- A component table with a NULL entry is refused with `WF_INVALID` by `wf_app_initialize`,
  `wf_app_start`, `wf_app_stop` and `wf_app_release`, before any operation is called.
- `wf_component_state(c)` reads the recorded state from any thread;
  `wf_component_running(c)` is the same test for `RUNNING`.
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
  under the console lock and writes it with one newline at the end (added only when the text
  has none). Longer output is truncated. Lines from different threads do not interleave.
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

A result line should therefore name them as what the guard saw (for example
`heap_calls_seen_by_guard`), not as the allocations of the process. To measure the whole
process, use an outside recorder (an `LD_PRELOAD` interposer, or `ltrace`/`strace`); the
runtime does not ship one. Start contexts before `wf_heap_freeze()`.

## Transports

Both implement `wf_transport_v1`. `init(state, cfg)` must be called by the wiring code.
`start()` may be called by the wiring code (`wf_transport_wait_ready` wraps the retry loop)
but need not be: connections and ingresses start their transport on first use.

Names: the transport derives the system name from the endpoint as
`wf.<endpoint>.<WF_RUN_ID>`, with every character outside `[A-Za-z0-9._-]` replaced by `_`
and `WF_RUN_ID` taken from the environment (`0` when unset). **Callers pass the plain link
name; the runtime appends the run id itself.** Names that are too long are shortened and
made unique with a hash.

### `wf_transport_shm_ring`

- Single producer, single consumer ring of fixed-size slots in a POSIX shared memory object
  (`/dev/shm/wf.<endpoint>.<run id>`). One direction per ring.
- The owner creates the object in `init()` (removing a stale one of the same name first) and
  unlinks it in `release()`. The other end attaches in `start()` or on first use, retrying
  once per millisecond. Initialise all transports of a process before waiting for any peer.
- Data path: two atomic loads, one `memcpy`, one atomic store. No system call, no lock, no
  blocking, so it is usable from a FreeRTOS simulator task. The receiver polls.
- Capacity is `queue_depth` frames of up to `max_frame_bytes`. `try_send` returns
  `WF_UNAVAILABLE` until the other end is attached, `WF_FULL`
  when the ring is full, `WF_TOO_SMALL` for an oversized frame; `try_recv` returns `WF_EMPTY`
  when there is nothing, `WF_TOO_SMALL` when the caller's buffer is too small (the frame is
  discarded and counted `malformed`).
- Both ends must agree on `max_frame_bytes`, `queue_depth`, direction and runtime ABI;
  otherwise `start()` and the data calls return `WF_VERSION`.
- Restart: the header carries an epoch chosen by the owner. A peer whose owner closed, or
  whose mapping no longer belongs to the name (checked every 100 ms when idle or blocked),
  detaches, counts `resets` and attaches to the new object. The owner counts `resets` when a
  new peer generation attaches. Frames already in the ring when the sender leaves are still
  delivered. Frames in a ring that is replaced are lost.
- A frame becomes visible to the receiver only when the sender publishes the new head after
  the copy, so a sender that dies in the middle of a write loses that one frame and nothing
  else. There is no wake-up of the receiver: latency is the receiver's poll period.

### `wf_transport_unix_socket`

- One `SOCK_SEQPACKET` connection per link; the owner listens, the other end connects; all
  calls are non-blocking. Linux only: do not bind it to a link that ends in an RTOS domain.
- Default address is in the abstract namespace. `plugin_config` may point to a
  `wf_unix_socket_config` with a directory for a filesystem socket (removed on release).
- `queue_depth` is not enforced: the kernel socket buffer bounds what is in flight.
  `try_send` returns `WF_FULL` on `EAGAIN` and `WF_UNAVAILABLE` without a peer. When the peer
  disconnects, `resets` is counted and the owner accepts a new connection.

### Frame

`u32 type_hash32 | u32 seq | u32 payload_len | u32 flags | u64 send_time_us`, little endian,
followed by the encoded payload. `flags` is 0. `seq` counts frames accepted by the transport
on one connection, starting at 0.

## Platform notes

### POSIX / Linux

- `wf_context_config.stack` is used as the thread stack when it is at least
  `PTHREAD_STACK_MIN` + 48 KiB; otherwise (NULL or too small) the thread gets a 256 KiB
  stack from `pthread_create`. Small model stack sizes meant for an RTOS therefore still work
  on Linux.
- Locks are priority-inheritance mutexes. Events are a mutex and a condition variable on
  `CLOCK_MONOTONIC`.
- SIGINT and SIGTERM are caught by `wf_runtime_init`. The first one only sets a flag;
  `wf_app_wait` and `wf_transport_wait_ready` observe it, and the program stops in order.
  If the program is still alive when another SIGINT or SIGTERM arrives one second or more
  after the first, that signal ends the process at once with its default action: nothing is
  cleaned up, and a `shm_ring` owner leaves its object in `/dev/shm` (the next owner with the
  same name replaces it). Signals less than a second apart count as one request, because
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
- Locks are critical sections. A REMOTE commit therefore encodes and copies one frame inside
  a critical section, and `wf_log` formats inside one. That is acceptable in simulation and
  needs review for a real target.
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
| `test_shm_ring` | geometry checks, wrap-around, full/empty, mismatch (`WF_VERSION`), owner and peer restart, two processes exchanging 100000 frames |
| `test_unix_socket` | abstract and filesystem sockets, reconnect, limits |
| `test_heap_guard` | no allocator call during a 20000-message run after freeze, nor during connect / disconnect, life-cycle and capacity calls; injected `malloc`/`free` are detected |
| `test_*_freertos` | the seven portable tests (`test_pool`, `test_context`, `test_conn`, `test_ingress`, `test_app`, `test_sca`, `test_verdict`) as FreeRTOS tasks |
| `test_sca` | disconnect and reconnect of DIRECT, LOCAL_QUEUE and REMOTE connections, also while a sender runs in another context; the connection table; per-component life cycle mixed with the whole-application calls; property kinds; string, struct and sequence properties; capacity, usage, admin and operational state, including two contexts competing for one unit |
| `test_sca_remote` | the same disconnect / reconnect under a running sender with real shm_ring and unix_socket sending ends and an ingress on the other side (Linux only) |
| `test_verdict` | a failure reported from a handler is final, keeps its reason, and the process exits with 1 although `wf_main` returns 0 |
| `test_signal` | a program that ignores the first SIGINT or SIGTERM survives a second one in the same second and is ended by one that comes later; a program in `wf_app_wait` stops on the first. `test_signal_freertos` runs the same checks against a FreeRTOS-simulator program |
| `test_freertos_sim` | a FreeRTOS-simulator process and a Linux process exchange 20000 request/response frames over two shm rings; clean exit on a stop request and on SIGTERM |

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
