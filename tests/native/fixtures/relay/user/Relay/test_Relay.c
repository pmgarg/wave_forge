/* Test fixture: user tests of Relay (shared by the C and the C++ implementation). */
#include <string.h>

#include "Relay_harness.h"

static void test_forwards_with_delta(void)
{
    Sample in;

    if (!WF_TEST_STATUS(Relay_harness_bring_up(), WF_OK)) {
        return;
    }
    WF_TEST_STATUS(Relay_harness_configure_delta(-4), WF_OK);
    memset(&in, 0, sizeof in);
    in.seq = 9u;
    in.value = 100;
    in.hops = 1u;
    Relay_harness_inject_in(&in);
    if (WF_TEST_CHECK(Relay_harness_out_count() == 1u)) {
        WF_TEST_CHECK(Relay_harness_out_at(0)->value == 96);
        WF_TEST_CHECK(Relay_harness_out_at(0)->hops == 2u);
        WF_TEST_CHECK(Relay_harness_out_at(0)->seq == 9u);
    }
    WF_TEST_CHECK(Relay_get_forwarded(Relay_harness_self()) == 1u);
    WF_TEST_STATUS(Relay_harness_shut_down(), WF_OK);
}

void Relay_user_tests(void)
{
    Relay_harness_run("forwards_with_delta", test_forwards_with_delta);
}
