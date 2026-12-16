// time_service_check.cpp - behaviour of the generated wf_sca/TimeService.hpp (WINNF-TIME2),
// linked with the runtime library of a generated build. Built and run by test_fw_time.py.
//
// Every check prints "CHECK <name> OK|FAILED"; the last line is
// TSF_CHECK_RESULT {"checks": N, "failed": M}. Exit code 1 when a check failed.
#include <cinttypes>
#include <cstdint>
#include <cstdio>

#include "wf/wf.h"
#include "wf_sca/TimeService.hpp"

namespace {

namespace tsf = wf_sca::framework::tsf;

unsigned g_checks = 0;
unsigned g_failed = 0;

void check(bool ok, const char *name) {
    g_checks++;
    if (!ok) {
        g_failed++;
    }
    std::printf("CHECK %s %s\n", name, ok ? "OK" : "FAILED");
}

bool tv(const tsf::TimeValue &v, std::int32_t s, std::int32_t ns) { return v.seconds == s && v.nanoseconds == ns; }

std::int64_t ns_of(const tsf::TimeValue &v) {
    std::int64_t ns = 0;
    return tsf::toNs(v, ns) ? ns : INT64_MIN;
}

tsf::TimeValue terminal_now() {
    tsf::TimeValue v = tsf::UndefinedTime;
    (void)tsf::TimeService::getTerminalTime(v);
    return v;
}

void conversions() {
    tsf::TimeValue v;
    check(tsf::toTimeValue(0, v) && tv(v, 0, 0), "toTimeValue(0)");
    check(tsf::toTimeValue(1, v) && tv(v, 0, 1), "toTimeValue(1 ns)");
    check(tsf::toTimeValue(-1, v) && tv(v, -1, 999999999), "toTimeValue(-1 ns) floors");
    check(tsf::toTimeValue(1500000000, v) && tv(v, 1, 500000000), "toTimeValue(1.5 s)");
    check(tsf::toTimeValue(INT64_C(2147483647) * 1000000000 + 999999999, v) && tv(v, INT32_MAX, 999999999),
          "toTimeValue(largest)");
    check(!tsf::toTimeValue(INT64_C(2147483648) * 1000000000, v) && tsf::isUndefined(v), "toTimeValue(2^31 s) refused");
    check(tsf::toTimeValue(INT64_C(-2147483648) * 1000000000, v) && tv(v, INT32_MIN, 0), "toTimeValue(smallest)");
    check(!tsf::toTimeValue(INT64_C(-2147483648) * 1000000000 - 1, v) && tsf::isUndefined(v),
          "toTimeValue(below smallest) refused");
    std::int64_t ns = 7;
    check(tsf::toNs(tsf::TimeValue{-1, 999999999}, ns) && ns == -1, "toNs(-1 ns)");
    check(!tsf::toNs(tsf::UndefinedTime, ns), "toNs(UndefinedTime) refused");
    check(!tsf::toNs(tsf::TimeValue{1, 1000000000}, ns) && !tsf::toNs(tsf::TimeValue{1, -2}, ns),
          "toNs(nanoseconds out of range) refused");

    check(tsf::toTimeUncertainty(0) == 0 && tsf::toTimeUncertainty(2000000000u) == 2000000000,
          "toTimeUncertainty(0, 2 s)");
    check(tsf::toTimeUncertainty(2000000001u) == tsf::Beyond2SecTimeUncertainty &&
              tsf::toTimeUncertainty(4000000000u) == tsf::Beyond2SecTimeUncertainty,
          "toTimeUncertainty(above 2 s) Beyond2Sec");
    check(tsf::toTimeUncertainty(4000000001u) == tsf::Beyond4SecTimeUncertainty &&
              tsf::toTimeUncertainty(WF_TIME_UNCERTAINTY_MAX_NS) == tsf::Beyond4SecTimeUncertainty &&
              tsf::toTimeUncertainty(WF_TIME_UNCERTAINTY_BEYOND) == tsf::Beyond4SecTimeUncertainty,
          "toTimeUncertainty(above 4 s, BEYOND) Beyond4Sec");
    check(tsf::toTimeUncertainty(WF_TIME_UNCERTAINTY_UNKNOWN) == tsf::UnknownTimeUncertainty &&
              tsf::toTimeUncertainty(WF_TIME_UNCERTAINTY_UNDEFINED) == tsf::UndefinedTimeUncertainty,
          "toTimeUncertainty(UNKNOWN, UNDEFINED)");
    std::uint32_t u = 0;
    check(tsf::fromTimeUncertainty(0, u) && u == 0 && tsf::fromTimeUncertainty(2000000000, u) && u == 2000000000u,
          "fromTimeUncertainty(0, 2 s)");
    check(!tsf::fromTimeUncertainty(2000000001, u), "fromTimeUncertainty(above 2 s, not a code) refused");
    // -16..-3 are the codes Beyond2Sec..Beyond16384Sec (0xFFFFFFF0..0xFFFFFFFD as signed 32-bit)
    check(tsf::fromTimeUncertainty(-5, u) && u == WF_TIME_UNCERTAINTY_BEYOND, "fromTimeUncertainty(-5 = Beyond4096Sec)");
    check(tsf::fromTimeUncertainty(tsf::Beyond2SecTimeUncertainty, u) && u == WF_TIME_UNCERTAINTY_BEYOND &&
              tsf::fromTimeUncertainty(tsf::Beyond16384SecTimeUncertainty, u) && u == WF_TIME_UNCERTAINTY_BEYOND,
          "fromTimeUncertainty(Beyond codes) BEYOND");
    check(!tsf::fromTimeUncertainty(tsf::UnknownTimeUncertainty, u) &&
              !tsf::fromTimeUncertainty(tsf::UndefinedTimeUncertainty, u) && !tsf::fromTimeUncertainty(-17, u),
          "fromTimeUncertainty(Unknown, Undefined, -17) refused");
}

void without_reference() {
    tsf::TimeValue v = {1, 1};
    tsf::TimeValue s = {1, 1};
    tsf::TimeUncertainty u = 0;
    check(tsf::TimeService::getCurrentTAI(v, s, u) == WF_UNAVAILABLE && tsf::isUndefined(v) && tsf::isUndefined(s) &&
              u == tsf::UnknownTimeUncertainty,
          "getCurrentTAI without reference: UNAVAILABLE, UndefinedTime, Unknown");
    u = 0;
    check(tsf::TimeService::getCurrentUTC(v, s, u) == WF_UNAVAILABLE && u == tsf::UnknownTimeUncertainty,
          "getCurrentUTC without reference");
    u = 0;
    check(tsf::TimeService::getLastUpdateTAI(v, s, u) == WF_UNAVAILABLE && tsf::isUndefined(v) &&
              u == tsf::UnknownTimeUncertainty,
          "getLastUpdateTAI without reference");
    check(tsf::TimeService::getSpecificTime(0, v, s, u) == WF_UNAVAILABLE, "getSpecificTime(0) without reference");
    check(tsf::TimeService::getSpecificTime(-1, v, s, u) == WF_INVALID &&
              tsf::TimeService::getSpecificTime(tsf::SpecificTimeCount, v, s, u) == WF_INVALID && tsf::isUndefined(v),
          "getSpecificTime(-1, 16) INVALID");
    tsf::RateUncertainty r = 0;
    check(tsf::TimeService::getTerminalTimeRateUncertainty(r) == WF_UNAVAILABLE && r == tsf::UnknownRateUncertainty,
          "getTerminalTimeRateUncertainty while not stated");
    (void)wf_time_set_rate_uncertainty_ppb(50u);
    check(tsf::TimeService::getTerminalTimeRateUncertainty(r) == WF_OK && r == 50, "getTerminalTimeRateUncertainty(50)");
    (void)wf_time_set_rate_uncertainty_ppb(WF_TIME_RATE_UNKNOWN);
    tsf::TimeValue a = terminal_now();
    tsf::TimeValue b = terminal_now();
    check(ns_of(a) >= 0 && ns_of(b) >= ns_of(a), "getTerminalTime never backwards");
}

void provision() {
    const tsf::TimeValue now = terminal_now();
    const tsf::TimeValue hundred = {100, 0};
    bool updated = true;
    check(tsf::TimeService::provideTAI(tsf::UndefinedTime, now, 1000, 1, &updated) == WF_INVALID && !updated,
          "provideTAI(UndefinedTime) INVALID");
    check(tsf::TimeService::provideTAI(tsf::TimeValue{1, 1000000000}, now, 1000, 1) == WF_INVALID,
          "provideTAI(nanoseconds 10^9) INVALID");
    check(tsf::TimeService::provideTAI(hundred, tsf::UndefinedTime, 1000, 1) == WF_INVALID,
          "provideTAI(undefined stamp) INVALID");
    check(tsf::TimeService::provideTAI(hundred, now, tsf::UnknownTimeUncertainty, 1) == WF_INVALID &&
              tsf::TimeService::provideTAI(hundred, now, -17, 1) == WF_INVALID,
          "provideTAI(Unknown, -17 uncertainty) INVALID");
    check(tsf::TimeService::provideTAI(hundred, now, 1000, -1) == WF_INVALID &&
              tsf::TimeService::provideTAI(hundred, now, 1000, 65536) == WF_INVALID,
          "provideTAI(sourceId -1, 65536) INVALID");
    wf_time probe;
    check(wf_time_now(WF_TB_TAI, &probe) == WF_UNAVAILABLE, "a refused reference changes nothing");

    check(tsf::TimeService::provideTAI(hundred, now, 1000, 7, &updated) == WF_OK && updated,
          "provideTAI(100 s, 1000 ns) taken");
    tsf::TimeValue v, s;
    tsf::TimeUncertainty u = 0;
    check(tsf::TimeService::getCurrentTAI(v, s, u) == WF_OK && ns_of(v) - INT64_C(100000000000) == ns_of(s) - ns_of(now) &&
              u >= 1000 && u < 1000000,
          "getCurrentTAI: 100 s + terminal time since the stamp, uncertainty from 1000 ns");
    tsf::TimeValue utc, utc_s;
    tsf::TimeUncertainty utc_u = 0;
    check(tsf::TimeService::getCurrentUTC(utc, utc_s, utc_u) == WF_OK &&
              (ns_of(v) - ns_of(utc)) - (ns_of(s) - ns_of(utc_s)) ==
                  static_cast<std::int64_t>(wf_time_tai_utc_offset()) * 1000000000,
          "getCurrentUTC = TAI - offset");
    check(tsf::TimeService::getLastUpdateTAI(v, s, u) == WF_OK && tv(v, 100, 0) && ns_of(s) == ns_of(now) && u == 1000,
          "getLastUpdateTAI: the reference");
    check(tsf::TimeService::getLastUpdateUTC(v, s, u) == WF_OK && tv(v, 100 - wf_time_tai_utc_offset(), 0) && u == 1000,
          "getLastUpdateUTC: the reference - offset");
    std::uint16_t source = 0;
    wf_time_ref ref;
    check(wf_time_last_reference(WF_TB_TAI, &ref, &source) == WF_OK && source == 7, "sourceId reaches the runtime");

    const tsf::TimeValue later = terminal_now();
    const tsf::TimeValue two_hundred = {200, 0};
    check(tsf::TimeService::provideTAI(two_hundred, later, 2000, 8, &updated) == WF_OK && !updated &&
              tsf::TimeService::getLastUpdateTAI(v, s, u) == WF_OK && tv(v, 100, 0),
          "provideTAI with a larger uncertainty: kept");
    check(tsf::TimeService::provideTAI(two_hundred, later, 10, 8, &updated) == WF_OK && updated &&
              tsf::TimeService::getLastUpdateTAI(v, s, u) == WF_OK && tv(v, 200, 0) && u == 10,
          "provideTAI with a smaller uncertainty: taken");
    const tsf::TimeValue utc_ref = {300, 0};
    check(tsf::TimeService::provideUTC(utc_ref, terminal_now(), 5, 9, &updated) == WF_OK && updated &&
              tsf::TimeService::getLastUpdateTAI(v, s, u) == WF_OK && tv(v, 300 + wf_time_tai_utc_offset(), 0) &&
              u == 5,
          "provideUTC sets TAI = UTC + offset");

    // A Beyond code is taken while the time is unknown and reads back as Beyond4Sec (the runtime
    // states only that it is above about 4.29 s).
    (void)wf_time_forget(WF_TB_TAI);
    check(tsf::TimeService::provideTAI(hundred, terminal_now(), tsf::Beyond2SecTimeUncertainty, 1, &updated) == WF_OK &&
              updated && tsf::TimeService::getCurrentTAI(v, s, u) == WF_OK && u == tsf::Beyond4SecTimeUncertainty,
          "provideTAI(Beyond2Sec) while unknown: taken, reads Beyond4Sec");

    // A system time that does not fit in 32-bit seconds.
    wf_time_ref big;
    big.value.ns = INT64_C(2147483657) * 1000000000;
    big.value.uncertainty_ns = 1u;
    big.value.tb = WF_TB_TAI;
    big.value.flags = 0u;
    big.stamp_terminal_ns = ns_of(terminal_now());
    (void)wf_time_provide(WF_TB_TAI, &big, 1u);
    check(tsf::TimeService::getCurrentTAI(v, s, u) == WF_TOO_SMALL && tsf::isUndefined(v) &&
              u == tsf::UnknownTimeUncertainty,
          "getCurrentTAI beyond 2^31 s: TOO_SMALL, UndefinedTime");
    (void)wf_time_forget(WF_TB_TAI);
}

void specific() {
    const tsf::TimeValue now = terminal_now();
    const tsf::TimeValue five = {5, 0};
    check(tsf::TimeService::setSpecificTime(tsf::SpecificTimeCount, five, now, 100) == WF_INVALID &&
              tsf::TimeService::setSpecificTime(-1, five, now, 100) == WF_INVALID,
          "setSpecificTime(16, -1) INVALID");
    check(tsf::TimeService::setSpecificTime(3, tsf::UndefinedTime, now, 100) == WF_INVALID &&
              tsf::TimeService::setSpecificTime(3, five, now, tsf::UnknownTimeUncertainty) == WF_INVALID,
          "setSpecificTime(undefined value, unknown uncertainty) INVALID");
    tsf::TimeValue v, s;
    tsf::TimeUncertainty u = 0;
    check(tsf::TimeService::setSpecificTime(3, five, now, 100) == WF_OK &&
              tsf::TimeService::getSpecificTime(3, v, s, u) == WF_OK &&
              ns_of(v) - INT64_C(5000000000) == ns_of(s) - ns_of(now) && u >= 100,
          "setSpecificTime(3, 5 s), getSpecificTime(3)");
    wf_time direct;
    check(wf_time_now(static_cast<wf_timebase>(WF_TB_SPECIFIC0 + 3u), &direct) == WF_OK &&
              tsf::TimeService::getSpecificTime(2, v, s, u) == WF_UNAVAILABLE,
          "specific time 3 is WF_TB_SPECIFIC0 + 3, and only it is known");
    (void)wf_time_forget(static_cast<wf_timebase>(WF_TB_SPECIFIC0 + 3u));
}

}  // namespace

int main() {
    if (wf_runtime_init() != WF_OK) {
        std::printf("wf_runtime_init failed\n");
        return 2;
    }
    conversions();
    without_reference();
    provision();
    specific();
    wf_runtime_shutdown();
    std::printf("TSF_CHECK_RESULT {\"checks\": %u, \"failed\": %u}\n", g_checks, g_failed);
    return g_failed == 0 ? 0 : 1;
}
