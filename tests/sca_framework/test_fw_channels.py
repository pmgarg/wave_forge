"""SCA-REST: several PDD channels per deployment (WP-A remainder; SCA92-SCA96).

A deployment may declare `sca_channels`: channels of the PDD in the precedence order of the ADD, each
with its device and service instances. create() takes the first DEPLOYMENT_CHANNEL alternative that
names a channel holding every device and service the application uses; without DEPLOYMENT_CHANNEL,
the first such channel of the ADD. The model used is a copy of examples/sca_showcase whose host_linux
deployment declares ch_rx_only (no device: it cannot host the application) and then ch_full.
"""
from __future__ import annotations

import json
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from fw_support import REF_MODEL, SHOWCASE_MODEL, build_demo, run_demo, steps
from wf import compiler
from wf.generators import sca
from wf.generators.sca.common import View
from wf.generators.sca.framework.model import FwView

CHANNELS = [{"name": "ch_rx_only", "description": "No device of the waveform.", "devices": []},
            {"name": "ch_full"}]


def variant(root: Path, channels=CHANNELS, deployment: str = "host_linux") -> Path:
    if not SHOWCASE_MODEL.is_file():
        pytest.skip("examples/sca_showcase does not exist")
    target = root / "showcase_channels"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(SHOWCASE_MODEL.parent, target)
    model = json.loads((target / "model.json").read_text(encoding="utf-8"))
    for dep in model["deployments"]:
        if dep["id"] == deployment and channels is not None:
            dep["sca_channels"] = channels
    (target / "model.json").write_text(json.dumps(model, indent=2), encoding="utf-8")
    return target / "model.json"


def compile_variant(tmp_path: Path, channels) -> tuple[dict | None, list[str]]:
    ir, diags = compiler.compile_file(variant(tmp_path, channels), "host_linux")
    return ir, [d.format() for d in diags.items]


@pytest.fixture(scope="module")
def ir(tmp_path_factory):
    found, diags = compile_variant(tmp_path_factory.mktemp("ch_ir"), CHANNELS)
    assert found is not None, diags
    return found


@pytest.fixture(scope="module")
def files(ir):
    return {a.path[len("gen/sca/"):]: a.content for a in sca.plan(ir)}


def one(files: dict[str, str], suffix: str) -> str:
    found = [t for rel, t in files.items() if rel.endswith(suffix) and "/" not in rel]
    assert len(found) == 1, suffix
    return found[0]


# --------------------------------------------------------------------------- model and IR
def test_ir_lists_the_channels_in_order(ir):
    assert [c["name"] for c in ir["sca_channels"]] == ["ch_rx_only", "ch_full"]
    assert ir["sca_channels"][0]["devices"] == []
    assert ir["sca_channels"][1]["devices"] == ["radio"], "omitted devices: every device and service"
    assert ir["sca_channels"][0]["description"] == "No device of the waveform."


def test_ir_without_channels_is_unchanged(tmp_path):
    plain, diags = compile_variant(tmp_path, None)
    assert plain is not None, diags
    assert "sca_channels" not in plain
    fw = FwView(View(plain))
    assert [(c["name"], c["hosts"]) for c in fw.channels] == [("ch_host_linux", True)]


@pytest.mark.parametrize("channels, code, where", [
    ([{"name": "ch_a"}, {"name": "ch_a"}], "E-CHAN-01", "sca_channels/1/name"),
    ([{"name": "ch_a", "devices": ["modem"]}, {"name": "ch_b"}], "E-CHAN-02", "sca_channels/0/devices/0"),
    ([{"name": "ch_a", "devices": ["no_such_instance"]}, {"name": "ch_b"}], "E-CHAN-02", "sca_channels/0/devices/0"),
    ([{"name": "ch_a", "devices": []}], "E-CHAN-03", "sca_channels"),
])
def test_resolve_refuses_bad_channels(tmp_path, channels, code, where):
    found, diags = compile_variant(tmp_path, channels)
    assert found is None
    assert any(code in d and where in d for d in diags), diags


@pytest.mark.parametrize("channels", [
    [],                                                    # minItems 1
    [{"name": "bad name"}],
    [{"name": "1abc"}],
    [{"name": "ch_a", "extra": 1}],                        # additionalProperties
    [{"name": "ch_a", "devices": ["radio", "radio"]}],     # uniqueItems
    [{"name": f"ch_{n}"} for n in range(9)],               # maxItems 8
])
def test_schema_refuses_bad_channel_declarations(tmp_path, channels):
    found, _diags = compile_variant(tmp_path, channels)
    assert found is None, channels


def test_fwview_says_which_channel_hosts(ir):
    fw = FwView(View(ir))
    assert [(c["name"], c["hosts"], c["lacks"]) for c in fw.channels] == [("ch_rx_only", False, ["radio"]),
                                                                          ("ch_full", True, [])]
    assert fw.channel == "ch_rx_only", "the ADD's first preference"


# --------------------------------------------------------------------------- descriptors
def test_pdd_has_every_channel_with_its_devices(ir, files):
    root = ET.fromstring(one(files, ".pdd.xml"))
    channels = root.findall("channel")
    assert [c.get("name") for c in channels] == ["ch_rx_only", "ch_full"]
    refs = {c.get("name"): [r.get("refid") for r in c.iter("deviceref")] for c in channels}
    radio = View(ir).instance_uuid("radio")
    assert refs["ch_rx_only"] and all(r.endswith(("_board_device", "_executable_device")) for r in refs["ch_rx_only"])
    assert refs["ch_full"] == refs["ch_rx_only"] + [radio]
    text = one(files, ".pdd.xml")
    assert "It does not hold radio" in text and "It holds every device and service the application uses" in text


def test_add_lists_the_channels_in_precedence_order(files):
    root = ET.fromstring(one(files, ".add.xml"))
    options = root.findall("deploymentoption")
    assert len(options) == 1
    assert [r.get("refname") for r in options[0].findall("channelref")] == ["ch_rx_only", "ch_full"]
    assert "DEPLOYMENT_CHANNEL" in options[0].findtext("description")


def test_pdd_and_add_are_valid_against_the_dtds(files):
    from test_fw_descriptors import load_dtd
    for suffix, name in ((".pdd.xml", "platformdeployment.4.1.dtd"), (".add.xml", "applicationdeployment.4.1.dtd")):
        etree, dtd = load_dtd(name)
        doc = etree.fromstring(one(files, suffix).encode("utf-8"))
        assert dtd.validate(doc), f"{suffix}: " + "; ".join(str(e) for e in dtd.error_log.filter_from_errors())
    # Not vacuous: a channel name is an XML ID, so two channels of one name are invalid.
    etree, dtd = load_dtd("platformdeployment.4.1.dtd")
    bad = one(files, ".pdd.xml").replace('name="ch_full"', 'name="ch_rx_only"')
    assert not dtd.validate(etree.fromstring(bad.encode("utf-8")))


def test_tables_carry_the_channels_and_whether_they_host(files):
    tables = files["framework/src/framework_tables.cpp"]
    assert 'const char *const k_channels[] = {"ch_rx_only", "ch_full"};' in tables
    assert "const bool k_channel_hosts[] = {false, true};" in tables
    assert re.search(r"k_channels, sizeof k_channels / sizeof k_channels\[0\], k_channel_hosts,", tables)


def test_reference_waveform_keeps_one_channel():
    ir, diags = compiler.compile_file(REF_MODEL, "host_linux")
    assert ir is not None, [d.format() for d in diags.items]
    out = {a.path[len("gen/sca/"):]: a.content for a in sca.plan(ir)}
    assert "const bool k_channel_hosts[] = {true};" in out["framework/src/framework_tables.cpp"]
    pdd = ET.fromstring(one(out, ".pdd.xml"))
    assert [c.get("name") for c in pdd.findall("channel")] == ["ch_host_linux"]


# --------------------------------------------------------------------------- built program
@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("ch_build")
    return build_demo(root, variant(root), "host_linux", strict=True)


def test_demo_uses_the_first_channel_that_can_host(built):
    code, lines, result = run_demo(built["exe"])
    assert code == 0 and result["status"] == "ok", "\n".join(lines[-60:])
    titles = [t for _n, t, ok in steps(lines) if ok]
    assert ("PDD channel(s) in ADD order: ch_rx_only (cannot host), ch_full -> without DEPLOYMENT_CHANNEL "
            "create() uses ch_full") in titles
    assert any(t.startswith("DEPLOYMENT_CHANNEL [ch_rx_only] -> refused") and t.endswith("[ch_rx_only, ch_full] -> "
                                                                                       "ch_full used (SCA95, SCA96)")
               for t in titles), titles
    assert "DEPLOYMENT_CHANNEL forms: string ch_full accepted, empty sequence refused, absent -> ADD channel" in titles
    assert any(t.startswith("ApplicationFactory.create: DEPLOYMENT_CHANNEL [ch_not_in_this_platform, ch_full] -> "
                            "ch_full used") for t in titles)
    assert "- deploymentChannel ch_full: ok (DEPLOYMENT_CHANNEL)" in [line.strip() for line in lines]
    assert result["heap_violations"] == 0
