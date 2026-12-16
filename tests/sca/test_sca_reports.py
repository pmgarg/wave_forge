"""README, mapping, platform note, traceability starter, wording rules and the 'native' case."""
from __future__ import annotations

import csv
import io
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from wf import compiler
from wf.generators import sca

# The only places where the three words may appear, by exact text. Everything else must
# avoid them: the output is SCA 4.1-aligned and nothing more is claimed.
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
REPO_TESTS = Path(__file__).resolve().parents[1]
REQUIRED_FAMILIES = {"component_identification", "port_connection", "lifecycle_initialize_release",
                     "start_stop_control", "property_configure_query", "testable_interface", "descriptors",
                     "application_management", "core_framework_registration", "operating_environment",
                     "logging_events"}
COVERAGE_STATES = ("Supported", "Partial", "Draft", "Not supported")


def scrub(text: str) -> str:
    for allowed in WHITELIST:
        text = text.replace(allowed, "")
    return text


def test_restricted_words_only_in_whitelisted_negations(any_files):
    for name, text in any_files.items():
        match = FORBIDDEN.search(scrub(text))
        assert match is None, f"{name}: '{match.group(0)}' near: {scrub(text)[max(0, match.start() - 60):match.end() + 60]!r}"


def test_whitelist_check_is_not_vacuous():
    assert FORBIDDEN.search(scrub("this is SCA compliant"))
    assert FORBIDDEN.search(scrub("Certified by nobody"))
    assert FORBIDDEN.search(scrub('type="sca_compliant"'))
    assert not FORBIDDEN.search(scrub("Nothing in this directory is SCA compliant, conformant or certified."))


def test_every_document_states_its_status(any_files):
    files = any_files
    for name in ("README.md", "sca_mapping.md", "platform.md", "traceability.md"):
        text = files[name]
        assert "SCA 4.1-aligned output: draft, unverified against the official files." in text
        assert "NOT validated against the official requirement list" in text
        assert "Nothing in this directory is SCA compliant, conformant or certified." in text
        assert "SCA-compliant" not in text and "SCA compliance" not in text
    for name in ("README.md", "sca_mapping.md", "platform.md"):
        assert "## Status and limits" in files[name]
        assert "not a standardised SCA transfer mechanism" in files[name].replace("They are not", "not")
    for name, text in files.items():
        if name.endswith((".idl", ".hpp")):
            assert "SCA 4.1-aligned" in text or "draft, unverified against the official files" in text, name


def test_readme_lists_every_generated_file(any_ir, any_files):
    ir, files = any_ir, any_files
    readme = files["README.md"]
    for name in files:
        assert f"`{name}`" in readme, f"README does not list {name}"
    assert "`framework/`" in readme and "framework/README.md" in readme
    assert ir["model_digest"] in readme and ir["ir_digest"] in readme
    assert "What is uncertain relative to the official SCA 4.1 files" in readme
    for topic in ("DOCTYPE", "componenttype", "kindtype", "hostcollocation", "devicemanagersoftpkg",
                  "deviceusedbythiscomponentref", "idl/CF_*.idl", "WF_SCA_DTD_DIR",
                  "not the standard CORBA C++ mapping", "wf_sca_adapters", "wf_sca/Raising.hpp",
                  "## Launch model: one static image per process", "`wf_main`",
                  "## Why the SPDs say `sca_non_compliant` and `aep_non_compliant`",
                  "`wf_app_connect`", "`wf_app_component_initialize`", "CF::PortAccessor::InvalidPort"):
        assert topic in readme.replace("It is not the standard", "not the standard").replace(
            "It is \nnot", "not"), topic
    # connect and disconnect are real now: STATICALLY_CONNECTED is only the answer of a process
    # that records a request whose traffic is cut in the sending process
    for line in readme.splitlines():
        if "STATICALLY_CONNECTED" in line:
            assert "sends" in line or "sending" in line, line
    assert "EXTERNAL_core_framework" not in "".join(files.values())
    if ir["board"]["qualification"] == "illustrative":
        assert "Nothing generated for it has run on hardware" in readme


def test_coverage_checklist_is_complete_and_points_at_generated_files(any_ir, any_files, helpers):
    """sca_mapping.md states every item of the checklist as Supported / Partial / Draft /
    Not supported, with the file that implements it."""
    everything = helpers.plan_all_files(any_ir)
    text = any_files["sca_mapping.md"]
    section = text.split("## Coverage checklist")[1].split("## Concepts")[0]
    rows = [[c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
            for line in section.splitlines() if line.startswith("| ") and not line.startswith("| Area")]
    assert len(rows) >= 30
    items = {row[1]: row for row in rows}
    assert len(items) == len(rows), "an item is listed twice"
    for row in rows:
        assert len(row) == 5 and row[2] in COVERAGE_STATES, row
        assert row[3], f"{row[1]}: no implementing file or 'none'"
        if row[2] in ("Supported", "Partial", "Draft"):
            assert row[3] != "none", row
        for path in re.findall(r"`([\w./*<>]+\.(?:idl|hpp|cpp|xml|csv|md))`", row[3]):
            if "<" in path or "*" in path:
                pattern = re.escape(path).replace(r"<Component>", r"\w+").replace(r"<Interface>", r"\w+").replace(r"\*", r"\w+")
                assert any(re.fullmatch(pattern, name) for name in everything), f"{row[1]}: nothing matches {path}"
            else:
                assert path in everything, f"{row[1]}: {path} is not generated"
    state = {name: row[2] for name, row in items.items()}
    for interface in ("ComponentIdentifier", "LifeCycle", "ControllableInterface", "PropertySet"):
        assert next(v for k, v in state.items() if f"`CF::{interface}`" in k) == "Supported"
    assert next(v for k, v in state.items() if "TestableInterface" in k) == "Partial"
    assert next(v for k, v in state.items() if "connectUsesPorts" in k) == "Partial"
    assert next(v for k, v in state.items() if "LoadableInterface" in k) == "Not supported"
    assert next(v for k, v in state.items() if "ExecutableInterface" in k) == "Not supported"
    assert next(v for k, v in state.items() if "structsequence" in k) == "Not supported"
    assert next(v for k, v in state.items() if "transfer mechanism" in k) == "Not supported"
    assert next(v for k, v in state.items() if "requirement tags" in k) == "Not supported"
    for descriptor in ("SPD", "SCD"):
        assert state[descriptor] == "Draft", "descriptors stay Draft until checked against the official DTDs"
    software_device = any(c["kind"] == "device" and any(
        i["component"] == c["id"] and i["target_kind"] != "fpga" for i in any_ir["instances"])
        for c in any_ir["components"])
    capacity = next(v for k, v in state.items() if "CapacityManagement" in k)
    assert capacity == ("Supported" if software_device else "Draft")


def test_mapping_states_the_component_interface_and_the_cpu_domain_correctly(any_ir, any_files):
    """Review 05, S-04 (FIX-SCA): the component interface inherits the six base application interfaces one
    by one; CF::ResourceComponent is not an SCA 4.1 type and is not claimed as supported. A CPU domain is
    a node with its own DCD and ExecutableDevice; hostcollocation only groups instances on one host."""
    text = any_files["sca_mapping.md"]
    section = text.split("## Coverage checklist")[1].split("## Concepts")[0]
    rows = [line for line in section.splitlines() if line.startswith("| ")]
    resource = [r for r in rows if "`CF::ResourceComponent`" in r]
    assert len(resource) == 1 and "| Not supported |" in resource[0] and "not an SCA 4.1 type" in resource[0]
    per_component = [r for r in rows if "Per-component interface" in r]
    assert len(per_component) == 1 and "ResourceComponent" not in per_component[0]
    assert "six base application interfaces one by one" in per_component[0]
    concepts = text.split("## Concepts")[1]
    cpu = [line for line in concepts.splitlines() if line.startswith("| CPU domain of a board")]
    assert len(cpu) == 1 and "a node: `hostcollocation`" not in cpu[0]
    assert "device configuration descriptor" in cpu[0] and "`ExecutableDevice`" in cpu[0]
    assert "`hostcollocation` in the SAD only says that the instances it groups run on one host" in cpu[0]
    assert "a WaveForge-defined composite that is not an SCA 4.1 type" in any_files["README.md"]
    # S-13: the identifier is documented in its SCA77 form.
    assert "`<componentinstantiation id>:<application name>`" in text


def test_mapping_documents_the_lowering_of_request_reply_interfaces(showcase_ir, showcase_files):
    text = showcase_files["sca_mapping.md"]
    section = text.split("## Request/reply and operations interfaces")[1].split("## Instances")[0]
    for src in showcase_ir["source_interfaces"]:
        for op in src["operations"]:
            assert f"`{op['request_interface']}`" in section
            if op.get("reply_interface"):
                assert f"`{op['reply_interface']}`" in section
    for conn in showcase_ir["connections"]:
        low = conn.get("lowered_from")
        if low:
            assert f"`{conn['id']}`" in section and f"| `{low['connection']}` |" in section
    assert "have no IDL file of their own" in section


def test_mapping_document_covers_model_and_instances(ir, files):
    text = files["sca_mapping.md"]
    assert f"profile {ir['standard']['profile']}" in text and ir["standard"]["version"] in text
    assert "explicitly NOT a standardised SCA transfer mechanism" in text
    for needle in ("CF::LifeCycle::initialize", "CF::LifeCycle::releaseObject", "CF::ControllableInterface::start",
                   "CF::PropertySet::configure", "CF::TestableInterface::runTest", "connectinterface",
                   "component type `MANAGEABLE_APPLICATION_COMPONENT`", "component type `DEVICE_COMPONENT`",
                       "component type `MANAGEABLE_SERVICE_COMPONENT`",
                   "`simple` property", "`simplesequence` property", "`struct` property", "one operation",
                   "`i8` has no direct SCA simple type", "CF::CapacityManagement", "CF::ApplicationManager",
                   "deviceusedbythiscomponentref", "`processcollocation`"):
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
    # the table of runtime connections that cross a process boundary lists them a second time
    conn_section = conn_section.split("Runtime connections of this deployment")[0]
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


def test_traceability_csv_shape_and_coverage(ir, files, helpers):
    everything = helpers.plan_all_files(ir)
    rows = list(csv.reader(io.StringIO(files["traceability.csv"])))
    assert rows[0] == TRACE_COLUMNS
    body = [dict(zip(TRACE_COLUMNS, r)) for r in rows[1:]]
    assert all(len(r) == len(TRACE_COLUMNS) for r in rows)
    assert len({tuple(r) for r in rows[1:]}) == len(rows) - 1, "duplicate rows"
    assert REQUIRED_FAMILIES <= {r["family"] for r in body}
    comp_ids = {c["id"] for c in ir["components"]}
    from wf.generators.sca.reports import OFFICIAL_TAGS
    known_tags = {tag for tags in OFFICIAL_TAGS.values() for tag in tags}
    tested = {m.group(1) for path in REPO_TESTS.glob("sca*/test_*.py")
              for m in re.finditer(r"^def (test_\w+)", path.read_text(encoding="utf-8"), re.M)}
    for row in body:
        tags = row["official_tag"].split(";") if row["official_tag"] else []
        assert all(re.fullmatch(r"SCA\d+", tag) and tag in known_tags for tag in tags), row["official_tag"]
        assert len(tags) == len(set(tags))
        assert row["applicability"] == "UNDETERMINED"
        assert row["status"] in ("EXERCISED", "NOT_ASSESSED"), row["status"]
        assert row["evidence"], "every status says why"
        if row["status"] == "EXERCISED":
            assert tags and row["responsibility"] != "external_core_framework"
            for ref in row["evidence"].split("; "):
                path, name = ref.split("::")
                assert (REPO_TESTS.parent / path).is_file() and name in tested, ref
        assert row["responsibility"] in {"generated", "runtime", "user", "external_core_framework"}
        assert row["capability"] and row["sca_interface_or_descriptor"] and row["realised_by"]
        applies = row["applies_to"]
        assert applies in ("assembly", "none") or set(applies.split(";")) <= comp_ids, applies
        others = {k: v for k, v in row.items() if k != "official_tag"}
        assert not re.search(r"\b(SCA|AEP)\d+\b", ",".join(others.values())), "requirement ids only in official_tag"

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
    assert has("property_configure_query", "generated", "read-only or non-configure property is rejected")
    assert has("property_configure_query", "generated", "unknown property id, a wrong type")
    assert has("port_connection", "generated", "connectUsesPorts")
    assert has("port_connection", "runtime", "disconnectPorts")
    assert has("core_framework_registration", "generated", "registerComponent")
    assert has("core_framework_registration", "external_core_framework", "core framework product")
    assert has("application_management", "generated", "CF::ApplicationManager")
    assert has("port_connection", "runtime", "wf_conn_stats.refused")
    assert has("lifecycle_initialize_release", "generated", "wf_app_component_initialize")
    assert has("operating_environment", "user", "user/<Component>/")
    assert has("operating_environment", "external_core_framework", "transfer mechanism")
    assert has("logging_events", "external_core_framework", "log service")
    assert has("logging_events", "external_core_framework", "event")
    for kind in ("SPD", "SCD", "PRF", "SAD", "DCD"):
        assert any(r["family"] == "descriptors" and r["sca_interface_or_descriptor"] == kind for r in body), kind

    # files named in realised_by under gen/sca exist in this output
    for row in body:
        for path in re.findall(r"gen/sca/([\w./]+\.(?:xml|idl|cpp|hpp))", row["realised_by"]):
            assert path in everything, f"{row['capability']}: {path} is not generated"
    software = {i["component"] for i in ir["instances"] if i["target_kind"] != "fpga"}
    for comp in ir["components"]:
        mine = [r for r in body if r["applies_to"] == comp["id"] and r["family"] == "device_management"]
        if comp["kind"] == "device" and comp["id"] in software:
            assert any("allocateCapacity" in r["sca_interface_or_descriptor"] for r in mine)
            assert any("LoadableInterface" in r["sca_interface_or_descriptor"]
                       and r["responsibility"] == "external_core_framework" for r in mine)
        else:
            assert not mine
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
    planned = helpers.plan_all_files(ir)
    on_disk = {p.relative_to(sca_dir).as_posix(): p.read_text(encoding="utf-8")
               for p in sca_dir.rglob("*") if p.is_file()}
    assert on_disk == planned
    manifest = json.loads((out / "wf-manifest.json").read_text())
    assert {f["backend"] for f in manifest["files"]} == {"sca"}
    assert not (tmp_path / "user").exists() or not any((tmp_path / "user").iterdir())
