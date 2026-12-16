"""Documentation backend: architecture, interface control document, memory ledger."""
from __future__ import annotations

import copy
import json
import re
import subprocess
import sys

import pytest

from wf import compiler
from wf.generators import docs
from wf.paths import repo_root

REF_MODEL = repo_root() / "examples" / "ref_waveform" / "model.json"
DEPLOYMENTS = ("host_linux", "host_split", "host_full", "zcu102")
FORBIDDEN = re.compile(r"compliant|conformant|certified", re.I)
_CACHE: dict[str, dict] = {}


def load_ir(deployment: str) -> dict:
    if deployment not in _CACHE:
        ir, diags = compiler.compile_file(REF_MODEL, deployment)
        assert ir is not None, [d.format() for d in diags.items]
        _CACHE[deployment] = ir
    return copy.deepcopy(_CACHE[deployment])


def plan_files(ir: dict) -> dict[str, str]:
    files = {}
    for art in docs.plan(ir):
        assert art.path.startswith("gen/docs/") and art.ownership == "generated"
        assert art.path not in files
        files[art.path[len("gen/docs/"):]] = art.content
    return files


@pytest.fixture(params=DEPLOYMENTS)
def ir(request) -> dict:
    return load_ir(request.param)


@pytest.fixture()
def files(ir) -> dict[str, str]:
    return plan_files(ir)


def section(text: str, heading: str) -> str:
    """Text from a heading up to the next heading of the same or a higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    start = text.index(heading + "\n")
    rest = text[start + len(heading) + 1:]
    match = re.search(rf"^#{{1,{level}}} ", rest, re.M)
    return rest[:match.start()] if match else rest


def table_rows(text: str) -> list[list[str]]:
    """Body rows of the first Markdown table in the text."""
    rows, seen_sep = [], False
    for line in text.splitlines():
        if not line.startswith("|"):
            if seen_sep:
                break
            continue
        if re.fullmatch(r"\|(---\|)+", line):
            seen_sep = True
            continue
        if seen_sep:
            rows.append([c.strip() for c in re.split(r"(?<!\\)\|", line)[1:-1]])
    return rows


def test_expected_files_and_determinism(ir, files):
    assert sorted(files) == ["README.md", "architecture.md", "interfaces.md", "memory.md"]
    assert plan_files(copy.deepcopy(ir)) == files
    before = json.dumps(ir, sort_keys=True)
    docs.plan(ir)
    assert json.dumps(ir, sort_keys=True) == before
    for name, text in files.items():
        assert text.endswith("\n") and "\t" not in text and "\r" not in text
        assert text.startswith(f"# {ir['model_id']}: ")
        assert ir["ir_digest"] in text and ir["model_digest"] in text
        assert not FORBIDDEN.search(text), name


def test_docs_are_emitted_for_a_native_model_too():
    ir = load_ir("host_split")
    ir["standard"] = {"name": "native"}
    files = plan_files(ir)
    assert sorted(files) == ["README.md", "architecture.md", "interfaces.md", "memory.md"]
    assert "../sca" not in files["README.md"]
    assert "../sca/README.md" in plan_files(load_ir("host_split"))["README.md"]


def test_markdown_tables_and_code_blocks_are_well_formed(files):
    for name, text in files.items():
        lines = text.splitlines()
        in_code = False
        columns = 0
        for n, line in enumerate(lines):
            if line.startswith("```"):
                in_code = not in_code
            if in_code or not line.startswith("|"):
                continue
            if n == 0 or not lines[n - 1].startswith("|"):
                columns = len(re.findall(r"(?<!\\)\|", line)) - 1
                assert re.fullmatch(r"\|(---\|)+", lines[n + 1]), f"{name}:{n + 2} missing separator row"
                assert lines[n - 1] == "", f"{name}:{n + 1} table needs a blank line before it"
            assert len(re.findall(r"(?<!\\)\|", line)) - 1 == columns, f"{name}:{n + 1} column count"
        assert not in_code, f"{name}: unterminated code block"
    for target in re.findall(r"\]\(([^)]+)\)", files["README.md"]):
        assert target in files, f"README links to missing {target}"


# ------------------------------------------------------------------ architecture
def test_architecture_header_and_board(ir, files):
    text = files["architecture.md"]
    assert ir["model_description"] in text
    assert ir["deployment_description"] in text
    assert ir["board"]["name"] in text
    rows = dict((r[0], r[1]) for r in table_rows(text))
    assert rows["Board qualification"] == ir["board"]["qualification"]
    assert rows["Deployment"] == f"`{ir['deployment']}`"
    assert "SCA-targeting" in rows["Standard"]
    board = section(text, "## Board and qualification")
    if ir["board"]["qualification"] == "illustrative":
        assert "Nothing generated for it has run on hardware" in board
    if any(p["execution"] != "target" for p in ir["processes"]):
        assert "prove function, not timing" in board
    for dom in ir["domains"]:
        assert f"| `{dom['id']}` | {dom['kind']} | {dom['os']} |" in board


def test_mermaid_has_one_node_per_instance_and_one_edge_per_connection(ir, files):
    text = files["architecture.md"]
    blocks = re.findall(r"```mermaid\n(.*?)\n```", text, re.S)
    assert len(blocks) == 1
    block = blocks[0]
    assert block.splitlines()[0] == "flowchart LR"
    nodes = re.findall(r'^\s+i_(\w+)\["([^"]+)"\]$', block, re.M)
    assert sorted(n for n, _ in nodes) == sorted(i["id"] for i in ir["instances"])
    labels = dict(nodes)
    for inst in ir["instances"]:
        assert labels[inst["id"]] == f"{inst['id']}<br/>{inst['component']}<br/>{inst['kind']}"
    edges = re.findall(r'^\s+i_(\w+) -->\|"(\w+): (\w+), (\w+), (\w+)"\| i_(\w+)$', block, re.M)
    assert len(edges) == len(ir["connections"]) == block.count("-->")
    by_id = {e[1]: e for e in edges}
    for conn in ir["connections"]:
        src, _cid, message, cls, transport, dst = by_id[conn["id"]]
        assert (src, dst) == (conn["from"]["instance"], conn["to"]["instance"])
        assert (message, cls, transport) == (conn["message"], conn["class"], conn["transport"]["id"])
    # one subgraph per domain that hosts something and one per process; instances sit inside their process
    assert block.count("subgraph ") == block.count("\n    end") + block.count("\n  end")
    assert sorted(re.findall(r"subgraph p_(\w+)\[", block)) == sorted(p["id"] for p in ir["processes"])
    assert sorted(re.findall(r"subgraph d_(\w+)\[", block)) == sorted({p["domain"] for p in ir["processes"]})
    current = None
    inside = {}
    for line in block.splitlines():
        m = re.match(r"\s+subgraph p_(\w+)\[", line)
        if m:
            current = m.group(1)
        m = re.match(r"\s+i_(\w+)\[", line)
        if m:
            inside[m.group(1)] = current
    assert inside == {i["id"]: i["process"] for i in ir["instances"]}


def test_execution_tables_list_every_context_timer_and_handler(ir, files):
    text = files["architecture.md"]
    rows = table_rows(section(text, "## Execution"))
    expected = []
    for proc in ir["processes"]:
        for iid in proc["instances"]:
            inst = next(i for i in ir["instances"] if i["id"] == iid)
            for ctx in inst["contexts"]:
                expected.append((f"`{proc['id']}`", f"`{iid}`", f"`{ctx['id']}`", str(ctx["priority"]),
                                 str(ctx["stack_bytes"])))
            if not inst["contexts"]:
                expected.append((f"`{proc['id']}`", f"`{iid}`", "none (FPGA logic)", "-", "-"))
    assert [tuple(r[:5]) for r in rows] == expected
    for inst in ir["instances"]:
        for ctx in inst["contexts"]:
            row = next(r for r in rows if r[1] == f"`{inst['id']}`" and r[2] == f"`{ctx['id']}`")
            for timer in inst["timers"]:
                assert (f"`{timer['id']}` every {timer['period_us']} us ({timer['overrun']})" in row[6]) == \
                       (timer["context"] == ctx["id"])
            handled = [p for p, c in inst["handlers"].items() if c == ctx["id"]]
            assert row[7] == (", ".join(f"`{p}`" for p in handled) or "none")
    timer_rows = table_rows(section(text, "### Timers"))
    assert [tuple(r) for r in timer_rows] == [
        (f"`{i['id']}`", f"`{t['id']}`", str(t["period_us"]), t["overrun"], f"`{t['context']}`")
        for i in ir["instances"] for t in i["timers"]]
    assert timer_rows, "the reference model has timers in every deployment"
    handler_rows = table_rows(section(text, "### Port handlers"))
    provides = [(i, p) for i in ir["instances"] for p in i["ports"] if p["direction"] == "provides"]
    assert [r[0] for r in handler_rows] == [f"`{i['id']}.{p['id']}`" for i, p in provides]
    for row, (inst, port) in zip(handler_rows, provides):
        ctx = inst["handlers"].get(port["id"])
        assert row[3] == (f"`{ctx}`" if ctx else "FPGA stream input")


def test_deployment_table_and_start_order(ir, files):
    text = files["architecture.md"]
    rows = table_rows(section(text, "## Deployment"))
    assert [r[0] for r in rows] == [f"`{i['id']}`" for i in ir["instances"]]
    procs = {p["id"]: p for p in ir["processes"]}
    for row, inst in zip(rows, ir["instances"]):
        assert row[1] == f"`{inst['component']}`" and row[2] == inst["kind"]
        assert row[3] == f"`{inst['implementation']}`" and row[4] == inst["language"]
        assert row[5].startswith(f"`{inst['domain']}`") and row[6] == f"`{inst['process']}`"
        assert row[7] == procs[inst["process"]]["execution"]
        if inst["target_kind"] != "fpga":
            assert row[8] == f"`wf_{inst['process']}`"
        else:
            assert "FPGA" in row[8]
        assert row[9] == inst["memory_profile"]
    assert "reverse: " + ", ".join(f"`{i}`" for i in ir["start_order"]) + "." in text


# ------------------------------------------------------------------ interfaces
def test_wire_layout_offsets_and_totals(ir, files):
    text = files["interfaces.md"]
    assert {m["id"]: m["max_wire_bytes"] for m in ir["messages"]} == {"Pdu": 264, "Burst": 266}
    for msg in ir["messages"]:
        sec = section(text, f"### Message `{msg['id']}`")
        assert f"- Maximum wire size: {msg['max_wire_bytes']} bytes" in sec
        assert f"- Type hash: `{msg['type_hash']}`" in sec
        assert f"`0x{msg['type_hash32']:08x}`" in sec
        assert f"- Version: {msg['version']}" in sec
        rows = table_rows(sec)
        total = rows[-1]
        assert total[0] == "total" and int(total[1]) == msg["max_wire_bytes"]
        body = rows[:-1]
        assert sum(int(r[1]) for r in body) == msg["max_wire_bytes"]
        running, variable = 0, False
        for row in body:
            if row[0] == "variable":
                assert variable, "an offset is only variable after a bytes field"
                assert f"offset at most {running}" in row[4]
            else:
                assert not variable and int(row[0]) == running
            running += int(row[1])
            if row[3].startswith("`bytes("):
                variable = True
        # every model field appears, in order
        names = [r[2].strip("`").split(" ")[0] for r in body]
        expected = []
        for f in msg["fields"]:
            expected += [f["id"], f["id"]] if f["type"] == "bytes" else [f["id"]]
        assert names == expected
    pdu = table_rows(section(text, "### Message `Pdu`"))
    assert [(r[0], r[1], r[2], r[3]) for r in pdu] == [
        ("0", "4", "`seq`", "`u32`"), ("4", "2", "`dst`", "`u16`"),
        ("6", "2", "`payload (length)`", "`u16`"), ("8", "256", "`payload (data)`", "`bytes(256)`"),
        ("total", "264", "-", "-")]
    burst = table_rows(section(text, "### Message `Burst`"))
    assert [(r[0], r[1]) for r in burst] == [("0", "4"), ("4", "4"), ("8", "2"), ("10", "256"), ("total", "266")]


def test_wire_layout_with_fields_after_a_variable_field_and_arrays():
    ir = load_ir("host_linux")
    msg = next(m for m in ir["messages"] if m["id"] == "Pdu")
    msg["fields"] = [
        {"id": "flag", "type": "bool", "c_type": "bool", "wire_max_bytes": 1},
        {"id": "taps", "type": "array", "elem": "i16", "count": 8, "c_type": "int16_t", "wire_max_bytes": 16},
        {"id": "payload", "type": "bytes", "max_bytes": 32, "c_type": "uint8_t", "wire_max_bytes": 34},
        {"id": "crc", "type": "u32", "c_type": "uint32_t", "wire_max_bytes": 4},
        {"id": "note | pipe", "type": "bytes", "max_bytes": 4, "c_type": "uint8_t", "wire_max_bytes": 6},
    ]
    msg["max_wire_bytes"] = 61
    rows = table_rows(section(plan_files(ir)["interfaces.md"], "### Message `Pdu`"))
    assert [(r[0], r[1], r[3]) for r in rows] == [
        ("0", "1", "`bool`"), ("1", "16", "`i16[8]`"), ("17", "2", "`u16`"), ("19", "32", "`bytes(32)`"),
        ("variable", "4", "`u32`"), ("variable", "2", "`u16`"), ("variable", "4", "`bytes(4)`"), ("total", "61", "-")]
    assert "offset at most 51" in rows[4][4] and "offset at most 55" in rows[5][4] and "offset at most 57" in rows[6][4]
    assert rows[5][2] == "`note \\| pipe (length)`"


def test_frame_header_layout(files):
    sec = section(files["interfaces.md"], "## Frame header between processes and domains")
    assert "24-byte header" in sec
    rows = table_rows(sec)
    assert [(r[0], r[1], r[2], r[3]) for r in rows] == [
        ("0", "4", "`type_hash32`", "`u32`"), ("4", "4", "`seq`", "`u32`"), ("8", "4", "`payload_len`", "`u32`"),
        ("12", "4", "`flags`", "`u32`"), ("16", "8", "`send_time_us`", "`u64`"), ("total", "24", "-", "-")]


def test_every_connection_is_documented(ir, files):
    text = files["interfaces.md"]
    assert len(re.findall(r"^### Connection `", text, re.M)) == len(ir["connections"])
    messages = {m["id"]: m for m in ir["messages"]}
    framed = []
    for conn in ir["connections"]:
        rows = dict((r[0], r[1]) for r in table_rows(section(text, f"### Connection `{conn['id']}`")))
        assert rows["From (uses port)"].startswith(f"`{conn['from']['instance']}.{conn['from']['port']}`")
        assert rows["To (provides port)"].startswith(f"`{conn['to']['instance']}.{conn['to']['port']}`")
        assert f"`{conn['from']['process']}`" in rows["From (uses port)"]
        assert f"`{conn['to']['domain']}`" in rows["To (provides port)"]
        assert rows["Interface and message"] == f"`{conn['interface']}` carrying `{conn['message']}`"
        assert rows["Class"] == conn["class"] and rows["Scope"] == conn["scope"]
        assert rows["Transport"].startswith(f"`{conn['transport']['id']}`")
        assert rows["Transport qualification"] == conn["transport"]["qualification"]
        assert rows["Queue depth"] == str(conn["queue_depth"])
        assert rows["Overflow policy"] == conn["overflow"]
        assert rows["Deadline"] == (f"{conn['deadline_us']} us" if conn["deadline_us"] else "none")
        if conn["scope"] == "intra_process":
            assert rows["Frame on the link"].startswith("none")
        else:
            framed.append(conn["id"])
            assert rows["Frame on the link"].startswith(
                f"24 + {messages[conn['message']]['max_wire_bytes']} = {24 + messages[conn['message']]['max_wire_bytes']} bytes")
    header = section(text, "## Frame header between processes and domains")
    for conn in ir["connections"]:
        assert (f"`{conn['id']}`" in header) == (conn["id"] in framed)
    assert rows["Deadline"] is not None
    c = next(c for c in ir["connections"] if c["id"] == "c_mac_phy")
    assert dict((r[0], r[1]) for r in table_rows(section(text, "### Connection `c_mac_phy`")))["Deadline"] == "2000 us"
    assert c["deadline_us"] == 2000


# ------------------------------------------------------------------ memory
def test_memory_ledger_matches_the_ir(ir, files):
    text = files["memory.md"]
    rows = table_rows(section(text, "## Per instance"))
    insts = {i["id"]: i for i in ir["instances"]}
    assert len(rows) == len(ir["memory_ledger"]) + 1
    for row, entry in zip(rows, ir["memory_ledger"]):
        inst = insts[entry["instance"]]
        assert row == [f"`{inst['id']}`", f"`{inst['process']}`", inst["memory_profile"], str(entry["stack_bytes"]),
                       str(entry["message_pool_bytes"]), str(entry["total_bytes_estimate"])]
    total = sum(e["total_bytes_estimate"] for e in ir["memory_ledger"])
    assert rows[-1][0] == "total" and rows[-1][-1] == str(total)
    assert rows[-1][3] == str(sum(e["stack_bytes"] for e in ir["memory_ledger"]))

    proc_rows = table_rows(section(text, "## Per process"))
    assert [r[0] for r in proc_rows[:-1]] == [f"`{p['id']}`" for p in ir["processes"]]
    ledger = {e["instance"]: e for e in ir["memory_ledger"]}
    for row, proc in zip(proc_rows, ir["processes"]):
        assert row[-1] == str(sum(ledger[i]["total_bytes_estimate"] for i in proc["instances"]))
        assert row[3] == ", ".join(f"`{i}`" for i in proc["instances"])
    assert proc_rows[-1][-1] == str(total)
    assert sum(int(r[-1]) for r in proc_rows[:-1]) == total

    pool_rows = table_rows(section(text, "## How the message pool estimate is derived"))
    assert len(pool_rows) == len(ir["connections"])
    for entry in ir["memory_ledger"]:
        mine = [int(r[5]) for r in pool_rows if r[0] == f"`{entry['instance']}`"]
        assert sum(mine) == entry["message_pool_bytes"]
    for row in pool_rows:
        assert int(row[3]) * int(row[4]) == int(row[5])


def test_memory_claims_are_stated_with_their_limits(ir, files):
    text = files["memory.md"]
    claims = section(text, "## What the profiles claim and what they do not")
    assert "Generated code and the runtime never call the allocator, on any target." in claims
    assert "No claim is made about the whole process" in claims
    assert "On Linux the claim covers generated code, the runtime and the checked user contexts." in claims
    assert "On an RTOS built with dynamic allocation switched off" in claims
    assert "`MANAGED` is not checked" in claims
    assert ("host simulator" in claims) == any(p["execution"] == "freertos_posix_sim" for p in ir["processes"])
    assert "They are not measurements" in text
    profile_rows = table_rows(section(text, "## Memory profiles"))
    assert [r[0] for r in profile_rows] == ["`STATIC_ONLY`", "`NO_HEAP`", "`INIT_ONLY`", "`MANAGED`"]
    for row in profile_rows:
        using = [f"`{i['id']}`" for i in ir["instances"] if f"`{i['memory_profile']}`" == row[0]]
        assert row[3] == (", ".join(using) or "none")


def test_ledger_mismatch_is_reported_not_papered_over():
    ir = load_ir("host_linux")
    ir["memory_ledger"][0]["message_pool_bytes"] += 1
    text = plan_files(ir)["memory.md"]
    assert "breakdown is omitted because it does not reproduce the ledger" in text


# ------------------------------------------------------------------ through the CLI
def test_wf_generate_writes_docs_next_to_sca(tmp_path):
    out = tmp_path / "out"
    cmd = [sys.executable, "-m", "wf", "generate", str(REF_MODEL), "--deployment", "host_split",
           "--backends", "sca,docs", "--out", str(out), "--user-dir", str(tmp_path / "user")]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    docs_dir = out / "gen" / "docs"
    on_disk = {p.name: p.read_text(encoding="utf-8") for p in docs_dir.iterdir()}
    assert on_disk == plan_files(load_ir("host_split"))
    assert (out / "gen" / "sca" / "README.md").is_file(), "the README's ../sca link has a target"
    # generating twice changes nothing
    first = {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*") if p.is_file()}
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    second = {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*") if p.is_file()}
    assert first == second
