/* Test fixture: Checker as a C++ class (cpp_api "class"). on_in_out_of_range is called by the
 * generated glue for a command outside its declared ranges, instead of on_in. */
#include <cstdint>
#include <cstring>

#include "Checker.hpp"
#include "Checker_codes.h"

class Checker_linux_cpp final : public wf_gen::Checker_base {
public:
    using Checker_base::Checker_base;

    wf_status on_initialize() noexcept
    {
        std::memset(&state(), 0, sizeof state());
        return WF_OK;
    }

    void on_in(const Cmd &msg) noexcept
    {
        state().accepted++;
        answer(msg.seq, 0u);
    }

    void on_in_out_of_range(const Cmd &msg, const char *field) noexcept
    {
        const std::uint8_t code = checker_field_code(field);

        state().rejected++;
        if (code < 6u) {
            state().bad[code]++;
        }
        answer(msg.seq, code);
    }

private:
    void answer(std::uint32_t seq, std::uint8_t field) noexcept
    {
        const Checker_state &s = state();
        Tally *out = nullptr;

        set_accepted(s.accepted);
        set_rejected(s.rejected);
        set_bad_level(s.bad[1]);
        set_bad_trim(s.bad[2]);
        set_bad_gain(s.bad[3]);
        set_bad_stamp(s.bad[4]);
        set_bad_taps(s.bad[5]);
        if (out_loan(&out) == WF_OK) {
            std::memset(out, 0, sizeof *out);
            out->seq = seq;
            out->accepted = s.accepted;
            out->rejected = s.rejected;
            out->field = field;
            (void)out_commit(out);
        }
    }
};

CHECKER_COMPONENT(Checker_linux_cpp);
