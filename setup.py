"""One-command Windows bootstrapper for Lustre.

Run setup.bat (recommended) or: py -3 setup.py
Installs Python dependencies, Node.js LTS when winget is available, the
verified IS-Net model, npm dependencies, runs diagnostics, then launches UI.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
AI = ROOT / "ai"
MODEL = AI / "isnet-general-use.onnx"
MODEL_URL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx"
MODEL_SHA256 = "60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a"
LOG = ROOT / "setup.log"
MIN_NODE = (20, 9)


def log(message: str) -> None:
    print(message, flush=True)
    with LOG.open("a", encoding="utf-8") as stream:
        stream.write(message + "\n")


def run(command: list[str], *, cwd: Path = ROOT, check: bool = True) -> subprocess.CompletedProcess:
    log("$ " + subprocess.list2cmdline(command))
    return subprocess.run(command, cwd=cwd, check=check)


def node_executable() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs" / "node.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "nodejs" / "node.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            os.environ["PATH"] = str(candidate.parent) + os.pathsep + os.environ.get("PATH", "")
            npm_dir = candidate.parent
            os.environ["PATH"] += os.pathsep + str(npm_dir)
            return str(candidate)
    return None


def ensure_node() -> str:
    node = node_executable()
    if not node:
        winget = shutil.which("winget")
        if not winget:
            raise RuntimeError(
                "Node.js is missing and winget is unavailable. Install Node.js LTS "
                "20.9+ from https://nodejs.org/, reopen this setup, and run it again."
            )
        log("Installing Node.js LTS using Windows Package Manager...")
        run([winget, "install", "--id", "OpenJS.NodeJS.LTS", "--exact",
             "--silent", "--accept-package-agreements", "--accept-source-agreements"])
        node = node_executable()
    if not node:
        raise RuntimeError("Node.js installation completed but node.exe was not found. Restart Windows or add Node.js to PATH, then rerun setup.")
    version = subprocess.run([node, "--version"], capture_output=True, text=True, check=True).stdout.strip()
    parts = tuple(int(x) for x in version.lstrip("v").split(".")[:2])
    if parts < MIN_NODE:
        raise RuntimeError(f"Node.js {version} is installed, but Lustre requires 20.9 or newer. Install the current LTS release.")
    log(f"Node.js verified: {version}")
    return node


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_model() -> None:
    AI.mkdir(parents=True, exist_ok=True)
    if MODEL.is_file():
        digest = sha256_file(MODEL)
        if digest == MODEL_SHA256:
            log("IS-Net model already installed and SHA-256 verified.")
            return
        log("Existing model checksum is invalid; downloading a fresh copy.")
    temporary = MODEL.with_suffix(".onnx.download")
    log("Downloading IS-Net general-use model (~180 MB)...")
    request = urllib.request.Request(MODEL_URL, headers={"User-Agent": "Lustre-Setup/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, temporary.open("wb") as output:
            shutil.copyfileobj(response, output)
        digest = sha256_file(temporary)
        if digest != MODEL_SHA256:
            raise RuntimeError("Model SHA-256 verification failed. The downloaded file was rejected.")
        temporary.replace(MODEL)
        log("IS-Net model downloaded and verified.")
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    with LOG.open("a", encoding="utf-8") as stream:\n        stream.write("\nLustre setup started\n")
    if sys.platform != "win32":
        raise RuntimeError("The current Lustre desktop host is Windows-only.")
    if sys.version_info < (3, 10):
        raise RuntimeError("Python 3.10 or newer is required. Install Python 3.11+ and rerun setup.bat.")
    log(f"Python verified: {sys.version.split()[0]}")
    venv_python = ROOT / ".venv" / "Scripts" / "python.exe"
    if Path(sys.prefix).resolve() != (ROOT / ".venv").resolve():
        if not venv_python.is_file():
            log("Creating an isolated Python environment in .venv...")
            run([sys.executable, "-m", "venv", str(ROOT / ".venv")])
        log("Restarting setup inside the isolated environment...")
        os.execv(str(venv_python), [str(venv_python), str(Path(__file__).resolve())])
    log("Installing Python packages (including PyQt6 and Qt WebEngine)...")
    run([sys.executable, "-m", "pip", "install", "--upgrade", "pip"])
    run([sys.executable, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")])
    ensure_node()
    ensure_model()
    npm = shutil.which("npm")
    if not npm:
        candidate = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs" / "npm.cmd"
        npm = str(candidate) if candidate.is_file() else None
    if not npm:
        raise RuntimeError("npm was not found beside Node.js. Reopen PowerShell/Windows Terminal and rerun setup.bat.")
    log("Installing AI worker dependencies with npm ci...")
    if npm.lower().endswith((".cmd", ".bat")):
        log("$ call " + subprocess.list2cmdline([npm, "ci"]))
        subprocess.run(f'call "{npm}" ci', cwd=AI, check=True, shell=True)
    else:
        run([npm, "ci"], cwd=AI)
    log("Running final installation checks...")
    run([sys.executable, "-c",
         "import PyQt6, PyQt6.QtWebEngineWidgets, PIL, cv2, numpy; "
         "import engine; problems=engine.ai_diagnostics(); "
         "print('AI READY' if not problems else '\\n'.join(problems)); "
         "raise SystemExit(bool(problems))"])
    log("Setup complete. Starting the background tray host...")
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    launcher = pythonw if pythonw.is_file() else Path(sys.executable)
    subprocess.Popen(
        [str(launcher), str(ROOT / "lustre.py")],
        cwd=ROOT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    log("Opening the PyQt6 workspace...")
    run([sys.executable, str(ROOT / "qt_app.py")])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as exc:
        log(f"SETUP FAILED: command exited with code {exc.returncode}")
        raise SystemExit(exc.returncode or 1)
    except Exception as exc:
        log(f"SETUP FAILED: {exc}")
        raise SystemExit(1)
