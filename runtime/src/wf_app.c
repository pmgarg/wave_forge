/* Application manager: an SCA-shaped lifecycle over a static component table.
 *
 *   NEW --initialize--> INITIALIZED --start--> RUNNING --stop--> STOPPED --release--> RELEASED
 *                            |                                      |  ^
 *                            +------------- release -----------------+  +-- start (restart)
 *
 * A component whose operation fails becomes FAILED; it can still be released. */
#include "wf_internal.h"

static wf_osal_event g_stop_event;
static _Atomic bool g_stop_event_ready;
static _Atomic int g_wait_reason;
static wf_osal_lock g_result_lock;        /* guards wf_app.result and wf_app.result_reason */
static _Atomic bool g_result_lock_ready;
static _Atomic bool g_any_failed;         /* a component of any application reported a failure */

void wf_app_runtime_init_(void)
{
    if (!atomic_load_explicit(&g_stop_event_ready, memory_order_acquire)) {
        if (wf_osal_event_init(&g_stop_event) == WF_OK) {
            atomic_store_explicit(&g_stop_event_ready, true, memory_order_release);
        }
    }
    if (!atomic_load_explicit(&g_result_lock_ready, memory_order_acquire)) {
        if (wf_osal_lock_init(&g_result_lock) == WF_OK) {
            atomic_store_explicit(&g_result_lock_ready, true, memory_order_release);
        }
    }
}

/* ---- the verdict of the run -------------------------------------------------- */

static bool result_lock(void)
{
    bool ready = atomic_load_explicit(&g_result_lock_ready, memory_order_acquire);
    if (ready) {
        wf_osal_lock_acquire(&g_result_lock);
    }
    return ready; /* before wf_runtime_init there is one thread and nothing to guard */
}

static void result_unlock(bool locked)
{
    if (locked) {
        wf_osal_lock_release(&g_result_lock);
    }
}

void wf_app_report_result(wf_app *app, bool ok, const char *reason)
{
    if (app == NULL) {
        return;
    }
    if (!ok) {
        atomic_store_explicit(&g_any_failed, true, memory_order_release);
    }
    bool locked = result_lock();
    /* A failure is final and keeps its first reason; ok only fills an empty verdict. */
    bool take = ok ? (app->result == (uint32_t)WF_RESULT_NONE) : (app->result != (uint32_t)WF_RESULT_FAILED);
    if (take) {
        size_t n = 0u;
        if (reason != NULL) {
            while (n < WF_RESULT_REASON_MAX - 1u && reason[n] != '\0') {
                app->result_reason[n] = reason[n];
                n++;
            }
        }
        app->result_reason[n] = '\0';
        app->result = (uint32_t)(ok ? WF_RESULT_OK : WF_RESULT_FAILED);
    }
    result_unlock(locked);
}

wf_run_result wf_app_result(wf_app *app, char *reason, size_t cap)
{
    if (reason != NULL && cap > 0u) {
        reason[0] = '\0';
    }
    if (app == NULL) {
        return WF_RESULT_NONE;
    }
    bool locked = result_lock();
    wf_run_result r = (wf_run_result)app->result;
    if (reason != NULL && cap > 0u) {
        size_t n = 0u;
        while (n < cap - 1u && n < WF_RESULT_REASON_MAX - 1u && app->result_reason[n] != '\0') {
            reason[n] = app->result_reason[n];
            n++;
        }
        reason[n] = '\0';
    }
    result_unlock(locked);
    return r;
}

void wf_exit_code_forget_failures(void)
{
    atomic_store_explicit(&g_any_failed, false, memory_order_release);
}

int wf_exit_code(int wf_main_result)
{
    if (wf_main_result == 0 && atomic_load_explicit(&g_any_failed, memory_order_acquire)) {
        return 1;
    }
    return wf_main_result;
}

/* wf_app.stop_requested is a plain `volatile int` in the public struct (it must stay
 * usable from C++ and from handlers). It is written by handler threads and read by the
 * thread in wf_app_wait, so every access here goes through an atomic builtin. */
static inline void stop_flag_set(wf_app *app, int value)
{
    __atomic_store_n(&app->stop_requested, value, __ATOMIC_RELEASE);
}

static inline int stop_flag_get(const wf_app *app)
{
    return __atomic_load_n(&app->stop_requested, __ATOMIC_ACQUIRE);
}

static bool app_valid(const wf_app *app)
{
    return app != NULL && (app->count == 0u || app->components != NULL);
}

/* ---- manager-owned component fields --------------------------------------
 * wf_component is a public struct with plain fields. They are read by any thread that
 * asks for a state or allocates capacity, so every access goes through atomic builtins. */
static inline wf_lifecycle_state state_get(const wf_component *c)
{
    return __atomic_load_n(&c->state, __ATOMIC_ACQUIRE);
}

static inline void state_set(wf_component *c, wf_lifecycle_state s)
{
    __atomic_store_n(&c->state, s, __ATOMIC_RELEASE);
}

static inline bool state_live(wf_lifecycle_state s)
{
    return s == WF_STATE_INITIALIZED || s == WF_STATE_RUNNING || s == WF_STATE_STOPPED;
}

#define COMP_CLAIMED 1u /* a life-cycle operation is running on the component */
#define COMP_MARKED 2u  /* changed by the whole-application call in progress (for its roll-back) */
#define COMP_STOP_FAILED 4u /* the last stop operation failed: still RUNNING, and releasable */

static inline bool comp_claim(wf_component *c)
{
    return (__atomic_fetch_or(&c->busy, COMP_CLAIMED, __ATOMIC_ACQ_REL) & COMP_CLAIMED) == 0u;
}

static inline void comp_unclaim(wf_component *c)
{
    (void)__atomic_fetch_and(&c->busy, ~COMP_CLAIMED, __ATOMIC_RELEASE);
}

static inline void comp_mark(wf_component *c)
{
    (void)__atomic_fetch_or(&c->busy, COMP_MARKED, __ATOMIC_RELEASE);
}

static inline bool comp_stop_failed(const wf_component *c)
{
    return (__atomic_load_n(&c->busy, __ATOMIC_ACQUIRE) & COMP_STOP_FAILED) != 0u;
}

/* Clears the mark and tells whether it was set. */
static inline bool comp_unmark(wf_component *c)
{
    return (__atomic_fetch_and(&c->busy, ~COMP_MARKED, __ATOMIC_ACQ_REL) & COMP_MARKED) != 0u;
}

/* ---- connection table ------------------------------------------------------ */

static bool connections_valid(const wf_app *app)
{
    return app != NULL && app->connections != NULL && app->connection_count > 0u;
}

static inline bool same_id(const char *a, const char *b)
{
    return a != NULL && b != NULL && strcmp(a, b) == 0;
}

static void entry_set(wf_connection *e, bool connected)
{
    /* FIX-SCA S-08: a sending connection that carries a run-time connection is left alone. */
    if (e->conn != NULL && !wf_conn_external(e->conn)) {
        (void)wf_conn_set_enabled(e->conn, connected);
    }
    __atomic_store_n(&e->connected, connected, __ATOMIC_RELEASE);
}

/* True when no end of the connection that lives in this process is uninitialised. */
static bool entry_ends_live(wf_app *app, const wf_connection *e)
{
    const char *ends[2] = { e->from_instance, e->to_instance };
    for (unsigned i = 0; i < 2u; i++) {
        const wf_component *c = (ends[i] != NULL) ? wf_app_find(app, ends[i]) : NULL;
        if (c != NULL && !state_live(state_get(c))) {
            return false;
        }
    }
    return true;
}

static bool entry_touches(const wf_connection *e, const wf_component *c)
{
    return same_id(e->from_instance, c->identifier) || same_id(e->to_instance, c->identifier);
}

/* After `c` was initialised: open the connections that are complete now. */
static void connect_ready(wf_app *app, const wf_component *c)
{
    if (!connections_valid(app)) {
        return;
    }
    for (uint32_t i = 0; i < app->connection_count; i++) {
        wf_connection *e = &app->connections[i];
        if (entry_touches(e, c) && entry_ends_live(app, e) && (e->conn == NULL || !wf_conn_external(e->conn))) {
            entry_set(e, true);
        }
    }
}

static void runtime_disconnect_of(wf_app *app, const wf_component *c);   /* FIX-SCA S-08 */

/* Before `c` is released: close its connections. */
static void disconnect_of(wf_app *app, const wf_component *c)
{
    runtime_disconnect_of(app, c);   /* FIX-SCA S-08 */
    if (!connections_valid(app)) {
        return;
    }
    for (uint32_t i = 0; i < app->connection_count; i++) {
        wf_connection *e = &app->connections[i];
        if (entry_touches(e, c)) {
            entry_set(e, false);
        }
    }
}

wf_connection *wf_app_find_connection(wf_app *app, const char *connection_id)
{
    if (!connections_valid(app) || connection_id == NULL) {
        return NULL;
    }
    for (uint32_t i = 0; i < app->connection_count; i++) {
        if (same_id(app->connections[i].id, connection_id)) {
            return &app->connections[i];
        }
    }
    return NULL;
}

wf_status wf_app_connect(wf_app *app, const char *connection_id)
{
    wf_connection *e = wf_app_find_connection(app, connection_id);
    if (e == NULL) {
        return WF_INVALID;
    }
    if (!entry_ends_live(app, e)) {
        return WF_STATE;
    }
    if (e->conn != NULL && wf_conn_external(e->conn)) {
        return WF_STATE; /* FIX-SCA S-08: the uses port is connected elsewhere at run time */
    }
    entry_set(e, true);
    return WF_OK;
}

/* ---- FIX-SCA S-08: connections made at run time ------------------------------ */

const wf_port_entry *wf_app_find_port(const wf_app *app, const char *instance, const char *port)
{
    if (app == NULL || app->ports == NULL || instance == NULL || port == NULL) {
        return NULL;
    }
    for (uint32_t i = 0; i < app->port_count; i++) {
        const wf_port_entry *p = &app->ports[i];
        if (same_id(p->instance, instance) && same_id(p->port, port)) {
            return p;
        }
    }
    return NULL;
}

/* The model connection that leaves through `conn`, or NULL. */
static wf_connection *entry_of_conn(wf_app *app, const wf_conn *conn)
{
    if (!connections_valid(app)) {
        return NULL;
    }
    for (uint32_t i = 0; i < app->connection_count; i++) {
        if (app->connections[i].conn == conn) {
            return &app->connections[i];
        }
    }
    return NULL;
}

/* Retarget, waiting up to timeout_us for earlier messages to be delivered. */
static wf_status retarget_drained(wf_conn *conn, const wf_port_entry *dst, uint64_t timeout_us)
{
    const uint64_t start = wf_osal_now_us();
    for (;;) {
        wf_status st = wf_conn_retarget(conn, dst);
        if (st != WF_UNAVAILABLE) {
            return st;
        }
        if (wf_osal_now_us() - start >= timeout_us) {
            return WF_TIMEOUT;
        }
        wf_osal_sleep_us(500u);
    }
}

static bool live_instance(wf_app *app, const char *identifier)
{
    const wf_component *c = wf_app_find(app, identifier);
    return c != NULL && state_live(state_get(c));
}

wf_status wf_app_connect_ports(wf_app *app, const char *from_instance, const char *from_port,
                               const char *to_instance, const char *to_port, uint64_t drain_timeout_us)
{
    const wf_port_entry *from = wf_app_find_port(app, from_instance, from_port);
    const wf_port_entry *to = wf_app_find_port(app, to_instance, to_port);
    if (from == NULL || to == NULL || from->provides || !to->provides || from->conn == NULL ||
        from->kind == WF_CONN_REMOTE || from->interface_id == NULL || !same_id(from->interface_id, to->interface_id) ||
        from->msg_bytes != to->msg_bytes || to->handler == NULL) {
        return WF_INVALID;
    }
    if (!live_instance(app, from_instance) || !live_instance(app, to_instance)) {
        return WF_STATE;
    }
    const wf_connection *model = entry_of_conn(app, from->conn);
    if (wf_conn_external(from->conn) || wf_conn_enabled(from->conn) ||
        (model != NULL && __atomic_load_n(&model->connected, __ATOMIC_ACQUIRE))) {
        return WF_STATE; /* one connection per uses port: disconnect the one it has first */
    }
    wf_status st = retarget_drained(from->conn, to, drain_timeout_us);
    if (st != WF_OK) {
        return st;
    }
    wf_conn_set_external_(from->conn, true);
    (void)wf_conn_set_enabled(from->conn, true);
    return WF_OK;
}

/* Ends the run-time connection of `p` (a uses port with a connection); waits up to timeout_us. */
static wf_status runtime_end(const wf_port_entry *p, uint64_t timeout_us)
{
    if (!wf_conn_external(p->conn)) {
        return WF_OK;
    }
    (void)wf_conn_set_enabled(p->conn, false);
    wf_status st = retarget_drained(p->conn, NULL, timeout_us);
    if (st != WF_OK) {
        return st;   /* disabled; still points at the run-time destination */
    }
    wf_conn_set_external_(p->conn, false);
    return WF_OK;
}

wf_status wf_app_disconnect_port(wf_app *app, const char *from_instance, const char *from_port,
                                 uint64_t drain_timeout_us)
{
    const wf_port_entry *p = wf_app_find_port(app, from_instance, from_port);
    if (p == NULL || p->provides) {
        return WF_INVALID;
    }
    if (p->conn == NULL) {
        return WF_OK;
    }
    return runtime_end(p, drain_timeout_us);
}

/* Before `c` is released: end the run-time connections from its uses ports and into it.
 * Nothing waits here; a connection whose messages are still queued stays disabled. */
static void runtime_disconnect_of(wf_app *app, const wf_component *c)
{
    if (app == NULL || app->ports == NULL) {
        return;
    }
    for (uint32_t i = 0; i < app->port_count; i++) {
        const wf_port_entry *p = &app->ports[i];
        if (p->provides || p->conn == NULL || !wf_conn_external(p->conn)) {
            continue;
        }
        if (same_id(p->instance, c->identifier) || wf_conn_dst_instance_(p->conn) == c->self) {
            (void)runtime_end(p, 0u);
        }
    }
}

wf_status wf_app_disconnect(wf_app *app, const char *connection_id)
{
    wf_connection *e = wf_app_find_connection(app, connection_id);
    if (e == NULL) {
        return WF_INVALID;
    }
    entry_set(e, false);
    return WF_OK;
}

/* ---- life cycle of one component ------------------------------------------- */

typedef enum { OP_INITIALIZE, OP_START, OP_STOP, OP_RELEASE, OP_RUN_TEST } life_op;

static bool op_allowed(life_op op, wf_lifecycle_state s)
{
    switch (op) {
    case OP_INITIALIZE: return s == WF_STATE_NEW;
    case OP_START: return s == WF_STATE_INITIALIZED || s == WF_STATE_STOPPED;
    case OP_STOP: return s == WF_STATE_RUNNING;
    case OP_RELEASE: return s == WF_STATE_INITIALIZED || s == WF_STATE_STOPPED || s == WF_STATE_FAILED;
    case OP_RUN_TEST: return state_live(s);
    default: return false;
    }
}

/* A component whose stop operation failed is still RUNNING (it stays usable and the stop can
 * be repeated). It can be released all the same, so that a shutdown is not blocked by it. */
static bool comp_op_allowed(life_op op, const wf_component *c)
{
    wf_lifecycle_state s = state_get(c);
    return op_allowed(op, s) || (op == OP_RELEASE && s == WF_STATE_RUNNING && comp_stop_failed(c));
}

/* The one place where a component operation is called and wf_component.state changes. */
static wf_status comp_do(wf_app *app, wf_component *c, life_op op, uint32_t test_id)
{
    if (!comp_claim(c)) {
        return WF_STATE; /* another life-cycle operation on this component is running */
    }
    wf_status st = WF_OK;
    if (!comp_op_allowed(op, c)) {
        st = WF_STATE;
    } else {
        const wf_component_ops *ops = c->ops;
        switch (op) {
        case OP_INITIALIZE:
            st = (ops != NULL && ops->initialize != NULL) ? ops->initialize(c->self) : WF_OK;
            state_set(c, (st == WF_OK) ? WF_STATE_INITIALIZED : WF_STATE_FAILED);
            if (st == WF_OK) {
                connect_ready(app, c);
            }
            break;
        case OP_START:
            st = (ops != NULL && ops->start != NULL) ? ops->start(c->self) : WF_OK;
            state_set(c, (st == WF_OK) ? WF_STATE_RUNNING : WF_STATE_FAILED);
            break;
        case OP_STOP:
            /* The state changes once, after the operation, and only when it succeeded: a
             * stop that fails leaves the component RUNNING, as it was, and usable. */
            st = (ops != NULL && ops->stop != NULL) ? ops->stop(c->self) : WF_OK;
            if (st == WF_OK) {
                (void)__atomic_fetch_and(&c->busy, ~COMP_STOP_FAILED, __ATOMIC_RELEASE);
                state_set(c, WF_STATE_STOPPED);
            } else {
                (void)__atomic_fetch_or(&c->busy, COMP_STOP_FAILED, __ATOMIC_RELEASE);
            }
            break;
        case OP_RELEASE:
            disconnect_of(app, c);
            st = (ops != NULL && ops->release_object != NULL) ? ops->release_object(c->self) : WF_OK;
            state_set(c, WF_STATE_RELEASED);
            (void)__atomic_fetch_and(&c->busy, ~COMP_STOP_FAILED, __ATOMIC_RELEASE);
            for (uint32_t i = 0; i < WF_CAPACITY_SLOTS; i++) {
                __atomic_store_n(&c->capacity_used[i], (uint64_t)0u, __ATOMIC_RELEASE);
            }
            break;
        case OP_RUN_TEST:
        default:
            st = (ops != NULL && ops->run_test != NULL) ? ops->run_test(c->self, test_id) : WF_UNAVAILABLE;
            break;
        }
    }
    comp_unclaim(c);
    return st;
}

wf_lifecycle_state wf_component_state(const wf_component *component)
{
    return (component == NULL) ? WF_STATE_NEW : state_get(component);
}

bool wf_component_running(const wf_component *component)
{
    return component != NULL && state_get(component) == WF_STATE_RUNNING;
}

bool wf_component_stop_failed(const wf_component *component)
{
    return component != NULL && state_get(component) == WF_STATE_RUNNING && comp_stop_failed(component);
}

static wf_status comp_call(wf_app *app, const char *identifier, life_op op, uint32_t test_id)
{
    wf_component *c = wf_app_find(app, identifier);
    return (c == NULL) ? WF_INVALID : comp_do(app, c, op, test_id);
}

wf_status wf_app_component_initialize(wf_app *app, const char *identifier)
{
    return comp_call(app, identifier, OP_INITIALIZE, 0u);
}

wf_status wf_app_component_start(wf_app *app, const char *identifier)
{
    return comp_call(app, identifier, OP_START, 0u);
}

wf_status wf_app_component_stop(wf_app *app, const char *identifier)
{
    return comp_call(app, identifier, OP_STOP, 0u);
}

wf_status wf_app_component_release(wf_app *app, const char *identifier)
{
    return comp_call(app, identifier, OP_RELEASE, 0u);
}

wf_status wf_app_component_run_test(wf_app *app, const char *identifier, uint32_t test_id)
{
    return comp_call(app, identifier, OP_RUN_TEST, test_id);
}

/* ---- life cycle of the whole application ------------------------------------
 * These work on the components that still need the step, so they can be mixed with the
 * per-component calls. A step that fails is rolled back for the components this call
 * changed, in reverse order. */

static bool components_present(const wf_app *app)
{
    if (!app_valid(app)) {
        return false;
    }
    for (uint32_t i = 0; i < app->count; i++) {
        if (app->components[i] == NULL) {
            return false;
        }
    }
    return true;
}

wf_status wf_app_initialize(wf_app *app)
{
    if (!components_present(app)) {
        return WF_INVALID;
    }
    bool any = false;
    for (uint32_t i = 0; i < app->count; i++) {
        wf_lifecycle_state s = state_get(app->components[i]);
        if (s == WF_STATE_NEW) {
            any = true;
        } else if (!state_live(s)) {
            return WF_STATE; /* released or failed: this application cannot be initialised again */
        }
    }
    if (!any && app->count > 0u) {
        return WF_STATE; /* already initialised */
    }
    stop_flag_set(app, 0);
    wf_status st = WF_OK;
    for (uint32_t i = 0; i < app->count && st == WF_OK; i++) {
        wf_component *c = app->components[i];
        if (state_get(c) != WF_STATE_NEW) {
            continue;
        }
        st = comp_do(app, c, OP_INITIALIZE, 0u);
        if (st == WF_OK) {
            comp_mark(c);
        }
    }
    for (uint32_t i = app->count; i > 0u; i--) {
        wf_component *c = app->components[i - 1u];
        if (comp_unmark(c) && st != WF_OK) {
            (void)comp_do(app, c, OP_RELEASE, 0u);
        }
    }
    return st;
}

wf_status wf_app_start(wf_app *app)
{
    if (!components_present(app)) {
        return WF_INVALID;
    }
    bool any = false;
    for (uint32_t i = 0; i < app->count; i++) {
        wf_lifecycle_state s = state_get(app->components[i]);
        if (s == WF_STATE_INITIALIZED || s == WF_STATE_STOPPED) {
            any = true;
        } else if (s != WF_STATE_RUNNING) {
            return WF_STATE;
        }
    }
    if (!any && app->count > 0u) {
        return WF_STATE; /* everything is running already */
    }
    wf_status st = WF_OK;
    for (uint32_t i = 0; i < app->count && st == WF_OK; i++) {
        wf_component *c = app->components[i];
        if (state_get(c) == WF_STATE_RUNNING) {
            continue;
        }
        st = comp_do(app, c, OP_START, 0u);
        if (st == WF_OK) {
            comp_mark(c);
        }
    }
    for (uint32_t i = app->count; i > 0u; i--) {
        wf_component *c = app->components[i - 1u];
        if (comp_unmark(c) && st != WF_OK) {
            (void)comp_do(app, c, OP_STOP, 0u);
        }
    }
    return st;
}

wf_status wf_app_stop(wf_app *app)
{
    if (!components_present(app)) {
        return WF_INVALID;
    }
    bool any = false;
    for (uint32_t i = 0; i < app->count; i++) {
        if (state_get(app->components[i]) == WF_STATE_RUNNING) {
            any = true;
        }
    }
    if (!any) {
        return WF_STATE;
    }
    wf_status first = WF_OK;
    for (uint32_t i = app->count; i > 0u; i--) {
        wf_component *c = app->components[i - 1u];
        if (state_get(c) != WF_STATE_RUNNING) {
            continue;
        }
        wf_status st = comp_do(app, c, OP_STOP, 0u);
        if (st != WF_OK && first == WF_OK) {
            first = st;
        }
    }
    return first;
}

wf_status wf_app_release(wf_app *app)
{
    if (!components_present(app)) {
        return WF_INVALID;
    }
    bool any = false;
    for (uint32_t i = 0; i < app->count; i++) {
        const wf_component *c = app->components[i];
        if (state_get(c) == WF_STATE_RUNNING && !comp_stop_failed(c)) {
            return WF_STATE; /* stop first */
        }
        if (comp_op_allowed(OP_RELEASE, c)) {
            any = true;
        }
    }
    if (!any) {
        return WF_STATE;
    }
    wf_status first = WF_OK;
    for (uint32_t i = app->count; i > 0u; i--) {
        wf_component *c = app->components[i - 1u];
        if (!comp_op_allowed(OP_RELEASE, c)) {
            continue;
        }
        wf_status st = comp_do(app, c, OP_RELEASE, 0u);
        if (st != WF_OK && first == WF_OK) {
            first = st;
        }
    }
    /* Entries that name no component of this process are closed here. */
    if (connections_valid(app)) {
        for (uint32_t i = 0; i < app->connection_count; i++) {
            entry_set(&app->connections[i], false);
        }
    }
    /* FIX-SCA S-08: and every run-time connection (disabled, pointed back when drained). */
    for (uint32_t i = 0; app->ports != NULL && i < app->port_count; i++) {
        const wf_port_entry *p = &app->ports[i];
        if (!p->provides && p->conn != NULL) {
            (void)runtime_end(p, 0u);
        }
    }
    return first;
}

wf_component *wf_app_find(wf_app *app, const char *identifier)
{
    if (!app_valid(app) || identifier == NULL) {
        return NULL;
    }
    for (uint32_t i = 0; i < app->count; i++) {
        wf_component *c = app->components[i];
        if (c != NULL && c->identifier != NULL && strcmp(c->identifier, identifier) == 0) {
            return c;
        }
    }
    return NULL;
}

/* ---- properties ------------------------------------------------------------- */

static wf_status find_property(const wf_component *c, const char *prop, uint32_t *index)
{
    if (prop == NULL || (c->property_count > 0u && c->properties == NULL)) {
        return WF_INVALID;
    }
    for (uint32_t i = 0; i < c->property_count; i++) {
        if (c->properties[i].id != NULL && strcmp(c->properties[i].id, prop) == 0) {
            *index = i;
            return WF_OK;
        }
    }
    return WF_INVALID;
}

/* kinds == 0 is a table written before the field existed: what `readonly` implied then. */
static uint32_t prop_kinds(const wf_property_desc *d)
{
    if (d->kinds != 0u) {
        return d->kinds;
    }
    return d->readonly ? WF_PK_QUERY : (WF_PK_CONFIGURE | WF_PK_QUERY);
}

wf_status wf_app_configure(wf_app *app, const char *identifier, const char *prop, const void *value, size_t bytes)
{
    wf_component *c = wf_app_find(app, identifier);
    uint32_t index = 0u;
    if (c == NULL || value == NULL || find_property(c, prop, &index) != WF_OK) {
        return WF_INVALID;
    }
    if (!state_live(state_get(c))) {
        return WF_STATE;
    }
    const wf_property_desc *d = &c->properties[index];
    if (d->readonly || bytes != d->bytes || (prop_kinds(d) & WF_PK_CONFIGURE) == 0u) {
        return WF_INVALID;
    }
    if (d->type == WF_T_STRING && memchr(value, 0, bytes) == NULL) {
        return WF_INVALID; /* not terminated inside its storage */
    }
    if (d->type == WF_T_SEQUENCE && d->max_count != 0u) {
        uint32_t count = 0u;
        if (bytes < sizeof(count)) {
            return WF_INVALID;
        }
        memcpy(&count, value, sizeof(count));
        if (count > d->max_count) {
            return WF_INVALID;
        }
    }
    if (c->ops == NULL || c->ops->configure == NULL) {
        return WF_UNAVAILABLE;
    }
    return c->ops->configure(c->self, index, value, bytes);
}

wf_status wf_app_query(wf_app *app, const char *identifier, const char *prop, void *value, size_t cap, size_t *bytes)
{
    wf_component *c = wf_app_find(app, identifier);
    uint32_t index = 0u;
    if (c == NULL || value == NULL || find_property(c, prop, &index) != WF_OK) {
        return WF_INVALID;
    }
    if (state_get(c) == WF_STATE_NEW) {
        return WF_STATE;
    }
    const wf_property_desc *d = &c->properties[index];
    if ((prop_kinds(d) & WF_PK_QUERY) == 0u) {
        return WF_INVALID;
    }
    if (cap < d->bytes) {
        return WF_TOO_SMALL;
    }
    if (c->ops == NULL || c->ops->query == NULL) {
        return WF_UNAVAILABLE;
    }
    size_t got = 0u;
    wf_status st = c->ops->query(c->self, index, value, cap, &got);
    if (st == WF_OK && d->type == WF_T_STRING && d->bytes > 0u) {
        ((char *)value)[d->bytes - 1u] = '\0'; /* a string value is always terminated */
    }
    if (bytes != NULL) {
        *bytes = got;
    }
    return st;
}

/* ---- device state and capacity ---------------------------------------------- */

static bool integer_type(wf_prop_type t)
{
    return t == WF_T_U8 || t == WF_T_U16 || t == WF_T_U32 || t == WF_T_U64 || t == WF_T_I8 || t == WF_T_I16 ||
           t == WF_T_I32 || t == WF_T_I64;
}

/* SCA-FINAL (S-06): the built-in capacity WF_USERS_CAPACITY_ID of a device without an integer
 * allocation property of its own (wf.h). USERS_INDEX stands for it where a property index goes. */
#define USERS_INDEX UINT32_MAX

static uint32_t allocation_count(const wf_component *c)
{
    uint32_t n = 0u;
    for (uint32_t i = 0; c->properties != NULL && i < c->property_count; i++) {
        n += (c->properties[i].kinds & WF_PK_ALLOCATION) != 0u ? 1u : 0u;
    }
    return n;
}

static bool has_users_capacity(const wf_component *c)
{
    if (c->kind != WF_KIND_DEVICE || (c->property_count > 0u && c->properties == NULL)) {
        return false;
    }
    for (uint32_t i = 0; i < c->property_count; i++) {
        if ((c->properties[i].kinds & WF_PK_ALLOCATION) != 0u && integer_type(c->properties[i].type)) {
            return false;
        }
    }
    return allocation_count(c) < WF_CAPACITY_SLOTS;
}

/* Distinct instances that the connection table connects to `c`. */
static uint64_t users_total(const wf_app *app, const wf_component *c)
{
    uint64_t n = 0u;
    for (uint32_t i = 0; app->connections != NULL && i < app->connection_count; i++) {
        const wf_connection *k = &app->connections[i];
        const char *peer = NULL;
        if (k->from_instance != NULL && k->to_instance != NULL && strcmp(k->from_instance, c->identifier) == 0) {
            peer = k->to_instance;
        } else if (k->from_instance != NULL && k->to_instance != NULL && strcmp(k->to_instance, c->identifier) == 0) {
            peer = k->from_instance;
        }
        if (peer == NULL || strcmp(peer, c->identifier) == 0) {
            continue;
        }
        bool seen = false;
        for (uint32_t j = 0; j < i && !seen; j++) {
            const wf_connection *e = &app->connections[j];
            if (e->from_instance == NULL || e->to_instance == NULL) {
                continue;
            }
            seen = (strcmp(e->from_instance, c->identifier) == 0 && strcmp(e->to_instance, peer) == 0) ||
                   (strcmp(e->to_instance, c->identifier) == 0 && strcmp(e->from_instance, peer) == 0);
        }
        n += seen ? 0u : 1u;
    }
    return n;
}

/* Resolves an allocation property to its property index and capacity slot. */
static wf_status capacity_slot(const wf_component *c, const char *prop, uint32_t *index, uint32_t *slot)
{
    if (prop != NULL && strcmp(prop, WF_USERS_CAPACITY_ID) == 0 && find_property(c, prop, index) != WF_OK) {
        if (!has_users_capacity(c)) {   /* SCA-FINAL (S-06) */
            return WF_INVALID;
        }
        *index = USERS_INDEX;
        *slot = allocation_count(c);
        return WF_OK;
    }
    if (find_property(c, prop, index) != WF_OK) {
        return WF_INVALID;
    }
    const wf_property_desc *d = &c->properties[*index];
    if ((d->kinds & WF_PK_ALLOCATION) == 0u || !integer_type(d->type)) {
        return WF_INVALID;
    }
    uint32_t n = 0u;
    for (uint32_t i = 0; i < *index; i++) {
        if ((c->properties[i].kinds & WF_PK_ALLOCATION) != 0u) {
            n++;
        }
    }
    if (n >= WF_CAPACITY_SLOTS) {
        return WF_EXHAUSTED;
    }
    *slot = n;
    return WF_OK;
}

/* The total capacity is the current value of the property; a negative value counts as 0. */
static wf_status capacity_total(const wf_app *app, wf_component *c, uint32_t index, uint64_t *total)
{
    if (index == USERS_INDEX) {   /* SCA-FINAL (S-06): the built-in capacity */
        *total = users_total(app, c);
        return WF_OK;
    }
    if (c->ops == NULL || c->ops->query == NULL) {
        return WF_UNAVAILABLE;
    }
    union {
        uint8_t u8; uint16_t u16; uint32_t u32; uint64_t u64;
        int8_t i8; int16_t i16; int32_t i32; int64_t i64;
    } v;
    memset(&v, 0, sizeof(v));
    size_t got = 0u;
    wf_status st = c->ops->query(c->self, index, &v, sizeof(v), &got);
    if (st != WF_OK) {
        return st;
    }
    int64_t sv = 0;
    switch (c->properties[index].type) {
    case WF_T_U8: *total = v.u8; return WF_OK;
    case WF_T_U16: *total = v.u16; return WF_OK;
    case WF_T_U32: *total = v.u32; return WF_OK;
    case WF_T_U64: *total = v.u64; return WF_OK;
    case WF_T_I8: sv = v.i8; break;
    case WF_T_I16: sv = v.i16; break;
    case WF_T_I32: sv = v.i32; break;
    case WF_T_I64: sv = v.i64; break;
    default: return WF_INVALID;
    }
    *total = (sv > 0) ? (uint64_t)sv : 0u;
    return WF_OK;
}

static bool capacity_none_used(const wf_component *c)
{
    for (uint32_t i = 0; i < WF_CAPACITY_SLOTS; i++) {
        if (__atomic_load_n(&c->capacity_used[i], __ATOMIC_ACQUIRE) != 0u) {
            return false;
        }
    }
    return true;
}

static inline bool oper_disabled(const wf_component *c)
{
    return state_get(c) == WF_STATE_FAILED || __atomic_load_n(&c->oper_disabled, __ATOMIC_ACQUIRE) != 0u;
}

static wf_status allocate_capacity_(wf_app *app, const char *identifier, const char *prop, uint64_t amount) /* WP-B: wrapped */
{
    wf_component *c = wf_app_find(app, identifier);
    uint32_t index = 0u, slot = 0u;
    if (c == NULL) {
        return WF_INVALID;
    }
    wf_status st = capacity_slot(c, prop, &index, &slot);
    if (st != WF_OK) {
        return st;
    }
    if (!state_live(state_get(c)) || oper_disabled(c) ||
        __atomic_load_n(&c->admin_state, __ATOMIC_ACQUIRE) != (uint32_t)WF_ADMIN_UNLOCKED) {
        return WF_STATE;
    }
    if (amount == 0u) {
        return WF_OK;
    }
    uint64_t total = 0u;
    st = capacity_total(app, c, index, &total);
    if (st != WF_OK) {
        return st;
    }
    uint64_t used = __atomic_load_n(&c->capacity_used[slot], __ATOMIC_ACQUIRE);
    do {
        if (used > total || amount > total - used) {
            return WF_ERR_CAPACITY;
        }
    } while (!__atomic_compare_exchange_n(&c->capacity_used[slot], &used, used + amount, true, __ATOMIC_ACQ_REL,
                                          __ATOMIC_ACQUIRE));
    return WF_OK;
}

/* SCA-FINAL: the total that allocate_capacity_ compares against. */
wf_status wf_app_capacity_total(wf_app *app, const char *identifier, const char *prop, uint64_t *total)
{
    wf_component *c = wf_app_find(app, identifier);
    uint32_t index = 0u, slot = 0u;
    if (c == NULL || total == NULL || capacity_slot(c, prop, &index, &slot) != WF_OK) {
        return WF_INVALID;
    }
    if (index != USERS_INDEX && !integer_type(c->properties[index].type)) {
        return WF_INVALID;
    }
    return capacity_total(app, c, index, total);
}

/* SCA-LAST: the allocated amount of the capacity wf_app_capacity_total reads. */
wf_status wf_app_capacity_used(wf_app *app, const char *identifier, const char *prop, uint64_t *used)
{
    wf_component *c = wf_app_find(app, identifier);
    uint32_t index = 0u, slot = 0u;
    if (c == NULL || used == NULL || capacity_slot(c, prop, &index, &slot) != WF_OK) {
        return WF_INVALID;
    }
    *used = __atomic_load_n(&c->capacity_used[slot], __ATOMIC_ACQUIRE);
    return WF_OK;
}

/* ---- SCA-LAST: execute options (STACK_SIZE, PRIORITY) of a component instance ---- */

/* The context belongs to the instance: its name is "<identifier>.<context>". */
static bool context_of(const wf_context *ctx, const char *identifier)
{
    const char *name = wf_context_name(ctx);
    size_t n = strlen(identifier);
    return name != NULL && strncmp(name, identifier, n) == 0 && name[n] == '.' && name[n + 1] != '\0';
}

/* The instance's contexts: count, largest stack and highest priority as requested now. */
static wf_status exec_scan(wf_app *app, const char *identifier, uint32_t *count, uint32_t *stack, uint32_t *priority)
{
    *count = 0u;
    *stack = 0u;
    *priority = 0u;
    if (app == NULL || identifier == NULL || identifier[0] == '\0' || wf_app_find(app, identifier) == NULL) {
        return WF_INVALID;
    }
    for (uint32_t i = 0; app->contexts != NULL && i < app->context_count; i++) {
        wf_context_sched s;
        if (!context_of(app->contexts[i], identifier) || wf_context_get_sched(app->contexts[i], &s) != WF_OK) {
            continue;
        }
        (*count)++;
        *stack = (s.requested_stack_bytes > *stack) ? s.requested_stack_bytes : *stack;
        *priority = (s.requested_priority > *priority) ? s.requested_priority : *priority;
    }
    return (*count > 0u) ? WF_OK : WF_UNAVAILABLE;
}

wf_status wf_app_exec_options(wf_app *app, const char *identifier, wf_exec_options *out)
{
    uint32_t count = 0u, stack = 0u, priority = 0u;
    if (out == NULL) {
        return WF_INVALID;
    }
    memset(out, 0, sizeof(*out));
    wf_status st = exec_scan(app, identifier, &count, &stack, &priority);
    if (st == WF_OK) {
        *out = (wf_exec_options){ .set_stack = true, .stack_bytes = stack, .set_priority = true, .priority = priority };
    }
    return st;
}

/* The new stack and priority of one context. false: it would leave the model limits. */
static bool exec_new(const wf_context_sched *s, const wf_exec_options *o, uint32_t largest, uint32_t highest,
                     uint32_t *stack, uint32_t *priority)
{
    *stack = s->requested_stack_bytes;
    *priority = s->requested_priority;
    if (o->set_stack) {
        /* the largest becomes o->stack_bytes exactly; the others keep their share of it */
        uint64_t scaled = (largest == 0u) ? o->stack_bytes : (uint64_t)o->stack_bytes * s->requested_stack_bytes / largest;
        if (scaled < WF_CONTEXT_STACK_MIN || scaled > WF_CONTEXT_STACK_MAX) {
            return false;
        }
        *stack = (uint32_t)scaled;
    }
    if (o->set_priority) {
        int64_t moved = (int64_t)s->requested_priority + (int64_t)o->priority - (int64_t)highest;
        if (moved < 0 || moved > (int64_t)WF_CONTEXT_PRIORITY_MAX) {
            return false;
        }
        *priority = (uint32_t)moved;
    }
    return true;
}

wf_status wf_app_set_exec_options(wf_app *app, const char *identifier, const wf_exec_options *options)
{
    uint32_t count = 0u, largest = 0u, highest = 0u;
    if (options == NULL || (options->set_priority && options->priority > WF_CONTEXT_PRIORITY_MAX) ||
        (options->set_stack && (options->stack_bytes < WF_CONTEXT_STACK_MIN ||
                                options->stack_bytes > WF_CONTEXT_STACK_MAX))) {
        return WF_INVALID;
    }
    wf_status st = exec_scan(app, identifier, &count, &largest, &highest);
    if (st != WF_OK) {
        return st;
    }
    /* check every context first: all or none */
    for (int pass = 0; pass < 2; pass++) {
        for (uint32_t i = 0; i < app->context_count; i++) {
            wf_context_sched s;
            uint32_t stack = 0u, priority = 0u;
            if (!context_of(app->contexts[i], identifier) || wf_context_get_sched(app->contexts[i], &s) != WF_OK) {
                continue;
            }
            if (!exec_new(&s, options, largest, highest, &stack, &priority)) {
                return WF_INVALID;
            }
            st = (pass == 0) ? wf_context_exec_check_(app->contexts[i], stack, priority)
                             : wf_context_set_exec(app->contexts[i], stack, priority);
            if (st != WF_OK) {
                return st;   /* pass 1 cannot fail where pass 0 passed: the caller starts the contexts */
            }
        }
    }
    return WF_OK;
}

static wf_status deallocate_capacity_(wf_app *app, const char *identifier, const char *prop, uint64_t amount) /* WP-B: wrapped */
{
    wf_component *c = wf_app_find(app, identifier);
    uint32_t index = 0u, slot = 0u;
    if (c == NULL) {
        return WF_INVALID;
    }
    wf_status st = capacity_slot(c, prop, &index, &slot);
    if (st != WF_OK) {
        return st;
    }
    uint64_t used = __atomic_load_n(&c->capacity_used[slot], __ATOMIC_ACQUIRE);
    do {
        if (amount > used) {
            return WF_ERR_CAPACITY;
        }
    } while (!__atomic_compare_exchange_n(&c->capacity_used[slot], &used, used - amount, true, __ATOMIC_ACQ_REL,
                                          __ATOMIC_ACQUIRE));
    if (capacity_none_used(c)) {
        /* a pending lock completes when the device has become idle */
        uint32_t expected = (uint32_t)WF_ADMIN_SHUTTING_DOWN;
        (void)__atomic_compare_exchange_n(&c->admin_state, &expected, (uint32_t)WF_ADMIN_LOCKED, false,
                                          __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
    }
    return WF_OK;
}

wf_usage_state wf_app_usage_state(wf_app *app, const char *identifier)
{
    wf_component *c = wf_app_find(app, identifier);
    if (c == NULL || (c->property_count > 0u && c->properties == NULL)) {
        return WF_USAGE_IDLE;
    }
    bool any_used = false, any_left = false;
    uint32_t slot = 0u;
    for (uint32_t i = 0; i < c->property_count && slot < WF_CAPACITY_SLOTS; i++) {
        const wf_property_desc *d = &c->properties[i];
        if ((d->kinds & WF_PK_ALLOCATION) == 0u) {
            continue;
        }
        uint64_t used = __atomic_load_n(&c->capacity_used[slot], __ATOMIC_ACQUIRE);
        uint64_t total = 0u;
        slot++;
        if (used != 0u) {
            any_used = true;
        }
        if (integer_type(d->type) && capacity_total(app, c, i, &total) == WF_OK && used < total) {
            any_left = true;
        }
    }
    if (has_users_capacity(c)) {   /* SCA-FINAL (S-06): the built-in capacity */
        uint64_t used = __atomic_load_n(&c->capacity_used[allocation_count(c)], __ATOMIC_ACQUIRE);
        any_used = any_used || used != 0u;
        any_left = any_left || used < users_total(app, c);
    }
    if (!any_used) {
        return WF_USAGE_IDLE;
    }
    return any_left ? WF_USAGE_ACTIVE : WF_USAGE_BUSY;
}

wf_admin_state wf_app_admin_state(wf_app *app, const char *identifier)
{
    const wf_component *c = wf_app_find(app, identifier);
    if (c == NULL) {
        return WF_ADMIN_LOCKED;
    }
    return (wf_admin_state)__atomic_load_n(&c->admin_state, __ATOMIC_ACQUIRE);
}

static wf_status set_admin_state_(wf_app *app, const char *identifier, wf_admin_state state) /* WP-B: wrapped */
{
    wf_component *c = wf_app_find(app, identifier);
    if (c == NULL) {
        return WF_INVALID;
    }
    if (state == WF_ADMIN_UNLOCKED) {
        __atomic_store_n(&c->admin_state, (uint32_t)WF_ADMIN_UNLOCKED, __ATOMIC_RELEASE);
        return WF_OK;
    }
    if (state != WF_ADMIN_LOCKED) {
        return WF_INVALID; /* SHUTTING_DOWN is reached through LOCKED, never set */
    }
    /* No new allocation is accepted from here on. The lock is complete once nothing is
     * allocated; a deallocation that empties the device meanwhile completes it as well. */
    __atomic_store_n(&c->admin_state, (uint32_t)WF_ADMIN_SHUTTING_DOWN, __ATOMIC_RELEASE);
    if (capacity_none_used(c)) {
        uint32_t expected = (uint32_t)WF_ADMIN_SHUTTING_DOWN;
        (void)__atomic_compare_exchange_n(&c->admin_state, &expected, (uint32_t)WF_ADMIN_LOCKED, false,
                                          __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
    }
    return WF_OK;
}

wf_operational_state wf_app_operational_state(wf_app *app, const char *identifier)
{
    const wf_component *c = wf_app_find(app, identifier);
    return (c == NULL || oper_disabled(c)) ? WF_OPER_DISABLED : WF_OPER_ENABLED;
}

static wf_status set_operational_state_(wf_app *app, const char *identifier, wf_operational_state state) /* WP-B: wrapped */
{
    wf_component *c = wf_app_find(app, identifier);
    if (c == NULL || (state != WF_OPER_ENABLED && state != WF_OPER_DISABLED)) {
        return WF_INVALID;
    }
    __atomic_store_n(&c->oper_disabled, (state == WF_OPER_DISABLED) ? 1u : 0u, __ATOMIC_RELEASE);
    return WF_OK;
}

/* ---- WP-B hook: state-change events ------------------------------------------
 * Every change of the administrative, operational or usage state of a component made
 * through the functions below is published as one StateChangeEventType on IDM_Channel
 * (wf_event_publish_state), with the component's identifier as producer and source. */
static void publish_if_changed(const wf_component *c, wf_state_category category, wf_state_change from,
                               wf_state_change to)
{
    if (c != NULL && from != to) {
        (void)wf_event_publish_state(c->identifier, c->identifier, category, from, to);
    }
}

wf_status wf_app_allocate_capacity(wf_app *app, const char *identifier, const char *prop, uint64_t amount)
{
    wf_usage_state before = wf_app_usage_state(app, identifier);
    wf_status st = allocate_capacity_(app, identifier, prop, amount);
    if (st == WF_OK) {
        publish_if_changed(wf_app_find(app, identifier), WF_SC_USAGE_STATE_EVENT, wf_state_change_of_usage(before),
                           wf_state_change_of_usage(wf_app_usage_state(app, identifier)));
    }
    return st;
}

wf_status wf_app_deallocate_capacity(wf_app *app, const char *identifier, const char *prop, uint64_t amount)
{
    wf_usage_state before = wf_app_usage_state(app, identifier);
    wf_admin_state admin_before = wf_app_admin_state(app, identifier);
    wf_status st = deallocate_capacity_(app, identifier, prop, amount);
    if (st == WF_OK) {
        const wf_component *c = wf_app_find(app, identifier);
        publish_if_changed(c, WF_SC_USAGE_STATE_EVENT, wf_state_change_of_usage(before),
                           wf_state_change_of_usage(wf_app_usage_state(app, identifier)));
        publish_if_changed(c, WF_SC_ADMINISTRATIVE_STATE_EVENT, wf_state_change_of_admin(admin_before),
                           wf_state_change_of_admin(wf_app_admin_state(app, identifier)));
    }
    return st;
}

wf_status wf_app_set_admin_state(wf_app *app, const char *identifier, wf_admin_state state)
{
    wf_admin_state before = wf_app_admin_state(app, identifier);
    wf_status st = set_admin_state_(app, identifier, state);
    if (st == WF_OK) {
        publish_if_changed(wf_app_find(app, identifier), WF_SC_ADMINISTRATIVE_STATE_EVENT,
                           wf_state_change_of_admin(before),
                           wf_state_change_of_admin(wf_app_admin_state(app, identifier)));
    }
    return st;
}

wf_status wf_app_set_operational_state(wf_app *app, const char *identifier, wf_operational_state state)
{
    wf_operational_state before = wf_app_operational_state(app, identifier);
    wf_status st = set_operational_state_(app, identifier, state);
    if (st == WF_OK) {
        publish_if_changed(wf_app_find(app, identifier), WF_SC_OPERATIONAL_STATE_EVENT,
                           wf_state_change_of_operational(before),
                           wf_state_change_of_operational(wf_app_operational_state(app, identifier)));
    }
    return st;
}
/* ---- end WP-B hook ---------------------------------------------------------------- */

void wf_app_request_stop(wf_app *app)
{
    if (app == NULL) {
        return;
    }
    stop_flag_set(app, 1);
    if (atomic_load_explicit(&g_stop_event_ready, memory_order_acquire)) {
        wf_osal_event_signal(&g_stop_event);
    }
}

bool wf_app_stop_requested(const wf_app *app)
{
    /* A termination signal counts from the moment it arrives, not only once wf_app_wait
     * has seen it: start-up loops that poll this function (waiting for the links of a
     * process) must end on SIGINT / SIGTERM too. */
    return app != NULL && (stop_flag_get(app) != 0 || wf_osal_termination_requested());
}

wf_wait_reason wf_app_wait_reason(void)
{
    return (wf_wait_reason)atomic_load_explicit(&g_wait_reason, memory_order_relaxed);
}

#define WF_WAIT_SLICE_US 10000u /* how often termination signals are looked at */

wf_status wf_app_wait(wf_app *app, uint64_t duration_ms)
{
    if (app == NULL) {
        return WF_INVALID;
    }
    wf_app_runtime_init_();
    bool have_event = atomic_load_explicit(&g_stop_event_ready, memory_order_acquire);
    uint64_t start = wf_osal_now_us();
    uint64_t limit = (duration_ms > UINT64_MAX / 1000u) ? UINT64_MAX : duration_ms * 1000u;
    wf_wait_reason reason;
    for (;;) {
        wf_link_watch_tick_all(wf_osal_now_us());   /* FIX-RT R20 hook: peer liveness of remote links */
        if (stop_flag_get(app) != 0) {
            reason = WF_WAIT_STOP_REQUESTED;
            break;
        }
        if (wf_osal_termination_requested()) {
            stop_flag_set(app, 1);
            reason = WF_WAIT_SIGNAL;
            break;
        }
        uint64_t slice = WF_WAIT_SLICE_US;
        if (duration_ms != 0u) {
            uint64_t elapsed = wf_osal_now_us() - start;
            if (elapsed >= limit) {
                reason = WF_WAIT_DURATION;
                break;
            }
            if (limit - elapsed < slice) {
                slice = limit - elapsed;
            }
        }
        if (have_event) {
            (void)wf_osal_event_wait(&g_stop_event, slice);
        } else {
            wf_osal_sleep_us(slice);
        }
    }
    atomic_store_explicit(&g_wait_reason, (int)reason, memory_order_relaxed);
    return WF_OK;
}
