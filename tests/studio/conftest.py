"""Fixtures for the Studio service tests: a service on an ephemeral port over a temporary copy of the reference model."""
from __future__ import annotations

import http.client
import json
import shutil
import threading
from pathlib import Path

import pytest

from wf import service as studio_service

REPO = Path(__file__).resolve().parents[2]
REFERENCE_MODEL = REPO / "examples" / "ref_waveform" / "model.json"


class Client:
    """A tiny HTTP client that sends exactly the headers a test asks for."""

    def __init__(self, server, model_path: Path) -> None:
        self.server = server
        self.service = server.service
        self.model_path = model_path
        self.host, self.port = server.server_address[0], server.server_address[1]
        self.url = server.url
        self._token: str | None = None

    @property
    def token(self) -> str:
        if self._token is None:
            status, body = self.request("GET", "/api/session")
            assert status == 200
            self._token = body["token"]
        return self._token

    def raw(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
        conn = http.client.HTTPConnection(self.host, self.port, timeout=60)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            merged = {"Host": f"127.0.0.1:{self.port}"}
            merged.update(headers or {})
            if body is not None and "Content-Length" not in merged:
                merged["Content-Length"] = str(len(body))
            for key, value in merged.items():
                if value is not None:
                    conn.putheader(key, value)
            conn.endheaders()
            if body:
                conn.send(body)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def request(self, method: str, path: str, payload=None, headers: dict | None = None, token: bool = True):
        merged = {}
        body = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            merged["Content-Type"] = "application/json"
            if token:
                merged["X-WF-Token"] = self.token
        merged.update(headers or {})
        status, _headers, data = self.raw(method, path, body, merged)
        try:
            return status, json.loads(data)
        except ValueError:
            return status, data

    def post(self, path: str, payload, **kwargs):
        return self.request("POST", path, payload, **kwargs)

    def put(self, path: str, payload, **kwargs):
        return self.request("PUT", path, payload, **kwargs)

    def get(self, path: str, **kwargs):
        return self.request("GET", path, **kwargs)

    def model(self) -> dict:
        return json.loads(self.model_path.read_text(encoding="utf-8"))


@pytest.fixture()
def workdir(tmp_path: Path) -> Path:
    """A waveform directory holding only a copy of the reference model."""
    target = tmp_path / "waveform"
    target.mkdir()
    shutil.copyfile(REFERENCE_MODEL, target / "model.json")
    return target


@pytest.fixture()
def studio(workdir: Path):
    server = studio_service.make_server(workdir / "model.json", host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield Client(server, workdir / "model.json")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def rule_ids(diagnostics: list[dict], severity: str | None = None) -> set[str]:
    return {d["rule_id"] for d in diagnostics if severity is None or d["severity"] == severity}
