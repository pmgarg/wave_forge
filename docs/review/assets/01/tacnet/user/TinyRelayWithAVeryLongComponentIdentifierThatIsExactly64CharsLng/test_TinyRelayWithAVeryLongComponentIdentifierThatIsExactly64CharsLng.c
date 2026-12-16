/* Your tests for component TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng.
 *
 * Created once by WaveForge for model TacNet. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Built into the test_TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng executable next to the generated checks and run by
 * `wf test` (ctest). The harness API is in TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_harness.h (generated): it drives
 * one instance in the calling thread, so there is nothing to synchronise.
 *
 *   TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_harness_bring_up()                  initialize, configure defaults, start
 *   TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_harness_inject_tiny_input_port_with_a_long_identifier_that_is_exactly_64_chars_(&msg)     deliver a Tiny to port `tiny_input_port_with_a_long_identifier_that_is_exactly_64_chars_`
 *   TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_harness_tiny_output_port_with_a_long_identifier_that_is_exactly_64_chars_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `tiny_output_port_with_a_long_identifier_that_is_exactly_64_chars`
 *   TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_get_<property>(TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_harness_self())   read any property
 *
 * Use WF_TEST_CHECK(condition) and WF_TEST_STATUS(call, WF_OK). Print with wf_log(),
 * not printf: the tests run with the heap guard armed when built with --strict. */
#include <string.h>

#include "TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_harness.h"

/* Example: the component comes up, takes one message per port and one tick per timer. */
static void test_example(void)
{
    Tiny msg_Tiny;

    WF_TEST_STATUS(TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_harness_bring_up(), WF_OK);

    memset(&msg_Tiny, 0, sizeof msg_Tiny);
    TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_harness_inject_tiny_input_port_with_a_long_identifier_that_is_exactly_64_chars_(&msg_Tiny);

    /* TODO: replace with what your logic should have done, for example:
     *     WF_TEST_CHECK(TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_harness_tiny_output_port_with_a_long_identifier_that_is_exactly_64_chars_count() == 1u);
     *     WF_TEST_CHECK(TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_harness_tiny_output_port_with_a_long_identifier_that_is_exactly_64_chars_at(0) != NULL); */
    WF_TEST_CHECK(TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_harness_component()->state == WF_STATE_RUNNING);
}

void TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_user_tests(void)
{
    TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_harness_run("example", test_example);
}
