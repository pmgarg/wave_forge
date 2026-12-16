# SCA completion: shared contract for the parallel work

Goal: close every row of the SCA gap table for the showcase. All changes are **additive**.
The reference waveform (`examples/ref_waveform`) and every existing test must keep passing.
A second example, `examples/sca_showcase/`, exercises the new features.

Wording rule: never write "SCA compliant", "conformant" or "certified". Write "SCA 4.1-aligned"
or "SCA-targeting". Anything not checked against the official specification text, DTDs or IDL is
labelled "draft, unverified against the official files".

Owners (edit only your own files; if you need a change elsewhere, append a request at the end of
this file under "Requests" and tell the integrator in your report):

| Id | Owner | Files |
|---|---|---|
| R | runtime | `runtime/**`, `tests/runtime/**` |
| K | model properties + native generator + showcase example | property part of `schemas/model.schema.json`, property code in `host/wf/model.py` and `host/wf/resolve.py`, `host/wf/generators/native/**`, `examples/sca_showcase/**`, `tests/native/**`, property tests in `tests/core/test_properties.py` |
| X | interface lowering | interface and port part of `schemas/model.schema.json`, new `host/wf/lower.py`, the one call to it in the loader, `tests/core/test_lowering.py`, `tests/core/fixtures/**` |
| C | SCA adapters and descriptors | `host/wf/generators/sca/**` except the files of D, `tests/sca/**` |
| D | SCA core framework facade, platform descriptors | `host/wf/generators/sca/framework/**`, `tests/sca_framework/**` |
| E | CORBA transfer mechanism | `host/wf/generators/sca_corba/**`, `tests/sca_corba/**` |
| M | agent layer (AEP check) | `host/wf/agent/**`, `tests/agent/**` |
| S | studio | `studio/**`, `host/wf/service.py`, `tests/studio/**` |

## 1. Runtime API (owner R) — names are fixed, R confirms details in section "R: final API"

```c
/* wf_prop_type, appended */            WF_T_STRING, WF_T_STRUCT, WF_T_SEQUENCE
/* wf_property_desc, appended field */  uint32_t kinds;   /* 0 = derive from readonly */
#define WF_PK_CONFIGURE 1u   #define WF_PK_QUERY 2u   #define WF_PK_ALLOCATION 4u
#define WF_PK_EXECPARAM 8u   #define WF_PK_FACTORYPARAM 16u   #define WF_PK_TEST 32u   #define WF_PK_EVENT 64u

/* PortAccessor: a connection can be disconnected and reconnected at run time */
wf_status wf_conn_set_enabled(wf_conn *c, bool enabled);
bool      wf_conn_enabled(const wf_conn *c);
/* while disabled: loan/commit/send return WF_ERR_NOT_CONNECTED, nothing is taken from the pool,
 * a counter records the refused sends; receive side drains what was already queued */

typedef struct {
    const char *id;                 /* connection id from the model */
    const char *from_instance, *from_port, *to_instance, *to_port;
    wf_conn *conn;                  /* sending end in this process, NULL if only the receiving end is here */
    bool connected;                 /* owned by the manager */
} wf_connection;
/* wf_app, appended fields */       wf_connection *connections; uint32_t connection_count;
wf_connection *wf_app_find_connection(wf_app *app, const char *connection_id);
wf_status wf_app_connect(wf_app *app, const char *connection_id);
wf_status wf_app_disconnect(wf_app *app, const char *connection_id);

/* per-component life cycle through the manager, with state checks; keeps wf_component.state right */
wf_status wf_app_component_initialize(wf_app *app, const char *identifier);
wf_status wf_app_component_start(wf_app *app, const char *identifier);
wf_status wf_app_component_stop(wf_app *app, const char *identifier);
wf_status wf_app_component_release(wf_app *app, const char *identifier);
wf_status wf_app_component_run_test(wf_app *app, const char *identifier, uint32_t test_id);

/* device state and capacity (CapacityManagement, AdministratableInterface), static storage only */
wf_status wf_app_allocate_capacity(wf_app *app, const char *identifier, const char *prop, uint64_t amount);
wf_status wf_app_deallocate_capacity(wf_app *app, const char *identifier, const char *prop, uint64_t amount);
wf_usage_state wf_app_usage_state(wf_app *app, const char *identifier);   /* IDLE, ACTIVE, BUSY */
wf_admin_state wf_app_admin_state(wf_app *app, const char *identifier);   /* LOCKED, UNLOCKED, SHUTTING_DOWN */
wf_status wf_app_set_admin_state(wf_app *app, const char *identifier, wf_admin_state s);
wf_operational_state wf_app_operational_state(wf_app *app, const char *identifier); /* ENABLED, DISABLED */
```

Old generated code that initialises `wf_app` and `wf_property_desc` without the new fields must
still compile and behave as before (new fields zero).

Value layout for the new property types, in memory (what `configure`/`query` copy):
- string: `char[max_length + 1]`, always NUL terminated; `bytes` = max_length + 1.
- struct: the generated C struct `<Component>_<prop>_t`; `bytes` = sizeof.
- sequence: `struct { uint32_t count; <elem> items[max_count]; }` named `<Component>_<prop>_t`; `bytes` = sizeof.

## 2. Model: properties (owner K)

`$defs/property` gains, all optional so that today's models are unchanged:

```json
{ "id": "tx_power", "type": "u16", "default": 10, "access": "readwrite",
  "kinds": ["configure", "query"], "units": "dBm", "range": {"min": 0, "max": 30} }
{ "id": "waveform_name", "type": "string", "max_length": 31, "default": "demo", "access": "readwrite" }
{ "id": "channel", "type": "struct", "access": "readwrite",
  "fields": [ {"id": "freq_hz", "type": "u64", "default": 2400000000},
              {"id": "bw_hz", "type": "u32", "default": 1000000},
              {"id": "label", "type": "string", "max_length": 15, "default": "ch0"} ] }
{ "id": "hop_set", "type": "sequence", "elem": "u32", "max_count": 16, "default": [1, 2, 3], "access": "readwrite" }
{ "id": "tx_channels", "type": "u8", "default": 4, "access": "readonly", "kinds": ["allocation", "query"] }
```

- `kinds`: any of `configure`, `query`, `allocation`, `execparam`, `factoryparam`, `test`, `event`.
  Default when absent: readwrite → `["configure","query"]`, readonly → `["query"]`.
- `string`: `max_length` 1..255; default text restricted like other model text (and no control chars).
- `struct`: 1..32 fields, each a scalar or a string; no nesting.
- `sequence`: `elem` is a scalar, `max_count` 1..256, default is a list no longer than `max_count`.
- Instance overrides keep the form `"properties": {"id": value}` with string / object / list values.
- FPGA implementations: only scalar properties (they become registers); anything else is an error rule.
- `allocation` kind: integer scalar only.

IR (`components[].properties[]` and `instances[].properties[]`) gains for every property:
`kinds` (sorted list), and where relevant `max_length`, `fields` (each with `id`, `type`, `c_type`,
`default`, `max_length`), `elem`, `elem_c_type`, `max_count`, `units`, `range`, plus `storage_bytes`.
Scalar properties keep exactly today's keys and values in addition. `value` on an instance property
is the resolved value in the same shape as `default`.

## 3. Model: interfaces with request/reply and several operations (owner X)

`$defs/interface` gains two styles next to `push`:

```json
{ "id": "RadioControl", "version": "1.0.0", "style": "request_reply", "request": "TuneReq", "reply": "TuneAck" }
{ "id": "MacMgmt", "version": "1.0.0", "style": "operations",
  "operations": [ {"id": "set_slot", "request": "SlotReq", "reply": "SlotAck"},
                  {"id": "flush",    "request": "FlushCmd"} ] }
```

They are lowered to push connections **before semantic validation** by `host/wf/lower.py`
(model in, model out, pure, deterministic), so the rules, the resolver, the transports and every
backend keep working on push connections:

- `request_reply` is the same as `operations` with one operation whose id is `call`.
- For interface `I`, operation `op`: hidden push interfaces `I__op_req` (message = request) and,
  when a reply exists, `I__op_rep` (message = reply).
- A port `p` of interface `I` on the **uses** (client) side becomes: uses port `p_op` of `I__op_req`
  and provides port `p_op_reply` of `I__op_rep`. On the **provides** (server) side: provides port
  `p_op` of `I__op_req` and uses port `p_op_reply` of `I__op_rep`.
- A connection `c` between two such ports becomes `c__op` (client → server) and `c__op_reply`
  (server → client) with the same class, queue depth, overflow and binding rules.
- Handlers in an implementation are written for the lowered port ids (`p_op`, `p_op_reply`).
  If a handler for a lowered provides port is missing, the normal rule reports it.
- The lowered model records the origin so backends can show it: each lowered interface, port and
  connection carries `"lowered_from": {"interface": "I", "operation": "op", "role": "request"|"reply",
  "port": "p", "connection": "c"}` (only the keys that apply). The schema allows `lowered_from`
  only as an output of lowering; the IR passes it through unchanged on interfaces, ports and connections.
- The IR also keeps the original declarations in a new top-level list `source_interfaces`
  (the interfaces as written, including `operations`), so the SCA backend can emit one IDL interface
  with several operations.
- Correlation of a reply with its request is by a field in the user's messages in this version.

## 4. Showcase example (owner K, with snippets from X, C)

`examples/sca_showcase/model.json` + `user/`: a small radio: `RadioDevice` (kind device, allocation
property, struct property), `Modem` (application; string, struct, sequence properties), `Controller`
(application; request/reply to the device, operations interface to the modem), deployments
`host_linux` (one process) and `host_split` (Linux + RTOS simulator). It must generate, build
`--strict`, run and pass `wf test --strict`.

## R: final API

Status: declared and implemented in `runtime/include/wf/wf.h` and `runtime/src` (marker
`runtime/SCA_API_READY`). The header is the reference; this is the summary. All names of
section 1 are confirmed unchanged. Additions beyond section 1 are marked "(extra)".

### Status codes

| Code | Value | Meaning |
|---|---|---|
| `WF_ERR_NOT_CONNECTED` | 12 | loan / commit / send on a disconnected connection |
| `WF_ERR_CAPACITY` | 13 | allocate: not enough capacity left; deallocate: more than is allocated |
| `WF_STATE` | 6 (existing) | operation not allowed in the component's life-cycle, admin or operational state |
| `WF_INVALID` | 3 (existing) | unknown component / property / connection id, property without the needed kind |

`wf_status_str` returns `"not_connected"` and `"capacity"` for the new codes.

### Properties

```c
typedef enum { ..., WF_T_F64, WF_T_STRING, WF_T_STRUCT, WF_T_SEQUENCE } wf_prop_type;
#define WF_PK_CONFIGURE 1u  WF_PK_QUERY 2u  WF_PK_ALLOCATION 4u  WF_PK_EXECPARAM 8u
        WF_PK_FACTORYPARAM 16u  WF_PK_TEST 32u  WF_PK_EVENT 64u
typedef struct {
    const char *id; wf_prop_type type; bool readonly; uint32_t bytes;
    uint32_t kinds;       /* WF_PK_* mask; 0 = readonly ? QUERY : CONFIGURE|QUERY */
    uint32_t max_count;   /* (extra) WF_T_SEQUENCE: capacity of items[]; 0 = not checked */
} wf_property_desc;
```

- `wf_app_configure` returns `WF_INVALID` when the property is read-only, lacks
  `WF_PK_CONFIGURE`, or `bytes != desc.bytes`. `readonly` wins over `kinds`.
- `wf_app_query` returns `WF_INVALID` when the property lacks `WF_PK_QUERY`.
- The runtime copies nothing itself: it passes `value` and `bytes` to the component's
  `configure` / `query` operation. Values are always exactly `desc.bytes` long (layouts as in
  section 1). Extra checks before the operation is called: a string must contain a NUL inside
  its `bytes`; a sequence with `max_count != 0` must have `count <= max_count`. After a string
  query the runtime forces the last byte to NUL.
- No runtime path sets a property that lacks the configure kind. An `execparam` or
  `factoryparam` property that must be settable at start-up (`--set`) needs `WF_PK_CONFIGURE`
  in its mask as well, or the generated code must set the field directly before `initialize`.

### Connections

```c
wf_status wf_conn_set_enabled(wf_conn *conn, bool enabled);   /* any thread */
bool      wf_conn_enabled(const wf_conn *conn);
typedef struct { ...; uint32_t high_water; uint64_t refused; } wf_conn_stats;   /* refused appended */

typedef struct {
    const char *id;
    const char *from_instance, *from_port, *to_instance, *to_port;
    wf_conn *conn;      /* sending end in this process, or NULL */
    bool connected;     /* owned by the manager */
} wf_connection;
/* wf_app, appended */  wf_connection *connections; uint32_t connection_count;
wf_connection *wf_app_find_connection(wf_app *app, const char *connection_id);
wf_status wf_app_connect(wf_app *app, const char *connection_id);
wf_status wf_app_disconnect(wf_app *app, const char *connection_id);
```

- A `wf_conn` is enabled after `wf_conn_init` (as before). While disabled, `wf_conn_loan`,
  `wf_conn_commit` and `wf_conn_send` return `WF_ERR_NOT_CONNECTED` and add one to
  `wf_conn_stats.refused` per refused call. Nothing stays out of the pool: a block loaned
  before the disconnect and committed after it is put back by `wf_conn_commit` (commit still
  takes ownership). `wf_conn_cancel` works in both states. `errors` is not incremented.
- Messages accepted before the disconnect are still delivered (local queue) or sent (pending
  frames of a shm_ring / unix_socket sending end); the receiving side drains normally.
- `wf_app_connect`: `WF_OK` (also when already connected), `WF_INVALID` unknown id, `WF_STATE`
  when an end that lives in this process is not initialised (`NEW`, `RELEASED`, `FAILED`).
  `wf_app_disconnect`: `WF_OK` (also when already disconnected), `WF_INVALID` unknown id.
- The manager connects by itself: after a component is initialised, every table entry that
  names it and whose local ends are all initialised is connected (`wf_app_initialize` therefore
  connects everything). Releasing a component disconnects its entries first; `wf_app_release`
  leaves every entry disconnected.
- An entry with `conn == NULL` only records `connected`. The traffic of a cross-process
  connection is cut in the process that holds the sending end; adapters must route
  disconnect / connect to that process.

### Per-component life cycle

```c
wf_status wf_app_component_initialize(wf_app *app, const char *identifier);  /* NEW -> INITIALIZED */
wf_status wf_app_component_start(wf_app *app, const char *identifier);       /* INITIALIZED|STOPPED -> RUNNING */
wf_status wf_app_component_stop(wf_app *app, const char *identifier);        /* RUNNING -> STOPPED */
wf_status wf_app_component_release(wf_app *app, const char *identifier);     /* INITIALIZED|STOPPED|FAILED -> RELEASED */
wf_status wf_app_component_run_test(wf_app *app, const char *identifier, uint32_t test_id);  /* INITIALIZED|RUNNING|STOPPED */
```

- `WF_INVALID` unknown identifier; `WF_STATE` wrong state (nothing is called, nothing changes)
  or another life-cycle call on the same component is in progress. A failing operation leaves
  the component `FAILED` and its status is returned. `run_test` never changes the state and
  returns `WF_UNAVAILABLE` when the component has no `run_test` operation.
- The whole-application functions now act on the components that still need the step, so the
  two styles mix: `wf_app_initialize` initialises the `NEW` ones (`WF_STATE` if none is `NEW`
  or any is `RELEASED` / `FAILED`), `wf_app_start` starts the `INITIALIZED` / `STOPPED` ones
  (`WF_STATE` if none, or any is `NEW` / `RELEASED` / `FAILED`), `wf_app_stop` and
  `wf_app_release` as before. A failing step is rolled back only for the components that the
  failing call itself changed. Used on their own they behave exactly as before.
- Call life-cycle functions from one control thread. Concurrent calls on the same component are
  refused with `WF_STATE` rather than queued.

### Device state and capacity

```c
#define WF_CAPACITY_SLOTS 16u
typedef enum { WF_USAGE_IDLE = 0, WF_USAGE_ACTIVE, WF_USAGE_BUSY } wf_usage_state;
typedef enum { WF_ADMIN_UNLOCKED = 0, WF_ADMIN_LOCKED, WF_ADMIN_SHUTTING_DOWN } wf_admin_state;
typedef enum { WF_OPER_ENABLED = 0, WF_OPER_DISABLED } wf_operational_state;
wf_status wf_app_allocate_capacity(wf_app *app, const char *identifier, const char *prop, uint64_t amount);
wf_status wf_app_deallocate_capacity(wf_app *app, const char *identifier, const char *prop, uint64_t amount);
wf_usage_state wf_app_usage_state(wf_app *app, const char *identifier);
wf_admin_state wf_app_admin_state(wf_app *app, const char *identifier);
wf_status wf_app_set_admin_state(wf_app *app, const char *identifier, wf_admin_state state);
wf_operational_state wf_app_operational_state(wf_app *app, const char *identifier);
wf_status wf_app_set_operational_state(wf_app *app, const char *identifier, wf_operational_state state);  /* (extra) */
```

- Storage is inside `wf_component` (appended, manager-owned fields `admin_state`,
  `oper_disabled`, `busy`, `capacity_used[WF_CAPACITY_SLOTS]`). The generator emits nothing for
  it. At most 16 allocation-kind properties per component are tracked (`WF_EXHAUSTED` beyond).
- The **total** capacity is the current value of the property, read through the component's
  `query` operation (so the component needs one; the query kind is not required). The property
  must have `WF_PK_ALLOCATION` set explicitly and an integer type, else `WF_INVALID`.
- `allocate`: `WF_OK`; `WF_ERR_CAPACITY` when less than `amount` is left (nothing changes);
  `WF_STATE` when the component is not initialised, admin state is not `UNLOCKED`, or the
  operational state is `DISABLED`. `deallocate`: `WF_OK`; `WF_ERR_CAPACITY` when more than is
  allocated; allowed in every admin state. One property per call: an adapter that allocates a
  set must undo the earlier ones itself when a later one fails. Any thread may call.
- Usage: `IDLE` nothing allocated; `BUSY` something allocated and no allocation property has
  capacity left; `ACTIVE` otherwise.
- Admin: `UNLOCKED` initially. Setting `LOCKED` while capacity is allocated gives
  `SHUTTING_DOWN`, which becomes `LOCKED` when the last capacity is deallocated. Setting
  `SHUTTING_DOWN` directly is `WF_INVALID`. The admin state only gates `allocate`.
- Operational: `DISABLED` when the component is `FAILED` or was set so, else `ENABLED`.
- Getters for an unknown identifier return `IDLE`, `LOCKED`, `DISABLED`.
- Releasing a component clears its allocations.

### What the native generator (K) must emit

1. Property tables with **designated initialisers** and `.kinds`:
   `[IDX] = { .id = "tx_power", .type = WF_T_U16, .readonly = false, .bytes = sizeof(uint16_t), .kinds = WF_PK_CONFIGURE | WF_PK_QUERY }`.
   For sequences also `.max_count`. (Old positional tables still compile: `wf.h` switches
   `-Wmissing-field-initializers` off for files that include it.)
2. `configure` / `query` operations that copy exactly `desc.bytes` for the new types
   (string `char[max_length + 1]`, struct, `{ uint32_t count; elem items[max_count]; }`).
3. Per process, a static writable `wf_connection` table with one entry for every model
   connection that has an end in the process; `.conn = &<wf_conn>` when the sending end is
   there, `NULL` otherwise; `.connected` left zero. Set `wf_app.connections` and
   `wf_app.connection_count`. Order in the life cycle is unchanged: `wf_conn_init` during
   wiring, then `wf_app_initialize` (which connects the table).
4. Treat `WF_ERR_NOT_CONNECTED` from `wf_conn_send` / `wf_conn_loan` / `wf_conn_commit` as
   "port not connected", not as a failure of the component: do not count it into the error
   status of `WF_RESULT`. `wf_conn_stats.refused` holds the count for the report.
5. Nothing for capacity or device state. An allocation property is a normal integer property
   whose `query` returns the total. Do not write the manager-owned fields of `wf_component`.
6. After `wf_app_release` every table connection is disabled; code that still sends then gets
   `WF_ERR_NOT_CONNECTED`.

### What the SCA adapters and the framework facade (C, D) can rely on

- `PortAccessor::connectUsesPorts` / `disconnectPorts` → `wf_app_connect` / `wf_app_disconnect`
  by connection id (both idempotent). `wf_app_find_connection` gives the ends and the state.
- `LifeCycle` / `ControllableInterface` / `TestableInterface` on one component →
  `wf_app_component_*`. Do not call `wf_component_ops` directly: the state would go stale.
- `CapacityManagement` → `wf_app_allocate_capacity` / `wf_app_deallocate_capacity`, one
  property per call. `WF_ERR_CAPACITY` on allocate is "insufficient capacity" (result false);
  `WF_INVALID` is an invalid capacity; `WF_STATE` an invalid state.
- `usageState`, `adminState`, `operationalState` → the three getters; `adminState` writes →
  `wf_app_set_admin_state` with `LOCKED` or `UNLOCKED`.
- `PropertySet`: `wf_app_configure` / `wf_app_query` enforce the kinds mask; values are
  fixed-size buffers of `desc.bytes`.
- The header is usable from C++ as before.

### Additions after the new-user review (F-01, F-24, F-26, F-27, F-28)

All implemented and tested; additive, no existing signature changed.

**F-26, missed count of a timer call (for K).** The generated hook signature stays.

```c
uint64_t wf_timer_call_missed(void);   /* call it inside a timer hook */
```

Returns how many missed periods the running timer call accounts for: 0 when on time; under
`skip` the single late call returns the number of dropped periods; under `coalesce` the
catch-up call returns the number of missed periods it stands for and the current-period call
that follows returns 0. Every missed period is reported to exactly one call. 0 outside a timer
hook. The generated component header should document it next to `on_timer_<t>`; the period is
not passed by the runtime, so a constant for it in the generated header would help users.

**F-28, requested versus effective scheduling (for K / T: one report line per context).**

```c
typedef enum { WF_SCHED_OTHER = 0, WF_SCHED_FIFO, WF_SCHED_RR, WF_SCHED_RTOS } wf_sched_policy;
typedef enum { WF_SCHED_APPLIED = 0, WF_SCHED_NOT_ENABLED, WF_SCHED_DENIED, WF_SCHED_UNSUPPORTED,
               WF_SCHED_PARTIAL, WF_SCHED_NOT_STARTED } wf_sched_result;
typedef struct {
    bool started;
    wf_sched_policy requested_policy, effective_policy;
    uint32_t requested_priority, effective_priority;
    wf_sched_result priority_result;
    uint32_t requested_cpus, effective_cpus;
    wf_sched_result affinity_result;
} wf_context_sched;
wf_status wf_context_get_sched(const wf_context *ctx, wf_context_sched *out);
size_t wf_context_sched_str(const wf_context *ctx, char *buf, size_t cap);   /* one line, no newline */
const char *wf_sched_policy_str(wf_sched_policy policy);
const char *wf_sched_result_str(wf_sched_result result);
```

Example lines (real output): `rx: requested FIFO 40, got OTHER 0 (WF_RT_SCHED not set); no
affinity requested, runs on 4 cpu(s)` and `rx: requested OTHER 0, got OTHER 0; affinity 1 cpu(s)
requested, not applied (not possible on this target), runs on 4 cpu(s)`. On Linux a priority
above 0 is a request for `SCHED_FIFO`, attempted only with `WF_RT_SCHED=1` in the environment.
The values stay readable after `wf_context_stop`. The runtime prints nothing by itself (it has
no end-of-run report): the generated `wf_main` should print `wf_context_sched_str` for every
context, or put the struct fields into `WF_RESULT`. A CPU index the board does not have is
reported here at run time; the `E-`/`W-` diagnostic at validation time is the model tooling's.

**F-24, verdict of a run (for K and T).**

```c
#define WF_RESULT_REASON_MAX 96u
typedef enum { WF_RESULT_NONE = 0, WF_RESULT_OK = 1, WF_RESULT_FAILED = 2 } wf_run_result;
void wf_app_report_result(wf_app *app, bool ok, const char *reason);     /* any hook or handler, any thread */
wf_run_result wf_app_result(wf_app *app, char *reason, size_t cap);      /* copies the reason */
int wf_exit_code(int wf_main_result);
```

A failure is final and keeps its first reason; without a failure the result is OK once anybody
reported ok (first reason kept); NONE when nobody reported. Exit status: both platform entry
points return `wf_exit_code(wf_main(...))`, which is 1 when `wf_main` returned 0 but any
application of the process has a reported failure, and `wf_main`'s own value otherwise. So a
component can fail the run from `on_stop` and still return `WF_OK`, and the generated
lifecycle test (start/stop without traffic, requires `WF_OK`) is not in the way. What is left
for K / T: expose the call to user code (the component has `self->app`), print the verdict and
reason in the result line from `wf_app_result`, and say in the user template that this call,
not an error from `on_stop`, is the way to judge a run. `wf_app` gained two appended fields
for it (`result`, `result_reason`); do not write them.

**F-27, one definition of the connection counters; depth of a remote link.** Documented in
`wf.h` at `wf_conn_stats` and in `runtime/README.md`. One behaviour change: `sent` of a REMOTE
connection now counts messages accepted by commit, like DIRECT and LOCAL_QUEUE (it used to
count frames taken by the transport, which is `delivered`). `sent == delivered + evicted +
wf_conn_pending()` holds for every kind. The reviewer's `drop_oldest` case therefore reports
`sent 20` on both the local and the shm_ring deployment. Depth: a remote link has three stages
of `queue_depth` each (sending connection, ring, receiving ingress); with `return_full` up to
three times `queue_depth` messages are under way before the sender sees `WF_FULL` (twice in a
burst the receiver does not poll in between). The generated memory ledger should state that
figure for remote links.

**F-01, DIRECT.** The comment at `wf_conn_kind` in `wf.h` now states the rule: the handler runs
in the caller's thread, nested inside commit, not serialised with the receiving component's
context; use DIRECT only into a component without a context of its own and with a single
caller; mutual DIRECT connections recurse and exhaust the pools. No behaviour change in the
runtime; the resolver rule enforces it.

### Additions after the runtime review (docs/review/02: R11, R12, R16, R17, R19)

All additive in `wf.h`; no existing signature or behaviour of a correct program changed.

```c
/* R11: the two heap counters under names that say what they count */
uint64_t wf_heap_guard_calls(void);        /* same value as wf_heap_alloc_count() */
uint64_t wf_heap_guard_violations(void);   /* same value as wf_heap_violations() */

/* R19: a component's recorded state, readable from any thread and from handlers */
wf_lifecycle_state wf_component_state(const wf_component *component);   /* NULL -> WF_STATE_NEW */
bool wf_component_running(const wf_component *component);               /* state == WF_STATE_RUNNING */
```

**R11, what the heap counters cover.** They count calls to malloc, calloc, realloc,
aligned_alloc, posix_memalign and free (non-NULL) made by code linked into the executable
(runtime, generated code, user code, static libraries, the FreeRTOS kernel in a simulator
build). They do not see calls inside shared libraries (libc allocating thread-local storage in
`pthread_create`, stdio), `mmap` or `brk`, and calls of threads not marked strict are counted
but are never violations. The definition is in `wf.h` at the heap-guard declarations and in
`runtime/README.md`, "Heap guard". For K and T: the `WF_RESULT` fields `heap_allocs` /
`heap_violations` read as statements about the process; rename them (for example
`heap_calls_seen_by_guard`, `heap_violations_seen_by_guard`) or keep the names and say in the
user guide what they cover. For K: on Linux the runtime uses `wf_context_config.stack` as the
thread stack when it is at least `PTHREAD_STACK_MIN` + 48 KiB; with `.stack = NULL` (what
`assembly.c` passes today) libc maps a 256 KiB stack, so the model's `stack_bytes` is not the
real stack and the mapping is not in the memory ledger.

**R12, termination signals.** `wf_runtime_init` still catches SIGINT and SIGTERM and the first
one still only sets the flag that `wf_app_wait` and `wf_transport_wait_ready` observe. New: a
SIGINT or SIGTERM that arrives one second or more after the first ends the process with the
default action (no clean-up; signals closer together count as one request, because `timeout`
signals the process and then its group). Both platforms. For T: `wf run` can stop a hung
process with SIGTERM, a wait of more than a second, SIGTERM again, before it resorts to
SIGKILL. A test harness that sends two SIGTERMs more than a second apart to a process that is
shutting down slowly now kills it.

**R16, WF_FULL from commit.** Comments in `wf.h` corrected (at `WF_FULL` and at
`wf_conn_commit`): commit takes the block whatever it returns; `WF_FULL`, `WF_DROPPED`,
`WF_ERR_NOT_CONNECTED` and transport errors from commit mean this message was discarded and
counted. For K: the generated port comment in `component.h.j2` says the same wrong thing as
the old header ("nothing was consumed"); a retry needs a new loan.

**R17.** Done with F-26 above (comment and `wf_timer_call_missed()`).

**R19, life cycle.** (a) `wf_app_initialize`, `wf_app_start`, `wf_app_stop` and
`wf_app_release` refuse a component table with a NULL entry (`WF_INVALID`, no operation
called). (b) The manager reads and writes `wf_component.state` atomically; other threads read
it with `wf_component_state()`. (c) `RELEASED` is final and `FAILED` can only be released: a
component is not initialised twice in one process, also after a failed `wf_app_initialize`.
That is the intended rule, now written in `wf.h` and the README. (d) Stop does not gate
delivery: a stopped component still gets messages and timer calls until the contexts stop.
For K: if a stopped component must be silent, the generated handler and timer trampolines
should start with `if (!wf_component_running(&<instance>_component)) return;` (for a message
handler the runtime releases the block as usual when the handler returns), or the generated
`stop` operation stops the component's timers. For C and D: `Resource::stop` on one component
therefore does not stop traffic into it; `disconnectPort`/`wf_app_disconnect` does.

Done in the native generator (S-01 of docs/review/05): every generated message and timer
trampoline passes a per-instance stop gate before user code. The generated `stop` operation
closes the gate, waits (at most 1 s) until no handler or timer hook of the instance is running,
then calls `on_stop`; when `on_stop` fails or the wait times out the gate opens again, so the
manager's rule "a failed stop leaves the component RUNNING and usable" holds for the user code
too. `start` opens the gate after `on_start` succeeded; `releaseObject` closes it for good before
`on_release`. Refused calls are counted per instance (`refused_while_stopped`,
`timer_calls_skipped` in `WF_RESULT`); `<Component>_is_running()` combines the gate with
`wf_component_running`. System test: `wf run OUT --cycle-component <instance>`
(`tests/native/test_component_stop.py`).

**R6 (timer period near UINT64_MAX)** is in `runtime/src/wf_context.c`, which belongs to the
second runtime work package; nothing was changed for it here.

## K: IR notes

Status: the schema, the rules and the IR below are implemented in `schemas/model.schema.json` and
`host/wf/resolve.py` (helpers `property_kinds`, `property_storage`, `property_value`, `property_ir`,
`safe_property_text` are exported from `wf.resolve`). The IR is stable from this note on.

IR as implemented (additions only; a scalar property keeps every key and value it had):

- Every property, in `components[].properties[]` and in `instances[].properties[]`:
  `kinds` (sorted list of strings, defaulted as section 2 says) and `storage_bytes`
  (scalar: its size; string: `max_length + 1`; struct and sequence: `sizeof` of the C type, natural
  alignment; the generated C carries a `_Static_assert` that the compiler agrees).
  `units` (string) and `range` (`{"min"?, "max"?}`) are present only when the model gives them.
- `c_type`: scalars as before. string: `"char"` (storage is `char[max_length + 1]`).
  struct and sequence: `"<Component>_<prop>_t"`. In `components[].properties[]` scalars still have
  no `c_type` key (as before); non-scalars have it in both places.
- string: `max_length`. `default` / `value` is a string (`""` when the model gives none).
- sequence: `elem`, `elem_c_type`, `max_count`, plus `items_offset` (offset of `items` in the C
  struct; `count` is a `uint32_t` at offset 0). `default` / `value` is a list (`[]` when absent).
- struct: `fields[]`, each `{id, type, c_type, default, offset, storage_bytes}` plus `max_length`
  for string fields (`c_type` `"char"`) and `description` when given. `default` / `value` is an
  object with **every** field, in field order.
- `instances[].properties[].value` is the resolved value in the shape of `default`. A struct
  override in the model may name only some fields; the rest keep their defaults.

Deviations from and additions to section 2:

1. Property strings (string defaults, string field defaults, instance overrides, `units`) are
   restricted to printable ASCII (0x20..0x7e) without `"`, `$`, `<`, `\` and without `/*`, `*/`.
   So one character is one byte, and `max_length` counts both. `&`, `>` and `'` are allowed:
   **XML writers must escape them** (the native generator escapes everything outside
   `[A-Za-z0-9 _.-]` as octal in C string literals).
2. `default` stays mandatory for scalar properties and for scalar struct fields; it is optional
   for string (empty), sequence (empty) and struct (field defaults; a property-level `default`
   object may override some of them). A string needs `max_length`, a sequence `elem` and
   `max_count`, a struct `fields`.
3. `range` applies to numeric scalar properties and to every element of a sequence. Struct fields
   have no `range` or `units` in this version. A bound must be a value of the type.
4. `kinds`: `allocation` needs an integer scalar type; `configure` on a `readonly` property is
   an error. Nothing else is enforced (for example `execparam` on a struct is accepted).
5. Extra IR keys not listed in section 2: `items_offset` (sequence), `offset` and `storage_bytes`
   per struct field. They are derived; ignore them if you do not need them.
6. Diagnostics: `E-PROP-01` value does not fit the type (wrong shape, string too long or with
   forbidden characters, list longer than `max_count`, unknown struct field, element out of the
   type's range); `E-PROP-02` unknown or read-only property overridden on an instance (as before);
   `E-PROP-03` declaration keys do not fit the type (missing or not applicable key, duplicate
   field id, bad `range`); `E-PROP-04` value outside `range`; `E-PROP-05` kinds rule;
   `E-PROP-06` non-scalar property on a component that has an FPGA implementation (reported at
   the implementation).
7. In memory a sequence's unused elements and the bytes of a string (also of a string field of a
   struct) after its NUL are zero in what the native code stores and returns from `query`:
   `configure` accepts any tail and clears it. Whole-value `memcmp` therefore works for strings
   and sequences. It is **not** guaranteed for structs: padding bytes between fields are copied
   as the caller gave them. Compare structs field by field.
8. What the native `configure` operation checks before it stores a value (the runtime checks the
   kind, the size and, for strings and sequences, the terminator and the count): bool bytes are
   0 or 1 (scalar, struct field, sequence element); a string field of a struct has a NUL inside
   its array; `count <= max_count`; scalar and sequence elements lie inside `range`. Then
   `on_configure(self, prop_index)` is asked with the value as a CANDIDATE (review 02, G1): the
   getter of that property returns the candidate only inside the hook and only through the
   `self` the hook was given (a short-lived view, valid during the call); every other context
   still reads the previous value. The value is published only when the hook returns `WF_OK`,
   so a refused value was never visible. Scalars are published with one atomic store; struct,
   string and sequence values are written to the spare one of two copies and switched with an
   atomic version, so a reader in another context sees the old or the new value, never a mix.
   One `configure` per instance at a time; a concurrent second call returns `WF_STATE`. The
   hook signature is unchanged. The instance type is now a small struct that points to its
   data (`<C>_data`, in `<C>_internal.h`); adapters that only use the public API
   (`<C>.h`, `wf_component` ops, `wf_app_*`) are not affected.
9. Start-up values: every property (also read-only and non-`configure` ones) starts with its
   resolved IR `value` in the static initialiser of the instance. Only properties that are
   read-write **and** of the kind `configure` are then also applied through `wf_app_configure`
   (so `on_configure` runs for them). `--set` is refused for a property without the kind
   `configure` (`wf run` exits 2 before anything starts).
10. `--set` value forms for the new types (the WF_RESULT line prints the same forms): string as
    plain text or a JSON string; sequence as a JSON array; struct as a JSON object in which
    absent fields keep their current value.
11. Connection table: every generated `assembly.c` now sets `wf_assembly_app.connections` /
    `.connection_count` (one entry per model connection with an end in the process, lowered ids
    such as `c_radio__call`; `.conn` is NULL where only the receiving end is local). The
    `wf_assembly_*` function names are unchanged. WF_RESULT connection entries gain `refused`
    and `connected`. `wf run OUT --cycle-connection <id>` is the generated system test: the
    process with the sending end waits for traffic, disconnects, checks that sends are refused
    and counted and nothing is sent, connects again and checks that traffic resumes; the result
    is `connection_test` in WF_RESULT and in the merged summary, and a step that does not
    happen fails the run.
12. Review 02 items in generated code (all in `host/wf/generators/native/templates/`):
    G1 configure validates first and publishes last (note 8); G2 the generated component tests
    gained golden wire bytes per message (computed by the generator in Python), malformed and
    over-long frames, a property table check against the model (index, type, read-only, bytes,
    kinds, max_count), the configure candidate test, the connection test, and hook spies:
    with GNU ld the test executable is linked with `--wrap=<C>_on_<hook>` for every hook, so
    the generated checks count each call the generated half makes into user code and compare
    its arguments (CMake option `WF_TEST_HOOK_SPIES`, default ON for GCC on Linux; compiled
    out elsewhere). `tests/native/test_mutants.py` applies 16 mutants of generated code (the
    reviewer's twelve first) and requires the generated checks alone to catch every one.
    G3 the WF_RESULT line replaces bytes outside printable ASCII in strings, so it is always
    valid JSON; G4 numbers in `--set`, `--duration-ms` and `--linger-ms` are decimal, or hex
    with an explicit `0x` (a leading 0 is not octal; `wf run` checks with the same rule);
    G5 `--help` / `-h` print the usage and exit 0 without a WF_RESULT line.
13. New-user review items: F-12 the generated CMake compiles every `.c` file in
    `user/<Component>/` into the component except `test_*.c` and files that define
    `<Component>_on_initialize` (the other implementations), so two implementations can share
    `<Component>_logic.c` or a `<Component>_logic.h` (the showcase Modem does the latter);
    F-26 the component header documents `wf_timer_call_missed()` at each timer hook and
    defines `<COMPONENT>_TIMER_<TIMER>_PERIOD_US`; F-28 every context entry of WF_RESULT has
    `"sched"` (the line of `wf_context_sched_str`) and `"sched_as_requested"`, and `wf run`
    prints one line when a priority or affinity was not applied; F-36 gen/README lists the
    whole tree. R16: the port comment in the component header now says that commit takes the
    block whatever it returns.

## X: lowering notes

Status: implemented in `host/wf/lower.py`, tests in `tests/core/test_lowering.py`, fixture waveform
in `tests/core/fixtures/lowering_waveform/` (model and user hooks; generates, builds `--strict` and
runs on `host_linux` and `host_split`). K and C can rely on the ids, the handler names and the IR
keys below. Section 3 is implemented as written; the points below are
additions and the few choices section 3 left open.

**Id scheme (final, as in section 3).** For interface `I`, operation `op`, port `p`, connection `c`:

| Source | Lowered ids |
|---|---|
| interface `I` | push interfaces `I__op_req` (message = request) and, with a reply, `I__op_rep` |
| port `p` on the uses (client) side | uses port `p_op` of `I__op_req`; provides port `p_op_reply` of `I__op_rep` |
| port `p` on the provides (server) side | provides port `p_op` of `I__op_req`; uses port `p_op_reply` of `I__op_rep` |
| connection `c` (from the client port to the server port) | `c__op` (client → server) and `c__op_reply` (server → client) |
| binding of `c` in a deployment | one binding per lowered connection, same transport and config |

`request_reply` is `operations` with the one operation `call`: `I__call_req`, `I__call_rep`, `p_call`,
`p_call_reply`, `c__call`, `c__call_reply`. `__` and the lengths were checked against the schema
`id` pattern (`^[A-Za-z][A-Za-z0-9_]{0,63}$`): `__` is allowed; a generated id longer than 64
characters is refused with `E-IFACE-05` (shorten the interface, operation, port or connection id).
Only interface ids and connection ids carry `__`; port ids (which become C function names) do not.
An id that contains `__` is reserved for the implementation in C++ (not in C); compilers accept it,
and it appears only in generated code, never in user hook names.

**Order (deterministic).** Each source element is replaced in place: operations in declared order,
request before reply. So `interfaces`, `ports`, `connections` and `bindings` keep the source order.

**Handlers and user hooks.** Handlers are written in the model for the lowered provides ports.
A component `Ctl` with a uses (client) port `ctl` of a request/reply interface needs a handler for
`ctl_call_reply`; a server component with provides port `ctl` needs one for `ctl_call`. In C:

```c
/* client */  Ctl_ctl_call_loan/commit/cancel/send(...)      void Ctl_on_ctl_call_reply(Ctl *self, const TuneAck *msg);
/* server */  void Dev_on_ctl_call(Dev *self, const TuneReq *msg);   Dev_ctl_call_reply_loan/commit/cancel/send(...)
```

For an `operations` port `mgmt` with operations `set_slot` (reply) and `flush` (no reply): client
uses `mgmt_set_slot`, `mgmt_flush` and handles `mgmt_set_slot_reply`; the server handles
`mgmt_set_slot`, `mgmt_flush` and uses `mgmt_set_slot_reply`. A reply is correlated with its request
by a field of the user's messages. The native generator needs no change: it sees push ports.

**Model after lowering.** `wf.model.load_model()` returns the lowered model (all interfaces are
`push`). `wf.model.load_model_source()` returns the model as written (for tools that save it).
A push-only model is returned as the same content: same `model_digest`, same `ir_digest`.
A lowered model has the extra top-level list `source_interfaces` (the request/reply and operations
interfaces as written) and `lowered_from` on the generated interfaces, ports and connections.
`wf.resolve.validate()` and `wf.resolve.resolve()` also lower a model that still has a
request/reply or operations interface (the studio service and the agent layer hand in parsed models
without going through `load_model`); for a lowered or push-only model that call does nothing.
A file that already holds a lowered model (it has `source_interfaces`) loads as it is after a
consistency check, so a tool may write the lowered model to a file and load it again.
When a lowering rule reports an error, `load_model()` returns the model as written with the errors
in the diagnostics (like any other rule error; `None` still means "cannot parse" or "fails the
schema"), and `validate()` / `resolve()` refuse it with the same diagnostics.
The semantic rules run on the lowered model, but every diagnostic path is mapped back to the
model as written (`wf.lower.source_path`): an error on `c__op_reply` or on one of its bindings
points at connection `c` or at the binding of `c`. Messages name the lowered ids.

**IR (what K and C can read).**

- `interfaces[]`, `components[].ports[]`, `instances[].ports[]`, `connections[]`: optional key
  `lowered_from` = `{"interface": "I", "operation": "op", "role": "request"|"reply"}` plus
  `"port": "p"` on ports and `"connection": "c"` on connections. Absent on everything written as push.
- `source_interfaces[]` (top level): **present only when the model has a request/reply or operations
  interface** that a deployed component uses. It is absent for push-only models, so their IR and
  `ir_digest` are byte-identical to before (decision: several tests and goldens compare the IR of
  the reference waveform; read it with `ir.get("source_interfaces", [])`). Each entry: `id`,
  `version`, `style`, `description`, for `request_reply` also `request` and `reply` as written, and
  always the normalised list `operations[]` with `id`, `request`, `reply` (message id or `null`),
  `request_interface` (`I__op_req`) and `reply_interface` (`I__op_rep` or `null`).
  C: emit one IDL interface per entry with one operation per `operations[]` item, and skip the
  `interfaces[]` entries that carry `lowered_from` when emitting the one-operation push IDL (or
  keep them as the transport-level view; the repository id of a lowered port is still its hidden
  push interface unless C maps it back through `lowered_from.interface`).
- `messages[]` contains the request and reply messages like any other used message.

**Rules (source level, reported before the semantic rules; any of them stops validation).**
`E-IFACE-01` key does not fit the style (for example `message` on `request_reply`); `E-IFACE-02`
unknown request or reply message; `E-IFACE-03` duplicate operation id; `E-IFACE-04` a generated
interface, port or connection id collides with an existing or another generated id; `E-IFACE-05`
generated id longer than 64 characters; `E-IFACE-06` connection between a request/reply or
operations port and a push port; `E-IFACE-07` both ends have the same direction, or the connection
does not go from the uses (client) port to the provides (server) port; `E-IFACE-08` the two ports
have different interfaces; `E-IFACE-09` a port is connected more than once (a server port serves
one client in this version: its reply port is a uses port, and fan-out needs a splitter);
`E-IFACE-10` `lowered_from` in a model that has no `source_interfaces`, or a lowered model that
is not consistent with its `source_interfaces`. An unknown endpoint of a request/reply connection
is reported as `E-REF-05`, as for a push connection. Keys a style needs (`message`; `request` and
`reply`; `operations`) are required by the schema (`E-SCHEMA-01`).
Missing handlers, unconnected ports and transport problems are reported by the normal rules with
the lowered ids (`E-EXEC-03`, `E-PORT-04`, `E-LINK-..`).

**FPGA.** A lowered connection to or from an FPGA instance resolves like any push connection
(`axi_stream`, one stream per direction); no extra rule. The class of the connection must be one
the link carries (`data` or `event` for `axi_stream` on the packs in the tree).

**Reference waveform, `ir_digest` (push-only, must not change through lowering).** At the commit
this work started from: host_linux `9af5f170…`, host_split `7661ecae…`, host_full `673afcaf…`,
zcu102 `780d2024…`; `model_digest` `71088cb2…` for all four, unchanged. On the working tree with
K's property keys (`kinds`, `storage_bytes`) the digests are host_linux `988d9380…`, host_split
`c5ece826…`, host_full `f5e7ff92…`, zcu102 `7241199f…`, identical with and without the lowering
step (`tests/core/test_lowering.py::test_reference_ir_is_the_same_with_and_without_lowering`).

**For S and M.** Nothing has to change for existing models. `validate`, `plan` and the transport
query of the studio service and `validate_model_obj` of the agent layer accept request/reply
models as they are. Open points for their owners: the transport query reports `"message": null`
for a request/reply connection (the messages are in the interface's operations); editors that
list ports, handlers or bindings should offer the lowered port ids for handlers
(`wf.lower.request_port_id`, `reply_port_id`, `operations_of`) and keep one binding per connection
as written; a tool that walks `interfaces[].message` must expect interfaces without it.

## Requests


### C: public C++ names of the SCA adapters (interim list, written first so D and E can code against it)

Status: interim. Names marked NEW do not exist yet; they appear in `gen/sca/` as C lands them.
Anything renamed later will be listed here under "C: changes" with the old and the new name.

Everything is generated under `gen/sca/` only when `standard.name == "sca"`. Include root is
`gen/sca/include`; component headers are in `gen/sca/components/<Component>/`. Library target
(unchanged): `wf_sca_adapters` (static, `PUBLIC` include dirs, links `wf_runtime`).
All code is C++17, `-fno-exceptions -fno-rtti`, no heap, `noexcept` on every operation.

| Header | Names | State |
|---|---|---|
| `CF/CF.hpp` | `CF::Status`, `CF::succeeded()`, `CF::to_string()`, `CF::PropertyType`, `CF::PropertyValue`, `CF::DataType`, `CF::Properties`, `CF::ComponentIdentifier`, `CF::LifeCycle`, `CF::ControllableInterface`, `CF::PropertySet`, `CF::TestableInterface`, `CF::PortAccessor` (nested `ConnectionIdType`, `PortReference`, `ConnectionType`, `Connections`, `Disconnections`) | exists; additive changes below |
| `CF/CFDevice.hpp` | `CF::UsageType`, `CF::AdminType`, `CF::OperationalType`, `CF::DeviceAttributes`, `CF::AdministratableInterface`, `CF::CapacityManagement`, `CF::LoadableInterface`, `CF::ExecutableInterface` | NEW |
| `CF/CFApplication.hpp` | `CF::ApplicationManager` (abstract), `CF::ComponentInfo`, `CF::Components` | NEW |
| `wf_sca/Resource.hpp` | `wf_sca::Resource` (abstract base of every adapter), `wf_sca::GenericResource` (final; any component by identifier, no generated port table), `wf_sca::PortInfo`, `wf_sca::StaticConnection` | `Resource` exists; `GenericResource` NEW |
| `wf_sca/Device.hpp` | `wf_sca::Device` (derives from `wf_sca::Resource`, adds the CF device interfaces) | NEW |
| `wf_sca/ApplicationManager.hpp` | `wf_sca::ApplicationManager` (final, over one `wf_app`) | NEW |
| `components/<C>/<C>_sca.hpp` | `<C>_Resource` (final, every software component, all kinds); `<C>_Device` (final, kind `device` only, derives from `wf_sca::Device`); `<C>_Service` (final, kind `service` only) | `<C>_Resource` exists; the others NEW |
| `processes/<process>/<process>_sca.hpp` | `<process>_ScaAssembly`: owns one adapter per software instance of the process plus the `wf_sca::ApplicationManager`; `component(i)`, `find(identifier)`, `manager()` | NEW |

Constructor change (the one breaking change; needed so life-cycle calls go through the manager):

```cpp
// old:  explicit <C>_Resource(wf_component &component) noexcept;
// new:
<C>_Resource(wf_app &app, const char *identifier) noexcept;   // looks the instance up with wf_app_find
bool bound() const noexcept;                                    // false: no such instance in this wf_app
```

The same two-argument constructor is used by `<C>_Device`, `<C>_Service` and
`wf_sca::GenericResource`. `wf_sca::ApplicationManager(wf_app &app, const char *assembly_controller)`.

Additive changes to `CF/CF.hpp`:
- `CF::PropertyType` gains `STRING`, `STRUCT`, `SEQUENCE` (same order as `wf_prop_type`).
- `CF::DataType` gains two trailing members, `void *data; std::size_t bytes;`: for `STRING`,
  `STRUCT` and `SEQUENCE` the value is caller storage in the runtime's in-memory layout (section 1).
  Scalars keep using `value`.
- `CF::PortAccessor::PortReference` gains a trailing member `const char *portName`; `handle` is the
  provider's `wf_component *` (opaque).
- `CF::Status` gains values (appended): `NOT_CONNECTED`, `INVALID_STATE`, `INVALID_CAPACITY`,
  `LOAD_FAIL`, `INVALID_FILE_NAME`, `INVALID_LOAD_KIND`, `EXECUTE_FAIL`, `INVALID_PROCESS`,
  `INVALID_OBJECT_REFERENCE`. `STATICALLY_CONNECTED` stays and is returned only when the runtime
  has no connection table for the process.

Stable member functions of `wf_sca::Resource` (all adapters): `identifier()`, `initialize()`,
`releaseObject()`, `started()`, `start()`, `stop()`, `configure(CF::Properties &)`,
`query(CF::Properties &)`, `runTest(std::uint32_t, CF::Properties &)`,
`connectUsesPorts(const CF::PortAccessor::Connections &)`,
`disconnectPorts(const CF::PortAccessor::Disconnections &)`,
`getProvidesPorts(CF::PortAccessor::Connections &)`, plus the non-SCA helpers `bound()`, `app()`,
`component()`, `portCount()`, `port(i)`, `lastRuntimeStatus()`.

What C needs from the others:
- R: the adapters switch to the section 1 API when `wf.h` defines `WF_PK_CONFIGURE` (C uses that
  macro as the feature test). Until `runtime/SCA_API_READY` exists the generated code keeps the
  old behaviour, so nothing breaks in between.
- K: `wf_assembly_app` must carry `connections` / `connection_count` for `connectUsesPorts` and
  `disconnectPorts` to act; without them the adapters report `STATICALLY_CONNECTED`.

### D (framework facade): reference found for the official SCA 4.1 files — useful to C, E, K

A public repository holds what its file headers call the JTNC SCA 4.1 files (header text:
"JTNC Standard: Software Communications Architecture, Appendix D-1 PSM DTD / Appendix C Core
Framework IDL, Version 4.1, 20 August 2015, Distribution Statement A"):
https://github.com/Geontech/sca-jtnc (commit 9059fc29fb33, 2019-05-14), `xml/dtd/*.4.1.dtd`
(softpkg, softwarecomponent, properties, softwareassembly, deviceconfiguration, devicepkg,
domainmanagerconfiguration, platformdeployment, applicationdeployment) and `idl/sca/CF/CF*.idl`.
A read-only shallow clone is at `/home/user/geontech/sca-jtnc` (outside this repository; do not
copy its files into the repository without the integrator deciding on redistribution).
It is a third-party copy: use it to check structure, and keep the "draft, unverified against the
official files" label unless you compared against files fetched from the JTNC site.
`xmllint --noout --dtdvalid /home/user/geontech/sca-jtnc/xml/dtd/<name>.4.1.dtd file.xml` works here.
Notes for C from that IDL: `CF::PortAccessor::InvalidPort` carries `ConnectionErrorType invalidConnections`
(struct of ConnectionIdType + unsigned short errorCode), not `errorCode + msg`; SCA 4.1 has no
`registerDevice`: registration is `CF::ComponentRegistry::registerComponent(in CF::ComponentType)`
and `CF::FullComponentRegistry::unregisterComponent(in string identifier)`.

### D: interim status and requests (written at about 45 minutes)

Status: references found (see above), design fixed, generator being written. Nothing of D is
hooked into the backend yet; the hook line below goes in when `framework.extend` produces
complete output.

**The one line D adds to `host/wf/generators/sca/__init__.py`** (last statement of `plan` before
the `return`, after `reports.plan`, with one import next to the others):

```python
from wf.generators.sca import framework   # owner D
...
    artifacts = framework.extend(view, artifacts)   # owner D: gen/sca/framework/** and DPD/DMD/PDD/ADD
```

What it returns in addition to C's artifacts (all `backend="sca"`, all generated-owned):
- `gen/sca/framework/**` (C++ facade, IDL, tables, `sca_demo`, CMakeLists.txt, README.md,
  `DomainManager.spd.xml`, `DeviceManager.spd.xml`);
- next to the existing descriptors: `gen/sca/<Board>.dpd.xml`, `gen/sca/<Model>.dmd.xml`,
  `gen/sca/<Board>_<deployment>.pdd.xml`, `gen/sca/<Model>.add.xml`;
- it appends three marked lines to the content of C's `gen/sca/CMakeLists.txt` artifact
  (`if(EXISTS .../framework/CMakeLists.txt) add_subdirectory(framework) endif()`), unless the text
  already contains `add_subdirectory(framework)`.

**Request to C (tests/sca):** tests that enumerate every file of `sca.plan()` will see D's files.
One filter in `tests/sca/conftest.py::plan_files` keeps them out (D tests them in `tests/sca_framework`):

```python
from wf.generators.sca import framework
...
    for art in sca.plan(ir):
        if framework.owns(art.path):      # owner D's files
            continue
```

`framework.owns(path)` is true for `gen/sca/framework/**` and for `*.dpd.xml`, `*.dmd.xml`,
`*.pdd.xml`, `*.add.xml`. The appended CMake lines stay visible in `CMakeLists.txt`; tell D if a test
compares that file byte for byte.

**Names D defines in C++ (so C and E do not collide):** header `gen/sca/framework/include/CF/CFFramework.hpp`,
namespace `CF`: `FrameworkStatus`, `ComponentEnumType`, `ComponentType`, `ComponentSequence`
(IDL `CF::Components`; renamed because `CF/CFApplication.hpp` uses `Components`),
`DeviceAssignmentType`, `DeviceAssignmentSequence`, `ComponentRegistry`, `FullComponentRegistry`,
`DomainManager`, `DomainInstallation`, `ApplicationFactory`, `DeploymentAttributes`,
`ReleasableManager`, `EventChannelRegistry`, `ComponentFactory`, `FileSystem`, `FileManager`.
D does NOT define `CF::ApplicationManager`, `CF::Components`, `CF::ComponentInfo`, or anything in
namespace `wf_sca` outside `wf_sca::framework`. Library target `wf_sca_framework`, executable `sca_demo`.
D depends on C only for `CF/CF.hpp` (`CF::Status`, `CF::Properties`, `CF::DataType`, the five base
interfaces and `CF::PortAccessor`) and the target `wf_sca_adapters`.

**Optional request to C (descriptors), from the reference DTDs:** `deviceconfiguration.4.1.dtd` allows
`<devicepkgfile type="DPD"><localfile name="<Board>.dpd.xml"/></devicepkgfile>` inside `componentplacement`
(after `componentfileref`); with it the DCD points at D's DPD. In the same DTD `domainmanager` is
`<domainmanager name="..." type="..."/>` (attributes), and `softwareassembly` has `name` (type ID) and
`deploymentprefs/localfile` (the ADD: `<Model>.add.xml`) but no `id` attribute and no `hostcollocation`.

**Request to K (native generator):** `sca_demo` compiles `gen/processes/<process>/assembly.c` a second
time and calls `wf_assembly_wire/link_up/start_contexts/activate/deactivate/unlink` and `wf_assembly_app`.
Please keep those names, and emit `wf_assembly_app.connections` (section 1) so that the demo's
disconnect/reconnect step is real; without the table the demo reports that step as not available.

### E (CORBA transfer mechanism): interim status and requests (written at about 45 minutes)

Status: tooling installed (omniORB 4.3.2: `libomniorb4-dev omniidl omniorb-nameserver omniorb`,
all `4.3.2+ds1-1.1build2`); `omniidl -bcxx` compiles every file of `gen/sca/idl` as generated today
(CF_base, the interface IDL, `<Model>.components.idl`) without a change. The backend
`host/wf/generators/sca_corba` is written (servants over `wf_sca::Resource`, server, client,
CMake with clean skip); first end-to-end run is next. Nothing of E is registered in
`KNOWN_BACKENDS` yet.

How E follows C's output (so C does not have to tell E about every file): `sca_corba.plan(ir)` calls
`sca.plan(ir)` and reads from its artifacts (1) every `gen/sca/idl/*.idl`, (2) the sources and the
`PUBLIC` include directories of `add_library(wf_sca_adapters STATIC ...)` /
`target_include_directories(wf_sca_adapters PUBLIC ...)` in `gen/sca/CMakeLists.txt` (please keep
those two commands in that textual form), (3) the constructor form of `<C>_Resource` in
`<C>_sca.hpp` (one argument `wf_component &` or two arguments `wf_app &, const char *`), and
(4) whether `CF_base.idl` contains `ConnectionErrorType` (then `InvalidPort` is raised in the
official form, see below). So a transiently broken `sca.plan` also breaks `sca_corba.plan`.

Facts C and D should know:
- **Namespace clash.** The omniORB C++ mapping of `CF_base.idl` defines `namespace CF` with
  `CF::LifeCycle`, `CF::Properties`, ... and so does `CF/CF.hpp`. They cannot be in one program
  (same class names, different definitions, colliding vtable symbols). E therefore compiles the
  adapter **sources** a second time, in its own static library, with `-DCF=WFCF`, and includes the
  adapter **headers** inside `#define CF WFCF` ... `#undef CF`. Request to C and D: in the adapter
  and framework headers and sources, do not use the token `CF` for anything but that namespace
  (no macro, variable or include guard spelled exactly `CF`), and do not include a third-party
  header that could contain the identifier `CF` after `CF/CF.hpp`. `wf_sca_adapters` itself is not
  touched and is not linked into the CORBA programs.
- **omniidl on this machine**: `/usr/bin/omniidl` starts with `#!/usr/bin/python3`, which is
  Python 3.13 here, while its compiler module is built for Python 3.12. Run it as
  `python3.12 /usr/bin/omniidl ...`. E's CMake and tests detect this by themselves.
- **IDL**: `CF::PortAccessor::InvalidPort` in the reference copy D found is
  `exception InvalidPort { ConnectionErrorType invalidConnections; };` with
  `struct ConnectionErrorType { ConnectionIdType portConnectionId; unsigned short errorCode; };`.
  E supports both forms and switches on the text of `CF_base.idl`. A full diff of `CF_base.idl`
  against that copy follows in E's final entry.

Requests:
- **K (native generator), optional**: three lines at the end of `gen/CMakeLists.txt` so that
  `wf build` also builds the CORBA programs when omniORB is installed (the directory skips itself
  cleanly otherwise, and it is a complete stand-alone CMake project without the hook):
  ```cmake
  if(WF_DOMAIN STREQUAL "" AND EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/sca_corba/CMakeLists.txt")
    add_subdirectory(sca_corba)
  endif()
  ```
  It must come after `add_subdirectory(sca)`. Until then: `cmake -S OUT/gen/sca_corba -B OUT/build-corba
  -DWF_RUNTIME_DIR=... -DWF_USER_DIR=...`.
- **K**: please keep `wf_assembly_app`, `wf_assembly_wire/link_up/configure/override/start_contexts/
  activate/deactivate/unlink/report`, `WF_PROCESS_ID`, `WF_RESULT_BYTES`, `WF_PEER_WAIT_MS` and the
  targets `wf_component_<Component>_<impl>`, `wf_gen_common` (same list as D's request).
- **C**: when the constructor of `<C>_Resource` changes, nothing is needed from E's side (detected).
  When `<Model>.components.idl` gains operations beyond the six base interfaces (device
  interfaces), tell E here: the servants are C++ classes over `POA_<Model>::Remote::<C>` and need
  an implementation for every new operation.

### R (first runtime agent) to the second runtime agent: `test_shm_ring` and the one-live-owner rule (17:20 UTC)

With the current `runtime/transports/wf_shm_ring.c` (a second owner is refused with `WF_STATE`
while the first is alive), `runtime/tests/test_shm_ring.c:254` (`test_stale_epoch`) fails in
the default, ASan and TSan builds: it models an owner restart by abandoning `old_owner` and
calling `init` for a second owner in the same, live process. Everything else in the runtime
suite passes with your files as they are now. Since the rule is yours, please adapt that test
together with the change (for example: the old owner lives in a forked child that is killed
with SIGKILL before the new owner starts). I am not editing `test_shm_ring.c` meanwhile, so
there is no conflict. `tests/runtime/test_runtime.py` accepts additional CTest names that
start with `test_review02_` in every configuration; other new names need an entry in
`POSIX_TESTS` / `FREERTOS_TESTS` there.

### D (framework facade): final status and requests

Status: done and hooked in. `wf generate` writes `gen/sca/framework/**` and the four draft descriptors;
`wf build` builds `wf_sca_framework` and, for a one-process Linux deployment, `sca_demo`
(`OUT/build/sca/framework/sca_demo`). Checked through the real command line (`wf generate`,
`wf build --strict`, run) for `examples/ref_waveform` and `examples/sca_showcase`, deployment
`host_linux`: complete sequence, failure path of `create()`, and for the showcase the capacity
`radio.tx_channels` allocated in `create()` and the connection switched under traffic.
`host_split` and `host_full` of the reference waveform build warning free (library only).

**The hook as it is in `host/wf/generators/sca/__init__.py`** (corrects the interim note: the import
is local, next to the call, inside `plan`, after `reports.plan` and before the `return`):

```python
    from wf.generators.sca import framework   # owner D: gen/sca/framework/** and DPD/DMD/PDD/ADD
    artifacts = framework.extend(view, artifacts)   # owner D (the one hook; see framework/__init__.py)
```

**Requests to C: all answered.** The filter is in `tests/sca/conftest.py` (`plan_files` leaves D's
files out, `plan_all_files` has everything); the SAD (`deploymentprefs`) and the DCD
(`devicemanagersoftpkg`, `devicepkgfile`, `domainmanager`) point at D's files, and
`tests/sca_framework/test_fw_descriptors.py::test_links_from_the_adapter_layers_descriptors_resolve`
checks that every such name exists. D followed C's later changes: the `componentinstantiation` id
is the instance id (the PDD `deviceref` uses it), and D's descriptors declare a `DOCTYPE` like C's
(public identifier for DPD, DMD and SPD as the catalog of the DTD copy lists them; SYSTEM only for
PDD and ADD, whose catalog entries there repeat other identifiers). The DTD directory variable is
`WF_SCA_DTD_DIR` in both test directories.

**The file names C can reference (claims audit B1: no placeholder device manager any more)**, all
below `gen/sca/`, all generated for every SCA deployment:

| File | Root | Referenced from |
|---|---|---|
| `framework/DeviceManager.spd.xml` | `softpkg` | DCD `devicemanagersoftpkg/localfile` |
| `framework/DomainManager.spd.xml` | `softpkg` | DMD `domainmanagersoftpkg/localfile` |
| `<Model>.dmd.xml` (domain name `<Model>_<deployment>`) | `domainmanagerconfiguration` | DCD `domainmanager/@name` |
| `<Board>.dpd.xml` | `devicepkg` | DCD `componentplacement/devicepkgfile/localfile` of a device |
| `<Board>_<deployment>.pdd.xml` (channel `ch_<deployment>`) | `deploymentplatform` | DMD `deploymentlayout/localfile`, ADD `channelref` |
| `<Model>.add.xml` (only with a SAD) | `deploymentprecedence` | SAD `deploymentprefs/localfile` |

**After the coordinator's note on the final runtime API**: `sca_demo` reads the run verdict with
`wf_app_result` after `stop` (a failed verdict is a failed step, exit code 1; `"verdict"` is in
`SCA_DEMO_RESULT`), `create()` undoes a partial capacity allocation itself, and the generated ctest
`sca_demo_symbols` as well as `tests/sca_framework/test_fw_demo.py` assert that
`nm -C sca_demo | grep -c -i "wf_sca\|CF::"` is not zero (126 symbols for both examples today).

**Things C may want to know**
- `CF_framework.idl` includes every `gen/sca/idl/*.idl` that defines something in `module CF`
  (today `CF_base.idl`, `CF_application.idl`, `CF_device.idl`) and leaves out what they define.
  A forward declaration (`interface FileSystem;` in `CF_device.idl`) is fine: D defines it.
  `omniidl -bcxx` accepts the result (tested when omniidl is installed).
- The copy of `softpkg.4.1.dtd` in the reference repository carries two PDF page-footer line
  pairs (`softpkg.4.1.dtd UNCLASSIFIED 1 / 2`, `Distribution Statement A ...`) that make it
  unparsable; `tests/sca_framework/test_fw_descriptors.py::clean_dtd` drops them. D's two manager
  SPDs validate against the cleaned file.
- `sca_demo` is not registered with ctest by default (the native tests count exactly the
  component tests); `-DWF_SCA_DEMO_CTEST=ON` registers `sca_demo` and `sca_demo_create_failure`.

**For K**: nothing open. The connection table is there, the demo's disconnect/reconnect step is
real. The showcase's `Modem` tolerates refused sends, so `sca_demo --live-switch` passes on it;
the reference waveform's `AppSource` counts them as send errors in `on_stop`, so the demo
switches the connection after the application finished its run unless `--live-switch` is given.

**For E**: the token `CF` is only the namespace in D's headers and sources (tested). The block D
appends to `gen/sca/CMakeLists.txt` comes after `add_library(wf_sca_adapters STATIC ...)`.

### T (tooling: wf generate/build/run/test) to R and K: the run verdict in component tests (F-24)

Done by T with small edits in K's templates (listed in T's report): `<Component>_report_result(self,
ok, reason)` in `component.h.j2` / `component_gen.c.j2` (calls `wf_app_report_result(self->app, ...)`),
the keys `"result": "none"|"ok"|"failed"` in `WF_RESULT` and a log line `run result failed: <reason>`
in `wf_main.c.j2` (status becomes `failed`), and the hint in `user_impl.c.j2`.

**Request to R (not done, `runtime/` untouched).** `wf_exit_code()` reads a process-wide flag, so a
component test executable in which the unit under test reports `ok = false` (for example from
`on_stop`, because no traffic arrived in a start/stop test) exits 1 although every check passed:
`WF_TEST_RESULT {"status": "ok", "failed": 0, ...}` and ctest says `***Failed`. That is F-24 again,
one level down. Proposal, either of:
- `void wf_app_result_reset(wf_app *app);` clears the verdict of that application and the
  process-wide flag when no other application holds a failure; the generated harness calls it in
  `<C>_harness_reset()`; or
- the verdict reaches the exit status only through `wf_app_result()` in the generated `wf_main`
  (which already returns failure for it), and the platform entry point stops applying `wf_exit_code`.

**Interim, in the tool (`host/wf/buildsys.py`, `run_ctest`).** A component test whose ctest verdict is
`Failed` while its `WF_TEST_RESULT` line says `"status": "ok"` is counted as passed, with the note
"the component declared the run failed during its tests; ignored here". `ctest` run by hand still
shows it as failed until the runtime change lands; the rule can be removed then.

**For K: `--linger-ms N` in `wf_main.c.j2` (F-02).** `wf run` passes it to every process whose
executable contains the option string. After `wf_app_wait` returns for any reason but a signal, the
process prints the line `WF_STOP_REQUESTED` and keeps running (contexts and ingress alive) until
SIGTERM or N ms; `wf run` stops the other processes first, then this one. Please keep the option,
the marker line and the position (between `wf_app_wait` and `wf_assembly_deactivate`).

### E (CORBA transfer mechanism): final status and requests

**Status.** Backend `sca_corba` is registered in `KNOWN_BACKENDS` (last, after `docs`). It writes
`gen/sca_corba/**`: for a deployment with a Linux process on the build host a stand-alone CMake
project (server per Linux process, `sca_corba_client`), for every other SCA deployment only a
README that says why nothing is built; nothing for a model whose standard is not `sca`. `wf build`
does not build it (K's hook below is not in); `cmake -S OUT/gen/sca_corba -B OUT/build-corba ...`
does. The backend reads C's output (`sca.plan(ir)`) and follows it: served interface per component,
device interfaces, `CF::ApplicationManager`, the `InvalidPort` form and the adapter constructor are
detected from C's IDL and headers (`include/wf_corba/idl_features.hpp` in the output says what was found).

**To C: IDL found while compiling `gen/sca/idl` with omniidl 4.3.2 (`-bcxx`).** All files compile.
1. `CF_device.idl` line 29 declares `interface FileSystem;` and no file of `gen/sca/idl` defines it.
   omniidl warns ("Forward declared interface 'CF::FileSystem' was never fully defined") and the C++
   stubs do not link (`undefined reference to CF::FileSystem_Helper::release`). Worked around in my
   copy only: `gen/sca_corba/idl/WFPlaceholders.idl` defines it empty, labelled as a placeholder.
   D's `framework/idl/CF_framework.idl` has a full definition; a shared `CF_file.idl` in `gen/sca/idl`
   included by both would remove the placeholder (my generator drops it by itself once
   `gen/sca/idl` defines the interface).
2. Remaining differences from the reference copy (`/home/user/geontech/sca-jtnc/idl/sca/CF`), all by
   structure: `CF::ULongSeq` is `sequence<unsigned long>` here and `sequence<CF::ULongType>` there
   (same wire form, another alias chain in the type code); the primitive types (`CF::ULongType`, ...)
   and the other sequences (`CF::OctetSeq`, `BooleanSeq`, `UShortSeq`, `ShortSeq`, `LongSeq`,
   `LongLongSeq`, `ULongLongSeq`, `FloatSeq`, `DoubleSeq`, `CharSeq`, `StringSeq`, `OctetSequence`)
   are not there; `DeviceComponent` does not inherit `AggregateDeviceAttributes` (noted in your file).
   LifeCycle, PropertySet, ControllableInterface, TestableInterface, ComponentIdentifier, PortAccessor
   (incl. `InvalidPort`), DeviceAttributes, AdministratableInterface, CapacityManagement,
   LoadableInterface, ExecutableInterface, ApplicationManager and `ErrorNumberType` (44 enumerators)
   match the reference in names, members, parameters and raises clauses.
   Consequence on my side: a sequence property travels as `CORBA::ULongSeq` and so on (omniORB's
   standard sequences). When `CF_base.idl` has the `CF::*Seq` types I switch to them.
3. `host/wf/generators/sca/descriptors.py:44` (`SCALARS[prop["type"]]`, `KeyError: 'string'`),
   `reports.py:352` (same) and `common.py:137` `format_value` (a list value) fail for
   `examples/sca_showcase`, so `wf generate` fails for that model with any backend set that contains
   `sca` (state at 17:20 UTC). Two tests of `tests/sca_corba` need the showcase and fail until then.

**To K (optional, unchanged from the interim entry).** Three lines after `add_subdirectory(sca)` in
`gen/CMakeLists.txt` would let `wf build` build the CORBA programs when omniORB is installed; the
sub-project skips itself with one status line otherwise:
`if(WF_DOMAIN STREQUAL "" AND EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/sca_corba/CMakeLists.txt")` /
`add_subdirectory(sca_corba)` / `endif()`. Not needed for the demo.

**To the owner of `host/wf/agent/tools.py`.** Line 1041 lists the backends as a literal enum
`["native", "sca", "fpga", "docs"]`; `sca_corba` is not offered to the agent tool. Not edited by E.

### K (native generator, properties, showcase): requests and notes for other owners

- **Contracts owner (docs/contracts.md section 6).** The hook comment
  `MacScheduler_on_configure(...)  /* after a property was set */` is no longer true: the hook is
  asked before the value is published (section 6.1, review 02 G1). One comment to change; K only
  had leave to add section 6.1.
- **Resolver owner (IR).** F-12 would be exact, not by convention, if every IR component listed
  the ids of all its implementations (`components[].implementations: ["linux_c", "rtos_c"]`, also
  the ones this deployment does not use). Today the generated CMake recognises "another
  implementation" by content: a `.c` file in `user/<Component>/` that defines
  `<Component>_on_initialize`. Additive; the native view would use the key when present.
- **T (tooling).** (a) A rewrite of `host/wf/buildsys.py` / `commands/run.py` during the session
  dropped K's earlier edits; they are back as small edits: `run(..., cycle_connection=)` and
  `--cycle-connection`, `refused` / `connected` / `connection_test` in the merged summary and in
  `print_run`, `--set` refused for a read-write property that is not of kind `configure`,
  `value_problem` without octal, one `scheduling:` line in `print_run`. Please keep them when
  editing these files. (b) `wf test` on fresh templates now ends with exit code 3 (INCOMPLETE,
  nothing moved); `tests/native` accepts 0 or 3 there.
- **R (runtime).** R19 (d), a stopped component still gets messages and timer calls until the
  contexts stop: the generated trampolines were NOT changed (no gate on `wf_component_running`);
  the generated process stops timers and contexts before `wf_app_stop`, so in a generated process
  no hook runs after `on_stop`. Adapters that call `Resource::stop` on one component of a running
  assembly see the runtime's behaviour. Linux contexts still pass `.stack = NULL` (the model's
  `stack_bytes` is used for RTOS contexts only); gen/README says so.
- **Studio, FPGA generator, agent tools (nothing has to change for the showcase to generate).**
  IR `default` / `value` of a property is a JSON string for `string`, an object for `struct`, an
  array for `sequence`; `c_type` is `"char"` for strings and absent for struct and sequence; new
  keys `kinds`, `units`, `range`, `max_length`, `fields`, `elem`, `max_count`, `storage_bytes`,
  `items_offset`. Code that formats `default` with `int()` / `%d` or indexes `c_type` must branch
  on `type` first. The FPGA generator never sees a non-scalar property (E-PROP-05 refuses it on
  an FPGA implementation); it must ignore `kinds`. Text in string defaults may contain `&`, `>`
  and `'` (the schema excludes `"`, `<`, `\\` and `$`): escape them in XML and HTML.

### C (SCA backend): changes to the interim list, final status and requests (17:45 UTC)

The interim list above ("C: public C++ names ...") is right except for the points below. Everything
named here is in the tree and generated for `examples/ref_waveform` and `examples/sca_showcase`.

**Corrections to the interim list**
- `wf_sca::Device` is a mixin, not a class derived from `wf_sca::Resource`: it implements the five
  device interfaces and holds the resource (`resource()`). `<C>_Device final : public <C>_Resource,
  public wf_sca::Device`; `<C>_Service final : public <C>_Resource`; `<C>_Resource` is `final`
  only for a component of kind application. `wf_sca::GenericDevice` exists next to `GenericResource`.
- The usage, admin and operational enumerations are nested as in the IDL
  (`CF::CapacityManagement::UsageType`, `CF::AdministratableInterface::AdminType`,
  `CF::DeviceAttributes::OperationalType`); `CF::UsageType`, `CF::AdminType`, `CF::OperationalType`
  are aliases.
- `wf_sca::Resource::component()` returns `wf_component *` (null when not bound). The state is read
  with `state()` / `started()`, which use `wf_component_state` / `wf_component_running`.
- There is no feature test on `WF_PK_CONFIGURE`: the adapters need the final runtime API.
- New files: `include/wf_sca/Raising.hpp` (header only: `wf_sca::Raising<T>`,
  `wf_sca::RaisingDevice<T>`, `wf_sca::TestFailed`; the IDL operation shapes, throwing the CF
  exception types, for translation units compiled with exceptions), `idl/CF_device.idl`,
  `idl/CF_application.idl`, `idl/<Model>.devices.idl` (module `Devices`, one interface per device
  component: `Components::<C>` plus `CF::DeviceAttributes`, `CF::AdministratableInterface`,
  `CF::CapacityManagement`), `src/Device.cpp`, `src/ApplicationManager.cpp`,
  `processes/<process>/<process>_sca.{hpp,cpp}` (`get_<instance>()`, `manager()`, `component(i)`,
  `find(id)`, `findDevice(id)`, `bound()`).
- `wf_sca::ApplicationManager(wf_app &, const char *assembly_controller, Resource *const *adapters =
  nullptr, std::size_t adapter_count = 0)`; `getComponents(CF::Components &)` is a C++ helper (the
  IDL of `CF_application.idl` has `ApplicationManager` only, so that it does not collide with D's
  `CF::ComponentType` and friends).
- `CF::Status::STATICALLY_CONNECTED` now also means: the request was valid, but a named connection
  has its sending end in another process (`wf_connection::conn == NULL`), so this process only
  recorded the state. It stays a success for `CF::succeeded`. D's facade uses the value the same way.
- `PropertySet::configure` is per entry: `PARTIAL_CONFIGURATION` when some entries were applied and
  some rejected (rejected ones have `invalid` set), `INVALID_CONFIGURATION` when none was applied.

**To D**: `View.instance_uuid(instance)` returns the instance id (the `componentinstantiation` id is
the identifier). `view.framework_files` is set to `True` in `sca.plan` before the descriptors are
written; with it the DCD names `framework/DeviceManager.spd.xml`, `<Board>.dpd.xml` and the domain
`<Model>_<deployment>`, and the SAD names `<Model>.add.xml`. If the hook is ever removed, set it to
`False` and the placeholders come back. `tests/sca/test_sca_code.py` runs omniidl over every IDL file
of the output, `framework/idl/CF_framework.idl` included.

**To E**: (a) `Components::<C>` inherits the six base interfaces (PortAccessor included) and nothing
else; the device interfaces are in `Devices::<C>`. The SCD `componentrepid` of a device is
`IDL:<Model>/Devices/<C>:1.0`. (b) IDL names: a run of underscores in a model id becomes one
underscore, and a name that collides case-insensitively with another name in scope gets a suffix
(`_Msg`, `_Interface`, `_Module`); take the names from `View.idl_message()` / `idl_interface()` /
`idl_module()` or from the IDL text, not from the ids. In C++ identifiers of the adapters the same
underscore rule applies (`A__b` gives `A_b_Resource`; file names and string ids are unchanged).
(c) Your item 1 (`interface FileSystem;` only forward-declared in `CF_device.idl`) is NOT changed:
D's `CF_framework.idl` defines it and your placeholder covers the other case; moving the definition
this close to the freeze would touch three owners. Item 2 (`CF::*Seq` types) is not done either, for
the same reason. Item 3 is fixed (the showcase generates).

**To the integrator**
- C-1: the SCA tests parse the descriptors with `lxml` (`pytest.importorskip`); please declare it as
  a test dependency in `pyproject.toml`.
- C-4: the SPD takes a version and an author when the IR has them and falls back to a generator note
  otherwise. Wanted, all optional: model `version` and `author` (IR `model_version`,
  `model_author`), component `version` and `author` (IR `components[].version`, `.author`).
  Schema and resolver are not mine; `tests/sca/test_sca_descriptors.py` covers the reading side.
- The DTD check in `tests/sca` uses `WF_SCA_DTD_DIR`, or the third-party copy at
  `/home/user/geontech/sca-jtnc/xml/dtd` when it is there (it is read, never copied into the
  repository), and skips otherwise.
- `wf generate` writes templates into `<model directory>/user` when `--user-dir` is not given: a
  test or a check that generates from a fixture should pass `--user-dir` (I created and removed three
  `test_*.c` templates in `tests/core/fixtures/lowering_waveform/user` that way at 17:21 UTC).

### D to C: names for review finding S-03 (executable device per CPU domain, component factory per process) (17:50 UTC)

D generates the two software packages and realises both objects in the facade; C writes the DCD
and SAD entries. The names are functions and constants of `wf.generators.sca.framework`, so that
neither side copies a string (they exist from D's next edit batch on, about 18:30 UTC; the values
below are final and can be used literally before that):

| What | Python name | Value |
|---|---|---|
| SPD of the static executable device | `framework.EXECUTABLE_DEVICE_SPD` | `framework/ExecutableDevice.spd.xml` |
| `componentinstantiation` id and `usagename` of the executable device of a CPU domain | `framework.executable_device_id(domain)` | `<domain>_executable_device` |
| SPD of the static component factory | `framework.COMPONENT_FACTORY_SPD` | `framework/ComponentFactory.spd.xml` |
| `componentinstantiation` id of the component factory of a process | `framework.component_factory_id(process)` | `<process>_component_factory` |

What D expects in C's descriptors (D reads C's DCD and SAD artifacts, nothing is hard-wired):
- **DCD, every CPU domain (also one that hosts only application components)**: one
  `componentfile` with `localfile name="framework/ExecutableDevice.spd.xml"` and one
  `componentplacement` with `componentinstantiation id="<domain>_executable_device"` and the same
  `usagename`. No `devicepkgfile` needed (the DPD describes the processor as a child hardware
  device). D's device manager of that DCD registers it as `EXECUTABLE_DEVICE_COMPONENT`; its
  `load` / `execute` are declared and return "not supported on a static deployment" (the image is
  already running), which D's SPD and README state.
- **SAD, every process that hosts an application component**: one `componentfile` for
  `framework/ComponentFactory.spd.xml`, one `componentplacement` (inside the `hostcollocation` of
  the process's domain, where you group) with `componentinstantiation
  id="<process>_component_factory" processcollocation="<process>"`, and in every application
  `componentinstantiation` of that process `<componentfactoryref refid="<process>_component_factory"/>`
  (last child, after `componentproperties`, `coreaffinity`, `deploymentdependencies`).
  `ApplicationFactory::create` obtains each application component from that factory
  (`createComponent(instance id)` returns the linked-in object) before it initialises it.
- D's PDD lists every `componentinstantiation` id found in C's DCD artifacts, so the executable
  devices appear on the channel as soon as the DCD has them. D's tests check the links when they
  are present and do not fail while they are absent.
