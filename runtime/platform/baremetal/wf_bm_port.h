/* WaveForge bare-metal executive: port layer and executive interface.
 *
 * The bare-metal platform (runtime/platform/baremetal) runs a WaveForge process on one core
 * with no operating system and no threads. Every execution context of the process is a
 * cooperative run-to-completion task. A superloop (wf_osal_baremetal.c) picks the
 * highest-priority task that has work (a due timer, a queued event, an unsent message), lets
 * it run one bounded step and starts again from the highest priority. When no task has work
 * the loop idles until the earliest timer deadline. There is one stack: the main stack.
 *
 * Waits made on the main stack (wf_main waiting for the run to end, wf_sleep_us, a join while
 * a context stops) run the superloop until the wait is over. A wait made inside a handler runs
 * the superloop too, but skips every task that is already on the stack; such a nested wait is
 * allowed for one context of a process only (compiler rule E-BM-01).
 *
 * Port layer
 * ----------
 * Everything that touches hardware is in the functions below. The host build
 * (wf_bm_port_host.c) implements them with a POSIX clock, nanosleep and write(). The target
 * build (wf_bm_port_target.c) gives weak defaults that a board support package overrides:
 *
 *   wf_bm_port_init()        start the tick timer and route its interrupt to wf_bm_tick_isr()
 *   wf_bm_port_ticks()       tick counter (default: the counter advanced by wf_bm_tick_isr)
 *   wf_bm_port_tick_hz()     tick rate (default WF_BM_TICK_HZ)
 *   wf_bm_port_irq_save()    mask interrupts, return the previous mask (default: CPSR I bit on
 *   wf_bm_port_irq_restore() ARMv7-R/A, nothing elsewhere)
 *   wf_bm_port_idle(ticks)   nothing to do for up to `ticks` ticks (default: return at once;
 *                            a port may execute WFI once its tick interrupt is running: any
 *                            interrupt ends the idle, so an event signalled by an ISR is seen
 *                            at the latest one tick later). It may return early at any time.
 *   wf_bm_port_console_write() bytes of wf_log (default: discarded; a port writes a UART)
 *   wf_bm_port_termination_requested()  host: SIGINT/SIGTERM seen; target: false
 *
 * The tick interrupt handler of a port calls wf_bm_tick_isr() once per tick. Interrupt
 * handlers may call wf_osal_event_signal(); they must not call any other runtime function.
 */
#ifndef WF_BM_PORT_H
#define WF_BM_PORT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#ifndef WF_BM_TICK_HZ
#define WF_BM_TICK_HZ 10000u      /* 100 us tick */
#endif
#ifndef WF_BM_MAX_TASKS
#define WF_BM_MAX_TASKS 64u       /* execution contexts of one process (the model allows 64 per implementation) */
#endif

/* ---- port layer (weak defaults on the target build) ---------------------- */
void wf_bm_port_init(void);
uint64_t wf_bm_port_ticks(void);
uint32_t wf_bm_port_tick_hz(void);
uint32_t wf_bm_port_irq_save(void);
void wf_bm_port_irq_restore(uint32_t state);
void wf_bm_port_idle(uint64_t ticks);
void wf_bm_port_console_write(const char *buf, size_t len);
bool wf_bm_port_termination_requested(void);

/* Called by the port's tick interrupt, once per tick (target build). */
void wf_bm_tick_isr(void);

/* ---- executive -------------------------------------------------------- */
typedef struct {
    uint32_t tasks;          /* tasks registered and not finished */
    uint64_t passes;         /* superloop passes */
    uint64_t steps;          /* task steps that did work */
    uint64_t idles;          /* times the loop idled */
    uint32_t max_nesting;    /* deepest nesting of superloops (1: waits only on the main stack) */
    /* FIX-RT R15 (appended): the longest outermost wf_osal_lock critical section, in us of
     * the tick clock (on a target: interrupts masked that long), and wf_osal_mutex
     * acquisitions that found it held (used from an interrupt or re-entered: not allowed). */
    uint64_t max_lock_held_us;
    uint64_t mutex_reentries;
} wf_bm_stats;

/* One superloop pass: runs the highest-priority task with work, then returns.
 * Returns true when a task did work; *next_us gets the earliest timer deadline. */
bool wf_bm_poll(uint64_t *next_us);
void wf_bm_get_stats(wf_bm_stats *out);

#ifdef __cplusplus
}
#endif
#endif /* WF_BM_PORT_H */
