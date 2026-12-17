"""The CF interfaces the CORBA servants implement, compared by structure with a reference copy
of the SCA 4.1 Core Framework IDL (Appendix C).

The copy is third-party (GitHub Geontech/sca-jtnc at commit 9059fc2, fetched by
third_party/fetch_sca41_reference.sh into the git-ignored third_party/sca41). It is not the
official distribution, so this is evidence of alignment and nothing more. Skipped when the
copy or omniidl is not there.

The comparison is mechanical: tests/sca_corba/omniidl_be/wf_signatures.py is an omniidl back
end that prints one normalised line per declaration (typedef chains resolved).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from corba_support import REF_MODEL, generate, omniidl_command
from wf.paths import repo_root

REFERENCE = repo_root() / "third_party" / "sca41" / "idl" / "CF"
REFERENCE_COMMIT = "9059fc29fb333d81d2e39a83995ff13c7460b431"
BACK_END = Path(__file__).resolve().parent / "omniidl_be"

# Interfaces of module CF that a servant of gen/sca_corba implements.
SERVED = ("ComponentIdentifier", "LifeCycle", "ControllableInterface", "PropertySet", "TestableInterface",
          "PortAccessor", "DeviceAttributes", "AdministratableInterface", "CapacityManagement",
          "ApplicationManager")
# Compiled into the stubs, not served: still expected to have the reference's shape.
DECLARED_ONLY = ("LoadableInterface", "ExecutableInterface")


def signatures(cmd: list[str], include: Path, files: list[Path]) -> set[str]:
    lines: set[str] = set()
    for idl in files:
        run = subprocess.run(cmd + ["-p", str(BACK_END), "-b", "wf_signatures", f"-I{include}", str(idl)],
                             capture_output=True, text=True, timeout=120)
        assert run.returncode == 0, f"omniidl {idl}:\n{run.stdout}{run.stderr}"
        lines |= {line for line in run.stdout.splitlines() if line}
    return lines


def declared_name(line: str) -> str:
    return line.split(" ")[1]


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    cmd = omniidl_command()
    if cmd is None:
        pytest.skip("omniidl is not installed or does not run (package omniidl)")
    if not (REFERENCE / "CF.idl").is_file():
        pytest.skip("no reference copy of the SCA 4.1 IDL: run third_party/fetch_sca41_reference.sh")
    stamp = REFERENCE.parent.parent / ".wf-fetched"
    if stamp.is_file():
        assert stamp.read_text().strip() == REFERENCE_COMMIT, "the README names another commit of the copy"
    root = tmp_path_factory.mktemp("reference_idl")
    done = generate(REF_MODEL, "host_linux", root / "out", user=root / "user")
    assert done.returncode == 0, done.stdout + done.stderr
    idl = root / "out" / "gen" / "sca" / "idl"
    mine = [f for f in (idl / "CF_base.idl", idl / "CF_device.idl", idl / "CF_application.idl") if f.is_file()]
    reference = signatures(cmd, REFERENCE, [REFERENCE / "CF.idl", REFERENCE / "Component.idl",
                                            REFERENCE / "DeviceComponent.idl"])
    return {"ours": signatures(cmd, idl, mine), "reference": reference, "out": root / "out"}


def test_every_cf_declaration_served_has_the_shape_of_the_reference_copy(both):
    ours, reference = both["ours"], both["reference"]
    assert len(ours) > 40 and len(reference) > 150
    for interface in SERVED + DECLARED_ONLY:
        scope = f"CF::{interface}"
        if not any(declared_name(line) == scope for line in ours):
            continue   # the sca backend does not generate this interface (older tree)
        mine = {line for line in ours if declared_name(line) == scope or declared_name(line).startswith(scope + "::")}
        theirs = {line for line in reference
                  if declared_name(line) == scope or declared_name(line).startswith(scope + "::")}
        assert mine == theirs, (f"{scope} differs from the reference copy:\n  only here: {sorted(mine - theirs)}\n"
                                f"  only there: {sorted(theirs - mine)}")


def test_the_types_the_servants_exchange_have_the_shape_of_the_reference_copy(both):
    """Everything else of module CF in the IDL that is compiled into the stubs (DataType,
    Properties, the exceptions outside interfaces, ErrorNumberType, ...) is in the reference
    copy with the same shape, except the differences listed here and in the README."""
    extra = both["ours"] - both["reference"]
    known = {line for line in extra if line == "forward CF::FileSystem"}   # defined in the copy, declared here
    assert extra - known == set(), sorted(extra - known)
    # SCA-FINAL (S-10): since WP-C the generated DeviceComponent inherits AggregateDeviceAttributes, as the
    # copy's does, so the two composites are identical to the copy's too.
    for name in ("CF::DeviceComponent", "CF::ExecutableDeviceComponent"):
        mine = [line for line in both["ours"] if line.startswith(f"interface {name} : ")]
        assert mine and mine[0] in both["reference"], name
    device = [line for line in both["ours"] if line.startswith("interface CF::DeviceComponent : ")]
    assert "CF::AggregateDeviceAttributes" in device[0]


def test_placeholder_stands_for_an_interface_of_the_reference_copy(both):
    """idl/WFPlaceholders.idl defines, empty, what gen/sca/idl only declares. Each name is a real
    interface of the copy; the placeholder is labelled as not being its definition."""
    placeholder = both["out"] / "gen" / "sca_corba" / "idl" / "WFPlaceholders.idl"
    forward = {declared_name(line) for line in both["ours"] if line.startswith("forward ")}
    if not forward:
        assert not placeholder.exists()
        return
    text = placeholder.read_text()
    assert "placeholder, NOT the SCA definition" in text
    for name in forward:
        assert any(declared_name(line) == name and line.startswith("interface ") for line in both["reference"]), name
        assert f"interface {name.split('::')[-1]} {{" in text
    readme = (both["out"] / "gen" / "sca_corba" / "README.md").read_text()
    assert "checked against a third-party copy of the SCA 4.1 IDL (Geontech/sca-jtnc at 9059fc2); " \
           "not the official distribution" in readme


# The official SCA 4.1 Appendix C IDL, reconstructed from the release's PDFs by
# third_party/import_sca41_official.sh into the git-ignored third_party/sca41-official/idl.
OFFICIAL = repo_root() / "third_party" / "sca41-official" / "idl"
# Defined by WaveForge (and by the third-party copy's Component.idl / DeviceComponent.idl), not by
# the official Appendix C IDL: the official components are UML components realising interfaces.
NOT_IN_APPENDIX_C = ("CF::ResourceComponent", "CF::DeviceComponent", "CF::ExecutableDeviceComponent")


def test_generated_cf_idl_matches_the_official_appendix_c_idl(both):
    if not (OFFICIAL / "CF.idl").is_file():
        pytest.skip("no official SCA 4.1 IDL: run third_party/import_sca41_official.sh <release dir>")
    cmd = omniidl_command()
    files = sorted(p for p in OFFICIAL.glob("*.idl") if "template <" not in p.read_text(errors="replace"))
    official = signatures(cmd, OFFICIAL, files)
    ours = {line for line in both["ours"] if not line.startswith("forward ")}
    extra = {line for line in ours - official if declared_name(line) not in NOT_IN_APPENDIX_C}
    print(f"generated CF declarations: {len(ours)}; in the official Appendix C IDL: {len(ours & official)}; "
          f"WaveForge composites: {len(ours - official) - len(extra)}; other differences: {len(extra)}")
    assert extra == set(), sorted(extra)
    assert len(ours & official) > 40
