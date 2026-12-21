"""Reviewed deviations: findings marked as accepted, kept in <project>/.proanaly-suppress.json."""
from __future__ import annotations

import json
from pathlib import Path

FILE_NAME = ".proanaly-suppress.json"


def load(root: str | Path) -> dict[str, str]:
    p = Path(root) / FILE_NAME
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return {k: str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def save(root: str | Path, entries: dict[str, str]) -> Path:
    p = Path(root) / FILE_NAME
    p.write_text(json.dumps(entries, indent=2, sort_keys=True), encoding="utf-8")
    return p
