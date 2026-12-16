"""`wf pack import`: hardware handoff, XSA and device tree importers on synthetic fixtures.

None of these fixtures is a real vendor export; see docs/board-packs.md.
"""
from __future__ import annotations

import hashlib
import json
import zipfile

import pytest

from wf import packsdk
from wf.model import load_json

from packsupport import FIXTURES, write_pack

HWH = FIXTURES / "synthetic_zynqmp.hwh"
DTS2 = FIXTURES / "synthetic_2cell.dts"
DTS1 = FIXTURES / "synthetic_1cell.dts"


def sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def hwh_text(memranges: str = "", sysinfo: str | None = None, prolog: str = "", body: str = "") -> bytes:
    sysinfo = sysinfo if sysinfo is not None else \
        '<SYSTEMINFO ARCH="zynquplus" DEVICE="xczu9eg" NAME="d" PACKAGE="ffvb1156" SPEEDGRADE="-2"/>'
    return (f'<?xml version="1.0" encoding="UTF-8"?>{prolog}<EDKSYSTEM VIVADOVERSION="synthetic">{sysinfo}'
            f'<MODULES><MODULE INSTANCE="ps" MODCLASS="PROCESSOR"><MEMORYMAP>{memranges}</MEMORYMAP>{body}'
            f'</MODULE></MODULES></EDKSYSTEM>').encode()


# ======================================================================================
# Hardware handoff
# ======================================================================================
def test_parse_hwh_reads_device_and_address_map():
    facts = packsdk.parse_hwh(HWH.read_bytes())
    assert facts["device"] == "xczu9eg" and facts["package"] == "ffvb1156" and facts["speed_grade"] == "-2"
    assert facts["part"] == "xczu9eg-ffvb1156-2"
    assert facts["design"] == "wf_fixture" and facts["arch"] == "zynquplus"
    assert facts["processors"] == ["zynq_ultra_ps_e_0"]
    assert [(e["instance"], e["base"], e["high"], e["size_bytes"], e["master_bus_interface"])
            for e in facts["address_map"]] == [
        ("wf_regs_1", "0x80000000", "0x80000FFF", 4096, "M_AXI_HPM0_LPD"),
        ("wf_regs_0", "0xA0000000", "0xA0000FFF", 4096, "M_AXI_HPM0_FPD"),
        ("wf_dma_0", "0xA0010000", "0xA001FFFF", 65536, "M_AXI_HPM0_FPD"),
    ]
    entry = facts["address_map"][2]
    assert entry["processor"] == "zynq_ultra_ps_e_0" and entry["slave_bus_interface"] == "S_AXI_LITE"
    assert entry["mem_type"] == "REGISTER" and entry["address_block"] == "Reg"


def test_parse_hwh_only_lists_processor_memory_maps():
    data = hwh_text('<MEMRANGE INSTANCE="a" BASEVALUE="0x1000" HIGHVALUE="0x1FFF"/>').replace(
        b"</MODULES>", b'<MODULE INSTANCE="ip" MODCLASS="PERIPHERAL"><MEMORYMAP>'
                       b'<MEMRANGE INSTANCE="inner" BASEVALUE="0" HIGHVALUE="15"/></MEMORYMAP></MODULE></MODULES>')
    facts = packsdk.parse_hwh(data)
    assert [e["instance"] for e in facts["address_map"]] == ["a"]


@pytest.mark.parametrize("prolog", [
    '<!DOCTYPE EDKSYSTEM [<!ENTITY x "expanded">]>',
    '<!DOCTYPE EDKSYSTEM [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>',
    '<!DOCTYPE EDKSYSTEM [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">'
    '<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;">]>',
    '<!DOCTYPE EDKSYSTEM SYSTEM "http://example.invalid/evil.dtd">',
    '<!DOCTYPE EDKSYSTEM [<!ENTITY % pe SYSTEM "http://example.invalid/pe.dtd"> %pe;]>',
], ids=["internal-entity", "external-entity", "entity-expansion", "external-dtd", "parameter-entity"])
def test_hwh_with_doctype_or_entities_is_refused(prolog):
    with pytest.raises(packsdk.ImportFailure, match="DOCTYPE or entity"):
        packsdk.parse_hwh(hwh_text(prolog=prolog))


def test_hwh_undeclared_entity_reference_is_refused():
    data = hwh_text('<MEMRANGE INSTANCE="&xxe;" BASEVALUE="0" HIGHVALUE="1"/>')
    with pytest.raises(packsdk.ImportFailure, match="not well-formed"):
        packsdk.parse_hwh(data)


@pytest.mark.parametrize("data,needle", [
    (b"<notxml", "not well-formed"),
    (b'<?xml version="1.0"?><project/>', "root element is project"),
    (hwh_text('<MEMRANGE INSTANCE="a" BASEVALUE="0x2000" HIGHVALUE="0x1000"/>'), "below BASEVALUE"),
    (hwh_text('<MEMRANGE INSTANCE="a" BASEVALUE="zzz" HIGHVALUE="0x1000"/>'), "not a number"),
    (hwh_text('<MEMRANGE INSTANCE="a" BASEVALUE="0x0"/>'), "without INSTANCE, BASEVALUE or HIGHVALUE"),
    (hwh_text('<MEMRANGE INSTANCE="a" BASEVALUE="0x0" HIGHVALUE="0x1FFFFFFFFFFFFFFFF"/>'), "64-bit"),
    (hwh_text(body="<a>" * 80 + "</a>" * 80), "nesting deeper"),
], ids=["malformed", "wrong-root", "high-below-base", "not-a-number", "missing-attr", "too-wide", "too-deep"])
def test_hwh_malformed_input_is_refused(data, needle):
    with pytest.raises(packsdk.ImportFailure, match=needle):
        packsdk.parse_hwh(data)


def test_hwh_oversized_file_is_refused(monkeypatch):
    monkeypatch.setattr(packsdk, "MAX_HWH_BYTES", 64)
    with pytest.raises(packsdk.ImportFailure, match="larger than 64 bytes"):
        packsdk.parse_hwh(HWH.read_bytes())


def test_hwh_without_part_facts_sets_no_part():
    facts = packsdk.parse_hwh(hwh_text(sysinfo='<SYSTEMINFO DEVICE="xczu9eg"/>'))
    assert facts["part"] is None and any("part not derived" in n for n in facts["notes"])


def test_hwh_untrusted_strings_are_sanitised():
    facts = packsdk.parse_hwh(hwh_text(
        '<MEMRANGE INSTANCE="evil&#x202E;&#x85;' + "x" * 500 + '" BASEVALUE="0" HIGHVALUE="1"/>'))
    name = facts["address_map"][0]["instance"]
    assert name.startswith("evil??x") and name.isprintable() and len(name) <= 128


def test_import_hwh_dry_run_writes_nothing(packs_tmp, cli):
    before = (packs_tmp / "linux_fpga_generic.json").read_bytes()
    code, out, _ = cli("import", "linux_fpga_generic", "--hwh", str(HWH), packs=packs_tmp)
    assert code == 0
    assert (packs_tmp / "linux_fpga_generic.json").read_bytes() == before
    assert not (packs_tmp / "hw").exists()
    assert "dry run: nothing was written" in out and "--write" in out
    assert "NOT been tested against a real Vivado export" in out
    assert "hardware.address_map: 3 range(s)" in out and "wf_dma_0" in out and "M_AXI_HPM0_FPD" in out
    # the diff
    assert '~ /fpga/part: "UNSPECIFIED" -> "xczu9eg-ffvb1156-2"' in out
    assert '~ /domains/1/arch: "unspecified" -> "xczu9eg"' in out
    assert "~ /provenance: appended" in out and sha(HWH) in out


def test_import_hwh_write_updates_pack_and_sidecar(packs_tmp, cli):
    code, out, _ = cli("import", "linux_fpga_generic", "--hwh", str(HWH), "--write", packs=packs_tmp)
    assert code == 0 and "written:" in out
    pack = load_json(packs_tmp / "linux_fpga_generic.json")
    assert pack["fpga"]["part"] == "xczu9eg-ffvb1156-2"
    assert pack["domains"][1]["arch"] == "xczu9eg"
    assert pack["qualification"] == "illustrative"                      # never raised
    assert all(t["qualification"] == "illustrative" for link in pack["links"] for t in link["transports"])
    assert f"import:hwh synthetic_zynqmp.hwh sha256:{sha(HWH)}" in pack["provenance"]
    assert packsdk.format_pack(pack) == (packs_tmp / "linux_fpga_generic.json").read_text()
    assert not packsdk.validate_pack(pack, file_stem="linux_fpga_generic").has_errors

    sidecar = load_json(packs_tmp / "hw" / "linux_fpga_generic.hw.json")
    assert sidecar["board"] == "linux_fpga_generic"
    assert sidecar["sources"] == [{"kind": "hwh", "file": "synthetic_zynqmp.hwh", "sha256": sha(HWH)}]
    assert len(sidecar["hardware"]["address_map"]) == 3
    assert "NOT been tested" in sidecar["note"]
    # The sidecar is not mistaken for a board pack by the compiler's pack listing.
    from wf.model import list_packs
    assert "linux_fpga_generic.hw" not in list_packs([packs_tmp])
    assert sorted(p.name for p in packs_tmp.glob("*.json")) == sorted(
        ["host_sim.json", "linux_fpga_generic.json", "zcu102.json", "zcu111.json",
         "host_sim_baremetal.json", "zcu102_baremetal.json"])   # BAREMETAL: two packs added

    # Importing the same file again changes nothing.
    stamp = (packs_tmp / "linux_fpga_generic.json").read_bytes()
    code, out, _ = cli("import", "linux_fpga_generic", "--hwh", str(HWH), "--write", packs=packs_tmp)
    assert code == 0 and "nothing to write" in out and "pack changes (0)" in out
    assert (packs_tmp / "linux_fpga_generic.json").read_bytes() == stamp

    code, out, _ = cli("show", "linux_fpga_generic", packs=packs_tmp)
    assert code == 0 and "address map: 3 range(s)" in out and "wf_regs_0" in out


def test_import_hwh_keeps_a_more_specific_consistent_part(packs_tmp, cli):
    code, out, _ = cli("import", "zcu102", "--hwh", str(HWH), "--write", "--json", packs=packs_tmp)
    report = json.loads(out)
    assert code == 0 and report["written"] is True
    pack = load_json(packs_tmp / "zcu102.json")
    assert pack["fpga"]["part"] == "xczu9eg-ffvb1156-2-e"          # kept: the export does not contradict it
    assert [c["path"] for c in report["pack_changes"]] == ["/provenance"]
    assert any("consistent with the export" in n for n in report["notes"])
    assert report["hardware"]["address_map"][0]["instance"] == "wf_regs_1"
    assert "NOT been tested" in report["caveat"]


def test_import_hwh_warns_when_the_device_differs(packs_tmp, cli):
    code, out, _ = cli("import", "zcu111", "--hwh", str(HWH), "--json", packs=packs_tmp)
    report = json.loads(out)
    assert code == 0 and report["written"] is False
    assert any("xczu28dr" in w and "xczu9eg" in w for w in report["warnings"])
    assert {"/fpga/part", "/domains/2/arch", "/provenance"} == {c["path"] for c in report["pack_changes"]}


def test_import_hwh_needs_an_fpga_domain(tmp_path, cli, zynq_pack):
    zynq_pack["domains"] = zynq_pack["domains"][:2]
    zynq_pack["links"] = [link for link in zynq_pack["links"] if "pl" not in (link["a"], link["b"])]
    del zynq_pack["fpga"]
    write_pack(tmp_path, zynq_pack)
    code, _, err = cli("import", "tboard", "--hwh", str(HWH), packs=tmp_path)
    assert code == 2 and "no FPGA domain" in err


def test_import_argument_errors(packs_tmp, cli):
    assert cli("import", "zcu102", packs=packs_tmp)[0] == 2                               # no source
    assert cli("import", "zcu102", "--hwh", str(HWH), "--dts", str(DTS2), packs=packs_tmp)[0] == 2
    code, _, err = cli("import", "zcu102", "--hwh", str(HWH), "--region", "ipc_shm=x", packs=packs_tmp)
    assert code == 2 and "--dts imports only" in err
    code, _, err = cli("import", "zcu102", "--hwh", "/nonexistent/file.hwh", packs=packs_tmp)
    assert code == 2 and "cannot read" in err
    code, _, err = cli("import", "nope", "--hwh", str(HWH), packs=packs_tmp)
    assert code == 2 and "not found" in err


# ======================================================================================
# XSA archive
# ======================================================================================
def make_xsa(path, members: dict[str, bytes]):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)
    return path


def test_import_xsa_extracts_the_handoff(tmp_path, packs_tmp, cli):
    xsa = make_xsa(tmp_path / "design.xsa", {"design_1.hwh": HWH.read_bytes(), "design_1.bit": b"\x00" * 64,
                                              "xsa.json": b"{}"})
    code, out, _ = cli("import", "linux_fpga_generic", "--xsa", str(xsa), "--write", "--json", packs=packs_tmp)
    report = json.loads(out)
    assert code == 0 and report["written"] is True
    assert report["source"] == {"kind": "hwh", "file": "design_1.hwh", "sha256": sha(HWH),
                                "container": {"kind": "xsa", "file": "design.xsa", "sha256": sha(xsa)}}
    pack = load_json(packs_tmp / "linux_fpga_generic.json")
    assert pack["fpga"]["part"] == "xczu9eg-ffvb1156-2"
    assert f"import:xsa design.xsa sha256:{sha(xsa)}" in pack["provenance"]
    assert not list(tmp_path.glob("*.hwh")) and not list(packs_tmp.glob("*.hwh"))      # nothing extracted to disk


@pytest.mark.parametrize("member", ["../evil.hwh", "/abs/evil.hwh", "a/../../evil.hwh", "C:\\evil.hwh",
                                    "..\\..\\evil.hwh"])
def test_xsa_zip_slip_is_refused(tmp_path, member):
    xsa = make_xsa(tmp_path / "slip.xsa", {member: HWH.read_bytes()})
    with pytest.raises(packsdk.ImportFailure, match="unsafe path"):
        packsdk.extract_hwh_from_xsa(xsa)
    assert [p.name for p in tmp_path.iterdir()] == ["slip.xsa"]
    assert not (tmp_path.parent / "evil.hwh").exists()


def test_xsa_zip_slip_is_refused_even_when_another_member_is_chosen(tmp_path, packs_tmp, cli):
    xsa = make_xsa(tmp_path / "slip.xsa", {"good.hwh": HWH.read_bytes(), "../evil.hwh": HWH.read_bytes()})
    before = (packs_tmp / "zcu102.json").read_bytes()
    code, _, err = cli("import", "zcu102", "--xsa", str(xsa), "--hwh-member", "good.hwh", "--write",
                       packs=packs_tmp)
    assert code == 2 and "unsafe path" in err
    assert (packs_tmp / "zcu102.json").read_bytes() == before


def test_xsa_oversized_member_is_refused(tmp_path, monkeypatch):
    xsa = make_xsa(tmp_path / "big.xsa", {"design_1.hwh": b"<EDKSYSTEM>" + b" " * 100000 + b"</EDKSYSTEM>"})
    assert xsa.stat().st_size < 2000          # compresses well: the limit must apply to the expanded size
    monkeypatch.setattr(packsdk, "MAX_HWH_BYTES", 4096)
    with pytest.raises(packsdk.ImportFailure, match="above the limit of 4096"):
        packsdk.extract_hwh_from_xsa(xsa)


def test_xsa_member_with_a_lying_size_header_is_still_bounded(tmp_path, monkeypatch):
    xsa = make_xsa(tmp_path / "liar.xsa", {"design_1.hwh": b"A" * 50000})
    monkeypatch.setattr(packsdk, "MAX_HWH_BYTES", 4096)
    with zipfile.ZipFile(xsa) as archive:
        info = archive.infolist()[0]
        info.file_size = 10                      # pretend the header declares a tiny member
        try:
            data = packsdk._read_member(archive, info, 4096)
        except (packsdk.ImportFailure, zipfile.BadZipFile):
            return                               # refused: fine
        assert len(data) <= 4096                 # or read, but never beyond the limit


@pytest.mark.parametrize("members,needle", [
    ({"readme.txt": b"x"}, "no .hwh"),
    ({"a.hwh": b"<EDKSYSTEM/>", "b.hwh": b"<EDKSYSTEM/>"}, "several .hwh"),
], ids=["no-hwh", "ambiguous"])
def test_xsa_without_a_single_handoff_is_refused(tmp_path, members, needle):
    xsa = make_xsa(tmp_path / "x.xsa", members)
    with pytest.raises(packsdk.ImportFailure, match=needle):
        packsdk.extract_hwh_from_xsa(xsa)


def test_xsa_member_selection(tmp_path):
    sysdef = (b'<?xml version="1.0"?><Project><File Type="HW_HANDOFF" Name="top.hwh" BD_TYPE="DEFAULT_BD"/>'
              b'<File Type="HW_HANDOFF" Name="sub.hwh" BD_TYPE="REFERENCED_BD"/></Project>')
    xsa = make_xsa(tmp_path / "x.xsa", {"sub.hwh": b"<sub/>", "top.hwh": b"<top/>", "sysdef.xml": sysdef})
    assert packsdk.extract_hwh_from_xsa(xsa) == ("top.hwh", b"<top/>")                 # the default block design
    assert packsdk.extract_hwh_from_xsa(xsa, "sub.hwh") == ("sub.hwh", b"<sub/>")      # or the one asked for
    with pytest.raises(packsdk.ImportFailure, match="no .hwh member named"):
        packsdk.extract_hwh_from_xsa(xsa, "other.hwh")


def test_xsa_that_is_not_a_zip_is_refused(tmp_path):
    path = tmp_path / "fake.xsa"
    path.write_bytes(b"this is not a zip archive")
    with pytest.raises(packsdk.ImportFailure, match="cannot open"):
        packsdk.extract_hwh_from_xsa(path)


# ======================================================================================
# Device tree source
# ======================================================================================
def test_parse_dts_two_cells():
    tree = packsdk.parse_dts(DTS2.read_text())
    assert (tree["address_cells"], tree["size_cells"]) == (2, 2)
    assert tree["memory"] == [{"node": "memory@0", "labels": [], "ranges": [
        {"base": "0x0", "size_bytes": 0x80000000}, {"base": "0x800000000", "size_bytes": 0x80000000}]}]
    nodes = {n["node"]: n for n in tree["reserved_memory"]}
    assert list(nodes) == ["rproc@60000000", "shm@60400000", "shm@800000000", "linux,cma"]
    rproc = nodes["rproc@60000000"]
    assert rproc["labels"] == ["rproc_0_reserved"] and rproc["no_map"] is True and rproc["compatible"] == []
    assert rproc["ranges"] == [{"base": "0x60000000", "size_bytes": 0x40000}]
    shm = nodes["shm@60400000"]
    assert shm["labels"] == ["wf_ipc_shm"] and shm["compatible"] == ["waveforge,ipc-shm"]
    assert shm["name"] == "shm" and shm["unit_address"] == "60400000"
    assert shm["ranges"] == [{"base": "0x60400000", "size_bytes": 4 * 1024 * 1024}]      # (4 * 1024 * 1024)
    assert nodes["shm@800000000"]["ranges"] == [{"base": "0x800000000", "size_bytes": 0x100000}]   # /bits/ 64
    cma = nodes["linux,cma"]
    assert cma["ranges"] == [] and cma["dynamic_size_bytes"] == 0x10000000 and cma["reusable"] is True
    assert cma["compatible"] == ["shared-dma-pool"] and cma["no_map"] is False
    assert tree["warnings"] == []


def test_parse_dts_one_cell():
    tree = packsdk.parse_dts(DTS1.read_text())
    assert (tree["address_cells"], tree["size_cells"]) == (1, 1)
    assert tree["memory"] == [{"node": "memory", "labels": [], "ranges": [{"base": "0x0", "size_bytes": 0x40000000}]}]
    nodes = {n["labels"][0]: n for n in tree["reserved_memory"]}
    assert nodes["ipc_a"]["ranges"] == [{"base": "0x30000000", "size_bytes": 0x400000}]
    assert nodes["ipc_a"]["no_map"] is True and nodes["ipc_b"]["no_map"] is False
    assert len(nodes["two_ranges"]["ranges"]) == 2


def test_parse_dts_mixed_cell_sizes():
    tree = packsdk.parse_dts("""/dts-v1/;
        / { #address-cells = <2>; #size-cells = <1>;
            memory@80000000 { device_type = "memory"; reg = <0x0 0x80000000 0x10000000>; };
            reserved-memory { #address-cells = <2>; #size-cells = <1>; ranges;
                a: a@1 { reg = <0x1 0x00000000 0x2000>; }; }; };""")
    assert tree["memory"][0]["ranges"] == [{"base": "0x80000000", "size_bytes": 0x10000000}]
    assert tree["reserved_memory"][0]["ranges"] == [{"base": "0x100000000", "size_bytes": 0x2000}]


def test_parse_dts_syntax_subset():
    tree = packsdk.parse_dts("""
        /dts-v1/;
        / { #address-cells = <1>; #size-cells = <1>;
            str = "a // b", "c /* d */ \\" e";   /* comment with } and ; */
            // line comment with { brace
            bytes = [de ad be ef];
            refs = <&lbl 1>, <(1 << 4) &lbl (2 + 3 * 4)>;
            path = &lbl;
            reserved-memory { #address-cells = <1>; #size-cells = <1>; ranges;
                lbl: second: a@1000 { reg = <0x1000 (1 << 12)>; };
                gone@2000 { reg = <0x2000 0x1000>; };
                /delete-node/ gone@2000;
                b@3000 { reg = <0x3000 0x1000>; no-map; /delete-property/ no-map; };
            };
        };
        / { reserved-memory { c@4000 { reg = <0x4000 4096>; }; }; };
        &lbl { no-map; };
        &{/reserved-memory/b@3000} { reusable; };
    """)
    nodes = {n["node"]: n for n in tree["reserved_memory"]}
    assert list(nodes) == ["a@1000", "b@3000", "c@4000"]
    assert nodes["a@1000"]["labels"] == ["lbl", "second"] and nodes["a@1000"]["no_map"] is True
    assert nodes["a@1000"]["ranges"] == [{"base": "0x1000", "size_bytes": 4096}]
    assert nodes["b@3000"]["no_map"] is False and nodes["b@3000"]["reusable"] is True
    assert nodes["c@4000"]["ranges"] == [{"base": "0x4000", "size_bytes": 4096}]
    assert tree["warnings"] == []


@pytest.mark.parametrize("text,needle", [
    ("/dts-v1/; / { a { b = <1>; };", "not closed"),
    ("/dts-v1/; / { a = <1 2; };", "malformed cell value|unterminated"),
    ("/dts-v1/; / { /* never closed", "unterminated"),
    ("/dts-v1/; / { a = \"open; };", "unterminated string"),
    ("/dts-v1/; / { #address-cells = <1>; #size-cells = <1>; reserved-memory { #address-cells = <1>; "
     "#size-cells = <1>; x@0 { reg = <0x0 SZ_1M>; }; }; };", "unexpanded macro"),
    ("/dts-v1/; / { #address-cells = <1>; #size-cells = <1>; reserved-memory { #address-cells = <1>; "
     "#size-cells = <1>; x@0 { reg = <0x0 0x1000 0x2000>; }; }; };", "not a multiple of 2"),
    ("/dts-v1/; / { #address-cells = <3>; #size-cells = <1>; memory@0 { reg = <0 0 0 1>; }; };", "not supported"),
    ("/dts-v1/; / { a = <0x1ffffffff>; };", "does not fit in 32 bits"),
    ("/dts-v1/; / { a = <(1 / 0)>; };", "division by zero"),
    ("/dts-v1/; / { " + "n { " * 70 + "};" * 70 + " };", "nested deeper"),
    ("/dts-v1/; / { a = <(" + "-" * 5000 + "1)>; };", "nested too deeply"),
    ("/dts-v1/; / { a = <" + "(" * 5000 + "1" + ")" * 5000 + ">; };", "nested too deeply"),
    ("/dts-v1/; garbage", "top level"),
    ("/dts-v1/;", "no root node"),
], ids=["unclosed-node", "unclosed-cells", "unclosed-comment", "unclosed-string", "macro", "reg-length",
        "three-cells", "cell-overflow", "div-zero", "too-deep", "unary-chain", "paren-chain", "garbage",
        "empty"])
def test_parse_dts_rejects_bad_input(text, needle):
    with pytest.raises(packsdk.DtsError, match=needle):
        packsdk.parse_dts(text)


def test_parse_dts_reports_what_it_ignored():
    tree = packsdk.parse_dts("""
        # 1 "board.dts"
        #include "soc.dtsi"
        #define FOO 1
        /dts-v1/;
        / { #address-cells = <1>; #size-cells = <1>; #interrupt-cells = <2>; };
        &unknown_label { status = "okay"; };
    """)
    text = " ".join(tree["warnings"])
    assert "preprocessor directives were ignored" in text
    assert "&unknown_label does not name a node" in text
    assert "no /reserved-memory node" in text


def test_import_dts_lists_nodes_and_offers_a_binding(packs_tmp, cli):
    before = (packs_tmp / "zcu102.json").read_bytes()
    code, out, _ = cli("import", "zcu102", "--dts", str(DTS2), packs=packs_tmp)
    assert code == 0 and (packs_tmp / "zcu102.json").read_bytes() == before
    assert "reserved-memory shm@60400000 label=wf_ipc_shm: 0x60400000 + 4 MiB [no-map]" in out
    assert "no --region binding given" in out and "--region ipc_shm=" in out
    assert "dynamic, 256 MiB" in out
    assert "NOT been tested against a real Vivado export or a real board device tree" in out


@pytest.mark.parametrize("key", ["wf_ipc_shm", "shm@60400000"], ids=["by-label", "by-node-name"])
def test_import_dts_binds_a_region(packs_tmp, cli, key):
    before = (packs_tmp / "zcu102.json").read_bytes()
    code, out, _ = cli("import", "zcu102", "--dts", str(DTS2), "--region", f"ipc_shm={key}", packs=packs_tmp)
    assert code == 0 and '~ /memory_regions/0/base: null -> "0x60400000"' in out
    assert "dry run" in out and (packs_tmp / "zcu102.json").read_bytes() == before        # no --write

    code, out, _ = cli("import", "zcu102", "--dts", str(DTS2), "--region", f"ipc_shm={key}", "--write",
                       packs=packs_tmp)
    assert code == 0
    pack = load_json(packs_tmp / "zcu102.json")
    region = pack["memory_regions"][0]
    assert region["base"] == "0x60400000" and region["size_bytes"] == 4 * 1024 * 1024
    assert pack["qualification"] == "illustrative"
    assert f"import:dts synthetic_2cell.dts sha256:{sha(DTS2)}" in pack["provenance"]
    sidecar = load_json(packs_tmp / "hw" / "zcu102.hw.json")
    assert sidecar["device_tree"]["bindings"] == {"ipc_shm": "shm@60400000"}
    assert sidecar["sources"] == [{"kind": "dts", "file": "synthetic_2cell.dts", "sha256": sha(DTS2)}]
    # With a base imported the pack could now legitimately be raised by hand; the tool did not do it.
    pack["qualification"] = "experimental"
    assert "P-021" not in {d.rule_id for d in packsdk.validate_pack(pack).items}


def test_import_dts_sets_size_from_the_node(packs_tmp, cli):
    code, out, _ = cli("import", "zcu102", "--dts", str(DTS2), "--region", "ipc_shm=rproc_0_reserved",
                       "--write", "--json", packs=packs_tmp)
    report = json.loads(out)
    assert code == 0
    changes = {c["path"]: (c["old"], c["new"]) for c in report["pack_changes"]}
    assert changes["/memory_regions/0/base"] == (None, "0x60000000")
    assert changes["/memory_regions/0/size_bytes"] == (4194304, 0x40000)


def test_import_two_sources_keep_one_provenance_note_each(packs_tmp, cli):
    assert cli("import", "zcu102", "--hwh", str(HWH), "--write", packs=packs_tmp)[0] == 0
    assert cli("import", "zcu102", "--dts", str(DTS2), "--region", "ipc_shm=wf_ipc_shm", "--write",
               packs=packs_tmp)[0] == 0
    assert cli("import", "zcu102", "--dts", str(DTS2), "--region", "ipc_shm=rproc_0_reserved", "--write",
               packs=packs_tmp)[0] == 0
    pack = load_json(packs_tmp / "zcu102.json")
    assert pack["provenance"].count("import:hwh") == 1 and pack["provenance"].count("import:dts") == 1
    sidecar = load_json(packs_tmp / "hw" / "zcu102.hw.json")
    assert [s["kind"] for s in sidecar["sources"]] == ["hwh", "dts"]
    assert "hardware" in sidecar and "device_tree" in sidecar
    assert len(pack["provenance"]) <= 1000


@pytest.mark.parametrize("binding,needle", [
    ("ipc_shm=no_such_node", "no reserved-memory node"),
    ("ipc_shm=shm", "matches several"),
    ("ipc_shm=linux,cma", "allocated dynamically"),
    ("nope=wf_ipc_shm", "no memory region 'nope'"),
    ("ipc_shm", "REGION=NODE"),
], ids=["unknown-node", "ambiguous-name", "dynamic-node", "unknown-region", "malformed"])
def test_import_dts_binding_errors(packs_tmp, cli, binding, needle):
    before = (packs_tmp / "zcu102.json").read_bytes()
    code, _, err = cli("import", "zcu102", "--dts", str(DTS2), "--region", binding, "--write", packs=packs_tmp)
    assert code == 2 and needle in err
    assert (packs_tmp / "zcu102.json").read_bytes() == before and not (packs_tmp / "hw").exists()


@pytest.mark.parametrize("node,needle", [("tiny", "between 4096 bytes and 4 GiB"),
                                         ("two_ranges", "2 address ranges")])
def test_import_dts_one_cell_binding_errors(packs_tmp, cli, node, needle):
    code, _, err = cli("import", "zcu102", "--dts", str(DTS1), "--region", f"ipc_shm={node}", packs=packs_tmp)
    assert code == 2 and needle in err


def test_import_dts_one_cell_and_warnings(packs_tmp, cli):
    code, out, _ = cli("import", "zcu102", "--dts", str(DTS1), "--region", "ipc_shm=ipc_b", "--json",
                       packs=packs_tmp)
    report = json.loads(out)
    assert code == 0
    assert {"op": "change", "path": "/memory_regions/0/base", "old": None, "new": "0x30400000"} in report["pack_changes"]
    assert any("no 'no-map'" in w for w in report["warnings"])        # noncached region, node is mapped by Linux
    code, out, _ = cli("import", "zcu102", "--dts", str(DTS1), "--region", "ipc_shm=outside", "--json",
                       packs=packs_tmp)
    assert any("not inside any /memory range" in w for w in json.loads(out)["warnings"])


def test_import_refuses_a_result_that_does_not_validate(tmp_path, cli, zynq_pack):
    """Two regions bound to overlapping reserved-memory nodes: P-019 fires and nothing is written."""
    zynq_pack["memory_regions"].append({"id": "second", "size_bytes": 4096, "base": None,
                                        "shared_by": ["apu", "rpu"]})
    path = write_pack(tmp_path, zynq_pack)
    before = path.read_bytes()
    code, out, err = cli("import", "tboard", "--dts", str(DTS1), "--region", "ipc_shm=ipc_a",
                         "--region", "second=overlapping", "--write", packs=tmp_path)
    assert code == 2 and "P-019" in err and "nothing was written" in err
    assert path.read_bytes() == before and not (tmp_path / "hw").exists()
    # The non-overlapping pair is accepted.
    code, out, _ = cli("import", "tboard", "--dts", str(DTS1), "--region", "ipc_shm=ipc_a",
                       "--region", "second=ipc_b", "--write", packs=tmp_path)
    assert code == 0
    assert [r["base"] for r in load_json(path)["memory_regions"]] == ["0x30000000", "0x30400000"]


def test_import_dts_rejects_binary_and_oversized_input(tmp_path, packs_tmp, cli, monkeypatch):
    dtb = tmp_path / "board.dtb"
    dtb.write_bytes(b"\xd0\x0d\xfe\xed" + bytes(range(256)))
    code, _, err = cli("import", "zcu102", "--dts", str(dtb), packs=packs_tmp)
    assert code == 2 and "not UTF-8" in err and "dtc" in err
    monkeypatch.setattr(packsdk, "MAX_DTS_BYTES", 100)
    code, _, err = cli("import", "zcu102", "--dts", str(DTS2), packs=packs_tmp)
    assert code == 2 and "larger than 100 bytes" in err


def test_provenance_overflow_is_an_error_not_a_truncation(tmp_path, cli, zynq_pack):
    zynq_pack["provenance"] = "x" * 990
    path = write_pack(tmp_path, zynq_pack)
    before = path.read_bytes()
    code, _, err = cli("import", "tboard", "--dts", str(DTS2), "--region", "ipc_shm=wf_ipc_shm", "--write",
                       packs=tmp_path)
    assert code == 2 and "provenance would exceed" in err and path.read_bytes() == before
