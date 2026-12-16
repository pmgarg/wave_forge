/* Minimal test support shared by the runtime tests. Output goes through wf_log
 * so the same sources run on Linux and inside the FreeRTOS simulator. */
#ifndef WF_TEST_H
#define WF_TEST_H

#include <string.h>

#include "wf/wf.h"

static int wf_test_failures;
static int wf_test_checks;

#define CHECK(cond)                                                                   \
    do {                                                                              \
        wf_test_checks++;                                                             \
        if (!(cond)) {                                                                \
            wf_test_failures++;                                                       \
            wf_log("FAIL %s:%d: %s", __FILE__, __LINE__, #cond);                      \
        }                                                                             \
    } while (0)

#define CHECK_EQ(actual, expected)                                                    \
    do {                                                                              \
        long long wf_a_ = (long long)(actual), wf_e_ = (long long)(expected);         \
        wf_test_checks++;                                                             \
        if (wf_a_ != wf_e_) {                                                         \
            wf_test_failures++;                                                       \
            wf_log("FAIL %s:%d: %s == %lld, expected %s == %lld", __FILE__, __LINE__, \
                   #actual, wf_a_, #expected, wf_e_);                                 \
        }                                                                             \
    } while (0)

#define CHECK_ST(actual, expected)                                                    \
    do {                                                                              \
        wf_status wf_a_ = (actual), wf_e_ = (expected);                               \
        wf_test_checks++;                                                             \
        if (wf_a_ != wf_e_) {                                                         \
            wf_test_failures++;                                                       \
            wf_log("FAIL %s:%d: %s returned %s, expected %s", __FILE__, __LINE__,     \
                   #actual, wf_status_str(wf_a_), wf_status_str(wf_e_));              \
        }                                                                             \
    } while (0)

#define RUN(fn)                                                                       \
    do {                                                                              \
        int wf_before_ = wf_test_failures;                                            \
        fn();                                                                         \
        wf_log("%s %s", (wf_test_failures == wf_before_) ? "ok  " : "FAIL", #fn);    \
    } while (0)

#define TEST_STACK_BYTES 262144u
#define TEST_STACK(name, count) static WF_ALIGNAS(16) unsigned char name[count][TEST_STACK_BYTES]

/* Poll `expr` until it is true or timeout_ms passes. */
#define WAIT_FOR(expr, timeout_ms)                                                    \
    do {                                                                              \
        uint64_t wf_until_ = wf_now_us() + (uint64_t)(timeout_ms) * 1000u;            \
        while (!(expr) && wf_now_us() < wf_until_) {                                  \
            wf_sleep_us(500u);                                                        \
        }                                                                             \
    } while (0)

static inline int wf_test_finish(const char *name)
{
    wf_log("%s: %d checks, %d failures", name, wf_test_checks, wf_test_failures);
    return (wf_test_failures == 0) ? 0 : 1;
}

#endif /* WF_TEST_H */
