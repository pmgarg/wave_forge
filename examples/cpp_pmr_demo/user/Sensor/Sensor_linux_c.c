/* Component Sensor, implementation linux_c (linux, memory profile STATIC_ONLY): your logic.
 *
 * Created once by WaveForge for model CppPmrDemo. This file is yours: `wf generate`
 * never overwrites it.
 */
/* The logic is in Sensor_logic.h, shared with the RTOS implementation. */
#include "Sensor.h"
#include "Sensor_logic.h"

wf_status Sensor_on_initialize(Sensor *self)
{
    return sensor_initialize(self);
}

wf_status Sensor_on_start(Sensor *self)
{
    (void)self;
    return WF_OK;
}

wf_status Sensor_on_stop(Sensor *self)
{
    return sensor_stop(self);
}

wf_status Sensor_on_release(Sensor *self)
{
    (void)self;
    return WF_OK;
}

wf_status Sensor_on_configure(Sensor *self, uint32_t prop_index)
{
    return sensor_configure(self, prop_index);
}

void Sensor_on_back(Sensor *self, const Summary *msg)
{
    sensor_back(self, msg);
}

void Sensor_on_timer_tick(Sensor *self, uint64_t now_us)
{
    (void)now_us;
    sensor_tick(self);
}
