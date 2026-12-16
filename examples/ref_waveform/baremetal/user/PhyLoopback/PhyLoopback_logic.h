/* Component PhyLoopback: logic shared by every implementation.
 *
 * Created once by WaveForge for model RefWaveform. This file is yours: `wf generate`
 * never overwrites it.
 */
#ifndef PHYLOOPBACK_LOGIC_H
#define PHYLOOPBACK_LOGIC_H

/* Each C implementation of PhyLoopback has its own hook file, PhyLoopback_<implementation>.c
 * (one per target: Linux, RTOS, ...), and each new hook file includes this header. Write the
 * logic here once, as static inline functions that take the instance, and let the hooks of
 * every implementation call them. A deployment that places PhyLoopback on another target then
 * creates a hook file that already sees this logic: nothing is written twice.
 *
 * Keep in the implementation files only what really differs (a driver call, a section
 * attribute). Same rules as the hooks: no blocking, no heap. Larger shared code can go into
 * further .c files in this directory instead: they are compiled into every implementation
 * (see "Sharing logic between implementations" in gen/README.md).
 *
 * Example, called from a handler of each implementation:
 *
 *     static inline void phyloopback_count(PhyLoopback *self)
 *     {
 *         PhyLoopback_state_of(self)->reserved++;
 *     }
 */
#include "PhyLoopback.h"

#endif /* PHYLOOPBACK_LOGIC_H */
