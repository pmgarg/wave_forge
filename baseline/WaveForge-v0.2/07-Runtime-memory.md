# 07 — Runtime architecture, deterministic memory and execution

Version 0.2 · 2026-12-16

**Purpose.** This document describes the WaveForge v0.2 runtime library and its memory design:
the objects, the OS abstraction and the two platforms, the four memory profiles and exactly what
each one claims on Linux and on the RTOS, how the claim is enforced, the memory ledger the
compiler computes, guidance for C++ and polymorphic memory resources, and what is not claimed. It
follows the section structure of the v0.1 document.

> **Changes from v0.1**
> - The runtime API is **defined**: one C11 header, `wf/wf.h`, ABI 1 (copied in
>   `contracts/wf.h`). v0.1 had a transport ABI proposal only.
> - Every object is **caller-allocated opaque storage**; generated code defines all of it
>   statically. v0.1 described the policy without a concrete object model.
> - Message storage is a fixed-block pool with a **loan API**. Taking a block from a pool is
>   treated as an ownership transfer, not as allocation, in every profile. v0.1 distinguished
>   pool checkout between `STATIC_ONLY` and `NO_HEAP`; v0.2 does not (section 1).
> - **Enforcement in v0.2 is the link-time heap guard plus tests.** v0.1's first step, static
>   analysis through the Clang AST, is replaced by a lighter scanner of user code in the optional
>   agent layer; the symbol and map-file audit is not built.
> - The **memory ledger** is computed by the compiler from the model instead of declared as a
>   `static_bytes` budget per component. In v0.2 it is an estimate that covers stacks and message
>   pools.
> - The **RTOS platform is real FreeRTOS** on its POSIX simulator port, with static allocation
>   only. Bare metal and its cooperative loop are out of scope.

**Status.** The header exists and compiles as C11 and C++17. The POSIX platform, the core objects,
the two transports and the heap guard are implemented and under test; the FreeRTOS platform is
being implemented. See `docs/status.md` for test results.

![Runtime blocks](diagrams/04-runtime-blocks.svg)

## 1. Memory policy: precise definitions

Two statements hold for every profile:

- **The runtime never calls the allocator.** No `malloc`, `calloc`, `realloc`, `free` or `new`,
  on any platform, at any time. It works only on storage it is given.
- **Generated code never calls the allocator.** Every object is a static definition in the
  generated assembly file, sized from the model.

The memory profile of an implementation says what the **user's hooks** may do.

| Profile | Allowed in user code | Prohibited | Enforcement in v0.2 |
|---|---|---|---|
| `STATIC_ONLY` | Fixed-size state in the state struct; loans from connection pools | Any allocator call, at any time | Context marked strict; the heap guard counts every allocator call after the freeze point |
| `NO_HEAP` | The same | Any allocator call, at any time | Context marked strict; on FreeRTOS the kernel is also built with dynamic allocation off |
| `INIT_ONLY` | Allocation during `on_initialize` and configuration, none once started | Any allocator call after the freeze point | Context marked strict; the heap guard counts calls after the freeze point |
| `MANAGED` | Ordinary code | Nothing; no memory claim is made | Context not strict; not checked |

Points a reviewer should note:

1. **`STATIC_ONLY` and `NO_HEAP` are enforced identically in v0.2.** v0.1 separated them by
   whether a pool checkout counts as allocation. In v0.2 every message travels in a pool block
   through the loan API, in every profile, so that distinction cannot be kept. The two names
   remain so a model can record intent: `STATIC_ONLY` for a component whose only variable-lifetime
   memory is message loans, `NO_HEAP` for one that will run on a target built without a heap.
2. **Before the freeze point the guard does not distinguish profiles.** `on_initialize` runs
   before `wf_heap_freeze`, so an allocation there is counted in the total but is a violation for
   no profile. "At any time" for `STATIC_ONLY` and `NO_HEAP` is therefore a rule for the author,
   supported by the user-code scanner of the agent layer (`wf agent check`) and by review, not by
   the heap guard.
3. **A pool loan is not allocation.** Blocks are equal-sized, pre-created, bounded by the model's
   queue depth, and acquire and release are O(1). Exhaustion returns a status; nothing grows.

### What each profile claims, per platform

| | Linux (`native_process`, `target`) | FreeRTOS (`freertos_posix_sim`, `target`) |
|---|---|---|
| Runtime and generated code | No allocator call | No allocator call; tasks, queues and semaphores are created with the static APIs |
| Strict profiles | No allocator call from the component's contexts after the freeze point, shown by the heap guard in a `--strict` build | The same; in addition `configSUPPORT_DYNAMIC_ALLOCATION` is 0, so the kernel has no heap to call |
| `MANAGED` | No claim | Not recommended; no claim |
| Whole process | **No claim.** The C library, the loader and the kernel allocate on their own behalf, for example when a thread is created | On the simulator the host process is still a Linux process; the claim covers the FreeRTOS application, not the simulator port's internals |
| Timing | Linux scheduling is not a hard deadline guarantee | The simulator proves function, not timing |

## 2. Static memory planning

All storage comes from one place: static definitions in `gen/processes/<process>/assembly.c`.

| Object | Storage | Sized by |
|---|---|---|
| Context | `wf_context` (opaque) + event queue array + stack array | Number of events that can be pending: inbound queue depths, timers and a margin; `stack_bytes` from the model (static array on the RTOS; on Linux the thread stack is the OS's) |
| Timer | `wf_timer` (opaque) | One per model timer, plus the I/O poll timer |
| Connection | `wf_conn` (opaque) + pool storage | `WF_POOL_STORAGE_BYTES(sizeof(Msg), queue_depth)` |
| Ingress | `wf_ingress` (opaque) + pool storage + frame scratch | The same pool formula; scratch is 24 + maximum wire bytes |
| Remote sender | frame scratch | 24 + maximum wire bytes |
| Transport | `wf_transport_state` | 512 bytes |
| Component | instance struct with the user state embedded by value | `sizeof` |

Pool storage: each block is the message struct plus 16 bytes of metadata, rounded up to 16:
`count × align_up(block_bytes + 16, 16)`.

### The memory ledger

The compiler computes a ledger per instance from the model alone, before anything is built.
For the reference waveform in deployment `host_linux` (`wf plan … --deployment host_linux`):

| Instance | Stacks | Inbound message pools | Estimate |
|---|---|---|---|
| `app` | 131 072 (contexts `gen` and `rxc`, 65 536 each) | 18 432 | 149 504 |
| `mac` | 65 536 (context `sched`) | 28 160 | 93 696 |
| `phy` | 65 536 (context `phy`) | 9 728 | 75 264 |
| Total | 262 144 | 56 320 | 318 464 |

How the pool figures arise. The ledger estimates a message struct as its field bytes plus 8,
rounded up to 8: `Pdu` is 4 + 2 + 2 + 256 = 264, so 272; `Burst` is 4 + 4 + 2 + 256 = 266, so 280.
A block is the estimate plus 16, rounded up to 16: 288 for `Pdu`, 304 for `Burst`.

| Connection | To | Depth × block | Bytes |
|---|---|---|---|
| `c_mac_app` (`Pdu`) | `app` | 64 × 288 | 18 432 |
| `c_app_mac` (`Pdu`) | `mac` | 64 × 288 | 18 432 |
| `c_phy_mac` (`Burst`) | `mac` | 32 × 304 | 9 728 |
| `c_mac_phy` (`Burst`) | `phy` | 32 × 304 | 9 728 |

What the v0.2 ledger does **not** include, so that its number is read correctly: the opaque
runtime objects (128 bytes per pool and per timer, 1024 per context, 640 per connection and per
ingress, 512 per transport), context event queues, frame scratch buffers, the second pool a
cross-process connection needs on the receiving side, shared-memory rings, the user state, code
and read-only data. The ledger entry says so itself (`"note": "estimate from the model; the build
reports measured sizes"`). The measured figure is the `sizeof` total of the static objects in the
built assembly and the linker map. Extending the ledger to every object, and checking it against
the map file, is listed as follow-up work.

(The v0.1 illustrative ledger, 21 408 bytes for a 16-slot queue of 262-byte payloads with a
16 384-byte stack, was a hand calculation for one queue. v0.2 computes the ledger for the whole
assembly, with the limits above.)

### Stack sizing

`stack_bytes` is declared per context, minimum 1024. On Linux it is the size requested for the
thread; the reference model uses 65 536. On the RTOS it is the size of a static array handed to
the task; the reference RTOS implementation of the MAC uses 8 192. The value is the author's
estimate. v0.2 does not analyse stack depth; the measure is the RTOS high-water mark on the target
and a guard margin. A stack measurement is evidence for the runs made, not a proof.

## 3. C pool contract

`wf_pool` is a fixed-block pool on caller-provided storage.

| Call | Behaviour |
|---|---|
| `wf_pool_init(pool, storage, storage_bytes, block_bytes, count)` | Lays out `count` blocks; checks the storage is large enough |
| `wf_pool_acquire(pool, &block)` | O(1); `WF_EXHAUSTED` when empty; safe from any thread |
| `wf_pool_release(pool, block)` | O(1); `WF_INVALID` for a pointer that is not a block of this pool or is already free |
| `wf_pool_get_stats` | `capacity`, `in_use`, `high_water`, `acquired`, `released`, `exhausted`, `invalid_release` |

Differences from the v0.1 pool contract: the handle is the block pointer, validated against the
pool's range and a per-block state, rather than an `{index, generation}` pair; there is no
zeroise-on-release option; pools are per connection, so a block never moves between pools.
User code does not call the pool directly; it uses `loan`, `commit` and `cancel` on a port.

## 4. C++ and PMR

The native backend generates C in v0.2 and user hooks are C. The schema already admits `cpp` as an
implementation language, and the guidance for C++ user code is fixed now so it does not have to be
relaxed later.

- `std::pmr` lets code choose where memory comes from; it does not remove allocation by itself.
- The supported pattern is a static buffer with a **null upstream**:
  `std::pmr::monotonic_buffer_resource arena{buf, sizeof buf, std::pmr::null_memory_resource()}`.
  When the buffer is exhausted the null resource throws `std::bad_alloc`; it does not return null
  and it does not fall back to the heap. That failure must be handled during initialisation.
- Reserve everything during `on_initialize` (profile `INIT_ONLY`), then only index. No `resize`,
  `reserve`, `push_back` or copy of a container after start.
- A monotonic resource never returns individual allocations; repeated growth exhausts it. Pool
  resources may ask their upstream for more and give no latency bound.
- Never rely on the process-wide default resource. Nested containers must be given the resource
  explicitly.
- Not approved on a strict path: `std::vector`, `std::string`, `std::map`, `std::function`,
  `std::shared_ptr`, iostreams and exceptions crossing the C hooks. Prefer `std::array` and
  fixed-capacity containers.
- In builds without exceptions, use status-returning C pools or fixed-capacity containers instead
  of PMR.

**Limit of the heap guard for C++.** The guard wraps the C allocation functions at link time.
`operator new` is not wrapped by name. It is caught only when the `operator new` in use reaches a
wrapped `malloc` reference, which holds for a statically linked C++ runtime and does not hold when
`operator new` lives in a shared `libstdc++`. Until the wrap list covers the `operator new` and
`operator delete` family, a strict C++ component needs static linking of the C++ runtime or its
own replaced global operators.

## 5. Freeze and allocation enforcement

**The freeze point.** The generated `wf_main` runs: `wf_runtime_init` → static wiring →
`wf_app_initialize` → configure properties → **`wf_heap_freeze`** → `wf_app_start` → wait → stop →
release. From the freeze on, an allocator call from a strict thread is a violation.

**The heap guard.** A build with `--strict` links the CMake target `wf_heap_guard`, which adds
`-Wl,--wrap=` for `malloc`, `calloc`, `realloc`, `free`, `aligned_alloc` and `posix_memalign` and
provides the `__wrap_` functions. Each wrapper counts the call, and when the heap is frozen and the
calling thread is marked strict it counts a violation; then it calls the real function, so the
program keeps running and the test can report everything it found. The guard itself does not
allocate. Without the target, `wf_heap_guard_active()` is false and the counters stay at zero.

| API | Use |
|---|---|
| `wf_heap_freeze`, `wf_heap_thaw`, `wf_heap_frozen` | The freeze state |
| `wf_heap_thread_strict(bool)` | Marks the calling thread; contexts created with `strict_heap = true` mark themselves |
| `wf_heap_alloc_count` | All allocator calls observed |
| `wf_heap_violations` | Calls from strict threads after the freeze |
| `wf_heap_guard_active` | Whether the wrappers are linked |

**Result.** The process result line carries `heap_guard` and `heap_violations`. A non-zero count
makes the process exit non-zero and the run fail. The reference acceptance requires zero.

**What this does and does not show.**

- It shows that, in the runs made, no wrapped allocator function was called from a strict context
  after start-up. It is evidence from execution, so it covers the paths the tests exercised.
- `--wrap` rewrites references in the objects and static libraries being linked. A call made
  inside a shared library, an inlined or private allocator, `mmap` used directly, and the kernel
  are not seen.
- It is not a proof for all inputs. The deterministic scanner in the agent layer complements it by
  flagging allocation, blocking calls and unbounded constructs in user sources without running
  them; it is a tokenizer-level scan, not a compiler-grade analysis.
- On the RTOS the stronger statement comes from configuration: the kernel is built without a heap
  and all kernel objects are created statically.

v0.1 steps not built in v0.2: Clang-AST analysis with a per-profile allowlist, symbol and map-file
audit of the link closure, prefaulting and `mlock` on Linux, and signed evidence records.

## 6. Execution and timing services

**OSAL** (`runtime/include/wf/wf_osal.h`, internal to the runtime): thread or task creation with
caller-provided stack storage where the OS supports it, lock, event, monotonic clock, sleep,
CPU affinity, priority mapping, thread-local slots, termination-signal query, console output. The OS-neutral
core in `runtime/src` uses only this.

| Platform | Context | Notes |
|---|---|---|
| POSIX (`wf_platform_posix`) | A pthread | Supplies `main`, which calls `wf_main`. Real-time scheduling needs privilege and is opt-in: with `WF_RT_SCHED=1` model priorities 1..99 map to `SCHED_FIFO` on a best-effort basis; otherwise threads run under the default scheduler and priorities have no effect |
| FreeRTOS (`wf_platform_freertos_sim` on the host) | A task created with `xTaskCreateStatic` on the stack array from the model | `main` creates a start-up task that calls `wf_main`, then starts the scheduler. Tasks must not block in host system calls, so transports are polled |

**Context.** One dispatch loop over a bounded multi-producer event queue in caller-provided
storage. `wf_context_post` is nonblocking and callable from any thread; `WF_FULL` when the queue is
full. After a handler returns, the context releases the message block to its pool. Statistics:
`dispatched`, `posted`, `post_full`, `timer_fired`, `timer_overruns`, `queue_high_water`,
`max_handler_us`. `wf_context_stop(timeout_us)` drains what is queued within the timeout and
joins.

**Timers.** A timer belongs to a context and fires in it, as `fn(instance, NULL, now_us)`. It
keeps an absolute next deadline on the monotonic clock. When the context is late: `skip` drops the
missed periods and `coalesce` delivers one call for several; both add to `wf_timer_missed`, and
neither runs a burst of catch-up calls.

**Application manager.** `wf_app` holds a static table of components in start order (devices,
services, applications). `initialize` and `start` go forward with reverse rollback on failure;
`stop` and `release` go in reverse. It enforces the lifecycle states, finds components and
properties by id for `configure` and `query`, and `wf_app_wait` blocks the main thread until a
stop request, a termination signal or the duration.

**FPGA.** An FPGA component has no context, no stack and no heap. Its memory is registers and
FIFOs fixed at synthesis.

No schedulability analysis is done. Deadlines are measured and counted, per connection, on the
runs made. Worst-case execution time and priority assignment are the designer's; the agent layer's
analysers give hints (a deadline tighter than the receiver's service period, a queue too small for
the producer's rate).

## 7. Observability and fault policy

Bounded counters only; no payload is logged.

| Source | Counters |
|---|---|
| Pool | `capacity`, `in_use`, `high_water`, `acquired`, `released`, `exhausted`, `invalid_release` |
| Context | `dispatched`, `posted`, `post_full`, `timer_fired`, `timer_overruns`, `queue_high_water`, `max_handler_us` |
| Connection | `sent`, `delivered`, `full`, `dropped`, `deadline_miss`, `errors`, `high_water` |
| Ingress | `received`, `delivered`, `malformed`, `version_mismatch`, `dropped`, `deadline_miss`, `seq_gaps` |
| Transport | `sent`, `received`, `full`, `malformed`, `unavailable`, `resets`, `high_water` |
| Heap guard | `alloc_count`, `violations` |

`wf_log` writes one bounded line without allocating. The process result line reports instance
states and property values, connection and context counters and the heap figures.

Fault policy: a full queue follows the connection's declared overflow policy and is counted; a
hook reports failure through its status; a failing `initialize` or `start` rolls back in reverse
order; nothing retries without bound and nothing resizes. Counters show what happened in a run;
they do not replace integration tests on the target.
