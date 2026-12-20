"""Self-contained HTML report (works offline, also used by the desktop app's views)."""
from __future__ import annotations

import html
import json
from pathlib import Path

from ..model import ProjectModel
from .data import build_payload

ASSETS = Path(__file__).resolve().parent / "assets"


def render_html(model: ProjectModel, include_sources: bool = True) -> str:
    payload = build_payload(model, include_sources=include_sources)
    data = json.dumps(payload, default=str, separators=(",", ":")).replace("</", "<\\/")
    css = (ASSETS / "report.css").read_text(encoding="utf-8")
    js = (ASSETS / "report.js").read_text(encoding="utf-8")
    title = html.escape(f"ProAnaly report - {payload['meta']['name']}")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>{css}</style>
</head>
<body>
<header class="top"><div class="logo">Pro<span>Analy</span></div><div class="meta" id="hdr-meta"></div><div class="spacer"></div></header>
<nav class="tabs" aria-label="Report sections"></nav>
<main>
<section class="page" id="page-overview"></section>
<section class="page" id="page-findings"></section>
<section class="page" id="page-memory"></section>
<section class="page" id="page-relations"></section>
<section class="page" id="page-symbols"></section>
<section class="page" id="page-system"></section>
<section class="page" id="page-compliance"></section>
<section class="page" id="page-architecture"></section>
<section class="page" id="page-quality"></section>
<section class="page" id="page-impact"></section>
<section class="page" id="page-timeline"></section>
<section class="page" id="page-code"></section>
<section class="page" id="page-recommendations"></section>
</main>
<script type="application/json" id="proanaly-data">{data}</script>
<script>{js}</script>
</body>
</html>
"""


def save_html(model: ProjectModel, path: str | Path, include_sources: bool = True) -> Path:
    path = Path(path)
    path.write_text(render_html(model, include_sources), encoding="utf-8")
    return path
