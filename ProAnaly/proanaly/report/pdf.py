"""PDF export: render the HTML report in Qt WebEngine with every page expanded, then print it to PDF."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from ..model import ProjectModel
from .html import render_html


def save_pdf(model: ProjectModel, path: str | Path, timeout_s: float = 60.0) -> Path:
    """Write the report as PDF. Works headless (QT_QPA_PLATFORM=offscreen is set when no display exists)."""
    return html_to_pdf(render_html(model), path, "print=1", timeout_s)


def html_to_pdf(html_text: str, path: str | Path, query: str = "", timeout_s: float = 60.0) -> Path:
    """Print an HTML document to A4 PDF once its body has data-ready="1"."""
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY") and os.name != "nt" \
            and "QT_QPA_PLATFORM" not in os.environ:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    if hasattr(os, "geteuid") and os.geteuid() == 0:     # Chromium refuses to start its sandbox as root (CI containers)
        flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
        if "--no-sandbox" not in flags:
            os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (flags + " --no-sandbox").strip()
    from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QMarginsF, QTimer, QUrl
    from PySide6.QtGui import QPageLayout, QPageSize
    from PySide6.QtWebEngineCore import QWebEnginePage
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    out = Path(path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        html_path = Path(tmp) / "report.html"
        html_path.write_text(html_text, encoding="utf-8")
        page = QWebEnginePage()
        loop = QEventLoop()
        state = {"ok": False, "done": False}

        def finished(_path, ok):
            state["ok"], state["done"] = ok, True
            loop.quit()

        def poll():
            def got(v):
                if v == "1":
                    layout = QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Portrait, QMarginsF(12, 12, 12, 12))
                    page.printToPdf(str(out), layout)
                else:
                    QTimer.singleShot(200, poll)
            page.runJavaScript("document.body && document.body.dataset.ready", 0, got)

        page.pdfPrintingFinished.connect(finished)
        page.loadFinished.connect(lambda ok: poll() if ok else (state.update(done=True), loop.quit()))
        QTimer.singleShot(int(timeout_s * 1000), loop.quit)
        url = QUrl.fromLocalFile(str(html_path))
        if query:
            url.setQuery(query)
        page.load(url)
        loop.exec()
        page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        del page
        app.processEvents()
    if not state["ok"] or not out.exists():
        raise RuntimeError("PDF export failed (Qt WebEngine could not render the report).")
    return out
