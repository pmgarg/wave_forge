/* Test fixture: the eight commands of the Driver cycle and the field code each must be refused
 * for (0: accepted; 1 level, 2 trim, 3 gain, 4 stamp, 5 taps: the first field out of range). */
#ifndef DRIVER_CASES_H
#define DRIVER_CASES_H

#include <stdint.h>
#include <string.h>

#include "Cmd.h"

#define DRIVER_CASES 8u

static inline uint8_t driver_case_fill(Cmd *m, uint32_t seq)
{
    volatile float zero = 0.0f;

    memset(m, 0, sizeof *m);
    m->seq = seq;
    /* inside: every ranged field at its lower bound */
    m->level = 1u;
    m->trim = -100;
    m->gain = 0.0f;
    m->stamp = 1000u;
    m->wide = (uint8_t)seq;   /* a range that covers the whole type: never checked */
    m->flag = (seq & 1u) != 0u;
    switch (seq % DRIVER_CASES) {
    case 0u:
        return 0u;
    case 1u:   /* inside: every ranged field at its upper bound (stamp has none) */
        m->level = 9u;
        m->trim = 100;
        m->gain = 2.0f;
        m->stamp = UINT64_MAX;
        m->taps[0] = m->taps[1] = m->taps[2] = 500u;
        return 0u;
    case 2u:
        m->level = 0u;
        return 1u;
    case 3u:
        m->trim = 101;
        return 2u;
    case 4u:
        m->gain = zero / zero;   /* NaN */
        return 3u;
    case 5u:
        m->stamp = 999u;
        return 4u;
    case 6u:
        m->taps[1] = 501u;
        return 5u;
    default:   /* two fields out: the first in declaration order is named */
        m->level = 10u;
        m->trim = -101;
        return 1u;
    }
}

#endif /* DRIVER_CASES_H */
