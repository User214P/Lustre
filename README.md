# Lustre

A small background app for Windows that turns a copied image (or files dropped on the floating stage) into a cutout, a different format, or a PDF — without opening a browser or showing a watermark.

## What it does

- **Runs in the background** — lives in the system tray, no window in the taskbar.
- **Global shortcut** — `Ctrl + Alt + Space` opens the selection panel at the cursor. `Ctrl + Alt + Left click` does the same.
- **Selection panel** — a glass sheet of option cards: `Remove Background`, `PNG`, `JPG`, `WEBP`, `PDF`, `ICO`, `BMP`, `TIFF`. Hover, scroll or use the arrow keys to focus one, then `Enter` or a click to run. `Esc`, the ✕ or a click outside dismisses it.
- **Stage** — a small draggable pill at the bottom of the screen. Drop images on it, or click it to open the menu.
- **Clipboard capture** — copy files in Explorer, press the shortcut, and Lustre stages them automatically.
- **Progress card** — the panel becomes a processing card: operation name, live stage, the percentage the engine actually reports, and a liquid ring that turns mint on success and rose on failure. A toast then tells you where the files went (click it to open the folder).
- **Tray menu** — open the menu, choose files, show/hide the stage, change the output folder, toggle *Start with Windows*, or quit.

Everything is local. Nothing is uploaded.

## Run

Double-click **`Lustre`** on the Desktop, or:

```bat
pythonw lustre.py
```

If `Ctrl + Alt + Space` is already taken, Lustre automatically falls back to `Ctrl + Shift + Space`; the active shortcut is shown in the first-run toast and in the tray tooltip.

### Typeface

The interface is designed in **Merta Sans Semi Bold** and uses that single weight, with size and opacity carrying the hierarchy. Drop the font file in `assets/fonts/` (any file with `merta` in its name is picked up, Semi Bold preferred) or point the `LUSTRE_FONT` environment variable at it. Without it Lustre falls back to Segoe UI Semibold, so it stays sharp either way.

### First-time setup

Python 3.10+ with these packages:

```bat
pip install -r requirements.txt
```

The AI background remover needs Node.js. Dependencies and models are already in `ai/`:

```bat
cd ai
npm install
```

Python packages: `pillow`, `numpy`, `opencv-python`, `pillow-heif` (HEIC/HEIF/AVIF input).

### Models

`ai/u2net_human_seg.onnx` is preferred for portraits. If it does not find a person, Lustre retries with `ai/isnet-general-use.onnx`. `ai/u2net.onnx` is a final fallback. If Node or the models are missing, Lustre still works and uses OpenCV GrabCut for background removal.

## Output

Results go to **`Pictures\Lustre`** by default. Change it from the tray menu: *Change output folder*.

## Files

- `lustre.py` — tray app, global hotkey, Win32 layered windows, panel and progress state machine.
- `engine.py` — image loading, cutout, conversion, PDF, and progress reporting.
- `render.py` — Liquid Glass surfaces with Pillow: selection panel, progress card, stage pill, toast, tray icon.
- `ai/remove.js` — Node worker for the segmentation models.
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
