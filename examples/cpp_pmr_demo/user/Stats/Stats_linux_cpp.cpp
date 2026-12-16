/* Component Stats, implementation linux_cpp (linux, C++ class API, memory profile NO_HEAP): your logic.
 *
 * Created once by WaveForge for model CppPmrDemo. This file is yours: `wf generate`
 * never overwrites it.
 */
/* The logic is in Stats_logic.hpp, shared with the other implementation. One object of this
 * class exists per instance; its std::pmr containers live on the static arena of the
 * instance (memory.pmr_bytes in the model). */
#include "Stats.hpp"
#include "Stats_logic.hpp"

class Stats_linux_cpp final : public StatsLogic {
public:
    using StatsLogic::StatsLogic;
};

STATS_COMPONENT(Stats_linux_cpp);
