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

import markdown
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
img { max-width: 100%; border: 0.5pt solid #bbb; }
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
html { font-size: 11pt; }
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


def render(path: Path, out_dir: Path, built_from: str) -> Path:
    meta, body = split_front_matter(path.read_text(encoding="utf-8"))
    md = markdown.Markdown(
        extensions=["tables", "toc", "sane_lists", "attr_list"],
        extension_configs={"toc": {"toc_depth": "2-3"}},
    )
    content = md.convert(body)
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
<nav class="toc"><h2>Содержание</h2>{md.toc}</nav>"""
    )
    page = f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>{title}</title>
<style>{CSS}{MEMO_CSS if memo else ""}</style></head><body>
{head}
{content}
</body></html>"""
    target = out_dir / f"{path.stem}.pdf"
    HTML(string=page, base_url=str(path.parent)).write_pdf(target)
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
