"""A small C/C++ scanner: tokens with line numbers, and function bodies.

It is not a parser. It removes comments, string and character literals and preprocessor
lines, splits the rest into tokens, and finds function definitions by shape
(``name ( ... ) {`` at namespace level). That is enough for the code rules in
``wf.agent.checks`` and avoids the false positives of line-oriented regular expressions
(a ``malloc`` inside a comment or a string is never reported).
"""
from __future__ import annotations

from dataclasses import dataclass, field

KEYWORDS = frozenset("""
alignas alignof auto bool break case catch char class const constexpr continue default delete do double
else enum explicit extern float for friend goto if inline int long mutable namespace new noexcept
operator private protected public register restrict return short signed sizeof static struct switch
template this throw try typedef typename union unsigned using virtual void volatile while
_Alignas _Alignof _Atomic _Bool _Noreturn _Static_assert _Thread_local
""".split())

CONTROL_KEYWORDS = frozenset({"if", "for", "while", "switch", "catch", "return", "sizeof", "alignof",
                              "_Alignof", "do", "else", "case", "goto", "throw", "new", "delete"})

_PUNCT3 = ("<<=", ">>=", "...", "->*")
_PUNCT2 = ("->", "::", "++", "--", "<<", ">>", "<=", ">=", "==", "!=", "&&", "||", "+=", "-=", "*=", "/=",
           "%=", "&=", "|=", "^=", "##")


@dataclass(frozen=True)
class Token:
    text: str
    line: int
    kind: str  # "id" | "num" | "punct" | "str" | "chr"

    @property
    def is_id(self) -> bool:
        return self.kind == "id"


@dataclass
class Function:
    name: str                 # last identifier before the parameter list
    qualified: str            # with any Class:: prefix
    line: int                 # line of the name
    params: list[Token]       # tokens between the parentheses
    body: list[Token]         # tokens between the braces (exclusive)
    body_line: int = 0
    end_line: int = 0
    calls: set[str] = field(default_factory=set)

    @property
    def param_names(self) -> list[str]:
        """Best-effort parameter names: the last identifier of each comma-separated group."""
        names, depth, last = [], 0, None
        for tok in self.params:
            if tok.text in "([<" and tok.kind == "punct":
                depth += 1
            elif tok.text in ")]>" and tok.kind == "punct":
                depth -= 1
            elif tok.text == "," and depth == 0:
                if last:
                    names.append(last)
                last = None
            elif tok.is_id and tok.text not in KEYWORDS and depth == 0:
                last = tok.text
        if last:
            names.append(last)
        return names


def strip_source(text: str) -> str:
    """Blank out comments, literals and preprocessor lines, keeping every newline in place.

    String literals become ``""`` and character literals ``' '`` so the token stream keeps
    a placeholder where a value was.
    """
    out: list[str] = []
    i, n = 0, len(text)
    at_line_start = True
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if ch == "\\" and nxt == "\n":             # line continuation outside a literal
            out.append(" \n")
            i += 2
            continue
        if ch == "/" and nxt == "/":
            while i < n and text[i] != "\n":
                if text[i] == "\\" and i + 1 < n and text[i + 1] == "\n":
                    out.append("\n")
                    i += 2
                    continue
                i += 1
            continue
        if ch == "/" and nxt == "*":
            i += 2
            while i < n and not (text[i] == "*" and i + 1 < n and text[i + 1] == "/"):
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
            out.append(" ")
            continue
        if ch == "#" and at_line_start:            # preprocessor directive, with continuations
            while i < n and text[i] != "\n":
                if text[i] == "\\" and i + 1 < n and text[i + 1] == "\n":
                    out.append("\n")
                    i += 2
                    continue
                if text[i] == "/" and i + 1 < n and text[i + 1] == "*":
                    i += 2
                    while i < n and not (text[i] == "*" and i + 1 < n and text[i + 1] == "/"):
                        if text[i] == "\n":
                            out.append("\n")
                        i += 1
                    i += 2
                    continue
                if text[i] == "/" and i + 1 < n and text[i + 1] == "/":
                    while i < n and text[i] != "\n":
                        i += 1
                    break
                i += 1
            continue
        if ch == "R" and nxt == '"':                # C++ raw string literal R"delim( ... )delim"
            end_paren = text.find("(", i + 2)
            if end_paren != -1 and end_paren - (i + 2) <= 16:
                closer = ")" + text[i + 2:end_paren] + '"'
                stop = text.find(closer, end_paren + 1)
                stop = n if stop == -1 else stop + len(closer)
                out.append('""' + "\n" * text.count("\n", i, stop))
                i = stop
                at_line_start = False
                continue
        if ch == '"' or ch == "'":
            quote = ch
            j = i + 1
            while j < n and text[j] != quote:
                if text[j] == "\\" and j + 1 < n:
                    if text[j + 1] == "\n":
                        out.append("\n")
                    j += 2
                    continue
                if text[j] == "\n":                # unterminated literal: stop at the line end
                    break
                j += 1
            out.append('""' if quote == '"' else "' '")
            i = j + 1 if j < n and text[j] == quote else j
            at_line_start = False
            continue
        out.append(ch)
        if ch == "\n":
            at_line_start = True
        elif not ch.isspace():
            at_line_start = False
        i += 1
    return "".join(out)


def tokenize(text: str) -> list[Token]:
    """Tokens of a C/C++ source with comments, literals and directives removed."""
    src = strip_source(text)
    tokens: list[Token] = []
    i, n, line = 0, len(src), 1
    while i < n:
        ch = src[i]
        if ch == "\n":
            line += 1
            i += 1
            continue
        if ch.isspace():
            i += 1
            continue
        if ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            tokens.append(Token(src[i:j], line, "id"))
            i = j
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and src[i + 1].isdigit()):
            j = i + 1
            while j < n and (src[j].isalnum() or src[j] in "._'" or
                             (src[j] in "+-" and src[j - 1] in "eEpP")):
                j += 1
            tokens.append(Token(src[i:j], line, "num"))
            i = j
            continue
        if ch == '"':
            tokens.append(Token('""', line, "str"))
            i += 2
            continue
        if ch == "'":
            tokens.append(Token("' '", line, "chr"))
            i += 3
            continue
        three, two = src[i:i + 3], src[i:i + 2]
        if three in _PUNCT3:
            tokens.append(Token(three, line, "punct"))
            i += 3
        elif two in _PUNCT2:
            tokens.append(Token(two, line, "punct"))
            i += 2
        else:
            tokens.append(Token(ch, line, "punct"))
            i += 1
    return tokens


def match_close(tokens: list[Token], open_index: int) -> int:
    """Index of the bracket that closes ``tokens[open_index]``, or -1."""
    pairs = {"(": ")", "{": "}", "[": "]"}
    opener = tokens[open_index].text
    closer = pairs.get(opener)
    if closer is None:
        return -1
    depth = 0
    for k in range(open_index, len(tokens)):
        text = tokens[k].text
        if tokens[k].kind != "punct":
            continue
        if text == opener:
            depth += 1
        elif text == closer:
            depth -= 1
            if depth == 0:
                return k
    return -1


def calls_in(tokens: list[Token]) -> list[tuple[str, int]]:
    """``(name, token index)`` of every call-shaped ``name (`` that is not a member access or a declaration."""
    found = []
    for k in range(len(tokens) - 1):
        tok = tokens[k]
        if not tok.is_id or tok.text in KEYWORDS or tokens[k + 1].text != "(":
            continue
        prev = tokens[k - 1] if k else None
        if prev is not None and prev.kind == "punct" and prev.text in (".", "->"):
            continue
        found.append((tok.text, k))
    return found


_TRAILING_QUALIFIERS = frozenset({"const", "noexcept", "override", "final", "volatile", "mutable"})


def _scan_functions(tokens: list[Token], start: int, stop: int, out: list[Function]) -> None:
    k = start
    while k < stop:
        tok = tokens[k]
        if tok.kind == "punct" and tok.text == "{":
            close = match_close(tokens, k)
            if close == -1 or close > stop:
                return
            # Transparent blocks: namespace X { ... }, extern "C" { ... }, class/struct bodies.
            back = k - 1
            header = []
            while back >= start and tokens[back].text not in (";", "}", "{") and len(header) < 12:
                header.append(tokens[back].text)
                back -= 1
            if any(word in header for word in ("namespace", "extern", "class", "struct")) and "=" not in header:
                _scan_functions(tokens, k + 1, close, out)
            k = close + 1
            continue
        if tok.is_id and tok.text not in KEYWORDS and k + 1 < stop and tokens[k + 1].text == "(":
            rparen = match_close(tokens, k + 1)
            if rparen == -1 or rparen >= stop:
                k += 1
                continue
            after = rparen + 1
            while after < stop and tokens[after].is_id and tokens[after].text in _TRAILING_QUALIFIERS:
                after += 1
            if after < stop and tokens[after].text == "{" and tokens[after].kind == "punct":
                prev = tokens[k - 1].text if k > start else ""
                if prev not in ("=", ",", "(", "return"):
                    close = match_close(tokens, after)
                    if close == -1:
                        return
                    qualified = tok.text
                    back = k - 1
                    while back - 1 >= start and tokens[back].text == "::" and tokens[back - 1].is_id:
                        qualified = tokens[back - 1].text + "::" + qualified
                        back -= 2
                    fn = Function(name=tok.text, qualified=qualified, line=tok.line,
                                  params=tokens[k + 2:rparen], body=tokens[after + 1:close],
                                  body_line=tokens[after].line, end_line=tokens[close].line)
                    fn.calls = {name for name, _ in calls_in(fn.body)}
                    out.append(fn)
                    k = close + 1
                    continue
            k = rparen + 1
            continue
        k += 1


def functions(tokens: list[Token]) -> list[Function]:
    """Function definitions found at file, namespace, ``extern "C"`` or class level."""
    out: list[Function] = []
    _scan_functions(tokens, 0, len(tokens), out)
    return out


def prototypes(tokens: list[Token]) -> list[str]:
    """Names declared as ``name ( ... ) ;`` outside any function body (used on generated headers)."""
    names: list[str] = []
    depth = 0
    k = 0
    while k < len(tokens) - 1:
        tok = tokens[k]
        if tok.kind == "punct" and tok.text == "{":
            # Only extern "C" { ... } is transparent in a header; skip other braces.
            if k >= 2 and tokens[k - 2].text == "extern":
                k += 1
                continue
            close = match_close(tokens, k)
            k = close + 1 if close != -1 else len(tokens)
            continue
        if tok.is_id and tok.text not in KEYWORDS and tokens[k + 1].text == "(":
            rparen = match_close(tokens, k + 1)
            if rparen != -1 and rparen + 1 < len(tokens) and tokens[rparen + 1].text == ";":
                names.append(tok.text)
                k = rparen + 2
                continue
        k += 1
    del depth
    return names


__all__ = ["Token", "Function", "strip_source", "tokenize", "functions", "prototypes", "calls_in",
           "match_close", "KEYWORDS", "CONTROL_KEYWORDS"]
