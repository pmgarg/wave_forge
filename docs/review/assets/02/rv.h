/* Shared helpers for the review-02 reproduction programs. Not part of the product. */
#ifndef RV_H
#define RV_H
#define _GNU_SOURCE
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
#include <sched.h>
#include "wf/wf.h"

static int rv_failures;
#define RV_CHECK(cond, ...)                                              \
    do {                                                                 \
        if (!(cond)) {                                                   \
            rv_failures++;                                               \
            fprintf(stderr, "DEFECT %s:%d: %s -- ", __FILE__, __LINE__, #cond); \
            fprintf(stderr, __VA_ARGS__);                                \
            fprintf(stderr, "\n");                                       \
        }                                                                \
    } while (0)
#define RV_WAIT(expr, timeout_ms)                                        \
    do {                                                                 \
        uint64_t rv_until_ = wf_now_us() + (uint64_t)(timeout_ms) * 1000u; \
        while (!(expr) && wf_now_us() < rv_until_) { wf_sleep_us(200u); } \
    } while (0)
static inline int rv_finish(const char *name)
{
    fprintf(stderr, "%s: %s (%d defect checks failed)\n", name, rv_failures ? "DEFECTS" : "held", rv_failures);
    return rv_failures ? 1 : 0;
}
#endif
