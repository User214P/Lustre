# Lustre

A tray-resident Windows image utility. Select files in File Explorer, hold Ctrl + Shift and scroll to open a contextual action list; release the modifiers to run the highlighted action on those selected files.

## Visual direction

Lustre uses a dark graphite-glass interface with cool blue highlights, mint success states, soft borders and Merta Sans Semi Bold typography. The compact cursor selector remains the primary interaction; the PyQt6 + Qt WebEngine workspace is the larger control surface. The interface is designed to stay legible at desktop scale without relying on excessive glow or constant motion.

## Current scope

Lustre currently focuses on local image workflows: AI background removal, image format conversion (PNG, JPG, WEBP, BMP, TIFF and ICO), and combining selected images into PDF. It supports batch processing and keeps source files local. It is not yet a general-purpose document/archive converter; formats and workflows should only be advertised once their processing engines and regression tests exist.

## What it does

- **Runs in the background** — lives in the system tray, no window in the taskbar.
- **Background-first** — runs quietly in the system tray with no permanent floating stage.
- **Scroll action selector** — select images in Explorer, hold `Ctrl + Shift`, scroll through a vertical glowing action list, then release the modifiers to run the highlighted action.
- **Desktop settings** — click the tray icon to open settings for the wheel gesture and output folder.
- **Fallback access** — right-click the tray icon for file picking, output-folder access, startup controls and exit.
- **Selection-aware** — reads the actual selected Explorer files; no copy-to-clipboard step is needed.
- **Progress card** — the panel becomes a processing card: operation name, live stage, the percentage the engine actually reports, and a liquid ring that turns mint on success and rose on failure. A toast then tells you where the files went (click it to open the folder).
- **Tray menu** — open the menu, choose files, show/hide the stage, change the output folder, toggle *Start with Windows*, or quit.

Everything is local. Nothing is uploaded.

## Run

After first-time setup, double-click **`setup.bat`** again only when you need to repair or update dependencies. To launch the app directly, use `.venv\\Scripts\\pythonw.exe lustre.py` for the tray host; the tray menu opens the PyQt6 workspace. Run `.venv\\Scripts\\python.exe qt_app.py` to open the workspace by itself.

The primary interaction is `Ctrl + Shift + mouse-wheel` while image files are selected in File Explorer. Release Ctrl and Shift to execute the highlighted action.

### Typeface

The interface is designed in **Merta Sans Semi Bold** and uses that single weight, with size and opacity carrying the hierarchy. Drop the font file in `assets/fonts/` (any file with `merta` in its name is picked up, Semi Bold preferred) or point the `LUSTRE_FONT` environment variable at it. Without it Lustre falls back to Segoe UI Semibold, so it stays sharp either way.

### First-time setup (Windows · one command)

1. Install **Python 3.10+** (Python 3.11 recommended). On Windows, enable the Python Launcher.
2. Double-click **`setup.bat`**.
3. The installer creates an isolated `.venv`, installs Python packages (including PyQt6 and Qt WebEngine), installs Node.js LTS 20.9+ through `winget` when needed, downloads and SHA-256 verifies the IS-Net model, runs `npm ci`, and checks the complete AI runtime.
4. Lustre starts its tray companion and opens the new desktop workspace.

The model download is approximately 180 MB. The first setup needs an internet connection. Later launches use the installed local files. If Node.js is missing and `winget` is unavailable, setup prints the official Node.js download page and a precise next step.

Setup output is saved to `setup.log`. To launch after installation, run `.venv\Scripts\pythonw.exe lustre.py` for the tray companion or `.venv\Scripts\python.exe qt_app.py` for the workspace.

The main workspace is built with **PyQt6 + Qt WebEngine** (an embedded Chromium engine; it is not the Microsoft Edge browser). The tray selector remains a native Windows layered surface so its cursor positioning and shortcut behavior stay lightweight.

### Models

ONNX model files are intentionally **not committed** because they are large binary assets.

| Filename | Purpose |
| --- | --- |
| `isnet-general-use.onnx` | Default general-purpose model for people, products, pets and common objects |
| `u2net.onnx` | General-purpose alternative |
| `u2net_human_seg.onnx` | Human/portrait-specific model; selected only when general models are absent |

Lustre now prefers IS-Net general-use, then U²-Net, and only then the human-specific model. A failed AI inference is reported instead of silently producing a lower-quality GrabCut result. The basic GrabCut fallback is available only when explicitly opted into with `LUSTRE_ALLOW_GRABCUT=1`.

### Diagnostics

Run the built-in checks before reporting an issue:

```bat
python -m compileall -q .
python -m unittest discover -s tests -v
cd ai
npm test
```

The Python tests cover file handling and conversion basics; `npm test` checks the Node worker's syntax.

## Output

Results go to **`Pictures\Lustre`** by default. Change it from the tray menu: *Change output folder*.

## Files

- `lustre.py` — tray app, global mouse hook, radial wheel and progress state machine.
- `settings.py` — dedicated desktop settings window.
- `engine.py` — image loading, cutout, conversion, PDF, and progress reporting.
- `render.py` — Liquid Glass surfaces with Pillow: selection panel, progress card, stage pill, toast, tray icon.
- `ai/remove.js` — Node worker for the segmentation models.
- `tests/` — Python regression tests for the image engine.
- `assets/lustre.ico` — tray and shortcut icon.

Settings: `%APPDATA%\Lustre\config.json`  
Log: `%LOCALAPPDATA%\Lustre\lustre.log`

## Demo / diagnostics

```bat
python lustre.py --demo-menu
python lustre.py --demo-progress
python lustre.py --demo-toast
python lustre.py --test-engine cutout path\to\image.jpg
```

## Uninstall

Quit from the tray menu, then delete the Desktop shortcut and this folder. To stop automatic startup, turn off *Start with Windows* in the tray menu first.
