#!/usr/bin/env python3
"""Convert nutzerhandbuch.md to a printable HTML file (stdlib only).

Usage (from this directory or the repo root)::

    python docs/nutzerhandbuch/export_html.py

Open ``nutzerhandbuch.html`` in a browser and use Print → Save as PDF.
No extra packages required.
"""

from __future__ import annotations

import base64
import html
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MD_PATH = HERE / "nutzerhandbuch.md"
OUT_PATH = HERE / "nutzerhandbuch.html"
IMG_DIR = HERE / "images"

CSS = """
@page { margin: 18mm 16mm; }
body {
  font-family: system-ui, -apple-system, "Segoe UI", Helvetica, Arial, sans-serif;
  font-size: 11pt;
  line-height: 1.45;
  color: #1a1a1a;
  max-width: 900px;
  margin: 0 auto;
  padding: 1.5rem;
}
h1 { font-size: 1.7rem; border-bottom: 2px solid #8b1e1e; padding-bottom: 0.3rem; }
h2 { font-size: 1.25rem; margin-top: 1.6rem; color: #8b1e1e; page-break-after: avoid; }
h3 { font-size: 1.05rem; margin-top: 1.2rem; page-break-after: avoid; }
p { margin: 0.55em 0; orphans: 3; widows: 3; }
li { margin: 0.25em 0; orphans: 3; widows: 3; }
ul, ol { padding-left: 1.3rem; }
li { margin: 0.2rem 0; }
table {
  border-collapse: collapse;
  width: 100%;
  margin: 0.6rem 0 1rem;
  font-size: 0.95em;
  page-break-inside: avoid;
}
th, td {
  border: 1px solid #ccc;
  padding: 0.35rem 0.55rem;
  text-align: left;
  vertical-align: top;
}
th { background: #f3eaea; }
code, pre {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.88em;
}
code { background: #f5f0f0; padding: 0.1em 0.3em; border-radius: 3px; }
pre {
  background: #f7f7f7;
  border: 1px solid #e0e0e0;
  border-radius: 4px;
  padding: 0.7rem 0.9rem;
  overflow-x: auto;
  page-break-inside: avoid;
}
pre code { background: none; padding: 0; }
img {
  max-width: 100%;
  height: auto;
  border: 1px solid #ddd;
  border-radius: 4px;
  margin: 0.5rem 0 0.8rem;
  page-break-inside: avoid;
}
hr { border: none; border-top: 1px solid #ddd; margin: 1.4rem 0; }
.meta { color: #555; font-size: 0.95em; }
@media print {
  body { padding: 0; max-width: none; }
  a { color: inherit; text-decoration: none; }
}
"""


def _inline_code(text: str) -> str:
    return re.sub(
        r"`([^`]+)`",
        lambda m: f"<code>{html.escape(m.group(1))}</code>",
        text,
    )


def _bold(text: str) -> str:
    return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)


def _format_inline(text: str) -> str:
    return _bold(_inline_code(html.escape(text, quote=False)))


def _image_tag(alt: str, rel: str) -> str:
    path = (HERE / rel).resolve()
    if not path.is_file():
        return f"<p><em>[Bild fehlt: {html.escape(rel)}]</em></p>"
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return (
        f'<figure><img src="data:{mime};base64,{data}" '
        f'alt="{html.escape(alt)}"/>'
        f"<figcaption>{html.escape(alt)}</figcaption></figure>"
    )


def md_to_html(source: str) -> str:
    lines = source.splitlines()
    out: list[str] = []
    i = 0
    in_code = False
    code_lang = ""
    code_buf: list[str] = []
    table_buf: list[str] = []
    list_type: str | None = None

    def flush_list() -> None:
        nonlocal list_type
        if list_type:
            out.append(f"</{list_type}>")
            list_type = None

    def flush_table() -> None:
        nonlocal table_buf
        if not table_buf:
            return
        rows = [r for r in table_buf if not re.match(r"^\|[\s\-|]+\|$", r.strip())]
        out.append("<table>")
        for idx, row in enumerate(rows):
            cells = [c.strip() for c in row.strip().strip("|").split("|")]
            tag = "th" if idx == 0 else "td"
            out.append("<tr>" + "".join(f"<{tag}>{_format_inline(c)}</{tag}>" for c in cells) + "</tr>")
        out.append("</table>")
        table_buf = []

    while i < len(lines):
        line = lines[i]

        if line.startswith("```"):
            flush_list()
            flush_table()
            if not in_code:
                in_code = True
                code_lang = line[3:].strip()
                code_buf = []
            else:
                body = html.escape("\n".join(code_buf))
                cls = f' class="language-{html.escape(code_lang)}"' if code_lang else ""
                out.append(f"<pre><code{cls}>{body}</code></pre>")
                in_code = False
            i += 1
            continue

        if in_code:
            code_buf.append(line)
            i += 1
            continue

        if line.strip().startswith("|"):
            flush_list()
            table_buf.append(line)
            i += 1
            continue
        else:
            flush_table()

        if not line.strip():
            flush_list()
            i += 1
            continue

        if line.strip() == "---":
            flush_list()
            out.append("<hr/>")
            i += 1
            continue

        heading = re.match(r"^(#{1,3})\s+(.*)$", line)
        if heading:
            flush_list()
            level = len(heading.group(1))
            out.append(f"<h{level}>{_format_inline(heading.group(2))}</h{level}>")
            i += 1
            continue

        img = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)\s*$", line.strip())
        if img:
            flush_list()
            out.append(_image_tag(img.group(1), img.group(2)))
            i += 1
            continue

        check = re.match(r"^- \[[ xX]\]\s+(.*)$", line)
        if check:
            if list_type != "ul":
                flush_list()
                out.append("<ul>")
                list_type = "ul"
            out.append(f"<li>☐ {_format_inline(check.group(1))}</li>")
            i += 1
            continue

        ul = re.match(r"^[-*]\s+(.*)$", line)
        if ul:
            if list_type != "ul":
                flush_list()
                out.append("<ul>")
                list_type = "ul"
            out.append(f"<li>{_format_inline(ul.group(1))}</li>")
            i += 1
            continue

        ol = re.match(r"^(\d+)\.\s+(.*)$", line)
        if ol:
            if list_type != "ol":
                flush_list()
                out.append("<ol>")
                list_type = "ol"
            out.append(f"<li>{_format_inline(ol.group(2))}</li>")
            i += 1
            continue

        # Soft-wrapped prose: consecutive non-blank lines form one paragraph.
        flush_list()
        para = [line.strip()]
        while i + 1 < len(lines):
            nxt = lines[i + 1]
            if not nxt.strip():
                break
            if nxt.startswith("```") or nxt.strip().startswith("|"):
                break
            if re.match(r"^(#{1,3})\s+", nxt):
                break
            if re.match(r"^!\[", nxt.strip()):
                break
            if re.match(r"^- \[[ xX]\]\s+", nxt) or re.match(r"^[-*]\s+", nxt):
                break
            if re.match(r"^\d+\.\s+", nxt):
                break
            if nxt.strip() == "---":
                break
            para.append(nxt.strip())
            i += 1
        out.append(f"<p>{_format_inline(' '.join(para))}</p>")
        i += 1

    flush_list()
    flush_table()
    return "\n".join(out)


def main() -> int:
    if not MD_PATH.is_file():
        print(f"fehlt: {MD_PATH}", file=sys.stderr)
        return 1
    body = md_to_html(MD_PATH.read_text(encoding="utf-8"))
    doc = f"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>AMON — Nutzerhandbuch</title>
<style>{CSS}</style>
</head>
<body>
{body}
</body>
</html>
"""
    OUT_PATH.write_text(doc, encoding="utf-8")
    print(OUT_PATH)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
