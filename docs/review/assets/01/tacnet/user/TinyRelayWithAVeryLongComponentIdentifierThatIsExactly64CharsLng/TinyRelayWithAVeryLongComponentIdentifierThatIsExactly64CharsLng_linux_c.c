/* Component TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng, implementation linux_c (linux, memory profile STATIC_ONLY): your logic.
 *
 * Created once by WaveForge for model TacNet. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Every hook below is called by generated code; the declarations and the API you can
 * call are in TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng.h (generated). Rules for hooks: do not block, do not call
 * malloc/free, do not keep a pointer to `msg` after the handler returns. */
#include <string.h>

#include "TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng.h"

/* Called once, before any other hook. Set up the state here. */
wf_status TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_on_initialize(TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng *self)
{
    TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_state *state = TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_state_of(self);

    memset(state, 0, sizeof *state);
    return WF_OK;
}

/* Called when the assembly starts. Handlers and timers begin to run after every
 * component has started. */
wf_status TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_on_start(TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng *self)
{
    (void)self;
    return WF_OK;
}

/* Called when the assembly stops; no handler or timer of this process runs any more.
 * Return an error to make the process report "failed". */
wf_status TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_on_stop(TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng *self)
{
    (void)self;
    return WF_OK;
}

/* Called once at the end of the life of the instance. */
wf_status TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_on_release(TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng *self)
{
    (void)self;
    return WF_OK;
}

/* Called after a read-write property was set (model value at start-up, --set, or
 * wf_app_configure). The new value is already visible through the getter.
 * Return WF_INVALID to reject it: the previous value is restored. */
wf_status TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_on_configure(TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

/* One Tiny arrived on provides port `tiny_input_port_with_a_long_identifier_that_is_exactly_64_chars_`. Runs in context `relay_context_with_a_long_identifier_that_is_exactly_64_chars_xx`. */
void TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_on_tiny_input_port_with_a_long_identifier_that_is_exactly_64_chars_(TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng *self, const Tiny *msg)
{
    TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_state *st = TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_state_of(self);

    (void)TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_tiny_output_port_with_a_long_identifier_that_is_exactly_64_chars_send(self, msg);
    st->relayed++;
    TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_set_relayed_count_property_with_a_long_identifier_exactly_64_chars__(self, st->relayed);
}

/* What you can call from the hooks above:
 *
 *   Send a Tiny on uses port `tiny_output_port_with_a_long_identifier_that_is_exactly_64_chars` without copying:
 *       Tiny *out;
 *       if (TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_tiny_output_port_with_a_long_identifier_that_is_exactly_64_chars_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_tiny_output_port_with_a_long_identifier_that_is_exactly_64_chars_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Publish status property `relayed_count_property_with_a_long_identifier_exactly_64_chars__`:   TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_set_relayed_count_property_with_a_long_identifier_exactly_64_chars__(self, value);
 *
 *   Stop the whole assembly:   TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng_request_stop(self);
 */
