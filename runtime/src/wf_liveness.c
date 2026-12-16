/* R20: peer liveness on links to other processes.
 *
 * Each watch asks its transport for the peer's heartbeat counter. The counter itself
 * carries no time (the two processes need not share a clock): this end notes, on its own
 * clock, when the counter last changed. A peer that is attached but whose counter has not
 * moved for timeout_us is PEER_LOST; so is, at once, one whose connection the transport saw
 * end without an orderly close (heartbeat() WF_IO, unix_socket). Detection, not security (see wf.h).
 *
 * Fields shared with readers on other threads go through atomic builtins; the list of
 * registered watches is guarded by a spin flag (registration happens at start-up and
 * shutdown only). No heap. */
#include "wf_internal.h"

static wf_link_watch *g_watches;
static uint32_t g_watch_lock;

static void list_lock(void)
{
    while (__atomic_exchange_n(&g_watch_lock, 1u, __ATOMIC_ACQUIRE) != 0u) {
        wf_osal_sleep_us(10u);
    }
}

static void list_unlock(void) { __atomic_store_n(&g_watch_lock, 0u, __ATOMIC_RELEASE); }

static inline void set_state(wf_link_watch *w, wf_peer_state st)
{
    __atomic_store_n(&w->state, (uint32_t)st, __ATOMIC_RELEASE);
}

static inline void bump(uint64_t *counter) { (void)__atomic_fetch_add(counter, 1u, __ATOMIC_RELAXED); }

wf_status wf_link_watch_init(wf_link_watch *w, const char *name, const wf_transport_v1 *transport,
                             void *transport_state, uint64_t timeout_us)
{
    if (w == NULL || transport == NULL || transport_state == NULL) {
        return WF_INVALID;
    }
    memset(w, 0, sizeof(*w));
    w->name = name;
    w->transport = transport;
    w->transport_state = transport_state;
    w->timeout_us = (timeout_us == 0u) ? (uint64_t)WF_PEER_TIMEOUT_MS_DEFAULT * 1000u : timeout_us;
    set_state(w, (transport->heartbeat == NULL) ? WF_PEER_UNSUPPORTED : WF_PEER_WAITING);
    return WF_OK;
}

wf_status wf_link_watch_register(wf_link_watch *w)
{
    if (w == NULL || w->transport == NULL) {
        return WF_INVALID;
    }
    list_lock();
    for (wf_link_watch *it = g_watches; it != NULL; it = it->next) {
        if (it == w) {
            list_unlock();
            return WF_OK;
        }
    }
    w->next = g_watches;
    g_watches = w;
    list_unlock();
    return WF_OK;
}

void wf_link_watch_unregister(wf_link_watch *w)
{
    list_lock();
    for (wf_link_watch **link = &g_watches; *link != NULL; link = &(*link)->next) {
        if (*link == w) {
            *link = w->next;
            w->next = NULL;
            break;
        }
    }
    list_unlock();
}

wf_peer_state wf_link_watch_tick(wf_link_watch *w, uint64_t now_us)
{
    if (w == NULL || w->transport == NULL) {
        return WF_PEER_UNSUPPORTED;
    }
    wf_peer_state st = (wf_peer_state)__atomic_load_n(&w->state, __ATOMIC_ACQUIRE);
    if (w->transport->heartbeat == NULL) {
        return WF_PEER_UNSUPPORTED;
    }
    uint64_t beat = 0u;
    wf_status rc = w->transport->heartbeat(w->transport_state, &beat);
    /* A beat that moved counts first, whatever else the transport reports: the peer may have
     * beaten and then hung up between two ticks. */
    const bool moved = (rc == WF_OK || rc == WF_IO || rc == WF_UNAVAILABLE || rc == WF_FULL) && beat != 0u &&
                       beat != w->last_beat;
    if (moved) {
        w->last_beat = beat;
        __atomic_store_n(&w->last_seen_us, now_us, __ATOMIC_RELAXED);
        bump(&w->beats_seen);
        if (st == WF_PEER_LOST) {
            bump(&w->peer_back);
        }
        if (st != WF_PEER_ALIVE) {
            set_state(w, WF_PEER_ALIVE);
            st = WF_PEER_ALIVE;
        }
    }
    if (rc == WF_IO) {
        /* the peer hung up (its process died): lost at once, without waiting for the timeout */
        if (st == WF_PEER_ALIVE) {
            bump(&w->peer_lost);
            set_state(w, WF_PEER_LOST);
            st = WF_PEER_LOST;
            wf_log("wf: link %s: peer lost: the connection ended without an orderly close (detection only, see the "
                   "trust model)",
                   (w->name != NULL) ? w->name : "?");
        }
        return st;
    }
    if (rc == WF_FULL) {
        /* this end has not read what the peer sent yet: no verdict, the timeout starts again */
        if (st == WF_PEER_ALIVE) {
            __atomic_store_n(&w->last_seen_us, now_us, __ATOMIC_RELAXED);
        }
        return st;
    }
    if (rc != WF_OK) {
        /* no peer attached: before the first attach, or after an orderly close */
        if (st == WF_PEER_ALIVE) {
            set_state(w, WF_PEER_CLOSED);
            st = WF_PEER_CLOSED;
        }
        return st;
    }
    if (moved) {
        return st;
    }
    if (st == WF_PEER_ALIVE && now_us - w->last_seen_us > w->timeout_us) {
        bump(&w->peer_lost);
        set_state(w, WF_PEER_LOST);
        st = WF_PEER_LOST;
        wf_log("wf: link %s: peer lost: no heartbeat for %lu ms (detection only, see the trust model)",
               (w->name != NULL) ? w->name : "?", (unsigned long)((now_us - w->last_seen_us) / 1000u));
    }
    return st;
}

void wf_link_watch_tick_all(uint64_t now_us)
{
    list_lock();
    for (wf_link_watch *it = g_watches; it != NULL; it = it->next) {
        (void)wf_link_watch_tick(it, now_us);
    }
    list_unlock();
}

void wf_link_watch_get_stats(const wf_link_watch *w, uint64_t now_us, wf_link_watch_stats *out)
{
    if (out == NULL) {
        return;
    }
    memset(out, 0, sizeof(*out));
    if (w == NULL) {
        return;
    }
    wf_link_watch *m = (wf_link_watch *)(uintptr_t)w; /* loaded, not modified */
    out->state = (wf_peer_state)__atomic_load_n(&m->state, __ATOMIC_ACQUIRE);
    out->peer_lost = __atomic_load_n(&m->peer_lost, __ATOMIC_RELAXED);
    out->peer_back = __atomic_load_n(&m->peer_back, __ATOMIC_RELAXED);
    out->beats_seen = __atomic_load_n(&m->beats_seen, __ATOMIC_RELAXED);
    out->timeout_us = m->timeout_us;
    uint64_t seen = __atomic_load_n(&m->last_seen_us, __ATOMIC_RELAXED);
    if (out->beats_seen != 0u && now_us >= seen) {
        out->last_seen_age_us = now_us - seen;
    }
}

const char *wf_peer_state_str(wf_peer_state state)
{
    switch (state) {
    case WF_PEER_UNSUPPORTED: return "unsupported";
    case WF_PEER_WAITING: return "waiting";
    case WF_PEER_ALIVE: return "alive";
    case WF_PEER_LOST: return "peer_lost";
    case WF_PEER_CLOSED: return "closed";
    default: return "?";
    }
}
