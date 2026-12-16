"""WINNF-TIME2: the model type ``time`` in the sca and sca_corba backends.

A message field of type time becomes an IDL struct with the members of wf_time; a time property
is a PRF struct of four simples (the lowered form). The descriptors stay valid against the
SCA 4.1 DTDs and the IDL parses with omniidl.
"""
from __future__ import annotations

import io
import re
import subprocess
from pathlib import Path

import pytest
from lxml import etree

from wf.generators import sca_corba
from wf.paths import repo_root

TIME_MODEL = repo_root() / "tests" / "native" / "fixtures" / "time_type" / "model.json"


@pytest.fixture(params=("one", "split"))
def time_ir(request, helpers) -> dict:
    return helpers.load_ir(request.param, TIME_MODEL)


def test_a_time_field_is_an_idl_struct_with_the_members_of_wf_time(time_ir, helpers):
    files = helpers.plan_files(time_ir)
    text = re.sub(r"//[^\n]*", "", files["idl/StampPush.idl"])
    member = re.search(r"struct Stamp_at_time \{(.*?)\};", text, re.S)
    assert member, text
    assert [line.split() for line in member.group(1).strip().splitlines()] == [
        ["long", "long", "ns;"], ["unsigned", "long", "uncertainty_ns;"],
        ["unsigned", "short", "tb;"], ["unsigned", "short", "flags;"]]
    stamp = re.search(r"struct Stamp \{(.*?)\};", text, re.S).group(1)
    assert re.search(r"\bStamp_at_time at;", stamp)
    # the time struct is declared before the message and inside the guard of the message
    guard = text.index("#ifndef WF_SCA_TIMETYPE_STAMP_STRUCT")
    assert guard < text.index("struct Stamp_at_time") < text.index("struct Stamp {")


def test_a_time_field_name_does_not_collide(helpers, tmp_path):
    """A field named like the generated struct gets another member name; the IDL stays valid."""
    ir = helpers.load_ir("one", TIME_MODEL)
    ir["messages"][0]["fields"].append({"id": "stamp_AT_time", "type": "u8", "c_type": "uint8_t",
                                        "wire_max_bytes": 1})
    files = helpers.plan_files(ir)
    text = re.sub(r"//[^\n]*", "", files["idl/StampPush.idl"])
    stamp = re.search(r"struct Stamp \{(.*?)\};", text, re.S).group(1)
    names = re.findall(r"(\w+);", stamp)
    assert names[:3] == ["seq", "at", "mark"] and names[3].lower() != "stamp_at_time", names
    _check_idl({"idl/StampPush.idl": files["idl/StampPush.idl"]}, helpers, tmp_path)


def _omniidl() -> list[str]:
    import shutil
    script = shutil.which("omniidl")
    if script is None:
        pytest.skip("omniidl is not installed")
    first = Path(script).read_text(errors="replace").splitlines()[0]
    match = re.match(r"#!\s*(\S+)", first)
    candidates = [[match.group(1), script]] if match and shutil.which(match.group(1)) else [[script]]
    candidates += [[py, script] for py in ("python3.12", "python3") if shutil.which(py)]
    for cmd in candidates:
        if subprocess.run([*cmd, "-V"], capture_output=True, text=True, timeout=60).returncode == 0:
            return cmd
    pytest.skip("omniidl is installed but does not run with any Python found")


def test_the_idl_parses(time_ir, helpers, tmp_path):
    _check_idl({n: t for n, t in helpers.plan_files(time_ir).items() if n.endswith(".idl")}, helpers, tmp_path)


def _check_idl(files: dict[str, str], helpers, tmp_path: Path) -> None:
    cmd = _omniidl()
    root = helpers.write_tree(files, tmp_path)
    sources = sorted(root.rglob("*.idl"))
    includes = [a for d in sorted({s.parent for s in sources}) for a in ("-I", str(d))]
    for source in sources:
        proc = subprocess.run([*cmd, *includes, "-nf", str(source)], capture_output=True, text=True, timeout=120)
        errors = [line for line in proc.stderr.splitlines() if "Warning: No back-ends" not in line]
        assert proc.returncode == 0 and not errors, f"{source.name}:\n" + "\n".join(errors)


def test_a_time_property_is_a_prf_struct_of_four_simples(helpers):
    files = helpers.plan_files(helpers.load_ir("one", TIME_MODEL))
    prf = etree.fromstring(files["Stamper.prf.xml"].encode())
    epoch = prf.find("struct[@id='epoch']")
    assert epoch is not None
    simples = [(s.get("id"), s.get("type"), s.findtext("value")) for s in epoch.findall("simple")]
    # SCA 4.1 PRF simple types have no 64-bit integer: ns is declared long (see the description)
    assert simples == [("epoch.ns", "long", "123456789"), ("epoch.uncertainty_ns", "ulong", "1000"),
                       ("epoch.tb", "ushort", "2"), ("epoch.flags", "ushort", "0")]


def test_the_descriptors_validate_against_the_dtds(time_ir, helpers):
    directory = helpers.dtd_dir()
    if directory is None:
        pytest.skip("no SCA 4.1 DTD directory")
    checked = 0
    for name, text in helpers.plan_files(time_ir).items():
        if "/" in name or not name.endswith(".xml"):
            continue
        root = etree.fromstring(text.encode())
        dtd_file = directory / helpers.DTD_OF_ROOT[root.tag]
        if not dtd_file.is_file():
            continue
        dtd = etree.DTD(io.StringIO(helpers.dtd_text(dtd_file)))
        assert dtd.validate(root), f"{name}: {[str(e) for e in dtd.error_log][:5]}"
        checked += 1
    assert checked > 0


def test_sca_corba_lays_out_the_time_property(helpers):
    files = {a.path: a.content for a in sca_corba.plan(helpers.load_ir("one", TIME_MODEL))}
    layouts = files["gen/sca_corba/src/property_layouts.cpp"]
    rows = re.search(r"k_fields_Stamper_epoch\[\] = \{(.*?)\};", layouts, re.S).group(1)
    assert [r.split(",")[1:4] for r in re.findall(r"\{([^{}]*)\}", rows)] == [
        [" WF_T_I64", " 0u", " 8u"], [" WF_T_U32", " 8u", " 4u"], [" WF_T_U16", " 12u", " 2u"],
        [" WF_T_U16", " 14u", " 2u"]]
