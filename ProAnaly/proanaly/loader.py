"""Project intake: find source files, read compile_commands.json, clone Git repositories."""
from __future__ import annotations

import base64
import json
import os
import shlex
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

SOURCE_EXT = {".c"}
HEADER_EXT = {".h"}
SKIP_DIRS = {".git", ".svn", ".hg", "node_modules", ".venv", "venv", "__pycache__", ".idea", ".vscode",
             "build", "Build", "out", "dist", "cmake-build-debug", "cmake-build-release"}


@dataclass
class ProjectSources:
    root: Path
    sources: list[Path] = field(default_factory=list)
    headers: list[Path] = field(default_factory=list)
    include_dirs: list[Path] = field(default_factory=list)
    compile_args: dict[str, list[str]] = field(default_factory=dict)   # abs source path -> flags
    compile_db: Path | None = None

    def rel(self, path: str | Path) -> str | None:
        """Path relative to the project root, or None when the file is outside the project."""
        try:
            rp = os.path.relpath(os.path.realpath(path), os.path.realpath(self.root))
        except ValueError:          # different drive on Windows
            return None
        if rp.startswith(".."):
            return None
        return rp.replace("\\", "/")


def discover(root: str | Path, exclude: list[str] | None = None) -> ProjectSources:
    root = Path(root).resolve()
    proj = ProjectSources(root=root)
    exclude = set(exclude or [])
    inc_dirs: set[Path] = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and d not in exclude
                             and not d.startswith("."))
        for name in sorted(filenames):
            ext = os.path.splitext(name)[1]
            full = Path(dirpath) / name
            if ext in SOURCE_EXT:
                proj.sources.append(full)
            elif ext in HEADER_EXT:
                proj.headers.append(full)
                inc_dirs.add(Path(dirpath))
    proj.include_dirs = sorted(inc_dirs)
    db = _find_compile_db(root)
    if db:
        proj.compile_db = db
        proj.compile_args = read_compile_db(db)
    return proj


def _find_compile_db(root: Path) -> Path | None:
    for cand in (root / "compile_commands.json", root / "build" / "compile_commands.json"):
        if cand.is_file():
            return cand
    return None


def read_compile_db(path: Path) -> dict[str, list[str]]:
    """Return {absolute source path: [flags that matter for parsing]}."""
    out: dict[str, list[str]] = {}
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    for e in entries:
        directory = Path(e.get("directory", "."))
        args = e.get("arguments") or shlex.split(e.get("command", ""), posix=os.name != "nt")
        src = Path(e.get("file", ""))
        if not src.is_absolute():
            src = directory / src
        out[str(src.resolve())] = _keep_flags(args[1:], directory)
    return out


def _keep_flags(args: list[str], directory: Path) -> list[str]:
    keep: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-I", "-D", "-U", "-include", "-isystem", "-iquote") and i + 1 < len(args):
            val = args[i + 1]
            if a in ("-I", "-isystem", "-iquote", "-include") and not os.path.isabs(val):
                val = str((directory / val).resolve())
            keep += [a, val]
            i += 2
            continue
        if a.startswith(("-I", "-isystem", "-iquote")) and len(a) > 2:
            flag = "-I" if a.startswith("-I") else ("-isystem" if a.startswith("-isystem") else "-iquote")
            val = a[len(flag):]
            if not os.path.isabs(val):
                val = str((directory / val).resolve())
            keep += [flag + val]
        elif a.startswith(("-D", "-U", "-std=", "-f", "-m")) and not a.startswith(("-fdiagnostics", "-fprofile")):
            keep.append(a)
        i += 1
    return keep


def clone_repo(url: str, token: str | None = None, branch: str | None = None,
               dest: str | Path | None = None) -> Path:
    """Shallow-clone a Git repository. The token is sent as an HTTP header and never stored in .git/config."""
    dest = Path(dest) if dest else Path(tempfile.mkdtemp(prefix="proanaly_"))
    cmd = ["git"]
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        cmd += ["-c", f"http.extraHeader=Authorization: Basic {basic}"]
    cmd += ["clone", "--depth", "1"]
    if branch:
        cmd += ["--branch", branch]
    cmd += [url, str(dest)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        msg = res.stderr.strip()
        if token:
            msg = msg.replace(token, "***")
        raise RuntimeError(f"git clone failed: {msg}")
    return dest


def count_lines(path: Path) -> tuple[int, int]:
    """(total lines, code lines) - code lines exclude blank lines and pure comment lines."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0, 0
    total = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
    code = 0
    in_block = False
    for raw in text.splitlines():
        line = raw.strip()
        if in_block:
            if "*/" in line:
                in_block = False
                line = line.split("*/", 1)[1].strip()
            else:
                continue
        if line.startswith("/*") and "*/" not in line:
            in_block = True
            continue
        if not line or line.startswith("//") or (line.startswith("/*") and line.endswith("*/")):
            continue
        code += 1
    return total, code
