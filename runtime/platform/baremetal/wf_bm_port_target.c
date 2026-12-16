/* Port layer of the bare-metal executive for a target build (no operating system).
 *
 * Every function is weak: a board support package overrides what its hardware needs.
 * Defaults: a software tick counter advanced by wf_bm_tick_isr() (the BSP's timer
 * interrupt calls it WF_BM_TICK_HZ times a second; wf_bm_port_init() is where the BSP
 * starts that timer), interrupt masking through the CPSR I bit on ARMv7-R/A, an idle that
 * returns at once (a BSP with a running tick may execute WFI there), and a console that
 * discards its bytes (a BSP writes them to a UART). Nothing here has run on hardware. */
#include "wf_bm_port.h"

#define WF_BM_WEAK __attribute__((weak))

static volatile uint32_t g_ticks_lo;
static volatile uint32_t g_ticks_hi;

WF_BM_WEAK void wf_bm_tick_isr(void)
{
    uint32_t lo = g_ticks_lo + 1u;
    if (lo == 0u) {
        g_ticks_hi = g_ticks_hi + 1u;
    }
    g_ticks_lo = lo;
}

WF_BM_WEAK void wf_bm_port_init(void) {}

WF_BM_WEAK uint32_t wf_bm_port_tick_hz(void) { return WF_BM_TICK_HZ; }

WF_BM_WEAK uint64_t wf_bm_port_ticks(void)
{
    uint32_t hi, lo;
    do {                        /* the tick interrupt may advance the counter in between */
        hi = g_ticks_hi;
        lo = g_ticks_lo;
    } while (hi != g_ticks_hi);
    return ((uint64_t)hi << 32) | lo;
}

#if defined(__arm__) && (defined(__ARM_ARCH_7R__) || defined(__ARM_ARCH_7A__) || \
                         (defined(__ARM_ARCH_PROFILE) && (__ARM_ARCH_PROFILE == 'R' || __ARM_ARCH_PROFILE == 'A')))
WF_BM_WEAK uint32_t wf_bm_port_irq_save(void)
{
    uint32_t cpsr;
    __asm__ volatile("mrs %0, cpsr\n\tcpsid i" : "=r"(cpsr)::"memory");
    return cpsr;
}

WF_BM_WEAK void wf_bm_port_irq_restore(uint32_t state)
{
    if ((state & 0x80u) == 0u) {    /* I bit was clear: interrupts were enabled */
        __asm__ volatile("cpsie i" ::: "memory");
    }
}
#else
WF_BM_WEAK uint32_t wf_bm_port_irq_save(void) { return 0u; }
WF_BM_WEAK void wf_bm_port_irq_restore(uint32_t state) { (void)state; }
#endif

WF_BM_WEAK void wf_bm_port_idle(uint64_t ticks) { (void)ticks; }

WF_BM_WEAK void wf_bm_port_console_write(const char *buf, size_t len)
{
    (void)buf;
    (void)len;
}

WF_BM_WEAK bool wf_bm_port_termination_requested(void) { return false; }
