"""Wire codec golden vectors.

The expected bytes are computed here, in Python, straight from the wire rules of
docs/contracts.md section 4 and the message definitions in the model file. Nothing from
the generator is reused for that. The test then writes a small C driver that feeds the
vectors, and malformed variants of them, through the generated `<Msg>_encode` and
`<Msg>_decode`, compiles it against wf.h and runs it.

This needs a C compiler but not the runtime library: the codecs only use the inline
helpers of wf.h.
"""
from __future__ import annotations

import json
import random
import re
import struct
import subprocess

import pytest

from native_support import GEN_FLAGS, REF_MODEL, RELAY_MODEL, RUNTIME, generate, need_tools, plan_ir

SCALARS = {   # wire type: (struct format, C type, bytes)
    "u8": ("<B", "uint8_t", 1), "u16": ("<H", "uint16_t", 2), "u32": ("<I", "uint32_t", 4), "u64": ("<Q", "uint64_t", 8),
    "i8": ("<b", "int8_t", 1), "i16": ("<h", "int16_t", 2), "i32": ("<i", "int32_t", 4), "i64": ("<q", "int64_t", 8),
    "f32": ("<f", "float", 4), "f64": ("<d", "double", 8), "bool": ("<?", "bool", 1),
}
UNSIGNED = {"u8": 8, "u16": 16, "u32": 32, "u64": 64}
SIGNED = {"i8": 8, "i16": 16, "i32": 32, "i64": 64}
SPECIAL_F32 = [0x00000000, 0x80000000, 0x3FC00000, 0x7F800000, 0xFF800000, 0x7FC00000, 0x00000001, 0x7F7FFFFF]
SPECIAL_F64 = [0x0, 0x8000000000000000, 0x3FF8000000000000, 0x7FF0000000000000, 0x7FF8000000000000, 0x1,
               0x7FEFFFFFFFFFFFFF, 0xC000000000000000]


# --------------------------------------------------------------------------- reference encoder (Python)

def scalar_value(wire: str, mode: str, rng: random.Random):
    """A value of one scalar type. Floats are carried as raw bit patterns so NaN survives."""
    if wire in UNSIGNED:
        top = (1 << UNSIGNED[wire]) - 1
        return {"zero": 0, "max": top, "min": 0}.get(mode, rng.randint(0, top))
    if wire in SIGNED:
        bits = SIGNED[wire]
        low, high = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
        return {"zero": 0, "max": high, "min": low}.get(mode, rng.randint(low, high))
    if wire == "bool":
        return {"zero": False, "max": True, "min": False}.get(mode, rng.random() < 0.5)
    special = SPECIAL_F32 if wire == "f32" else SPECIAL_F64
    if mode == "zero":
        return special[0]
    if mode == "max":
        return special[3]
    if mode == "min":
        return special[4]
    return rng.choice(special) if rng.random() < 0.5 else rng.getrandbits(32 if wire == "f32" else 64)


def scalar_bytes(wire: str, value) -> bytes:
    if wire == "f32":
        return struct.pack("<I", value)
    if wire == "f64":
        return struct.pack("<Q", value)
    return struct.pack(SCALARS[wire][0], value)


def make_values(fields: list[dict], mode: str, rng: random.Random) -> dict:
    values = {}
    for f in fields:
        if f["type"] == "bytes":
            n = {"zero": 0, "max": f["max_bytes"], "min": 1 if f["max_bytes"] else 0}.get(mode, rng.randint(0, f["max_bytes"]))
            values[f["id"]] = bytes(rng.getrandbits(8) for _ in range(n))
        elif f["type"] == "array":
            values[f["id"]] = [scalar_value(f["elem"], mode, rng) for _ in range(f["count"])]
        else:
            values[f["id"]] = scalar_value(f["type"], mode, rng)
    return values


def encode(fields: list[dict], values: dict) -> bytes:
    """Section 4 of the contracts: fields in order, little endian, no padding."""
    out = b""
    for f in fields:
        v = values[f["id"]]
        if f["type"] == "bytes":
            out += struct.pack("<H", len(v)) + v
        elif f["type"] == "array":
            out += b"".join(scalar_bytes(f["elem"], e) for e in v)
        else:
            out += scalar_bytes(f["type"], v)
    return out


def max_wire_bytes(fields: list[dict]) -> int:
    total = 0
    for f in fields:
        if f["type"] == "bytes":
            total += 2 + f["max_bytes"]
        elif f["type"] == "array":
            total += SCALARS[f["elem"]][2] * f["count"]
        else:
            total += SCALARS[f["type"]][2]
    return total


def offsets(fields: list[dict], values: dict) -> dict[str, int]:
    """Byte offset of every field in the encoding of `values`."""
    result, pos = {}, 0
    for f in fields:
        result[f["id"]] = pos
        pos += len(encode([f], values))
    return result


def malformed(fields: list[dict], values: dict) -> list[tuple[str, bytes]]:
    """Inputs every decoder must reject, each with the reason."""
    good = encode(fields, values)
    off = offsets(fields, values)
    bad: list[tuple[str, bytes]] = []
    for cut in range(len(good)):
        bad.append((f"truncated to {cut} of {len(good)} bytes", good[:cut]))
    bad.append(("one trailing byte", good + b"\x00"))
    bad.append(("many trailing bytes", good + bytes(64)))
    for f in fields:
        start = off[f["id"]]
        if f["type"] == "bool" or (f["type"] == "array" and f["elem"] == "bool"):
            for index in range(f.get("count", 1)):
                for value in (2, 0x80, 0xFF):
                    raw = bytearray(good)
                    raw[start + index] = value
                    bad.append((f"bool {f['id']}[{index}] = {value}", bytes(raw)))
        if f["type"] == "bytes":
            used = len(values[f["id"]])
            end = start + 2 + used
            over = f["max_bytes"] + 1
            # A length above the maximum, with that many bytes really present.
            bad.append((f"{f['id']} length {over} above max_bytes {f['max_bytes']}",
                        good[:start] + struct.pack("<H", over) + bytes(over) + good[end:]))
            bad.append((f"{f['id']} length 65535", good[:start] + b"\xff\xff" + good[start + 2:]))
            # A length that promises one byte more than the input holds.
            if used < f["max_bytes"]:
                bad.append((f"{f['id']} length says {used + 1}, input holds {used}",
                            good[:start] + struct.pack("<H", used + 1) + good[start + 2:]))
            if used > 0:
                bad.append((f"{f['id']} length says {used - 1}, input holds {used}",
                            good[:start] + struct.pack("<H", used - 1) + good[start + 2:]))
    return bad


# --------------------------------------------------------------------------- C driver

def c_bytes(data: bytes) -> str:
    return ", ".join(f"0x{b:02x}" for b in data) if data else "0"


def c_scalar_assign(target: str, wire: str, value) -> str:
    if wire == "f32":
        return f"{{ uint32_t bits = 0x{value:08x}u; memcpy(&{target}, &bits, 4); }}"
    if wire == "f64":
        return f"{{ uint64_t bits = 0x{value:016x}ull; memcpy(&{target}, &bits, 8); }}"
    if wire == "bool":
        return f"{target} = {'true' if value else 'false'};"
    if wire in SIGNED:
        low = -(1 << (SIGNED[wire] - 1))
        literal = f"(-{-(low + 1)}ll - 1)" if value == low else f"{value}ll"
        return f"{target} = ({SCALARS[wire][1]}){literal};"
    return f"{target} = ({SCALARS[wire][1]})0x{value:x}ull;"


def c_assign(fields: list[dict], values: dict, var: str = "m") -> list[str]:
    lines = []
    for f in fields:
        v = values[f["id"]]
        if f["type"] == "bytes":
            lines.append(f"{var}.{f['id']}_len = {len(v)}u;")
            if v:
                lines.append(f"{{ static const uint8_t data[] = {{ {c_bytes(v)} }}; memcpy({var}.{f['id']}, data, sizeof data); }}")
        elif f["type"] == "array":
            for index, element in enumerate(v):
                lines.append(c_scalar_assign(f"{var}.{f['id']}[{index}]", f["elem"], element))
        else:
            lines.append(c_scalar_assign(f"{var}.{f['id']}", f["type"], v))
    return lines


def c_compare(name: str, fields: list[dict]) -> str:
    """Field by field comparison written by this test: bit exact, bytes fields up to their length."""
    lines = [f"static int same_{name}(const void *pa, const void *pb)", "{",
             f"    const {name} *a = (const {name} *)pa;", f"    const {name} *b = (const {name} *)pb;"]
    for f in fields:
        fid = f["id"]
        if f["type"] == "bytes":
            lines.append(f"    if (a->{fid}_len != b->{fid}_len || memcmp(a->{fid}, b->{fid}, a->{fid}_len) != 0) return 0;")
        elif f["type"] == "array":
            lines.append(f"    if (sizeof a->{fid} != {SCALARS[f['elem']][2] * f['count']}u) return 0;")
            lines.append(f"    if (memcmp(a->{fid}, b->{fid}, sizeof a->{fid}) != 0) return 0;")
        else:
            lines.append(f"    if (sizeof a->{fid} != {SCALARS[f['type']][2]}u) return 0;")
            lines.append(f"    if (memcmp(&a->{fid}, &b->{fid}, sizeof a->{fid}) != 0) return 0;")
    lines += ["    return 1;", "}", ""]
    return "\n".join(lines)


DRIVER_HEAD = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "wf/wf.h"
%(includes)s

typedef wf_status (*encode_fn)(const void *msg, uint8_t *buf, size_t cap, size_t *len);
typedef wf_status (*decode_fn)(const uint8_t *buf, size_t len, void *msg);
typedef int (*same_fn)(const void *a, const void *b);

static unsigned long g_checks, g_failures;

#define CHECK(cond, ...) do { g_checks++; if (!(cond)) { g_failures++; printf("FAIL: " __VA_ARGS__); printf("\n"); } } while (0)

/* Decode from a heap copy of exactly `len` bytes so that a read past the end is an
 * address sanitizer error, not luck. */
static wf_status decode_exact(decode_fn decode, const uint8_t *data, size_t len, void *msg)
{
    uint8_t *copy = malloc(len ? len : 1u);
    wf_status st;
    if (copy == NULL) { abort(); }
    memcpy(copy, data, len);
    st = decode(copy, len, msg);
    free(copy);
    return st;
}

static void good_vector(const char *name, int index, encode_fn encode, decode_fn decode, same_fn same,
                        const void *msg, void *scratch, size_t msg_size, const uint8_t *want, size_t want_len,
                        size_t max_wire)
{
    enum { CAP = 4096, GUARD = 0xEE };
    uint8_t *buf = malloc(CAP);
    size_t len = 12345u;
    wf_status st;

    if (buf == NULL) { abort(); }
    CHECK(want_len <= max_wire, "%%s #%%d: reference size %%zu above MAX_WIRE_BYTES %%zu", name, index, want_len, max_wire);

    memset(buf, GUARD, CAP);
    st = encode(msg, buf, CAP, &len);
    CHECK(st == WF_OK, "%%s #%%d: encode returned %%d", name, index, (int)st);
    CHECK(len == want_len, "%%s #%%d: encoded %%zu bytes, reference has %%zu", name, index, len, want_len);
    CHECK(len == want_len && memcmp(buf, want, want_len) == 0, "%%s #%%d: encoded bytes differ from the reference", name, index);
    for (size_t i = want_len; i < CAP; i++) {
        if (buf[i] != GUARD) { CHECK(0, "%%s #%%d: encode wrote past its output at %%zu", name, index, i); break; }
    }
    free(buf);

    /* Exactly enough room works; one byte less is WF_TOO_SMALL and writes nothing past cap. */
    buf = malloc(want_len ? want_len : 1u);
    if (buf == NULL) { abort(); }
    st = encode(msg, buf, want_len, &len);
    CHECK(st == WF_OK && len == want_len && memcmp(buf, want, want_len) == 0, "%%s #%%d: encode into an exact buffer", name, index);
    free(buf);
    if (want_len > 0u) {
        buf = malloc(want_len);
        if (buf == NULL) { abort(); }
        CHECK(encode(msg, buf, want_len - 1u, &len) == WF_TOO_SMALL, "%%s #%%d: cap one short is not WF_TOO_SMALL", name, index);
        CHECK(encode(msg, buf, 0u, &len) == WF_TOO_SMALL, "%%s #%%d: cap 0 is not WF_TOO_SMALL", name, index);
        free(buf);
    }

    memset(scratch, 0x5A, msg_size);
    st = decode_exact(decode, want, want_len, scratch);
    CHECK(st == WF_OK, "%%s #%%d: decode of the reference returned %%d", name, index, (int)st);
    CHECK(st == WF_OK && same(msg, scratch), "%%s #%%d: decoded fields differ", name, index);
}

static void bad_vector(const char *name, const char *why, decode_fn decode, void *scratch, const uint8_t *data, size_t len)
{
    wf_status st = decode_exact(decode, data, len, scratch);
    CHECK(st == WF_INVALID, "%%s: decode accepted or misreported a malformed input (%%s): status %%d", name, why, (int)st);
}
"""


def build_driver(messages: list[dict], seed: int) -> tuple[str, int, int]:
    rng = random.Random(seed)
    parts = [DRIVER_HEAD % {"includes": "\n".join(f'#include "{m["id"]}.h"' for m in messages)}]
    body: list[str] = []
    good_count = bad_count = 0
    for msg in messages:
        name, fields = msg["id"], msg["fields"]
        parts.append(c_compare(name, fields))
        body.append(f"    /* ---- {name} ---- */")
        body.append(f"    CHECK({name.upper()}_MAX_WIRE_BYTES == {max_wire_bytes(fields)}u, \"{name}: MAX_WIRE_BYTES is %u, "
                    f"the wire rules give {max_wire_bytes(fields)}\", (unsigned){name.upper()}_MAX_WIRE_BYTES);")
        vectors = [make_values(fields, mode, rng) for mode in ("zero", "max", "min")]
        vectors += [make_values(fields, "random", rng) for _ in range(24)]
        for index, values in enumerate(vectors):
            want = encode(fields, values)
            body.append("    {")
            body.append(f"        static {name} m, scratch;")
            body.append(f"        static const uint8_t want[] = {{ {c_bytes(want)} }};")
            body.append("        memset(&m, 0xA5, sizeof m);")
            body += [f"        {line}" for line in c_assign(fields, values)]
            body.append(f"        good_vector(\"{name}\", {index}, {name}_encode, {name}_decode, same_{name}, &m, &scratch, "
                        f"sizeof m, want, {len(want)}u, {name.upper()}_MAX_WIRE_BYTES);")
            body.append("    }")
            good_count += 1
        # Malformed inputs derived from the fullest, the emptiest and a random vector.
        for values in (vectors[0], vectors[1], vectors[5]):
            for why, data in malformed(fields, values):
                body.append("    {")
                body.append(f"        static {name} scratch;")
                body.append(f"        static const uint8_t data[] = {{ {c_bytes(data)} }};")
                body.append(f"        bad_vector(\"{name}\", \"{why}\", {name}_decode, &scratch, data, {len(data)}u);")
                body.append("    }")
                bad_count += 1
        # A message whose own length field is out of range cannot be encoded.
        for f in fields:
            if f["type"] == "bytes":
                body.append("    {")
                body.append(f"        static {name} m;")
                body.append("        static uint8_t buf[4096];")
                body.append("        size_t len = 0;")
                body += [f"        {line}" for line in c_assign(fields, vectors[0])]
                body.append(f"        m.{f['id']}_len = {f['max_bytes'] + 1}u;")
                body.append(f"        CHECK({name}_encode(&m, buf, sizeof buf, &len) == WF_INVALID, "
                            f"\"{name}: encode accepted {f['id']}_len above the maximum\");")
                body.append("    }")
    parts.append("int main(void)\n{")
    parts += body
    parts.append('    printf("CODEC_RESULT checks=%lu failures=%lu\\n", g_checks, g_failures);')
    parts.append("    return g_failures == 0u ? 0 : 1;\n}\n")
    return "\n".join(parts), good_count, bad_count


# --------------------------------------------------------------------------- tests

CASES = [("ref", REF_MODEL, "host_linux"), ("relay", RELAY_MODEL, "one")]


@pytest.mark.parametrize("label,model,deployment", CASES, ids=[c[0] for c in CASES])
def test_reference_encoder_matches_contract_example(label, model, deployment):
    """Sanity check of the Python reference itself, against the layout given in the contracts."""
    fields = [{"id": "seq", "type": "u32"}, {"id": "dst", "type": "u16"}, {"id": "payload", "type": "bytes", "max_bytes": 256}]
    data = encode(fields, {"seq": 0x01020304, "dst": 0xBEEF, "payload": b"\xaa\xbb\xcc"})
    assert data == bytes.fromhex("04030201" "efbe" "0300" "aabbcc")
    assert max_wire_bytes(fields) == 4 + 2 + 2 + 256


@pytest.mark.parametrize("label,model,deployment", CASES, ids=[c[0] for c in CASES])
def test_header_constants_match_wire_rules(label, model, deployment, tmp_path):
    messages = json.loads(model.read_text())["messages"]
    generate(model, deployment, tmp_path / "out", tmp_path / "user")
    ir = plan_ir(model, deployment)
    by_id = {m["id"]: m for m in ir["messages"]}
    for msg in messages:
        header = (tmp_path / "out" / "gen" / "common" / f"{msg['id']}.h").read_text()
        size = int(re.search(rf"#define {msg['id'].upper()}_MAX_WIRE_BYTES (\d+)u", header).group(1))
        assert size == max_wire_bytes(msg["fields"]) == by_id[msg["id"]]["max_wire_bytes"]
        hash32 = re.search(rf"#define {msg['id'].upper()}_TYPE_HASH32 0x([0-9a-f]{{8}})u", header).group(1)
        assert hash32 == by_id[msg["id"]]["type_hash"][:8]
        assert f'"{by_id[msg["id"]]["type_hash"]}"' in header


@pytest.mark.parametrize("label,model,deployment", CASES, ids=[c[0] for c in CASES])
@pytest.mark.parametrize("compiler", ["gcc", "aarch64-linux-gnu-gcc"])
def test_codec_golden_vectors(label, model, deployment, compiler, tmp_path):
    need_tools(compiler)
    messages = json.loads(model.read_text())["messages"]
    out = tmp_path / "out"
    generate(model, deployment, out, tmp_path / "user")
    source, good, bad = build_driver(messages, seed=20240607)
    assert good >= 27 * len(messages) and bad > 20 * len(messages)
    driver = tmp_path / "codec_driver.c"
    driver.write_text(source)
    common = out / "gen" / "common"
    exe = tmp_path / "codec_driver"
    base = [compiler, "-std=c11", "-O1", "-g", "-Wall", "-Wextra", f"-I{RUNTIME / 'include'}", f"-I{common}"]
    codecs = [str(common / f"{m['id']}_codec.c") for m in messages]

    # The generated codecs must compile clean with the flags of generated code.
    for codec in codecs:
        subprocess.run([compiler, *GEN_FLAGS, f"-I{RUNTIME / 'include'}", f"-I{common}", "-fsyntax-only", codec],
                       check=True, capture_output=True, text=True)

    if compiler == "gcc":
        runner: list[str] = []
        sanitized = subprocess.run([*base, "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                                    str(driver), *codecs, "-o", str(exe)], capture_output=True, text=True)
        if sanitized.returncode != 0:   # no sanitizer runtime on this machine: plain build
            subprocess.run([*base, str(driver), *codecs, "-o", str(exe)], check=True, capture_output=True, text=True)
    else:
        need_tools("qemu-aarch64")      # the same vectors on a second ABI, run under user-mode emulation
        runner = ["qemu-aarch64"]
        subprocess.run([*base, "-static", str(driver), *codecs, "-o", str(exe)], check=True, capture_output=True, text=True)
    proc = subprocess.run([*runner, str(exe)], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-4000:]
    result = re.search(r"CODEC_RESULT checks=(\d+) failures=(\d+)", proc.stdout)
    assert result, proc.stdout[-2000:]
    assert int(result.group(2)) == 0
    assert int(result.group(1)) >= good * 8 + bad
