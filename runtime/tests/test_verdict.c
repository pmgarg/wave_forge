/* A component reports that the run failed, from a handler in its own context, without
 * returning an error from a life-cycle operation. The verdict is final, keeps its first
 * reason, and reaches the exit status of the process: this program's wf_main returns 0
 * when all checks pass, and the test expects the process to exit with 1.
 * (wf_main returns 2 when a check fails, so the two cannot be confused.) */
#include <stdatomic.h>

#include "wf_test.h"

TEST_STACK(g_stacks, 1);

static wf_app g_app, g_other;
static wf_context g_ctx;
static wf_event g_queue[4];
static _Atomic uint32_t g_done;

static void judge(void *instance, void *msg, uint64_t arg)
{
    (void)msg;
    (void)arg;
    /* what a sink does at the end of its stream */
    wf_app_report_result(instance, false, "received 97 of 100 messages");
    atomic_store(&g_done, 1u);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    char reason[WF_RESULT_REASON_MAX + 8u];
    static char long_reason[400];
    CHECK_ST(wf_runtime_init(), WF_OK);
    CHECK_EQ(wf_exit_code(0), 0);

    wf_app_report_result(&g_app, true, "source sent everything");
    CHECK_EQ(wf_app_result(&g_app, reason, sizeof(reason)), WF_RESULT_OK);

    wf_context_config cfg = { .name = "sink", .priority = 10, .stack = g_stacks[0],
                              .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_queue, .queue_capacity = 4 };
    CHECK_ST(wf_context_init(&g_ctx, &cfg), WF_OK);
    CHECK_ST(wf_context_start(&g_ctx), WF_OK);
    wf_event ev = { .fn = judge, .instance = &g_app };
    CHECK_ST(wf_context_post(&g_ctx, &ev), WF_OK);
    WAIT_FOR(atomic_load(&g_done) == 1u, 5000);
    CHECK_ST(wf_context_stop(&g_ctx, 1000000u), WF_OK);

    CHECK_EQ(wf_app_result(&g_app, reason, sizeof(reason)), WF_RESULT_FAILED);
    CHECK(strcmp(reason, "received 97 of 100 messages") == 0); /* replaced the earlier ok */
    wf_app_report_result(&g_app, true, "but the source is fine");
    wf_app_report_result(&g_app, false, "a second failure");
    wf_app_report_result(&g_app, false, NULL);
    CHECK_EQ(wf_app_result(&g_app, reason, sizeof(reason)), WF_RESULT_FAILED); /* final */
    CHECK(strcmp(reason, "received 97 of 100 messages") == 0);                 /* first failure kept */
    CHECK_EQ(g_app.result, WF_RESULT_FAILED);

    /* another application in the process has its own verdict; a long reason is cut */
    CHECK_EQ(wf_app_result(&g_other, reason, sizeof(reason)), WF_RESULT_NONE);
    memset(long_reason, 'r', sizeof(long_reason) - 1u);
    wf_app_report_result(&g_other, false, long_reason);
    CHECK_EQ(wf_app_result(&g_other, reason, sizeof(reason)), WF_RESULT_FAILED);
    CHECK_EQ(strlen(reason), WF_RESULT_REASON_MAX - 1u);

    /* a life-cycle that never returned an error, and still the process does not exit 0 */
    CHECK_EQ(wf_exit_code(0), 1);
    CHECK_EQ(wf_exit_code(7), 7); /* wf_main's own failure code is not overwritten */
    /* STOP-BUG: a component test harness forgets the failures between tests */
    wf_exit_code_forget_failures();
    CHECK_EQ(wf_exit_code(0), 0);
    CHECK_EQ(wf_app_result(&g_other, NULL, 0u), WF_RESULT_FAILED);   /* the verdicts themselves stay */
    wf_app_report_result(&g_other, false, "again");                  /* and the next failure counts */
    CHECK_EQ(wf_exit_code(0), 1);
    wf_runtime_shutdown();
    return (wf_test_finish("test_verdict") == 0) ? 0 : 2;
}
