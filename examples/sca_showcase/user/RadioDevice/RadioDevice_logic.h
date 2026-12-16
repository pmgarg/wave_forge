/* Component RadioDevice: logic shared by every implementation.
 *
 * Created once by WaveForge for model ScaShowcase. This file is yours: `wf generate`
 * never overwrites it.
 */
#ifndef RADIODEVICE_LOGIC_H
#define RADIODEVICE_LOGIC_H

/* Each C implementation of RadioDevice has its own hook file, RadioDevice_<implementation>.c
 * (one per target: Linux, RTOS, ...), and each new hook file includes this header. Write the
 * logic here once, as static inline functions that take the instance, and let the hooks of
 * every implementation call them. A deployment that places RadioDevice on another target then
 * creates a hook file that already sees this logic: nothing is written twice.
 *
 * Keep in the implementation files only what really differs (a driver call, a section
 * attribute). Same rules as the hooks: no blocking, no heap. Larger shared code can go into
 * further .c files in this directory instead: they are compiled into every implementation
 * (see "Sharing logic between implementations" in gen/README.md).
 *
 * Example, called from a handler of each implementation:
 *
 *     static inline void radiodevice_count(RadioDevice *self)
 *     {
 *         RadioDevice_state_of(self)->reserved++;
 *     }
 */
#include "RadioDevice.h"

#endif /* RADIODEVICE_LOGIC_H */
