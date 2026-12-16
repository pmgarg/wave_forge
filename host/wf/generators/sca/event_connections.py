"""SCA-REST: event-channel connections of the assembly (gap row 56; SCA 4.1 3.1.3.3.2.2.3, SCA88, SCA89).

A model connection of class `event` with the optional field `event_channel` is written in the
domain profile as two connectinterface elements instead of one point-to-point connection:

- `<connection>.supplier`: the producer's uses port -> the channel
  (providesport with `domainfinder type="eventchannel" name="<channel>"`);
- `<connection>.consumer`: the channel -> the consumer's provides port
  (usesport with the same domainfinder).

Each half is written in the descriptor that places its component (the SAD for an application
component, the DCD of the CPU domain for a device or service). The framework facade reads the
halves back from those descriptors (never from the model) and makes them in
ApplicationFactory::create(), creating a channel that does not exist yet, and breaks them in
Application::releaseObject() (templates EventConnections.*.tmpl).

The messages of the connection still travel over the native WaveForge transport the deployment
binds; the channel connection is the SCA push-model registration (PushSupplier, PushConsumer).
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

from wf.generators.sca.xmlw import Element

SUPPLIER, CONSUMER = "supplier", "consumer"


def channel_of(conn: dict) -> str | None:
    """The event channel an SCA connection (View.sca_connections entry) goes through, if any."""
    if conn.get("lowered") or conn.get("class") != "event":
        return None
    return conn["runtime"][0].get("event_channel")


def channel_connections(view) -> list[dict]:
    return [c for c in view.sca_connections() if channel_of(c)]


def halves(view, doc: str) -> list[dict]:
    """The channel halves written in descriptor `doc` ("sad" or a CPU domain id), in model order."""
    out = []
    for conn in channel_connections(view):
        channel = channel_of(conn)
        for role, end in ((SUPPLIER, conn["from"]), (CONSUMER, conn["to"])):
            if view.placed_in.get(end["instance"]) == doc:
                out.append({"id": f"{conn['id']}.{role}", "connection": conn["id"], "role": role,
                            "channel": channel, "instance": end["instance"], "port": end["port"],
                            "messages": conn["messages"]})
    return out


def write(view, node: Element, doc: str) -> None:
    """Append the channel halves of `doc` to its <connections> element."""
    for half in halves(view, doc):
        ref = [("refid", view.instance_uuid(half["instance"]))]
        finder = [("type", "eventchannel"), ("name", half["channel"])]
        if half["role"] == SUPPLIER:
            node.comment(f"{half['connection']} (event, message {', '.join(half['messages'])}): producer "
                         f"{half['instance']}.{half['port']} -> event channel {half['channel']} (SCA88). create() "
                         "connects the PushSupplier and creates the channel if it does not exist (SCA89).")
        else:
            node.comment(f"{half['connection']} (event): event channel {half['channel']} -> consumer "
                         f"{half['instance']}.{half['port']} (SCA88); the PushConsumer is connected by create() "
                         "and disconnected by releaseObject().")
        ci = node.add("connectinterface", [("id", half["id"])])
        uses = ci.add("usesport")
        provides = ci.add("providesport")
        if half["role"] == SUPPLIER:
            uses.add("identifier", text=half["port"])
            uses.add("componentinstantiationref", ref)
            provides.add("identifier", text=half["channel"])
            provides.add("domainfinder", finder)
        else:
            uses.add("identifier", text=half["channel"])
            uses.add("domainfinder", finder)
            provides.add("identifier", text=half["port"])
            provides.add("componentinstantiationref", ref)


def read(text: str | None, doc: str) -> list[dict]:
    """The channel halves of one assembly descriptor's text (SAD or DCD), as the facade's tables need them."""
    if not text:
        return []
    try:
        root = ET.fromstring(text.encode("utf-8"))
    except ET.ParseError:
        return []
    out = []
    for ci in root.iter("connectinterface"):
        uses, provides = ci.find("usesport"), ci.find("providesport")
        if uses is None or provides is None:
            continue
        for role, finder_end, comp_end in ((SUPPLIER, provides, uses), (CONSUMER, uses, provides)):
            finder = finder_end.find("domainfinder")
            ref = comp_end.find("componentinstantiationref")
            if finder is None or finder.get("type") != "eventchannel" or ref is None:
                continue
            out.append({"id": ci.get("id") or "", "role": role, "channel": finder.get("name") or "",
                        "instance": ref.get("refid") or "", "port": (comp_end.findtext("identifier") or "").strip(),
                        "doc": doc})
    return out
