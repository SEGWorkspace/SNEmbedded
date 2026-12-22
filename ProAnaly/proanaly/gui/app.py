"""ProAnaly desktop app (PySide6)."""
from __future__ import annotations

import os
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QFont, QKeySequence
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGridLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget, QMainWindow,
                               QMessageBox, QProgressBar, QPushButton, QScrollArea, QSpinBox, QStackedWidget,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import __version__, suppress
from ..config import Profile, builtin_profiles
from ..model import ProjectModel
from . import theme

try:
    from PySide6.QtWebEngineWidgets import QWebEngineView
    HAVE_WEB = True
except Exception:          # pragma: no cover - depends on the Qt install
    QWebEngineView = None
    HAVE_WEB = False

WEB_PAGES = [("overview", "Overview"), ("findings", "Analysis"), ("memory", "Memory"), ("relations", "Relations"),
             ("symbols", "Symbols"), ("system", "Tasks && timing"), ("architecture", "ASIL && trace"),
             ("quality", "Metrics"), ("impact", "Change impact"), ("timeline", "Timeline && WCET"), ("code", "Code"),
             ("compliance", "Compliance"),
             ("recommendations", "Safety measures")]


# ---- background work ------------------------------------------------------------------------------------------
class Worker(QObject):
    progress = Signal(int, int, str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable, *args):
        super().__init__()
        self.fn, self.args = fn, args

    def run(self) -> None:
        try:
            self.done.emit(self.fn(*self.args, progress=self.progress.emit))
        except Exception as exc:          # report to the UI instead of crashing
            self.failed.emit(f"{exc}\n\n{traceback.format_exc(limit=-6)}")


def run_in_thread(owner, fn, *args, on_done, on_fail, on_progress=None):
    th = QThread(owner)
    w = Worker(fn, *args)
    w.moveToThread(th)
    th.started.connect(w.run)
    w.done.connect(on_done)
    w.failed.connect(on_fail)
    if on_progress:
        w.progress.connect(on_progress)
    w.done.connect(th.quit)
    w.failed.connect(th.quit)
    th.finished.connect(w.deleteLater)
    th.finished.connect(th.deleteLater)
    owner._threads = getattr(owner, "_threads", []) + [(th, w)]
    th.start()
    return th


def _load(root: str, profile: Profile, su: str, elf: str = "", map_file: str = "", inputs: Optional[dict] = None,
          progress=None) -> ProjectModel:
    from ..memory import compute_memory, read_stack_usage
    from ..project import apply_inputs, load_project, post_load
    model = load_project(root, profile, progress=progress)
    inputs = inputs or {}
    if any(inputs.values()):
        apply_inputs(model, profile, inputs.get("asil") or None, inputs.get("ld") or None,
                     [inputs["dbc"]] if inputs.get("dbc") else None, [inputs["svd"]] if inputs.get("svd") else None,
                     inputs.get("requirements") or None)
    if su:
        compute_memory(model, profile, read_stack_usage(su))
        post_load(model, profile)
    if elf or map_file:
        from ..binfile import apply_build_output
        apply_build_output(model, elf or None, map_file or None)
    if elf:
        from ..wcet import compute as compute_wcet
        try:
            compute_wcet(model, elf, profile)
        except Exception as exc:          # unsupported image: keep the rest of the load
            model.meta["wcet"] = {"error": str(exc), "functions": []}
    return model


def _analyze(model: ProjectModel, profile: Profile, baseline: str = "", history: str = "", ai_n: int = 0,
             impact_base: str = "", progress=None) -> ProjectModel:
    from .. import baseline as bl
    from ..analysis.engine import analyze
    analyze(model, profile, progress=progress, suppressions=suppress.load(model.root))
    model.meta.pop("impact", None)
    if impact_base:
        from .. import impact
        try:
            impact.run(model, profile, impact_base)
        except Exception as exc:          # a bad revision must not lose the analysis
            model.meta["impact_error"] = str(exc)
    if baseline and Path(baseline).exists():
        bl.compare(model, bl.load(baseline))
    if history:
        bl.append_history(model, history)
    if ai_n:
        from ..ai_review import review
        try:
            review(model, limit=ai_n, model_id=profile.ai_model, progress=progress)
        except RuntimeError as exc:
            model.meta["ai_review"] = {"model": profile.ai_model, "reviewed": 0, "selected": 0, "true_positive": 0,
                                       "false_positive": 0, "uncertain": 0, "errors": [str(exc)]}
    return model


def history_path(root: str) -> str:
    """Per-project run history, kept in the user's app data (never written into the project)."""
    import hashlib
    from PySide6.QtCore import QStandardPaths
    base = Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation) or Path.home() / ".proanaly")
    key = hashlib.sha1(str(Path(root).resolve()).encode()).hexdigest()[:12]
    return str(base / "history" / f"{Path(root).name}-{key}.json")


def _clone(url: str, token: str, branch: str, progress=None) -> str:
    from ..loader import clone_repo
    if progress:
        progress(0, 1, "Cloning")
    return str(clone_repo(url, token=token or None, branch=branch or None))


# ---- widgets ------------------------------------------------------------------------------------------------
def label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    lab.setWordWrap(wrap)
    return lab


class DropLabel(QLabel):
    dropped = Signal(str)

    def __init__(self):
        super().__init__("Drop a project folder here")
        self.setObjectName("drop")
        self.setAlignment(Qt.AlignCenter)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, e):          # noqa: N802 (Qt naming)
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):               # noqa: N802
        urls = e.mimeData().urls()
        if urls:
            p = urls[0].toLocalFile()
            self.dropped.emit(p if os.path.isdir(p) else os.path.dirname(p))


class ProjectPage(QWidget):
    load_requested = Signal()
    clone_requested = Signal()

    def __init__(self, settings: QSettings):
        super().__init__()
        self.setObjectName("page")
        self.settings = settings
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        body.setObjectName("page")
        scroll.setWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(28, 22, 28, 22)
        lay.setSpacing(10)
        lay.addWidget(label("Open a project", "h1"))
        lay.addWidget(label("Choose a folder with C sources, or clone a Git repository. ProAnaly parses every .c "
                            "file with its headers, then maps variables, functions, macros and their relations.",
                            "muted", True))

        top = QHBoxLayout()
        src = QGroupBox("Source")
        g = QGridLayout(src)
        self.folder = QLineEdit()
        self.folder.setPlaceholderText("Project folder")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self.browse)
        g.addWidget(QLabel("Folder"), 0, 0)
        g.addWidget(self.folder, 0, 1, 1, 2)
        g.addWidget(browse, 0, 3)
        self.git = QLineEdit()
        self.git.setPlaceholderText("https://github.com/org/repo.git")
        self.branch = QLineEdit()
        self.branch.setPlaceholderText("branch (optional)")
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("access token (optional, not saved)")
        clone = QPushButton("Clone")
        clone.clicked.connect(self.clone_requested.emit)
        g.addWidget(QLabel("Git URL"), 1, 0)
        g.addWidget(self.git, 1, 1, 1, 2)
        g.addWidget(clone, 1, 3)
        g.addWidget(self.branch, 2, 1)
        g.addWidget(self.token, 2, 2)
        self.drop = DropLabel()
        self.drop.setMaximumHeight(110)
        self.drop.dropped.connect(self.folder.setText)
        g.addWidget(self.drop, 3, 0, 1, 4)
        top.addWidget(src, 3)

        tgt = QGroupBox("Target")
        f = QFormLayout(tgt)
        self.profile = QComboBox()
        self.profiles = builtin_profiles()
        for pid, path in self.profiles.items():
            self.profile.addItem(Profile.load(path).name, pid)
        self.profile.currentIndexChanged.connect(self.apply_profile)
        f.addRow("Profile", self.profile)
        self.stack = QSpinBox()
        self.stack.setRange(0, 16 * 1024 * 1024)
        self.stack.setSuffix(" B")
        self.ram = QSpinBox()
        self.ram.setRange(0, 64 * 1024 * 1024)
        self.ram.setSuffix(" B")
        self.flash = QSpinBox()
        self.flash.setRange(0, 512 * 1024 * 1024)
        self.flash.setSuffix(" B")
        self.cc = QSpinBox()
        self.cc.setRange(1, 200)
        f.addRow("Stack budget", self.stack)
        f.addRow("RAM budget", self.ram)
        f.addRow("Flash budget", self.flash)
        f.addRow("Complexity limit", self.cc)
        self.defines = QLineEdit()
        self.defines.setPlaceholderText("e.g. STM32F4 DEBUG=0")
        self.includes = QLineEdit()
        self.includes.setPlaceholderText("extra include folders, separated by ;")
        self.isr = QLineEdit()
        self.su = QLineEdit()
        self.su.setPlaceholderText("folder with GCC .su files (optional)")
        f.addRow("Defines", self.defines)
        f.addRow("Include paths", self.includes)
        f.addRow("ISR name patterns", self.isr)
        f.addRow("Stack usage files", self.su)
        top.addWidget(tgt, 2)

        lay.addLayout(top)

        ext = QGroupBox("Build output, baseline and review")
        g = QFormLayout(ext)
        self.elf = QLineEdit()
        self.elf.setPlaceholderText("linked .elf image: exact sizes (optional)")
        self.map = QLineEdit()
        self.map.setPlaceholderText("linker .map file (optional)")
        self.baseline = QLineEdit()
        self.baseline.setPlaceholderText("baseline .json saved earlier: marks findings new / fixed (optional)")
        g.addRow("ELF file", self._with_browse(self.elf, "ELF (*.elf *.axf *.out);;All files (*)"))
        g.addRow("Map file", self._with_browse(self.map, "Map (*.map);;All files (*)"))
        g.addRow("Baseline", self._with_browse(self.baseline, "Baseline (*.json)"))
        self.history = QCheckBox("Keep a history of runs for the trend chart")
        self.history.setChecked(True)
        g.addRow("", self.history)
        airow = QHBoxLayout()
        self.ai = QCheckBox("AI review with Claude")
        self.ai.setToolTip("Sends the selected findings with about 30 lines of code around each one to the "
                           "Anthropic API. Needs the 'anthropic' package and ANTHROPIC_API_KEY or 'ant auth login'.")
        self.ai_n = QSpinBox()
        self.ai_n.setRange(1, 200)
        self.ai_n.setValue(20)
        self.ai_n.setSuffix(" findings")
        airow.addWidget(self.ai)
        airow.addWidget(self.ai_n)
        airow.addStretch(1)
        g.addRow("", airow)
        g.addRow("", label("AI review sends code excerpts to the Anthropic API. Leave it off for code that must "
                           "not leave your network.", "muted", True))
        saf = QGroupBox("Safety inputs (found in the project automatically when left empty)")
        sg = QFormLayout(saf)
        self.asil_cfg = QLineEdit()
        self.asil_cfg.setPlaceholderText("proanaly_asil.json: ASIL per folder, partitions")
        self.ld = QLineEdit()
        self.ld.setPlaceholderText("linker script with MEMORY regions (*.ld)")
        self.dbc = QLineEdit()
        self.dbc.setPlaceholderText("CAN database (*.dbc)")
        self.svd = QLineEdit()
        self.svd.setPlaceholderText("register file (*.svd)")
        self.reqs = QLineEdit()
        self.reqs.setPlaceholderText("requirements.csv / .json (id, title, asil)")
        self.impact = QLineEdit()
        self.impact.setPlaceholderText("Git revision (HEAD~1, main) or folder of the old version")
        sg.addRow("ASIL allocation", self._with_browse(self.asil_cfg, "JSON (*.json)"))
        sg.addRow("Linker script", self._with_browse(self.ld, "Linker script (*.ld *.lds);;All files (*)"))
        sg.addRow("CAN database", self._with_browse(self.dbc, "DBC (*.dbc)"))
        sg.addRow("SVD file", self._with_browse(self.svd, "SVD (*.svd *.xml)"))
        sg.addRow("Requirements", self._with_browse(self.reqs, "Requirements (*.csv *.json)"))
        sg.addRow("Compare with", self.impact)
        both = QHBoxLayout()
        both.addWidget(ext, 1)
        both.addWidget(saf, 1)
        lay.addLayout(both)

        row = QHBoxLayout()
        self.load_btn = QPushButton("Load project")
        self.load_btn.setObjectName("primary")
        self.load_btn.clicked.connect(self.load_requested.emit)
        row.addWidget(self.load_btn)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        row.addWidget(self.progress, 1)
        lay.addLayout(row)
        self.status = label("", "muted", True)
        lay.addWidget(self.status)

        low = QHBoxLayout()
        rg = QGroupBox("Recent projects")
        rl = QVBoxLayout(rg)
        self.recent = QListWidget()
        self.recent.itemDoubleClicked.connect(lambda it: (self.folder.setText(it.text()), self.load_requested.emit()))
        rl.addWidget(self.recent)
        low.addWidget(rg, 1)
        fg = QGroupBox("Files")
        fl = QVBoxLayout(fg)
        self.files = QTableWidget(0, 4)
        self.files.setHorizontalHeaderLabels(["File", "Lines", "Code lines", "Parse"])
        self.files.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.files.verticalHeader().setVisible(False)
        self.files.setEditTriggers(QTableWidget.NoEditTriggers)
        self.files.setAlternatingRowColors(True)
        fl.addWidget(self.files)
        low.addWidget(fg, 2)
        lay.addLayout(low, 1)

        self.refresh_recent()
        last = settings.value("profile", "cortex-m")
        idx = self.profile.findData(last)
        self.profile.setCurrentIndex(idx if idx >= 0 else 0)
        self.apply_profile()

    def _with_browse(self, edit: QLineEdit, filt: str) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(edit, 1)
        b = QPushButton("Browse…")

        def pick():
            p, _ = QFileDialog.getOpenFileName(self, "Choose file", self.folder.text() or str(Path.home()), filt)
            if p:
                edit.setText(p)
        b.clicked.connect(pick)
        h.addWidget(b)
        return w

    def browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose project folder", self.folder.text() or str(Path.home()))
        if d:
            self.folder.setText(d)

    def apply_profile(self) -> None:
        pid = self.profile.currentData()
        if not pid:
            return
        p = Profile.load(self.profiles[pid])
        self.stack.setValue(p.stack_budget)
        self.ram.setValue(p.ram_budget)
        self.flash.setValue(p.flash_budget)
        self.cc.setValue(p.complexity_threshold)
        self.defines.setText(" ".join(p.defines))
        self.includes.setText(";".join(p.include_paths))
        self.isr.setText(" ".join(p.isr_patterns))

    def build_profile(self) -> Profile:
        p = Profile.load(self.profiles[self.profile.currentData()])
        p.stack_budget, p.ram_budget, p.flash_budget = self.stack.value(), self.ram.value(), self.flash.value()
        p.complexity_threshold = self.cc.value()
        p.defines = self.defines.text().split()
        p.include_paths = [s.strip() for s in self.includes.text().split(";") if s.strip()]
        p.isr_patterns = self.isr.text().split()
        return p

    def refresh_recent(self) -> None:
        self.recent.clear()
        for r in self.settings.value("recent", [], list) or []:
            self.recent.addItem(r)

    def remember(self, folder: str) -> None:
        rec = [r for r in (self.settings.value("recent", [], list) or []) if r != folder]
        self.settings.setValue("recent", [folder] + rec[:9])
        self.settings.setValue("profile", self.profile.currentData())
        self.refresh_recent()

    def show_files(self, model: ProjectModel) -> None:
        files = sorted(model.files.values(), key=lambda f: (f.is_header, f.path))
        self.files.setRowCount(len(files))
        for r, fi in enumerate(files):
            status = f"{fi.errors} errors" if fi.errors else ("ok" if fi.parsed or fi.is_header else "not parsed")
            for c, val in enumerate([fi.path, str(fi.lines), str(fi.code_lines), status]):
                it = QTableWidgetItem(val)
                if c in (1, 2):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if c == 3 and fi.errors:
                    it.setForeground(Qt.red)
                    it.setToolTip("\n".join(fi.diagnostics[:20]))
                self.files.setItem(r, c, it)


class ExportPage(QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.setObjectName("page")
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 22, 28, 22)
        lay.addWidget(label("Reports and exports", "h1"))
        lay.addWidget(label("Save the results for a review, a safety case or a CI system. The HTML report is one "
                            "file that opens offline in any browser.", "muted", True))
        items = [("HTML report", "Self-contained report with all charts and graphs", self.save_html),
                 ("SARIF 2.1.0", "For GitHub, GitLab, Jenkins and IDEs: findings shown inline on pull requests",
                  self.save_sarif),
                 ("CSV tables", "Variables, functions, accesses, memory per file and findings", self.save_csv),
                 ("JSON model", "The full project model", self.save_json),
                 ("SQLite model", "The project model as SQL tables, for your own queries", self.save_db),
                 ("PDF report", "Every report page in one printable document", self.save_pdf),
                 ("fix previews", "Suggested one-line fixes as a unified diff for 'git apply' (sources are "
                                  "never changed)", self.save_patch),
                 ("Markdown summary", "Short summary for a pull request comment or CI job summary",
                  self.save_md),
                 ("baseline", "Freeze today's findings and memory: later runs show only what is new",
                  self.save_baseline),
                 ("unit tests", "Unity or GoogleTest skeletons with boundary values for every function",
                  self.save_tests),
                 ("traceability matrix", "Requirement, ASIL, functions and open findings as CSV",
                  self.save_trace),
                 ("safety case", "ISO 26262 software verification report: evidence per clause, open findings, "
                                 "deviations, resources, tool confidence, sign-off (HTML or PDF)",
                  self.save_safety_case)]
        grid = QGridLayout()
        for r, (name, desc, fn) in enumerate(items):
            b = QPushButton(f"Save {name}…")
            b.setObjectName("primary" if r == 0 else "")
            b.clicked.connect(fn)
            grid.addWidget(b, r, 0)
            grid.addWidget(label(desc, "muted"), r, 1)
        lay.addLayout(grid)
        fx = QPushButton("Apply fixes on a new branch…")
        fx.clicked.connect(self.apply_fixes)
        r = len(items)
        grid.addWidget(fx, r, 0)
        grid.addWidget(label("Writes the fix previews into the sources on a new local Git branch, analyzes again and "
                             "commits only if the findings went away without new ones. Your branch is not touched.",
                             "muted", True), r, 1)
        ob = QPushButton("Open report in browser")
        ob.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(win.report_path)))
        lay.addWidget(ob, 0, Qt.AlignLeft)
        lay.addStretch(1)

    def _ask(self, title, default, filt) -> Optional[str]:
        if not self.win.model:
            return None
        start = str(Path(self.win.model.root) / default)
        p, _ = QFileDialog.getSaveFileName(self, title, start, filt)
        return p or None

    def save_html(self):
        from ..report.html import save_html
        p = self._ask("Save HTML report", "proanaly_report.html", "HTML (*.html)")
        if p:
            save_html(self.win.model, p)
            self.win.statusBar().showMessage(f"Saved {p}", 6000)

    def save_sarif(self):
        from ..report.export import save_sarif
        p = self._ask("Save SARIF", "proanaly.sarif", "SARIF (*.sarif *.json)")
        if p:
            save_sarif(self.win.model, p)
            self.win.statusBar().showMessage(f"Saved {p}", 6000)

    def save_json(self):
        p = self._ask("Save JSON model", "proanaly_model.json", "JSON (*.json)")
        if p:
            self.win.model.save_json(p)
            self.win.statusBar().showMessage(f"Saved {p}", 6000)

    def save_db(self):
        p = self._ask("Save SQLite model", "proanaly_model.sqlite", "SQLite (*.sqlite *.db)")
        if p:
            self.win.model.save_sqlite(p)
            self.win.statusBar().showMessage(f"Saved {p}", 6000)

    def save_pdf(self):
        from ..report.pdf import save_pdf
        p = self._ask("Save PDF report", "proanaly_report.pdf", "PDF (*.pdf)")
        if p:
            try:
                save_pdf(self.win.model, p)
                self.win.statusBar().showMessage(f"Saved {p}", 6000)
            except Exception as exc:
                QMessageBox.warning(self, "ProAnaly", f"PDF export failed: {exc}")

    def save_patch(self):
        from ..patches import patched_findings, save_patch
        p = self._ask("Save fix previews", "proanaly_fixes.patch", "Patch (*.patch *.diff)")
        if p:
            save_patch(self.win.model, p)
            self.win.statusBar().showMessage(f"Saved {len(patched_findings(self.win.model))} fix previews to {p}",
                                             6000)

    def save_md(self):
        from ..report.markdown import save_markdown
        p = self._ask("Save Markdown summary", "proanaly_summary.md", "Markdown (*.md)")
        if p:
            save_markdown(self.win.model, p)
            self.win.statusBar().showMessage(f"Saved {p}", 6000)

    def save_baseline(self):
        from .. import baseline as bl
        p = self._ask("Save baseline", "proanaly_baseline.json", "Baseline (*.json)")
        if p:
            bl.save(self.win.model, p)
            self.win.project_page.baseline.setText(p)
            self.win.statusBar().showMessage(f"Saved baseline {p}", 6000)

    def save_tests(self):
        from ..testgen import generate
        if not self.win.model:
            return
        fw, ok = QInputDialog.getItem(self, "Unit tests", "Test framework", ["unity", "gtest"], 0, False)
        if not ok:
            return
        d = QFileDialog.getExistingDirectory(self, "Folder for the test files", self.win.model.root)
        if d:
            files = generate(self.win.model, d, fw)
            self.win.statusBar().showMessage(f"Wrote {len(files)} {fw} test files to {d}", 6000)

    def save_trace(self):
        from ..trace import csv_text
        p = self._ask("Save traceability matrix", "proanaly_traceability.csv", "CSV (*.csv)")
        if p:
            Path(p).write_text(csv_text(self.win.model), encoding="utf-8")
            self.win.statusBar().showMessage(f"Saved {p}", 6000)

    def save_safety_case(self):
        from .. import safety_case
        p = self._ask("Save safety case", "proanaly_safety_case.html", "HTML (*.html);;PDF (*.pdf)")
        if not p:
            return
        asil, ok = QInputDialog.getItem(self, "Safety case", "ASIL claimed for this release",
                                        ["", "QM", "ASIL-A", "ASIL-B", "ASIL-C", "ASIL-D"], 0, False)
        if not ok:
            return
        try:
            safety_case.save(self.win.model, p, asil_target=asil)
            self.win.statusBar().showMessage(f"Saved {p}", 6000)
        except Exception as exc:
            QMessageBox.warning(self, "ProAnaly", f"Safety case export failed: {exc}")

    def apply_fixes(self):
        from .. import autofix
        m = self.win.model
        if not m:
            return
        chosen = autofix.select(m)
        if not chosen:
            QMessageBox.information(self, "ProAnaly", "No finding has a fix preview.")
            return
        n = len({(f.rule, f.file, f.line) for f in chosen})
        if QMessageBox.question(self, "Apply fixes",
                                f"Write {n} fix(es) into the sources on a new Git branch, analyze again and commit "
                                "there if they hold? Nothing is pushed.") != QMessageBox.Yes:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            res = autofix.run(m, self.win.profile or Profile())
        except autofix.FixError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "ProAnaly", f"No fixes applied: {exc}")
            return
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "ProAnaly", f"Fixing failed: {exc}")
            return
        QApplication.restoreOverrideCursor()
        v = res["verify"]
        QMessageBox.information(self, "ProAnaly",
                                f"Branch {res['branch']} (commit {res['commit'][:10]}): {res['fixes']} fix(es) in "
                                f"{len(res['files'])} file(s).\n{v['fixed']} findings gone, {v['new_total']} new.\n"
                                f"You are still on {res['start']}. Review with git diff {res['start']}..{res['branch']}.")

    def save_csv(self):
        from ..report.export import save_csv
        if not self.win.model:
            return
        d = QFileDialog.getExistingDirectory(self, "Folder for CSV files", self.win.model.root)
        if d:
            save_csv(self.win.model, d)
            self.win.statusBar().showMessage(f"Saved CSV tables to {d}", 6000)


class MainWindow(QMainWindow):
    def __init__(self, start_folder: Optional[str] = None):
        super().__init__()
        self.setWindowTitle(f"ProAnaly {__version__}")
        self.resize(1440, 900)
        self.settings = QSettings("SEGWorkspace", "ProAnaly")
        self.model: Optional[ProjectModel] = None
        self.profile: Optional[Profile] = None
        self.analyze_after_load = False
        self.tmpdir = tempfile.mkdtemp(prefix="proanaly_view_")
        self.report_path = os.path.join(self.tmpdir, "report.html")
        self.web_ready = False
        self.current_web = "overview"

        central = QWidget()
        central.setObjectName("central")
        self.setCentralWidget(central)
        v = QVBoxLayout(central)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        top = QWidget()
        top.setObjectName("topbar")
        th = QHBoxLayout(top)
        th.setContentsMargins(18, 10, 18, 10)
        logo = QLabel(f'Pro<span style="color:{theme.RED}">Analy</span>')
        logo.setObjectName("logo")
        logo.setTextFormat(Qt.RichText)
        th.addWidget(logo)
        self.projname = label("No project loaded", "projname")
        th.addWidget(self.projname)
        th.addStretch(1)
        self.search = QLineEdit()
        self.search.setObjectName("topsearch")
        self.search.setPlaceholderText("Find in page  (Ctrl+F)")
        self.search.returnPressed.connect(self.find_in_page)
        th.addWidget(self.search)
        self.analyze_btn = QPushButton("Analyze")
        self.analyze_btn.setObjectName("analyze")
        self.analyze_btn.setCursor(Qt.PointingHandCursor)
        self.analyze_btn.setToolTip("Run all safety checks (F5)")
        self.analyze_btn.clicked.connect(self.on_analyze)
        th.addWidget(self.analyze_btn)
        v.addWidget(top)

        body = QHBoxLayout()
        body.setSpacing(0)
        v.addLayout(body, 1)
        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(200)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(0, 12, 0, 12)
        sv.setSpacing(2)
        self.nav = QButtonGroup(self)
        self.nav.setExclusive(True)
        self.stack = QStackedWidget()
        self.project_page = ProjectPage(self.settings)
        self.project_page.load_requested.connect(self.on_load)
        self.project_page.clone_requested.connect(self.on_clone)
        self.stack.addWidget(self.project_page)
        if HAVE_WEB:
            self.web = QWebEngineView()
            self.web.loadFinished.connect(self._web_loaded)
        else:
            self.web = label("Qt WebEngine is not installed. Use 'Open report in browser' on the Report page.",
                             "muted", True)
            self.web.setAlignment(Qt.AlignCenter)
        self.stack.addWidget(self.web)
        self.export_page = ExportPage(self)
        self.stack.addWidget(self.export_page)

        self.nav_buttons = {}
        entries = [("project", "Project")] + WEB_PAGES + [("export", "Report")]
        for i, (key, text) in enumerate(entries):
            b = QPushButton(text)
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.go(k))
            self.nav.addButton(b, i)
            sv.addWidget(b)
            self.nav_buttons[key] = b
            if key != "project":
                b.setEnabled(False)
        sv.addStretch(1)
        sv.addWidget(label(f"  v{__version__}", "muted"))
        body.addWidget(side)
        body.addWidget(self.stack, 1)
        self.nav_buttons["project"].setChecked(True)

        self.statusBar().showMessage("Open a project folder to start.")
        for seq, fn in ((QKeySequence.Find, lambda: self.search.setFocus()), (QKeySequence("F5"), self.on_analyze),
                        (QKeySequence("Ctrl+O"), self.project_page.browse)):
            act = QAction(self)
            act.setShortcut(seq)
            act.triggered.connect(fn)
            self.addAction(act)
        if start_folder:
            self.project_page.folder.setText(start_folder)
            self.on_load()

    # ---- navigation -------------------------------------------------------------------------------------
    def go(self, key: str) -> None:
        self.nav_buttons[key].setChecked(True)
        if key == "project":
            self.stack.setCurrentWidget(self.project_page)
        elif key == "export":
            self.stack.setCurrentWidget(self.export_page)
        else:
            self.stack.setCurrentWidget(self.web)
            self.current_web = key
            if HAVE_WEB and self.web_ready:
                self.web.page().runJavaScript(f"window.proanalyShow && window.proanalyShow('{key}')")

    def find_in_page(self) -> None:
        if HAVE_WEB and self.stack.currentWidget() is self.web:
            self.web.findText(self.search.text())

    def _web_loaded(self, ok: bool) -> None:
        self.web_ready = ok
        if ok:
            self.web.page().runJavaScript(f"window.proanalyShow && window.proanalyShow('{self.current_web}')")

    def refresh_views(self) -> None:
        from ..report.html import save_html
        save_html(self.model, self.report_path)
        if HAVE_WEB:
            url = QUrl.fromLocalFile(self.report_path)
            url.setQuery(f"embed=1&page={self.current_web}")
            self.web_ready = False
            self.web.load(url)
        for k, b in self.nav_buttons.items():
            b.setEnabled(True)

    # ---- actions -------------------------------------------------------------------------------------------
    def busy(self, on: bool, text: str = "") -> None:
        pp = self.project_page
        pp.progress.setVisible(on)
        pp.load_btn.setEnabled(not on)
        self.analyze_btn.setEnabled(not on)
        if on:
            pp.progress.setRange(0, 0)
        if text:
            pp.status.setText(text)
            self.statusBar().showMessage(text)

    def on_progress(self, done: int, total: int, what: str) -> None:
        pp = self.project_page
        pp.progress.setRange(0, max(total, 1))
        pp.progress.setValue(done)
        pp.progress.setFormat(f"{done}/{total}  {what}")
        self.statusBar().showMessage(f"{done}/{total}  {what}")

    def on_clone(self) -> None:
        pp = self.project_page
        url = pp.git.text().strip()
        if not url:
            QMessageBox.information(self, "ProAnaly", "Enter a Git URL first.")
            return
        self.busy(True, f"Cloning {url} …")
        run_in_thread(self, _clone, url, pp.token.text(), pp.branch.text().strip(),
                      on_done=self._cloned, on_fail=self.on_fail)

    def _cloned(self, path: str) -> None:
        self.busy(False, f"Cloned into {path}")
        self.project_page.token.clear()
        self.project_page.folder.setText(path)
        self.on_load()

    def on_load(self) -> None:
        folder = self.project_page.folder.text().strip()
        if not folder or not os.path.isdir(folder):
            self.go("project")
            QMessageBox.information(self, "ProAnaly", "Choose an existing project folder first.")
            return
        self.profile = self.project_page.build_profile()
        self.busy(True, f"Parsing {folder} …")
        pp = self.project_page
        inputs = {"asil": pp.asil_cfg.text().strip(), "ld": pp.ld.text().strip(), "dbc": pp.dbc.text().strip(),
                  "svd": pp.svd.text().strip(), "requirements": pp.reqs.text().strip()}
        run_in_thread(self, _load, folder, self.profile, pp.su.text().strip(), pp.elf.text().strip(),
                      pp.map.text().strip(), inputs, on_done=self._loaded, on_fail=self.on_fail, on_progress=self.on_progress)

    def _loaded(self, model: ProjectModel) -> None:
        self.model = model
        s = model.summary()
        self.busy(False, f"Loaded {s['files']} files: {s['functions']} functions, {s['variables']} variables, "
                         f"{s['macros']} macros. {s['parse_errors']} parse errors.")
        self.projname.setText(f"   {Path(model.root).name}   ·   {self.profile.name}")
        self.project_page.remember(model.root)
        self.project_page.show_files(model)
        if self.analyze_after_load:
            self.analyze_after_load = False
            self.on_analyze()
            return
        self.current_web = "overview"
        self.refresh_views()
        self.go("overview")

    def on_analyze(self) -> None:
        if self.model is None:
            self.analyze_after_load = True
            self.on_load()
            return
        self.busy(True, "Analyzing …")
        pp = self.project_page
        hist = history_path(self.model.root) if pp.history.isChecked() else ""
        run_in_thread(self, _analyze, self.model, self.profile, pp.baseline.text().strip(), hist,
                      pp.ai_n.value() if pp.ai.isChecked() else 0, pp.impact.text().strip(), on_done=self._analyzed, on_fail=self.on_fail, on_progress=self.on_progress)

    def _analyzed(self, model: ProjectModel) -> None:
        s = model.summary()["findings"]
        msg = "Analysis done: " + (", ".join(f"{v} {k}" for k, v in s.items() if v) or "no findings")
        self.busy(False, msg)
        self.current_web = "findings"
        self.refresh_views()
        self.go("findings")

    def on_fail(self, msg: str) -> None:
        self.busy(False, "Failed.")
        self.analyze_after_load = False
        QMessageBox.critical(self, "ProAnaly", msg)


def run(folder: Optional[str] = None) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("ProAnaly")
    app.setStyleSheet(theme.QSS)
    app.setFont(QFont("Segoe UI", 10))
    w = MainWindow(folder)
    w.show()
    return app.exec()
