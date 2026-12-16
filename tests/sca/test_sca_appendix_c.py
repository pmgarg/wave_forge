"""SCA-FINAL (review 05, S-10): the list of the SCA 4.1 Appendix C declarations in gen/sca.

`gen/sca/appendix_c_coverage.md` names every declaration of the official Appendix C IDL with its
status (generated, with its file; not generated, with the reason) and the WaveForge composites.
The committed list of names (wf.generators.sca.appendix_c.APPENDIX_C) is checked here against the
IDL set the test can find: the official IDL (WF_SCA_OFFICIAL_DIR or third_party/sca41-official/idl,
git-ignored) or else the third-party copy (third_party/sca41/idl/CF, git-ignored). Without either
those tests skip; the tests of the generated file itself always run.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from wf.generators.sca import appendix_c
from wf.paths import repo_root

OMNIIDL_BACK_END = repo_root() / "tests" / "sca_corba" / "omniidl_be"
COPY_DIR = repo_root() / "third_party" / "sca41" / "idl" / "CF"
# Files of the third-party copy that are not in the official Appendix C IDL (they define WaveForge-like
# composites, port types and extra types); the copy's other files carry the Appendix C declarations.
COPY_EXTRA_FILES = {"AdditionalTypes.idl", "AggregateDevices.idl", "Component.idl", "DeviceComponent.idl",
                    "NegotiablePort.idl", "Port.idl", "QueryablePort.idl", "UTCTime.idl"}


def official_idl_dir() -> Path | None:
    env = os.environ.get("WF_SCA_OFFICIAL_DIR")
    candidates = [Path(env) / "idl", Path(env)] if env else []
    candidates.append(repo_root() / "third_party" / "sca41-official" / "idl")
    for path in candidates:
        if (path / "CF.idl").is_file():
            return path
    return None


def idl_set() -> tuple[str, list[Path]] | None:
    """(which copy, the IDL files that hold the Appendix C declarations), or None."""
    official = official_idl_dir()
    if official is not None:
        return "official", sorted(p for p in official.glob("*.idl")
                                  if "template <" not in p.read_text(encoding="utf-8", errors="replace"))
    if (COPY_DIR / "CF.idl").is_file():
        return "third-party copy", sorted(p for p in COPY_DIR.glob("*.idl") if p.name not in COPY_EXTRA_FILES)
    return None


def scanned(files: list[Path]) -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    for path in files:
        out |= set(appendix_c.idl_declarations(path.read_text(encoding="utf-8", errors="replace")))
    return out


def omniidl_command() -> list[str] | None:
    """omniidl, run by the Python version its compiled module was built for (see tests/sca_corba)."""
    exe = shutil.which("omniidl")
    if exe is None:
        return None
    for cmd in [[exe]] + [[py, exe] for name in ("python3.12", "python3.11", "python3.10", "python3.13")
                          if (py := shutil.which(name))]:
        try:
            if subprocess.run(cmd + ["-V"], capture_output=True, timeout=60).returncode == 0:
                return cmd
        except OSError:
            continue
    return None


def signatures(cmd: list[str], files: list[Path], includes: list[Path]) -> set[str]:
    lines: set[str] = set()
    for idl in files:
        run = subprocess.run(cmd + ["-p", str(OMNIIDL_BACK_END), "-b", "wf_signatures",
                                    *[f"-I{d}" for d in includes], str(idl)],
                             capture_output=True, text=True, timeout=120)
        assert run.returncode == 0, f"omniidl {idl}:\n{run.stdout}{run.stderr}"
        lines |= {line for line in run.stdout.splitlines() if line and not line.startswith("forward ")}
    return lines


# ----------------------------------------------------------------------------- the scanner
SAMPLE = """
// a comment with interface Fake { void no(); };
#include "Other.idl"
/* block
   comment: struct NotThere { long x; }; */
module CF {
    interface Later;                       // forward: not a declaration
    typedef sequence<octet, 8> Bounded, Second;
    const string ID = "a;b{c}";
    const unsigned long N = 4;
    struct S { long a; sequence<string> b; };
    enum E { ONE, TWO };
    exception X { string msg; };
    interface Later : CF::Base, Other {
        exception Inner { long code; };
        readonly attribute string a, b;
        attribute CF::S c;
        oneway void push(in CF::S s);
        sequence<long, 2> take(in long n, out string s) raises (CF::X, Inner);
        const short K = -1;
    };
    module Nested { typedef long T; };
};
module StandardEvent { enum K { A }; };
module Other { interface Ignored { void f(); }; };
"""


def test_scanner_reads_every_declaration_form_once_and_ignores_comments_and_forward_declarations():
    got = appendix_c.declarations(SAMPLE)
    assert got == [
        ("typedef", "CF::Bounded"), ("typedef", "CF::Second"),
        ("const", "CF::ID"), ("const", "CF::N"),
        ("struct", "CF::S"), ("enum", "CF::E"), ("exception", "CF::X"),
        ("interface", "CF::Later"), ("exception", "CF::Later::Inner"),
        ("attribute", "CF::Later::a"), ("attribute", "CF::Later::b"), ("attribute", "CF::Later::c"),
        ("operation", "CF::Later::push"), ("operation", "CF::Later::take"), ("const", "CF::Later::K"),
        ("typedef", "CF::Nested::T"),
        ("enum", "StandardEvent::K"),
        ("interface", "Other::Ignored"), ("operation", "Other::Ignored::f"),
    ]
    assert ("interface", "Other::Ignored") not in appendix_c.idl_declarations(SAMPLE)
    assert appendix_c.declarations("") == []


def test_the_committed_list_has_names_and_kinds_only_once_each():
    names = [name for _kind, name in appendix_c.APPENDIX_C]
    assert len(names) == len(set(names)) == 213
    assert {kind for kind, _name in appendix_c.APPENDIX_C} == set(appendix_c.KINDS)
    assert all(name.split("::")[0] in appendix_c.MODULES for name in names)
    assert set(appendix_c.NOT_GENERATED) <= set(names), "a reason for a name that is not in Appendix C"
    assert not set(appendix_c.COMPOSITES) & set(names)


# ----------------------------------------------------------------------------- against the IDL found
def test_the_committed_list_is_complete_against_the_idl_found():
    found = idl_set()
    if found is None:
        pytest.skip("no SCA 4.1 IDL: run third_party/import_sca41_official.sh or third_party/fetch_sca41_reference.sh")
    label, files = found
    theirs = scanned(files)
    mine = set(appendix_c.APPENDIX_C)
    assert theirs - mine == set(), f"in the {label} IDL, missing from APPENDIX_C: {sorted(theirs - mine)}"
    assert mine - theirs == set(), f"in APPENDIX_C, not in the {label} IDL: {sorted(mine - theirs)}"


def test_without_the_official_idl_the_third_party_copy_is_used_and_without_both_the_check_skips(monkeypatch,
                                                                                                tmp_path):
    module = __import__(__name__, fromlist=["x"])
    monkeypatch.setattr(module, "official_idl_dir", lambda: None)
    if (COPY_DIR / "CF.idl").is_file():
        label, files = idl_set()
        assert label == "third-party copy" and not {p.name for p in files} & COPY_EXTRA_FILES
        assert scanned(files) == set(appendix_c.APPENDIX_C)
    monkeypatch.setattr(module, "COPY_DIR", tmp_path)
    assert idl_set() is None


def test_the_scanner_finds_what_omniidl_finds():
    found = idl_set()
    cmd = omniidl_command()
    if found is None or cmd is None:
        pytest.skip("needs an SCA 4.1 IDL copy and omniidl")
    _label, files = found
    lines = signatures(cmd, files, [files[0].parent])
    by_omniidl = {(line.split(" ")[0], line.split(" ")[1]) for line in lines}
    by_omniidl = {d for d in by_omniidl if d[1].split("::")[0] in appendix_c.MODULES}
    assert scanned(files) == by_omniidl


# ----------------------------------------------------------------------------- the generated file
@pytest.fixture()
def coverage(any_ir, helpers):
    files = helpers.plan_all_files(any_ir)
    official, composites = appendix_c.parse_coverage(files[appendix_c.COVERAGE_FILE])
    generated = {}
    for rel, text in files.items():
        if rel.endswith(".idl"):
            for decl in appendix_c.idl_declarations(text):
                generated.setdefault(decl, []).append(rel)
    return {"files": files, "official": official, "composites": composites, "generated": generated}


def test_every_appendix_c_declaration_is_listed_once_with_its_status(coverage):
    official = coverage["official"]
    assert list(official) == [name for _kind, name in appendix_c.APPENDIX_C]
    for kind, name in appendix_c.APPENDIX_C:
        row = official[name]
        assert row["kind"] == kind
        files = coverage["generated"].get((kind, name))
        if files:
            assert row["status"] == "generated" and row["detail"] == ", ".join(sorted(files)), (name, row)
        else:
            assert row["status"] == "not generated" and len(row["detail"]) > 40, (name, row)


def test_composites_are_the_cf_declarations_appendix_c_does_not_have(coverage):
    extra = {name for (_kind, name) in coverage["generated"] if name.startswith("CF::")} \
        - {name for _kind, name in appendix_c.APPENDIX_C}
    assert set(coverage["composites"]) == extra == set(appendix_c.COMPOSITES)
    for name, row in coverage["composites"].items():
        assert row["detail"] == appendix_c.COMPOSITES[name].replace("|", "\\|")


def test_summary_counts_match_the_rows(coverage):
    text = coverage["files"][appendix_c.COVERAGE_FILE]
    gen = sum(1 for r in coverage["official"].values() if r["status"] == "generated")
    assert f"| all | {gen} | {213 - gen} | 213 |" in text
    assert f"WaveForge composites in module `CF`: {len(coverage['composites'])}." in text
    assert "SCA 4.1-aligned" in text
    readme = coverage["files"]["README.md"]
    assert f"| `{appendix_c.COVERAGE_FILE}` |" in readme and f"`{appendix_c.COVERAGE_FILE}` lists every" in readme


def test_with_the_facade_every_missing_declaration_has_its_own_reason(helpers):
    for model, deployment in ((helpers.REF_MODEL, "host_linux"), (helpers.SHOWCASE_MODEL, "host_split")):
        files = helpers.plan_all_files(helpers.load_ir(deployment, model))
        official, _ = appendix_c.parse_coverage(files[appendix_c.COVERAGE_FILE])
        missing = {name for name, row in official.items() if row["status"] == "not generated"}
        assert missing == set(appendix_c.NOT_GENERATED), sorted(missing ^ set(appendix_c.NOT_GENERATED))
        # the facade's COMPONENTS_ID (SCA576) and the aggregate attributes are generated
        assert official["CF::COMPONENTS_ID"]["status"] == "generated"
        assert official["CF::AggregateDeviceAttributes::compositeDevice"]["status"] == "generated"
        assert "framework/idl/CF_framework.idl" in official["CF::COMPONENTS_ID"]["detail"]


def test_mapping_states_aggregate_device_attributes_as_supported(helpers):
    mapping = helpers.plan_all_files(helpers.load_ir("host_linux"))["sca_mapping.md"]
    row = next(line for line in mapping.splitlines() if "`CF::AggregateDeviceAttributes`" in line)
    assert "| Supported |" in row and "compositeDevice" in row and "Not supported" not in row


def test_generated_declarations_are_identical_to_the_official_idl(helpers, tmp_path):
    """Every row marked generated has the official signature (omniidl back end, typedefs resolved)."""
    official_dir = official_idl_dir()
    cmd = omniidl_command()
    if official_dir is None or cmd is None:
        pytest.skip("needs the official SCA 4.1 IDL (third_party/import_sca41_official.sh) and omniidl")
    official_files = sorted(p for p in official_dir.glob("*.idl") if "template <" not in p.read_text(errors="replace"))
    theirs = signatures(cmd, official_files, [official_dir])
    for model, deployment in ((helpers.REF_MODEL, "host_linux"), (helpers.SHOWCASE_MODEL, "host_linux")):
        files = helpers.plan_all_files(helpers.load_ir(deployment, model))
        root = helpers.write_tree(files, tmp_path / f"{model.parent.name}_{deployment}")
        idl = [root / "idl" / f for f in ("CF_base.idl", "CF_device.idl", "CF_application.idl")]
        idl += sorted((root / "framework" / "idl").glob("CF_*.idl"))
        ours = signatures(cmd, idl, [root / "idl", root / "framework" / "idl"])
        official, _ = appendix_c.parse_coverage(files[appendix_c.COVERAGE_FILE])
        for name, row in official.items():
            if row["status"] != "generated":
                continue
            mine = {line for line in ours if line.split(" ")[1] == name}
            them = {line for line in theirs if line.split(" ")[1] == name}
            assert mine and mine == them, f"{name}: generated {sorted(mine)}, official {sorted(them)}"
