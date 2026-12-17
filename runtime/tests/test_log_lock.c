/* FIX-RT R15 (logging, review 02): wf_log formats its line outside the console lock (a
 * critical section on FreeRTOS); only the write is inside it.
 *
 * - A long line with costly conversions (300 x %.17g): the console lock is held for the write
 *   only, far shorter than the formatting (wf_log_timing_ reports both for the last line;
 *   not checked on bare metal, whose console lock is empty and whose clock is a 100 us tick).
 *   stdout goes to a file meanwhile, so the write is quick and the line can be checked.
 * - Four contexts log at the same time: every line arrives whole, none is lost or mixed
 *   (the line buffer is shared and guarded by a sleeping mutex).
 * - wf_log before wf_runtime_init sets the mutex up itself.
 * Built for POSIX (also under ASan and TSan), the FreeRTOS simulator and bare metal
 * (WF_TEST_BAREMETAL: cooperative, the contexts run one after the other; no mutex re-entry).
 * All three are host builds whose console is file descriptor 1. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "wf_test.h"
#ifdef WF_TEST_BAREMETAL
#include "wf_bm_port.h"
#endif

void wf_log_timing_(uint64_t *format_ns, uint64_t *held_ns);   /* runtime internal (wf_internal.h) */

#define LINES 20u
#define VALUES 300u
#define LOGGERS 4u
#define PER_LOGGER 200u

static char g_path[] = "/tmp/wf_test_log_lock_XXXXXX";
static int g_saved = -1;

static void capture_begin(void)
{
    int fd = mkstemp(g_path);
    CHECK(fd >= 0);
    fflush(stdout);
    g_saved = dup(STDOUT_FILENO);
    CHECK(dup2(fd, STDOUT_FILENO) >= 0);
    (void)close(fd);
}

/* Restores stdout; returns the captured text (static buffer) and its length. */
static char g_text[1u << 20];
static size_t capture_end(void)
{
    fflush(stdout);
    (void)dup2(g_saved, STDOUT_FILENO);
    (void)close(g_saved);
    size_t len = 0;
    int fd = open(g_path, O_RDONLY);
    CHECK(fd >= 0);
    for (;;) {
        ssize_t n = read(fd, g_text + len, sizeof(g_text) - 1u - len);
        if (n <= 0) {
            break;
        }
        len += (size_t)n;
    }
    (void)close(fd);
    (void)unlink(g_path);
    strcpy(g_path, "/tmp/wf_test_log_lock_XXXXXX");
    g_text[len] = '\0';
    return len;
}

/* ---- a long line holds the console lock for the write only ---------------------------- */

static void log_long_line(uint32_t i)
{
    double v[VALUES];
    for (uint32_t k = 0; k < VALUES; k++) {
        v[k] = (double)(i * VALUES + k + 1u) / 7.0 * 1.0e-3;
    }
    /* 300 conversions in one call: the arguments are spelled out by the macro below */
#define V10(b) v[b], v[b + 1], v[b + 2], v[b + 3], v[b + 4], v[b + 5], v[b + 6], v[b + 7], v[b + 8], v[b + 9]
#define F10 "%.17g %.17g %.17g %.17g %.17g %.17g %.17g %.17g %.17g %.17g "
    wf_log("long %u: " F10 F10 F10 F10 F10 F10 F10 F10 F10 F10 F10 F10 F10 F10 F10 F10 F10 F10 F10 F10 F10 F10 F10
           F10 F10 F10 F10 F10 F10 F10 "end",
           (unsigned)i, V10(0), V10(10), V10(20), V10(30), V10(40), V10(50), V10(60), V10(70), V10(80), V10(90),
           V10(100), V10(110), V10(120), V10(130), V10(140), V10(150), V10(160), V10(170), V10(180), V10(190),
           V10(200), V10(210), V10(220), V10(230), V10(240), V10(250), V10(260), V10(270), V10(280), V10(290));
#undef V10
#undef F10
}

/* The median of LINES values (the lower middle one): robust against a few preempted lines. */
#ifndef WF_TEST_BAREMETAL
static uint64_t median_ns(const uint64_t *values)
{
    uint64_t v[LINES];
    memcpy(v, values, sizeof v);
    for (uint32_t i = 1; i < LINES; i++) {   /* insertion sort: 20 values */
        const uint64_t x = v[i];
        uint32_t j = i;
        while (j > 0 && v[j - 1] > x) {
            v[j] = v[j - 1];
            j--;
        }
        v[j] = x;
    }
    return v[(LINES - 1u) / 2u];
}
#endif

static void test_long_line_holds_the_lock_for_the_write_only(void)
{
    uint64_t format_ns[LINES], held_ns[LINES];
    capture_begin();
    for (uint32_t i = 0; i < LINES; i++) {
        log_long_line(i);
        wf_log_timing_(&format_ns[i], &held_ns[i]);
    }
    size_t len = capture_end();
    uint32_t shorter = 0;
    uint64_t sum_format = 0, sum_held = 0, max_held = 0;
    for (uint32_t i = 0; i < LINES; i++) {
        if (held_ns[i] * 4u < format_ns[i]) {
            shorter++;
        }
        sum_format += format_ns[i];
        sum_held += held_ns[i];
        if (held_ns[i] > max_held) {
            max_held = held_ns[i];
        }
    }
    /* formatting the line is outside the lock: the write alone is several times shorter. A line
     * whose thread was preempted inside the write is an exception (on a loaded machine, and on
     * the FreeRTOS simulator whose tick signals interrupt writes, several can be), so the check
     * is on the medians, which hold with up to LINES/2 - 1 such lines, plus a majority of lines.
     * Bare metal has no console critical section to bound (its console lock is empty), and its
     * clock is the 100 us tick, too coarse for one line. */
#ifndef WF_TEST_BAREMETAL
    CHECK(median_ns(held_ns) * 4u < median_ns(format_ns));
    CHECK(shorter > LINES / 2u);
#endif
    /* every line arrived whole: "long <i>: " ... "end\n" */
    uint32_t found = 0;
    for (const char *p = g_text; (p = strstr(p, "long ")) != NULL; p++) {
        const char *nl = strchr(p, '\n');
        CHECK(nl != NULL);
        if (nl == NULL) {
            break;
        }
        CHECK(nl - p > (long)(VALUES * 8u));
        CHECK(memcmp(nl - 3, "end", 3) == 0);
        found++;
    }
    CHECK_EQ(found, LINES);
    CHECK(len > LINES * VALUES * 8u);
    wf_log("r15 log: %u-byte lines: formatting took %lu us in all, the console lock was held %lu us in all "
           "(longest %lu ns)", (unsigned)(len / LINES), (unsigned long)(sum_format / 1000u),
           (unsigned long)(sum_held / 1000u), (unsigned long)max_held);
}

/* ---- concurrent loggers --------------------------------------------------------------- */

TEST_STACK(g_stacks, LOGGERS);
static wf_context g_ctx[LOGGERS];
static wf_event g_queue[LOGGERS][4];
static _Atomic uint32_t g_done;

static void logger(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    for (uint32_t n = 0; n < PER_LOGGER; n++) {
        wf_log("logger %u line %u: %.17g %.17g %.17g %.17g %.17g %.17g %.17g %.17g done", (unsigned)arg,
               (unsigned)n, (double)n / 3.0, (double)n / 7.0, (double)n / 11.0, (double)n / 13.0,
               (double)n / 17.0, (double)n / 19.0, (double)n / 23.0, (double)n / 29.0);
    }
    atomic_fetch_add(&g_done, 1u);
}

static void test_concurrent_loggers(void)
{
#ifdef WF_TEST_BAREMETAL
    wf_bm_stats before, after;
    wf_bm_get_stats(&before);
#endif
    static const char *names[LOGGERS] = { "log0", "log1", "log2", "log3" };
    static const uint8_t prio[LOGGERS] = { 10, 20, 30, 10 };
    capture_begin();
    for (uint32_t s = 0; s < LOGGERS; s++) {
        wf_context_config cfg = { .name = names[s], .priority = prio[s], .stack = g_stacks[s],
                                  .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_queue[s], .queue_capacity = 4 };
        CHECK_ST(wf_context_init(&g_ctx[s], &cfg), WF_OK);
        CHECK_ST(wf_context_start(&g_ctx[s]), WF_OK);
    }
    for (uint32_t s = 0; s < LOGGERS; s++) {
        wf_event go = { .fn = logger, .arg = s };
        CHECK_ST(wf_context_post(&g_ctx[s], &go), WF_OK);
    }
    WAIT_FOR(atomic_load(&g_done) == LOGGERS, 60000);
    for (uint32_t s = 0; s < LOGGERS; s++) {
        CHECK_ST(wf_context_stop(&g_ctx[s], 2000000u), WF_OK);
    }
    (void)capture_end();
    CHECK_EQ(atomic_load(&g_done), LOGGERS);
    /* every line whole and on its own line, in order per logger */
    uint32_t next[LOGGERS] = { 0 }, bad = 0, total = 0;
    for (char *line = strtok(g_text, "\n"); line != NULL; line = strtok(NULL, "\n")) {
        unsigned who = 0, n = 0;
        if (strncmp(line, "logger ", 7) != 0) {
            continue;   /* lines of the runtime (context start and stop) */
        }
        size_t len = strlen(line);
        if (sscanf(line, "logger %u line %u:", &who, &n) != 2 || who >= LOGGERS || n != next[who] || len < 5u ||
            strcmp(line + len - 5u, " done") != 0 || strstr(line + 7, "logger ") != NULL) {
            bad++;
            continue;
        }
        next[who]++;
        total++;
    }
    CHECK_EQ(bad, 0);
    CHECK_EQ(total, LOGGERS * PER_LOGGER);
#ifdef WF_TEST_BAREMETAL
    wf_bm_get_stats(&after);
    CHECK_EQ(after.mutex_reentries, before.mutex_reentries);   /* cooperative tasks never contend */
#endif
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    wf_log("test_log_lock: a line before wf_runtime_init");   /* sets the line mutex up itself */
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_long_line_holds_the_lock_for_the_write_only);
    RUN(test_concurrent_loggers);
    wf_runtime_shutdown();
    return wf_test_finish("test_log_lock");
}
