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

(R writes the confirmed signatures, status codes and what the generator must emit here.)

## K: IR notes

(K writes any deviation from section 2 here.)

## X: lowering notes

(X writes any deviation from section 3 here.)

## Requests

