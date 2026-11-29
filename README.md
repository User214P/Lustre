# Lustre

A tray-resident Windows image utility. Select files in File Explorer, hold Ctrl + Shift and scroll to open a contextual action list; release the modifiers to run the highlighted action on those selected files.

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

The AI background remover is optional and requires Node.js 18+.

```bat
cd ai
npm ci
npm test
```

Python packages: `pillow`, `numpy`, `opencv-python`, `pillow-heif` (HEIC/HEIF/AVIF input).

### Models

ONNX model files are intentionally **not committed** to this repository because they are large binary assets. Obtain the model files from their respective upstream model projects and place them directly in `ai/`:

| Filename | Purpose |
| --- | --- |
| `u2net_human_seg.onnx` | Preferred first pass for portraits |
| `isnet-general-use.onnx` | General-purpose retry when the portrait mask is clearly empty or full |
| `u2net.onnx` | Fallback model when the other models are unavailable |

The worker loads the selected model on demand. If Node.js, the npm dependencies, or all model files are unavailable, Lustre remains usable and uses OpenCV GrabCut for background removal instead.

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
