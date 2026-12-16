"""README, mapping, platform note, traceability starter, wording rules and the 'native' case."""
from __future__ import annotations

import csv
import io
import json
import re
import subprocess
import sys

import pytest

from wf import compiler
from wf.generators import sca

# The only places where the three words may appear, by exact text. Everything else must
# avoid them: the output is SCA-targeting and nothing more is claimed.
WHITELIST = (
    "Nothing in this directory is SCA compliant, conformant or certified.",   # the explicit negation
    'type="sca_non_compliant"',            # SPD attribute, deliberately negative
    'aepcompliance="aep_non_compliant"',   # SPD attribute, deliberately negative
    "`sca_non_compliant`",                 # README naming those two values
    "`aep_non_compliant`",
)
FORBIDDEN = re.compile(r"compliant|conformant|certified", re.I)

TRACE_COLUMNS = ["family", "capability", "sca_interface_or_descriptor", "applies_to", "realised_by",
                 "responsibility", "official_tag", "applicability", "status", "evidence"]
REQUIRED_FAMILIES = {"component_identification", "port_connection", "lifecycle_initialize_release",
                     "start_stop_control", "property_configure_query", "testable_interface", "descriptors",
                     "core_framework_registration", "operating_environment", "logging_events"}


def scrub(text: str) -> str:
    for allowed in WHITELIST:
        text = text.replace(allowed, "")
    return text


def test_restricted_words_only_in_whitelisted_negations(files):
    for name, text in files.items():
        match = FORBIDDEN.search(scrub(text))
        assert match is None, f"{name}: '{match.group(0)}' near: {scrub(text)[max(0, match.start() - 60):match.end() + 60]!r}"


def test_whitelist_check_is_not_vacuous():
    assert FORBIDDEN.search(scrub("this is SCA compliant"))
    assert FORBIDDEN.search(scrub("Certified by nobody"))
    assert FORBIDDEN.search(scrub('type="sca_compliant"'))
    assert not FORBIDDEN.search(scrub("Nothing in this directory is SCA compliant, conformant or certified."))


def test_every_document_states_its_status(files):
    for name in ("README.md", "sca_mapping.md", "platform.md", "traceability.md"):
        text = files[name]
        assert "SCA-targeting" in text
        assert "NOT validated against the official SCA 4.1 DTDs" in text
        assert "Nothing in this directory is SCA compliant, conformant or certified." in text
    for name in ("README.md", "sca_mapping.md", "platform.md"):
        assert "## Status and limits" in files[name]
        assert "not a standardised SCA transfer mechanism" in files[name].replace("They are not", "not")


def test_readme_lists_every_generated_file(ir, files):
    readme = files["README.md"]
    for name in files:
        assert f"`{name}`" in readme, f"README does not list {name}"
    assert ir["model_digest"] in readme and ir["ir_digest"] in readme
    assert "What is uncertain relative to the official SCA 4.1 files" in readme
    for topic in ("DOCTYPE", "corbaversion", "componenttype", "kindtype", "findcomponent/namingservice",
                  "hostcollocation", "devicemanagersoftpkg", "platform deployment", "CF_base.idl",
                  "WF_SCA_DTD_DIR", "not the standard CORBA C++ mapping", "wf_sca_adapters"):
        assert topic in readme.replace("It is not the standard", "not the standard"), topic
    if ir["board"]["qualification"] == "illustrative":
        assert "Nothing generated for it has run on hardware" in readme


def test_mapping_document_covers_model_and_instances(ir, files):
    text = files["sca_mapping.md"]
    assert f"profile {ir['standard']['profile']}" in text and ir["standard"]["version"] in text
    assert "explicitly NOT a standardised SCA transfer mechanism" in text
    for needle in ("CF::LifeCycle::initialize", "CF::LifeCycle::releaseObject", "CF::ControllableInterface::start",
                   "CF::PropertySet::configure", "CF::TestableInterface::runTest", "connectinterface",
                   "component type `resource`", "component type `device`", "component type `service`",
                   "`simple` property", "one operation", "`i8` has no direct SCA simple type"):
        assert needle in text, needle
    section = text.split("## Instances")[1].split("## Connections")[0]
    rows = [r for r in section.splitlines() if r.startswith("| `")]
    assert len(rows) == len(ir["instances"])
    domains = {d["id"]: d for d in ir["domains"]}
    for inst in ir["instances"]:
        row = next(r for r in rows if r.startswith(f"| `{inst['id']}` |"))
        cells = [c.strip() for c in row.strip("|").split("|")]
        assert cells[1] == f"`{inst['component']}`"
        assert cells[3] == f"{inst['domain']} ({domains[inst['domain']]['kind']})"
        assert cells[4] == domains[inst["domain"]]["os"]
        assert cells[5] == inst["memory_profile"]
        if inst["target_kind"] == "fpga":
            assert "device proxy on CPU domain" in cells[6]
        else:
            assert f"wf_{inst['process']}" in cells[6]
    conn_section = text.split("## Connections")[1].split("## Status and limits")[0]
    for conn in ir["connections"]:
        assert conn_section.count(f"| `{conn['id']}` |") == 1
        assert conn["transport"]["id"] in conn_section


def test_platform_document_explains_fpga_and_rtos(ir, files):
    text = files["platform.md"]
    assert "reached through a device proxy on a CPU domain" in text
    assert "inside the product boundary but are not claimed as independent SCA components" in text
    assert "## Linux and RTOS parts" in text and "## FPGA parts" in text
    for dom in ir["domains"]:
        assert f"| `{dom['id']}` | {dom['kind']} |" in text
    fpga = [i for i in ir["instances"] if i["target_kind"] == "fpga"]
    if fpga:
        for inst in fpga:
            assert f"| `{inst['id']}` | `{inst['component']}` | {inst['kind']} | `{inst['domain']}` | `rpu` |" in text
    else:
        assert "This deployment places no instance in an FPGA domain." in text


def test_traceability_csv_shape_and_coverage(ir, files):
    rows = list(csv.reader(io.StringIO(files["traceability.csv"])))
    assert rows[0] == TRACE_COLUMNS
    body = [dict(zip(TRACE_COLUMNS, r)) for r in rows[1:]]
    assert all(len(r) == len(TRACE_COLUMNS) for r in rows)
    assert len({tuple(r) for r in rows[1:]}) == len(rows) - 1, "duplicate rows"
    assert REQUIRED_FAMILIES <= {r["family"] for r in body}
    comp_ids = {c["id"] for c in ir["components"]}
    for row in body:
        assert row["official_tag"] == "", "official tags are never invented"
        assert row["applicability"] == "UNDETERMINED"
        assert row["status"] == "NOT_RUN"
        assert row["evidence"] == ""
        assert row["responsibility"] in {"generated", "runtime", "user", "external_core_framework"}
        assert row["capability"] and row["sca_interface_or_descriptor"] and row["realised_by"]
        applies = row["applies_to"]
        assert applies in ("assembly", "none") or set(applies.split(";")) <= comp_ids, applies
        assert not re.search(r"\b(SCA|AEP)\d+\b", ",".join(row.values())), "looks like an invented requirement tag"

    def has(family: str, responsibility: str, needle: str) -> bool:
        return any(r["family"] == family and r["responsibility"] == responsibility
                   and (needle in r["realised_by"] or needle in r["capability"]
                        or needle in r["sca_interface_or_descriptor"]) for r in body)

    assert has("lifecycle_initialize_release", "runtime", "wf_app_initialize")
    assert has("lifecycle_initialize_release", "runtime", "wf_app_release")
    assert has("start_stop_control", "runtime", "wf_app_start")
    assert has("start_stop_control", "runtime", "wf_app_stop")
    assert has("property_configure_query", "runtime", "wf_app_configure")
    assert has("property_configure_query", "runtime", "wf_app_query")
    assert has("property_configure_query", "generated", "read-only property is rejected")
    assert has("property_configure_query", "generated", "unknown property id or a wrong type")
    assert has("port_connection", "generated", "connectUsesPorts")
    assert has("port_connection", "runtime", "disconnectPorts")
    assert has("core_framework_registration", "external_core_framework", "registerComponent")
    assert has("operating_environment", "user", "user/<Component>/")
    assert has("operating_environment", "external_core_framework", "transfer mechanism")
    assert has("logging_events", "external_core_framework", "log service")
    assert has("logging_events", "external_core_framework", "event")
    for kind in ("SPD", "SCD", "PRF", "SAD", "DCD"):
        assert any(r["family"] == "descriptors" and r["sca_interface_or_descriptor"] == kind for r in body), kind

    # files named in realised_by under gen/sca exist in this output
    for row in body:
        for path in re.findall(r"gen/sca/([\w./]+\.(?:xml|idl|cpp|hpp))", row["realised_by"]):
            assert path in files, f"{row['capability']}: {path} is not generated"
    software = {i["component"] for i in ir["instances"] if i["target_kind"] != "fpga"}
    for cid in comp_ids:
        mine = [r for r in body if r["applies_to"] == cid]
        assert any(r["realised_by"] == f"gen/sca/{cid}.spd.xml" for r in mine)
        assert any(r["realised_by"] == f"gen/sca/{cid}.prf.xml" for r in mine)
        if cid in software:
            assert any(f"gen/components/{cid}/{cid}_gen.c" in r["realised_by"] for r in mine)
            assert any(f"gen/sca/components/{cid}/{cid}_sca.cpp" in r["realised_by"] for r in mine)
            assert any(r["responsibility"] == "user" and f"{cid}_on_initialize" in r["realised_by"] for r in mine)
        else:
            assert any("gen/fpga" in r["realised_by"] for r in mine)


def test_traceability_guide(files):
    text = files["traceability.md"]
    rows = list(csv.reader(io.StringIO(files["traceability.csv"])))
    assert f"has {len(rows) - 1} rows" in text
    for column in TRACE_COLUMNS:
        assert f"`{column}`" in text
    assert "JTEL" in text
    assert "No tag number in this file was invented" in text
    assert "Nothing is claimed until an independent assessment" in text


def test_markdown_tables_are_well_formed(files):
    for name, text in files.items():
        if not name.endswith(".md"):
            continue
        assert text.endswith("\n") and "\t" not in text
        lines = text.splitlines()
        in_code = False
        for n, line in enumerate(lines):
            if line.startswith("```"):
                in_code = not in_code
            if in_code or not line.startswith("|"):
                continue
            if n == 0 or not lines[n - 1].startswith("|"):
                columns = len(re.findall(r"(?<!\\)\|", line)) - 1
                assert re.fullmatch(r"\|(---\|)+", lines[n + 1]), f"{name}:{n + 2} missing separator"
            assert len(re.findall(r"(?<!\\)\|", line)) - 1 == columns, f"{name}:{n + 1} column count"
        assert not in_code, f"{name}: unterminated code block"


# ------------------------------------------------------------------ native standard
def test_nothing_is_emitted_for_a_native_model(helpers):
    for dep in helpers.DEPLOYMENTS:
        ir = helpers.load_ir(dep, helpers.NATIVE_MODEL)
        assert ir["standard"]["name"] == "native"
        assert sca.plan(ir) == []


def test_fixture_is_the_reference_model_with_another_standard(helpers):
    ref = json.loads(helpers.REF_MODEL.read_text())
    native = json.loads(helpers.NATIVE_MODEL.read_text())
    for key in ("messages", "interfaces", "components", "assembly", "deployments"):
        assert native[key] == ref[key], f"fixture drifted from the reference model in '{key}'"
    assert native["standard"] == {"name": "native"}


def test_plan_ignores_everything_but_the_ir(helpers):
    ir = helpers.load_ir("host_split")
    before = json.dumps(ir, sort_keys=True)
    sca.plan(ir)
    assert json.dumps(ir, sort_keys=True) == before, "plan() must not modify the IR"


# ------------------------------------------------------------------ through the CLI
@pytest.mark.parametrize("model_attr,expect_sca", [("REF_MODEL", True), ("NATIVE_MODEL", False)])
def test_wf_generate_writes_the_sca_tree(helpers, tmp_path, model_attr, expect_sca):
    out = tmp_path / "out"
    cmd = [sys.executable, "-m", "wf", "generate", str(getattr(helpers, model_attr)), "--deployment", "host_split",
           "--backends", "sca", "--out", str(out), "--user-dir", str(tmp_path / "user")]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    sca_dir = out / "gen" / "sca"
    if not expect_sca:
        assert not sca_dir.exists()
        return
    ir, _ = compiler.compile_file(helpers.REF_MODEL, "host_split")
    planned = helpers.plan_files(ir)
    on_disk = {p.relative_to(sca_dir).as_posix(): p.read_text(encoding="utf-8")
               for p in sca_dir.rglob("*") if p.is_file()}
    assert on_disk == planned
    manifest = json.loads((out / "wf-manifest.json").read_text())
    assert {f["backend"] for f in manifest["files"]} == {"sca"}
    assert not (tmp_path / "user").exists() or not any((tmp_path / "user").iterdir())
