"""Small SVG layout helper for the WaveForge design diagrams (standard library; Pillow optional).

Text is measured with Liberation Sans (metric-compatible with Arial and Helvetica) when Pillow and
the font are present, otherwise with a conservative estimate, so labels are wrapped to fit their
blocks. Every problem found while laying out (text taller than its block) is printed to stderr.
"""
from __future__ import annotations

import sys
from html import escape

FONT = "Helvetica, Arial, 'Liberation Sans', sans-serif"
MONO = "Menlo, Consolas, 'DejaVu Sans Mono', 'Liberation Mono', monospace"
INK = "#0F172A"
MUTED = "#475569"
LINE = "#334155"

# kind: (fill, stroke, pale group fill, legend label)
KINDS = {
    "linux": ("#DBEAFE", "#1D4ED8", "#F1F6FF", "Linux domain"),
    "rtos": ("#FFE0C2", "#C2410C", "#FFF5EB", "RTOS domain"),
    "fpga": ("#D5F5DF", "#15803D", "#F0FBF3", "FPGA domain"),
    "tool": ("#E9E0FF", "#6D28D9", "#F7F3FF", "Tool and compiler"),
    "gen": ("#E2E8F0", "#475569", "#F5F7FA", "Generated code"),
    "user": ("#FEF3B4", "#A16207", "#FFFBE6", "User-owned code"),
    "sca": ("#CCFBF1", "#0F766E", "#EFFDFA", "SCA"),
    "agent": ("#FCE1F0", "#BE185D", "#FFF3F9", "Agent layer (optional)"),
    "limit": ("#FFFFFF", "#DC2626", "#FFF8F8", "Limit or warning"),
    "plain": ("#FFFFFF", "#64748B", "#FAFBFC", "Neutral"),
}

try:  # exact metrics when available
    from PIL import ImageFont

    _REG = "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"
    _BOLD = "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"
    _cache: dict = {}

    def _font(size: float, bold: bool):
        key = (round(size), bold)
        if key not in _cache:
            _cache[key] = ImageFont.truetype(_BOLD if bold else _REG, round(size))
        return _cache[key]

    def measure(text: str, size: float, bold: bool = False, mono: bool = False) -> float:
        if mono:
            return len(text) * size * 0.61
        return _font(size, bold).getlength(text) * 1.02
except Exception:  # pragma: no cover - fallback without Pillow or the font
    def measure(text: str, size: float, bold: bool = False, mono: bool = False) -> float:
        if mono:
            return len(text) * size * 0.61
        return len(text) * size * (0.60 if bold else 0.56)


def wrap(text: str, width: float, size: float, bold: bool = False, mono: bool = False) -> list[str]:
    words = text.split(" ")
    lines: list[str] = []
    cur = ""
    for word in words:
        trial = word if not cur else cur + " " + word
        if measure(trial, size, bold, mono) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


class Dia:
    def __init__(self, name: str, w: int, h: int, title: str, subtitle: str = "") -> None:
        self.name, self.w, self.h = name, w, h
        self.title, self.subtitle = title, subtitle
        self.el: list[str] = []
        self.used: list[str] = []
        self.problems: list[str] = []
        self._markers: set[str] = set()
        self._text(30, 42, title, 26, bold=True)
        if subtitle:
            self._text(30, 68, subtitle, 15, fill=MUTED)

    # -- primitives ---------------------------------------------------------------------------
    def _use(self, kind: str) -> tuple[str, str, str, str]:
        if kind not in self.used and kind != "plain":
            self.used.append(kind)
        return KINDS[kind]

    def _text(self, x: float, y: float, s: str, size: float = 13, *, bold: bool = False, anchor: str = "start",
              fill: str = INK, mono: bool = False, italic: bool = False) -> None:
        attrs = f'x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" text-anchor="{anchor}"'
        if bold:
            attrs += ' font-weight="700"'
        if italic:
            attrs += ' font-style="italic"'
        if mono:
            attrs += f' font-family="{MONO}"'
            lead = len(s) - len(s.lstrip(" "))
            s = "\u00a0" * lead + s[lead:]
        self.el.append(f"<text {attrs}>{escape(s)}</text>")

    def text(self, x: float, y: float, s: str, size: float = 13, *, width: float | None = None, **kw) -> float:
        """Free text; wrapped when width is given. Returns the y of the next line."""
        lines = wrap(s, width, size, kw.get("bold", False), kw.get("mono", False)) if width else [s]
        for line in lines:
            self._text(x, y, line, size, **kw)
            y += size * 1.38
        return y

    def group(self, x: float, y: float, w: float, h: float, kind: str, label: str, note: str = "",
              note_right: bool = False) -> None:
        _, stroke, pale, _ = self._use(kind)
        self.el.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="14" fill="{pale}" '
                       f'stroke="{stroke}" stroke-width="1.5" stroke-dasharray="7 5"/>')
        self._text(x + 16, y + 25, label, 15, bold=True, fill=stroke)
        if note and note_right:
            self._text(x + w - 16, y + 25, note, 13, fill=MUTED, anchor="end")
        elif note:
            lw = measure(label, 15, True)
            self._text(x + 16 + lw + 12, y + 25, note, 13, fill=MUTED)

    def box(self, x: float, y: float, w: float, h: float, kind: str, title: str = "", body=(), *, size: float = 13,
            tsize: float = 15, align: str = "center", valign: str = "middle", mono: bool = False,
            dashed: bool = False, pad: float = 12, tag: str = "", tmono: bool = False) -> None:
        fill, stroke, _, _ = self._use(kind)
        dash = ' stroke-dasharray="6 4"' if dashed else ""
        sw = 2.2 if kind == "limit" else 1.6
        self.el.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{fill}" '
                       f'stroke="{stroke}" stroke-width="{sw}"{dash}/>')
        inner = w - 2 * pad
        rows: list[tuple[str, float, bool, bool, float]] = []   # text, size, bold, mono, indent
        if title:
            for line in wrap(title, inner, tsize, True, tmono):
                rows.append((line, tsize, True, tmono, 0))
        for item in ([body] if isinstance(body, str) else list(body)):
            bullet = item.startswith("- ")
            content = item[2:] if bullet else item
            indent = 13 if bullet else 0
            parts = wrap(content, inner - indent, size, False, mono)
            for i, line in enumerate(parts):
                rows.append((("• " if bullet and i == 0 else "") + line, size, False, mono,
                             0 if (bullet and i == 0) else indent))
        gap_after_title = 4 if title and len(rows) > 1 else 0
        total = sum(r[1] * 1.36 for r in rows) + gap_after_title
        if total > h - 8:
            self.problems.append(f"{self.name}: text needs {total:.0f}px in a {h}px block: {title or rows[0][0]!r}")
        cy = y + pad + 2 if valign == "top" else y + (h - total) / 2
        first_body = True
        for line, fs, bold, is_mono, indent in rows:
            cy += fs * 1.36
            if not bold and first_body:
                cy += gap_after_title
                first_body = False
            if align == "center":
                self._text(x + w / 2, cy - fs * 0.36, line, fs, bold=bold, anchor="middle", mono=is_mono)
            else:
                self._text(x + pad + indent, cy - fs * 0.36, line, fs, bold=bold, mono=is_mono)
        if tag:
            self.chip(x + w - 10, y - 10, tag, kind, anchor="end")

    def chip(self, x: float, y: float, label: str, kind: str = "plain", anchor: str = "start", size: float = 13,
             color: str = "") -> float:
        """Small pill label. Returns its width."""
        stroke = color or self._use(kind)[1]
        w = measure(label, size, True) + 20
        x0 = x - w if anchor == "end" else (x - w / 2 if anchor == "middle" else x)
        self.el.append(f'<rect x="{x0:.1f}" y="{y}" width="{w:.1f}" height="22" rx="11" fill="{stroke}"/>')
        self._text(x0 + w / 2, y + 15.5, label, size, bold=True, anchor="middle", fill="#FFFFFF")
        return w

    def arrow(self, pts, label: str = "", lpos=None, *, dashed: bool = False, color: str = LINE, both: bool = False,
              lsize: float = 13, width: float = 1.8, lbold: bool = False) -> None:
        d = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        mid = color.replace("#", "")
        self._markers.add(color)
        dash = ' stroke-dasharray="6 5"' if dashed else ""
        start = f' marker-start="url(#as{mid})"' if both else ""
        self.el.append(f'<polyline points="{d}" fill="none" stroke="{color}" stroke-width="{width}"{dash} '
                       f'stroke-linejoin="round" marker-end="url(#ae{mid})"{start}/>')
        if label:
            if lpos is None:
                (x1, y1), (x2, y2) = pts[len(pts) // 2 - 1], pts[len(pts) // 2]
                lpos = ((x1 + x2) / 2, (y1 + y2) / 2 - 8)
            self.label(lpos[0], lpos[1], label, lsize, bold=lbold)

    def label(self, x: float, y: float, s: str, size: float = 13, *, bold: bool = False, fill: str = INK) -> None:
        """Centred text on a white plate, for arrow labels. Use '|' for a line break."""
        lines = s.split("|")
        wmax = max(measure(line, size, bold) for line in lines) + 10
        lh = size * 1.3
        top = y - size - 1
        self.el.append(f'<rect x="{x - wmax / 2:.1f}" y="{top:.1f}" width="{wmax:.1f}" height="{lh * len(lines) + 4:.1f}" '
                       f'rx="4" fill="#FFFFFF" fill-opacity="0.94"/>')
        for i, line in enumerate(lines):
            self._text(x, y + i * lh, line, size, bold=bold, anchor="middle", fill=fill)

    def legend(self, y: float, kinds=None, x: float = 30) -> None:
        kinds = kinds or self.used
        self._text(x, y + 14, "Legend", 13, bold=True, fill=MUTED)
        cx = x + 62
        for kind in kinds:
            fill, stroke, _, name = KINDS[kind]
            sw = 2.2 if kind == "limit" else 1.5
            self.el.append(f'<rect x="{cx}" y="{y}" width="20" height="18" rx="4" fill="{fill}" stroke="{stroke}" '
                           f'stroke-width="{sw}"/>')
            self._text(cx + 27, y + 14, name, 13)
            cx += 27 + measure(name, 13) + 24
        if cx > self.w - 20:
            self.problems.append(f"{self.name}: legend is {cx:.0f}px wide")

    # -- output -------------------------------------------------------------------------------
    def svg(self) -> str:
        markers = []
        for color in sorted(self._markers):
            mid = color.replace("#", "")
            markers.append(
                f'<marker id="ae{mid}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" '
                f'orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{color}"/></marker>'
                f'<marker id="as{mid}" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="8" markerHeight="8" '
                f'orient="auto"><path d="M10,0 L0,5 L10,10 z" fill="{color}"/></marker>')
        head = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" width="{self.w}" '
                f'height="{self.h}" font-family="{FONT}" role="img" aria-labelledby="t d">'
                f'<title id="t">{escape(self.title)}</title><desc id="d">{escape(self.subtitle)}</desc>'
                f'<defs>{"".join(markers)}</defs>'
                f'<rect x="0" y="0" width="{self.w}" height="{self.h}" fill="#FFFFFF"/>')
        for problem in self.problems:
            print("LAYOUT:", problem, file=sys.stderr)
        return head + "\n" + "\n".join(self.el) + "\n</svg>\n"
