"""Build docs/architecture-summary.pdf, the "Architecture & Setup Summary" for the submission.

python eval/summary_pdf.py

It joins the architecture diagram, docs/ARCHITECTURE.md and the README's quickstart and results
into one PDF, rendered by Playwright's Chromium. No text is written here by hand except headings.
"""

from __future__ import annotations

import html
import re
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).parents[1]
OUT = ROOT / "docs" / "architecture-summary.pdf"


def section(markdown: str, heading: str) -> str:
    """The text under one '## heading' of a markdown file, up to the next '## '."""
    match = re.search(
        rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", markdown, re.DOTALL | re.MULTILINE
    )
    if not match:
        raise SystemExit(f"README has no '## {heading}' section")
    return f"## {heading}\n{match.group(1)}"


def inline(text: str) -> str:
    """Escape text, then render `code`, **bold** and [links](url)."""
    text = html.escape(html.unescape(text), quote=False)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", text)
    return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', text)


def to_html(markdown: str) -> str:
    """A small markdown renderer: headings, paragraphs, lists, code blocks, tables, images."""
    out: list[str] = []
    markdown = re.sub(r"<!--.*?-->", "", markdown, flags=re.DOTALL)
    lines = markdown.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            block = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                block.append(lines[i])
                i += 1
            if not line.startswith("```mermaid"):
                out.append(f"<pre>{html.escape(chr(10).join(block))}</pre>")
            i += 1
            continue
        if line.startswith(("<!--", "![")) or not line.strip():
            i += 1
            continue
        if heading := re.match(r"^(#{1,4}) (.*)", line):
            level = len(heading.group(1)) + 1
            out.append(f"<h{level}>{inline(heading.group(2))}</h{level}>")
            i += 1
            continue
        if line.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip("|").split("|")]
                if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            head, *body = rows
            out.append(
                "<table><tr>"
                + "".join(f"<th>{inline(c)}</th>" for c in head)
                + "</tr>"
                + "".join(
                    "<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in body
                )
                + "</table>"
            )
            continue
        if re.match(r"^(\s*)([-*]|\d+\.) ", line):
            tag = "ol" if re.match(r"^\s*\d+\.", line) else "ul"
            items: list[str] = []
            while i < len(lines) and lines[i].strip():
                if re.match(r"^\s*([-*]|\d+\.) ", lines[i]):
                    items.append(re.sub(r"^\s*([-*]|\d+\.) ", "", lines[i]))
                else:
                    items[-1] += " " + lines[i].strip()
                i += 1
            out.append(f"<{tag}>" + "".join(f"<li>{inline(x)}</li>" for x in items) + f"</{tag}>")
            continue
        para = []
        while (
            i < len(lines) and lines[i].strip() and not re.match(r"^(#|```|\||\s*[-*] )", lines[i])
        ):
            para.append(lines[i].strip())
            i += 1
        out.append(f"<p>{inline(' '.join(para))}</p>")
    return "\n".join(out)


def main() -> None:
    readme = (ROOT / "README.md").read_text("utf-8")
    architecture = (ROOT / "docs" / "ARCHITECTURE.md").read_text("utf-8")
    architecture = re.sub(r"^# .*\n", "", architecture, count=1)
    diagram = (ROOT / "docs" / "diagram.svg").read_text("utf-8")
    diagram = re.sub(r'width="\d+" height="\d+"', 'width="100%"', diagram, count=1)
    setup = "\n\n".join(
        section(readme, h)
        for h in ("Quickstart", "Security", "Cost controls", "Results", "Limitations")
    )
    body = f"""
<h1>Taint Recall: Architecture &amp; Setup Summary</h1>
<p class="sub">Undo only what a bad change actually touched.
Live app: <a href="https://taint-recall.onrender.com">taint-recall.onrender.com</a> ·
Code: <a href="https://github.com/Wisepool/taint-recall">github.com/Wisepool/taint-recall</a> ·
Video: <a href="https://youtu.be/ltqTIltaF_U">youtu.be/ltqTIltaF_U</a></p>
<div class="fig">{diagram}</div>
<h2>Architecture</h2>
{to_html(architecture)}
{to_html(setup)}
<p class="sub">Third-party credits: CREDITS.md in the repository. All data is fictional.</p>
"""
    page = f"""<!doctype html><html><head><meta charset="utf-8"><style>
body {{ font: 10.5pt/1.45 "Segoe UI", Helvetica, Arial, sans-serif; color: #191919; }}
h1 {{ font-size: 19pt; margin: 0 0 4pt; }}
h2 {{ font-size: 14pt; margin: 16pt 0 4pt; border-bottom: 1px solid #ddd; padding-bottom: 2pt; }}
h3 {{ font-size: 12pt; margin: 12pt 0 3pt; }} h4,h5 {{ font-size: 11pt; margin: 8pt 0 2pt; }}
p, li {{ margin: 3pt 0; }} ul, ol {{ margin: 3pt 0 3pt 16pt; padding: 0; }}
.sub {{ color: #555; }} a {{ color: #1a5fb4; text-decoration: none; }}
code {{ font: 9pt Consolas, monospace; background: #f3f3f1; padding: 0 2px; }}
pre {{ font: 8.5pt Consolas, monospace; background: #f3f3f1; padding: 6pt; white-space: pre-wrap; }}
table {{ border-collapse: collapse; font-size: 9pt; margin: 4pt 0; }}
th, td {{ border: 1px solid #ccc; padding: 2pt 5pt; text-align: left; }}
.fig {{ margin: 8pt 0; }} .fig svg {{ height: auto; }}
</style></head><body>{body}</body></html>"""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        tab = browser.new_page()
        tab.set_content(page)
        tab.pdf(
            path=str(OUT), format="A4", print_background=True,
            margin={"top": "14mm", "bottom": "14mm", "left": "14mm", "right": "14mm"},
        )  # fmt: skip
        browser.close()
    print(f"Wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
