"""WP-G (follow-up of WP-A and WP-B): DomainInstallation records and events.

installApplication / uninstallApplication of the facade's DomainManager write an ADMINISTRATIVE_EVENT
log record (SCA114, SCA123) and send a ComponentChangeEventType ADDED / REMOVED of the
ApplicationFactoryComponent on ODM_Channel (SCA116, SCA125). A refused install writes a FAILURE_ALARM
record (SCA115); an unknown file name gives "installApplication::invalid file is <name>" (SCA119).
"""
from __future__ import annotations

import re

import pytest

from fw_support import SHOWCASE_MODEL, build_demo, plan_files, run_demo, steps


@pytest.fixture(scope="module")
def files():
    if not SHOWCASE_MODEL.is_file():
        pytest.skip("examples/sca_showcase does not exist")
    return plan_files(SHOWCASE_MODEL, "host_linux")


def test_installation_hooks_are_generated(files):
    framework = files["framework/src/Framework.cpp"]
    assert framework.count("events::applicationInstallation(") == 2
    assert "events::applicationInstallationFailed(" in framework
    header = files["framework/include/wf_sca/Events.hpp"]
    assert "void applicationInstallation(" in header and "void applicationInstallationFailed(" in header
    demo = files["framework/demo/sca_demo.cpp"]
    assert demo.count("wpg_installation(") == 2
    assert "void wpg_installation(" in files["framework/demo/sca_demo_events.inc"]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    if not SHOWCASE_MODEL.is_file():
        pytest.skip("examples/sca_showcase does not exist")
    plan_files(SHOWCASE_MODEL, "host_linux")
    return build_demo(tmp_path_factory.mktemp("fw_install_events"), SHOWCASE_MODEL, "host_linux", strict=True)


INSTALL = (r"installApplication: ODM_Channel ComponentChangeEventType ADDED (\S+), 1 ADMINISTRATIVE_EVENT record, "
           r"refused install: 1 FAILURE_ALARM")
UNINSTALL = r"uninstallApplication: ODM_Channel ComponentChangeEventType REMOVED (\S+), 1 ADMINISTRATIVE_EVENT record"


def _find(found, pattern):
    hits = [(t, ok) for _n, t, ok in found if re.search(pattern, t)]
    assert len(hits) == 1, f"{pattern!r}:\n" + "\n".join(f"{t} {'OK' if ok else 'FAILED'}" for _n, t, ok in found)
    return hits[0]


def test_demo_shows_install_and_uninstall_events(built):
    code, lines, result = run_demo(built["exe"], "--quiet")
    assert code == 0, "\n".join(lines[-40:])
    found = steps(lines)
    texts = [t for _n, t, _ok in found]
    install, ok = _find(found, INSTALL)
    assert ok, install
    uninstall, ok = _find(found, UNINSTALL)
    assert ok, uninstall
    assert re.search(INSTALL, install).group(1) == re.search(UNINSTALL, uninstall).group(1)
    assert texts.index(install) < texts.index(uninstall)
    assert result["heap_guard"] is True and result["heap_violations"] == 0


def test_failed_create_still_uninstalls_with_an_event(built):
    code, lines, result = run_demo(built["exe"], "--quiet", "--fail-initialize", "modem")
    assert code == 1
    _text, ok = _find(steps(lines), UNINSTALL)
    assert ok
    assert result["heap_violations"] == 0
