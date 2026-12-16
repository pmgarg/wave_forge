/* Port layer of the bare-metal executive for the host build (wf_platform_baremetal_sim).
 *
 * The tick source is the POSIX monotonic clock divided into ticks of 1/WF_BM_TICK_HZ s, so
 * the clock is shared with the other processes of the host. One thread runs the superloop;
 * idle sleeps with nanosleep. SIGINT, SIGTERM and SIGQUIT ask the process to end, as on the
 * POSIX platform (a later signal, one second or more after the first, ends it at once).
 * Interrupt masking is a no-op: the host build has no interrupts. */
#define _GNU_SOURCE
#include <errno.h>
#include <signal.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "wf_bm_port.h"

static volatile sig_atomic_t g_terminate;
static volatile sig_atomic_t g_first_ds;

static sig_atomic_t now_ds(void)
{
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
        return 0;
    }
    return (sig_atomic_t)(unsigned)(((uint64_t)ts.tv_sec * 10u) + ((uint64_t)ts.tv_nsec / 100000000u));
}

static void on_terminate(int sig)
{
    int saved = errno;
    sig_atomic_t now = now_ds();
    if (g_terminate == 0) {
        g_first_ds = now;
        g_terminate = 1;
    } else if ((unsigned)now - (unsigned)g_first_ds >= 10u) {
        (void)signal(sig, SIG_DFL);
        (void)raise(sig);
    }
    errno = saved;
}

void wf_bm_port_init(void)
{
    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = on_terminate;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0;           /* no SA_RESTART: a signal cuts the idle sleep short */
    (void)sigaction(SIGINT, &sa, NULL);
    (void)sigaction(SIGTERM, &sa, NULL);
    (void)sigaction(SIGQUIT, &sa, NULL);
}

uint32_t wf_bm_port_tick_hz(void) { return WF_BM_TICK_HZ; }

uint64_t wf_bm_port_ticks(void)
{
    struct timespec ts;
    (void)clock_gettime(CLOCK_MONOTONIC, &ts);
    uint64_t ns = (uint64_t)ts.tv_sec * 1000000000u + (uint64_t)ts.tv_nsec;
    return ns / (1000000000u / WF_BM_TICK_HZ);
}

uint32_t wf_bm_port_irq_save(void) { return 0u; }
void wf_bm_port_irq_restore(uint32_t state) { (void)state; }

void wf_bm_port_idle(uint64_t ticks)
{
    uint64_t ns = ticks * (1000000000u / WF_BM_TICK_HZ);
    if (ns > 1000000u) {
        ns = 1000000u;          /* at most 1 ms, so a termination request is seen soon */
    }
    struct timespec ts = { .tv_sec = 0, .tv_nsec = (long)ns };
    (void)nanosleep(&ts, NULL);
}

void wf_bm_port_console_write(const char *buf, size_t len)
{
    while (len > 0u) {
        ssize_t n = write(STDOUT_FILENO, buf, len);
        if (n < 0) {
            if (errno == EINTR) {
                continue;
            }
            return;
        }
        buf += n;
        len -= (size_t)n;
    }
}

bool wf_bm_port_termination_requested(void) { return g_terminate != 0; }

void wf_bm_tick_isr(void) {}
