"""SCA-REST: several PDD channels per deployment (WP-A remainder; SCA92-SCA96).

A deployment may declare `sca_channels` (model schema): PDD channels in the precedence order of the
ADD, each with its device and service instances. FwView.channels (model.py) says for each one
whether it holds every device and service an application component is connected to (`hosts`).
The PDD has one channel element per channel, the ADD one channelref per channel in order, and the
facade's tables (code.py factory_tables) carry the names and the `hosts` flags:

  deploymentChannelAccepted   a DEPLOYMENT_CHANNEL alternative is used only when it names a channel
                              that hosts; others are skipped in order (SCA95, SCA96)
  addChannel()                without DEPLOYMENT_CHANNEL, the first hosting channel in ADD order
                              (SCA92, SCA95); none: create() refuses with CREATE_APPLICATION_ERROR

DEMO_TEXT is spliced into framework/demo/sca_demo_screst.inc (event_conns.demo_plan).
"""
from __future__ import annotations

DEMO_TEXT = r"""
// ---- SCA-REST: the channels of the PDD in ADD precedence order (SCA92-SCA96) ----
namespace screst_ch {

const char *g_alternatives[2];
CF::DataType g_property[1];

CF::Properties alternatives(const char *first, const char *second) {
    g_alternatives[0] = first;
    g_alternatives[1] = second;
    CF::DataType &item = g_property[0];
    item = CF::DataType{};
    item.id = CF::DEPLOYMENT_CHANNEL_ID;
    item.type = CF::PropertyType::SEQUENCE;
    item.data = g_alternatives;
    item.bytes = (second != nullptr ? 2 : 1) * sizeof(const char *);
    return {g_property, 1, 1};
}

}  // namespace screst_ch

// Before create(): which channel create() would use without DEPLOYMENT_CHANNEL (the ADD's order),
// and that an alternative naming a channel that cannot host the application is skipped.
void screst_channels() {
    const fw::ComponentFactoryTables &t = fw::componentFactoryTables();
    const char *add = fw::addChannel();
    const char *first_hosting = nullptr;
    const char *first_not_hosting = nullptr;
    char names[200] = "";
    for (std::size_t i = 0; i < t.channelCount; i++) {
        const bool hosts = t.channelHosts == nullptr || t.channelHosts[i];
        if (hosts && first_hosting == nullptr) {
            first_hosting = t.channels[i];
        }
        if (!hosts && first_not_hosting == nullptr) {
            first_not_hosting = t.channels[i];
        }
        const std::size_t used = std::strlen(names);
        (void)std::snprintf(names + used, sizeof names - used, "%s%s%s", i ? ", " : "", t.channels[i],
                            hosts ? "" : " (cannot host)");
    }
    step(add != nullptr && add == first_hosting, "PDD channel(s) in ADD order: %s -> without DEPLOYMENT_CHANNEL "
         "create() uses %s", names, add != nullptr ? add : "none");
    if (first_not_hosting == nullptr) {
        return;
    }
    const char *rejected = nullptr;
    const char *selected = nullptr;
    const bool alone = fw::deploymentChannelAccepted(screst_ch::alternatives(first_not_hosting, nullptr), rejected,
                                                     selected);
    const bool refused = !alone && rejected != nullptr && std::strcmp(rejected, first_not_hosting) == 0;
    const bool next = fw::deploymentChannelAccepted(screst_ch::alternatives(first_not_hosting, first_hosting), rejected,
                                                    selected) && selected == first_hosting;
    step(refused && next, "DEPLOYMENT_CHANNEL [%s] -> refused (it does not hold every device the application uses); "
         "[%s, %s] -> %s used (SCA95, SCA96)", first_not_hosting, first_not_hosting, first_hosting,
         selected != nullptr ? selected : "none");
}
"""
