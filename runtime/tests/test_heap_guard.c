/* Heap guard: this binary is linked with the allocator wrappers (wf_heap_guard).
 * It proves that the runtime makes no allocator call during a message storm after
 * wf_heap_freeze(), and that an allocation made by a strict thread is counted. */
#define _GNU_SOURCE
#include <stdatomic.h>
#include <stdlib.h>

#include "fake_transport.h"
#include "wf_test.h"

#define DEPTH 16u
#define STORM 20000u

static wf_context g_a, g_b;
static wf_event g_qa[64], g_qb[64];
static wf_conn g_local, g_direct, g_remote;
static wf_ingress g_ingress;
static wf_timer g_timer, g_poll;
static fake_transport g_fake;
static WF_ALIGNAS(16) unsigned char g_s1[WF_POOL_STORAGE_BYTES(sizeof(test_msg), DEPTH)];
static WF_ALIGNAS(16) unsigned char g_s2[WF_POOL_STORAGE_BYTES(sizeof(test_msg), DEPTH)];
static WF_ALIGNAS(16) unsigned char g_s3[WF_POOL_STORAGE_BYTES(sizeof(test_msg), DEPTH)];
static WF_ALIGNAS(16) unsigned char g_s4[WF_POOL_STORAGE_BYTES(sizeof(test_msg), DEPTH)];
static uint8_t g_tx_scratch[WF_FRAME_HEADER_BYTES + TEST_MSG_WIRE], g_rx_scratch[WF_FRAME_HEADER_BYTES + TEST_MSG_WIRE];

static _Atomic uint32_t g_hops, g_final, g_ticks, g_bad;
static _Atomic bool g_inject;
static _Atomic bool g_injected;
static void *volatile g_sink_ptr; /* keeps the compiler from removing malloc/free pairs */

/* context B: every local message goes on through a DIRECT call and out over the remote link */
static void direct_stage(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)arg;
    if (!test_msg_ok(msg)) {
        atomic_fetch_add(&g_bad, 1u);
    }
    atomic_fetch_add(&g_hops, 1u);
}

static void on_local(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)arg;
    if (wf_conn_send(&g_direct, msg) != WF_OK) {
        atomic_fetch_add(&g_bad, 1u);
    }
    wf_status st;
    while ((st = wf_conn_send(&g_remote, msg)) == WF_FULL) {
        wf_sleep_us(50u);
    }
    if (st != WF_OK) {
        atomic_fetch_add(&g_bad, 1u);
    }
}

/* context A: frames that came back through the ingress end here */
static void on_remote(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)arg;
    if (!test_msg_ok(msg)) {
        atomic_fetch_add(&g_bad, 1u);
    }
    atomic_fetch_add(&g_final, 1u);
}

static void on_tick(void *instance, void *msg, uint64_t now_us)
{
    (void)instance;
    (void)msg;
    (void)now_us;
    atomic_fetch_add(&g_ticks, 1u);
    if (atomic_load(&g_inject) && !atomic_exchange(&g_injected, true)) {
        void *p = malloc(24); /* user code breaking the rule inside a strict context */
        g_sink_ptr = p;
        free(p);
    }
}

/* ---- a small device for the control operations (connect, life cycle, capacity) ---- */
static uint32_t g_dev_total = 4u;
static char g_dev_name[8] = "dev0";

static wf_status dev_configure(void *self, uint32_t index, const void *value, size_t bytes)
{
    (void)self;
    if (index != 1u || bytes != sizeof(g_dev_name)) {
        return WF_INVALID;
    }
    memcpy(g_dev_name, value, bytes);
    return WF_OK;
}

static wf_status dev_query(void *self, uint32_t index, void *value, size_t cap, size_t *bytes)
{
    (void)self;
    const void *src = (index == 0u) ? (const void *)&g_dev_total : (const void *)g_dev_name;
    size_t n = (index == 0u) ? sizeof(g_dev_total) : sizeof(g_dev_name);
    if (index > 1u || cap < n) {
        return WF_INVALID;
    }
    memcpy(value, src, n);
    *bytes = n;
    return WF_OK;
}

static const wf_component_ops g_dev_ops = { .configure = dev_configure, .query = dev_query };
static const wf_property_desc g_dev_props[] = {
    { .id = "channels", .type = WF_T_U32, .readonly = true, .bytes = 4, .kinds = WF_PK_ALLOCATION | WF_PK_QUERY },
    { .id = "name", .type = WF_T_STRING, .readonly = false, .bytes = 8, .kinds = WF_PK_CONFIGURE | WF_PK_QUERY },
};
static wf_component g_dev = { .identifier = "dev", .component_type = "Dev", .kind = WF_KIND_DEVICE,
                              .ops = &g_dev_ops, .properties = g_dev_props, .property_count = 2 };
static wf_component *g_dev_table[] = { &g_dev };
static wf_connection g_dev_links[] = {
    { .id = "c_direct", .from_instance = "dev", .from_port = "out", .to_instance = "dev", .to_port = "in",
      .conn = &g_direct },
    { .id = "c_remote", .from_instance = "dev", .from_port = "tx", .to_instance = "far", .to_port = "rx",
      .conn = &g_remote },
};
static wf_app g_dev_app = { .name = "guard", .components = g_dev_table, .count = 1,
                            .connections = g_dev_links, .connection_count = 2 };

/* Everything the SCA-shaped control interface offers, called by a strict thread after the freeze. */
static void control_operations(void)
{
    test_msg m;
    char name[8] = "radio";
    size_t got = 0u;
    test_msg_fill(&m, 1u);
    CHECK_ST(wf_app_initialize(&g_dev_app), WF_OK); /* connects the table */
    CHECK(g_dev_links[0].connected && g_dev_links[1].connected);
    for (uint32_t i = 0; i < 100u; i++) {
        CHECK_ST(wf_app_disconnect(&g_dev_app, "c_direct"), WF_OK);
        CHECK_ST(wf_conn_send(&g_direct, &m), WF_ERR_NOT_CONNECTED);
        CHECK_ST(wf_app_connect(&g_dev_app, "c_direct"), WF_OK);
        CHECK_ST(wf_app_disconnect(&g_dev_app, "c_remote"), WF_OK);
        CHECK_ST(wf_conn_send(&g_remote, &m), WF_ERR_NOT_CONNECTED);
        CHECK_ST(wf_app_connect(&g_dev_app, "c_remote"), WF_OK);
        CHECK_ST(wf_app_allocate_capacity(&g_dev_app, "dev", "channels", 4u), WF_OK);
        CHECK_ST(wf_app_allocate_capacity(&g_dev_app, "dev", "channels", 1u), WF_ERR_CAPACITY);
        CHECK_EQ(wf_app_usage_state(&g_dev_app, "dev"), WF_USAGE_BUSY);
        CHECK_ST(wf_app_set_admin_state(&g_dev_app, "dev", WF_ADMIN_LOCKED), WF_OK);
        CHECK_ST(wf_app_deallocate_capacity(&g_dev_app, "dev", "channels", 4u), WF_OK);
        CHECK_EQ(wf_app_admin_state(&g_dev_app, "dev"), WF_ADMIN_LOCKED);
        CHECK_ST(wf_app_set_admin_state(&g_dev_app, "dev", WF_ADMIN_UNLOCKED), WF_OK);
        CHECK_EQ(wf_app_operational_state(&g_dev_app, "dev"), WF_OPER_ENABLED);
        CHECK_ST(wf_app_component_start(&g_dev_app, "dev"), WF_OK);
        CHECK_ST(wf_app_component_run_test(&g_dev_app, "dev", 1u), WF_UNAVAILABLE);
        CHECK_ST(wf_app_configure(&g_dev_app, "dev", "name", name, sizeof(name)), WF_OK);
        CHECK_ST(wf_app_query(&g_dev_app, "dev", "name", name, sizeof(name), &got), WF_OK);
        CHECK_ST(wf_app_component_stop(&g_dev_app, "dev"), WF_OK);
    }
    CHECK_ST(wf_app_release(&g_dev_app), WF_OK);
    CHECK(!g_dev_links[0].connected && !g_dev_links[1].connected);
    /* the storm contexts keep using these connections */
    CHECK_ST(wf_conn_set_enabled(&g_direct, true), WF_OK);
    CHECK_ST(wf_conn_set_enabled(&g_remote, true), WF_OK);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    CHECK(wf_heap_guard_active());
    CHECK(!wf_heap_frozen());

    /* allocations before the freeze are counted but are not violations */
    uint64_t before = wf_heap_alloc_count();
    void *p = malloc(100);
    g_sink_ptr = p;
    p = realloc(p, 200);
    g_sink_ptr = p;
    free(p);
    p = calloc(4, 8);
    g_sink_ptr = p;
    free(p);
    void *q = NULL;
    CHECK_EQ(posix_memalign(&q, 64, 128), 0);
    free(q);
    q = aligned_alloc(32, 64);
    g_sink_ptr = q;
    free(q);
    free(NULL);
    CHECK_EQ(wf_heap_alloc_count() - before, 9); /* malloc realloc free calloc free memalign free aligned free */
    CHECK_EQ(wf_heap_violations(), 0);
    CHECK_EQ(wf_heap_guard_calls(), wf_heap_alloc_count()); /* two names, one counter */
    CHECK_EQ(wf_heap_guard_violations(), wf_heap_violations());

    /* ---- wiring: everything static ---- */
    wf_context_config ca = { .name = "a", .priority = 20, .queue_storage = g_qa, .queue_capacity = 64,
                             .strict_heap = true };
    wf_context_config cb = { .name = "b", .priority = 20, .queue_storage = g_qb, .queue_capacity = 64,
                             .strict_heap = true };
    CHECK_ST(wf_context_init(&g_a, &ca), WF_OK);
    CHECK_ST(wf_context_init(&g_b, &cb), WF_OK);
    CHECK_ST(fake_init(&g_fake, NULL), WF_OK);
    atomic_store(&g_fake.capacity, 8u);

    wf_conn_config local = { .name = "local", .kind = WF_CONN_LOCAL_QUEUE, .overflow = WF_OVF_RETURN_FULL,
                             .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_s1,
                             .pool_storage_bytes = sizeof(g_s1), .deadline_us = 1000000u, .dst_ctx = &g_b,
                             .dst_handler = on_local };
    wf_conn_config direct = { .name = "direct", .kind = WF_CONN_DIRECT, .msg_bytes = sizeof(test_msg),
                              .queue_depth = DEPTH, .pool_storage = g_s2, .pool_storage_bytes = sizeof(g_s2),
                              .dst_handler = direct_stage };
    wf_conn_config remote = { .name = "remote", .kind = WF_CONN_REMOTE, .overflow = WF_OVF_RETURN_FULL,
                              .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_s3,
                              .pool_storage_bytes = sizeof(g_s3), .transport = &fake_transport_vtable,
                              .transport_state = &g_fake, .encode = test_msg_encode,
                              .max_wire_bytes = TEST_MSG_WIRE, .type_hash32 = TEST_MSG_HASH,
                              .frame_scratch = g_tx_scratch };
    wf_ingress_config ingress = { .name = "ingress", .transport = &fake_transport_vtable,
                                  .transport_state = &g_fake, .decode = test_msg_decode,
                                  .msg_bytes = sizeof(test_msg), .max_wire_bytes = TEST_MSG_WIRE,
                                  .type_hash32 = TEST_MSG_HASH, .queue_depth = DEPTH, .pool_storage = g_s4,
                                  .pool_storage_bytes = sizeof(g_s4), .overflow = WF_OVF_RETURN_FULL,
                                  .dst_ctx = &g_a, .dst_handler = on_remote, .frame_scratch = g_rx_scratch };
    CHECK_ST(wf_conn_init(&g_local, &local), WF_OK);
    CHECK_ST(wf_conn_init(&g_direct, &direct), WF_OK);
    CHECK_ST(wf_conn_init(&g_remote, &remote), WF_OK);
    CHECK_ST(wf_ingress_init(&g_ingress, &ingress), WF_OK);
    wf_timer_config tick = { .name = "tick", .period_us = 1000u, .overrun = WF_OVERRUN_COALESCE, .fn = on_tick };
    wf_timer_config poll = { .name = "poll", .period_us = 200u, .overrun = WF_OVERRUN_SKIP,
                             .fn = wf_ingress_poll_handler, .instance = &g_ingress };
    CHECK_ST(wf_timer_init(&g_timer, &g_b, &tick), WF_OK);
    CHECK_ST(wf_timer_init(&g_poll, &g_a, &poll), WF_OK);
    CHECK_ST(wf_context_start(&g_a), WF_OK);
    CHECK_ST(wf_context_start(&g_b), WF_OK);
    CHECK_ST(wf_timer_start(&g_timer), WF_OK);
    CHECK_ST(wf_timer_start(&g_poll), WF_OK);
    wf_log("heap guard: %llu allocator calls seen during start-up (thread creation is libc's business)",
           (unsigned long long)(wf_heap_alloc_count() - before));

    /* ---- freeze, then the storm ---- */
    wf_heap_thread_strict(true); /* this thread is the producer: hold it to the rule too */
    wf_heap_freeze();
    CHECK(wf_heap_frozen());
    uint64_t frozen_at = wf_heap_alloc_count();
    for (uint32_t n = 0; n < STORM; n++) {
        void *loan = NULL;
        wf_status st;
        while ((st = wf_conn_loan(&g_local, &loan)) == WF_FULL) {
            wf_sleep_us(50u);
        }
        if (st != WF_OK) {
            atomic_fetch_add(&g_bad, 1u);
            break;
        }
        test_msg_fill(loan, n);
        if (wf_conn_commit(&g_local, loan) != WF_OK) {
            atomic_fetch_add(&g_bad, 1u);
        }
        if ((n % 1000u) == 0u) {
            wf_log("storm %u", n); /* logging is allocation-free as well */
        }
    }
    WAIT_FOR(atomic_load(&g_final) == STORM, 60000);
    wf_conn_stats cs;
    wf_context_stats xs;
    wf_ingress_stats is;
    wf_conn_get_stats(&g_remote, &cs);
    wf_context_get_stats(&g_a, &xs);
    wf_ingress_get_stats(&g_ingress, &is);
    CHECK_EQ(atomic_load(&g_hops), STORM);
    CHECK_EQ(atomic_load(&g_final), STORM);
    CHECK_EQ(atomic_load(&g_bad), 0);
    CHECK_EQ(cs.sent, STORM);
    CHECK_EQ(is.delivered, STORM);
    CHECK(atomic_load(&g_ticks) > 0u);
    CHECK_EQ(wf_heap_alloc_count() - frozen_at, 0); /* not one allocator call from anywhere */
    CHECK_EQ(wf_heap_violations(), 0);

    /* ---- connect / disconnect, life cycle and capacity are allocation-free as well ---- */
    control_operations();
    CHECK_EQ(wf_heap_alloc_count() - frozen_at, 0);
    CHECK_EQ(wf_heap_violations(), 0);

    /* ---- an allocation in a strict context after the freeze is a violation ---- */
    uint32_t ticks = atomic_load(&g_ticks);
    atomic_store(&g_inject, true);
    WAIT_FOR(atomic_load(&g_injected) && atomic_load(&g_ticks) > ticks + 1u, 5000);
    CHECK(atomic_load(&g_injected));
    CHECK_EQ(wf_heap_alloc_count() - frozen_at, 2); /* the malloc and its free */
    CHECK_EQ(wf_heap_violations(), 2);

    /* a thread that is not strict may allocate after the freeze without a violation */
    wf_heap_thread_strict(false);
    p = malloc(8);
    g_sink_ptr = p;
    free(p);
    CHECK_EQ(wf_heap_alloc_count() - frozen_at, 4);
    CHECK_EQ(wf_heap_violations(), 2);
    /* and after a thaw strict threads may allocate again */
    wf_heap_thread_strict(true);
    wf_heap_thaw();
    CHECK(!wf_heap_frozen());
    p = malloc(8);
    g_sink_ptr = p;
    free(p);
    CHECK_EQ(wf_heap_violations(), 2);
    wf_heap_thread_strict(false);

    CHECK_ST(wf_timer_stop(&g_timer), WF_OK);
    CHECK_ST(wf_timer_stop(&g_poll), WF_OK);
    CHECK_ST(wf_context_stop(&g_b, 1000000u), WF_OK);
    CHECK_ST(wf_context_stop(&g_a, 1000000u), WF_OK);
    wf_runtime_shutdown();
    return wf_test_finish("test_heap_guard");
}
