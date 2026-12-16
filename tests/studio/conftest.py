"""Fixtures for the Studio tests: a service on an ephemeral port over a temporary copy of the reference model."""
from __future__ import annotations

import shutil
import threading
from pathlib import Path

import pytest

from wf import service as studio_service

from studio_support import REFERENCE_MODEL, Client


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
