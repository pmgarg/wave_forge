#!/usr/bin/env python3
"""Fill the illustrated guide from the captures and write the Markdown, the HTML and the PDF.

    python3 scripts/guide/build_guide.py WORK_DIR OUT_DIR

Reads scripts/guide/user-guide-illustrated.template.md, WORK_DIR/captures/ (scripts/guide/capture.py),
WORK_DIR/img/ and WORK_DIR/shots.json (scripts/guide/shots.py). Writes:
  docs/guide/user-guide-illustrated.md      the guide, with the real output pasted in
  docs/guide/images/*.png                   Studio screenshots, terminal pictures and diagrams
  OUT_DIR/WaveForge-User-Guide.html         the guide as one HTML page, images in OUT_DIR/images/
  OUT_DIR/WaveForge-User-Guide.pdf          A4, cover, contents with page numbers, numbered sections

Placeholders of the template:
  {{run ID opts}}   a code block with "$ command" and its output     opts: head=N tail=N cut=N skip=REGEX
  {{out ID opts}}   the output only
  {{cmds ID ...}}   the commands only
  {{term ID opts | caption}}   the output as a terminal picture (images/term-ID.png)
  {{exit ID}}       the exit code;   {{text KEY}}  a value from the captures or the Studio run
  {{generated_at}}  the time of the build
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import markdown

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "user-guide-illustrated.template.md"
GUIDE_DIR = REPO / "docs" / "guide"
IMAGES = GUIDE_DIR / "images"
DIAGRAMS = REPO / "baseline" / "WaveForge-v0.2" / "diagrams"
DIAGRAM_NAMES = ["01-system-overview", "02-architecture-blocks", "03-deployment-domains", "04-runtime-blocks",
                 "05-generated-structure", "06-sca-mapping", "07-agent-security"]
AUTHOR = "Prateek Mohan Garg"
FOOTER_TEXT = f"WaveForge User Guide — {AUTHOR}"
# {{text KEY}} values read from the captures: the number of the last step of a numbered demo, or the last
# number a pattern finds in a capture.
STEP_COUNTS = {"sca_demo_steps": "sca_demo", "split_demo_steps": "split_demo"}
LAST_NUMBERS = {"pmr_probe_violations": ("pmr_probe", r"heap violations (\d+)")}
PLACEHOLDER = re.compile(r"\{\{(\w+)(?:\s+([^}]*))?\}\}")


class Guide:
    def __init__(self, work: Path) -> None:
        self.work = work
        self.caps = work / "captures"
        self.index = json.loads((self.caps / "index.json").read_text())
        shots = work / "shots.json"
        self.shots = json.loads(shots.read_text()) if shots.exists() else {"texts": {}}
        self.terms: list[tuple[str, str, str]] = []      # (id, text, title)
        self.used: set[str] = set()
        self.generated_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    # ------------------------------------------------------------------ captures
    def output(self, cid: str, opts: dict) -> str:
        if cid not in self.index:
            raise SystemExit(f"build_guide: the template uses capture '{cid}', which was not run")
        self.used.add(cid)
        lines = (self.caps / f"{cid}.txt").read_text().rstrip("\n").split("\n")
        if "skip" in opts:
            lines = [ln for ln in lines if not re.search(opts["skip"], ln)]
        head, tail = int(opts.get("head", 0)), int(opts.get("tail", 0))
        if (head or tail) and len(lines) > head + tail + 1:
            lines = lines[:head] + ["…"] + (lines[-tail:] if tail else [])
        cut = int(opts.get("cut", 0))
        if cut:
            lines = [ln if len(ln) <= cut else ln[: cut - 1] + "…" for ln in lines]
        return "\n".join(lines)

    def command(self, cid: str) -> str:
        return "\n".join(("$ " if i == 0 else "") + ln for i, ln in enumerate(self.index[cid]["cmd"].split("\n")))

    def text(self, key: str) -> str:
        if key == "version":
            return (self.caps / "version.txt").read_text().strip()
        if key in STEP_COUNTS:
            cid = STEP_COUNTS[key]
            self.used.add(cid)
            steps = re.findall(r"^\[\s*(\d+)\]", (self.caps / f"{cid}.txt").read_text(), re.M)
            if not steps:
                raise SystemExit(f"build_guide: no numbered step in capture '{cid}' for {{{{text {key}}}}}")
            return str(max(int(s) for s in steps))
        if key in LAST_NUMBERS:
            cid, pattern = LAST_NUMBERS[key]
            self.used.add(cid)
            found = re.findall(pattern, (self.caps / f"{cid}.txt").read_text())
            if not found:
                raise SystemExit(f"build_guide: '{pattern}' not found in capture '{cid}' for {{{{text {key}}}}}")
            return found[-1]
        if key == "command_count":
            return str(len(self.index))
        if key == "image_count":
            return "{{image_count}}"           # filled once the images exist
        value = self.shots.get("texts", {}).get(key)
        if value is None:
            raise SystemExit(f"build_guide: no value for {{{{text {key}}}}} (did the Studio screenshots run?)")
        lines = [ln.strip() for ln in value.split("\n") if ln.strip()]
        if key == "board_run_title":
            return lines[0]
        return ", ".join(lines)

    @staticmethod
    def parse_opts(arg: str) -> tuple[list[str], dict, str]:
        caption = ""
        if "|" in arg:
            arg, caption = arg.split("|", 1)
        words, opts = [], {}
        for token in arg.split():
            if "=" in token:
                k, v = token.split("=", 1)
                opts[k] = v
            else:
                words.append(token)
        return words, opts, caption.strip()

    def fill(self, template: str) -> str:
        def repl(m: re.Match) -> str:
            kind, arg = m.group(1), m.group(2) or ""
            words, opts, caption = self.parse_opts(arg)
            if kind == "run":
                shown = self.output(words[0], opts)
                return f"```\n{self.command(words[0])}\n{shown}\n```" if shown.strip() else f"```\n{self.command(words[0])}\n```"
            if kind == "out":
                return f"```\n{self.output(words[0], opts)}\n```"
            if kind == "cmds":
                for w in words:
                    self.output(w, {})
                return "```\n" + "\n".join(self.command(w) for w in words) + "\n```"
            if kind == "term":
                cid = words[0]
                self.terms.append((cid, self.output(cid, opts), self.index[cid]["cmd"]))
                return f"![{caption}](images/term-{cid}.png)\n\n*Figure: {caption}.*"
            if kind == "exit":
                self.used.add(words[0])
                return str(self.index[words[0]]["exit"])
            if kind == "text":
                return self.text(words[0])
            if kind == "generated_at":
                return self.generated_at
            return m.group(0)
        return PLACEHOLDER.sub(repl, template)


# ---------------------------------------------------------------------- pictures
TERM_CSS = """
body { margin: 0; background: #fff; }
.term { width: 1060px; margin: 8px; border-radius: 10px; overflow: hidden; background: #0f1720;
        box-shadow: 0 2px 8px rgba(0,0,0,.25); font: 13px/1.45 "DejaVu Sans Mono", "Liberation Mono", monospace; }
.bar { background: #232c38; padding: 8px 12px; display: flex; align-items: center; gap: 7px; }
.dot { width: 11px; height: 11px; border-radius: 50%; display: inline-block; }
.title { color: #9fb0c2; margin-left: 10px; font-size: 12px; }
pre { margin: 0; padding: 12px 16px 14px; color: #d7e0ea; white-space: pre-wrap; word-break: break-all; font: inherit; }
.p { color: #7ee787; } .ok { color: #7ee787; font-weight: bold; } .bad { color: #ff7b72; font-weight: bold; }
.dim { color: #8b98a8; }
"""


def term_html(text: str, cmd: str) -> str:
    def line(ln: str) -> str:
        e = html.escape(ln)
        if re.search(r"RESULT: PASS|RESULT ok|SCA_DEMO_RESULT|\bpassed\b", ln):
            return f'<span class="ok">{e}</span>' if ln.startswith(("RESULT", "SCA_DEMO_RESULT")) else \
                re.sub(r"\b(passed|OK|ok)\b", r'<span class="ok">\1</span>', e)
        if re.search(r"\bFAILED\b|\bERROR\b", ln):
            return f'<span class="bad">{e}</span>'
        return re.sub(r"(\s)(OK|ok)(\s|$)", r'\1<span class="ok">\2</span>\3', e)
    shown = cmd.split("\n")[0].rstrip(" \\")
    body = "\n".join(line(ln) for ln in text.split("\n"))
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><style>{TERM_CSS}</style></head><body>"
            f"<div class='term'><div class='bar'><span class='dot' style='background:#ff5f57'></span>"
            f"<span class='dot' style='background:#febc2e'></span><span class='dot' style='background:#28c840'></span>"
            f"<span class='title'>~/wave_forge</span></div><pre><span class='p'>$ </span>{html.escape(shown)}\n{body}</pre>"
            f"</div></body></html>")


def optimise(src: Path, dst: Path) -> None:
    """Copy a PNG, stripped and recompressed; quantised to 256 colours when that keeps it small and clean."""
    if shutil.which("convert") is None:
        shutil.copyfile(src, dst)
        return
    subprocess.run(["convert", str(src), "-strip", "-define", "png:compression-level=9", "-colors", "256",
                    "-dither", "None", f"PNG8:{dst}"], check=True)
    if dst.stat().st_size > src.stat().st_size:
        shutil.copyfile(src, dst)


def render(jobs: dict, scratch: Path) -> None:
    path = scratch / "render-jobs.json"
    path.write_text(json.dumps(jobs))
    subprocess.run(["node", str(HERE / "render.cjs"), str(path)], check=True, cwd=REPO)


# ---------------------------------------------------------------------- HTML and PDF
PAGE_CSS = """
@page { size: A4; }
html { font-family: "DejaVu Sans", "Liberation Sans", Arial, sans-serif; color: #1d2733; font-size: 10.2pt; }
body { margin: 0 auto; max-width: 980px; line-height: 1.5; }
@media screen { body { padding: 24px 32px; } }
h1, h2, h3 { color: #12355b; line-height: 1.25; }
h2 { font-size: 17pt; border-bottom: 2px solid #1f6feb; padding-bottom: 4px; margin-top: 28px; break-after: avoid; }
h3 { font-size: 12.5pt; margin-top: 20px; break-after: avoid; }
@media print { h2 { break-before: page; margin-top: 0; } h2.keep, h2#0-waveforge-at-a-glance { break-before: auto; margin-top: 20px; } }
p, li { orphans: 3; widows: 3; }
code { font-family: "DejaVu Sans Mono", "Liberation Mono", monospace; font-size: 8.8pt; background: #eef2f7;
       padding: 0 3px; border-radius: 3px; }
pre { background: #f6f8fa; border: 1px solid #d6dde6; border-left: 4px solid #1f6feb; border-radius: 4px;
      padding: 8px 10px; white-space: pre-wrap; word-break: break-word; font-size: 7.9pt; line-height: 1.38; }
pre code { background: none; padding: 0; font-size: inherit; }
pre.keep { break-inside: avoid; }
p:has(+ table), p:has(+ pre.keep) { break-after: avoid; }
table { border-collapse: collapse; width: 100%; font-size: 9pt; margin: 10px 0; break-inside: avoid; }
th, td { border: 1px solid #cfd8e3; padding: 4px 7px; text-align: left; vertical-align: top; }
th { background: #e8f0fb; }
img { max-width: 100%; height: auto; display: block; margin: 10px auto 4px; border: 1px solid #cfd8e3;
      border-radius: 4px; break-inside: avoid; }
img[src*="term-"], img[src*="diagram-"] { border: none; }
p.figure { text-align: center; font-size: 8.8pt; color: #4a5a6c; margin-top: 2px; font-style: italic; }
p:has(> img) { break-inside: avoid; }
hr { border: none; border-top: 1px solid #cfd8e3; margin: 24px 0; }
a { color: #1559c7; text-decoration: none; }
.cover { height: 247mm; display: flex; flex-direction: column; justify-content: center; text-align: center;
         break-after: page; }
.cover .product { font-size: 44pt; font-weight: 800; color: #12355b; letter-spacing: 1px; }
.cover .title { font-size: 26pt; color: #1f6feb; margin-top: 6px; }
.cover .author { font-size: 14pt; margin-top: 28px; }
.cover .meta { font-size: 10pt; color: #5b6b7d; margin-top: 10px; }
.cover img { width: 86%; margin: 34px auto 0; border: none; }
.toc { break-after: page; }
.toc h2 { break-before: auto; }
.toc ol { list-style: none; padding-left: 0; margin: 0; }
.toc li { display: flex; align-items: baseline; margin: 2px 0; }
.toc li.l3 { padding-left: 22px; font-size: 9.4pt; }
.toc li.l2 { font-weight: 600; margin-top: 6px; }
.toc .fill { flex: 1; border-bottom: 1px dotted #9aa8b8; margin: 0 6px; transform: translateY(-3px); }
.toc .pg { min-width: 22px; text-align: right; }
"""


KEEP_LINES = 32


def body_html(md_text: str) -> tuple[str, list[tuple[int, str, str]]]:
    md_text = re.sub(r"\A---\n.*?\n---\n", "", md_text, flags=re.S)
    conv = markdown.Markdown(extensions=["tables", "fenced_code", "toc", "attr_list", "sane_lists"])
    body = conv.convert(md_text)
    # Figures: an image paragraph followed by its caption, and links to the Markdown guide made absolute.
    body = re.sub(r"<p><em>Figure: (.*?)</em></p>", r'<p class="figure">\1</p>', body)
    body = re.sub(r'<p>(<img alt="([^"]*)" src="([^"]*)" />)</p>',
                  lambda m: f'<p>{m.group(1)}</p>' + (f'<p class="figure">{m.group(2)}</p>' if "term-" not in m.group(3) else ""),
                  body)
    # A code block of up to KEEP_LINES lines is not split across two pages; a longer one flows on.
    body = re.sub(r"<pre>(.*?)</pre>",
                  lambda m: (f'<pre class="keep">{m.group(1)}</pre>' if m.group(1).count("\n") <= KEEP_LINES
                             else m.group(0)), body, flags=re.S)
    # Links to other Markdown files of the repository have no target outside it: name the file instead.
    body = re.sub(r'<a href="\.\./([\w.-]+\.md)">(.*?)</a>', r'\2 (<code>docs/\1</code>)', body)
    body = re.sub(r'<h1[^>]*>.*?</h1>', "", body, count=1)
    heads = [(int(m.group(1)), m.group(2), re.sub(r"<[^>]+>", "", m.group(3)))
             for m in re.finditer(r'<h([23]) id="([^"]+)">(.*?)</h\1>', body)]
    return body, heads


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()[16:24]
    return int.from_bytes(data[:4], "big"), int.from_bytes(data[4:], "big")


def size_images(body: str, images: Path) -> str:
    """Give each picture its natural size (it was taken at 2x, diagrams at 1.4x), no wider than the text and
    no taller than about 150 mm on the page, so narrow panel crops are not blown up."""
    def repl(m: re.Match) -> str:
        src = m.group(2)
        path = images / Path(src).name
        if not path.exists():
            return m.group(0)
        w, h = png_size(path)
        scale = 1.4 if "diagram-" in src else 2.0
        width = min(w / scale, 680.0, 560.0 * w / h)
        return f'<img alt="{m.group(1)}" src="{src}" style="width:{width:.0f}px"'
    return re.sub(r'<img alt="([^"]*)" src="([^"]*)"', repl, body)


def page_html(body: str, heads, pages: dict[str, int] | None, version: str, built: str, cover_img: str) -> str:
    toc = []
    for level, hid, text in heads:
        pg = str(pages.get(hid, "")) if pages else "00"
        toc.append(f'<li class="l{level}"><a href="#{hid}">{html.escape(text)}</a><span class="fill"></span>'
                   f'<span class="pg">{pg}</span></li>')
    cover = (f'<section class="cover"><div class="product">WaveForge</div><div class="title">User Guide</div>'
             f'<div class="author">Author: {AUTHOR}</div>'
             f'<div class="meta">{html.escape(version)} · built {html.escape(built)} · every command and picture captured live</div>'
             f'<img src="{cover_img}" alt="WaveForge system overview"></section>')
    return (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>WaveForge User Guide — {AUTHOR}</title>"
            f"<meta name='author' content='{AUTHOR}'><style>{PAGE_CSS}</style></head><body>{cover}"
            f"<nav class='toc'><h2 class='keep'>Contents</h2><ol>{''.join(toc)}</ol></nav>{body}</body></html>")


def find_pages(pdf: Path, heads) -> dict[str, int]:
    """Page of each heading in the PDF, searched in order after the table of contents."""
    out = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True, check=True).stdout
    pages = out.split("\f")
    found, start = {}, 0
    for idx, page in enumerate(pages):
        if "Contents" in page:
            start = idx + 1
            break
    for _level, hid, text in heads:
        key = re.sub(r"\s+", " ", text.strip())[:40]
        for idx in range(start, len(pages)):
            lines = [re.sub(r"\s+", " ", ln.strip()) for ln in pages[idx].split("\n")]
            if any(ln.startswith(key) and not re.search(r"\s\d+$", ln) for ln in lines):
                found[hid] = idx + 1
                start = idx
                break
    return found


def main() -> int:
    work, out_dir = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    scratch = work / "render"
    scratch.mkdir(exist_ok=True)
    guide = Guide(work)
    md_text = guide.fill(TEMPLATE.read_text())

    # Pictures: Studio screenshots, terminal pictures and the colour diagrams, all into docs/guide/images.
    if IMAGES.exists():
        shutil.rmtree(IMAGES)
    IMAGES.mkdir(parents=True)
    for png in sorted((work / "img").glob("studio-*.png")):
        optimise(png, IMAGES / png.name)
    jobs = {"images": []}
    for cid, text, cmd in guide.terms:
        page = scratch / f"term-{cid}.html"
        page.write_text(term_html(text, cmd))
        jobs["images"].append({"url": page.as_uri(), "out": str(scratch / f"term-{cid}.png"), "selector": ".term",
                               "width": 1100, "height": 600, "scale": 2})
    for name in DIAGRAM_NAMES:
        svg = DIAGRAMS / f"{name}.svg"
        vb = re.search(r'viewBox="0 0 (\d+) (\d+)"', svg.read_text())
        w, h = (int(vb.group(1)), int(vb.group(2))) if vb else (1400, 900)
        page = scratch / f"diagram-{name}.html"
        page.write_text(f"<!DOCTYPE html><html><body style='margin:0;background:#fff'>"
                        f"<img id='d' src='{svg.as_uri()}' style='display:block;width:{w}px;height:{h}px'></body></html>")
        jobs["images"].append({"url": page.as_uri(), "out": str(scratch / f"diagram-{name}.png"), "selector": "#d",
                               "width": w, "height": h, "scale": 1.4})
    render(jobs, scratch)
    for job in jobs["images"]:
        src = Path(job["out"])
        optimise(src, IMAGES / src.name)

    referenced = set(re.findall(r"\(images/([\w.-]+\.png)\)", md_text))
    missing = sorted(r for r in referenced if not (IMAGES / r).exists())
    if missing:
        raise SystemExit(f"build_guide: images referenced but not produced: {missing}")
    md_text = md_text.replace("{{image_count}}", str(len(referenced)))
    (GUIDE_DIR / "user-guide-illustrated.md").write_text(md_text)

    # HTML next to a copy of the images, then the PDF in two passes (the second has the page numbers).
    out_images = out_dir / "images"
    if out_images.exists():
        shutil.rmtree(out_images)
    shutil.copytree(IMAGES, out_images)
    body, heads = body_html(md_text)
    body = size_images(body, IMAGES)
    version = guide.text("version")
    html_path = out_dir / "WaveForge-User-Guide.html"
    pdf_path = out_dir / "WaveForge-User-Guide.pdf"
    cover = "images/diagram-01-system-overview.png"
    header = ("<div style='font-size:7.5px;width:100%;padding:0 16mm;color:#7a8796;"
              "font-family:DejaVu Sans,Arial,sans-serif;text-align:right'>WaveForge · User Guide</div>")
    footer = ("<div style='font-size:8px;width:100%;padding:0 16mm;color:#5b6b7d;font-family:DejaVu Sans,Arial,sans-serif;"
              f"display:flex;justify-content:space-between'><span>{FOOTER_TEXT}</span>"
              "<span>Page <span class='pageNumber'></span> of <span class='totalPages'></span></span></div>")
    pages = None
    for _pass in range(2):
        html_path.write_text(page_html(body, heads, pages, version, guide.generated_at, cover))
        render({"pdf": {"url": html_path.as_uri(), "out": str(pdf_path), "header": header, "footer": footer}}, scratch)
        pages = find_pages(pdf_path, heads)
    lost = [h[2] for h in heads if h[1] not in pages]
    if lost:
        print(f"build_guide: no page number found for: {lost}", file=sys.stderr)
    html_path.write_text(page_html(body, heads, pages, version, guide.generated_at, cover))

    unused = sorted(set(guide.index) - guide.used)
    count = len(subprocess.run(["pdftotext", str(pdf_path), "-"], capture_output=True, text=True).stdout.split("\f")) - 1
    size = sum(p.stat().st_size for p in IMAGES.glob("*.png"))
    print(f"build_guide: {GUIDE_DIR / 'user-guide-illustrated.md'}")
    print(f"build_guide: {html_path}")
    print(f"build_guide: {pdf_path} ({count} pages)")
    print(f"build_guide: {len(referenced)} images, {size / 1e6:.1f} MB in {IMAGES}")
    if unused:
        print(f"build_guide: captured but not shown in the guide: {', '.join(unused)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
