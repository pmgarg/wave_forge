# SCA-REST: remaining non-hardware SCA 4.1 gaps

Status: work in progress (updated as items are done). SCA 4.1-aligned design work; nothing here
is assessed. Requirement ids are from the official SCA 4.1 text (third_party/sca41-official,
git-ignored); no text of it is copied here.

## 1. SAD/DCD event-channel connections (row 56; SCA88, SCA89): implemented

- Model: optional connection field `event_channel` (an id, e.g. `IDM_Channel`, `ODM_Channel` or an
  application channel name), only with `class: "event"` (new error E-PORT-05 otherwise). The IR
  connection carries it; the native output does not change.
- Descriptors (`host/wf/generators/sca/event_connections.py`, hook in `descriptors._connections`):
  such a connection is written as two `connectinterface` halves instead of one point-to-point
  connection: `<id>.supplier` (producer uses port -> `providesport` with
  `domainfinder type="eventchannel" name="<channel>"`) in the descriptor that places the producer,
  `<id>.consumer` (`usesport` with the finder -> consumer provides port) in the descriptor that
  places the consumer (SAD for application components, DCD of the CPU domain for platform ones).
  Valid against the official softwareassembly / deviceconfiguration DTDs.
- Facade (`framework/event_conns.py`, `EventConnections.hpp/.cpp`): the table is read back from the
  generated SAD and DCDs. `ApplicationFactory::create()` calls `eventconn::connectAll` after the port
  connections and before the execution contexts: a channel that does not exist yet is created
  (SCA89), a producer half is a PushSupplier, a consumer half a PushConsumer of the runtime's static
  channel (SCA88). A failure refuses create() with CREATE_APPLICATION_ERROR and rolls back.
  `Application` teardown (releaseObject, failed create) calls `eventconn::disconnectAll` first.
- sca_demo: `create: N event-channel connection(s) of the SAD/DCDs made, M channel(s) created; push
  reached k/k consumer(s)` and `releaseObject: the event-channel connections of create() are broken`;
  a model without channel connections shows `create: no event-channel connection in the SAD or DCDs`.
- The messages still travel over the native transport the deployment binds; the channel connection
  is the push-model registration. Halves of components in another process (host_split) are in the
  table with `local=false` and are not made by this process.
