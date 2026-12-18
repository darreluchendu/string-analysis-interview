"""Render the markdown docs to self-contained HTML pages.

Usage (from the repo root):
    uv run --with markdown --with pymdown-extensions --with pygments \
        python docs/build_html.py

Reads DECISIONS.md and docs/walkthrough.md, writes docs/decisions.html and
docs/walkthrough.html. Output is fully self-contained (inline CSS, syntax
highlighting baked in, no external requests) so pages can be opened from a
USB stick or emailed.
"""

from __future__ import annotations

from pathlib import Path

import markdown
from pygments.formatters import HtmlFormatter
from pygments.styles import get_style_by_name

DOCS = Path(__file__).resolve().parent
REPO = DOCS.parent

PAGES = [
    (REPO / "DECISIONS.md", DOCS / "decisions.html", "Decision Log"),
    (DOCS / "walkthrough.md", DOCS / "walkthrough.html", "Code Walkthrough"),
]

BASE_CSS = """
:root {
  --bg: #ffffff; --fg: #1f2328; --muted: #59636e; --border: #d1d9e0;
  --surface: #f6f8fa; --accent: #0969da; --code-bg: #f6f8fa;
}
* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0; background: var(--bg); color: var(--fg);
  font: 16px/1.65 -apple-system, "Segoe UI", system-ui, Roboto, sans-serif;
}
.topbar {
  position: sticky; top: 0; z-index: 10; display: flex; gap: 1rem; align-items: baseline;
  padding: 0.7rem 1.2rem; background: var(--surface); border-bottom: 1px solid var(--border);
  font-size: 0.95rem;
}
.topbar .brand { font-weight: 700; }
.topbar a { color: var(--accent); text-decoration: none; }
.topbar a:hover { text-decoration: underline; }
.topbar a[aria-current="page"] { font-weight: 700; color: var(--fg); }
main { max-width: 60rem; margin: 0 auto; padding: 2rem 1.2rem 4rem; }
h1, h2, h3, h4 { line-height: 1.25; margin: 2rem 0 0.75rem; font-weight: 650; }
h1 { font-size: 2rem; margin-top: 0.5rem; }
h2 { font-size: 1.45rem; border-bottom: 1px solid var(--border); padding-bottom: 0.3rem; }
h3 { font-size: 1.15rem; }
a { color: var(--accent); }
p, li { max-width: 100%; }
hr { border: 0; border-top: 1px solid var(--border); margin: 2.5rem 0; }
code {
  font-family: ui-monospace, "Cascadia Code", Consolas, monospace; font-size: 0.875em;
  background: var(--code-bg); border: 1px solid var(--border); border-radius: 4px;
  padding: 0.1em 0.3em;
}
pre { background: #0d1117; border: 1px solid #30363d; color: #e6edf3; border-radius: 8px;
      padding: 0.9rem 1rem; overflow-x: auto; line-height: 1.5; }
pre code { background: transparent; border: 0; padding: 0; font-size: 0.85rem; }
.highlight pre { margin: 0; }
table { border-collapse: collapse; width: 100%; margin: 1rem 0; font-size: 0.95rem; }
th, td { border: 1px solid var(--border); padding: 0.45rem 0.7rem; text-align: left;
         vertical-align: top; }
th { background: var(--surface); }
tr:nth-child(even) td { background: color-mix(in srgb, var(--surface) 55%, transparent); }
blockquote {
  margin: 1rem 0; padding: 0.2rem 1rem; color: var(--muted);
  border-left: 4px solid var(--border);
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117; --fg: #e6edf3; --muted: #9198a1; --border: #3d444d;
    --surface: #151b23; --accent: #75b8ff; --code-bg: #151b23;
  }
}
"""


def _pygments_css() -> str:
    style = get_style_by_name("github-dark")
    return HtmlFormatter(style=style, noclasses=False).get_style_defs(".highlight")


def _convert(text: str) -> str:
    return markdown.markdown(
        text,
        extensions=[
            "tables",
            "fenced_code",
            "codehilite",
            "toc",
            "attr_list",
            "sane_lists",
        ],
        extension_configs={
            "codehilite": {"css_class": "highlight", "guess_lang": False},
            "toc": {"permalink": False},
        },
    )


def render_page(title: str, body_html: str, current: str) -> str:
    nav = []
    for _src, _dst, page_title in PAGES:
        href = Path(_dst).name
        aria = ' aria-current="page"' if page_title == current else ""
        nav.append(f'<a href="{href}"{aria}>{page_title}</a>')
    nav_html = " · ".join(nav)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} — String Analysis API</title>
<style>{BASE_CSS}{_pygments_css()}</style>
</head>
<body>
<nav class="topbar"><span class="brand">String Analysis API</span>{nav_html}</nav>
<main>
{body_html}
</main>
</body>
</html>
"""


def main() -> None:
    for src, dst, page_title in PAGES:
        text = src.read_text(encoding="utf-8")
        body = _convert(text)
        dst.write_text(render_page(page_title, body, page_title), encoding="utf-8")
        print(f"wrote {dst.relative_to(REPO)} ({len(body) // 1024} KiB body)")


if __name__ == "__main__":
    main()
