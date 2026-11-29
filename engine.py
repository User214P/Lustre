""" 
Lustre engine — local image work.

Everything runs on this computer. No uploads, no watermark.
Pillow handles conversion, OpenCV is the GrabCut fallback, and the optional
Node worker runs a U²-Net / IS-Net segmentation model for clean cutouts.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageFile, ImageOps

ROOT = Path(__file__).resolve().parent
AI_DIR = ROOT / "ai"
U2NET = AI_DIR / "u2net.onnx"
ISNET = AI_DIR / "isnet-general-use.onnx"
HUMAN = AI_DIR / "u2net_human_seg.onnx"

ImageFile.LOAD_TRUNCATED_IMAGES = True

try:  # HEIC / HEIF / AVIF input, when the wheel is available
    from pillow_heif import register_heif_opener

    register_heif_opener()
    HEIF_OK = True
except Exception:  # pragma: no cover - optional
    HEIF_OK = False

IMAGE_EXTS = {
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif",
    ".ico", ".heic", ".heif", ".avif",
}

FORMATS = {
    "png":  {"ext": ".png",  "pil": "PNG",  "mime": "image/png"},
    "jpg":  {"ext": ".jpg",  "pil": "JPEG", "mime": "image/jpeg"},
    "webp": {"ext": ".webp", "pil": "WEBP", "mime": "image/webp"},
    "pdf":  {"ext": ".pdf",  "pil": "PDF",  "mime": "application/pdf"},
    "ico":  {"ext": ".ico",  "pil": "ICO",  "mime": "image/x-icon"},
    "bmp":  {"ext": ".bmp",  "pil": "BMP",  "mime": "image/bmp"},
    "tiff": {"ext": ".tiff", "pil": "TIFF", "mime": "image/tiff"},
}


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


def default_output_dir() -> Path:
    pictures = Path.home() / "Pictures"
    base = pictures if pictures.is_dir() else Path.home() / "Downloads"
    out = base / "Lustre"
    out.mkdir(parents=True, exist_ok=True)
    return out


def _safe_stem(stem: str) -> str:
    """Return a Windows-safe filename stem, including reserved device names."""
    safe = "".join(c for c in str(stem) if c not in '<>:"/\\|?*')
    safe = safe.strip().rstrip(". ")[:180] or "image"
    reserved = {"CON", "PRN", "AUX", "NUL"}
    reserved.update(f"{prefix}{number}" for prefix in ("COM", "LPT")
                    for number in range(1, 10))
    if safe.upper() in reserved:
        safe = f"_{safe}"
    return safe


def unique_path(folder: Path, stem: str, suffix: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    safe = _safe_stem(stem)
    candidate = folder / f"{safe}{suffix}"
    n = 2
    while candidate.exists():
        candidate = folder / f"{safe} ({n}){suffix}"
        n += 1
    return candidate


def load_image(path: str | Path) -> Image.Image:
    """Load the first frame, apply EXIF orientation, and detach from the file."""
    with Image.open(path) as source:
        source.seek(0)
        img = ImageOps.exif_transpose(source)
        img.load()
        if img.mode in ("P", "LA", "PA"):
            img = img.convert("RGBA")
        elif img.mode == "CMYK":
            img = img.convert("RGB")
        elif img.mode == "1":
            img = img.convert("L")
        return img.copy()


def flatten(img: Image.Image, color=(255, 255, 255)) -> Image.Image:
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (*color, 255))
        bg.alpha_composite(img)
        return bg.convert("RGB")
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def _save_kwargs(img: Image.Image) -> dict:
    kw = {}
    icc = img.info.get("icc_profile")
    if icc:
        kw["icc_profile"] = icc
    dpi = img.info.get("dpi")
    if dpi:
        kw["dpi"] = dpi
    return kw


# ------------------------------------------------------------------ cutout

def ai_diagnostics() -> list[str]:
    """Return actionable reasons why the local AI worker cannot start."""
    problems: list[str] = []
    node = shutil.which("node")
    if node is None:
        problems.append("Node.js 20.9+ was not found on PATH. Run setup.bat again or install Node.js LTS.")
    else:
        try:
            version = subprocess.run(
                [node, "--version"], capture_output=True, text=True,
                timeout=10, check=True,
            ).stdout.strip().lstrip("v")
            major, minor, *_ = (int(part) for part in version.split("."))
            if (major, minor) < (20, 9):
                problems.append(f"Node.js {version} is too old; version 20.9 or newer is required.")
        except Exception as exc:
            problems.append(f"Could not verify Node.js: {exc}")
    if not (AI_DIR / "remove.js").is_file():
        problems.append(f"AI worker is missing: {AI_DIR / 'remove.js'}")
    if not any(model.is_file() for model in (ISNET, U2NET, HUMAN)):
        problems.append(
            "No ONNX model found. Run setup.bat to download and verify the IS-Net model "
            "(manual model setup: run ai\\setup-model.ps1)."
        )
    for package in ("onnxruntime-node", "sharp"):
        if not (AI_DIR / "node_modules" / package / "package.json").is_file():
            problems.append(f"Node dependency '{package}' is missing. Run setup.bat to install AI dependencies.")
    return problems


def ai_available() -> bool:
    return not ai_diagnostics()


def ai_model() -> Path | None:
    """Prefer a general-purpose segmentation model for mixed image types.

    Human-only segmentation is deliberately last: it can miss products,
    pets, illustrations and other non-human subjects.
    """
    for model in (ISNET, U2NET, HUMAN):
        if model.is_file():
            return model
    return None


def ai_cutout(src: str | Path, dest: Path, emit) -> None:
    model = ai_model()
    if model is None:
        raise RuntimeError("No segmentation model is installed")
    dest = Path(dest).resolve()

    node = shutil.which("node")
    if node is None:
        raise RuntimeError("Node.js is not installed or is not on PATH")

    def run(active: Path) -> None:
        proc = subprocess.run(
            [node, str(AI_DIR / "remove.js"), str(normalized), str(dest), str(active)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=300, cwd=str(AI_DIR),
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()
            raise RuntimeError(detail[-1][:240] if detail else "AI worker failed")
        if not dest.is_file():
            raise RuntimeError("AI worker finished without writing a file")

    emit(26, "Loading model", model.name.replace(".onnx", ""))
    with tempfile.TemporaryDirectory(prefix="lustre-ai-") as td:
        normalized = Path(td) / "input.png"
        with load_image(src) as img:
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
            img.save(normalized, "PNG")
        emit(42, "Removing background", Path(src).name)
        run(model)

        # Human segmentation is sharper on portraits but can miss non-human
        # subjects entirely. Retry with the general model if the matte looks
        # empty or failed to remove anything at all.
        if model == HUMAN and ISNET.is_file():
            try:
                alpha = np.asarray(Image.open(dest).convert("RGBA").getchannel("A"),
                                   dtype=np.float32) / 255.0
                coverage = float(alpha.mean())
            except Exception:
                coverage = 0.5
            if coverage < 0.02 or coverage > 0.98:
                emit(58, "Refining cutout", "general model")
                run(ISNET)


def grabcut_cutout(src: str | Path, dest: Path, emit) -> None:
    emit(42, "Finding subject", Path(src).name)
    with load_image(src) as img:
        arr = np.array(flatten(img))
    bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
    h, w = bgr.shape[:2]
    if min(h, w) < 12:
        raise ValueError("Image is too small")

    k = max(4, int(min(h, w) * 0.05))
    corners = np.concatenate(
        [bgr[:k, :k], bgr[:k, -k:], bgr[-k:, :k], bgr[-k:, -k:]], axis=0
    ).reshape(-1, 3)
    bg_color = np.median(corners, axis=0)
    dist = np.linalg.norm(bgr.astype(np.float32) - bg_color, axis=2)

    mask = np.full((h, w), cv2.GC_PR_BGD, np.uint8)
    mask[dist > 60] = cv2.GC_PR_FGD
    mask[dist < 26] = cv2.GC_BGD
    mask[dist > 110] = cv2.GC_FGD
    # GrabCut needs definite samples of both classes to build its GMMs.
    mask[:max(2, h // 80), :] = cv2.GC_BGD
    mask[-max(2, h // 80):, :] = cv2.GC_BGD
    mask[:, :max(2, w // 80)] = cv2.GC_BGD
    mask[:, -max(2, w // 80):] = cv2.GC_BGD
    bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    try:
        if np.count_nonzero((mask == cv2.GC_PR_FGD) | (mask == cv2.GC_FGD)) < h * w * 0.01:
            mask[:] = cv2.GC_BGD
            cv2.grabCut(bgr, mask, (int(w * .08), int(h * .08), int(w * .84), int(h * .84)),
                        bgd, fgd, 5, cv2.GC_INIT_WITH_RECT)
        else:
            cv2.grabCut(bgr, mask, None, bgd, fgd, 5, cv2.GC_INIT_WITH_MASK)
    except cv2.error:
        mask[:] = cv2.GC_BGD
        cv2.grabCut(bgr, mask, (int(w * .08), int(h * .08), int(w * .84), int(h * .84)),
                    bgd, fgd, 5, cv2.GC_INIT_WITH_RECT)

    emit(70, "Refining edges", Path(src).name)
    alpha = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(alpha)
    if n > 1:
        biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        alpha = np.where(labels == biggest, 255, 0).astype(np.uint8)
    alpha = cv2.morphologyEx(
        alpha, cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)),
    )
    alpha = cv2.GaussianBlur(alpha, (0, 0), 1.0)
    rgba = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGBA)
    rgba[:, :, 3] = alpha
    Image.fromarray(rgba, "RGBA").save(dest, "PNG")


def cutout(src: str | Path, outdir: Path, emit) -> Path:
    """Create an AI cutout; never silently replace a failed AI result with GrabCut."""
    src = Path(src)
    dest = unique_path(outdir, f"{src.stem}-cutout", ".png")
    emit(10, "Reading image", src.name)
    try:
        if ai_available():
            # A broken model/runtime must be reported, not hidden behind a
            # visibly weaker GrabCut result.
            ai_cutout(src, dest, emit)
        elif os.environ.get("LUSTRE_ALLOW_GRABCUT", "").strip() == "1":
            emit(22, "Basic fallback", "AI model unavailable · GrabCut")
            print("[cutout] Using explicitly enabled basic GrabCut fallback", flush=True)
            grabcut_cutout(src, dest, emit)
        else:
            details = "\\n".join(f"• {item}" for item in ai_diagnostics())
            raise RuntimeError(
                "The AI background remover is not ready.\\n\\n"
                + (details or "Unknown AI setup problem.")
                + "\\n\\nRun setup.bat to install or repair the complete environment."
            )
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    emit(96, "Saving PNG", dest.name)
    return dest


# --------------------------------------------------------------- conversion
def convert(src: str | Path, fmt: str, outdir: Path, emit) -> Path:
    src = Path(src)
    if fmt not in FORMATS:
        raise ValueError(f"Unknown format: {fmt}")
    emit(8, "Reading image", src.name)
    ext = FORMATS[fmt]["ext"]
    dest = unique_path(outdir, src.stem, ext)
    emit(46, f"Converting to {fmt.upper()}", src.name)

    try:
        with load_image(src) as source:
            img = source
            kw = _save_kwargs(source)
            if fmt == "jpg":
                img = flatten(source)
                img.save(dest, "JPEG", quality=93, optimize=True, progressive=True, **kw)
            elif fmt == "png":
                if img.mode not in ("RGB", "RGBA", "L"):
                    img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
                img.save(dest, "PNG", optimize=True, **kw)
            elif fmt == "webp":
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
                img.save(dest, "WEBP", quality=93, method=6, **kw)
            elif fmt == "bmp":
                img = flatten(source)
                img.save(dest, "BMP")
            elif fmt == "tiff":
                if img.mode not in ("RGB", "RGBA", "L"):
                    img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
                img.save(dest, "TIFF", compression="tiff_lzw", **kw)
            elif fmt == "ico":
                img = source.convert("RGBA")
                side = max(img.size)
                square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
                square.paste(img, ((side - img.width) // 2, (side - img.height) // 2), img)
                square.save(dest, "ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                                                (64, 64), (128, 128), (256, 256)])
            else:
                raise ValueError(f"Unknown format: {fmt}")
    except Exception:
        dest.unlink(missing_ok=True)
        raise

    emit(92, "Saving file", dest.name)
    return dest


def make_pdf(paths: list[str | Path], outdir: Path, emit) -> Path:
    paths = [Path(p) for p in paths]
    pages: list[Image.Image] = []
    total = max(1, len(paths))
    dest = unique_path(
        outdir, paths[0].stem if len(paths) == 1 else "Lustre Collection", ".pdf"
    )
    try:
        for i, path in enumerate(paths):
            emit(6 + int(70 * i / total), f"Page {i + 1} of {total}", path.name)
            with load_image(path) as source:
                pages.append(flatten(source).copy())
        if not pages:
            raise ValueError("No images to place in the PDF")
        emit(84, "Building PDF", f"{total} page{'s' if total != 1 else ''}")
        pages[0].save(dest, "PDF", save_all=True, append_images=pages[1:],
                      resolution=150.0, quality=88)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    finally:
        for page in pages:
            page.close()
    emit(95, "Saving PDF", dest.name)
    return dest


# ---------------------------------------------------------------- pipeline
ACTIONS = ("cutout", "png", "jpg", "webp", "pdf", "ico", "bmp", "tiff")


def process(paths: list[str | Path], action: str, outdir: Path, emit,
            preserve_source_dirs: bool = False) -> list[Path]:
    """Run one action over the given files.

    emit(pct, stage, detail) receives overall progress, a short status line and
    an optional filename/count detail.
    """
    paths = [Path(p) for p in paths]
    if not paths:
        raise ValueError("Choose at least one image")
    if action not in ACTIONS:
        raise ValueError(f"Unknown action: {action}")
    missing = [str(path) for path in paths if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"Input file not found: {missing[0]}")
    outdir = Path(outdir)
    started = time.time()

    if action == "pdf":
        out = make_pdf(paths, outdir, emit)
        results = [out]
    else:
        results = []
        n = len(paths)
        for i, path in enumerate(paths):
            base = i / n

            def local(pct, stage, detail="", i=i, base=base, n=n):
                if n > 1:
                    detail = f"{i + 1}/{n}" + (f" · {detail}" if detail else "")
                emit(int(100 * (base + (pct / 100.0) / n)), stage, detail)

            target_dir = path.parent if preserve_source_dirs else outdir
            if action == "cutout":
                results.append(cutout(path, target_dir, local))
            else:
                results.append(convert(path, action, target_dir, local))
    emit(100, "Done", "")
    print(f"[process] {action} on {len(paths)} file(s) in {time.time() - started:.1f}s",
          flush=True)
    return results
