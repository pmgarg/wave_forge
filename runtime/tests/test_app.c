/* Application manager: lifecycle order, rollback on initialize and on start failure,
 * invalid transitions, find/configure/query, read-only rejection, wait. */
#include <stdatomic.h>

#include "wf_test.h"

/* ---- a scripted component ---------------------------------------------------- */
typedef struct {
    char tag;                 /* 'd', 's', 'a', ... */
    wf_status fail_initialize, fail_start, fail_stop, fail_release;
    uint32_t gain;            /* read-write */
    uint16_t mode;            /* read-write */
    uint32_t counter;         /* read-only */
    uint32_t configured;      /* how often configure reached the component */
} comp;

static char g_trace[128];
static size_t g_trace_len;

static void trace(char op, char tag)
{
    if (g_trace_len + 3u < sizeof(g_trace)) {
        g_trace[g_trace_len++] = op;
        g_trace[g_trace_len++] = tag;
        g_trace[g_trace_len++] = ' ';
        g_trace[g_trace_len] = '\0';
    }
}

static wf_status op_initialize(void *self) { comp *c = self; trace('I', c->tag); return c->fail_initialize; }
static wf_status op_start(void *self) { comp *c = self; trace('S', c->tag); return c->fail_start; }
static wf_status op_stop(void *self) { comp *c = self; trace('T', c->tag); return c->fail_stop; }
static wf_status op_release(void *self) { comp *c = self; trace('R', c->tag); return c->fail_release; }

static wf_status op_configure(void *self, uint32_t index, const void *value, size_t bytes)
{
    comp *c = self;
    c->configured++;
    if (index == 0u && bytes == sizeof(c->gain)) {
        memcpy(&c->gain, value, bytes);
        return WF_OK;
    }
    if (index == 1u && bytes == sizeof(c->mode)) {
        memcpy(&c->mode, value, bytes);
        return WF_OK;
    }
    return WF_INVALID;
}

static wf_status op_query(void *self, uint32_t index, void *value, size_t cap, size_t *bytes)
{
    comp *c = self;
    const void *src = (index == 0u) ? (const void *)&c->gain : (index == 1u) ? (const void *)&c->mode
                                                                             : (const void *)&c->counter;
    size_t n = (index == 1u) ? sizeof(c->mode) : sizeof(uint32_t);
    if (index > 2u || cap < n) {
        return WF_INVALID;
    }
    memcpy(value, src, n);
    *bytes = n;
    return WF_OK;
}

static const wf_component_ops g_ops = {
    .initialize = op_initialize, .configure = op_configure, .query = op_query, .start = op_start,
    .stop = op_stop, .release_object = op_release,
};

static const wf_property_desc g_props[] = {
    { .id = "gain", .type = WF_T_U32, .readonly = false, .bytes = 4 },
    { .id = "mode", .type = WF_T_U16, .readonly = false, .bytes = 2 },
    { .id = "counter", .type = WF_T_U32, .readonly = true, .bytes = 4 },
};

static comp g_state[3];
static wf_component g_comp[3];
static wf_component *g_table[3];
static wf_app g_app;

static void reset(void)
{
    static const char tags[3] = { 'd', 's', 'a' };
    static const char *ids[3] = { "phy", "log", "mac" };
    static const wf_component_kind kinds[3] = { WF_KIND_DEVICE, WF_KIND_SERVICE, WF_KIND_APPLICATION };
    memset(g_state, 0, sizeof(g_state));
    for (uint32_t i = 0; i < 3u; i++) {
        g_state[i].tag = tags[i];
        g_state[i].counter = 40u + i;
        g_comp[i] = (wf_component){ .identifier = ids[i], .component_type = "Scripted", .kind = kinds[i],
                                    .ops = &g_ops, .self = &g_state[i], .properties = g_props,
                                    .property_count = 3, .state = WF_STATE_NEW };
        g_table[i] = &g_comp[i];
    }
    g_app = (wf_app){ .name = "test", .components = g_table, .count = 3 };
    g_trace_len = 0;
    g_trace[0] = '\0';
}

#define CHECK_TRACE(expected)                                                              \
    do {                                                                                   \
        wf_test_checks++;                                                                  \
        if (strcmp(g_trace, expected) != 0) {                                              \
            wf_test_failures++;                                                            \
            wf_log("FAIL %s:%d: trace \"%s\", expected \"%s\"", __FILE__, __LINE__, g_trace, expected); \
        }                                                                                  \
        g_trace_len = 0;                                                                   \
        g_trace[0] = '\0';                                                                 \
    } while (0)

#define CHECK_STATES(s0, s1, s2)                 \
    do {                                         \
        CHECK_EQ(g_comp[0].state, s0);           \
        CHECK_EQ(g_comp[1].state, s1);           \
        CHECK_EQ(g_comp[2].state, s2);           \
    } while (0)

static void test_lifecycle_order(void)
{
    reset();
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_TRACE("Id Is Ia ");
    CHECK_STATES(WF_STATE_INITIALIZED, WF_STATE_INITIALIZED, WF_STATE_INITIALIZED);
    CHECK_ST(wf_app_start(&g_app), WF_OK);
    CHECK_TRACE("Sd Ss Sa ");
    CHECK_STATES(WF_STATE_RUNNING, WF_STATE_RUNNING, WF_STATE_RUNNING);
    CHECK_ST(wf_app_stop(&g_app), WF_OK);
    CHECK_TRACE("Ta Ts Td "); /* reverse order */
    CHECK_STATES(WF_STATE_STOPPED, WF_STATE_STOPPED, WF_STATE_STOPPED);
    CHECK_ST(wf_app_start(&g_app), WF_OK); /* a stopped assembly may be started again */
    CHECK_TRACE("Sd Ss Sa ");
    CHECK_ST(wf_app_stop(&g_app), WF_OK);
    CHECK_TRACE("Ta Ts Td ");
    CHECK_ST(wf_app_release(&g_app), WF_OK);
    CHECK_TRACE("Ra Rs Rd ");
    CHECK_STATES(WF_STATE_RELEASED, WF_STATE_RELEASED, WF_STATE_RELEASED);
    CHECK(strcmp(wf_lifecycle_state_str(WF_STATE_RELEASED), "released") == 0);
    CHECK(strcmp(wf_status_str(WF_STATE), "state") == 0);
}

static void test_invalid_transitions(void)
{
    reset();
    CHECK_ST(wf_app_start(&g_app), WF_STATE);      /* not initialised */
    CHECK_ST(wf_app_stop(&g_app), WF_STATE);
    CHECK_ST(wf_app_release(&g_app), WF_STATE);
    CHECK_TRACE("");                               /* nothing reached a component */
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_ST(wf_app_initialize(&g_app), WF_STATE); /* twice */
    CHECK_ST(wf_app_stop(&g_app), WF_STATE);       /* not running */
    CHECK_TRACE("Id Is Ia ");
    CHECK_ST(wf_app_start(&g_app), WF_OK);
    CHECK_ST(wf_app_start(&g_app), WF_STATE);      /* already running */
    CHECK_ST(wf_app_release(&g_app), WF_STATE);    /* must stop first */
    CHECK_ST(wf_app_initialize(&g_app), WF_STATE);
    CHECK_TRACE("Sd Ss Sa ");
    CHECK_STATES(WF_STATE_RUNNING, WF_STATE_RUNNING, WF_STATE_RUNNING);
    CHECK_ST(wf_app_stop(&g_app), WF_OK);
    CHECK_ST(wf_app_stop(&g_app), WF_STATE);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
    CHECK_ST(wf_app_release(&g_app), WF_STATE);
    CHECK_ST(wf_app_start(&g_app), WF_STATE);      /* released objects are gone */
    CHECK_ST(wf_app_initialize(&g_app), WF_STATE);
    CHECK_TRACE("Ta Ts Td Ra Rs Rd ");
    CHECK_ST(wf_app_initialize(NULL), WF_INVALID);
    /* release straight after initialize is allowed */
    reset();
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
    CHECK_TRACE("Id Is Ia Ra Rs Rd ");
}

static void test_initialize_rollback(void)
{
    reset();
    g_state[2].fail_initialize = WF_IO; /* the last one fails */
    CHECK_ST(wf_app_initialize(&g_app), WF_IO);
    CHECK_TRACE("Id Is Ia Rs Rd "); /* the two that were initialised are released, in reverse */
    CHECK_STATES(WF_STATE_RELEASED, WF_STATE_RELEASED, WF_STATE_FAILED);
    CHECK_ST(wf_app_start(&g_app), WF_STATE);

    reset();
    g_state[1].fail_initialize = WF_EXHAUSTED; /* the middle one fails: the third is never touched */
    CHECK_ST(wf_app_initialize(&g_app), WF_EXHAUSTED);
    CHECK_TRACE("Id Is Rd ");
    CHECK_STATES(WF_STATE_RELEASED, WF_STATE_FAILED, WF_STATE_NEW);

    reset();
    g_state[0].fail_initialize = WF_INVALID; /* the first one fails: nothing to roll back */
    CHECK_ST(wf_app_initialize(&g_app), WF_INVALID);
    CHECK_TRACE("Id ");
    CHECK_STATES(WF_STATE_FAILED, WF_STATE_NEW, WF_STATE_NEW);
    /* FAILED is not NEW: the application is not initialised a second time (review R19) */
    g_state[0].fail_initialize = WF_OK;
    CHECK_ST(wf_app_initialize(&g_app), WF_STATE);
    CHECK_TRACE(""); /* no operation was called */
    CHECK_EQ(wf_component_state(g_app.components[0]), WF_STATE_FAILED);
    CHECK(!wf_component_running(g_app.components[0]));
    CHECK_EQ(wf_component_state(NULL), WF_STATE_NEW);
    CHECK(!wf_component_running(NULL));
}

/* A table with a missing entry is refused by every whole-application call, before any
 * operation of any component runs (review R19). */
static void test_table_with_a_hole(void)
{
    reset();
    wf_component *saved = g_app.components[1];
    g_app.components[1] = NULL;
    CHECK_ST(wf_app_initialize(&g_app), WF_INVALID);
    CHECK_ST(wf_app_start(&g_app), WF_INVALID);
    CHECK_ST(wf_app_stop(&g_app), WF_INVALID);
    CHECK_ST(wf_app_release(&g_app), WF_INVALID);
    CHECK_TRACE("");
    g_app.components[1] = saved;
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_ST(wf_app_start(&g_app), WF_OK);
    CHECK(wf_component_running(saved));
    g_app.components[1] = NULL; /* the table is damaged while the application runs */
    CHECK_ST(wf_app_stop(&g_app), WF_INVALID);
    CHECK_ST(wf_app_release(&g_app), WF_INVALID);
    g_app.components[1] = saved;
    CHECK_ST(wf_app_stop(&g_app), WF_OK);
    CHECK(!wf_component_running(saved));
    CHECK_EQ(wf_component_state(saved), WF_STATE_STOPPED);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
}

static void test_start_rollback(void)
{
    reset();
    g_state[2].fail_start = WF_UNAVAILABLE;
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_TRACE("Id Is Ia ");
    CHECK_ST(wf_app_start(&g_app), WF_UNAVAILABLE);
    CHECK_TRACE("Sd Ss Sa Ts Td "); /* the two that were started are stopped, in reverse */
    CHECK_STATES(WF_STATE_STOPPED, WF_STATE_STOPPED, WF_STATE_FAILED);
    CHECK_ST(wf_app_start(&g_app), WF_STATE); /* a failed component blocks a restart */
    CHECK_ST(wf_app_release(&g_app), WF_OK);  /* but everything can still be released */
    CHECK_TRACE("Ra Rs Rd ");
    CHECK_STATES(WF_STATE_RELEASED, WF_STATE_RELEASED, WF_STATE_RELEASED);

    /* a failing stop does not keep the others from stopping; the first error is reported */
    reset();
    g_state[1].fail_stop = WF_TIMEOUT;
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_ST(wf_app_start(&g_app), WF_OK);
    CHECK_ST(wf_app_stop(&g_app), WF_TIMEOUT);
    CHECK_TRACE("Id Is Ia Sd Ss Sa Ta Ts Td ");
    /* a stop that fails leaves that component RUNNING and usable (review 05, S-01); it can
     * still be released */
    CHECK_STATES(WF_STATE_STOPPED, WF_STATE_RUNNING, WF_STATE_STOPPED);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
}

static void test_properties(void)
{
    reset();
    uint32_t u32 = 7u;
    uint16_t u16 = 3u;
    size_t n = 0;
    CHECK(wf_app_find(&g_app, "mac") == &g_comp[2]);
    CHECK(wf_app_find(&g_app, "nobody") == NULL);
    CHECK(wf_app_find(&g_app, NULL) == NULL);
    CHECK_ST(wf_app_configure(&g_app, "mac", "gain", &u32, sizeof(u32)), WF_STATE); /* not initialised yet */
    CHECK_ST(wf_app_query(&g_app, "mac", "gain", &u32, sizeof(u32), &n), WF_STATE);
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);

    CHECK_ST(wf_app_configure(&g_app, "mac", "gain", &u32, sizeof(u32)), WF_OK);
    CHECK_ST(wf_app_configure(&g_app, "mac", "mode", &u16, sizeof(u16)), WF_OK);
    CHECK_EQ(g_state[2].gain, 7);
    CHECK_EQ(g_state[2].mode, 3);
    CHECK_EQ(g_state[0].gain, 0); /* only the addressed instance changed */
    CHECK_EQ(g_state[2].configured, 2);

    CHECK_ST(wf_app_configure(&g_app, "mac", "counter", &u32, sizeof(u32)), WF_INVALID); /* read-only */
    CHECK_ST(wf_app_configure(&g_app, "mac", "gain", &u16, sizeof(u16)), WF_INVALID);    /* wrong size */
    CHECK_ST(wf_app_configure(&g_app, "mac", "mode", &u32, sizeof(u32)), WF_INVALID);
    CHECK_ST(wf_app_configure(&g_app, "mac", "nothing", &u32, sizeof(u32)), WF_INVALID);
    CHECK_ST(wf_app_configure(&g_app, "nobody", "gain", &u32, sizeof(u32)), WF_INVALID);
    CHECK_ST(wf_app_configure(&g_app, "mac", "gain", NULL, sizeof(u32)), WF_INVALID);
    CHECK_EQ(g_state[2].configured, 2); /* none of the rejected calls reached the component */
    CHECK_EQ(g_state[2].counter, 42);

    uint32_t out32 = 0;
    uint16_t out16 = 0;
    CHECK_ST(wf_app_query(&g_app, "mac", "gain", &out32, sizeof(out32), &n), WF_OK);
    CHECK_EQ(out32, 7);
    CHECK_EQ(n, 4);
    CHECK_ST(wf_app_query(&g_app, "mac", "mode", &out16, sizeof(out16), &n), WF_OK);
    CHECK_EQ(out16, 3);
    CHECK_EQ(n, 2);
    CHECK_ST(wf_app_query(&g_app, "mac", "counter", &out32, sizeof(out32), &n), WF_OK); /* read-only reads fine */
    CHECK_EQ(out32, 42);
    CHECK_ST(wf_app_query(&g_app, "phy", "counter", &out32, sizeof(out32), NULL), WF_OK);
    CHECK_EQ(out32, 40);
    CHECK_ST(wf_app_query(&g_app, "mac", "gain", &out16, sizeof(out16), &n), WF_TOO_SMALL);
    CHECK_ST(wf_app_query(&g_app, "mac", "nothing", &out32, sizeof(out32), &n), WF_INVALID);

    /* configure works while running and while stopped; query still works after release */
    CHECK_ST(wf_app_start(&g_app), WF_OK);
    u32 = 9u;
    CHECK_ST(wf_app_configure(&g_app, "phy", "gain", &u32, sizeof(u32)), WF_OK);
    CHECK_ST(wf_app_stop(&g_app), WF_OK);
    u32 = 11u;
    CHECK_ST(wf_app_configure(&g_app, "phy", "gain", &u32, sizeof(u32)), WF_OK);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
    CHECK_ST(wf_app_configure(&g_app, "phy", "gain", &u32, sizeof(u32)), WF_STATE);
    CHECK_ST(wf_app_query(&g_app, "phy", "gain", &out32, sizeof(out32), &n), WF_OK);
    CHECK_EQ(out32, 11);
}

/* ---- wait ---------------------------------------------------------------------- */
TEST_STACK(g_stacks, 1);
static wf_context g_ctx;
static wf_event g_queue[4];

static void stopper(void *instance, void *msg, uint64_t now_us)
{
    (void)msg;
    (void)now_us;
    wf_app_request_stop(instance); /* what a component's request_stop() does */
}

static void test_wait(void)
{
    reset();
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_ST(wf_app_start(&g_app), WF_OK);
    CHECK(!wf_app_stop_requested(&g_app));

    uint64_t t0 = wf_now_us();
    CHECK_ST(wf_app_wait(&g_app, 60u), WF_OK); /* nobody asks: the duration ends the wait */
    uint64_t took = wf_now_us() - t0;
    CHECK(took >= 60000u && took < 2000000u);
    CHECK_EQ(wf_app_wait_reason(), WF_WAIT_DURATION);
    CHECK(!wf_app_stop_requested(&g_app));

    wf_context_config cfg = { .name = "stopper", .priority = 10, .stack = g_stacks[0],
                              .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_queue, .queue_capacity = 4 };
    wf_timer timer;
    wf_timer_config tcfg = { .name = "stop", .period_us = 50000u, .overrun = WF_OVERRUN_SKIP, .fn = stopper,
                             .instance = &g_app };
    CHECK_ST(wf_context_init(&g_ctx, &cfg), WF_OK);
    CHECK_ST(wf_timer_init(&timer, &g_ctx, &tcfg), WF_OK);
    CHECK_ST(wf_context_start(&g_ctx), WF_OK);
    t0 = wf_now_us();
    CHECK_ST(wf_timer_start(&timer), WF_OK);
    CHECK_ST(wf_app_wait(&g_app, 0u), WF_OK); /* no limit: returns when a handler requests stop */
    took = wf_now_us() - t0;
    CHECK(took >= 50000u && took < 5000000u);
    CHECK_EQ(wf_app_wait_reason(), WF_WAIT_STOP_REQUESTED);
    CHECK(wf_app_stop_requested(&g_app));
    CHECK_ST(wf_timer_stop(&timer), WF_OK);
    CHECK_ST(wf_context_stop(&g_ctx, 1000000u), WF_OK);
    t0 = wf_now_us();
    CHECK_ST(wf_app_wait(&g_app, 10000u), WF_OK); /* already requested: returns at once */
    CHECK(wf_now_us() - t0 < 1000000u);
    CHECK_ST(wf_app_stop(&g_app), WF_OK);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
    CHECK_ST(wf_app_wait(NULL, 1u), WF_INVALID);
}

static void test_log(void)
{
    /* wf_log is bounded: an over-long line is cut, not overrun. wf_write_line is not bounded. */
    static char big[WF_LOG_LINE_MAX + 4096u];
    memset(big, 'x', sizeof(big) - 1u);
    big[sizeof(big) - 1u] = '\0';
    wf_log("%s", big);
    wf_write_line(big, sizeof(big) - 1u);
    wf_write_line(NULL, 0u);
    wf_log("%s", "short line with its own newline\n");
    CHECK(!wf_heap_guard_active());
    CHECK_EQ(wf_heap_alloc_count(), 0);
    CHECK_EQ(wf_heap_violations(), 0);
    CHECK_EQ(wf_heap_guard_calls(), 0);      /* the names that say what is counted */
    CHECK_EQ(wf_heap_guard_violations(), 0);
}

/* The verdict of a run while nobody reports a failure (test_verdict covers the failing side:
 * a reported failure turns the exit status of the process into 1). */
static void test_result_ok(void)
{
    static wf_app app; /* no components needed */
    char reason[WF_RESULT_REASON_MAX];
    memset(reason, 'x', sizeof(reason));
    CHECK_EQ(wf_app_result(&app, reason, sizeof(reason)), WF_RESULT_NONE);
    CHECK_EQ(reason[0], '\0');
    CHECK_EQ(wf_app_result(NULL, reason, sizeof(reason)), WF_RESULT_NONE);
    CHECK_EQ(wf_app_result(&app, NULL, 0u), WF_RESULT_NONE);
    wf_app_report_result(NULL, true, "ignored");
    wf_app_report_result(&app, true, "received 100 of 100");
    CHECK_EQ(wf_app_result(&app, reason, sizeof(reason)), WF_RESULT_OK);
    CHECK(strcmp(reason, "received 100 of 100") == 0);
    wf_app_report_result(&app, true, "another component is happy too");
    wf_app_report_result(&app, true, NULL);
    CHECK_EQ(wf_app_result(&app, reason, sizeof(reason)), WF_RESULT_OK);
    CHECK(strcmp(reason, "received 100 of 100") == 0); /* the first reason stays */
    char small[9];
    CHECK_EQ(wf_app_result(&app, small, sizeof(small)), WF_RESULT_OK);
    CHECK(strcmp(small, "received") == 0);             /* cut to the buffer, terminated */
    CHECK_EQ(wf_exit_code(0), 0);
    CHECK_EQ(wf_exit_code(7), 7);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    CHECK_ST(wf_runtime_init(), WF_OK); /* idempotent */
    RUN(test_lifecycle_order);
    RUN(test_invalid_transitions);
    RUN(test_initialize_rollback);
    RUN(test_table_with_a_hole);
    RUN(test_start_rollback);
    RUN(test_properties);
    RUN(test_wait);
    RUN(test_log);
    RUN(test_result_ok);
    wf_runtime_shutdown();
    return wf_test_finish("test_app");
}
