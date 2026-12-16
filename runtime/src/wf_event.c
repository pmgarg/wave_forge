/* WaveForge runtime: static event channels with the push model (SCA 4.1 section 3.1.2.2).
 *
 * WaveForge's own implementation of an in-process event capability:
 *   - a fixed table of named channels; IDM_Channel and ODM_Channel always exist (SCA3);
 *   - per channel a fixed table of push consumers (callback + context) and of push suppliers;
 *   - wf_event_push delivers one event synchronously to every connected consumer, in the
 *     thread of the caller, and keeps a copy in a small per-channel history ring.
 * No allocation: every table is static storage. A short lock guards the tables; consumer
 * callbacks run outside it (a consumer may push or disconnect from its callback). */
#include <stdio.h>
#include <string.h>

#include "wf_internal.h"

typedef struct {
    char id[WF_EVENT_ID_BYTES];
    wf_event_push_fn fn;
    void *context;
} ev_consumer;

typedef struct {
    char id[WF_EVENT_ID_BYTES];
    wf_event_disconnect_fn disconnect;
    void *context;
} ev_supplier;

typedef struct {
    char name[WF_EVENT_ID_BYTES];
    bool used;
    ev_consumer consumers[WF_EVENT_CONSUMER_MAX];
    uint32_t consumer_count;
    ev_supplier suppliers[WF_EVENT_SUPPLIER_MAX];
    uint32_t supplier_count;
    wf_std_event history[WF_EVENT_HISTORY];
    uint32_t history_next, history_count;
    uint64_t pushed, delivered;
} ev_channel;

static ev_channel g_channels[WF_EVENT_CHANNEL_MAX];
static uint32_t g_seq;
static bool g_defaults_ready;

/* ---- lock: lazily initialised OSAL lock -------------------------------------- */
static wf_osal_lock g_lock;
static _Atomic int g_lock_state; /* 0 none, 1 being initialised, 2 ready, 3 failed (spin lock fallback) */
static atomic_flag g_spin = ATOMIC_FLAG_INIT;

static void ev_lock(void)
{
    int s = atomic_load_explicit(&g_lock_state, memory_order_acquire);
    if (s == 0) {
        int expected = 0;
        if (atomic_compare_exchange_strong(&g_lock_state, &expected, 1)) {
            atomic_store_explicit(&g_lock_state, wf_osal_lock_init(&g_lock) == WF_OK ? 2 : 3,
                                  memory_order_release);
        }
    }
    while ((s = atomic_load_explicit(&g_lock_state, memory_order_acquire)) == 1) {
        /* another thread is initialising the lock: a few instructions */
    }
    if (s == 2) {
        wf_osal_lock_acquire(&g_lock);
    } else {
        while (atomic_flag_test_and_set_explicit(&g_spin, memory_order_acquire)) {
        }
    }
}

static void ev_unlock(void)
{
    if (atomic_load_explicit(&g_lock_state, memory_order_acquire) == 2) {
        wf_osal_lock_release(&g_lock);
    } else {
        atomic_flag_clear_explicit(&g_spin, memory_order_release);
    }
}

static void copy_id(char *dst, const char *src)
{
    size_t n = 0u;
    if (src != NULL) {
        while (n + 1u < WF_EVENT_ID_BYTES && src[n] != '\0') {
            dst[n] = src[n];
            n++;
        }
    }
    dst[n] = '\0';
}

static bool id_equal(const char *stored, const char *given)
{
    return given != NULL && strncmp(stored, given, WF_EVENT_ID_BYTES - 1u) == 0 &&
           strlen(given) < WF_EVENT_ID_BYTES;
}

/* Under the lock. */
static void ensure_defaults(void)
{
    if (g_defaults_ready) {
        return;
    }
    copy_id(g_channels[0].name, WF_EVENT_IDM_CHANNEL);
    g_channels[0].used = true;
    copy_id(g_channels[1].name, WF_EVENT_ODM_CHANNEL);
    g_channels[1].used = true;
    g_defaults_ready = true;
}

/* Under the lock. */
static ev_channel *find_channel(const char *name)
{
    ensure_defaults();
    if (name == NULL || name[0] == '\0') {
        return NULL;
    }
    for (uint32_t i = 0; i < WF_EVENT_CHANNEL_MAX; i++) {
        if (g_channels[i].used && id_equal(g_channels[i].name, name)) {
            return &g_channels[i];
        }
    }
    return NULL;
}

wf_status wf_event_channel_create(const char *name)
{
    if (name == NULL || name[0] == '\0' || strlen(name) >= WF_EVENT_ID_BYTES) {
        return WF_INVALID;
    }
    wf_status st = WF_EXHAUSTED;
    ev_lock();
    if (find_channel(name) != NULL) {
        st = WF_OK;
    } else {
        for (uint32_t i = 0; i < WF_EVENT_CHANNEL_MAX; i++) {
            if (!g_channels[i].used) {
                memset(&g_channels[i], 0, sizeof(g_channels[i]));
                copy_id(g_channels[i].name, name);
                g_channels[i].used = true;
                st = WF_OK;
                break;
            }
        }
    }
    ev_unlock();
    return st;
}

bool wf_event_channel_exists(const char *name)
{
    ev_lock();
    bool found = find_channel(name) != NULL;
    ev_unlock();
    return found;
}

wf_status wf_event_connect_consumer(const char *channel, const char *consumer_id, wf_event_push_fn fn,
                                    void *context)
{
    if (consumer_id == NULL || consumer_id[0] == '\0' || strlen(consumer_id) >= WF_EVENT_ID_BYTES) {
        return WF_INVALID;
    }
    if (fn == NULL) {
        return WF_UNAVAILABLE; /* nil consumer reference */
    }
    wf_status st = WF_OK;
    ev_lock();
    ev_channel *ch = find_channel(channel);
    if (ch == NULL) {
        st = WF_INVALID;
    } else {
        for (uint32_t i = 0; i < ch->consumer_count; i++) {
            if (id_equal(ch->consumers[i].id, consumer_id)) {
                st = WF_STATE; /* already connected under this id */
                break;
            }
        }
        if (st == WF_OK) {
            if (ch->consumer_count == WF_EVENT_CONSUMER_MAX) {
                st = WF_EXHAUSTED;
            } else {
                ev_consumer *c = &ch->consumers[ch->consumer_count++];
                copy_id(c->id, consumer_id);
                c->fn = fn;
                c->context = context;
            }
        }
    }
    ev_unlock();
    return st;
}

wf_status wf_event_disconnect_consumer(const char *channel, const char *consumer_id)
{
    wf_status st = WF_STATE;
    ev_lock();
    ev_channel *ch = find_channel(channel);
    if (ch == NULL) {
        st = WF_INVALID;
    } else {
        for (uint32_t i = 0; i < ch->consumer_count; i++) {
            if (id_equal(ch->consumers[i].id, consumer_id)) {
                for (uint32_t j = i; j + 1u < ch->consumer_count; j++) {
                    ch->consumers[j] = ch->consumers[j + 1u];
                }
                ch->consumer_count--;
                memset(&ch->consumers[ch->consumer_count], 0, sizeof(ev_consumer));
                st = WF_OK;
                break;
            }
        }
    }
    ev_unlock();
    return st;
}

bool wf_event_consumer_connected(const char *channel, const char *consumer_id)
{
    bool found = false;
    ev_lock();
    ev_channel *ch = find_channel(channel);
    for (uint32_t i = 0; ch != NULL && i < ch->consumer_count; i++) {
        if (id_equal(ch->consumers[i].id, consumer_id)) {
            found = true;
            break;
        }
    }
    ev_unlock();
    return found;
}

wf_status wf_event_connect_supplier(const char *channel, const char *supplier_id, wf_event_disconnect_fn disconnect,
                                    void *context)
{
    if (supplier_id == NULL || supplier_id[0] == '\0' || strlen(supplier_id) >= WF_EVENT_ID_BYTES) {
        return WF_INVALID;
    }
    wf_status st = WF_OK;
    ev_lock();
    ev_channel *ch = find_channel(channel);
    if (ch == NULL) {
        st = WF_INVALID;
    } else {
        for (uint32_t i = 0; i < ch->supplier_count; i++) {
            if (id_equal(ch->suppliers[i].id, supplier_id)) {
                st = WF_STATE;
                break;
            }
        }
        if (st == WF_OK) {
            if (ch->supplier_count == WF_EVENT_SUPPLIER_MAX) {
                st = WF_EXHAUSTED;
            } else {
                ev_supplier *s = &ch->suppliers[ch->supplier_count++];
                copy_id(s->id, supplier_id);
                s->disconnect = disconnect;
                s->context = context;
            }
        }
    }
    ev_unlock();
    return st;
}

wf_status wf_event_disconnect_supplier(const char *channel, const char *supplier_id)
{
    wf_status st = WF_STATE;
    wf_event_disconnect_fn fn = NULL;
    void *context = NULL;
    ev_lock();
    ev_channel *ch = find_channel(channel);
    if (ch == NULL) {
        st = WF_INVALID;
    } else {
        for (uint32_t i = 0; i < ch->supplier_count; i++) {
            if (id_equal(ch->suppliers[i].id, supplier_id)) {
                fn = ch->suppliers[i].disconnect;
                context = ch->suppliers[i].context;
                for (uint32_t j = i; j + 1u < ch->supplier_count; j++) {
                    ch->suppliers[j] = ch->suppliers[j + 1u];
                }
                ch->supplier_count--;
                memset(&ch->suppliers[ch->supplier_count], 0, sizeof(ev_supplier));
                st = WF_OK;
                break;
            }
        }
    }
    ev_unlock();
    if (fn != NULL) {
        fn(context); /* CosEventComm: the channel tells the supplier it was disconnected */
    }
    return st;
}

wf_status wf_event_push(const char *channel, const wf_std_event *event)
{
    if (event == NULL) {
        return WF_INVALID;
    }
    ev_consumer snapshot[WF_EVENT_CONSUMER_MAX];
    uint32_t count = 0u;
    wf_std_event copy = *event;
    ev_lock();
    ev_channel *ch = find_channel(channel);
    if (ch == NULL) {
        ev_unlock();
        return WF_INVALID;
    }
    copy.seq = ++g_seq;
    if (copy.time_us == 0u) {
        copy.time_us = wf_now_us();
    }
    ch->history[ch->history_next] = copy;
    ch->history_next = (ch->history_next + 1u) % WF_EVENT_HISTORY;
    if (ch->history_count < WF_EVENT_HISTORY) {
        ch->history_count++;
    }
    ch->pushed++;
    count = ch->consumer_count;
    memcpy(snapshot, ch->consumers, (size_t)count * sizeof(ev_consumer));
    ev_unlock();
    /* SCA425: a nil consumer is not an error for the producer; there is none here (fn is
     * checked at connect), and an empty channel simply delivers to nobody. */
    for (uint32_t i = 0; i < count; i++) {
        snapshot[i].fn(snapshot[i].context, channel, &copy);
    }
    if (count > 0u) {
        ev_lock();
        ch->delivered += count;
        ev_unlock();
    }
    return WF_OK;
}

wf_status wf_event_publish_state(const char *producer_id, const char *source_id, wf_state_category category,
                                 wf_state_change from, wf_state_change to)
{
    if ((uint32_t)category > (uint32_t)WF_SC_USAGE_STATE_EVENT || (uint32_t)from > (uint32_t)WF_SC_BUSY ||
        (uint32_t)to > (uint32_t)WF_SC_BUSY) {
        return WF_INVALID;
    }
    wf_std_event ev;
    memset(&ev, 0, sizeof(ev));
    ev.kind = WF_EVENT_STATE_CHANGE;
    copy_id(ev.producer_id, producer_id);
    copy_id(ev.source_id, source_id != NULL ? source_id : producer_id);
    ev.state_category = category;
    ev.state_from = from;
    ev.state_to = to;
    return wf_event_push(WF_EVENT_IDM_CHANNEL, &ev);
}

wf_status wf_event_publish_component_change(const char *producer_id, wf_component_change change,
                                            const char *component_id, const char *component_profile,
                                            uint32_t component_type, const void *component_object)
{
    if ((uint32_t)change > (uint32_t)WF_CC_REMOVED) {
        return WF_INVALID;
    }
    wf_std_event ev;
    memset(&ev, 0, sizeof(ev));
    ev.kind = WF_EVENT_COMPONENT_CHANGE;
    copy_id(ev.producer_id, producer_id);
    copy_id(ev.source_id, component_id);
    ev.component_change = change;
    copy_id(ev.component_id, component_id);
    copy_id(ev.component_profile, component_profile);
    ev.component_type = component_type;
    ev.component_object = component_object;
    return wf_event_push(WF_EVENT_ODM_CHANNEL, &ev);
}

wf_status wf_event_channel_get_stats(const char *channel, wf_event_channel_stats *out)
{
    if (out == NULL) {
        return WF_INVALID;
    }
    memset(out, 0, sizeof(*out));
    ev_lock();
    ev_channel *ch = find_channel(channel);
    if (ch != NULL) {
        out->pushed = ch->pushed;
        out->delivered = ch->delivered;
        out->consumers = ch->consumer_count;
        out->suppliers = ch->supplier_count;
        out->history = ch->history_count;
    }
    ev_unlock();
    return ch != NULL ? WF_OK : WF_INVALID;
}

wf_status wf_event_channel_last(const char *channel, uint32_t back, wf_std_event *out)
{
    if (out == NULL) {
        return WF_INVALID;
    }
    wf_status st = WF_OK;
    ev_lock();
    ev_channel *ch = find_channel(channel);
    if (ch == NULL) {
        st = WF_INVALID;
    } else if (back >= ch->history_count) {
        st = WF_EMPTY;
    } else {
        uint32_t idx = (ch->history_next + WF_EVENT_HISTORY - 1u - back) % WF_EVENT_HISTORY;
        *out = ch->history[idx];
    }
    ev_unlock();
    return st;
}

void wf_event_reset(void)
{
    ev_lock();
    memset(g_channels, 0, sizeof(g_channels));
    g_defaults_ready = false;
    ensure_defaults();
    ev_unlock();
}

const char *wf_state_category_str(wf_state_category category)
{
    switch (category) {
    case WF_SC_ADMINISTRATIVE_STATE_EVENT: return "ADMINISTRATIVE_STATE_EVENT";
    case WF_SC_OPERATIONAL_STATE_EVENT: return "OPERATIONAL_STATE_EVENT";
    case WF_SC_USAGE_STATE_EVENT: return "USAGE_STATE_EVENT";
    }
    return "?";
}

const char *wf_state_change_str(wf_state_change state)
{
    switch (state) {
    case WF_SC_LOCKED: return "LOCKED";
    case WF_SC_UNLOCKED: return "UNLOCKED";
    case WF_SC_SHUTTING_DOWN: return "SHUTTING_DOWN";
    case WF_SC_ENABLED: return "ENABLED";
    case WF_SC_DISABLED: return "DISABLED";
    case WF_SC_IDLE: return "IDLE";
    case WF_SC_ACTIVE: return "ACTIVE";
    case WF_SC_BUSY: return "BUSY";
    }
    return "?";
}

wf_state_change wf_state_change_of_admin(wf_admin_state state)
{
    switch (state) {
    case WF_ADMIN_LOCKED: return WF_SC_LOCKED;
    case WF_ADMIN_SHUTTING_DOWN: return WF_SC_SHUTTING_DOWN;
    case WF_ADMIN_UNLOCKED: break;
    }
    return WF_SC_UNLOCKED;
}

wf_state_change wf_state_change_of_operational(wf_operational_state state)
{
    return state == WF_OPER_DISABLED ? WF_SC_DISABLED : WF_SC_ENABLED;
}

wf_state_change wf_state_change_of_usage(wf_usage_state state)
{
    switch (state) {
    case WF_USAGE_ACTIVE: return WF_SC_ACTIVE;
    case WF_USAGE_BUSY: return WF_SC_BUSY;
    case WF_USAGE_IDLE: break;
    }
    return WF_SC_IDLE;
}
