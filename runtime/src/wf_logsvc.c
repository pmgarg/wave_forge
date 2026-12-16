/* WaveForge runtime: a lightweight log service in a static bounded ring (SCA 4.1 3.1.2.1).
 *
 * WaveForge's own implementation, shaped after the operations of the OMG Lightweight Log
 * Service: a log producer writes records, a log consumer retrieves them by id, level or
 * producer, and the administrative operations set the size, the full action and the
 * administrative state, or clear the log. Records live in one static ring of
 * WF_LOGSVC_CAPACITY entries; nothing is allocated.
 *
 * PRODUCER_LOG_LEVEL (SCA420, SCA421): each producer id may have a set of enabled levels.
 * A record whose level is not enabled for its producer is not stored (WF_DROPPED). A producer
 * without an entry has the default set: every level up to STATISTIC_REPORT, no debug levels. */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "wf_internal.h"

#define LEVEL_BIT(level) (1u << (level))
#define LEVELS_VALID_MASK (((1u << (WF_LOG_PROGRAMMER_DEBUG16 + 1u)) - 1u) & ~1u)
#define LEVELS_DEFAULT_MASK (((1u << (WF_LOG_STATISTIC_REPORT + 1u)) - 1u) & ~1u)

typedef struct {
    char id[WF_LOGSVC_PRODUCER_BYTES];
    uint32_t mask;
} producer_levels;

static wf_log_record g_ring[WF_LOGSVC_CAPACITY];
static uint32_t g_head;          /* index of the oldest record */
static uint32_t g_count;
static uint32_t g_max = WF_LOGSVC_CAPACITY;
static uint64_t g_next_id = 1u;
static wf_logsvc_full_action g_full_action = WF_LOGSVC_WRAP;
static bool g_locked;            /* administrative state LOCKED: writes are refused */
static wf_logsvc_stats g_stats;
static producer_levels g_producers[WF_LOGSVC_PRODUCERS_MAX];
static uint32_t g_producer_count;
static _Atomic uint32_t g_console_level = WF_LOG_STATISTIC_REPORT;

/* ---- lock: lazily initialised OSAL lock -------------------------------------- */
static wf_osal_lock g_lock;
static _Atomic int g_lock_state; /* 0 none, 1 being initialised, 2 ready, 3 failed (spin lock fallback) */
static atomic_flag g_spin = ATOMIC_FLAG_INIT;

static void ls_lock(void)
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
    }
    if (s == 2) {
        wf_osal_lock_acquire(&g_lock);
    } else {
        while (atomic_flag_test_and_set_explicit(&g_spin, memory_order_acquire)) {
        }
    }
}

static void ls_unlock(void)
{
    if (atomic_load_explicit(&g_lock_state, memory_order_acquire) == 2) {
        wf_osal_lock_release(&g_lock);
    } else {
        atomic_flag_clear_explicit(&g_spin, memory_order_release);
    }
}

static void copy_text(char *dst, size_t cap, const char *src)
{
    size_t n = 0u;
    if (src != NULL) {
        while (n + 1u < cap && src[n] != '\0') {
            dst[n] = src[n];
            n++;
        }
    }
    dst[n] = '\0';
}

static bool level_valid(uint32_t level)
{
    return level >= WF_LOG_SECURITY_ALARM && level <= WF_LOG_PROGRAMMER_DEBUG16;
}

/* Under the lock. */
static producer_levels *find_producer(const char *producer_id)
{
    if (producer_id == NULL) {
        return NULL;
    }
    for (uint32_t i = 0; i < g_producer_count; i++) {
        if (strncmp(g_producers[i].id, producer_id, WF_LOGSVC_PRODUCER_BYTES - 1u) == 0 &&
            strlen(producer_id) < WF_LOGSVC_PRODUCER_BYTES) {
            return &g_producers[i];
        }
    }
    return NULL;
}

/* Under the lock. */
static uint32_t mask_of(const char *producer_id)
{
    const producer_levels *p = find_producer(producer_id);
    return p != NULL ? p->mask : LEVELS_DEFAULT_MASK;
}

/* ---- PRODUCER_LOG_LEVEL ----------------------------------------------------- */
wf_status wf_logsvc_set_producer_levels(const char *producer_id, const uint16_t *levels, uint32_t count)
{
    if (producer_id == NULL || producer_id[0] == '\0' || strlen(producer_id) >= WF_LOGSVC_PRODUCER_BYTES ||
        (count > 0u && levels == NULL)) {
        return WF_INVALID;
    }
    uint32_t mask = 0u;
    for (uint32_t i = 0; i < count; i++) {
        if (!level_valid(levels[i])) {
            return WF_INVALID;
        }
        mask |= LEVEL_BIT(levels[i]);
    }
    wf_status st = WF_OK;
    ls_lock();
    producer_levels *p = find_producer(producer_id);
    if (p == NULL) {
        if (g_producer_count == WF_LOGSVC_PRODUCERS_MAX) {
            st = WF_EXHAUSTED;
        } else {
            p = &g_producers[g_producer_count++];
            copy_text(p->id, sizeof(p->id), producer_id);
        }
    }
    if (p != NULL) {
        p->mask = mask;
    }
    ls_unlock();
    return st;
}

wf_status wf_logsvc_set_producer_threshold(const char *producer_id, uint16_t max_level)
{
    if (!level_valid(max_level)) {
        return WF_INVALID;
    }
    uint16_t levels[WF_LOG_PROGRAMMER_DEBUG16];
    uint32_t n = 0u;
    for (uint16_t l = WF_LOG_SECURITY_ALARM; l <= max_level; l++) {
        levels[n++] = l;
    }
    return wf_logsvc_set_producer_levels(producer_id, levels, n);
}

uint32_t wf_logsvc_get_producer_levels(const char *producer_id, uint16_t *levels, uint32_t cap)
{
    ls_lock();
    uint32_t mask = mask_of(producer_id);
    ls_unlock();
    uint32_t n = 0u;
    for (uint16_t l = WF_LOG_SECURITY_ALARM; l <= WF_LOG_PROGRAMMER_DEBUG16; l++) {
        if ((mask & LEVEL_BIT(l)) != 0u) {
            if (levels != NULL && n < cap) {
                levels[n] = l;
            }
            n++;
        }
    }
    return n;
}

bool wf_logsvc_level_enabled(const char *producer_id, uint16_t level)
{
    if (!level_valid(level)) {
        return false;
    }
    ls_lock();
    bool on = (mask_of(producer_id) & LEVEL_BIT(level)) != 0u;
    ls_unlock();
    return on;
}

/* ---- LogProducer ---------------------------------------------------------------- */
wf_status wf_logsvc_write(const char *producer_id, const char *producer_name, uint16_t level, const char *data)
{
    if (!level_valid(level)) {
        return WF_INVALID;
    }
    wf_status st = WF_OK;
    ls_lock();
    if ((mask_of(producer_id) & LEVEL_BIT(level)) == 0u) {
        g_stats.filtered++;
        st = WF_DROPPED;
    } else if (g_locked) {
        g_stats.refused++;
        st = WF_STATE;
    } else if (g_count >= g_max && g_full_action == WF_LOGSVC_HALT) {
        g_stats.refused++;
        st = WF_FULL;
    } else {
        if (g_count >= g_max) {
            g_head = (g_head + 1u) % WF_LOGSVC_CAPACITY; /* WRAP: the oldest record goes */
            g_count--;
            g_stats.overwritten++;
        }
        wf_log_record *r = &g_ring[(g_head + g_count) % WF_LOGSVC_CAPACITY];
        r->id = g_next_id++;
        r->time_us = wf_now_us();
        r->level = level;
        copy_text(r->producer_id, sizeof(r->producer_id), producer_id);
        copy_text(r->producer_name, sizeof(r->producer_name), producer_name != NULL ? producer_name : producer_id);
        copy_text(r->data, sizeof(r->data), data);
        g_count++;
        g_stats.written++;
    }
    ls_unlock();
    return st;
}

wf_status wf_logsvc_writef(const char *producer_id, uint16_t level, const char *fmt, ...)
{
    char text[WF_LOGSVC_DATA_BYTES];
    text[0] = '\0';
    if (fmt != NULL) {
        va_list ap;
        va_start(ap, fmt);
        (void)vsnprintf(text, sizeof(text), fmt, ap);
        va_end(ap);
    }
    return wf_logsvc_write(producer_id, producer_id, level, text);
}

void wf_log_set_level(uint16_t max_level)
{
    atomic_store_explicit(&g_console_level, (uint32_t)max_level, memory_order_relaxed);
}

uint16_t wf_log_get_level(void)
{
    return (uint16_t)atomic_load_explicit(&g_console_level, memory_order_relaxed);
}

wf_status wf_logl(uint16_t level, const char *producer_id, const char *fmt, ...)
{
    if (!level_valid(level) || fmt == NULL) {
        return WF_INVALID;
    }
    char text[WF_LOGSVC_DATA_BYTES];
    va_list ap;
    va_start(ap, fmt);
    (void)vsnprintf(text, sizeof(text), fmt, ap);
    va_end(ap);
    wf_status st = wf_logsvc_write(producer_id, producer_id, level, text);
    if (st != WF_DROPPED && level <= atomic_load_explicit(&g_console_level, memory_order_relaxed)) {
        /* FIX-RT n5: a time stamp from wf_now_us (seconds.microseconds). On the host (POSIX and the
         * FreeRTOS simulator) it is CLOCK_MONOTONIC, the same in every process, so the lines of
         * several processes of one run can be merged in time order. */
        uint64_t now = wf_now_us();
        wf_log("[%lu.%06lu] [%s] %s: %s", (unsigned long)(now / 1000000u), (unsigned long)(now % 1000000u),
               wf_log_level_str(level), producer_id != NULL ? producer_id : "-", text);
    }
    return st;
}

/* ---- LogConsumer ---------------------------------------------------------------- */
typedef bool (*record_filter)(const wf_log_record *r, const void *arg);

static uint32_t retrieve(uint64_t *current_id, uint32_t how_many, wf_log_record *out, record_filter keep,
                         const void *arg)
{
    if (out == NULL || how_many == 0u) {
        return 0u;
    }
    uint64_t from = current_id != NULL ? *current_id : 0u;
    uint32_t n = 0u;
    uint64_t next = from;
    ls_lock();
    for (uint32_t i = 0; i < g_count && n < how_many; i++) {
        const wf_log_record *r = &g_ring[(g_head + i) % WF_LOGSVC_CAPACITY];
        if (r->id < from) {
            continue;
        }
        next = r->id + 1u;
        if (keep == NULL || keep(r, arg)) {
            out[n++] = *r;
        }
    }
    ls_unlock();
    if (current_id != NULL) {
        *current_id = next;
    }
    return n;
}

uint32_t wf_logsvc_retrieve_by_id(uint64_t *current_id, uint32_t how_many, wf_log_record *out)
{
    return retrieve(current_id, how_many, out, NULL, NULL);
}

typedef struct {
    const uint16_t *levels;
    uint32_t count;
} level_set;

static bool keep_level(const wf_log_record *r, const void *arg)
{
    const level_set *set = (const level_set *)arg;
    for (uint32_t i = 0; i < set->count; i++) {
        if (set->levels[i] == r->level) {
            return true;
        }
    }
    return false;
}

uint32_t wf_logsvc_retrieve_by_level(uint64_t *current_id, uint32_t how_many, const uint16_t *levels,
                                     uint32_t level_count, wf_log_record *out)
{
    if (levels == NULL || level_count == 0u) {
        return 0u;
    }
    level_set set = { levels, level_count };
    return retrieve(current_id, how_many, out, keep_level, &set);
}

static bool keep_producer(const wf_log_record *r, const void *arg)
{
    return strncmp(r->producer_id, (const char *)arg, WF_LOGSVC_PRODUCER_BYTES - 1u) == 0;
}

uint32_t wf_logsvc_retrieve_by_producer_id(uint64_t *current_id, uint32_t how_many, const char *producer_id,
                                           wf_log_record *out)
{
    if (producer_id == NULL) {
        return 0u;
    }
    return retrieve(current_id, how_many, out, keep_producer, producer_id);
}

uint32_t wf_logsvc_count_level(uint16_t level)
{
    uint32_t n = 0u;
    ls_lock();
    for (uint32_t i = 0; i < g_count; i++) {
        if (g_ring[(g_head + i) % WF_LOGSVC_CAPACITY].level == level) {
            n++;
        }
    }
    ls_unlock();
    return n;
}

/* ---- LogStatus / LogAdministrator ------------------------------------------------- */
uint32_t wf_logsvc_num_records(void)
{
    ls_lock();
    uint32_t n = g_count;
    ls_unlock();
    return n;
}

uint32_t wf_logsvc_max_size(void)
{
    ls_lock();
    uint32_t n = g_max;
    ls_unlock();
    return n;
}

wf_status wf_logsvc_set_max_size(uint32_t records)
{
    if (records == 0u || records > WF_LOGSVC_CAPACITY) {
        return WF_INVALID;
    }
    ls_lock();
    while (g_count > records) { /* the oldest records go */
        g_head = (g_head + 1u) % WF_LOGSVC_CAPACITY;
        g_count--;
        g_stats.overwritten++;
    }
    g_max = records;
    ls_unlock();
    return WF_OK;
}

void wf_logsvc_set_full_action(wf_logsvc_full_action action)
{
    ls_lock();
    g_full_action = action == WF_LOGSVC_HALT ? WF_LOGSVC_HALT : WF_LOGSVC_WRAP;
    ls_unlock();
}

wf_logsvc_full_action wf_logsvc_get_full_action(void)
{
    ls_lock();
    wf_logsvc_full_action a = g_full_action;
    ls_unlock();
    return a;
}

void wf_logsvc_set_administrative_state(wf_admin_state state)
{
    ls_lock();
    g_locked = state != WF_ADMIN_UNLOCKED;
    ls_unlock();
}

wf_admin_state wf_logsvc_get_administrative_state(void)
{
    ls_lock();
    wf_admin_state s = g_locked ? WF_ADMIN_LOCKED : WF_ADMIN_UNLOCKED;
    ls_unlock();
    return s;
}

bool wf_logsvc_full(void)
{
    ls_lock();
    bool full = g_count >= g_max;
    ls_unlock();
    return full;
}

void wf_logsvc_clear(void)
{
    ls_lock();
    g_head = 0u;
    g_count = 0u;
    ls_unlock();
}

void wf_logsvc_get_stats(wf_logsvc_stats *out)
{
    if (out == NULL) {
        return;
    }
    ls_lock();
    *out = g_stats;
    ls_unlock();
}

void wf_logsvc_reset(void)
{
    ls_lock();
    g_head = 0u;
    g_count = 0u;
    g_max = WF_LOGSVC_CAPACITY;
    g_full_action = WF_LOGSVC_WRAP;
    g_locked = false;
    memset(&g_stats, 0, sizeof(g_stats));
    memset(g_producers, 0, sizeof(g_producers));
    g_producer_count = 0u;
    ls_unlock();
}

const char *wf_log_level_str(uint16_t level)
{
    static const char *const names[] = {
        "?", "SECURITY_ALARM", "FAILURE_ALARM", "DEGRADED_ALARM", "EXCEPTION_ERROR", "FLOW_CONTROL_ERROR",
        "RANGE_ERROR", "USAGE_ERROR", "ADMINISTRATIVE_EVENT", "STATISTIC_REPORT",
    };
    if (level < sizeof(names) / sizeof(names[0])) {
        return names[level];
    }
    if (level <= WF_LOG_PROGRAMMER_DEBUG16) {
        return "PROGRAMMER_DEBUG";
    }
    return "?";
}
