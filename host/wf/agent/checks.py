"""Deterministic analysers: architecture rules on the model and user-code rules on user files.

No language model is involved. The architecture rules read the model, the board pack and
(through ``wf.compiler``) the resolved IR; the code rules read only user-owned sources and
never generated code. Every rule has a stable id, a default severity and a one-line
rationale in ``RULES``.

These are hints from static shape, not proofs: timing rules use the periods declared in
the model, not measurements, and the code rules use a token scanner, not a compiler.
"""
from __future__ import annotations

import math
import os
import shutil
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from pathlib import Path

from wf.agent import aep, cscan, sharedstate
from wf.agent.project import validate_model_obj
from wf.diagnostics import Diagnostics
from wf.lower import is_lowered, lower_model, needs_lowering, operations_of
from wf.model import load_json, load_pack
from wf.resolve import message_layout

SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
STRICT_PROFILES = ("STATIC_ONLY", "NO_HEAP")
CPP_SUFFIXES = (".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx")
SOURCE_SUFFIXES = (".c", ".h") + CPP_SUFFIXES
LIFECYCLE_HOOKS = ("on_initialize", "on_start", "on_stop", "on_release", "on_configure")
MAX_SOURCE_BYTES = 1024 * 1024
MAX_SOURCE_FILES = 2000

DEFAULT_THRESHOLDS = {
    "payload_ratio_warn": 0.80,          # A-ARCH-08: message size / transport payload limit
    "tight_deadline_us": 10000,          # A-ARCH-05: deadlines at or below this are "tight"
    "high_rate_period_us": 1000,         # A-ARCH-06: a source at or faster than this is "high rate"
    "shared_high_rate_min": 2,           # A-ARCH-06: this many high-rate sources on one context
    "fan_in_max": 8,                     # A-ARCH-12: inbound connections plus timers on one context
    "stack_floor_linux": 32768,          # A-ARCH-11
    "stack_floor_rtos": 2048,            # A-ARCH-11
    "cppcheck_timeout_s": 30,            # A-CODE-09
    "cppcheck_max_findings": 50,         # A-CODE-09
}


@dataclass(frozen=True)
class Rule:
    id: str
    scope: str        # "architecture" | "code"
    severity: str     # default severity; a finding may be raised or lowered by context
    title: str
    rationale: str
    fix: str


RULES: dict[str, Rule] = {r.id: r for r in [
    Rule("A-ARCH-01", "architecture", "warning", "RPMsg bound to a data link",
         "RPMsg is a small-message control channel with variable latency; data links need a bounded path.",
         "Bind the connection to shm_ring (or an AXI stream when one end is in the FPGA)."),
    Rule("A-ARCH-02", "architecture", "warning", "Deadline shorter than the receiver's timer period",
         "A context that also runs a slower periodic timer cannot promise a shorter reaction time on the same thread.",
         "Give the port its own context, shorten the timer period, or relax the deadline."),
    Rule("A-ARCH-03", "architecture", "info", "Cross-domain data link without a deadline",
         "A data link that crosses a domain boundary has no late-message policy unless a deadline is declared.",
         "Set deadline_us on the connection so late delivery is counted and reported."),
    Rule("A-ARCH-04", "architecture", "warning", "Queue too shallow for the declared rates",
         "If the producer's timer is faster than the consumer's service period, the queue fills between services.",
         "Raise queue_depth to at least ceil(consumer period / producer period), or change the overflow policy on purpose."),
    Rule("A-ARCH-05", "architecture", "warning", "Receiver runs below its sender on a tight deadline",
         "A lower-priority receiver in the same process can be starved by its higher-priority sender (priority inversion).",
         "Raise the receiving context's priority to at least the sender's, or handle the port on the sender's context."),
    Rule("A-ARCH-06", "architecture", "info", "Several high-rate handlers share one context",
         "Handlers on one context are serialised; several high-rate sources add their execution times to each other's latency.",
         "Split the handlers across contexts, or confirm the worst-case sum fits the shortest period."),
    Rule("A-ARCH-07", "architecture", "warning", "MANAGED instance feeds a strict instance",
         "A component that may allocate at run time has unbounded jitter; it sits upstream of a STATIC_ONLY or NO_HEAP component.",
         "Move the upstream implementation to INIT_ONLY or stricter, or decouple with a bounded queue and a deadline."),
    Rule("A-ARCH-08", "architecture", "warning", "Message close to or above the transport payload limit",
         "A message whose maximum wire size is above 80% of the transport limit leaves no room for growth; above 100% it cannot be sent.",
         "Shrink the message, split it, or bind a transport with a larger payload."),
    Rule("A-ARCH-09", "architecture", "warning", "Illustrative pack or transport in a deployment",
         "Illustrative packs and transports describe structure only; nothing generated for them has run on hardware.",
         "Treat the output as a starting point; import the vendor hardware description and qualify the pack before a hardware build."),
    Rule("A-ARCH-10", "architecture", "info", "Unused message, interface or component",
         "Definitions nothing refers to are dead weight in reviews and in generated traceability.",
         "Remove the element or connect it."),
    Rule("A-ARCH-11", "architecture", "warning", "Stack below the floor for the target kind",
         "A context stack below the platform floor overflows on the first deep call or library use.",
         "Raise stack_bytes to at least the floor for the target kind and measure the high-water mark."),
    Rule("A-ARCH-12", "architecture", "warning", "High fan-in on one context",
         "Many inbound connections and timers on one context make its worst-case latency hard to bound.",
         "Split the handlers across contexts or add an explicit multiplexer component."),
    Rule("A-ARCH-13", "architecture", "warning", "Missing implementation for a target kind a deployment needs",
         "A deployment places an instance on a domain kind the component has no implementation for.",
         "Add an implementation with that target_kind, or change the placement."),
    Rule("A-ARCH-14", "architecture", "warning", "Allocation property on a component that is not a device",
         "An allocation property states a capacity that a device grants and takes back (SCA CapacityManagement); "
         "on an application or service component nothing ever allocates against it.",
         "Move the property to the device component that owns the capacity, or drop 'allocation' from its kinds."),
    Rule("A-ARCH-15", "architecture", "warning", "Request with a reply but no reply handler on the client",
         "An operation with a reply is lowered to a request connection and a reply connection; the client "
         "implementation must handle the reply port or the reply has nowhere to go (the compiler reports E-EXEC-03).",
         "Add a handler for the reply port (<port>_<operation>_reply) to the client implementation, or remove the "
         "reply from the operation if the call is one-way."),
    Rule("A-ARCH-16", "architecture", "info", "Reply cannot be matched to its request",
         "A reply is correlated with its request by a field of the user's messages; when request and reply share "
         "no integer field, a late or repeated reply cannot be told apart from the current one.",
         "Give the request and the reply message a common integer field (for example a sequence number) and echo it."),
    Rule("A-ARCH-17", "architecture", "error", "Unsafe use of the direct transport",
         "direct calls the receiver's handler in the sender's thread, inside the sender's send or commit. That keeps "
         "the rule 'one context is serialised, no lock needed' only when the receiver has no timers, all its inputs "
         "are direct from one sender that has a single context, and the direct connections form no cycle.",
         "Bind the connection to local_queue: the handler then runs in the receiver's own context."),
    Rule("A-CODE-01", "code", "error", "Heap allocation in user code",
         "malloc/calloc/realloc/free/strdup and new/delete are forbidden after start-up in every profile but MANAGED.",
         "Use the generated loan API, a static pool, or allocate in on_initialize when the profile is INIT_ONLY."),
    Rule("A-CODE-02", "code", "error", "Standard container or wrapper without a bounded memory resource",
         "std::vector, std::string, std::map, std::function and std::shared_ptr allocate from the global heap.",
         "Use std::pmr containers over a fixed buffer resource, std::array, or a fixed-capacity type."),
    Rule("A-CODE-03", "code", "warning", "Unbounded stack use (alloca or variable-length array)",
         "alloca and variable-length arrays size the stack at run time, which defeats the declared stack budget.",
         "Use a fixed-size array sized by a constant."),
    Rule("A-CODE-04", "code", "warning", "Blocking or non-real-time call in a hook",
         "Hooks run on the model's execution contexts and must not block: no sleeps, console or file I/O, or untimed locks.",
         "Move the work to a non-real-time context, use the runtime's timers, or use a trylock with a fallback."),
    Rule("A-CODE-05", "code", "warning", "Handler keeps the message pointer",
         "msg is valid only during the handler call; storing it (or a pointer into it) reads freed pool memory later.",
         "Copy the fields you need into the component state."),
    Rule("A-CODE-06", "code", "warning", "Unchecked result of a generated send, commit or loan",
         "send, commit and loan report queue-full and pool-empty through wf_status; ignoring it hides lost messages.",
         "Test the returned wf_status and count or handle the failure."),
    Rule("A-CODE-07", "code", "warning", "Recursion",
         "Recursive functions have no static stack bound.",
         "Rewrite as a loop with an explicit bounded stack."),
    Rule("A-CODE-08", "code", "error", "Hook declared by the generator but not implemented",
         "Every hook declared in the generated component header must be defined in user code or the build does not link.",
         "Implement the hook in the user file for that implementation."),
    Rule("A-CODE-09", "code", "warning", "cppcheck finding",
         "Second opinion from cppcheck when it is installed; run without the generated headers, so treat it as advisory.",
         "Read the cppcheck message; fix or suppress with a justification."),
    Rule("A-CODE-10", "code", "warning", "Call outside the SCA 4.1 AEP function list (Appendix B)",
         "An SCA application component is limited to the operating-system functions of its Application Environment "
         "Profile: the Lightweight AEP on an RTOS domain, the AEP on a Linux domain (the Ultra-Lightweight AEP when "
         "selected). The lists used here are "
         + aep.LABEL + ".",
         "Look the function up in SCA 4.1 Appendix B. If it is outside the profile, use a wf_ runtime service or move "
         "the call into a device or service component; if the list is wrong, correct aep_profiles.json; to check a "
         "domain against another profile pass --aep DOMAIN=PROFILE."),
    Rule("A-CODE-11", "code", "warning", "State shared by callbacks on different contexts",
         "Callbacks on one context are serialised and may share state without a lock; callbacks of one component on "
         "two contexts run concurrently, so state that both use, with a write on one side, is a data race "
         "(static analysis of the user files: file-scope variables, static locals and fields of the component "
         "state; a lock taken on the call path or an atomic access counts as protection).",
         "Put the callbacks back on one context, protect the state (a mutex, atomics), or hand the data over in a "
         "message between the contexts."),
]}

COMPILER_RULES: dict[str, tuple[str, str]] = {
    "E-PARSE-01": ("The model file cannot be read or is not a JSON object (duplicate keys are rejected).",
                   "Fix the JSON syntax; every key may appear once."),
    "E-SCHEMA-01": ("The model does not match schemas/model.schema.json.",
                    "Fix the element at the reported path; unknown keys are not allowed."),
    "E-SCHEMA-02": ("A board pack does not match schemas/board-pack.schema.json.", "Fix the pack file."),
    "E-PACK-01": ("The board pack named by a deployment was not found.",
                  "Add packs/boards/<id>.json or pass --packs DIR."),
    "E-PACK-02": ("A board pack file cannot be read.", "Fix the JSON syntax of the pack."),
    "E-PACK-03": ("A pack's id differs from its file name.", "Rename the file or the id."),
    "E-REF-01": ("Two elements of one kind share an id.", "Give every element a unique id."),
    "E-REF-02": ("An interface refers to a message that does not exist.", "Define the message or fix the name."),
    "E-REF-03": ("A port refers to an interface that does not exist.", "Define the interface or fix the name."),
    "E-REF-04": ("An instance refers to a component that does not exist.", "Define the component or fix the name."),
    "E-REF-05": ("A connection endpoint names an unknown instance or port.", "Use <instance>.<port> of existing elements."),
    "E-PORT-01": ("A connection must go from a uses port to a provides port.", "Swap the ends or pick the right ports."),
    "E-PORT-02": ("The two ends of a connection have different interfaces.", "Connect ports of the same interface."),
    "E-PORT-03": ("A uses port is connected more than once.", "Fan-out needs an explicit splitter component."),
    "E-PORT-04": ("A required uses port is not connected.", "Connect it or mark the port optional."),
    "W-PORT-01": ("A provides port has no connection.", "Connect it or mark the port optional."),
    "E-PROP-01": ("A property value has the wrong type or is out of range.", "Use a value in the property's type range."),
    "E-PROP-02": ("An instance overrides a property that does not exist or is read-only.",
                  "Override only read-write properties of the component."),
    "E-EXEC-01": ("A timer or handler names an unknown execution context.", "Declare the context in the implementation."),
    "E-EXEC-02": ("A handler names an unknown port, a uses port, or a port handled twice.",
                  "One handler per provides port."),
    "E-EXEC-03": ("A provides port has no handler context in a software implementation.", "Add an entry to handlers."),
    "E-EXEC-04": ("An FPGA implementation declares contexts, timers or handlers.", "Remove them; they are software concepts."),
    "E-EXEC-05": ("Language sv and target_kind fpga must be used together.", "Fix the implementation's language or target kind."),
    "E-EXEC-06": ("A software implementation has no execution context.", "Declare at least one context."),
    # PMR (REQ-07)
    "E-EXEC-07": ("cpp_api or memory is set on an implementation that is not C++, or memory without cpp_api class.",
                  "Use them on language cpp implementations; memory needs cpp_api class."),
    "E-EXEC-08": ("fpga_time is set on a software implementation, or a stamp port is not a uses port of a push "
                  "interface.", "Use fpga_time on the fpga implementation and name uses ports of push interfaces."),
    # FIX-SCA S-09: model-declared tests of a component
    "E-TEST-01": ("A component declares the same test id or label twice.", "Give each test its own id and label."),
    "E-TEST-02": ("A test input or result is not a property of the component, or an input is read-only.",
                  "Name properties of the component; inputs must be writable."),
    "E-DEP-01": ("Unknown deployment, or the pack does not match the deployment's board.", "Use a deployment id from the model."),
    "E-DEP-02": ("A placement names an unknown instance, places one twice, or an instance has no placement.",
                 "Place every instance exactly once."),
    "E-DEP-03": ("A placement names a domain the board does not have.", "Use a domain id from the board pack."),
    "E-DEP-04": ("The placed implementation does not exist or targets another domain kind.",
                 "Pick an implementation whose target_kind matches the domain."),
    "E-DEP-05": ("A binding names an unknown connection, binds one twice, or a connection has no binding.",
                 "Bind every connection exactly once in each deployment."),
    "E-DEP-06": ("One process spans two domains.", "Use different process names per domain."),
    "E-LINK-01": ("The board offers no such transport between the two domains, or it does not carry the link class.",
                  "Pick a transport the pack lists for that pair of domains and class."),
    "E-LINK-02": ("The transport does not fit the link scope (in-process, between processes, or to the FPGA).",
                  "Use local_queue or direct inside a process, shm_ring between processes, AXI to the FPGA."),
    "E-LINK-03": ("The message is larger than the transport's payload limit.", "Shrink the message or change transport."),
    "W-LINK-01": ("RPMsg is bound to a data link.", "Bind data links to shm_ring."),
    "W-LINK-02": ("A connection bound to axi_lite carries a message larger than the AXI4-Lite command mailbox "
                  "(256 bytes); it is carried as an AXI4-Stream packet instead.",
                  "Bind large messages to axi_stream; keep axi_lite for small control messages."),
    "W-TIME-01": ("A connection with a deadline crosses domains that share no timebase in the board pack, so the "
                  "sender's stamp and the receiver's clock are unrelated (WINNF-TIME).",
                  "Declare a timebase readable from both domains in the pack's timebases[], or drop the deadline."),
    "E-TIME-02": ("A deployment asks for a shared time table (time.shared) but a process runs on a target; the table "
                  "lives in host shared memory and exists only in host simulation (WINNF-TIME2).",
                  "Remove time.shared from this deployment; on a board every domain reads the PL time counter."),
    "E-XCVR-01": ("A transceiver instance declares more than the board's RF front end offers: more channels, a "
                  "carrier or gain range reaching outside it, a higher sample rate, or full duplex on a "
                  "half-duplex front end; or it streams a stream interface faster than the front end's sample "
                  "rate (WINNF-XCVR2).",
                  "Lower the instance's property in the assembly (or the stream's rate_hz), or deploy on a board "
                  "whose rf_frontends entry covers it."),
    "E-STREAM-01": ("A stream interface cannot be lowered to a push interface and a sample block message: it also "
                    "names a message, request, reply or operations; the generated <interface>Block message id is "
                    "taken or too long; or stream keys appear on another style (WINNF-XCVR2).",
                    "Give a stream only sample_type, block_samples and rate_hz, and keep <interface>Block free."),
    "E-MSG-01": ("A message field declares a range that cannot be honoured: on a bool or bytes field, min above "
                 "max, or a bound outside the field's type (WINNF-XCVR2).",
                 "Declare ranges on numeric fields (or arrays of them) only, with min <= max inside the type."),
    "I-XCVR-01": ("The board pack has several RF front ends and none is on the transceiver's domain, so its "
                  "properties are not checked against one (WINNF-XCVR2).",
                  "Set control_domain or stream_domain of the front end the transceiver uses to its domain."),
    "E-PROP-03": ("A property declaration has a key that its type needs and lacks, or a key that does not apply "
                  "(max_length, fields, elem, max_count, range, default).",
                  "A string needs max_length, a sequence elem and max_count, a struct fields; scalars need default."),
    "E-PROP-04": ("A property value is outside the declared range.", "Change the value or the range."),
    "E-PROP-05": ("A property kind does not fit: allocation needs an integer scalar, configure needs a readwrite property.",
                  "Change the type or access, or remove the kind."),
    "E-PROP-06": ("A component with an FPGA implementation has a string, struct or sequence property.",
                  "Keep the property scalar (it becomes a register) or use software implementations only."),
    "E-PROP-07": ("A time property or time value cannot be lowered: the value is not {ns, timebase, uncertainty_ns}, "   # WINNF-TIME2
                  "ns is not a 64-bit integer, the timebase is unknown, or the declaration has range, units or similar keys.",
                  "Write {\"ns\": <integer>, \"timebase\": \"tai\"}; timebases: monotonic, terminal, tai, utc, "
                  "specific0..15, xcvr0..15."),
    "E-IFACE-01": ("An interface has a key that does not belong to its style, or lacks one the style needs.",
                   "push: message. request_reply: request and reply. operations: operations."),
    "E-IFACE-02": ("An operation names an unknown request or reply message.", "Use a message id from the model."),
    "E-IFACE-03": ("An operation id is used twice in one interface.", "Rename one of the operations."),
    "E-IFACE-04": ("An id is declared twice, or an id generated by lowering is already in use.", "Rename one of them."),
    "E-IFACE-05": ("An id generated by lowering is too long.", "Shorten the interface, operation, port or connection id."),
    "E-IFACE-06": ("A connection joins a request/reply or operations port and a push port.",
                   "Both ports of a connection have the same interface."),
    "E-IFACE-07": ("A request/reply connection does not go from a uses (client) port to a provides (server) port.",
                   "Write the client port in 'from' and the server port in 'to'."),
    "E-IFACE-08": ("The two ports of a request/reply connection have different interfaces.",
                   "Both ports of a connection have the same interface."),
    "E-IFACE-09": ("A client port, or a server port that replies, is connected more than once.",
                   "A client has one server; fan-out needs an explicit splitter component."),
    "E-IFACE-10": ("A hand-written model carries source_interfaces or lowered_from, or they do not match.",
                   "Remove them: they are written by the tool."),
    "I-QUAL-01": ("The transport is illustrative on this board.", "Generated code is not evidence of a working link."),
    "I-QUAL-02": ("The board pack is illustrative.", "It has not been run on hardware."),
}

ALLOC_CALLS = frozenset({"malloc", "calloc", "realloc", "free", "strdup", "strndup", "aligned_alloc",
                         "posix_memalign", "valloc", "memalign", "reallocarray", "asprintf", "vasprintf"})
NONPMR_STD = frozenset({"vector", "string", "wstring", "map", "multimap", "unordered_map", "unordered_set",
                        "set", "multiset", "list", "forward_list", "deque", "function", "shared_ptr",
                        "make_shared", "make_unique", "stringstream", "ostringstream", "istringstream",
                        "to_string", "any"})
SLEEP_CALLS = frozenset({"sleep", "usleep", "nanosleep", "clock_nanosleep", "wf_sleep_us", "thrd_sleep",
                         "vTaskDelay", "vTaskDelayUntil", "k_sleep", "k_msleep", "k_usleep", "sleep_for",
                         "sleep_until", "delay", "msleep"})
PRINT_CALLS = frozenset({"printf", "fprintf", "vprintf", "vfprintf", "puts", "fputs", "putchar", "putc",
                         "fputc", "perror", "dprintf", "printk", "syslog"})
FILE_CALLS = frozenset({"fopen", "fclose", "fread", "fwrite", "fgets", "fgetc", "fscanf", "scanf", "fflush",
                        "fseek", "open", "openat", "read", "write", "close", "fsync", "ioctl", "getchar"})
LOCK_CALLS = frozenset({"pthread_mutex_lock", "mtx_lock", "sem_wait", "pthread_cond_wait", "cnd_wait",
                        "pthread_rwlock_rdlock", "pthread_rwlock_wrlock", "pthread_join", "thrd_join"})
LOCK_TYPES = frozenset({"lock_guard", "unique_lock", "scoped_lock"})
_TYPE_STOPWORDS = frozenset({"return", "goto", "case", "sizeof", "else", "do", "delete", "new", "throw",
                             "typedef", "if", "while", "for", "switch"})


@dataclass
class Finding:
    rule_id: str
    severity: str
    subject: str
    message: str
    evidence: dict = field(default_factory=dict)
    suggestion: str = ""

    def to_dict(self) -> dict:
        return {"rule_id": self.rule_id, "severity": self.severity, "subject": self.subject,
                "message": self.message, "evidence": self.evidence, "suggestion": self.suggestion}


def _finding(rule_id: str, subject: str, message: str, evidence: dict | None = None,
             severity: str | None = None, suggestion: str | None = None) -> Finding:
    rule = RULES[rule_id]
    return Finding(rule_id, severity or rule.severity, subject, message, dict(evidence or {}),
                   rule.fix if suggestion is None else suggestion)


def rule_table() -> list[dict]:
    """Check rules followed by the compiler's diagnostic rules, for ``wf agent rules`` and ``explain_rule``."""
    rows = [{"rule_id": r.id, "source": "check", "scope": r.scope, "severity": r.severity, "title": r.title,
             "rationale": r.rationale, "fix": r.fix} for r in RULES.values()]
    for rid, (what, fix) in COMPILER_RULES.items():
        sev = {"E": "error", "W": "warning", "I": "info"}[rid[0]]
        rows.append({"rule_id": rid, "source": "compiler", "scope": "model", "severity": sev, "title": what,
                     "rationale": what, "fix": fix})
    return rows


def explain_rule(rule_id: str) -> dict | None:
    for row in rule_table():
        if row["rule_id"] == rule_id:
            return row
    return None


# ---------------------------------------------------------------------------
# Architecture rules
# ---------------------------------------------------------------------------

def _link_transports(pack: dict, dom_a: str, dom_b: str) -> list[dict]:
    for link in pack.get("links", []):
        if {link["a"], link["b"]} == {dom_a, dom_b}:
            return link["transports"]
    return []


def _split_endpoint(endpoint: str) -> tuple[str, str]:
    inst, _, port = str(endpoint).partition(".")
    return inst, port


def lowered_view(model: dict) -> dict:
    """The push-only form the compiler works on (request/reply and operations interfaces lowered).

    The rules read ports, handlers and connections, which exist per operation only after lowering.
    A push-only or already lowered model is returned as it is; a model that cannot be lowered (the
    compiler reports why) is returned as written, and the rules say what they can about it.
    """
    try:
        if isinstance(model, dict) and needs_lowering(model) and not is_lowered(model):
            lowered = lower_model(model, Diagnostics())
            if lowered is not None:
                return lowered
    except (KeyError, TypeError, AttributeError, ValueError):
        pass
    return model


def build_view(model: dict, dep: dict, pack: dict | None) -> dict:
    """A tolerant view of one deployment: it never fails, it leaves unknown parts as None.

    The resolver stops at the first inconsistent layer; the rules still have to say
    something useful about a model that does not compile yet, so they read this view.
    """
    comps = {c["id"]: c for c in model.get("components", [])}
    insts = {i["id"]: i for i in model.get("assembly", {}).get("instances", [])}
    msgs = {m["id"]: m for m in model.get("messages", [])}
    ifaces = {i["id"]: i for i in model.get("interfaces", [])}
    domains = {d["id"]: d for d in (pack or {}).get("domains", [])}

    placed: dict[str, dict] = {}
    for pl in dep.get("placements", []):
        inst = insts.get(pl.get("instance"))
        if inst is None or pl["instance"] in placed:
            continue
        comp = comps.get(inst["component"])
        impl = next((i for i in (comp or {}).get("implementations", []) if i["id"] == pl.get("implementation")), None)
        dom = domains.get(pl.get("domain"))
        if dom is None:
            proc = pl.get("process") or f"{pl.get('domain')}_main"
        elif dom["kind"] != "fpga":
            proc = pl.get("process") or f"{dom['id']}_main"
        else:
            proc = pl.get("process") or (f"{dom['id']}_sim" if dom.get("execution") == "verilated_process"
                                         else f"{dom['id']}_top")
        placed[pl["instance"]] = {"id": pl["instance"], "instance": inst, "component": comp, "impl": impl,
                                  "domain": dom, "domain_id": pl.get("domain"), "process": proc}

    bindings = {b["connection"]: b for b in dep.get("bindings", [])}
    conns = []
    for conn in model.get("assembly", {}).get("connections", []):
        f_inst, f_port_id = _split_endpoint(conn.get("from", ""))
        t_inst, t_port_id = _split_endpoint(conn.get("to", ""))
        fp, tp = placed.get(f_inst), placed.get(t_inst)
        f_comp = comps.get(insts.get(f_inst, {}).get("component"))
        f_port = next((p for p in (f_comp or {}).get("ports", []) if p["id"] == f_port_id), None)
        iface = ifaces.get((f_port or {}).get("interface"))
        msg = msgs.get((iface or {}).get("message"))
        layout = message_layout(msg) if msg else None
        binding = bindings.get(conn["id"])
        scope, offered, candidates = None, None, []
        if fp and tp and fp["domain"] and tp["domain"]:
            if fp["domain"]["id"] != tp["domain"]["id"]:
                scope = "inter_domain"
            elif fp["process"] != tp["process"]:
                scope = "inter_process"
            else:
                scope = "intra_process"
            candidates = _link_transports(pack or {}, fp["domain"]["id"], tp["domain"]["id"])
            if binding:
                offered = next((t for t in candidates if t["id"] == binding["transport"]), None)
        to_ctx = None
        if tp and tp["impl"]:
            ctx_id = next((h["context"] for h in tp["impl"].get("handlers", []) if h["port"] == t_port_id), None)
            to_ctx = next((c for c in tp["impl"].get("contexts", []) if c["id"] == ctx_id), None)
        conns.append({"id": conn["id"], "conn": conn, "from_inst": f_inst, "from_port": f_port_id,
                      "to_inst": t_inst, "to_port": t_port_id, "from": fp, "to": tp, "message": msg,
                      "layout": layout, "binding": binding, "offered": offered, "candidates": candidates,
                      "scope": scope, "to_ctx": to_ctx})
    return {"deployment": dep["id"], "board": dep.get("board"), "pack": pack, "placed": placed, "conns": conns}


def _timers(impl: dict | None, context: str | None = None) -> list[dict]:
    timers = (impl or {}).get("timers", [])
    return [t for t in timers if context is None or t["context"] == context]


def _split_context_steps(comp_id: str, impl: dict, ctx: dict, sources: list[dict]) -> list[dict]:
    """Typed edits that give every source but one its own context (the ready change of A-ARCH-06).

    The source that stays is a timer when there is one (timers usually own the context), otherwise the
    first port. Each other source moves to a new context with the priority and stack of the shared one.
    Returns [] when nothing can be proposed (duplicate sources, no free id).
    """
    keep = next((s for s in sources if s["kind"] == "timer"), sources[0])
    taken = {c.get("id") for c in impl.get("contexts", [])}
    steps: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for src in sources:
        key = (src["kind"], src["id"])
        if src is keep or key in seen:
            continue
        seen.add(key)
        base = f"{src['id']}_ctx"[:60]
        name = next((n for n in [base] + [f"{base}{i}" for i in range(2, 10)] if n not in taken), None)
        if name is None:
            return []
        taken.add(name)
        create = {"priority": ctx["priority"], "stack_bytes": ctx["stack_bytes"]}
        if ctx.get("affinity") is not None:
            create["affinity"] = list(ctx["affinity"])
        tool = "set_timer_context" if src["kind"] == "timer" else "set_handler_context"
        steps.append({"tool": tool, "arguments": {
            "component": comp_id, "implementation": impl["id"],
            ("timer" if src["kind"] == "timer" else "port"): src["id"], "context": name, "create_context": create}})
    return steps


def _arch_deployment_rules(view: dict, th: dict) -> list[Finding]:
    out: list[Finding] = []
    dep = view["deployment"]
    pack = view["pack"]

    # A-ARCH-09 pack and transport qualification
    if pack and pack.get("qualification") == "illustrative":
        out.append(_finding("A-ARCH-09", f"board:{pack['id']}",
                            f"board pack '{pack['id']}' is illustrative: structure only, never run on hardware",
                            {"deployment": dep, "qualification": "illustrative",
                             "provenance": pack.get("provenance", "")}))
    illustrative = sorted({(c["binding"]["transport"], c["id"]) for c in view["conns"]
                           if c["offered"] and c["offered"].get("qualification") == "illustrative"})
    if illustrative:
        names = sorted({t for t, _ in illustrative})
        out.append(_finding("A-ARCH-09", f"board:{view['board']}/transports",
                            f"{len(illustrative)} connection(s) use illustrative transport(s): {', '.join(names)}",
                            {"deployment": dep, "connections": [c for _, c in illustrative], "transports": names},
                            severity="info"))

    for c in view["conns"]:
        conn, cid = c["conn"], c["id"]
        subject = f"connection:{cid}"
        tid = (c["binding"] or {}).get("transport")
        cls = conn.get("class")
        deadline = conn.get("deadline_us")

        # A-ARCH-01 RPMsg on a data link
        if tid == "rpmsg" and cls == "data":
            alt = sorted(t["id"] for t in c["candidates"] if "data" in t.get("classes", []) and t["id"] != "rpmsg")
            hint = f"offered for data between these domains: {', '.join(alt)}" if alt else RULES["A-ARCH-01"].fix
            out.append(_finding("A-ARCH-01", subject, f"data connection '{cid}' is bound to rpmsg",
                                {"deployment": dep, "class": cls, "transport": tid, "alternatives": alt},
                                suggestion=hint))

        # A-ARCH-08 payload against the transport limit
        limit = (c["offered"] or {}).get("max_payload_bytes")
        if limit and c["layout"]:
            size = c["layout"]["max_wire_bytes"]
            ratio = size / limit
            if ratio > th["payload_ratio_warn"]:
                over = size > limit
                out.append(_finding(
                    "A-ARCH-08", subject,
                    f"message '{c['layout']['id']}' needs up to {size} bytes; '{tid}' carries {limit} "
                    f"({ratio:.0%} of the limit)" + ("; it does not fit" if over else ""),
                    {"deployment": dep, "message": c["layout"]["id"], "max_wire_bytes": size,
                     "max_payload_bytes": limit, "ratio": round(ratio, 3), "transport": tid,
                     "frame_header_bytes": 24 if c["scope"] != "intra_process" else 0},
                    severity="error" if over else "warning"))

        to_impl = (c["to"] or {}).get("impl")
        to_ctx = c["to_ctx"]
        recv_timers = _timers(to_impl, to_ctx["id"]) if to_ctx else []

        # A-ARCH-02 deadline against the receiving context's slowest timer
        if deadline and recv_timers:
            slowest = max(recv_timers, key=lambda t: t["period_us"])
            if deadline < slowest["period_us"]:
                out.append(_finding(
                    "A-ARCH-02", subject,
                    f"deadline {deadline} us is shorter than the {slowest['period_us']} us period of timer "
                    f"'{slowest['id']}' on receiving context '{c['to_inst']}.{to_ctx['id']}'",
                    {"deployment": dep, "deadline_us": deadline, "timer": slowest["id"],
                     "timer_period_us": slowest["period_us"], "context": to_ctx["id"], "instance": c["to_inst"]}))

        # A-ARCH-03 data link across domains without a deadline
        if cls == "data" and c["scope"] == "inter_domain" and not deadline:
            out.append(_finding(
                "A-ARCH-03", subject,
                f"data connection '{cid}' crosses from domain '{c['from']['domain_id']}' to "
                f"'{c['to']['domain_id']}' with no deadline",
                {"deployment": dep, "from_domain": c["from"]["domain_id"], "to_domain": c["to"]["domain_id"],
                 "transport": tid}))

        # A-ARCH-04 queue depth against producer and consumer timer periods
        prod_timers = _timers((c["from"] or {}).get("impl"))
        if prod_timers and recv_timers:
            produce = min(t["period_us"] for t in prod_timers)
            service = max(t["period_us"] for t in recv_timers)
            needed = math.ceil(service / produce)
            if conn.get("queue_depth", 0) < needed:
                out.append(_finding(
                    "A-ARCH-04", subject,
                    f"queue depth {conn['queue_depth']} is below {needed}: the producer can tick every "
                    f"{produce} us while the consumer context is serviced every {service} us",
                    {"deployment": dep, "queue_depth": conn["queue_depth"], "needed": needed,
                     "producer_period_us": produce, "consumer_period_us": service, "overflow": conn.get("overflow"),
                     "assumption": "one message per producer tick; the consumer drains once per timer period"}))

        # A-ARCH-05 receiver below the sender on a tight deadline in one process
        if deadline and deadline <= th["tight_deadline_us"] and c["scope"] == "intra_process" and to_ctx:
            send_ctxs = ((c["from"] or {}).get("impl") or {}).get("contexts", [])
            if send_ctxs:
                top = max(send_ctxs, key=lambda x: x["priority"])
                if to_ctx["priority"] < top["priority"]:
                    out.append(_finding(
                        "A-ARCH-05", subject,
                        f"'{c['to_inst']}.{c['to_port']}' is handled on context '{to_ctx['id']}' (priority "
                        f"{to_ctx['priority']}) below sender context '{c['from_inst']}.{top['id']}' (priority "
                        f"{top['priority']}) with a {deadline} us deadline",
                        {"deployment": dep, "receiver_priority": to_ctx["priority"], "sender_priority": top["priority"],
                         "deadline_us": deadline, "process": c["to"]["process"],
                         "assumption": "a larger number is a higher priority"}))

    # Per-context rules
    for inst_id, p in sorted(view["placed"].items()):
        impl = p["impl"]
        if not impl or impl.get("target_kind") == "fpga":
            continue
        floor = th.get(f"stack_floor_{impl['target_kind']}")
        for ctx in impl.get("contexts", []):
            subject = f"context:{inst_id}.{ctx['id']}"
            # A-ARCH-11 stack floor
            if floor and ctx["stack_bytes"] < floor:
                out.append(_finding(
                    "A-ARCH-11", subject,
                    f"stack of {ctx['stack_bytes']} bytes is below the {floor}-byte floor for {impl['target_kind']} contexts",
                    {"deployment": dep, "stack_bytes": ctx["stack_bytes"], "floor_bytes": floor,
                     "target_kind": impl["target_kind"], "implementation": impl["id"]}))
            inbound = [c for c in view["conns"] if c["to_inst"] == inst_id and c["to_ctx"] is ctx]
            timers = _timers(impl, ctx["id"])
            # A-ARCH-12 fan-in
            fan_in = len(inbound) + len(timers)
            if fan_in > th["fan_in_max"]:
                out.append(_finding(
                    "A-ARCH-12", subject,
                    f"{len(inbound)} inbound connection(s) and {len(timers)} timer(s) are served by one context "
                    f"(limit {th['fan_in_max']})",
                    {"deployment": dep, "connections": sorted(c["id"] for c in inbound),
                     "timers": [t["id"] for t in timers], "fan_in": fan_in, "limit": th["fan_in_max"]}))
            # A-ARCH-06 several high-rate sources on one context
            fast = [{"kind": "timer", "id": t["id"], "period_us": t["period_us"]} for t in timers
                    if t["period_us"] <= th["high_rate_period_us"]]
            for c in inbound:
                prod = _timers((c["from"] or {}).get("impl"))
                if prod:
                    period = min(t["period_us"] for t in prod)
                    if period <= th["high_rate_period_us"]:
                        fast.append({"kind": "port", "id": c["to_port"], "period_us": period, "connection": c["id"]})
            if len(fast) >= th["shared_high_rate_min"]:
                desc = ", ".join(f"{s['kind']} '{s['id']}' ({s['period_us']} us)" for s in fast)
                evidence = {"deployment": dep, "sources": fast, "high_rate_period_us": th["high_rate_period_us"],
                            "note": "a port's rate is taken from the fastest timer of the component that feeds it"}
                comp_id = (p.get("component") or {}).get("id")
                steps = _split_context_steps(comp_id, impl, ctx, fast) if comp_id else []
                suggestion = None
                if steps:
                    evidence["proposal"] = {**steps[0], **({"then": steps[1:]} if steps[1:] else {}),
                                            "note": "each later step takes the proposal_id returned by the step before; "
                                                    "contexts of one component run concurrently, so state shared by "
                                                    "the separated handlers needs protection in user code"}
                    moved = ", ".join(f"{s['arguments'].get('port') or s['arguments'].get('timer')} -> "
                                      f"{s['arguments']['context']}" for s in steps)
                    suggestion = (f"Give each high-rate source its own context in {comp_id}/{impl['id']} ({moved}; tools "
                                  f"{', '.join(dict.fromkeys(s['tool'] for s in steps))}, see evidence.proposal), "
                                  "or confirm the worst-case sum of the handlers fits the shortest period. Handlers "
                                  "on separate contexts run concurrently: protect the state they share.")
                out.append(_finding(
                    "A-ARCH-06", subject,
                    f"{len(fast)} high-rate sources share context '{inst_id}.{ctx['id']}': {desc}",
                    evidence, suggestion=suggestion))

    # A-ARCH-07 MANAGED upstream of a strict instance
    downstream: dict[str, list[tuple[str, str]]] = {}
    for c in view["conns"]:
        downstream.setdefault(c["from_inst"], []).append((c["to_inst"], c["id"]))
    for inst_id, p in sorted(view["placed"].items()):
        if not p["impl"] or p["impl"].get("memory_profile") != "MANAGED":
            continue
        seen = {inst_id: [inst_id]}
        queue = [inst_id]
        while queue:
            cur = queue.pop(0)
            for nxt, _cid in sorted(downstream.get(cur, [])):
                if nxt in seen:
                    continue
                seen[nxt] = seen[cur] + [nxt]
                queue.append(nxt)
                target = view["placed"].get(nxt)
                profile = ((target or {}).get("impl") or {}).get("memory_profile")
                if profile in STRICT_PROFILES:
                    out.append(_finding(
                        "A-ARCH-07", f"instance:{inst_id}",
                        f"instance '{inst_id}' (MANAGED) feeds '{nxt}' ({profile}) through "
                        f"{' -> '.join(seen[nxt])}",
                        {"deployment": dep, "path": seen[nxt], "strict_instance": nxt, "strict_profile": profile}))
    # A-ARCH-17 direct is safe only into a component without timers whose inputs are all direct from one
    # single-context sender, and only when the direct connections form no cycle.
    direct = [c for c in view["conns"] if (c["binding"] or {}).get("transport") == "direct"]
    edges: dict[str, set[str]] = {}
    for c in direct:
        edges.setdefault(c["from_inst"], set()).add(c["to_inst"])

    def reaches(start: str, goal: str) -> list[str] | None:
        paths, queue = {start: [start]}, [start]
        while queue:
            cur = queue.pop(0)
            for nxt in sorted(edges.get(cur, ())):
                if nxt == goal:
                    return paths[cur] + [nxt]
                if nxt not in paths:
                    paths[nxt] = paths[cur] + [nxt]
                    queue.append(nxt)
        return None

    for c in direct:
        sender, receiver = c["from_inst"], c["to_inst"]
        r_impl = (c["to"] or {}).get("impl") or {}
        s_impl = (c["from"] or {}).get("impl") or {}
        inputs = [x for x in view["conns"] if x["to_inst"] == receiver]
        reasons: list[str] = []
        timers = sorted(str(t.get("id")) for t in r_impl.get("timers", []))
        if timers:
            reasons.append(f"receiver '{receiver}' has timer(s) {', '.join(timers)}: its own context and the thread "
                           f"of '{sender}' would both run in its state")
        queued = sorted(f"{x['id']} ({(x['binding'] or {}).get('transport') or 'unbound'})" for x in inputs
                        if (x["binding"] or {}).get("transport") != "direct")
        if queued:
            reasons.append(f"other input(s) of '{receiver}' are not direct: {', '.join(queued)}; their handlers run "
                           "in the receiver's context while this one runs in the sender's thread")
        senders = sorted({x["from_inst"] for x in inputs})
        if len(senders) > 1:
            reasons.append(f"'{receiver}' has inputs from several senders ({', '.join(senders)}), which run in "
                           "different threads")
        n_ctx = len(s_impl.get("contexts", [])) if s_impl else None
        if n_ctx is not None and n_ctx != 1:
            reasons.append(f"sender '{sender}' has {n_ctx} contexts, so calls can arrive from more than one thread")
        cycle = [sender, sender] if sender == receiver else None
        if cycle is None:
            back = reaches(receiver, sender)
            cycle = [sender] + back if back else None
        if cycle:
            reasons.append(f"the direct connections form a cycle ({' -> '.join(cycle)}): a handler would run nested "
                           "inside the sender's own send")
        if not reasons:
            continue
        offered_queue = any(t.get("id") == "local_queue" for t in c["candidates"]) or not c["candidates"]
        proposal = {"tool": "bind_transport", "arguments": {"deployment": dep, "connection_id": c["id"],
                                                           "transport": "local_queue"}}
        out.append(_finding(
            "A-ARCH-17", f"connection:{c['id']}",
            f"connection '{c['id']}' is bound to direct, which runs the handler of '{receiver}.{c['to_port']}' "
            f"in the thread of '{sender}': {reasons[0]}",
            {"deployment": dep, "transport": "direct", "from": f"{sender}.{c['from_port']}",
             "to": f"{receiver}.{c['to_port']}", "reasons": reasons, "receiver_timers": timers,
             "receiver_inputs": sorted(x["id"] for x in inputs), "senders": senders, "sender_contexts": n_ctx,
             "cycle": cycle or [], **({"proposal": proposal} if offered_queue else {})},
            suggestion=(f"Bind '{c['id']}' to local_queue in deployment '{dep}' (tool bind_transport with "
                        f"deployment={dep}, connection_id={c['id']}, transport=local_queue): the handler then "
                        "runs in the receiver's own context."
                        if offered_queue else RULES["A-ARCH-17"].fix)))

    return out


def _arch_model_rules(model: dict, packs: dict[str, dict | None], selected: list[str]) -> list[Finding]:
    out: list[Finding] = []
    comps = {c["id"]: c for c in model.get("components", [])}
    insts = {i["id"]: i for i in model.get("assembly", {}).get("instances", [])}

    # A-ARCH-10 unused definitions. Request/reply and operations interfaces count through every message they
    # name, and their lowered (hidden) interfaces are reported once, under the interface as written.
    sources = [i for i in model.get("source_interfaces", []) if isinstance(i, dict)]
    used_msgs = {i.get("message") for i in model.get("interfaces", [])}
    for iface in [*model.get("interfaces", []), *sources]:
        if iface.get("style") in ("request_reply", "operations"):
            for op in operations_of(iface):
                used_msgs.update((op.get("request"), op.get("reply")))
    used_ifaces = {p.get("interface") for c in comps.values() for p in c.get("ports", [])}
    used_ifaces |= {(p.get("lowered_from") or {}).get("interface") for c in comps.values() for p in c.get("ports", [])}
    used_comps = {i.get("component") for i in insts.values()}
    written_ifaces = [i for i in model.get("interfaces", []) if not i.get("lowered_from")] + sources
    for kind, items, used in (("message", model.get("messages", []), used_msgs),
                              ("interface", written_ifaces, used_ifaces),
                              ("component", model.get("components", []), used_comps)):
        for item in items:
            if item.get("id") not in used:
                what = {"message": "no interface carries it", "interface": "no port uses it",
                        "component": "it has no instance"}[kind]
                out.append(_finding("A-ARCH-10", f"{kind}:{item.get('id')}",
                                    f"{kind} '{item.get('id')}' is unused: {what}", {"kind": kind}))

    # A-ARCH-14 allocation property on a component that is not a device
    for comp in comps.values():
        if comp.get("kind") == "device":
            continue
        for prop in comp.get("properties", []):
            if "allocation" in (prop.get("kinds") or []):
                out.append(_finding(
                    "A-ARCH-14", f"component:{comp['id']}/property:{prop.get('id')}",
                    f"property '{prop.get('id')}' of {comp.get('kind', 'component')} component '{comp['id']}' has kind "
                    "'allocation', which only a device component grants",
                    {"component": comp["id"], "component_kind": comp.get("kind"), "property": prop.get("id"),
                     "kinds": sorted(prop.get("kinds") or [])}))

    # A-ARCH-15 an operation with a reply whose client implementation has no handler for the reply port
    for comp in comps.values():
        for port in comp.get("ports", []):
            origin = port.get("lowered_from") or {}
            if origin.get("role") != "reply" or port.get("direction") != "provides":
                continue
            for impl in comp.get("implementations", []):
                if impl.get("target_kind") == "fpga":
                    continue
                if not any(h.get("port") == port.get("id") for h in impl.get("handlers", [])):
                    out.append(_finding(
                        "A-ARCH-15", f"component:{comp['id']}/{impl.get('id')}",
                        f"operation '{origin.get('operation')}' on port '{origin.get('port')}' of '{comp['id']}' "
                        f"({origin.get('interface')}) returns a reply, but implementation '{impl.get('id')}' has no "
                        f"handler for '{port.get('id')}'",
                        {"component": comp["id"], "implementation": impl.get("id"), "port": origin.get("port"),
                         "interface": origin.get("interface"), "operation": origin.get("operation"),
                         "reply_port": port.get("id")},
                        suggestion=f"Add {{\"port\": \"{port.get('id')}\", \"context\": ...}} to the handlers of "
                                   f"'{impl.get('id')}', or remove the reply from the operation if the call is one-way."))

    # A-ARCH-16 request and reply share no integer field to correlate on
    msgs = {m.get("id"): m for m in model.get("messages", [])}
    int_types = {"u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64"}
    for iface in sources or [i for i in model.get("interfaces", []) if i.get("style") in ("request_reply", "operations")]:
        for op in operations_of(iface):
            req, rep = msgs.get(op.get("request")), msgs.get(op.get("reply"))
            if not req or not rep:
                continue
            req_fields = {f.get("id"): f.get("type") for f in req.get("fields", []) if f.get("type") in int_types}
            common = sorted(f.get("id") for f in rep.get("fields", []) if req_fields.get(f.get("id")) == f.get("type"))
            if not common:
                label = iface.get("id") if iface.get("style") == "request_reply" else f"{iface.get('id')}.{op.get('id')}"
                out.append(_finding(
                    "A-ARCH-16", f"interface:{label}",
                    f"request '{req['id']}' and reply '{rep['id']}' of '{label}' share no integer field, so a reply "
                    "cannot be matched to its request",
                    {"interface": iface.get("id"), "operation": op.get("id"), "request": req["id"], "reply": rep["id"]}))

    # A-ARCH-13 a deployment needs a target kind the component does not implement
    single = selected[0] if len(selected) == 1 else None
    for dep in model.get("deployments", []):
        if single and dep["id"] == single and len(model.get("deployments", [])) > 1:
            continue  # the deployment under check is the compiler's job (E-DEP-04); this rule looks at the others
        pack = packs.get(dep.get("board"))
        if not pack:
            continue
        domains = {d["id"]: d for d in pack.get("domains", [])}
        for pl in dep.get("placements", []):
            inst = insts.get(pl.get("instance"))
            dom = domains.get(pl.get("domain"))
            comp = comps.get((inst or {}).get("component"))
            if not (inst and dom and comp):
                continue
            kinds = sorted({i["target_kind"] for i in comp.get("implementations", [])})
            if dom["kind"] not in kinds:
                out.append(_finding(
                    "A-ARCH-13", f"component:{comp['id']}",
                    f"deployment '{dep['id']}' places instance '{inst['id']}' on domain '{dom['id']}' "
                    f"({dom['kind']}) but component '{comp['id']}' has no {dom['kind']} implementation",
                    {"deployment": dep["id"], "needed_target_kind": dom["kind"], "available_target_kinds": kinds,
                     "instance": inst["id"]}))
    return out


def check_architecture(model: dict, deployments: list[str] | None = None, pack_dirs: list[Path] | None = None,
                       thresholds: dict | None = None) -> list[Finding]:
    """Architecture findings for the named deployments (all when None)."""
    th = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    model = lowered_view(model)
    all_deps = model.get("deployments", [])
    selected = [d for d in all_deps if deployments is None or d["id"] in deployments]
    packs: dict[str, dict | None] = {}
    for dep in all_deps:
        board = dep.get("board")
        if board not in packs:
            packs[board] = load_pack(board, Diagnostics(), pack_dirs)
    findings = _arch_model_rules(model, packs, [d["id"] for d in selected])
    for dep in selected:
        findings.extend(_arch_deployment_rules(build_view(model, dep, packs.get(dep.get("board"))), th))
    return findings


# ---------------------------------------------------------------------------
# Code rules
# ---------------------------------------------------------------------------

@dataclass
class FileContext:
    """What the model says about one user file."""
    component: str | None = None
    implementation: str | None = None
    profile: str | None = None            # None = unknown: treated as strict, reported as warnings
    rt_hooks: frozenset = frozenset()     # handler and timer hooks
    lifecycle_hooks: frozenset = frozenset()
    pointer_fields: frozenset = frozenset()   # bytes/array message fields: taking them yields a pointer
    is_cpp: bool = False


def component_hooks(comp: dict, impl: dict | None) -> tuple[set[str], set[str]]:
    """(real-time hooks, lifecycle hooks) of a component, as named by the generated API contract."""
    name = comp["id"]
    rt = {f"{name}_on_{p['id']}" for p in comp.get("ports", []) if p["direction"] == "provides"}
    impls = [impl] if impl else [i for i in comp.get("implementations", []) if i.get("target_kind") != "fpga"]
    for i in impls:
        rt |= {f"{name}_on_timer_{t['id']}" for t in i.get("timers", [])}
    return rt, {f"{name}_{h}" for h in LIFECYCLE_HOOKS}


def file_context(model: dict | None, component_dir: str | None, file_name: str) -> FileContext:
    is_cpp = file_name.lower().endswith(CPP_SUFFIXES)
    if not model:
        return FileContext(is_cpp=is_cpp)
    model = lowered_view(model)          # hooks are named after the lowered ports (<port>_<operation>)
    pointer_fields = frozenset(f["id"] for m in model.get("messages", []) for f in m.get("fields", [])
                               if f.get("type") in ("bytes", "array"))
    comp = next((c for c in model.get("components", []) if c["id"] == component_dir), None)
    if comp is None:
        return FileContext(pointer_fields=pointer_fields, is_cpp=is_cpp)
    stem = file_name.rsplit(".", 1)[0]
    software = [i for i in comp.get("implementations", []) if i.get("target_kind") != "fpga"]
    impl = next((i for i in software if stem == f"{comp['id']}_{i['id']}"), None)
    if impl:
        profile = impl["memory_profile"]
    else:
        order = ["STATIC_ONLY", "NO_HEAP", "INIT_ONLY", "MANAGED"]
        profiles = [i["memory_profile"] for i in software]
        profile = min(profiles, key=order.index) if profiles else None
    rt, life = component_hooks(comp, impl)
    return FileContext(component=comp["id"], implementation=impl["id"] if impl else None, profile=profile,
                       rt_hooks=frozenset(rt), lifecycle_hooks=frozenset(life),
                       pointer_fields=pointer_fields, is_cpp=is_cpp)


def _hook_class(name: str, ctx: FileContext) -> str | None:
    """"rt", "lifecycle" or None for a function name."""
    if name in ctx.rt_hooks:
        return "rt"
    if name in ctx.lifecycle_hooks:
        return "lifecycle"
    if ctx.component is None and "_on_" in name:
        return "lifecycle" if name.split("_on_", 1)[1] in {h[3:] for h in LIFECYCLE_HOOKS} else "rt"
    if ctx.component and name.startswith(ctx.component + "_on_"):
        return "rt"   # a hook the model does not know: assume the stricter class
    return None


def _reach(fns: dict[str, cscan.Function], roots: list[str]) -> dict[str, list[str]]:
    """Functions reachable from the roots through calls inside this file, with one call path each."""
    paths = {r: [r] for r in roots if r in fns}
    queue = list(paths)
    while queue:
        cur = queue.pop(0)
        for callee in sorted(fns[cur].calls):
            if callee in fns and callee not in paths:
                paths[callee] = paths[cur] + [callee]
                queue.append(callee)
    return paths


def _statements(body: list[cscan.Token]) -> list[list[cscan.Token]]:
    """Split a function body into statements at ';', '{' and '}' outside parentheses."""
    out, cur, depth = [], [], 0
    for tok in body:
        if tok.kind == "punct" and tok.text in "([":
            depth += 1
        elif tok.kind == "punct" and tok.text in ")]":
            depth = max(0, depth - 1)
        if tok.kind == "punct" and depth == 0 and tok.text in (";", "{", "}"):
            if cur:
                out.append(cur)
            cur = []
            continue
        cur.append(tok)
    if cur:
        out.append(cur)
    return out


def _strip_casts(tokens: list[cscan.Token]) -> list[cscan.Token]:
    """Drop leading ``( type )`` casts and enclosing parentheses from an expression."""
    toks = list(tokens)
    changed = True
    while changed and toks:
        changed = False
        if toks[0].text == "(":
            close = cscan.match_close(toks, 0)
            if close == len(toks) - 1:
                toks = toks[1:-1]
                changed = True
            elif close != -1 and all(t.is_id or t.text in ("*", "const") for t in toks[1:close]):
                toks = toks[close + 1:]
                changed = True
    return toks


def _is_declaration(lhs: list[cscan.Token]) -> bool:
    """``const Pdu *p`` is a declaration; ``st->last`` and ``g_last`` are not."""
    if any(t.text in ("->", ".", "[") for t in lhs):
        return False
    words = [t for t in lhs if t.is_id]
    return len(words) >= 2 and not any(t.text == "static" for t in lhs)


def _local_names(fn: cscan.Function) -> set[str]:
    names = set(fn.param_names)
    for stmt in _statements(fn.body):
        head = []
        for tok in stmt:
            if tok.text in ("=", "(", "["):
                break
            head.append(tok)
        words = [t for t in head if t.is_id]
        if len(words) >= 2 and words[0].text not in _TYPE_STOPWORDS and not any(t.text in ("->", ".") for t in head):
            names.add(words[-1].text)
    return names


_STATIC_STORAGE = frozenset({"static", "_Thread_local", "thread_local", "__thread"})


def _static_local_names(fn: cscan.Function) -> set[str]:
    """Names declared in the body with static or thread storage: they outlive the call like a global."""
    names: set[str] = set()
    for stmt in _statements(fn.body):
        if not stmt or stmt[0].text not in _STATIC_STORAGE:
            continue
        depth, in_init = 0, False
        for k, tok in enumerate(stmt):
            if tok.kind == "punct" and tok.text in "([{":
                depth += 1
            elif tok.kind == "punct" and tok.text in ")]}":
                depth = max(0, depth - 1)
            if depth:
                continue
            if tok.text == ",":
                in_init = False
            elif tok.text == "=":
                in_init = True
            elif tok.is_id and not in_init:
                nxt = stmt[k + 1].text if k + 1 < len(stmt) else ";"
                if nxt in (",", "=", "[", ";"):
                    names.add(tok.text)
    return names


_ASSIGN_OPS = frozenset({"=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>="})


def _conditional_value_used(body: list[cscan.Token], idx: int) -> bool:
    """True when the call at ``idx`` (preceded by ':') is an arm of a ``?:`` whose value is used.

    Walks back to the start of the statement. The call is an arm of a conditional expression when a
    '?' is met at the same nesting depth; the value is used when the expression is assigned,
    returned, or sits inside parentheses (an argument, a condition, or an explicit cast to void).
    A label (``case X:``, ``name:``) has no '?' and is not a conditional expression.
    """
    depth, seen_question = 0, False
    k = idx - 1
    while k >= 0:
        tok = body[k]
        text = tok.text
        if tok.kind == "punct" and text in (")", "]"):
            depth += 1
        elif tok.kind == "punct" and text in ("(", "["):
            if depth == 0:
                return seen_question          # the whole conditional is inside parentheses
            depth -= 1
        elif depth == 0:
            if tok.kind == "punct" and text in (";", "{", "}"):
                break
            if text == "?":
                seen_question = True
            elif seen_question and (text in _ASSIGN_OPS or text == "return"):
                return True
        k -= 1
    return False


def scan_source(text: str, label: str, ctx: FileContext) -> tuple[list[Finding], dict]:
    """Code rules A-CODE-01..07 on one source text. Returns (findings, stats)."""
    tokens = cscan.tokenize(text)
    fn_list = cscan.functions(tokens)
    fns: dict[str, cscan.Function] = {}
    for fn in fn_list:
        fns.setdefault(fn.name, fn)
    out: list[Finding] = []

    def subject(line: int) -> str:
        return f"{label}:{line}"

    hooks = {name: _hook_class(name, ctx) for name in fns}
    rt_roots = sorted(n for n, k in hooks.items() if k == "rt")
    life_roots = sorted(n for n, k in hooks.items() if k == "lifecycle")
    init_roots = [n for n in life_roots if n.endswith("_on_initialize")]
    rt_reach = _reach(fns, rt_roots)
    life_reach = _reach(fns, life_roots)
    init_reach = _reach(fns, init_roots)
    non_init_reach = _reach(fns, rt_roots + [n for n in life_roots if n not in init_roots])
    strict = ctx.profile in STRICT_PROFILES or ctx.profile is None
    unknown = ctx.profile is None

    def alloc_severity(fn_name: str) -> str | None:
        if ctx.profile == "MANAGED":
            return None
        if ctx.profile == "INIT_ONLY":
            if fn_name in non_init_reach:
                return "error"
            if fn_name in init_reach:
                return None
            return "warning"
        return "warning" if unknown else "error"

    # A-CODE-02 non-pmr standard containers anywhere in a C++ file
    if ctx.is_cpp and ctx.profile != "MANAGED":
        seen: dict[str, list[int]] = {}
        for k in range(len(tokens) - 2):
            if tokens[k].text == "std" and tokens[k + 1].text == "::" and tokens[k + 2].text in NONPMR_STD:
                if k >= 2 and tokens[k - 1].text == "::" and tokens[k - 2].text == "pmr":
                    continue
                seen.setdefault(tokens[k + 2].text, []).append(tokens[k].line)
        for name, lines in sorted(seen.items()):
            out.append(_finding(
                "A-CODE-02", subject(lines[0]),
                f"std::{name} allocates from the global heap ({len(lines)} use(s))",
                {"file": label, "line": lines[0], "lines": lines[:20], "type": f"std::{name}",
                 "memory_profile": ctx.profile or "unknown"},
                severity="error" if strict and not unknown else "warning",
                suggestion=(RULES["A-CODE-02"].fix if name not in ("function", "shared_ptr", "make_shared", "any")
                            else "There is no pmr form of this type; use a function pointer plus context, "
                                 "a fixed-capacity callable, or plain ownership.")))

    for fn in fn_list:
        body = fn.body
        calls = cscan.calls_in(body)

        # A-CODE-01 heap allocation
        sev = alloc_severity(fn.name)
        if sev:
            hits = [(name, body[idx].line) for name, idx in calls if name in ALLOC_CALLS]
            if ctx.is_cpp:
                for k, tok in enumerate(body):
                    nxt = body[k + 1].text if k + 1 < len(body) else ""
                    prev = body[k - 1].text if k else ""
                    if tok.is_id and tok.text == "new" and nxt != "(" and prev != "operator":
                        hits.append(("new", tok.line))
                    if tok.is_id and tok.text == "delete" and prev not in ("=", "operator"):
                        hits.append(("delete", tok.line))
            for name, line in sorted(set(hits), key=lambda h: (h[1], h[0])):
                where = ("a hook" if hooks.get(fn.name) else
                         "a function reached from a hook" if fn.name in non_init_reach else "a helper")
                out.append(_finding(
                    "A-CODE-01", subject(line),
                    f"{name} in {where} '{fn.name}' (memory profile {ctx.profile or 'unknown'})",
                    {"file": label, "line": line, "function": fn.name, "call": name,
                     "memory_profile": ctx.profile or "unknown",
                     "via": non_init_reach.get(fn.name) or init_reach.get(fn.name) or []},
                    severity=sev))

        # A-CODE-03 alloca and variable-length arrays
        for name, idx in calls:
            if name in ("alloca", "_alloca", "__builtin_alloca"):
                out.append(_finding("A-CODE-03", subject(body[idx].line),
                                    f"alloca in '{fn.name}' sizes the stack at run time",
                                    {"file": label, "line": body[idx].line, "function": fn.name, "construct": "alloca"},
                                    severity="error" if ctx.profile != "MANAGED" else "warning"))
        for stmt in _statements(body):
            head_ids = 0
            for k, tok in enumerate(stmt):
                if tok.text in ("=", "(", "->", "."):
                    break
                if tok.is_id:
                    if tok.text in _TYPE_STOPWORDS:
                        break
                    head_ids += 1
                    continue
                if tok.text == "[" and head_ids >= 2 and stmt[k - 1].is_id:
                    close = cscan.match_close(stmt, k)
                    inner = stmt[k + 1:close] if close != -1 else []
                    runtime = [t.text for j, t in enumerate(inner)
                               if t.is_id and t.text not in cscan.KEYWORDS and any(ch.islower() for ch in t.text)
                               and not (j and inner[j - 1].text in ("sizeof", "("))
                               and not (j + 1 < len(inner) and inner[j + 1].text == "(")]
                    if runtime:
                        out.append(_finding(
                            "A-CODE-03", subject(tok.line),
                            f"array '{stmt[k - 1].text}' in '{fn.name}' is sized by '{runtime[0]}', which looks "
                            "like a run-time value (variable-length array)",
                            {"file": label, "line": tok.line, "function": fn.name, "construct": "vla",
                             "size_expression": " ".join(t.text for t in inner)}))
                    break
                if tok.text not in ("*", "&", "::", "<", ">", ","):
                    break

        # A-CODE-04 blocking and non-real-time calls in hooks and what they reach
        root_kind = "rt" if fn.name in rt_reach else "lifecycle" if fn.name in life_reach else None
        if root_kind:
            via = rt_reach.get(fn.name) or life_reach.get(fn.name) or [fn.name]
            hits = []
            for name, idx in calls:
                cat = ("sleep" if name in SLEEP_CALLS else "console" if name in PRINT_CALLS else
                       "file" if name in FILE_CALLS else "lock" if name in LOCK_CALLS else None)
                if cat and name not in fns:      # a helper of that name defined here is analysed itself
                    hits.append((name, cat, body[idx].line))
            for k, tok in enumerate(body):
                prev = body[k - 1].text if k else ""
                nxt = body[k + 1].text if k + 1 < len(body) else ""
                if tok.is_id and tok.text in ("cout", "cerr", "clog") and prev == "::":
                    hits.append((f"std::{tok.text}", "console", tok.line))
                if tok.is_id and tok.text in LOCK_TYPES and prev == "::":
                    hits.append((f"std::{tok.text}", "lock", tok.line))
                if tok.is_id and tok.text == "lock" and prev in (".", "->") and nxt == "(":
                    hits.append(("lock()", "lock", tok.line))
            for name, cat, line in sorted(set(hits), key=lambda h: (h[2], h[0])):
                if root_kind == "rt":
                    sev4 = "error" if cat == "sleep" else "warning"
                else:
                    sev4 = "warning" if cat in ("sleep", "lock") else "info"
                what = {"sleep": "blocks the context", "console": "is console I/O", "file": "is file or device I/O",
                        "lock": "takes a lock without a trylock"}[cat]
                out.append(_finding(
                    "A-CODE-04", subject(line),
                    f"{name} {what} in {'handler/timer' if root_kind == 'rt' else 'lifecycle'} path "
                    f"{' -> '.join(via)}",
                    {"file": label, "line": line, "function": fn.name, "call": name, "category": cat,
                     "hook": via[0], "hook_kind": root_kind, "via": via}, severity=sev4))

        # A-CODE-05 retaining msg beyond the handler
        if "msg" in fn.param_names and (hooks.get(fn.name) == "rt" or "_on_" in fn.name):
            locals_ = _local_names(fn)
            statics = _static_local_names(fn)       # outlive the call although declared in the body
            whole: set[str] = {"msg"}               # msg and local aliases of the message pointer
            inner: dict[str, str] = {}              # local pointers into the message -> what they point to
            for stmt in _statements(body):
                depth, eq = 0, -1
                for k, tok in enumerate(stmt):
                    if tok.text in "([" and tok.kind == "punct":
                        depth += 1
                    elif tok.text in ")]" and tok.kind == "punct":
                        depth -= 1
                    elif tok.text == "=" and depth == 0:
                        eq = k
                        break
                if eq <= 0:
                    continue
                lhs, rhs = stmt[:eq], _strip_casts(stmt[eq + 1:])
                texts = [t.text for t in rhs]
                kind = None
                if len(texts) == 1 and texts[0] in whole:
                    kind = "the message pointer"
                elif len(texts) == 1 and texts[0] in inner:
                    kind = inner[texts[0]]
                elif texts[:1] == ["&"] and whole & set(texts[1:3]):
                    kind = "a pointer into the message"
                elif len(texts) == 3 and texts[0] in whole and texts[1] == "->" and texts[2] in ctx.pointer_fields:
                    kind = f"a pointer to the message's '{texts[2]}' buffer"
                plain = not any(t.text in ("->", ".", "[") for t in lhs)
                name = next((t.text for t in reversed(lhs) if t.is_id), "") if plain else ""
                if plain and name in locals_ and name not in statics and name != "msg":
                    # A local of this call: not kept, but from here on it stands for what it was given.
                    whole.discard(name)
                    inner.pop(name, None)
                    if kind == "the message pointer":
                        whole.add(name)
                    elif kind is not None:
                        inner[name] = kind
                    continue
                if kind is None or _is_declaration(lhs):
                    continue
                static_local = plain and name in statics
                target = name if static_local else " ".join(t.text for t in lhs)
                out.append(_finding(
                    "A-CODE-05", subject(stmt[eq].line),
                    f"'{fn.name}' stores {kind} in "
                    + (f"the function-static variable '{name}'" if static_local else f"'{target}'")
                    + ", which outlives the call",
                    {"file": label, "line": stmt[eq].line, "function": fn.name, "target": target,
                     **({"storage": "function_static"} if static_local else {})}))

        # A-CODE-06 unchecked send / commit / loan
        for name, idx in calls:
            if not name.endswith(("_send", "_commit", "_loan")):
                continue
            close = cscan.match_close(body, idx + 1)
            if close == -1 or close + 1 >= len(body) or body[close + 1].text != ";":
                continue
            prev = body[idx - 1].text if idx else "{"
            if prev == ":" and _conditional_value_used(body, idx):
                continue        # rc = cond ? A_commit(...) : B_commit(...);  the result is used through the '?:'
            if prev in (";", "{", "}", "else", "do", ":"):
                discarded = False
            elif prev == ")":
                discarded = idx >= 3 and body[idx - 2].text == "void" and body[idx - 3].text == "("
                if not discarded and idx >= 2:
                    # ``if (cond) Foo_send(...);`` is unchecked; ``x = (T)Foo_send(...);`` is not.
                    opener = idx - 1
                    depth = 0
                    while opener >= 0:
                        if body[opener].text == ")":
                            depth += 1
                        elif body[opener].text == "(":
                            depth -= 1
                            if depth == 0:
                                break
                        opener -= 1
                    head = body[opener - 1].text if opener > 0 else ""
                    if head not in ("if", "while", "for", "switch"):
                        continue
            else:
                continue
            if discarded:
                continue
            out.append(_finding(
                "A-CODE-06", subject(body[idx].line),
                f"result of {name}() is ignored in '{fn.name}'",
                {"file": label, "line": body[idx].line, "function": fn.name, "call": name}))

        # A-CODE-07 direct recursion
        if fn.name in fn.calls:
            line = next((body[idx].line for name, idx in calls if name == fn.name), fn.line)
            out.append(_finding("A-CODE-07", subject(line), f"'{fn.name}' calls itself",
                                {"file": label, "line": line, "function": fn.name, "cycle": [fn.name, fn.name]}))

    # A-CODE-07 mutual recursion inside the file (reported once per cycle)
    reported: set[frozenset] = set()
    for start in sorted(fns):
        stack = [(start, [start])]
        visited = set()
        while stack:
            cur, path = stack.pop()
            for callee in sorted(fns[cur].calls):
                if callee == start and len(path) > 1:
                    key = frozenset(path)
                    if key not in reported:
                        reported.add(key)
                        out.append(_finding(
                            "A-CODE-07", subject(fns[start].line),
                            f"mutual recursion: {' -> '.join(path + [start])}",
                            {"file": label, "line": fns[start].line, "function": start, "cycle": path + [start]}))
                elif callee in fns and callee not in visited and callee != cur:
                    visited.add(callee)
                    stack.append((callee, path + [callee]))
    stats = {"functions": len(fn_list), "hooks": sorted(n for n, k in hooks.items() if k),
             "defined": sorted(fns)}
    return out, stats


def _is_under(path: Path, parent: Path) -> bool:
    try:
        Path(os.path.realpath(path)).relative_to(os.path.realpath(parent))
        return True
    except ValueError:
        return False


def list_user_sources(user_dir: Path, out_dir: Path | None = None) -> tuple[list[Path], list[dict]]:
    """User-owned C/C++ files, never following links and never entering generated output."""
    files: list[Path] = []
    skipped: list[dict] = []
    user_dir = Path(user_dir)
    if not user_dir.is_dir() or user_dir.is_symlink():
        return files, skipped
    gen_dir = Path(out_dir) / "gen" if out_dir else None
    if gen_dir is not None and _is_under(user_dir, gen_dir):
        skipped.append({"path": str(user_dir), "reason": "the user directory is inside generated output"})
        return files, skipped
    for root, dirs, names in os.walk(user_dir, followlinks=False):
        root_path = Path(root)
        dirs[:] = sorted(d for d in dirs if not (root_path / d).is_symlink() and not d.startswith(".")
                         and not (gen_dir is not None and _is_under(root_path / d, gen_dir)))
        for name in sorted(names):
            path = root_path / name
            if not name.lower().endswith(SOURCE_SUFFIXES):
                continue
            if path.is_symlink():
                skipped.append({"path": path.relative_to(user_dir).as_posix(), "reason": "symbolic link"})
                continue
            if path.stat().st_size > MAX_SOURCE_BYTES:
                skipped.append({"path": path.relative_to(user_dir).as_posix(), "reason": "larger than 1 MiB"})
                continue
            files.append(path)
            if len(files) >= MAX_SOURCE_FILES:
                skipped.append({"path": "", "reason": f"more than {MAX_SOURCE_FILES} files; the rest were not scanned"})
                return files, skipped
    return files, skipped


def _generated_hooks(out_dir: Path | None, component: str) -> list[str] | None:
    """Hook names declared in the generated component header, when a generated tree is given."""
    if not out_dir:
        return None
    header = Path(out_dir) / "gen" / "components" / component / f"{component}.h"
    if not header.is_file() or header.is_symlink() or header.stat().st_size > MAX_SOURCE_BYTES:
        return None
    names = cscan.prototypes(cscan.tokenize(header.read_text(encoding="utf-8", errors="replace")))
    return sorted({n for n in names if n.startswith(component + "_on_")})


def run_cppcheck(files: list[Path], user_dir: Path, include_dirs: list[Path], timeout_s: int,
                 max_findings: int) -> tuple[list[Finding], str]:
    """Bounded cppcheck run; returns (findings, status). Status: ran | absent | timeout | failed | no-files."""
    exe = shutil.which("cppcheck")
    if not exe:
        return [], "absent"
    if not files:
        return [], "no-files"
    cmd = ["--xml", "--xml-version=2", "--quiet", "--enable=warning,portability", "--inline-suppr",
           "--suppress=missingInclude", "--suppress=missingIncludeSystem", "--suppress=unmatchedSuppression",
           "--suppress=checkersReport", "--suppress=normalCheckLevelMaxBranches", "--max-configs=2"]
    for inc in include_dirs:
        if inc.is_dir():
            cmd.append(f"-I{inc}")
    cmd.extend(str(f) for f in files[:200])
    # WF-SEC-02: through the isolated runner (allow-listed, minimal environment, rlimits, no network,
    # cwd and path arguments confined to the user directory and the include directories).
    from wf.agent import runner
    try:
        proc = runner.run("cppcheck", cmd, cwd=user_dir, confine=user_dir,
                          read_roots=[*include_dirs, *{Path(f).resolve().parent for f in files[:200]}],
                          timeout_s=timeout_s)
    except (runner.RunnerError, OSError):
        return [], "failed"
    if proc.timed_out:
        return [], "timeout"
    if proc.isolation_failed:
        return [], "isolation-unavailable"
    xml_text = proc.stderr[: 2 * 1024 * 1024]
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError:
        return [], "failed"
    out: list[Finding] = []
    sev_map = {"error": "warning", "warning": "warning"}
    for err in root.iter("error"):
        cid = err.get("id", "")
        if cid in ("missingInclude", "missingIncludeSystem", "unmatchedSuppression", "checkersReport",
                   "normalCheckLevelMaxBranches", "toomanyconfigs"):
            continue
        loc = err.find("location")
        file_name = loc.get("file", "") if loc is not None else ""
        line = int(loc.get("line", "0") or 0) if loc is not None else 0
        try:
            rel = Path(file_name).resolve().relative_to(Path(user_dir).resolve()).as_posix() if file_name else "?"
        except ValueError:
            continue    # a location outside the user directory (an included header) is not user code
        out.append(_finding(
            "A-CODE-09", f"user/{rel}:{line}", f"cppcheck {cid}: {err.get('msg', '')[:300]}",
            {"file": f"user/{rel}", "line": line, "cppcheck_id": cid, "cppcheck_severity": err.get("severity", ""),
             "cwe": err.get("cwe", "")},
            severity=sev_map.get(err.get("severity", ""), "info")))
        if len(out) >= max_findings:
            break
    return out, "ran"


def _read_source(path: Path) -> str | None:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_SOURCE_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _generated_sources(out_dir: Path | None, *parts: str) -> list[Path]:
    """C/C++ files directly inside one directory of the generated tree (never followed through links)."""
    if not out_dir:
        return []
    folder = Path(out_dir).joinpath("gen", *parts)
    if not folder.is_dir() or folder.is_symlink():
        return []
    return sorted(p for p in folder.iterdir() if p.name.lower().endswith(SOURCE_SUFFIXES) and not p.is_symlink())[:200]


def check_aep(model: dict | None, user_dir: Path, files: list[Path], out_dir: Path | None = None,
              deployments: list[str] | None = None, selection: dict | None = None) -> tuple[list[Finding], dict]:
    """A-CODE-10: calls outside the applicable SCA 4.1 AEP function list, per component.

    Reads the user-owned sources of each component and, when a generated tree is given, the
    generated sources of the component (``gen/components/<Component>``). Findings are warnings and
    carry the label of the data file (the Appendix B profile function lists).
    """
    stats: dict = {"status": "skipped", "label": aep.LABEL, "data_file": aep.DATA_PATH.name, "files": 0,
                   "generated_files": 0, "shared_files": 0, "calls": 0, "profiles": {}, "skipped_tests": 0}
    if not model:
        stats["reason"] = "no valid model: the component and domain of a file are unknown"
        return [], stats
    try:
        data = aep.load_profiles()
        selection = aep.check_selection(selection, data)
    except (aep.AepDataError, ValueError) as exc:
        stats.update(status="unavailable", reason=str(exc)[:300])
        return [], stats
    stats["selection"] = dict(sorted(selection.items()))
    comps = {c["id"]: c for c in model.get("components", []) if isinstance(c.get("id"), str)}
    message_prefixes = tuple(f"{m['id']}_" for m in model.get("messages", []) if isinstance(m.get("id"), str))
    user_dir = Path(user_dir)
    by_comp: dict[str, list[tuple[str, str, str, bool]]] = {}       # component -> (label, file name, text, generated)
    shared_sources: list[tuple[str, str, str, bool]] = []           # user code outside any component directory
    for path in files:
        rel = path.relative_to(user_dir)
        text = _read_source(path)
        if text is None:
            continue
        entry = (f"user/{rel.as_posix()}", path.name, text, False)
        if len(rel.parts) < 2 or rel.parts[0] not in comps:
            shared_sources.append(entry)
        else:
            by_comp.setdefault(rel.parts[0], []).append(entry)
    for comp_id in comps:
        for path in _generated_sources(out_dir, "components", comp_id):
            text = _read_source(path)
            if text is not None:
                by_comp.setdefault(comp_id, []).append((f"gen/components/{comp_id}/{path.name}", path.name, text, True))
    shared: set[str] = set()                # message codecs and other generated headers every component may call
    for path in _generated_sources(out_dir, "common"):
        if aep.is_header(path.name):
            text = _read_source(path)
            if text is not None:
                shared |= aep.declared_names(text)
    for _, _, text, _ in shared_sources:      # shared user code may be called from any component
        shared |= aep.declared_names(text)
    # Shared user code can be linked into any component, so it has to fit every profile in use.
    shared_profiles: dict[str, list[str]] = {}
    for comp in comps.values():
        for pid, why in aep.component_profiles(model, comp, None, deployments, selection, data).items():
            shared_profiles.setdefault(pid, []).extend(f"component '{comp['id']}': {w}" for w in why[:1])
    all_prefixes = tuple(f"{cid}_" for cid in comps) + message_prefixes
    findings: list[Finding] = []
    used: dict[str, str] = {}
    work = [(None, shared_sources)] + [(comp_id, by_comp[comp_id]) for comp_id in sorted(by_comp)]
    for comp_id, sources in work:
        comp = comps.get(comp_id) if comp_id else None
        own = set(shared)
        for _, _, text, _ in sources:
            own |= aep.declared_names(text)
        impl_ids = {i.get("id") for i in comp.get("implementations", [])} if comp else set()
        owner = f"'{comp_id}'" if comp_id else "the user code"
        for label, name, text, generated in sources:
            stem = name.rsplit(".", 1)[0]
            if stem.startswith("test_"):
                stats["skipped_tests"] += 1          # host-side unit tests are not deployed component code
                continue
            if comp is None:
                profiles = {pid: why[:3] for pid, why in shared_profiles.items()}
                prefixes = all_prefixes
                stats["shared_files"] += 1
            else:
                impl_id = stem[len(comp_id) + 1:] if stem.startswith(comp_id + "_") else None
                profiles = aep.component_profiles(model, comp, impl_id if impl_id in impl_ids else None, deployments,
                                                  selection, data)
                prefixes = (comp_id + "_",) + message_prefixes
            if not profiles:
                continue
            items, n_calls = aep.check_file(text, label, own, prefixes, profiles, data,
                                            is_cpp=aep.is_cpp_file(name), generated=generated)
            stats["files"] += 1
            stats["generated_files"] += int(generated)
            stats["calls"] += n_calls
            for pid in profiles:
                used[pid] = data["profiles"][pid]["title"]
            for item in items:
                titles = " and ".join(data["profiles"][pid]["title"] for pid in item["outside"])
                if item["kind"] == "outside_profile":
                    message = (f"{item['name']}() ({', '.join(item['groups'])}) is outside the {titles} function "
                               f"list [Appendix B]")
                else:
                    message = (f"{item['name']}() is not in the {titles} function list and is not a function of "
                               f"{owner} or of the wf_ runtime [Appendix B]")
                findings.append(_finding(
                    "A-CODE-10", f"{label}:{item['line']}", message,
                    {"file": label, "line": item["line"], "lines": item["lines"], "function": item["function"],
                     "call": item["name"], "kind": item["kind"], "posix_groups": item["groups"],
                     "component": comp_id or "", "profiles_checked": item["checked"], "outside": item["outside"],
                     "applies_because": item["why"], "generated": generated, "basis": aep.LABEL}))
    stats["status"] = "ran"
    stats["profiles"] = dict(sorted(used.items()))
    return findings, stats


def check_code(model: dict | None, user_dir: Path, out_dir: Path | None = None,
               deployments: list[str] | None = None, pack_dirs: list[Path] | None = None,
               cppcheck: str = "auto", thresholds: dict | None = None,
               aep_selection: dict | None = None) -> tuple[list[Finding], dict]:
    """Code findings on user-owned sources under ``user_dir``.

    ``aep_selection`` overrides the AEP profile of rule A-CODE-10 per board domain or target kind,
    for example ``{"rpu": "sca_aep"}`` or ``{"*": "off"}``.
    """
    th = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    user_dir = Path(user_dir)
    if model:
        model = lowered_view(model)
    files, skipped = list_user_sources(user_dir, out_dir)
    findings: list[Finding] = []
    defined: dict[str, dict[str, set[str]]] = {}     # component dir -> file name -> defined functions
    n_functions = 0
    for path in files:
        rel = path.relative_to(user_dir)
        comp_dir = rel.parts[0] if len(rel.parts) > 1 else None
        text = path.read_text(encoding="utf-8", errors="replace")
        ctx = file_context(model, comp_dir, path.name)
        found, stats = scan_source(text, f"user/{rel.as_posix()}", ctx)
        findings.extend(found)
        n_functions += stats["functions"]
        defined.setdefault(comp_dir or "", {})[path.name] = set(stats["defined"])

    # A-CODE-08 hooks declared by the generator but not defined by the user
    if model and user_dir.is_dir():
        needed: dict[tuple[str, str], set[str]] = {}    # (component, implementation) -> deployments that use it
        insts = {i["id"]: i for i in model.get("assembly", {}).get("instances", [])}
        for dep in model.get("deployments", []):
            if deployments is not None and dep["id"] not in deployments:
                continue
            for pl in dep.get("placements", []):
                inst = insts.get(pl.get("instance"))
                if inst:
                    needed.setdefault((inst["component"], pl.get("implementation")), set()).add(dep["id"])
        for comp in model.get("components", []):
            for impl in comp.get("implementations", []):
                if impl.get("target_kind") == "fpga" or (comp["id"], impl["id"]) not in needed:
                    continue
                deps = sorted(needed[(comp["id"], impl["id"])])
                rt, life = component_hooks(comp, impl)
                expected = _generated_hooks(out_dir, comp["id"])
                source = "generated header" if expected is not None else "model"
                if expected is None:
                    expected = sorted(rt | life)
                else:
                    other_timers = {f"{comp['id']}_on_timer_{t['id']}" for i in comp["implementations"]
                                    for t in i.get("timers", [])} - rt
                    expected = [h for h in expected if h not in other_timers]
                comp_files = defined.get(comp["id"], {})
                stem = f"{comp['id']}_{impl['id']}"
                other_stems = {f"{comp['id']}_{i['id']}" for i in comp["implementations"] if i["id"] != impl["id"]}
                own = {name: fns for name, fns in comp_files.items()
                       if name.rsplit(".", 1)[0] not in other_stems and not name.lower().endswith((".h", ".hpp", ".hh", ".hxx"))}
                subject = f"user/{comp['id']}/{stem}"
                if not any(name.rsplit(".", 1)[0] == stem for name in own):
                    findings.append(_finding(
                        "A-CODE-08", subject,
                        f"no user file for implementation '{impl['id']}' of '{comp['id']}' "
                        f"({len(expected)} hook(s) to implement)",
                        {"component": comp["id"], "implementation": impl["id"], "deployments": deps,
                         "expected_hooks": expected, "source": source},
                        severity="info", suggestion="Run `wf generate` once to create the user template, then fill in the hooks."))
                    continue
                have = set().union(*own.values()) if own else set()
                for hook in expected:
                    if hook not in have:
                        findings.append(_finding(
                            "A-CODE-08", f"{subject}:{hook}",
                            f"hook '{hook}' is declared for '{comp['id']}' ({source}) but not defined in user code",
                            {"component": comp["id"], "implementation": impl["id"], "hook": hook,
                             "deployments": deps, "source": source, "files": sorted(own)}))

    status = "disabled"
    if cppcheck in ("auto", "on"):
        includes = [user_dir] + sorted(p for p in user_dir.iterdir() if p.is_dir() and not p.is_symlink()) \
            if user_dir.is_dir() and not user_dir.is_symlink() else []
        if out_dir:
            includes.append(Path(out_dir) / "gen" / "common")
            comp_root = Path(out_dir) / "gen" / "components"
            if comp_root.is_dir():
                includes.extend(sorted(p for p in comp_root.iterdir() if p.is_dir()))
        cpp_findings, status = run_cppcheck([f for f in files if not f.name.lower().endswith((".h", ".hpp", ".hh", ".hxx"))],
                                            user_dir, includes, th["cppcheck_timeout_s"], th["cppcheck_max_findings"])
        findings.extend(cpp_findings)
    # A-CODE-11 state shared by callbacks that the model puts on different contexts
    if model and user_dir.is_dir() and not user_dir.is_symlink():
        for comp in model.get("components", []):
            impl_list = [i for i in comp.get("implementations", []) if i.get("target_kind") != "fpga"]
            for impl in impl_list:
                try:
                    shared = sharedstate.shared_state(model, user_dir, comp["id"], impl["id"])
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                for sh in shared:
                    findings.append(_finding(
                        "A-CODE-11", f"user/{comp['id']}/{comp['id']}_{impl['id']}:{sh.key}",
                        sharedstate.describe(sh, comp["id"], impl["id"]),
                        {"component": comp["id"], "implementation": impl["id"], **sh.to_dict()}))
    aep_findings, aep_stats = check_aep(model, user_dir, files, out_dir, deployments, aep_selection)
    findings.extend(aep_findings)
    stats = {"user_dir": str(user_dir), "user_dir_exists": user_dir.is_dir(), "files": len(files),
             "functions": n_functions, "skipped": skipped, "cppcheck": status, "aep": aep_stats}
    return findings, stats


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def merge_findings(findings: list[Finding]) -> list[dict]:
    """Sort findings and fold identical ones from several deployments into one entry."""
    merged: dict[tuple, dict] = {}
    for f in findings:
        key = (f.rule_id, f.severity, f.subject, f.message, f.suggestion)
        dep = f.evidence.get("deployment")
        if key in merged:
            if dep and dep not in merged[key]["evidence"].setdefault("deployments", []):
                merged[key]["evidence"]["deployments"].append(dep)
            continue
        item = f.to_dict()
        if dep:
            evidence = {k: v for k, v in item["evidence"].items() if k != "deployment"}
            item["evidence"] = {"deployments": [dep], **evidence}
        merged[key] = item
    return sorted(merged.values(), key=lambda d: (SEVERITY_ORDER[d["severity"]], d["rule_id"], d["subject"], d["message"]))


def run_checks(model_path: Path, deployment: str | None = None, out_dir: Path | None = None,
               user_dir: Path | None = None, pack_dirs: list[Path] | None = None, scope: str = "all",
               cppcheck: str = "auto", thresholds: dict | None = None, aep_selection: dict | None = None) -> dict:
    """Run the analysers and return a JSON-serialisable report. Never raises on a bad model."""
    model_path = Path(model_path)
    user_dir = Path(user_dir) if user_dir else model_path.resolve().parent / "user"
    report: dict = {"model": model_path.name, "deployment": deployment, "scope": scope}
    try:
        model = load_json(model_path)
        if not isinstance(model, dict):
            raise ValueError("model root must be an object")
    except (OSError, ValueError) as exc:
        model = None
        report["compiler"] = {"ok": False, "errors": 1, "warnings": 0, "infos": 0,
                              "diagnostics": [{"rule_id": "E-PARSE-01", "severity": "error", "path": "/",
                                               "message": f"cannot read model: {exc}", "hint": ""}]}
    schema_ok = False
    if model is not None:
        _, diags = validate_model_obj(model, deployment, pack_dirs)
        items = diags.to_list()
        schema_ok = not any(d["rule_id"] in ("E-SCHEMA-01", "E-PARSE-01") for d in items)
        report["compiler"] = {
            "ok": not diags.has_errors,
            "errors": sum(d["severity"] == "error" for d in items),
            "warnings": sum(d["severity"] == "warning" for d in items),
            "infos": sum(d["severity"] == "info" for d in items),
            "diagnostics": [d for d in items if d["severity"] == "error"][:50],
        }
    findings: list[Finding] = []
    dep_ids = None
    if model is not None and schema_ok:
        known = [d["id"] for d in model.get("deployments", [])]
        dep_ids = [deployment] if deployment else None
        if deployment and deployment not in known:
            dep_ids = []
        if scope in ("all", "architecture"):
            findings.extend(check_architecture(model, dep_ids, pack_dirs, thresholds))
    stats = {"user_dir": str(user_dir), "user_dir_exists": user_dir.is_dir(), "files": 0, "functions": 0,
             "skipped": [], "cppcheck": "disabled"}
    if scope in ("all", "code"):
        code_findings, stats = check_code(model if schema_ok else None, user_dir, out_dir, dep_ids, pack_dirs,
                                          cppcheck, thresholds, aep_selection)
        findings.extend(code_findings)
    merged = merge_findings(findings)
    by_rule: dict[str, int] = {}
    for f in merged:
        by_rule[f["rule_id"]] = by_rule.get(f["rule_id"], 0) + 1
    report["summary"] = {"errors": sum(f["severity"] == "error" for f in merged),
                         "warnings": sum(f["severity"] == "warning" for f in merged),
                         "infos": sum(f["severity"] == "info" for f in merged),
                         "by_rule": dict(sorted(by_rule.items()))}
    report["code_scan"] = stats
    report["findings"] = merged
    return report


def format_report(report: dict) -> str:
    """Plain-text report in the style of the compiler's diagnostics."""
    lines = []
    comp = report.get("compiler", {})
    if comp and not comp.get("ok", True):
        lines.append(f"compiler: {comp.get('errors', 0)} error(s); the rules below ran on what could be read "
                     "(run `wf validate` for the full list)")
        for d in comp.get("diagnostics", [])[:10]:
            lines.append(f"  ERROR   {d['rule_id']:10} {d['path']}: {d['message']}")
    for f in report.get("findings", []):
        label = {"error": "ERROR", "warning": "WARNING", "info": "NOTE"}[f["severity"]]
        deps = f["evidence"].get("deployments")
        where = f" [{', '.join(deps)}]" if deps else ""
        lines.append(f"{label:7} {f['rule_id']:10} {f['subject']}{where}: {f['message']}")
        if f.get("suggestion"):
            lines.append(f"{'':18} -> {f['suggestion']}")
    scan = report.get("code_scan", {})
    if report.get("scope") in ("all", "code"):
        if scan.get("user_dir_exists"):
            lines.append(f"code scan: {scan.get('files', 0)} user file(s), {scan.get('functions', 0)} function(s), "
                         f"cppcheck {scan.get('cppcheck')}")
            aep_scan = scan.get("aep") or {}
            if aep_scan.get("status") == "ran" and aep_scan.get("files"):
                lines.append(f"AEP check (A-CODE-10): {aep_scan['files']} file(s), {aep_scan.get('calls', 0)} call(s) "
                             f"against {', '.join(aep_scan.get('profiles', {}).values()) or 'no profile'}; "
                             f"{aep_scan.get('label', aep.LABEL)}")
            elif aep_scan.get("status") == "unavailable":
                lines.append(f"AEP check (A-CODE-10) did not run: {aep_scan.get('reason', '')}")
        else:
            lines.append("code scan: no user directory yet (nothing to scan)")
    s = report.get("summary", {})
    lines.append(f"{s.get('errors', 0)} error(s), {s.get('warnings', 0)} warning(s), {s.get('infos', 0)} note(s)")
    return "\n".join(lines)


__all__ = ["RULES", "COMPILER_RULES", "DEFAULT_THRESHOLDS", "Finding", "FileContext", "rule_table", "explain_rule",
           "build_view", "check_architecture", "check_code", "scan_source", "file_context", "component_hooks",
           "run_checks", "format_report", "merge_findings", "list_user_sources", "run_cppcheck", "check_aep",
           "lowered_view"]
