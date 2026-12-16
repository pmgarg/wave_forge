"""State shared by callbacks that run on different execution contexts (rule A-CODE-11).

Callbacks of one component that the model puts on one context are serialised by the runtime:
they may share state without a lock. Once a handler and a timer (or two handlers) are on two
contexts, they run in two threads (tasks on an RTOS) and every piece of state that both touch,
with a write on at least one side, is a data race unless the user code protects it.

This is static analysis of the user source with the token scanner of ``wf.agent.cscan``; it is
not a proof. What it treats as state:

- file-scope variables and ``static`` locals of the analysed files (not ``const``, ``_Atomic``,
  ``std::atomic`` or thread-local ones);
- fields of the component state, reached through a pointer whose type is ``<Component>_state``
  or that is initialised from ``<Component>_state_of(...)``, and ``this->field`` in C++.

An access is a write when the lvalue is assigned, incremented or decremented, when its address
is taken (``&s->tx``: a helper may change it) or when it is the destination of ``memcpy``-like
calls. Calls are followed inside the analysed files (the implementation file, the local headers
it includes, and the other non-test sources of the component directory). Lifecycle hooks are
not considered: they do not run concurrently with the handlers of a started component. A
callback that takes a lock (mutex, semaphore, atomic operation) anywhere on its call path counts
as protected; when every access to a piece of state is protected, nothing is reported.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from wf.agent import cscan

MAX_FILES = 64
MAX_BYTES = 2 * 1024 * 1024
_INCLUDE_RE = re.compile(r'^[ \t]*#[ \t]*include[ \t]*"([^"\n]+)"', re.M)
_ASSIGN = frozenset({"=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>="})
_INCDEC = frozenset({"++", "--"})
_DEST_FIRST = frozenset({"memcpy", "memmove", "memset", "strcpy", "strncpy", "strcat", "strncat", "snprintf",
                         "sprintf", "vsnprintf", "bzero"})
_LOCKS = frozenset({"pthread_mutex_lock", "pthread_mutex_trylock", "pthread_spin_lock", "pthread_rwlock_wrlock",
                    "pthread_rwlock_rdlock", "mtx_lock", "mtx_trylock", "mtx_timedlock", "sem_wait", "sem_trywait",
                    "xSemaphoreTake", "taskENTER_CRITICAL", "portENTER_CRITICAL", "k_mutex_lock", "k_sem_take",
                    "lock_guard", "unique_lock", "scoped_lock", "lock", "try_lock"})
_ATOMIC_PREFIXES = ("atomic_", "__atomic_", "__sync_", "std::atomic")
_STOP_FIRST = frozenset({"return", "using", "template", "namespace", "class", "else", "case", "goto", "do",
                         "delete", "throw", "sizeof", "typedef"})
_NOT_STATE_TYPES = frozenset({"const", "_Atomic", "atomic", "_Thread_local", "thread_local", "__thread", "typedef",
                              "extern", "constexpr"})


@dataclass
class Access:
    key: str          # "state:tx", "file:g_count", "this:count"
    write: bool
    line: int
    file: str
    function: str
    atomic: bool = False   # an atomic operation, or a field / variable of atomic type


@dataclass
class Shared:
    key: str
    contexts: dict[str, list[str]] = field(default_factory=dict)      # context -> callbacks
    writes: dict[str, list[str]] = field(default_factory=dict)        # context -> callbacks that write
    lines: list[str] = field(default_factory=list)

    def label(self) -> str:
        kind, _, name = self.key.partition(":")
        return {"state": f"state field '{name}'", "file": f"file-scope variable '{name}'",
                "this": f"member '{name}'"}.get(kind, name)

    def to_dict(self) -> dict:
        return {"state": self.key, "what": self.label(), "contexts": {c: sorted(v) for c, v in sorted(self.contexts.items())},
                "written_in": {c: sorted(v) for c, v in sorted(self.writes.items())}, "where": self.lines[:8]}


# --------------------------------------------------------------------------- sources

def component_sources(user_dir: Path, component: str, implementation: str, impl_ids: list[str]) -> dict[str, str]:
    """{label: text} of the files compiled into one implementation: its file, the other non-test sources of
    the component directory that are not another implementation's file, and every local header they include."""
    user_dir = Path(user_dir).resolve()
    comp_dir = user_dir / component
    if not comp_dir.is_dir() or comp_dir.is_symlink():
        return {}
    others = {f"{component}_{i}" for i in impl_ids if i != implementation}
    roots: list[Path] = []
    for path in sorted(comp_dir.iterdir()):
        if path.is_symlink() or not path.is_file() or path.suffix.lower() not in (".c", ".cc", ".cpp", ".cxx"):
            continue
        stem = path.stem
        if stem in others or stem.startswith("test_") or stem.endswith("_test"):
            continue
        roots.append(path)
    out: dict[str, str] = {}
    queue = list(roots)
    total = 0
    while queue and len(out) < MAX_FILES:
        path = queue.pop(0).resolve()
        label = f"user/{path.relative_to(user_dir).as_posix()}"
        if label in out:
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        total += len(data)
        if total > MAX_BYTES:
            break
        text = data.decode("utf-8", errors="replace")
        out[label] = text
        for name in _INCLUDE_RE.findall(text):
            for base in (path.parent, comp_dir, Path(user_dir)):
                cand = (base / name)
                try:
                    cand = cand.resolve()
                except OSError:
                    continue
                if cand.is_file() and _under(cand, user_dir):
                    queue.append(cand)
                    break
    return out


def _under(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except (ValueError, OSError):
        return False


# --------------------------------------------------------------------------- scanning

def _file_scope_names(tokens: list[cscan.Token]) -> set[str]:
    """Variables declared at file (or namespace) scope that can be shared: not const, atomic or thread-local."""
    names: set[str] = set()
    stmt: list[cscan.Token] = []
    k = 0
    n = len(tokens)
    while k < n:
        tok = tokens[k]
        if tok.kind == "punct" and tok.text == "{":
            close = cscan.match_close(tokens, k)
            if close == -1:
                break
            head = [t.text for t in stmt]
            if head and head[-1] == ")" or "namespace" in head or (head and head[0] == "extern" and len(head) <= 2):
                # function body (skip) or a transparent block (scan inside)
                if not (head and head[-1] == ")"):
                    names |= _file_scope_names(tokens[k + 1:close])
                stmt = []
                k = close + 1
                continue
            stmt.append(cscan.Token("{}", tok.line, "punct"))
            k = close + 1
            continue
        if tok.kind == "punct" and tok.text == ";":
            names |= _declarators(stmt)
            stmt = []
            k += 1
            continue
        stmt.append(tok)
        k += 1
    return names


def _declarators(stmt: list[cscan.Token], local: bool = False) -> set[str]:
    """Names declared by one declaration statement. At file scope, const, atomic and thread-local
    declarations are left out (they cannot race); for locals every declared name counts."""
    if not stmt:
        return set()
    if not local and (any(t.text in _NOT_STATE_TYPES for t in stmt)
                      or any(t.is_id and (t.text == "atomic" or t.text.startswith("atomic_")) for t in stmt)):
        return set()
    words = [t for t in stmt if t.is_id]
    if len(words) < 2 or words[0].text in _STOP_FIRST or (stmt[0].text in ("struct", "union", "enum")
                                                         and stmt[-1].text == "{}"):
        return set()
    out: set[str] = set()
    depth, in_init = 0, False
    for k, tok in enumerate(stmt):
        if tok.kind == "punct" and tok.text in "([":
            if tok.text == "(" and depth == 0 and not in_init:
                return set()          # a prototype or a function pointer: not handled
            depth += 1
        elif tok.kind == "punct" and tok.text in ")]":
            depth = max(0, depth - 1)
        if depth:
            continue
        if tok.text == ",":
            in_init = False
        elif tok.text == "=":
            in_init = True
        elif tok.is_id and not in_init and tok.text not in cscan.KEYWORDS:
            nxt = stmt[k + 1].text if k + 1 < len(stmt) else ";"
            if nxt in (",", "=", "[", ";"):
                out.add(tok.text)
    return out


def _static_locals(fn: cscan.Function) -> set[str]:
    names: set[str] = set()
    stmt: list[cscan.Token] = []
    for tok in fn.body:
        if tok.kind == "punct" and tok.text in (";", "{", "}"):
            if stmt and stmt[0].text == "static":
                names |= _declarators(stmt[1:])
            stmt = []
            continue
        stmt.append(tok)
    return names


def _state_aliases(fn: cscan.Function, component: str) -> set[str]:
    """Names in ``fn`` that point at the component state."""
    state_type = f"{component}_state"
    accessor = f"{component}_state_of"
    aliases: set[str] = set()
    params = fn.params
    group: list[cscan.Token] = []
    for tok in params + [cscan.Token(",", 0, "punct")]:
        if tok.text == ",":
            ids = [t.text for t in group if t.is_id]
            if state_type in ids and ids[-1] != state_type:
                aliases.add(ids[-1])
            group = []
        else:
            group.append(tok)
    body = fn.body
    for k, tok in enumerate(body):
        if tok.is_id and tok.text == state_type:
            # <Comp>_state *s ... ;  (a declaration, initialised or not)
            j = k + 1
            while j < len(body) and body[j].text in ("*", "const", "restrict", "volatile"):
                j += 1
            if j < len(body) and body[j].is_id and body[j - 1].text == "*":
                aliases.add(body[j].text)
        if tok.is_id and tok.text == accessor and k >= 2 and body[k - 1].text == "=" and body[k - 2].is_id:
            aliases.add(body[k - 2].text)
    return aliases


def _lvalue_end(body: list[cscan.Token], j: int) -> int:
    """Index just after a member / subscript chain that starts at ``j``."""
    n = len(body)
    while j < n:
        t = body[j]
        if t.text == "[" and t.kind == "punct":
            close = cscan.match_close(body, j)
            if close == -1:
                return n
            j = close + 1
        elif t.text in (".", "->") and j + 1 < n and body[j + 1].is_id:
            j += 2
        else:
            break
    return j


def _is_write(body: list[cscan.Token], start: int, end: int) -> bool:
    if end < len(body) and (body[end].text in _ASSIGN or body[end].text in _INCDEC):
        return True
    prev = body[start - 1].text if start else ""
    if prev in _INCDEC:
        return True
    if prev == "&":
        before = body[start - 2].text if start >= 2 else "("
        if before in ("(", ",", "=", "return", "{", ";", "?", ":") or before in _ASSIGN:
            return True
    # first argument of memcpy-like calls
    if prev == "(" and start >= 2 and body[start - 2].text in _DEST_FIRST:
        return True
    return False


def _in_atomic_call(body: list[cscan.Token], k: int, end: int) -> bool:
    """True when the lvalue at ``k`` is an argument of ``atomic_*`` / ``__atomic_*`` / ``__sync_*`` or is used
    through a member call of std::atomic (``x.load()``, ``x.fetch_add(1)``)."""
    if end + 1 < len(body) and body[end - 1].is_id and body[end].text == "(" \
            and body[end - 1].text in ("load", "store", "exchange", "fetch_add", "fetch_sub", "fetch_or",
                                       "fetch_and", "fetch_xor", "compare_exchange_weak", "compare_exchange_strong"):
        return True
    depth = 0
    j = k - 1
    while j >= 0:
        t = body[j]
        if t.kind == "punct" and t.text in (";", "{", "}"):
            return False
        if t.kind == "punct" and t.text == ")":
            depth += 1
        elif t.kind == "punct" and t.text == "(":
            if depth == 0:
                return j > 0 and body[j - 1].is_id and body[j - 1].text.startswith(_ATOMIC_PREFIXES)
            depth -= 1
        j -= 1
    return False


def _atomic_names(tokens: list[cscan.Token]) -> set[str]:
    """Names declared anywhere (struct fields included) with an atomic type."""
    names: set[str] = set()
    stmt: list[cscan.Token] = []
    for tok in tokens:
        if tok.kind == "punct" and tok.text in (";", "{", "}"):
            if any(t.is_id and (t.text in ("_Atomic", "atomic") or t.text.startswith("atomic_")) for t in stmt):
                names |= _declarators([t for t in stmt if t.text != "_Atomic"], local=True) | \
                    {t.text for t in stmt[-1:] if t.is_id}
            stmt = []
            continue
        stmt.append(tok)
    return names


def _accesses(fn: cscan.Function, file_label: str, component: str, file_vars: set[str],
              atomic_names: frozenset = frozenset()) -> list[Access]:
    body = fn.body
    aliases = _state_aliases(fn, component)
    locals_ = _local_names(fn) - _static_locals(fn)
    statics = _static_locals(fn)
    out: list[Access] = []
    for k, tok in enumerate(body):
        if not tok.is_id:
            continue
        prev = body[k - 1].text if k else ""
        if prev in (".", "->", "::"):
            continue
        nxt = body[k + 1].text if k + 1 < len(body) else ""
        if (tok.text in aliases or tok.text == "this") and nxt == "->" and k + 2 < len(body) and body[k + 2].is_id:
            end = _lvalue_end(body, k + 3)
            kind = "this" if tok.text == "this" else "state"
            name = body[k + 2].text
            out.append(Access(f"{kind}:{name}", _is_write(body, k, end), tok.line, file_label, fn.name,
                              name in atomic_names or _in_atomic_call(body, k, end)))
            continue
        if nxt == "(":
            continue
        if tok.text in statics:
            key = f"file:{fn.name}.{tok.text}"
        elif tok.text in file_vars and tok.text not in locals_:
            key = f"file:{tok.text}"
        else:
            continue
        end = _lvalue_end(body, k + 1)
        out.append(Access(key, _is_write(body, k, end), tok.line, file_label, fn.name,
                          tok.text in atomic_names or _in_atomic_call(body, k, end)))
    return out


def _local_names(fn: cscan.Function) -> set[str]:
    """Parameters and automatic locals of ``fn`` (static locals are state and are handled apart)."""
    names = set(fn.param_names)
    stmt: list[cscan.Token] = []
    for tok in fn.body:
        if tok.kind == "punct" and tok.text in (";", "{", "}", "(", ")"):
            if tok.text != "(" and stmt and stmt[0].text != "static":
                names |= _declarators(stmt, local=True)
            stmt = []
            continue
        stmt.append(tok)
    return names


def _takes_lock(fn: cscan.Function) -> bool:
    """A mutex, semaphore or critical section on this function (atomics are judged per access)."""
    if fn.calls & _LOCKS:
        return True
    return any(tok.is_id and tok.text in ("lock_guard", "unique_lock", "scoped_lock") for tok in fn.body)


# --------------------------------------------------------------------------- analysis

def callbacks_of(comp: dict, impl: dict) -> dict[str, str]:
    """{hook function name: context id} for the real-time callbacks of one implementation."""
    out: dict[str, str] = {}
    name = comp["id"]
    for h in impl.get("handlers", []):
        if h.get("port") and h.get("context"):
            out[f"{name}_on_{h['port']}"] = h["context"]
    for t in impl.get("timers", []):
        if t.get("id") and t.get("context"):
            out[f"{name}_on_timer_{t['id']}"] = t["context"]
    return out


def analyse(sources: dict[str, str], component: str, callbacks: dict[str, str]) -> list[Shared]:
    """State that callbacks on two or more contexts touch, with a write on at least one of them."""
    if len(set(callbacks.values())) < 2:
        return []
    fns: dict[str, tuple[cscan.Function, str]] = {}
    file_vars: set[str] = set()
    atomic: set[str] = set()
    for label, text in sources.items():
        tokens = cscan.tokenize(text)
        file_vars |= _file_scope_names(tokens)
        atomic |= _atomic_names(tokens)
        for fn in cscan.functions(tokens):
            fns.setdefault(fn.name, (fn, label))
    per_fn: dict[str, list[Access]] = {}
    for fname, (fn, label) in fns.items():
        per_fn[fname] = _accesses(fn, label, component, file_vars, frozenset(atomic))
    # (key) -> context -> [(callback, write, protected, where)]
    seen: dict[str, dict[str, list[tuple[str, bool, bool, str]]]] = {}
    for hook, context in sorted(callbacks.items()):
        if hook not in fns:
            continue
        reach = _reach(fns, hook)
        protected = any(_takes_lock(fns[f][0]) for f in reach)
        for f in reach:
            for acc in per_fn.get(f, []):
                seen.setdefault(acc.key, {}).setdefault(context, []).append(
                    (hook, acc.write, protected or acc.atomic, f"{acc.file}:{acc.line} ({acc.function}, {'write' if acc.write else 'read'})"))
    out: list[Shared] = []
    for key, by_ctx in sorted(seen.items()):
        if len(by_ctx) < 2:
            continue
        if not any(w for rows in by_ctx.values() for _, w, _, _ in rows):
            continue
        if all(p for rows in by_ctx.values() for _, _, p, _ in rows):
            continue
        sh = Shared(key)
        for ctx_id, rows in sorted(by_ctx.items()):
            sh.contexts[ctx_id] = sorted({r[0] for r in rows})
            writers = sorted({r[0] for r in rows if r[1]})
            if writers:
                sh.writes[ctx_id] = writers
            for r in rows:
                if r[3] not in sh.lines:
                    sh.lines.append(r[3])
        out.append(sh)
    return out


def _reach(fns: dict[str, tuple[cscan.Function, str]], root: str) -> list[str]:
    seen = [root]
    queue = [root]
    while queue:
        cur = queue.pop(0)
        for callee in sorted(fns[cur][0].calls):
            if callee in fns and callee not in seen:
                seen.append(callee)
                queue.append(callee)
    return seen


def shared_state(model: dict, user_dir: Path, component: str, implementation: str) -> list[Shared]:
    """Shared state of one implementation under the contexts that ``model`` gives it."""
    comp = next((c for c in model.get("components", []) if c.get("id") == component), None)
    if comp is None:
        return []
    impl = next((i for i in comp.get("implementations", []) if i.get("id") == implementation), None)
    if impl is None or impl.get("target_kind") == "fpga":
        return []
    callbacks = callbacks_of(comp, impl)
    if len(set(callbacks.values())) < 2:
        return []
    sources = component_sources(Path(user_dir), component, implementation,
                                [i.get("id") for i in comp.get("implementations", [])])
    return analyse(sources, component, callbacks) if sources else []


def describe(sh: Shared, component: str, implementation: str) -> str:
    parts = "; ".join(f"context '{c}': {', '.join(cbs)}" for c, cbs in sorted(sh.contexts.items()))
    writers = sorted({cb for cbs in sh.writes.values() for cb in cbs})
    return (f"{sh.label()} of {component}/{implementation} is used by callbacks on {len(sh.contexts)} different "
            f"contexts ({parts}) and written by {', '.join(writers)}: they run concurrently, so this is a data race "
            "unless the user code protects it")


__all__ = ["Shared", "analyse", "callbacks_of", "component_sources", "shared_state", "describe"]
