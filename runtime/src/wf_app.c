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

void wf_app_runtime_init_(void)
{
    if (!atomic_load_explicit(&g_stop_event_ready, memory_order_acquire)) {
        if (wf_osal_event_init(&g_stop_event) == WF_OK) {
            atomic_store_explicit(&g_stop_event_ready, true, memory_order_release);
        }
    }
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

static wf_status call_release(wf_component *c)
{
    wf_status st = (c->ops != NULL && c->ops->release_object != NULL) ? c->ops->release_object(c->self) : WF_OK;
    c->state = WF_STATE_RELEASED;
    return st;
}

wf_status wf_app_initialize(wf_app *app)
{
    if (!app_valid(app)) {
        return WF_INVALID;
    }
    for (uint32_t i = 0; i < app->count; i++) {
        if (app->components[i] == NULL) {
            return WF_INVALID;
        }
        if (app->components[i]->state != WF_STATE_NEW) {
            return WF_STATE;
        }
    }
    stop_flag_set(app, 0);
    for (uint32_t i = 0; i < app->count; i++) {
        wf_component *c = app->components[i];
        wf_status st = (c->ops != NULL && c->ops->initialize != NULL) ? c->ops->initialize(c->self) : WF_OK;
        if (st != WF_OK) {
            c->state = WF_STATE_FAILED;
            for (uint32_t j = i; j > 0u; j--) {
                (void)call_release(app->components[j - 1u]);
            }
            return st;
        }
        c->state = WF_STATE_INITIALIZED;
    }
    return WF_OK;
}

wf_status wf_app_start(wf_app *app)
{
    if (!app_valid(app)) {
        return WF_INVALID;
    }
    for (uint32_t i = 0; i < app->count; i++) {
        wf_lifecycle_state s = app->components[i]->state;
        if (s != WF_STATE_INITIALIZED && s != WF_STATE_STOPPED) {
            return WF_STATE;
        }
    }
    for (uint32_t i = 0; i < app->count; i++) {
        wf_component *c = app->components[i];
        wf_status st = (c->ops != NULL && c->ops->start != NULL) ? c->ops->start(c->self) : WF_OK;
        if (st != WF_OK) {
            c->state = WF_STATE_FAILED;
            for (uint32_t j = i; j > 0u; j--) {
                wf_component *p = app->components[j - 1u];
                wf_status ps = (p->ops != NULL && p->ops->stop != NULL) ? p->ops->stop(p->self) : WF_OK;
                p->state = (ps == WF_OK) ? WF_STATE_STOPPED : WF_STATE_FAILED;
            }
            return st;
        }
        c->state = WF_STATE_RUNNING;
    }
    return WF_OK;
}

wf_status wf_app_stop(wf_app *app)
{
    if (!app_valid(app)) {
        return WF_INVALID;
    }
    bool any = false;
    for (uint32_t i = 0; i < app->count; i++) {
        if (app->components[i]->state == WF_STATE_RUNNING) {
            any = true;
        }
    }
    if (!any) {
        return WF_STATE;
    }
    wf_status first = WF_OK;
    for (uint32_t i = app->count; i > 0u; i--) {
        wf_component *c = app->components[i - 1u];
        if (c->state != WF_STATE_RUNNING) {
            continue;
        }
        wf_status st = (c->ops != NULL && c->ops->stop != NULL) ? c->ops->stop(c->self) : WF_OK;
        c->state = (st == WF_OK) ? WF_STATE_STOPPED : WF_STATE_FAILED;
        if (st != WF_OK && first == WF_OK) {
            first = st;
        }
    }
    return first;
}

wf_status wf_app_release(wf_app *app)
{
    if (!app_valid(app)) {
        return WF_INVALID;
    }
    bool any = false;
    for (uint32_t i = 0; i < app->count; i++) {
        wf_lifecycle_state s = app->components[i]->state;
        if (s == WF_STATE_RUNNING) {
            return WF_STATE; /* stop first */
        }
        if (s == WF_STATE_INITIALIZED || s == WF_STATE_STOPPED || s == WF_STATE_FAILED) {
            any = true;
        }
    }
    if (!any) {
        return WF_STATE;
    }
    wf_status first = WF_OK;
    for (uint32_t i = app->count; i > 0u; i--) {
        wf_component *c = app->components[i - 1u];
        if (c->state != WF_STATE_INITIALIZED && c->state != WF_STATE_STOPPED && c->state != WF_STATE_FAILED) {
            continue;
        }
        wf_status st = call_release(c);
        if (st != WF_OK && first == WF_OK) {
            first = st;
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

wf_status wf_app_configure(wf_app *app, const char *identifier, const char *prop, const void *value, size_t bytes)
{
    wf_component *c = wf_app_find(app, identifier);
    uint32_t index = 0u;
    if (c == NULL || value == NULL || find_property(c, prop, &index) != WF_OK) {
        return WF_INVALID;
    }
    if (c->state != WF_STATE_INITIALIZED && c->state != WF_STATE_RUNNING && c->state != WF_STATE_STOPPED) {
        return WF_STATE;
    }
    const wf_property_desc *d = &c->properties[index];
    if (d->readonly || bytes != d->bytes) {
        return WF_INVALID;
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
    if (c->state == WF_STATE_NEW) {
        return WF_STATE;
    }
    if (cap < c->properties[index].bytes) {
        return WF_TOO_SMALL;
    }
    if (c->ops == NULL || c->ops->query == NULL) {
        return WF_UNAVAILABLE;
    }
    size_t got = 0u;
    wf_status st = c->ops->query(c->self, index, value, cap, &got);
    if (bytes != NULL) {
        *bytes = got;
    }
    return st;
}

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
    return app != NULL && stop_flag_get(app) != 0;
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
