"""SCA-FINAL (S-06): the DCD's domainmanager is a mechanism of D-1 1.11.1.6 that the facade implements.

The DCDs write type resolve_initial_reference and the domain's name; DomainRegistration.cpp holds the
same values, read from the DCDs; the demo steps are checked in test_fw_demo.py (SEQUENCE).
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import pytest

from fw_support import REF_MODEL, SHOWCASE_MODEL, plan_files


@pytest.mark.parametrize("model,deployment", [(REF_MODEL, "host_linux"), (REF_MODEL, "host_split"),
                                              (SHOWCASE_MODEL, "host_linux")])
def test_the_dcd_domainmanager_and_the_facade_table_agree(model, deployment):
    files = plan_files(model, deployment)
    dcds = {name: ET.fromstring(text) for name, text in files.items() if name.endswith(".dcd.xml")}
    assert dcds
    source = files["framework/src/DomainRegistration.cpp"]
    for name, root in dcds.items():
        manager = root.find("domainmanager")
        assert manager.get("type") == "resolve_initial_reference"
        dmd = next(ET.fromstring(t) for n, t in files.items() if n.endswith(".dmd.xml"))
        assert manager.get("name") == dmd.get("name"), "the initial reference is the DMD's domain name"
        row = f'{{"{root.get("id")}", "{name}", "resolve_initial_reference", "{manager.get("name")}"}}'
        assert row in source, row
    header = files["framework/include/wf_sca/DomainRegistration.hpp"]
    assert "NOT_SUPPORTED" in header and "class InitialReferences" in header
    assert re.search(r"src/DomainRegistration\.cpp", files["framework/CMakeLists.txt"])
    assert not [n for n, t in files.items() if 'type="in_process"' in t or "wf.instance" in t]
