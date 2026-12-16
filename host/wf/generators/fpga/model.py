"""FPGA view of the resolved IR: register maps, stream ports and the PL top-level netlist.

Everything here is a pure function of the IR. Nothing is written to disk and nothing
depends on the host (no paths, no time).
"""
from __future__ import annotations

import hashlib
import struct

REGMAP_LAYOUT = 1          # revision of the standard-register layout below
REG_BYTES = 4
STD_REGS = (("ID", 0x00), ("VERSION", 0x04), ("CONTROL", 0x08), ("STATUS", 0x0C))
PROP_BASE = 0x10
CONTROL_ENABLE_BIT = 0
CONTROL_SOFT_RESET_BIT = 1

TYPE_BITS = {"u8": 8, "u16": 16, "u32": 32, "u64": 64, "i8": 8, "i16": 16, "i32": 32, "i64": 64,
             "bool": 1, "f32": 32, "f64": 64}
AXI_LITE_TRANSPORT = "axi_lite"

# FPGA-XCVR task 1 (review 07 F-3, W-LINK-02): a CPU <-> FPGA connection bound to axi_lite is carried
# by the AXI4-Lite command mailbox (hdl/wf_cmd_mailbox.sv) when its message fits; a larger one stays
# an AXI4-Stream packet (and the compiler warns W-LINK-02). Same value as wf.resolve.
MBOX_MAX_BYTES = 256
MBOX_FIXED_REGS = (
    ("MBOX_STATUS", "w1c", "Mailbox status: bit0 CMD_BUSY (r), bit1 CMD_OVERFLOW (write 1 to clear), "
                           "bit2 REP_VALID (write 1 to free the reply registers), bit3 IRQ (r)."),
    ("MBOX_DOORBELL", "wo", "Write bit0 = 1 to post the staged command; refused (CMD_OVERFLOW) while CMD_BUSY. "
                            "Reads as 0."),
    ("MBOX_IRQ_EN", "rw", "Interrupt enables: bit0 reply held, bit1 command overflow."),
    ("MBOX_CMD_OP", "rw", "Operation id of the staged command (bits 7:0, MBOX_OP_* constants)."),
    ("MBOX_CMD_LEN", "rw", "Length of the staged command arguments in bytes (bits 15:0)."),
    ("MBOX_REP_OP", "ro", "Operation id of the held reply (bits 7:0, MBOX_REP_* constants)."),
    ("MBOX_REP_LEN", "ro", "Length of the held reply in bytes (bits 15:0)."),
    ("MBOX_COUNT", "ro", "Bits 15:0 commands taken by the core, bits 31:16 replies taken from it (wrap)."),
)


class FpgaBackendError(ValueError):
    """The IR asks for something the FPGA backend cannot generate."""


def component_id_value(component_id: str) -> int:
    """ID register constant: first 32 bits of SHA-256("waveforge.fpga.component:" + id)."""
    h = hashlib.sha256(("waveforge.fpga.component:" + component_id).encode("utf-8")).hexdigest()
    return int(h[:8], 16)


def version_value(tool_version: str) -> int:
    """VERSION register constant: layout revision and the tool's semantic version."""
    parts = []
    for text in (tool_version.split(".") + ["0", "0", "0"])[:3]:
        digits = "".join(ch for ch in text if ch.isdigit())
        parts.append(min(int(digits or "0"), 255))
    return (REGMAP_LAYOUT << 24) | (parts[0] << 16) | (parts[1] << 8) | parts[2]


def raw_value(ptype: str, value) -> int:
    """Register bit pattern of a property value (two's complement, IEEE 754 for floats)."""
    bits = TYPE_BITS[ptype]
    if ptype == "bool":
        return 1 if value else 0
    if ptype == "f32":
        return struct.unpack("<I", struct.pack("<f", float(value)))[0]
    if ptype == "f64":
        return struct.unpack("<Q", struct.pack("<d", float(value)))[0]
    return int(value) & ((1 << bits) - 1)


def _unique_upper(names: list[str], what: str, component: str) -> None:
    seen: dict[str, str] = {}
    for name in names:
        key = name.upper()
        if key in seen and seen[key] != name:
            raise FpgaBackendError(
                f"component '{component}': {what} ids '{seen[key]}' and '{name}' differ only in case; "
                "the FPGA backend derives upper-case register and constant names from them")
        seen[key] = name


def _port_view(port: dict, interfaces: dict, messages: dict) -> dict:
    msg = messages[interfaces[port["interface"]]["message"]]
    return {
        "id": port["id"],
        "upper": port["id"].upper(),
        "direction": port["direction"],
        "interface": port["interface"],
        "message": msg["id"],
        "max_bytes": msg["max_wire_bytes"],
        "type_hash32": msg["type_hash32"],
        "optional": bool(port.get("optional", False)),
        # AXI4-Stream role of the shell and of the core for this port
        "role": "s" if port["direction"] == "provides" else "m",
        "sig": ("s_" if port["direction"] == "provides" else "m_") + port["id"],
    }


# Part names of board packs that are not devices (host simulation, generic packs).
NOT_A_PART = {"", "verilator", "unspecified", "none"}


def has_device_part(process: dict, fpga: dict) -> bool:
    """True when the deployment targets a real device: a vendor project script makes sense."""
    part = str(fpga.get("part") or "").strip()
    return process["execution"] != "verilated_process" and part.lower() not in NOT_A_PART


RO_WRITE_RESPONSES = ("okay", "slverr")


def ro_write_response_of(board_id: str, fpga: dict) -> str:
    """BRESP for a write to a read-only register: board pack fpga.axi_lite_ro_write_response.

    "okay" (default): the write is ignored and answers OKAY, so a stray write can never raise a
    bus fault (on Arm an AXI SLVERR becomes a synchronous or SError abort). "slverr": the write is
    still ignored but answers SLVERR, for systems that want such writes reported. Review 05, F-11."""
    value = str(fpga.get("axi_lite_ro_write_response", "okay")).lower()
    if value not in RO_WRITE_RESPONSES:
        raise FpgaBackendError(f"board '{board_id}': fpga.axi_lite_ro_write_response is '{value}'; "
                               f"it must be one of {', '.join(RO_WRITE_RESPONSES)}")
    return value


def build_component(comp: dict, ir: dict, instances: list[str], mbox_ports: frozenset = frozenset(),
                    fpga_time: dict | None = None) -> dict:
    fpga = ir["board"].get("fpga") or {}
    for key in ("axi_lite_addr_bits", "axi_stream_data_bits"):
        if key not in fpga:
            raise FpgaBackendError(f"board '{ir['board']['id']}' has FPGA instances but its pack does not define fpga.{key}")
    addr_bits = int(fpga["axi_lite_addr_bits"])
    data_bits = int(fpga["axi_stream_data_bits"])
    # The library RTL refuses these values too (wf_axis_register_slice: DATA_W a multiple of 8),
    # but not every HDL tool stops on it; say it here, where the value comes from.
    if data_bits < 8 or data_bits % 8 != 0:
        raise FpgaBackendError(f"board '{ir['board']['id']}': fpga.axi_stream_data_bits is {data_bits}; "
                               "AXI4-Stream TDATA must be a whole number of bytes (8, 16, 32, ...)")
    if not 4 <= addr_bits <= 32:
        raise FpgaBackendError(f"board '{ir['board']['id']}': fpga.axi_lite_addr_bits is {addr_bits}; "
                               "it must be between 4 (the standard registers) and 32")
    ro_write_response = ro_write_response_of(ir["board"]["id"], fpga)
    interfaces = {i["id"]: i for i in ir["interfaces"]}
    messages = {m["id"]: m for m in ir["messages"]}
    cid = comp["id"]
    _unique_upper([p["id"] for p in comp["properties"]], "property", cid)
    _unique_upper([p["id"] for p in comp["ports"]], "port", cid)

    id_value = component_id_value(cid)
    ver_value = version_value(ir["tool_version"])
    regs = [
        {"name": "ID", "offset": 0x00, "access": "ro", "source": "constant", "bits": 32, "reset": id_value,
         "property": None, "part": None,
         "description": f"Component identifier: constant 0x{id_value:08X}, the first 32 bits of "
                        f"SHA-256(\"waveforge.fpga.component:{cid}\").",
         "fields": [{"name": "ID", "lsb": 0, "width": 32, "access": "ro", "reset": id_value,
                     "description": "Component identifier constant."}]},
        {"name": "VERSION", "offset": 0x04, "access": "ro", "source": "constant", "bits": 32, "reset": ver_value,
         "property": None, "part": None,
         "description": f"Register-map layout revision and generator version (WaveForge {ir['tool_version']}).",
         "fields": [
             {"name": "PATCH", "lsb": 0, "width": 8, "access": "ro", "reset": ver_value & 0xFF,
              "description": "Generator patch version."},
             {"name": "MINOR", "lsb": 8, "width": 8, "access": "ro", "reset": (ver_value >> 8) & 0xFF,
              "description": "Generator minor version."},
             {"name": "MAJOR", "lsb": 16, "width": 8, "access": "ro", "reset": (ver_value >> 16) & 0xFF,
              "description": "Generator major version."},
             {"name": "LAYOUT", "lsb": 24, "width": 8, "access": "ro", "reset": REGMAP_LAYOUT,
              "description": "Revision of the standard-register layout."}]},
        {"name": "CONTROL", "offset": 0x08, "access": "rw", "source": "software", "bits": 2, "reset": 0,
         "property": None, "part": None,
         "description": "Shell control. Bits 31:2 are reserved: they read as zero and writes to them are ignored.",
         "fields": [
             {"name": "ENABLE", "lsb": CONTROL_ENABLE_BIT, "width": 1, "access": "rw", "reset": 0,
              "description": "1 = the core may process data. Passed to the core as `enable`."},
             {"name": "SOFT_RESET", "lsb": CONTROL_SOFT_RESET_BIT, "width": 1, "access": "rw", "reset": 0,
              "description": "1 = hold the core in reset (level, not self-clearing). The register block and "
                             "the shell's stream register slices are not reset."}]},
        {"name": "STATUS", "offset": 0x0C, "access": "ro", "source": "core", "bits": 32, "reset": None,
         "property": None, "part": None,
         "description": "Status word driven by the core (`status` port); the layout belongs to the core.",
         "fields": [{"name": "STATUS", "lsb": 0, "width": 32, "access": "ro", "reset": None,
                     "description": "Core-defined."}]},
    ]
    props = []
    offset = PROP_BASE
    for prop in comp["properties"]:
        bits = TYPE_BITS[prop["type"]]
        words = 2 if bits == 64 else 1
        rw = prop["access"] == "readwrite"
        default_raw = raw_value(prop["type"], prop["default"])
        upper = prop["id"].upper()
        desc = prop.get("description", "") or ""
        view = {
            "id": prop["id"], "upper": upper, "index": prop["index"], "type": prop["type"],
            "bits": bits, "words": words, "rw": rw, "access": prop["access"], "offset": offset,
            "default": prop["default"], "default_raw": default_raw,
            "sig": "prop_" + prop["id"], "description": desc, "reg_names": [],
        }
        for word in range(words):
            if words == 1:
                name, part, word_bits = f"PROP_{upper}", None, bits
                word_reset = default_raw
            else:
                name, part, word_bits = f"PROP_{upper}_{'LO' if word == 0 else 'HI'}", ("lo" if word == 0 else "hi"), 32
                word_reset = (default_raw >> (32 * word)) & 0xFFFFFFFF
            what = "Read-write property" if rw else "Read-only (status) property"
            text = f"{what} `{prop['id']}` ({prop['type']})"
            if part:
                text += f", bits {32 * word + 31}:{32 * word}"
                if not rw and part == "hi":
                    text += "; holds the value captured when the LO word was last read"
            elif bits < 32:
                text += f" in bits {bits - 1}:0; the upper bits read as zero"
            text += "." + (f" {desc}" if desc else "")
            regs.append({
                "name": name, "offset": offset + REG_BYTES * word, "access": "rw" if rw else "ro",
                "source": "software" if rw else "core", "bits": word_bits,
                "reset": word_reset if rw else None, "property": prop["id"], "part": part,
                "description": text,
                "fields": [{"name": name, "lsb": 0, "width": word_bits, "access": "rw" if rw else "ro",
                            "reset": word_reset if rw else None, "description": text}],
            })
            view["reg_names"].append(name)
        props.append(view)
        offset += REG_BYTES * words
    all_ports = [_port_view(p, interfaces, messages) for p in comp["ports"]]
    mbox = _mailbox_view(all_ports, mbox_ports, offset, regs) if mbox_ports else None
    if mbox:
        offset = mbox["end"]
    span = offset
    if span > (1 << addr_bits):
        raise FpgaBackendError(
            f"component '{cid}': the register map needs {span} bytes but board '{ir['board']['id']}' gives "
            f"each AXI4-Lite slave {1 << addr_bits} bytes (fpga.axi_lite_addr_bits = {addr_bits})")
    for reg in regs:
        reg["index"] = reg["offset"] // REG_BYTES
        reg.setdefault("mbox", False)
        reg["mask"] = (1 << reg["bits"]) - 1
    time_input = bool((fpga_time or {}).get("input"))
    stamp_ports = set((fpga_time or {}).get("stamp_ports", []))
    for p in all_ports:
        p["mbox"] = p["id"] in mbox_ports
        p["stamp"] = p["id"] in stamp_ports and not p["mbox"]
    ports = [p for p in all_ports if not p["mbox"]]          # AXI4-Stream ports of the shell and core
    return {
        "id": cid, "upper": cid.upper(), "kind": comp["kind"], "description": comp.get("description", ""),
        "instances": instances,
        "addr_bits": addr_bits, "idx_bits": addr_bits - 2, "data_bits": data_bits, "keep_bits": data_bits // 8,
        "id_value": id_value, "version_value": ver_value,
        "regs": regs, "props": props, "span": span, "reg_count": len(regs),
        "has_unmapped": span < (1 << addr_bits),
        # Review 05, F-11: BRESP of a write to a read-only register (OKAY unless the pack asks for SLVERR).
        "ro_write_response": ro_write_response, "ro_write_slverr": ro_write_response == "slverr",
        "ports": ports, "all_ports": all_ports, "mbox": mbox,
        # FPGA-XCVR / WINNF-TIME S13: time_ns into the shell (core input and/or TUSER stamps)
        "time_input": time_input, "time": time_input or any(p["stamp"] for p in ports),
        "provides": [p for p in ports if p["direction"] == "provides"],
        "uses": [p for p in ports if p["direction"] == "uses"],
    }


def _mailbox_view(all_ports: list[dict], mbox_ports: frozenset, base: int, regs: list[dict]) -> dict:
    """Command mailbox of a component: op ids, argument words and its registers (appended to regs)."""
    cmds = [p for p in all_ports if p["id"] in mbox_ports and p["direction"] == "provides"]
    reps = [p for p in all_ports if p["id"] in mbox_ports and p["direction"] == "uses"]
    words = max(1, max((p["max_bytes"] + 3) // 4 for p in cmds + reps))
    offset = base
    names = []

    def add(name: str, access: str, text: str) -> None:
        nonlocal offset
        regs.append({"name": name, "offset": offset, "access": access, "source": "mailbox", "bits": 32,
                     "reset": 0, "property": None, "part": None,
                     "mbox": True, "description": text,
                     "fields": [{"name": name, "lsb": 0, "width": 32, "access": access, "reset": 0,
                                 "description": text}]})
        names.append(name)
        offset += REG_BYTES

    for name, access, text in MBOX_FIXED_REGS:
        add(name, access, text)
    for i in range(words):
        add(f"MBOX_CMD_ARG{i}", "rw", f"Staged command argument word {i} (message bytes {4 * i}..{4 * i + 3}, little-endian).")
    for i in range(words):
        add(f"MBOX_REP_DATA{i}", "ro", f"Held reply word {i} (message bytes {4 * i}..{4 * i + 3}, little-endian).")
    return {
        "base": base, "base_idx": base // REG_BYTES, "end": offset, "words": words, "reg_names": names,
        "cmds": [dict(p, op=n) for n, p in enumerate(cmds)],
        "reps": [dict(p, op=n) for n, p in enumerate(reps)],
    }


DEFAULT_TIME_INCR = 0x0400_0000      # 4 ns per cycle, the library default (250 MHz)


def time_increment(board_id: str, fpga: dict) -> int:
    """Reset increment of the PL time counter, Q8.24 ns per cycle, from the pack's fpga.clock_hz."""
    hz = fpga.get("clock_hz")
    if not hz:
        return DEFAULT_TIME_INCR
    incr = round((1e9 / float(hz)) * (1 << 24))
    if not 1 <= incr <= 0xFFFF_FFFF:
        raise FpgaBackendError(f"board '{board_id}': fpga.clock_hz {hz} gives a clock period the PL time counter "
                               "cannot count (Q8.24 ns per cycle: between 3.92 MHz and 16.7 PHz)")
    return incr


def mailbox_bound(conn: dict, messages: dict) -> bool:
    """True when a connection with an FPGA end is carried by the AXI4-Lite command mailbox."""
    return (conn["transport"]["id"] == AXI_LITE_TRANSPORT
            and messages[conn["message"]]["max_wire_bytes"] <= MBOX_MAX_BYTES)


def build(ir: dict) -> dict | None:
    """Return the FPGA design view, or None when the IR places nothing on an FPGA."""
    fpga_instances = [i for i in ir["instances"] if i["target_kind"] == "fpga"]
    if not fpga_instances:
        return None
    processes = sorted({i["process"] for i in fpga_instances})
    if len(processes) != 1:
        raise FpgaBackendError(
            "the FPGA backend generates one PL top level per deployment, but the FPGA instances are spread "
            f"over the processes {', '.join(processes)}; place them in one process")
    process = next(p for p in ir["processes"] if p["id"] == processes[0])
    comp_defs = {c["id"]: c for c in ir["components"]}
    used = sorted({i["component"] for i in fpga_instances})
    fpga_ids = {i["id"] for i in fpga_instances}
    messages = {m["id"]: m for m in ir["messages"]}
    # Ports carried by the command mailbox, per component; every instance must agree.
    inst_comp = {i["id"]: i["component"] for i in fpga_instances}
    port_mode: dict[tuple[str, str], set] = {}
    for conn in ir["connections"]:
        # A connection between two FPGA instances stays an internal AXI4-Stream net.
        crosses = (conn["from"]["instance"] in fpga_ids) != (conn["to"]["instance"] in fpga_ids)
        for end in ("from", "to"):
            iid = conn[end]["instance"]
            if iid in fpga_ids:
                key = (inst_comp[iid], conn[end]["port"])
                port_mode.setdefault(key, set()).add(crosses and mailbox_bound(conn, messages))
    for (cid, pid), modes in sorted(port_mode.items()):
        if len(modes) > 1:
            raise FpgaBackendError(
                f"component '{cid}': port '{pid}' is bound to the AXI4-Lite command mailbox in one instance and "
                "to an AXI4-Stream in another; the shell is generated once per component, so bind it the same way")
    mbox_of = {cid: frozenset(pid for (c, pid), modes in port_mode.items() if c == cid and True in modes)
               for cid in used}
    time_of: dict[str, dict | None] = {}
    for inst in fpga_instances:
        mine = inst.get("fpga_time")
        if inst["component"] in time_of and time_of[inst["component"]] != mine:
            raise FpgaBackendError(
                f"component '{inst['component']}': its FPGA instances use implementations with different fpga_time "
                "settings; the shell is generated once per component")
        time_of[inst["component"]] = mine
    components = {cid: build_component(comp_defs[cid], ir, [i["id"] for i in fpga_instances if i["component"] == cid],
                                       mbox_of[cid], time_of[cid])
                  for cid in used}
    conns = {c["id"]: c for c in ir["connections"]}

    ext_in, ext_out, internal, mbox_in, mbox_out = [], [], [], [], []
    for conn in ir["connections"]:
        src_fpga = conn["from"]["instance"] in fpga_ids
        dst_fpga = conn["to"]["instance"] in fpga_ids
        if not (src_fpga or dst_fpga):
            continue
        msg = messages[conn["message"]]
        view = {
            "id": conn["id"], "message": conn["message"], "max_bytes": msg["max_wire_bytes"],
            "type_hash32": msg["type_hash32"], "queue_depth": conn["queue_depth"],
            "deadline_us": conn.get("deadline_us") or 0,
            "transport": conn["transport"]["id"], "implementation": conn["transport"].get("implementation"),
            "from": f"{conn['from']['instance']}.{conn['from']['port']}",
            "to": f"{conn['to']['instance']}.{conn['to']['port']}",
            "from_instance": conn["from"]["instance"], "from_port": conn["from"]["port"],
            "to_instance": conn["to"]["instance"], "to_port": conn["to"]["port"],
            "from_domain": conn["from"]["domain"], "to_domain": conn["to"]["domain"],
            "from_process": conn["from"]["process"], "to_process": conn["to"]["process"],
            "no_stream_bridge": conn["transport"]["id"] == AXI_LITE_TRANSPORT,
            "stamp": False,          # set below when the source port is stamped (TUSER)
        }
        if mailbox_bound(conn, messages) and not (src_fpga and dst_fpga):
            # FPGA-XCVR task 1: carried by the AXI4-Lite command mailbox of the FPGA instance.
            inst_id = conn["to"]["instance"] if dst_fpga else conn["from"]["instance"]
            port_id = conn["to"]["port"] if dst_fpga else conn["from"]["port"]
            mb = components[inst_comp[inst_id]]["mbox"]
            entry = next(p for p in (mb["cmds"] if dst_fpga else mb["reps"]) if p["id"] == port_id)
            view.update(kind="mbox_in" if dst_fpga else "mbox_out", sig=None, no_stream_bridge=False,
                        instance=inst_id, port=port_id, op=entry["op"], words=mb["words"],
                        mbox_base=mb["base"])
            (mbox_in if dst_fpga else mbox_out).append(view)
            continue
        if src_fpga and dst_fpga:
            view.update(kind="internal", sig="w_" + conn["id"])
            internal.append(view)
        elif dst_fpga:
            view.update(kind="cpu_to_fpga", sig="s_" + conn["id"])
            ext_in.append(view)
        else:
            view.update(kind="fpga_to_cpu", sig="m_" + conn["id"])
            ext_out.append(view)
    by_id = {v["id"]: v for v in ext_in + ext_out + internal}

    time_incr = time_increment(ir["board"]["id"], ir["board"].get("fpga") or {})

    instances = []
    window = 1 << next(iter(components.values()))["addr_bits"]
    for n, inst in enumerate(fpga_instances):
        comp = components[inst["component"]]
        bindings = []
        stream_ids = {p["id"] for p in comp["ports"]}
        for port, pview in zip([p for p in inst["ports"] if p["id"] in stream_ids], comp["ports"]):
            mine = [c for c in port["connections"] if c in by_id]
            if port["direction"] == "provides" and len(mine) > 1:
                raise FpgaBackendError(
                    f"instance '{inst['id']}': provides port '{port['id']}' has {len(mine)} connections "
                    f"({', '.join(mine)}). Fan-in to an FPGA port needs an explicit AXI4-Stream merger "
                    "component; the backend does not generate one")
            conn = by_id[mine[0]] if mine else None
            if conn is not None and pview["stamp"]:
                conn["stamp"] = True
            bindings.append({"port": pview, "conn": conn, "net": conn["sig"] if conn else None,
                             "open_net": None if conn else f"nc_{inst['id']}_{port['id']}"})
        values = []
        for prop, pview in zip(inst["properties"], comp["props"]):
            values.append({"id": prop["id"], "type": prop["type"], "rw": pview["rw"], "value": prop["value"],
                           "raw": raw_value(prop["type"], prop["value"]), "words": pview["words"],
                           "offset": pview["offset"], "bits": pview["bits"]})
        instances.append({
            "id": inst["id"], "component": comp, "description": inst.get("description", ""),
            "axil": f"{inst['id']}_s_axi", "bindings": bindings, "values": values,
            "suggested_offset": n * window, "clock": "clk", "reset": "rst_n",
            "irq": f"{inst['id']}_irq" if comp["mbox"] else None,
        })
    return {
        "model_id": ir["model_id"], "deployment": ir["deployment"], "tool_version": ir["tool_version"],
        "ir_digest": ir["ir_digest"], "board": ir["board"], "fpga": ir["board"].get("fpga") or {},
        "process": process, "verilated": process["execution"] == "verilated_process",
        "has_device_part": has_device_part(process, ir["board"].get("fpga") or {}),
        "top": f"{ir['model_id']}_pl_top",
        "components": [components[c] for c in used],
        "instances": instances,
        "ext_in": ext_in, "ext_out": ext_out, "internal": internal,
        "mbox_in": mbox_in, "mbox_out": mbox_out,
        # WINNF-TIME S13: one PL time counter in the top when any core wants the time
        "time": any(c["time"] for c in components.values()),
        "time_incr": time_incr, "time_ns_per_cycle": time_incr / float(1 << 24),
        "addr_bits": next(iter(components.values()))["addr_bits"],
        "data_bits": next(iter(components.values()))["data_bits"],
        "keep_bits": next(iter(components.values()))["keep_bits"],
        "window_bytes": window,
        "connections_all": conns,
    }
