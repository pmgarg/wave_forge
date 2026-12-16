"""Helpers shared by the agent-layer tests (kept out of conftest so they can be imported by name)."""
from __future__ import annotations

import copy
import json

from wf.paths import repo_root

REF = repo_root() / "examples" / "ref_waveform" / "model.json"


def dep_of(model: dict, dep_id: str) -> dict:
    return next(d for d in model["deployments"] if d["id"] == dep_id)


def impl_of(model: dict, comp_id: str, impl_id: str) -> dict:
    comp = next(c for c in model["components"] if c["id"] == comp_id)
    return next(i for i in comp["implementations"] if i["id"] == impl_id)


def conn_of(model: dict, conn_id: str) -> dict:
    return next(c for c in model["assembly"]["connections"] if c["id"] == conn_id)


def binding_of(model: dict, dep_id: str, conn_id: str) -> dict:
    return next(b for b in dep_of(model, dep_id)["bindings"] if b["connection"] == conn_id)


def clone(model: dict) -> dict:
    return copy.deepcopy(model)


def load(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def rule_ids(findings) -> list[str]:
    return [f.rule_id if hasattr(f, "rule_id") else f["rule_id"] for f in findings]


def by_rule(findings, rule_id: str) -> list:
    return [f for f in findings if (f.rule_id if hasattr(f, "rule_id") else f["rule_id"]) == rule_id]


class _LocalServer:
    """A loopback HTTP server for provider tests: records what it receives, never leaves the machine."""

    def __init__(self) -> None:
        import http.server
        import threading
        outer = self
        self.requests: list[dict] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:     # keep the test output quiet
                pass

            def _answer(self, code: int, payload: dict, headers: dict | None = None) -> None:
                data = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

            def _handle(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw) if raw else None
                except ValueError:
                    body = raw.decode("utf-8", errors="replace")
                outer.requests.append({"method": self.command, "path": self.path, "body": body,
                                       "headers": {k.lower(): v for k, v in self.headers.items()}})
                if self.path.startswith("/redirect/"):
                    code = int(self.path.split("/")[2])
                    self._answer(code, {"moved": True}, {"Location": f"http://127.0.0.1:{outer.port}/target"})
                elif self.path == "/unauthorized":
                    self._answer(401, {"type": "error", "error": {"type": "authentication_error",
                                                                  "message": "invalid x-api-key"}})
                elif self.path in outer.replies:
                    self._answer(200, outer.replies[self.path])
                else:
                    self._answer(200, {"ok": True})

            do_POST = _handle
            do_GET = _handle

        self.replies: dict[str, dict] = {}
        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def paths(self) -> list[str]:
        return [r["path"] for r in self.requests]

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


def local_server() -> _LocalServer:
    return _LocalServer()


REF_MODEL = repo_root() / "examples" / "ref_waveform" / "model.json"
SHOWCASE = repo_root() / "examples" / "sca_showcase" / "model.json"
LOWERING_FIXTURE = repo_root() / "tests" / "core" / "fixtures" / "lowering_waveform"


def new_shapes(ref: dict) -> dict:
    """The reference model extended with the SCA-completion shapes, on the host_linux deployment only.

    Adds string, struct and sequence properties, an allocation-kind property, a request_reply
    interface (mac -> phy) and an operations interface (app -> mac) with handlers written for the
    lowered port ids, as the loader expects.
    """
    m = copy.deepcopy(ref)
    m["messages"] += [
        {"id": "TuneReq", "version": "1.0.0", "fields": [{"id": "corr", "type": "u16"}, {"id": "freq_hz", "type": "u64"}]},
        {"id": "TuneAck", "version": "1.0.0", "fields": [{"id": "corr", "type": "u16"}, {"id": "ok", "type": "bool"}]},
        {"id": "SlotReq", "version": "1.0.0", "fields": [{"id": "corr", "type": "u16"}, {"id": "slot", "type": "u8"}]},
        {"id": "SlotAck", "version": "1.0.0", "fields": [{"id": "corr", "type": "u16"}]},
        {"id": "FlushCmd", "version": "1.0.0", "fields": [{"id": "what", "type": "u8"}]}]
    m["interfaces"] += [
        {"id": "RadioControl", "version": "1.0.0", "style": "request_reply", "request": "TuneReq", "reply": "TuneAck"},
        {"id": "MacMgmt", "version": "1.0.0", "style": "operations",
         "operations": [{"id": "set_slot", "request": "SlotReq", "reply": "SlotAck"},
                        {"id": "flush", "request": "FlushCmd"}]}]
    comps = {c["id"]: c for c in m["components"]}
    app, mac, phy = comps["AppSource"], comps["MacScheduler"], comps["PhyLoopback"]
    app["ports"] += [{"id": "mgmt", "direction": "uses", "interface": "MacMgmt"}]
    mac["ports"] += [{"id": "mgmt", "direction": "provides", "interface": "MacMgmt"},
                     {"id": "radio", "direction": "uses", "interface": "RadioControl"}]
    phy["ports"] += [{"id": "ctl", "direction": "provides", "interface": "RadioControl"}]
    app["properties"] += [
        {"id": "waveform_name", "type": "string", "max_length": 31, "default": "demo", "access": "readwrite"},
        {"id": "channel", "type": "struct", "access": "readwrite",
         "fields": [{"id": "freq_hz", "type": "u64", "default": 2400000000},
                    {"id": "label", "type": "string", "max_length": 15, "default": "ch0"}]},
        {"id": "hop_set", "type": "sequence", "elem": "u32", "max_count": 16, "default": [1, 2, 3], "access": "readwrite"}]
    for comp, ports in ((app, ["mgmt_set_slot_reply"]), (mac, ["mgmt_set_slot", "mgmt_flush", "radio_call_reply"]),
                        (phy, ["ctl_call"])):
        for impl in comp["implementations"]:
            if impl["target_kind"] != "fpga":
                impl["handlers"] += [{"port": p, "context": impl["contexts"][0]["id"]} for p in ports]
    m["assembly"]["connections"] += [
        {"id": "c_mgmt", "from": "app.mgmt", "to": "mac.mgmt", "class": "control", "queue_depth": 4, "overflow": "drop_new"},
        {"id": "c_radio", "from": "mac.radio", "to": "phy.ctl", "class": "control", "queue_depth": 4, "overflow": "drop_new"}]
    m["deployments"] = [d for d in m["deployments"] if d["id"] == "host_linux"]
    m["deployments"][0]["bindings"] += [{"connection": "c_mgmt", "transport": "local_queue"},
                                        {"connection": "c_radio", "transport": "local_queue"}]
    return m


def approve(kernel, proposal_id: str, by: str = "Reviewer", source: str | None = None) -> dict:
    """What `wf agent apply --approve` and the Studio's Apply button do first (WF-SEC-06): record a human
    approval bound to the proposal's current content."""
    from wf.agent import approvals
    return approvals.grant(kernel.project, kernel.proposals.load(proposal_id), by,
                           source or getattr(kernel, "approval_source", None) or "cli")
