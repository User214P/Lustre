# Lustre

A tray-resident Windows image utility. Select files in File Explorer, hold Ctrl + Shift and scroll to open a contextual action list; release the modifiers to run the highlighted action on those selected files.

## Visual direction

Lustre uses a dark graphite-glass interface with cool blue highlights, mint success states, soft borders and Merta Sans Semi Bold typography. The compact cursor selector remains the primary interaction; the settings workspace is the larger control surface. The interface is designed to stay legible at desktop scale without relying on excessive glow or constant motion.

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

Double-click **`Lustre`** on the Desktop, or:

```bat
pythonw lustre.py
```

The primary interaction is `Ctrl + Shift + mouse-wheel` while image files are selected in File Explorer. Release Ctrl and Shift to execute the highlighted action.

### Typeface

The interface is designed in **Merta Sans Semi Bold** and uses that single weight, with size and opacity carrying the hierarchy. Drop the font file in `assets/fonts/` (any file with `merta` in its name is picked up, Semi Bold preferred) or point the `LUSTRE_FONT` environment variable at it. Without it Lustre falls back to Segoe UI Semibold, so it stays sharp either way.

### First-time setup

Python 3.10+ with these packages:

```bat
pip install -r requirements.txt
```

The AI background remover requires Node.js 18+ and a local ONNX model. It runs locally; selected images are not uploaded.

Install the general-purpose model (about 180 MB) with PowerShell:

```powershell
.\\ai\\setup-model.ps1
npm ci --prefix ai
```

Then run the app normally. The model is downloaded from the upstream rembg release and SHA-256 verified before it is installed.

Python packages: `pillow`, `numpy`, `opencv-python`, `pillow-heif` (HEIC/HEIF/AVIF input).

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
