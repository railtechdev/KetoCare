"""Build the user manuals (`docs/manuals/*.md`) into PDF files.

Usage: `make manuals` (or `uv run python infra/scripts/build_manuals.py [OUT_DIR]`).
The default output directory is `dist/manuals`, which git ignores.

Each manual starts with a small front matter block:

    ---
    title: "Руководство пользователя. Врач и диетолог"
    code: "KC-РП-01"
    audience: "Врачи-неврологи и диетологи клиники"
    ---

The PDF gets a title page (title, code, audience, version, date), a table of
contents and a running footer "code · Стр. X из Y" on every page. WeasyPrint
needs pango and cairo — see `apps/worker/README.md`.
"""

from __future__ import annotations

import datetime as dt
import html
import re
import subprocess
import sys
from pathlib import Path

from markdown_it import MarkdownIt
from weasyprint import HTML

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "docs" / "manuals"
DEFAULT_OUT = ROOT / "dist" / "manuals"
#: The index page of the set is not a manual of its own.
SKIP = {"README.md"}

FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)

CSS = """
@page {
  size: A4;
  margin: 20mm 18mm 22mm 22mm;
  @bottom-left { content: string(code); font-size: 8.5pt; color: #555; }
  @bottom-right {
    content: "Стр. " counter(page) " из " counter(pages);
    font-size: 8.5pt; color: #555;
  }
  @top-right { content: string(title); font-size: 8.5pt; color: #555; }
}
@page :first { @top-right { content: none; } }
html { font-family: "PT Sans", "DejaVu Sans", "Liberation Sans", sans-serif;
       font-size: 10.5pt; line-height: 1.45; color: #111; }
.cover { page-break-after: always; padding-top: 70mm; }
.cover .product { font-size: 12pt; letter-spacing: .08em; color: #444; }
.cover h1 { font-size: 22pt; line-height: 1.2; margin: 6mm 0 10mm; string-set: title content(); }
.cover dl { display: grid; grid-template-columns: 40mm 1fr; row-gap: 2mm; font-size: 10.5pt; }
.cover dt { color: #555; }
.cover dd { margin: 0; }
.code-holder { string-set: code content(); display: block; height: 0; overflow: hidden; font-size: 0; }
.toc { page-break-after: always; }
.toc ul { list-style: none; padding-left: 0; }
.toc ul ul { padding-left: 6mm; }
.toc a { color: #111; text-decoration: none; }
.toc a::after { content: leader(".") target-counter(attr(href), page); }
h1 { display: none; }
.cover h1 { display: block; }
h2 { font-size: 15pt; margin-top: 9mm; page-break-after: avoid; }
h2:not(:first-of-type) { page-break-before: always; }
h3 { font-size: 12pt; margin-top: 6mm; page-break-after: avoid; }
h4 { font-size: 10.5pt; margin-top: 4mm; page-break-after: avoid; }
table { border-collapse: collapse; width: 100%; margin: 3mm 0; font-size: 9.5pt; }
th, td { border: 0.5pt solid #999; padding: 1.5mm 2mm; vertical-align: top; text-align: left; }
th { background: #eee; }
tr { page-break-inside: avoid; }
code { font-family: "DejaVu Sans Mono", monospace; font-size: 9pt; }
pre { background: #f5f5f5; border: 0.5pt solid #ccc; padding: 2mm 3mm; margin: 3mm 0;
      white-space: pre-wrap; overflow-wrap: anywhere; page-break-inside: avoid; }
pre code { font-size: 8.5pt; }
li > ul, li > ol { margin-top: 1mm; }
img { max-width: 100%; border: 0.5pt solid #bbb; }
figure { margin: 4mm 0 5mm; text-align: center; page-break-inside: avoid; }
figure img { max-height: 115mm; }
figcaption { font-size: 9pt; color: #333; margin-top: 1.5mm; }
figure.row .shot { display: inline-block; width: 31%; margin: 0 1%; vertical-align: top; }
figure.row .shot img { width: 100%; max-height: none; }
figure.row .shot span { display: block; font-size: 8.5pt; color: #555; margin-top: 1mm; }
a { color: #0b4f8a; }
blockquote { margin: 4mm 0; padding: 2mm 4mm; border-left: 3pt solid #b45309;
             background: #fff7ed; page-break-inside: avoid; }
blockquote p { margin: 1mm 0; }
"""


#: The family memo: compact, sections run on.
MEMO_CSS = """
@page :first { @top-right { content: none; } }
.memo-head { border-bottom: 1pt solid #999; margin-bottom: 4mm; }
.memo-head .product { font-size: 9pt; letter-spacing: .08em; color: #444; }
.memo-head h1 { display: block; font-size: 18pt; margin: 2mm 0 3mm; string-set: title content(); }
h2:not(:first-of-type) { page-break-before: auto; }
h2 { font-size: 13pt; margin-top: 6mm; }
html { font-size: 10.5pt; }
"""


def version() -> str:
    """Short commit of the sources the PDF was built from."""

    try:
        return subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "—"


def split_front_matter(text: str) -> tuple[dict[str, str], str]:
    match = FRONT_MATTER.match(text)
    if match is None:
        raise ValueError("a manual must start with a front matter block")
    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip().strip('"')
    return meta, text[match.end() :]


#: A paragraph that holds nothing but images: a screenshot (or a row of them).
# One way to match: images separated by whitespace, nothing optional at both
# ends of a repeated group (CodeQL py/redos flagged the earlier form).
SCREENSHOTS = re.compile(r"<p>(<img [^>]*>(?:\s*<img [^>]*>)*)\s*</p>")
IMAGE = re.compile(r"<img [^>]*>")
ATTR = re.compile(r'(alt|title)="([^"]*)"')


def figures(content: str) -> str:
    """Turn screenshot paragraphs into numbered figures.

    Captions follow GOST 2.105: «Рисунок N — <alt text>». Several images in one
    paragraph (phone screens) stand in a row, each labelled with its alt text,
    and the row's caption comes from the first image's title.
    """

    number = 0

    def figure(match: re.Match[str]) -> str:
        nonlocal number
        number += 1
        images = IMAGE.findall(match.group(1))
        attrs = [dict(ATTR.findall(image)) for image in images]
        if len(images) == 1:
            return (
                f"<figure>{images[0]}"
                f"<figcaption>Рисунок {number} — {attrs[0].get('alt', '')}</figcaption></figure>"
            )
        cells = "".join(
            f'<span class="shot">{image.replace(f' title="{a.get("title", "")}"', "")}'
            f"<span>{a.get('alt', '')}</span></span>"
            for image, a in zip(images, attrs, strict=True)
        )
        caption = attrs[0].get("title", "")
        return (
            f'<figure class="row">{cells}'
            f"<figcaption>Рисунок {number}{' — ' + caption if caption else ''}</figcaption></figure>"
        )

    return SCREENSHOTS.sub(figure, content)


def convert(body: str) -> tuple[str, str]:
    """Markdown → (HTML, table of contents).

    CommonMark, the dialect GitHub shows these files in: a nested list needs no
    four-space indent and a fenced block may sit inside a list item. With the
    previous parser both silently collapsed into one paragraph — a command
    glued to the comment of the line above it.
    """

    md = MarkdownIt("commonmark").enable("table")
    tokens = md.parse(body)
    entries: list[tuple[int, str, str]] = []
    for index, token in enumerate(tokens):
        if token.type == "heading_open" and token.tag in ("h2", "h3"):
            anchor = f"sec-{len(entries) + 1}"
            token.attrSet("id", anchor)
            entries.append((int(token.tag[1]), anchor, tokens[index + 1].content))

    toc = ["<ul>"]
    nested = False
    for level, anchor, title in entries:
        link = f'<a href="#{anchor}">{html.escape(title)}</a>'
        if level == 2:
            if nested:
                toc.append("</ul>")
                nested = False
            if len(toc) > 1:
                toc.append("</li>")
            toc.append(f"<li>{link}")
        else:
            if not nested:
                toc.append("<ul>")
                nested = True
            toc.append(f"<li>{link}</li>")
    if nested:
        toc.append("</ul>")
    if len(toc) > 1:
        toc.append("</li>")
    toc.append("</ul>")
    return md.renderer.render(tokens, md.options, {}), "".join(toc)


def render(path: Path, out_dir: Path, built_from: str) -> Path:
    meta, body = split_front_matter(path.read_text(encoding="utf-8"))
    content, toc = convert(body)
    content = figures(content)
    # Links to sibling manuals point at their PDF files.
    content = re.sub(r'href="([\w-]+)\.md(#[^"]*)?"', r'href="\1.pdf\2"', content)
    title = html.escape(meta["title"])
    code = html.escape(meta["code"])
    memo = meta.get("layout") == "memo"
    details = f"""<dl>
    <dt>Обозначение</dt><dd>{code}</dd>
    <dt>Для кого</dt><dd>{html.escape(meta.get("audience", ""))}</dd>
    <dt>Версия</dt><dd>{built_from}</dd>
    <dt>Дата сборки</dt><dd>{dt.date.today():%d.%m.%Y}</dd>
  </dl>"""
    # A memo is handed out at the visit: no cover page, no contents, sections
    # follow each other without page breaks.
    head = (
        f'<header class="memo-head"><div class="product">KETOCARE</div>'
        f'<h1>{title}</h1><span class="code-holder">{code}</span></header>'
        if memo
        else f"""<section class="cover">
  <div class="product">KETOCARE</div>
  <h1>{title}</h1>
  <span class="code-holder">{code}</span>
  {details}
</section>
<nav class="toc"><h2>Содержание</h2>{toc}</nav>"""
    )
    page = f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>{title}</title>
<style>{CSS}{MEMO_CSS if memo else ""}</style></head><body>
{head}
{content}
</body></html>"""
    target = out_dir / f"{path.stem}.pdf"
    # The file itself is the base: relative `img/…` resolves next to it.
    HTML(string=page, base_url=str(path)).write_pdf(target)
    return target


def main() -> int:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    out_dir.mkdir(parents=True, exist_ok=True)
    built_from = version()
    for path in sorted(SOURCE.glob("*.md")):
        if path.name in SKIP:
            continue
        print(
            render(path, out_dir, built_from).relative_to(ROOT)
            if out_dir.is_relative_to(ROOT)
            else path.name
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
