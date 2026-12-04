"""Builds docs/codelab/index.html from docs/codelab.md.

Self-contained page (no external scripts), so it renders from a file, GitHub Pages or Vercel.
Run from the repo root:  .venv/bin/python docs/codelab/build_codelab.py
"""
import html, re
from pathlib import Path
import markdown

HERE = Path(__file__).parent
src = (HERE.parent / "codelab.md").read_text()

# Front matter: "key: value" lines before the first "# " title
head, body = src.split("\n# ", 1)
meta = dict(line.split(": ", 1) for line in head.strip().splitlines() if ": " in line)
title, body = body.split("\n", 1)

steps = []
for chunk in re.split(r"\n## ", "\n" + body)[1:]:
    name, rest = chunk.split("\n", 1)
    m = re.match(r"\s*Duration: (\d+):(\d+)\s*\n", rest)
    minutes = int(m.group(1)) if m else None
    if m: rest = rest[m.end():]
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    steps.append((slug, name, minutes, markdown.markdown(rest, extensions=["tables", "fenced_code"])))

total = sum(s[2] or 0 for s in steps)
nav = "\n".join(f'      <a href="#{s}">{i}. {html.escape(n)}</a>' for i, (s, n, _, _) in enumerate(steps, 1))
sections = "\n".join(
    f'''      <section id="{s}">
        <div class="step">Step {i}{f" · {d} min" if d else ""}</div>
        <h2>{html.escape(n)}</h2>
{b}
      </section>''' for i, (s, n, d, b) in enumerate(steps, 1))
pills = "".join(f'<span class="pill">{html.escape(c.strip())}</span>' for c in meta.get("categories", "").split(","))

page = f'''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)} · Codelab</title>
  <meta name="description" content="{html.escape(meta.get("summary", ""))}">
  <style>
    :root {{ --ink:#14213d; --muted:#5c677d; --paper:#f7f5ef; --panel:#fffdf8; --accent:#1d4e89;
            --accent-2:#2a9d8f; --line:#ddd8cb; --code:#101820; --code-ink:#eef6ef; }}
    * {{ box-sizing: border-box; }}
    html {{ scroll-behavior: smooth; }}
    body {{ margin:0; color:var(--ink); background:var(--paper);
           font:17px/1.65 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }}
    header {{ padding:9vh 8vw 6vh; border-bottom:1px solid var(--line); }}
    .eyebrow, .step, nav strong, .pill {{ font:700 .78rem/1.2 ui-monospace, SFMono-Regular, Menlo, monospace;
           letter-spacing:.1em; text-transform:uppercase; }}
    .eyebrow {{ color:var(--accent); }}
    h1 {{ max-width:18ch; margin:.4rem 0 1rem; font-size:clamp(2.4rem, 6vw, 4.6rem); line-height:1; letter-spacing:-.04em; }}
    .lede {{ max-width:48rem; color:var(--muted); font-size:1.2rem; }}
    .meta {{ display:flex; flex-wrap:wrap; gap:.5rem; margin-top:1.6rem; }}
    .pill {{ padding:.35rem .7rem; border:1px solid var(--line); border-radius:999px; background:#fff;
            text-transform:none; letter-spacing:0; font-weight:400; }}
    main {{ display:grid; grid-template-columns:minmax(12rem,17rem) minmax(0,54rem); gap:clamp(2rem,6vw,6rem);
           max-width:88rem; margin:auto; padding:4rem 6vw 8rem; }}
    nav {{ position:sticky; top:1.5rem; align-self:start; padding:1rem; border:1px solid var(--line);
          border-radius:1rem; background:var(--panel); }}
    nav strong {{ display:block; margin-bottom:.7rem; }}
    nav a {{ display:block; padding:.3rem .5rem; color:var(--muted); border-radius:.4rem; text-decoration:none; font-size:.95rem; }}
    nav a:hover {{ color:var(--ink); background:#eee9dc; }}
    article section {{ padding:0 0 3rem; margin-bottom:3rem; border-bottom:1px solid var(--line); }}
    .step {{ color:var(--accent-2); }}
    h2 {{ margin:.3rem 0 1rem; font-size:clamp(1.7rem,3.5vw,2.5rem); line-height:1.1; letter-spacing:-.03em; }}
    p, li {{ max-width:70ch; }}
    a {{ color:var(--accent); }}
    code {{ font:.9em ui-monospace, SFMono-Regular, Menlo, monospace; background:#ece8dd; padding:.1em .35em; border-radius:.3em; }}
    pre {{ overflow-x:auto; padding:1rem 1.2rem; border-radius:.8rem; color:var(--code-ink); background:var(--code); }}
    pre code {{ background:none; padding:0; color:inherit; }}
    table {{ width:100%; border-collapse:collapse; margin:1.2rem 0; font-size:.93rem; background:var(--panel); }}
    th, td {{ text-align:left; vertical-align:top; padding:.55rem .7rem; border-bottom:1px solid var(--line); }}
    th {{ background:#eee9dc; }}
    footer {{ padding:2rem 8vw 4rem; color:var(--muted); font-size:.9rem; }}
    @media (max-width: 860px) {{ main {{ grid-template-columns:1fr; }} nav {{ position:static; }} }}
  </style>
</head>
<body>
  <header>
    <div class="eyebrow">Codelab · {total} minutes</div>
    <h1>{html.escape(title)}</h1>
    <p class="lede">{html.escape(meta.get("summary", ""))}</p>
    <p class="lede">{html.escape(meta.get("authors", ""))}</p>
    <div class="meta">{pills}</div>
  </header>
  <main>
    <nav aria-label="Codelab steps">
      <strong>Steps</strong>
{nav}
    </nav>
    <article>
{sections}
    </article>
  </main>
  <footer>LoanSight · DAMG 7245 Fall 2026 · <a href="{html.escape(meta.get("feedback link", "#"))}">Feedback</a></footer>
</body>
</html>
'''
(HERE / "index.html").write_text(page)
print(f"wrote {HERE / 'index.html'}: {len(steps)} steps, {total} min")
