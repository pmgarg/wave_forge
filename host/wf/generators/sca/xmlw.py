"""A very small deterministic XML writer (standard library only).

Attributes are written in the order they are given, children in the order they are added,
two-space indentation, LF line ends, UTF-8. The first two lines are the XML declaration
(with `standalone="no"`) and the DOCTYPE, as SCA 4.1 Appendix D-1 SCA502 asks.
"""
from __future__ import annotations

from xml.sax.saxutils import escape, quoteattr


def clean(text) -> str:
    """Drop characters that are not allowed in XML 1.0 documents."""
    out = []
    for ch in str(text):
        cp = ord(ch)
        if cp in (0x9, 0xA, 0xD) or 0x20 <= cp <= 0xD7FF or 0xE000 <= cp <= 0xFFFD or 0x10000 <= cp <= 0x10FFFF:
            out.append(ch)
    return "".join(out)


class Comment:
    def __init__(self, text: str):
        self.text = text

    def render(self, indent: int) -> list[str]:
        body = clean(self.text).replace("--", "- -").strip()
        if body.endswith("-"):
            body += " "
        return ["  " * indent + f"<!-- {body} -->"]


class Element:
    def __init__(self, tag: str, attrs: list[tuple[str, object]] | None = None, text: str | None = None):
        self.tag = tag
        self.attrs = [(k, v) for k, v in (attrs or []) if v is not None]
        self.text = text
        self.children: list[Element | Comment] = []

    def add(self, tag: str, attrs: list[tuple[str, object]] | None = None, text: str | None = None) -> "Element":
        child = Element(tag, attrs, text)
        self.children.append(child)
        return child

    def append(self, node: "Element | Comment") -> "Element | Comment":
        self.children.append(node)
        return node

    def comment(self, text: str) -> None:
        self.children.append(Comment(text))

    def render(self, indent: int = 0) -> list[str]:
        pad = "  " * indent
        head = self.tag + "".join(f" {k}={quoteattr(clean(v))}" for k, v in self.attrs)
        if self.children:
            lines = [f"{pad}<{head}>"]
            for child in self.children:
                lines.extend(child.render(indent + 1))
            lines.append(f"{pad}</{self.tag}>")
            return lines
        if self.text is not None and self.text != "":
            return [f"{pad}<{head}>{escape(clean(self.text))}</{self.tag}>"]
        return [f"{pad}<{head}/>"]


# SCA 4.1 Appendix D-1, D-1.1 (SCA502): the XML declaration states the version and whether the
# document is standalone.
XML_DECLARATION = '<?xml version="1.0" encoding="UTF-8" standalone="no"?>'


def document(root: Element, header_comments: list[str], doctype: str | None = None) -> str:
    """The XML text. `doctype` is the complete DOCTYPE declaration, written before the comments."""
    lines = [XML_DECLARATION]
    if doctype:
        lines.append(doctype)
    for text in header_comments:
        lines.extend(Comment(text).render(0))
    lines.extend(root.render(0))
    return "\n".join(lines) + "\n"
