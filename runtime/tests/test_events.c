/* WP-B: static event channels (IDM_Channel, ODM_Channel, push model), the state-change hook
 * of the application manager, and the lightweight log service with PRODUCER_LOG_LEVEL. */
#include "wf_test.h"

/* ---- a consumer that records what it receives -------------------------------- */
typedef struct {
    uint32_t count;
    wf_std_event last;
    char channel[WF_EVENT_ID_BYTES];
} sink;

static void on_push(void *context, const char *channel, const wf_std_event *event)
{
    sink *s = context;
    s->count++;
    s->last = *event;
    strncpy(s->channel, channel, sizeof(s->channel) - 1u);
}

static uint32_t g_disconnected;
static void on_supplier_disconnect(void *context)
{
    (void)context;
    g_disconnected++;
}

static void test_standard_channels(void)
{
    wf_event_reset();
    CHECK(wf_event_channel_exists(WF_EVENT_IDM_CHANNEL));
    CHECK(wf_event_channel_exists(WF_EVENT_ODM_CHANNEL));
    CHECK(!wf_event_channel_exists("NoSuch_Channel"));
    sink s;
    memset(&s, 0, sizeof(s));
    /* registerWithEventChannel semantics: SCA136-SCA139 */
    CHECK_ST(wf_event_connect_consumer("IDM_Channel", "ui", on_push, &s), WF_OK);
    CHECK_ST(wf_event_connect_consumer("IDM_Channel", "ui", on_push, &s), WF_STATE);       /* AlreadyConnected */
    CHECK_ST(wf_event_connect_consumer("Bad_Channel", "ui", on_push, &s), WF_INVALID);     /* InvalidEventChannelName */
    CHECK_ST(wf_event_connect_consumer("IDM_Channel", "nil", NULL, NULL), WF_UNAVAILABLE); /* InvalidObjectReference */
    CHECK(wf_event_consumer_connected("IDM_Channel", "ui"));
    CHECK_ST(wf_event_publish_state("radio", NULL, WF_SC_ADMINISTRATIVE_STATE_EVENT, WF_SC_UNLOCKED, WF_SC_LOCKED),
             WF_OK);
    CHECK_EQ(s.count, 1);
    CHECK_EQ(s.last.kind, WF_EVENT_STATE_CHANGE);
    CHECK(strcmp(s.last.producer_id, "radio") == 0);
    CHECK(strcmp(s.last.source_id, "radio") == 0);
    CHECK_EQ(s.last.state_from, WF_SC_UNLOCKED);
    CHECK_EQ(s.last.state_to, WF_SC_LOCKED);
    CHECK(strcmp(s.channel, "IDM_Channel") == 0);
    /* a component change goes to ODM_Channel, not to this consumer */
    CHECK_ST(wf_event_publish_component_change("factory", WF_CC_ADDED, "app_1", "app.sad.xml", 9u, NULL), WF_OK);
    CHECK_EQ(s.count, 1);
    wf_std_event last;
    CHECK_ST(wf_event_channel_last("ODM_Channel", 0u, &last), WF_OK);
    CHECK_EQ(last.kind, WF_EVENT_COMPONENT_CHANGE);
    CHECK_EQ(last.component_change, WF_CC_ADDED);
    CHECK(strcmp(last.component_id, "app_1") == 0);
    CHECK_ST(wf_event_channel_last("ODM_Channel", 1u, &last), WF_EMPTY);
    /* unregisterFromEventChannel: SCA140-SCA142 */
    CHECK_ST(wf_event_disconnect_consumer("Bad_Channel", "ui"), WF_INVALID);
    CHECK_ST(wf_event_disconnect_consumer("IDM_Channel", "ui"), WF_OK);
    CHECK_ST(wf_event_disconnect_consumer("IDM_Channel", "ui"), WF_STATE);                   /* NotConnected */
    CHECK_ST(wf_event_publish_state("radio", NULL, WF_SC_ADMINISTRATIVE_STATE_EVENT, WF_SC_LOCKED, WF_SC_UNLOCKED),
             WF_OK); /* SCA425: nobody listening is not an error */
    CHECK_EQ(s.count, 1);
    wf_event_channel_stats st;
    CHECK_ST(wf_event_channel_get_stats("IDM_Channel", &st), WF_OK);
    CHECK_EQ(st.pushed, 2);
    CHECK_EQ(st.delivered, 1);
    CHECK_EQ(st.consumers, 0);
    CHECK_ST(wf_event_publish_state("x", NULL, (wf_state_category)7, WF_SC_LOCKED, WF_SC_UNLOCKED), WF_INVALID);
}

static void test_suppliers_and_capacity(void)
{
    wf_event_reset();
    g_disconnected = 0u;
    CHECK_ST(wf_event_connect_supplier("ODM_Channel", "dm", on_supplier_disconnect, NULL), WF_OK);
    CHECK_ST(wf_event_connect_supplier("ODM_Channel", "dm", on_supplier_disconnect, NULL), WF_STATE);
    CHECK_ST(wf_event_disconnect_supplier("ODM_Channel", "dm"), WF_OK);
    CHECK_EQ(g_disconnected, 1);
    CHECK_ST(wf_event_disconnect_supplier("ODM_Channel", "dm"), WF_STATE);
    /* user channels up to the fixed capacity */
    char name[16];
    uint32_t made = 0u;
    for (uint32_t i = 0; i < WF_EVENT_CHANNEL_MAX + 2u; i++) {
        name[0] = 'c';
        name[1] = (char)('a' + i);
        name[2] = '\0';
        if (wf_event_channel_create(name) == WF_OK) {
            made++;
        }
    }
    CHECK_EQ(made, WF_EVENT_CHANNEL_MAX - 2u);
    CHECK_ST(wf_event_channel_create("IDM_Channel"), WF_OK); /* exists */
    CHECK_ST(wf_event_channel_create("one_more"), WF_EXHAUSTED);
    sink s;
    memset(&s, 0, sizeof(s));
    char id[8];
    uint32_t connected = 0u;
    for (uint32_t i = 0; i < WF_EVENT_CONSUMER_MAX + 1u; i++) {
        id[0] = 'k';
        id[1] = (char)('a' + i);
        id[2] = '\0';
        if (wf_event_connect_consumer("ca", id, on_push, &s) == WF_OK) {
            connected++;
        }
    }
    CHECK_EQ(connected, WF_EVENT_CONSUMER_MAX);
    wf_std_event ev;
    memset(&ev, 0, sizeof(ev));
    ev.kind = WF_EVENT_USER;
    ev.user_code = 42u;
    CHECK_ST(wf_event_push("ca", &ev), WF_OK);
    CHECK_EQ(s.count, WF_EVENT_CONSUMER_MAX);
    CHECK_EQ(s.last.user_code, 42);
    CHECK_ST(wf_event_push("nope", &ev), WF_INVALID);
    wf_event_reset();
    CHECK(!wf_event_channel_exists("ca"));
}

/* ---- the application manager publishes state changes --------------------------- */
static uint64_t g_capacity = 10u;
static wf_status op_ok(void *self) { (void)self; return WF_OK; }
static wf_status op_configure(void *self, uint32_t i, const void *v, size_t n) { (void)self; (void)i; (void)v; (void)n; return WF_OK; }
static wf_status op_query(void *self, uint32_t index, void *value, size_t cap, size_t *bytes)
{
    (void)self;
    if (index != 0u || cap < sizeof(g_capacity)) {
        return WF_INVALID;
    }
    memcpy(value, &g_capacity, sizeof(g_capacity));
    *bytes = sizeof(g_capacity);
    return WF_OK;
}
static const wf_component_ops k_ops = { op_ok, op_configure, op_query, op_ok, op_ok, op_ok, NULL };
static const wf_property_desc k_props[] = {
    { .id = "channels", .type = WF_T_U64, .readonly = true, .bytes = 8u, .kinds = WF_PK_ALLOCATION | WF_PK_QUERY },
};

static void test_app_state_events(void)
{
    wf_event_reset();
    static int dummy;
    static wf_component radio = { .identifier = "radio", .component_type = "Radio", .kind = WF_KIND_DEVICE,
                                  .ops = &k_ops, .self = &dummy, .properties = k_props, .property_count = 1u };
    static wf_component *list[] = { &radio };
    static wf_app app = { .name = "events", .components = list, .count = 1u };
    CHECK_ST(wf_app_initialize(&app), WF_OK);
    sink s;
    memset(&s, 0, sizeof(s));
    CHECK_ST(wf_event_connect_consumer("IDM_Channel", "dm", on_push, &s), WF_OK);
    /* one admin change: one StateChangeEventType */
    CHECK_ST(wf_app_set_admin_state(&app, "radio", WF_ADMIN_LOCKED), WF_OK);
    CHECK_EQ(s.count, 1);
    CHECK_EQ(s.last.state_category, WF_SC_ADMINISTRATIVE_STATE_EVENT);
    CHECK_EQ(s.last.state_from, WF_SC_UNLOCKED);
    CHECK_EQ(s.last.state_to, WF_SC_LOCKED);
    CHECK(strcmp(s.last.source_id, "radio") == 0);
    CHECK_ST(wf_app_set_admin_state(&app, "radio", WF_ADMIN_LOCKED), WF_OK); /* no change, no event */
    CHECK_EQ(s.count, 1);
    CHECK_ST(wf_app_set_admin_state(&app, "radio", WF_ADMIN_UNLOCKED), WF_OK);
    CHECK_EQ(s.count, 2);
    /* usage: IDLE -> ACTIVE -> BUSY -> IDLE */
    CHECK_ST(wf_app_allocate_capacity(&app, "radio", "channels", 4u), WF_OK);
    CHECK_EQ(s.count, 3);
    CHECK_EQ(s.last.state_category, WF_SC_USAGE_STATE_EVENT);
    CHECK_EQ(s.last.state_to, WF_SC_ACTIVE);
    CHECK_ST(wf_app_allocate_capacity(&app, "radio", "channels", 6u), WF_OK);
    CHECK_EQ(s.count, 4);
    CHECK_EQ(s.last.state_to, WF_SC_BUSY);
    /* a lock while busy: SHUTTING_DOWN, then LOCKED with the last deallocation */
    CHECK_ST(wf_app_set_admin_state(&app, "radio", WF_ADMIN_LOCKED), WF_OK);
    CHECK_EQ(s.count, 5);
    CHECK_EQ(s.last.state_to, WF_SC_SHUTTING_DOWN);
    CHECK_ST(wf_app_deallocate_capacity(&app, "radio", "channels", 10u), WF_OK);
    CHECK_EQ(s.count, 7);
    CHECK_EQ(s.last.state_category, WF_SC_ADMINISTRATIVE_STATE_EVENT);
    CHECK_EQ(s.last.state_from, WF_SC_SHUTTING_DOWN);
    CHECK_EQ(s.last.state_to, WF_SC_LOCKED);
    /* operational */
    CHECK_ST(wf_app_set_operational_state(&app, "radio", WF_OPER_DISABLED), WF_OK);
    CHECK_EQ(s.count, 8);
    CHECK_EQ(s.last.state_category, WF_SC_OPERATIONAL_STATE_EVENT);
    CHECK_EQ(s.last.state_to, WF_SC_DISABLED);
    CHECK_ST(wf_app_set_operational_state(&app, "radio", WF_OPER_ENABLED), WF_OK);
    CHECK_EQ(s.count, 9);
    CHECK_ST(wf_app_set_admin_state(&app, "nobody", WF_ADMIN_LOCKED), WF_INVALID);
    CHECK_EQ(s.count, 9);
    CHECK_ST(wf_app_release(&app), WF_OK);
    wf_event_reset();
}

/* ---- log service ------------------------------------------------------------------ */
static void test_log_service(void)
{
    wf_logsvc_reset();
    CHECK_EQ(wf_logsvc_num_records(), 0);
    CHECK_EQ(wf_logsvc_max_size(), WF_LOGSVC_CAPACITY);
    CHECK_ST(wf_logsvc_write("fac", "ApplicationFactory", WF_LOG_ADMINISTRATIVE_EVENT, "created app"), WF_OK);
    CHECK_ST(wf_logsvc_write("fac", NULL, WF_LOG_FAILURE_ALARM, "create failed"), WF_OK);
    CHECK_ST(wf_logsvc_write("fac", NULL, 0u, "bad level"), WF_INVALID);
    CHECK_ST(wf_logsvc_write("fac", NULL, 26u, "bad level"), WF_INVALID);
    /* default PRODUCER_LOG_LEVEL: no debug levels */
    CHECK_ST(wf_logsvc_write("fac", NULL, WF_LOG_PROGRAMMER_DEBUG1, "debug"), WF_DROPPED);
    CHECK_EQ(wf_logsvc_num_records(), 2);
    CHECK_EQ(wf_logsvc_count_level(WF_LOG_ADMINISTRATIVE_EVENT), 1);
    CHECK_EQ(wf_logsvc_count_level(WF_LOG_FAILURE_ALARM), 1);
    wf_log_record out[4];
    uint64_t cur = 0u;
    CHECK_EQ(wf_logsvc_retrieve_by_id(&cur, 4u, out), 2);
    CHECK_EQ(out[0].id, 1);
    CHECK_EQ(out[1].id, 2);
    CHECK(strcmp(out[0].producer_name, "ApplicationFactory") == 0);
    CHECK(strcmp(out[1].producer_name, "fac") == 0);
    CHECK_EQ(cur, 3);
    uint16_t lv = WF_LOG_FAILURE_ALARM;
    cur = 0u;
    CHECK_EQ(wf_logsvc_retrieve_by_level(&cur, 4u, &lv, 1u, out), 1);
    CHECK(strcmp(out[0].data, "create failed") == 0);
    cur = 0u;
    CHECK_EQ(wf_logsvc_retrieve_by_producer_id(&cur, 4u, "other", out), 0);

    /* PRODUCER_LOG_LEVEL: only enabled levels are stored (SCA421) */
    CHECK_ST(wf_logsvc_set_producer_threshold("radio", WF_LOG_FAILURE_ALARM), WF_OK);
    CHECK(wf_logsvc_level_enabled("radio", WF_LOG_FAILURE_ALARM));
    CHECK(!wf_logsvc_level_enabled("radio", WF_LOG_ADMINISTRATIVE_EVENT));
    CHECK_ST(wf_logsvc_write("radio", NULL, WF_LOG_ADMINISTRATIVE_EVENT, "below the level"), WF_DROPPED);
    CHECK_ST(wf_logsvc_write("radio", NULL, WF_LOG_FAILURE_ALARM, "kept"), WF_OK);
    uint16_t set[] = { WF_LOG_PROGRAMMER_DEBUG1, WF_LOG_USAGE_ERROR };
    CHECK_ST(wf_logsvc_set_producer_levels("radio", set, 2u), WF_OK);
    uint16_t got[30];
    CHECK_EQ(wf_logsvc_get_producer_levels("radio", got, 30u), 2);
    CHECK_EQ(got[0], WF_LOG_USAGE_ERROR);
    CHECK_EQ(got[1], WF_LOG_PROGRAMMER_DEBUG1);
    CHECK_ST(wf_logsvc_write("radio", NULL, WF_LOG_PROGRAMMER_DEBUG1, "debug now on"), WF_OK);
    CHECK_ST(wf_logsvc_write("radio", NULL, WF_LOG_FAILURE_ALARM, "now off"), WF_DROPPED);
    CHECK_ST(wf_logsvc_set_producer_levels("radio", NULL, 0u), WF_OK);   /* all off */
    CHECK_ST(wf_logsvc_write("radio", NULL, WF_LOG_SECURITY_ALARM, "off"), WF_DROPPED);
    uint16_t bad = 30u;
    CHECK_ST(wf_logsvc_set_producer_levels("radio", &bad, 1u), WF_INVALID);
    /* wf_logl: the level filter on wf_log */
    CHECK_ST(wf_logl(WF_LOG_ADMINISTRATIVE_EVENT, "logl", "value %d", 7), WF_OK);
    CHECK_ST(wf_logl(WF_LOG_PROGRAMMER_DEBUG1, "logl", "hidden %d", 8), WF_DROPPED);
    wf_log_set_level(WF_LOG_FAILURE_ALARM);
    CHECK_EQ(wf_log_get_level(), WF_LOG_FAILURE_ALARM);
    CHECK_ST(wf_logl(WF_LOG_ADMINISTRATIVE_EVENT, "logl", "stored, not printed"), WF_OK);
    wf_log_set_level(WF_LOG_STATISTIC_REPORT);
    wf_logsvc_stats stats;
    wf_logsvc_get_stats(&stats);
    CHECK_EQ(stats.filtered, 5);

    /* full actions and administration */
    wf_logsvc_clear();
    CHECK_EQ(wf_logsvc_num_records(), 0);
    CHECK_ST(wf_logsvc_set_max_size(0u), WF_INVALID);
    CHECK_ST(wf_logsvc_set_max_size(WF_LOGSVC_CAPACITY + 1u), WF_INVALID);
    CHECK_ST(wf_logsvc_set_max_size(3u), WF_OK);
    for (int i = 0; i < 5; i++) {
        CHECK_ST(wf_logsvc_writef("w", WF_LOG_STATISTIC_REPORT, "n=%d", i), WF_OK);
    }
    CHECK_EQ(wf_logsvc_num_records(), 3);
    CHECK(wf_logsvc_full());
    cur = 0u;
    CHECK_EQ(wf_logsvc_retrieve_by_id(&cur, 4u, out), 3);
    CHECK(strcmp(out[0].data, "n=2") == 0); /* WRAP dropped the two oldest */
    wf_logsvc_set_full_action(WF_LOGSVC_HALT);
    CHECK_EQ(wf_logsvc_get_full_action(), WF_LOGSVC_HALT);
    CHECK_ST(wf_logsvc_write("w", NULL, WF_LOG_STATISTIC_REPORT, "no room"), WF_FULL);
    wf_logsvc_set_full_action(WF_LOGSVC_WRAP);
    wf_logsvc_set_administrative_state(WF_ADMIN_LOCKED);
    CHECK_EQ(wf_logsvc_get_administrative_state(), WF_ADMIN_LOCKED);
    CHECK_ST(wf_logsvc_write("w", NULL, WF_LOG_STATISTIC_REPORT, "locked"), WF_STATE);
    wf_logsvc_set_administrative_state(WF_ADMIN_UNLOCKED);
    /* retrieval continues from the returned id */
    cur = 0u;
    CHECK_EQ(wf_logsvc_retrieve_by_id(&cur, 1u, out), 1);
    CHECK_EQ(wf_logsvc_retrieve_by_id(&cur, 4u, out), 2);
    CHECK_EQ(wf_logsvc_retrieve_by_id(&cur, 4u, out), 0);
    CHECK(strcmp(wf_log_level_str(WF_LOG_FAILURE_ALARM), "FAILURE_ALARM") == 0);
    CHECK(strcmp(wf_log_level_str(WF_LOG_ADMINISTRATIVE_EVENT), "ADMINISTRATIVE_EVENT") == 0);
    CHECK(strcmp(wf_state_change_str(WF_SC_SHUTTING_DOWN), "SHUTTING_DOWN") == 0);
    wf_logsvc_reset();
}

/* ---- concurrent producers: two contexts push and log at the same time ---------------- */
#include <stdatomic.h>
#define PRODUCER_ROUNDS 400u
TEST_STACK(g_stacks, 2);
static wf_event g_queues[2][PRODUCER_ROUNDS + 4u];
static wf_context g_ctx[2];
static _Atomic uint32_t g_received;
static _Atomic uint32_t g_handled;

static void on_push_atomic(void *context, const char *channel, const wf_std_event *event)
{
    (void)context;
    (void)channel;
    (void)event;
    atomic_fetch_add(&g_received, 1u);
}

static void produce(void *instance, void *msg, uint64_t arg)
{
    (void)msg;
    const char *who = instance;
    (void)wf_event_publish_state(who, NULL, WF_SC_USAGE_STATE_EVENT, WF_SC_IDLE, WF_SC_ACTIVE);
    (void)wf_logsvc_writef(who, WF_LOG_STATISTIC_REPORT, "round %llu", (unsigned long long)arg);
    atomic_fetch_add(&g_handled, 1u);
}

static void test_concurrent_producers(void)
{
    wf_event_reset();
    wf_logsvc_reset();
    atomic_store(&g_received, 0u);
    atomic_store(&g_handled, 0u);
    CHECK_ST(wf_event_connect_consumer("IDM_Channel", "count", on_push_atomic, NULL), WF_OK);
    static const char *const names[2] = { "p0", "p1" };
    for (uint32_t p = 0; p < 2u; p++) {
        wf_context_config cfg = { .name = names[p], .priority = 10, .stack = g_stacks[p],
                                  .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_queues[p],
                                  .queue_capacity = PRODUCER_ROUNDS + 4u };
        CHECK_ST(wf_context_init(&g_ctx[p], &cfg), WF_OK);
        CHECK_ST(wf_context_start(&g_ctx[p]), WF_OK);
    }
    for (uint32_t i = 0; i < PRODUCER_ROUNDS; i++) {
        for (uint32_t p = 0; p < 2u; p++) {
            wf_event ev = { .fn = produce, .instance = (void *)(uintptr_t)names[p], .arg = i };
            CHECK_ST(wf_context_post(&g_ctx[p], &ev), WF_OK);
        }
    }
    WAIT_FOR(atomic_load(&g_handled) == 2u * PRODUCER_ROUNDS, 10000);
    for (uint32_t p = 0; p < 2u; p++) {
        CHECK_ST(wf_context_stop(&g_ctx[p], 1000000u), WF_OK);
    }
    CHECK_EQ(atomic_load(&g_handled), 2u * PRODUCER_ROUNDS);
    CHECK_EQ(atomic_load(&g_received), 2u * PRODUCER_ROUNDS);
    wf_event_channel_stats st;
    CHECK_ST(wf_event_channel_get_stats("IDM_Channel", &st), WF_OK);
    CHECK_EQ(st.pushed, 2u * PRODUCER_ROUNDS);
    CHECK_EQ(st.delivered, 2u * PRODUCER_ROUNDS);
    wf_logsvc_stats ls;
    wf_logsvc_get_stats(&ls);
    CHECK_EQ(ls.written, 2u * PRODUCER_ROUNDS);
    CHECK_EQ(wf_logsvc_num_records(), WF_LOGSVC_CAPACITY);   /* WRAP kept the newest */
    CHECK_EQ(ls.overwritten, 2u * PRODUCER_ROUNDS - WF_LOGSVC_CAPACITY);
    wf_log_record r[2];
    uint64_t cur = 0u;
    CHECK_EQ(wf_logsvc_retrieve_by_id(&cur, 2u, r), 2);
    CHECK(r[1].id == r[0].id + 1u);
    wf_event_reset();
    wf_logsvc_reset();
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_standard_channels);
    RUN(test_suppliers_and_capacity);
    RUN(test_app_state_events);
    RUN(test_log_service);
    RUN(test_concurrent_producers);
    wf_runtime_shutdown();
    return wf_test_finish("test_events");
}
