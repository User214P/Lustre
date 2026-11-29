"""Lustre's modern PyQt6 + Qt WebEngine desktop workspace."""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

from PyQt6.QtCore import QObject, QThread, QUrl, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QDesktopServices, QIcon
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox

import engine

ROOT = Path(__file__).resolve().parent
UI = ROOT / "ui" / "index.html"
CONFIG = Path(os.environ.get("APPDATA") or ROOT) / "Lustre" / "config.json"


def load_config() -> dict:
    try:
        value = json.loads(CONFIG.read_text("utf-8-sig"))
        if isinstance(value, dict):
            return value
    except (OSError, ValueError):
        pass
    return {"output_dir": str(engine.default_output_dir())}


def save_config(data: dict) -> None:
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    temporary = CONFIG.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
    temporary.replace(CONFIG)


class Job(QThread):
    progress = pyqtSignal(int, str, str)
    completed = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, files: list[str], action: str, output: str):
        super().__init__()
        self.files, self.action, self.output = files, action, output

    def run(self) -> None:
        try:
            results = engine.process(
                self.files, self.action, Path(self.output),
                lambda pct, stage, detail="": self.progress.emit(pct, stage, detail),
            )
            self.completed.emit([str(p) for p in results])
        except Exception as exc:
            self.failed.emit(str(exc))


class Bridge(QObject):
    filesChanged = pyqtSignal(list)
    statusChanged = pyqtSignal(dict)
    jobProgress = pyqtSignal(int, str, str)
    jobCompleted = pyqtSignal(list)
    jobFailed = pyqtSignal(str)

    def __init__(self, parent: QMainWindow):
        super().__init__(parent)
        self.window = parent
        self.files: list[str] = []
        self.job: Job | None = None
        self.config = load_config()
        self.output_dir = str(self.config.get("output_dir") or engine.default_output_dir())

    @pyqtSlot()
    def chooseFiles(self) -> None:
        names, _ = QFileDialog.getOpenFileNames(
            self.window, "Add images", "",
            "Images (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff *.gif *.ico *.heic *.heif *.avif);;All files (*.*)",
        )
        if names:
            self.files = list(dict.fromkeys(self.files + names))
            self.filesChanged.emit(self.filePayload())

    @pyqtSlot()
    def clearFiles(self) -> None:
        self.files.clear()
        self.filesChanged.emit([])

    @pyqtSlot(str)
    def removeFile(self, path: str) -> None:
        self.files = [item for item in self.files if item != path]
        self.filesChanged.emit(self.filePayload())

    def filePayload(self) -> list[dict]:
        result = []
        for value in self.files:
            path = Path(value)
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            result.append({"path": value, "name": path.name, "size": size})
        return result

    @pyqtSlot("QVariantList")
    def addDroppedFiles(self, paths) -> None:
        valid = [str(Path(p)) for p in paths if Path(str(p)).is_file()]
        self.files = list(dict.fromkeys(self.files + valid))
        self.filesChanged.emit(self.filePayload())

    @pyqtSlot(str)
    def runAction(self, action: str) -> None:
        if action.startswith("convert:"):
            action = action.split(":", 1)[1].lower()
        if self.job and self.job.isRunning():
            return
        if not self.files:
            self.jobFailed.emit("Add at least one image first.")
            return
        if action not in engine.ACTIONS:
            self.jobFailed.emit("That action is not supported.")
            return
        problems = engine.ai_diagnostics() if action == "cutout" else []
        if problems:
            self.jobFailed.emit("AI setup is incomplete:\n• " + "\n• ".join(problems) + "\n\nRun setup.bat to repair the installation.")
            return
        self.job = Job(self.files.copy(), action, self.output_dir)
        self.job.progress.connect(self.jobProgress)
        self.job.completed.connect(self.jobCompleted)
        self.job.failed.connect(self.jobFailed)
        self.statusChanged.emit({"busy": True, "message": "Starting"})
        self.job.finished.connect(lambda: self.statusChanged.emit({"busy": False, "message": "Ready"}))
        self.job.start()

    @pyqtSlot()
    def chooseOutput(self) -> None:
        folder = QFileDialog.getExistingDirectory(self.window, "Choose output folder", self.output_dir)
        if folder:
            self.output_dir = folder
            self.config["output_dir"] = folder
            save_config(self.config)
            self.statusChanged.emit({"output": folder})

    @pyqtSlot()
    def openOutput(self) -> None:
        Path(self.output_dir).mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.output_dir))

    @pyqtSlot(result="QVariant")
    def initialState(self):
        return {
            "files": self.filePayload(),
            "output": self.output_dir,
            "aiReady": not engine.ai_diagnostics(),
            "aiProblems": engine.ai_diagnostics(),
            "actions": list(engine.ACTIONS),
        }


class WorkspaceView(QWebEngineView):
    filesDropped = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls()
                 if url.isLocalFile() and Path(url.toLocalFile()).is_file()]
        if paths:
            self.filesDropped.emit(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Lustre — Image Workspace")
        self.resize(1280, 820)
        self.setMinimumSize(960, 640)
        icon = ROOT / "assets" / "lustre.ico"
        if icon.is_file():
            self.setWindowIcon(QIcon(str(icon)))
        self.view = WorkspaceView(self)
        self.bridge = Bridge(self)
        self.view.filesDropped.connect(lambda paths: self.bridge.addDroppedFiles(paths))
        self.channel = QWebChannel(self.view.page())
        self.channel.registerObject("lustre", self.bridge)
        self.view.page().setWebChannel(self.channel)
        self.setCentralWidget(self.view)
        self.view.load(QUrl.fromLocalFile(str(UI)))
        self.setStyleSheet("QMainWindow { background: #090d13; } QWebEngineView { border: 0; }")
        self.bridge.jobFailed.connect(self.showError)

    def showError(self, message: str) -> None:
        QMessageBox.warning(self, "Lustre", message)


def main() -> int:
    if not UI.is_file():
        raise FileNotFoundError(f"UI files are missing: {UI}")
    app = QApplication(sys.argv)
    app.setApplicationName("Lustre")
    app.setOrganizationName("Lustre")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
