"""
Lustre renderer — Liquid Glass surfaces drawn with Pillow.

Everything the app shows is drawn here as a supersampled RGBA image and then
pushed into a per-pixel-alpha layered Win32 window. Nothing is a native widget,
so every edge is anti-aliased, every surface is translucent, and the desktop
behind the panel is genuinely visible through the glass.

Design language
---------------
* one deep indigo sheet, a soft violet bloom behind it and a lit top rim;
* a single typeface (Merta Sans Semi Bold when it is installed or bundled) with
  size, tracking and opacity carrying the hierarchy;
* glass cards that lift with an accent wash on focus;
* short eased motion: fades, a 130 ms focus bloom and a slow liquid sheen.

Weight is deliberately spent on legibility: no glow on text, no more than two
accent hues, and every surface stays readable over bright and dark desktops.
"""

from __future__ import annotations

import math
import os
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

# --------------------------------------------------------------------- sizes

SS = 2  # supersampling factor for every surface

PANEL_W, PANEL_H = 440, 500
PANEL_RADIUS, PANEL_MARGIN = 26, 20
PROGRESS_W, PROGRESS_H = 348, 312
PROGRESS_RADIUS, PROGRESS_MARGIN = 24, 18
STAGE_W, STAGE_H = 232, 60
STAGE_MARGIN = 10
STAGE_RADIUS = (STAGE_H - 2 * STAGE_MARGIN) / 2  # a pill
TOAST_W, TOAST_H = 392, 96
TOAST_RADIUS, TOAST_MARGIN = 22, 16

HEADER_H = 58
CARD_GAP = 10
GRID_COLS = 2

# ------------------------------------------------------------------- palette

WHITE = (255, 255, 255)
TEXT = (244, 248, 252)
TEXT_SOFT = (177, 190, 204)
TEXT_DIM = (126, 143, 160)

# Lustre "Prism" palette: graphite glass, cool blue light and a restrained
# violet secondary accent. High contrast keeps the compact cursor UI readable.
SHEET_TOP = (29, 39, 52)
SHEET_BOT = (9, 13, 19)
SHEET_ALPHA = 246

ACCENT = (102, 190, 244)
ACCENT_HI = (196, 232, 255)
ACCENT_LO = (55, 126, 184)

MINT = (100, 225, 190)
MINT_HI = (198, 255, 235)

ROSE = (255, 126, 151)
ROSE_HI = (255, 205, 216)

STATE_COLORS = {
    "running": (ACCENT, ACCENT_HI),
    "done": (MINT, MINT_HI),
    "error": (ROSE, ROSE_HI),
}
STATE_WORDS = {"running": "Working", "done": "Done", "error": "Failed"}

CARD_BODY_TOP = (49, 67, 85, 176)
CARD_BODY_BOT = (18, 27, 39, 166)
CARD_BODY_TOP_ON = (77, 157, 211, 224)
CARD_BODY_BOT_ON = (36, 93, 145, 216)
CARD_TILE_TOP = (62, 81, 101, 240)
CARD_TILE_BOT = (27, 40, 55, 242)
CARD_TILE_TOP_ON = (104, 190, 242, 255)
CARD_TILE_BOT_ON = (48, 124, 184, 255)

# ------------------------------------------------------------------- options

OPTIONS = [
    # key, label, hint, glyph
    ("cutout", "Remove Background", "Erase backdrop · transparent PNG", "sparkle"),
    ("png", "Convert to PNG", "Lossless image · keep full quality", "layers"),
    ("jpg", "Convert to JPG", "Smaller photo · broad compatibility", "photo"),
    ("webp", "Convert to WEBP", "Modern format · smaller files", "globe"),
    ("pdf", "Create PDF", "Combine selected images into a document", "page"),
    ("ico", "Convert to ICO", "Create an app or desktop icon", "icon"),
    ("bmp", "Convert to BMP", "Export an uncompressed bitmap", "grid"),
    ("tiff", "Convert to TIFF", "High-quality print and archive format", "printer"),
]

_TITLES = {key: label for key, label, _hint, _glyph in OPTIONS}


def action_title(key: str) -> str:
    """The readable name of a processing action, for headings."""
    return _TITLES.get(key, str(key).upper())


# --------------------------------------------------------------------- fonts

ROOT = Path(__file__).resolve().parent
FONT_DIRS = (
    ROOT / "assets" / "fonts",
    Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
    Path("/usr/share/fonts"),
    Path("/usr/local/share/fonts"),
    Path.home() / ".fonts",
    Path.home() / "Library" / "Fonts",
    Path("/System/Library/Fonts"),
    Path("/Library/Fonts"),
)

# Segoe UI Semibold is the closest native stand-in for Merta Sans Semi Bold.
FALLBACKS = (
    "seguisb.ttf", "segoeui.ttf", "seguisb.ttc", "SegoeUISemiBold.ttf",
    "Inter-SemiBold.otf", "Inter-SemiBold.ttf",
    "DejaVuSans-Bold.ttf", "DejaVuSans.ttf",
    "LiberationSans-Bold.ttf", "LiberationSans-Regular.ttf",
    "Arial Bold.ttf", "arialbd.ttf", "Helvetica.ttc",
)

_SEMIBOLD_HINTS = ("semibold", "semibld", "demibold", "demib", "semi", "600", "sb")
_MEDIUM_HINTS = ("medium", "book", "500")


def _font_file() -> Path | None:
    """Locate Merta Sans Semi Bold, then fall back to a native UI face."""
    override = os.environ.get("LUSTRE_FONT")
    if override and Path(override).is_file():
        return Path(override)

    for folder in FONT_DIRS:
        if not folder.is_dir():
            continue
        try:
            files = sorted(
                p for p in folder.rglob("*")
                if p.suffix.lower() in (".ttf", ".otf")
            )
        except OSError:
            continue
        scored: list[tuple[int, int, Path]] = []
        for path in files:
            name = path.stem.replace(" ", "").replace("-", "").replace("_", "").lower()
            if "merta" not in name:
                continue
            if any(h in name for h in _SEMIBOLD_HINTS):
                score = 3
            elif "bold" in name:
                score = 2
            elif any(h in name for h in _MEDIUM_HINTS):
                score = 1
            else:
                score = 0
            scored.append((score, -len(name), path))
        if scored:
            scored.sort(key=lambda item: (-item[0], -item[1]))
            return scored[0][2]

    for folder in FONT_DIRS:
        for name in FALLBACKS:
            candidate = folder / name
            if candidate.is_file():
                return candidate
    return None


_FONT_PATH: Path | None = None
_FONT_SEARCHED = False


@lru_cache(maxsize=96)
def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """One family, one weight — sizes and opacity carry the hierarchy."""
    global _FONT_PATH, _FONT_SEARCHED
    if not _FONT_SEARCHED:
        _FONT_PATH = _font_file()
        _FONT_SEARCHED = True
    px = max(6, int(round(size)))
    if _FONT_PATH is not None:
        try:
            return ImageFont.truetype(str(_FONT_PATH), px)
        except OSError:
            pass
    try:
        return ImageFont.load_default(size=px)
    except TypeError:  # very old Pillow
        return ImageFont.load_default()


def _fit(text: str, max_width: float, size: int, min_size: int = 8) -> int:
    """Shrink type until a label fits its card."""
    px = size
    while px > min_size:
        if _font(px).getlength(text) <= max_width:
            return px
        px -= 1
    return min_size


# ------------------------------------------------------------------- helpers


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _blend(a, b, t: float):
    t = _clamp(t, 0.0, 1.0)
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(len(a)))


@lru_cache(maxsize=32)
def _vgrad(w: int, h: int, top: tuple, bottom: tuple) -> Image.Image:
    grad = Image.new("RGB", (1, h))
    px = grad.load()
    for y in range(h):
        t = y / max(1, h - 1)
        px[0, y] = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
    return grad.resize((w, h), Image.Resampling.BILINEAR)


@lru_cache(maxsize=64)
def _vg_alpha(size: tuple, top: int, bottom: int) -> Image.Image:
    w, h = size
    ramp = Image.new("L", (1, h))
    px = ramp.load()
    for y in range(h):
        t = y / max(1, h - 1)
        px[0, y] = int(top + (bottom - top) * t)
    return ramp.resize((w, h), Image.Resampling.BILINEAR)


@lru_cache(maxsize=96)
def _rr_mask(size: tuple, radius: float, inset: float = 0) -> Image.Image:
    """A rounded rectangle mask; `radius` is the final corner radius."""
    w, h = size
    mask = Image.new("L", (w, h), 0)
    x0, y0 = inset, inset
    x1, y1 = w - 1 - inset, h - 1 - inset
    r = max(0.0, min(float(radius), (x1 - x0) / 2, (y1 - y0) / 2))
    ImageDraw.Draw(mask).rounded_rectangle([x0, y0, x1, y1], radius=r, fill=255)
    return mask


@lru_cache(maxsize=96)
def _outline_mask(size: tuple, radius: float, inset: float,
                  width: float) -> Image.Image:
    w, h = size
    outer = _rr_mask((w, h), radius, inset)
    inner = _rr_mask((w, h), max(0.0, radius - width), inset + width)
    return ImageChops.subtract(outer, inner)


@lru_cache(maxsize=32)
def _ring_mask(w: int, h: int, cx: float, cy: float, r: float,
               width: float) -> Image.Image:
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    d.ellipse([cx - r - width / 2, cy - r - width / 2,
               cx + r + width / 2, cy + r + width / 2], fill=255)
    d.ellipse([cx - r + width / 2, cy - r + width / 2,
               cx + r - width / 2, cy + r - width / 2], fill=0)
    return mask


def _spaced(draw: ImageDraw.ImageDraw, cx: float, y: float, text: str,
            font, fill, spacing: float) -> None:
    widths = [draw.textlength(ch, font=font) for ch in text]
    total = sum(widths) + spacing * max(0, len(text) - 1)
    x = cx - total / 2
    for ch, width in zip(text, widths):
        draw.text((x, y), ch, font=font, fill=fill, anchor="lm")
        x += width + spacing


def _sparkle(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float,
             fill) -> None:
    pt = []
    for i in range(8):
        ang = math.radians(-90 + i * 45)
        rad = r if i % 2 == 0 else r * 0.30
        pt.append((cx + math.cos(ang) * rad, cy + math.sin(ang) * rad))
    draw.polygon(pt, fill=fill)


def _ring_gradient(img: Image.Image, cx: float, cy: float, r_in: float,
                   r_out: float, top: tuple, bottom: tuple,
                   alpha: int = 255, start: float = 0.0,
                   end: float = 360.0) -> None:
    """Small accent ring: many short arcs give a smooth angular gradient."""
    radius = (r_in + r_out) / 2
    width = max(1, int(r_out - r_in))
    steps = max(36, int(abs(end - start) * 0.9))
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for i in range(steps):
        t = i / max(1, steps - 1)
        a0 = start + (end - start) * t
        a1 = start + (end - start) * (t + 1.4 / steps) + 0.4
        color = _blend(top, bottom, t)
        draw.arc([cx - radius, cy - radius, cx + radius, cy + radius],
                 a0, a1, fill=(*color, alpha), width=width)
    img.alpha_composite(layer)


def _arc_layer(w: int, h: int, cx: float, cy: float, r: float, width: float,
               start: float, stop: float, top: tuple, bottom: tuple,
               alpha: int = 255) -> Image.Image:
    """A gradient ring segment with rounded caps."""
    ext = r + width
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    draw.pieslice([cx - ext, cy - ext, cx + ext, cy + ext], start, stop, fill=255)
    for ang in (start, stop):
        a = math.radians(ang)
        px, py = cx + math.cos(a) * r, cy + math.sin(a) * r
        draw.ellipse([px - width / 2, py - width / 2,
                      px + width / 2, py + width / 2], fill=255)
    band = ImageChops.multiply(_ring_mask(w, h, cx, cy, r, width), mask)
    layer = _vgrad(w, h, top, bottom).convert("RGBA")
    layer.putalpha(band.point(lambda v: v * alpha // 255))
    return layer


# ---------------------------------------------------------------- glass base


@lru_cache(maxsize=8)
def _chrome(w: int, h: int, radius: float, margin: float) -> Image.Image:
    """The frosted sheet every surface is built on (cached, immutable)."""
    W, H = w * SS, h * SS
    m = float(round(margin * SS))
    rad = float(round(radius * SS))
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sheet = _rr_mask((W, H), rad, m)
    box = (m, m, W - m - 1, H - m - 1)

    # violet bloom bleeding through the glass
    bloom = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bloom)
    bd.ellipse([W * 0.02, -H * 0.30, W * 0.98, H * 0.62], fill=(*ACCENT, 70))
    bd.ellipse([W * 0.42, H * 0.52, W * 1.10, H * 1.22], fill=(*ACCENT_LO, 40))
    bloom = bloom.filter(ImageFilter.GaussianBlur(34 * SS))
    img.alpha_composite(Image.composite(bloom, Image.new("RGBA", (W, H)), sheet))

    # contact shadow so the glass sits on the desktop
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        [box[0], box[1] + 5 * SS, box[2], box[3] + 5 * SS],
        radius=rad, fill=(2, 2, 9, 120))
    shadow = shadow.filter(ImageFilter.GaussianBlur(6 * SS))
    img.alpha_composite(shadow)

    # frosted sheet
    body = _vgrad(W, H, SHEET_TOP, SHEET_BOT).convert("RGBA")
    body.putalpha(sheet.point(lambda v: v * SHEET_ALPHA // 255))
    img.alpha_composite(body)

    # top-left sheen
    sheen = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sheen).ellipse(
        [m - W * 0.12, m - H * 0.58, W * 0.88, H * 0.40],
        fill=(255, 255, 255, 24))
    sheen = sheen.filter(ImageFilter.GaussianBlur(26 * SS))
    img.alpha_composite(Image.composite(sheen, Image.new("RGBA", (W, H)), sheet))

    # inner shade at the bottom edge
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(shade).rounded_rectangle(
        box, radius=rad, outline=(0, 0, 0, 90), width=max(2, int(7 * SS)))
    shade = shade.filter(ImageFilter.GaussianBlur(5 * SS))
    img.alpha_composite(Image.composite(shade, Image.new("RGBA", (W, H)), sheet))

    # lit rim, brightest along the top
    stroke = max(1, int(round(1.3 * SS)))
    om = _outline_mask((W, H), rad, m, stroke)
    rim = Image.new("RGBA", (W, H), (255, 255, 255, 255))
    rim.putalpha(ImageChops.multiply(om, _vg_alpha((W, H), 96, 30)))
    img.alpha_composite(rim)

    # crisp refraction line just inside the top edge
    line = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(line).rounded_rectangle(
        [m + stroke, m + stroke, W - m - 1 - stroke, H - m - 1 - stroke],
        radius=rad - stroke, outline=(255, 255, 255, 26),
        width=max(1, int(SS)))
    img.alpha_composite(Image.composite(line, Image.new("RGBA", (W, H)), sheet))

    return img


def warm_up() -> None:
    """Build the cached glass plates so the first shortcut is instant.

    Later file counts (~25 ms) and the focused card overlays (~10 ms) are left
    to first use: one dropped frame at most, against ~150 ms of startup work.
    """
    try:
        for w, h, radius, margin in (
                (PANEL_W, PANEL_H, PANEL_RADIUS, PANEL_MARGIN),
                (PROGRESS_W, PROGRESS_H, PROGRESS_RADIUS, PROGRESS_MARGIN),
                (STAGE_W, STAGE_H, STAGE_RADIUS, STAGE_MARGIN),
                (TOAST_W, TOAST_H, TOAST_RADIUS, TOAST_MARGIN)):
            _chrome(w, h, radius, margin)
        _panel_static(PANEL_W, PANEL_H, 0)
        _panel_static(PANEL_W, PANEL_H, 1)
        _font(26)
        _font(13)
    except Exception:  # pragma: no cover - warm-up is best effort
        pass


# ------------------------------------------------------------------- glyphs


def _glyph(draw: ImageDraw.ImageDraw, key: str, cx: float, cy: float,
           size: float, color) -> None:
    """Tiny line glyphs, all drawn inside a box of `size` centred on cx/cy."""
    h = size / 2
    lw = max(1, int(round(size * 0.105)))
    if key == "sparkle":
        _sparkle(draw, cx, cy, h, color)
        return
    if key == "layers":
        for dy in (-h * 0.45, h * 0.35):
            draw.rounded_rectangle(
                [cx - h * 0.78, cy + dy - h * 0.44,
                 cx + h * 0.78, cy + dy + h * 0.44],
                radius=h * 0.22, outline=color, width=lw)
        return
    if key == "photo":
        draw.rounded_rectangle(
            [cx - h * 0.9, cy - h * 0.72, cx + h * 0.9, cy + h * 0.72],
            radius=h * 0.25, outline=color, width=lw)
        draw.ellipse([cx + h * 0.16, cy - h * 0.48,
                      cx + h * 0.46, cy - h * 0.18], fill=color)
        draw.line([cx - h * 0.66, cy + h * 0.4, cx - h * 0.12, cy - h * 0.18,
                   cx + h * 0.26, cy + h * 0.24, cx + h * 0.62, cy - h * 0.06],
                  fill=color, width=lw, joint="curve")
        return
    if key == "globe":
        draw.ellipse([cx - h * 0.88, cy - h * 0.88,
                      cx + h * 0.88, cy + h * 0.88], outline=color, width=lw)
        draw.ellipse([cx - h * 0.40, cy - h * 0.88,
                      cx + h * 0.40, cy + h * 0.88], outline=color, width=lw)
        draw.line([cx - h * 0.84, cy, cx + h * 0.84, cy], fill=color, width=lw)
        return
    if key == "page":
        draw.line([cx - h * 0.55, cy - h * 0.85, cx + h * 0.2, cy - h * 0.85,
                   cx + h * 0.62, cy - h * 0.42, cx + h * 0.62, cy + h * 0.85,
                   cx - h * 0.55, cy + h * 0.85, cx - h * 0.55, cy - h * 0.85],
                  fill=color, width=lw, joint="curve")
        for i, wf in enumerate((0.48, 0.34, 0.42)):
            y = cy - h * 0.18 + i * h * 0.32
            draw.line([cx - h * 0.28, y, cx - h * 0.28 + h * 1.3 * wf, y],
                      fill=color, width=max(1, lw - 1))
        return
    if key == "icon":
        draw.rounded_rectangle(
            [cx - h * 0.85, cy - h * 0.85, cx + h * 0.85, cy + h * 0.85],
            radius=h * 0.32, outline=color, width=lw)
        draw.rounded_rectangle(
            [cx - h * 0.3, cy - h * 0.3, cx + h * 0.3, cy + h * 0.3],
            radius=h * 0.12, fill=color)
        return
    if key == "grid":
        step = h * 0.72
        for i in range(3):
            for j in range(3):
                x = cx + (j - 1) * step
                y = cy + (i - 1) * step
                draw.ellipse([x - lw * 0.9, y - lw * 0.9,
                              x + lw * 0.9, y + lw * 0.9], fill=color)
        return
    # printer
    draw.rounded_rectangle(
        [cx - h * 0.8, cy - h * 0.15, cx + h * 0.8, cy + h * 0.6],
        radius=h * 0.2, outline=color, width=lw)
    draw.line([cx - h * 0.42, cy - h * 0.15, cx - h * 0.42, cy - h * 0.85,
               cx + h * 0.42, cy - h * 0.85, cx + h * 0.42, cy - h * 0.15],
              fill=color, width=lw, joint="curve")


def _logo(img: Image.Image, cx: float, cy: float, r: float) -> None:
    """The Lustre mark: an accent ring, a dark core and a sparkle."""
    _ring_gradient(img, cx, cy, r * 0.58, r, ACCENT_HI, ACCENT_LO, alpha=255)
    d = ImageDraw.Draw(img)
    d.ellipse([cx - r * 0.56, cy - r * 0.56, cx + r * 0.56, cy + r * 0.56],
              fill=(15, 15, 23, 255))
    _sparkle(d, cx, cy, r * 0.42, (232, 225, 255, 255))


# -------------------------------------------------------------------- layout


def panel_layout(w: int = PANEL_W, h: int = PANEL_H) -> dict:
    """Geometry of the selection panel, in unscaled pixels."""
    m = PANEL_MARGIN
    x0 = m + 16
    x1 = w - m - 16
    header_top = m + 10
    grid_top = header_top + HEADER_H
    footer_cy = h - m - 16
    grid_bottom = footer_cy - 24
    rows = (len(OPTIONS) + GRID_COLS - 1) // GRID_COLS
    cw = (x1 - x0 - CARD_GAP * (GRID_COLS - 1)) // GRID_COLS
    ch = (grid_bottom - grid_top - CARD_GAP * (rows - 1)) // rows
    cards = []
    for i in range(len(OPTIONS)):
        row, col = divmod(i, GRID_COLS)
        cards.append((x0 + col * (cw + CARD_GAP),
                      grid_top + row * (ch + CARD_GAP), cw, ch))
    return {
        "cards": cards,
        "text": (x0 + 44, header_top + 26),
        "logo": (x0 + 15, header_top + 26),
        "close": (x1 - 26, header_top + 8, 26, 26),
        "divider": grid_top - 10,
        "footer": (x0, x1, footer_cy),
        "span": (x0, x1),
    }


def panel_hit(x: float, y: float, w: int = PANEL_W,
              h: int = PANEL_H) -> int | str:
    """Map a point to a visible row in the vertical action selector."""
    if x >= w - 58 and y < 76:
        return "close"
    row = int((y - 116) // 66)
    return row if 0 <= row < 5 else -1


# -------------------------------------------------------------------- cards


def _card(glyph: str, label: str, hint: str, cw: int, ch: int,
          focused: bool = False, pressed: bool = False) -> tuple[Image.Image, int]:
    """One glass card, rendered on a padded canvas so its glow can spill."""
    pad = int(round(18 * SS))
    W, H = cw + pad * 2, ch + pad * 2
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ox = oy = pad
    rad = int(round(15 * SS))
    box = (ox, oy, ox + cw - 1, oy + ch - 1)

    if focused:
        glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(glow).rounded_rectangle(
            box, radius=rad, fill=(*ACCENT, 96))
        glow = glow.filter(ImageFilter.GaussianBlur(8 * SS))
        img.alpha_composite(glow)

    mask = _rr_mask((cw, ch), rad, 0)
    top = CARD_BODY_TOP_ON if focused else CARD_BODY_TOP
    bot = CARD_BODY_BOT_ON if focused else CARD_BODY_BOT
    body = _vgrad(cw, ch, top[:3], bot[:3]).convert("RGBA")
    body.putalpha(ImageChops.multiply(_vg_alpha((cw, ch), top[3], bot[3]), mask))
    img.alpha_composite(body, (ox, oy))

    # glass sheen along the top of the card
    gloss = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    ImageDraw.Draw(gloss).ellipse(
        [-cw * 0.1, -ch * 0.9, cw * 1.1, ch * 0.72],
        fill=(255, 255, 255, 46 if focused else 20))
    gloss = gloss.filter(ImageFilter.GaussianBlur(7 * SS))
    img.alpha_composite(Image.composite(gloss, Image.new("RGBA", (cw, ch)), mask),
                        (ox, oy))

    stroke = max(1, int(round(1.2 * SS)))
    edge = Image.new("RGBA", (cw, ch),
                     (*(ACCENT_HI if focused else WHITE), 255))
    edge.putalpha(ImageChops.multiply(
        _outline_mask((cw, ch), rad, 0, stroke),
        _vg_alpha((cw, ch), 186 if focused else 58, 78 if focused else 26)))
    img.alpha_composite(edge, (ox, oy))

    if pressed:
        pressed_ring = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        ImageDraw.Draw(pressed_ring).rounded_rectangle(
            [3 * SS, 3 * SS, cw - 3 * SS, ch - 3 * SS],
            radius=rad - 2 * SS, outline=(*ACCENT_HI, 130),
            width=max(1, SS))
        img.alpha_composite(pressed_ring, (ox, oy))

    # glyph tile
    tile = int(round(30 * SS))
    tx = ox + int(round(14 * SS))
    ty = oy + (ch - tile) / 2
    tmask = _rr_mask((tile, tile), int(round(9 * SS)), 0)
    t_top = CARD_TILE_TOP_ON if focused else CARD_TILE_TOP
    t_bot = CARD_TILE_BOT_ON if focused else CARD_TILE_BOT
    tile_img = _vgrad(tile, tile, t_top[:3], t_bot[:3]).convert("RGBA")
    tile_img.putalpha(ImageChops.multiply(
        _vg_alpha((tile, tile), t_top[3], t_bot[3]), tmask))
    img.alpha_composite(tile_img, (int(tx), int(ty)))
    trim = Image.new("RGBA", (tile, tile), (255, 255, 255, 255))
    trim.putalpha(ImageChops.multiply(
        _outline_mask((tile, tile), int(round(9 * SS)), 0, max(1, SS)),
        _vg_alpha((tile, tile), 130 if focused else 70, 24)))
    img.alpha_composite(trim, (int(tx), int(ty)))

    draw = ImageDraw.Draw(img)
    _glyph(draw, glyph, tx + tile / 2, ty + tile / 2, tile * 0.46,
           (*(WHITE if focused else (233, 231, 245)), 250))

    text_x = tx + tile + 12 * SS
    room = cw - (text_x - ox) - 12 * SS
    label_px = _fit(label, room, int(round(12.6 * SS)))
    draw.text((text_x, oy + ch * 0.40), label, font=_font(label_px),
              fill=WHITE if focused else TEXT, anchor="lm")
    hint_px = _fit(hint, room, int(round(8.8 * SS)))
    draw.text((text_x, oy + ch * 0.68), hint, font=_font(hint_px),
              fill=(*_blend(TEXT_DIM, ACCENT_HI, 0.9), 255) if focused
              else TEXT_DIM, anchor="lm")

    return img, pad


# -------------------------------------------------------------------- panel


@lru_cache(maxsize=48)
def _card_sprite(glyph: str, label: str, hint: str, cw: int, ch: int,
                 focused: bool, pressed: bool) -> tuple[Image.Image, int]:
    return _card(glyph, label, hint, cw, ch, focused, pressed)


@lru_cache(maxsize=6)
def _panel_static(w: int, h: int, count: int) -> Image.Image:
    """Everything that does not change while the mouse moves: 1x, cached."""
    W, H = w * SS, h * SS
    img = _chrome(w, h, PANEL_RADIUS, PANEL_MARGIN).copy()
    draw = ImageDraw.Draw(img)
    layout = panel_layout(w, h)

    # header
    lx, ly = layout["logo"]
    _logo(img, lx * SS, ly * SS, 15 * SS)
    draw = ImageDraw.Draw(img)
    tx, ty = layout["text"]
    draw.text((tx * SS, (ty - 8) * SS), "Lustre",
              font=_font(int(round(15.5 * SS))), fill=TEXT, anchor="lm")
    if count:
        sub = f"{count} image{'s' if count != 1 else ''} ready"
    else:
        sub = "Choose an action"
    draw.text((tx * SS, (ty + 10) * SS), sub,
              font=_font(int(round(9.2 * SS))), fill=TEXT_DIM, anchor="lm")

    # close chip
    ccx, ccy, ccw, cch = layout["close"]
    cx, cy = (ccx + ccw / 2) * SS, (ccy + cch / 2) * SS
    r = ccw / 2 * SS
    chip = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(chip).ellipse([cx - r, cy - r, cx + r, cy + r],
                                 fill=(255, 255, 255, 16),
                                 outline=(255, 255, 255, 34),
                                 width=max(1, SS))
    img.alpha_composite(chip)
    draw = ImageDraw.Draw(img)
    k = r * 0.36
    draw.line([cx - k, cy - k, cx + k, cy + k], fill=(214, 211, 232, 235),
              width=max(1, int(round(1.4 * SS))))
    draw.line([cx - k, cy + k, cx + k, cy - k], fill=(214, 211, 232, 235),
              width=max(1, int(round(1.4 * SS))))

    # divider
    x0, x1 = layout["span"]
    dy = layout["divider"] * SS
    draw.line([x0 * SS, dy, x1 * SS, dy], fill=(255, 255, 255, 24),
              width=max(1, SS))

    # cards (drawn idle here; the focus bloom is a cached overlay)
    for i, (rx, ry, rw, rh) in enumerate(layout["cards"]):
        _key, label, hint, glyph = OPTIONS[i]
        sprite, pad = _card_sprite(glyph, label, hint, rw * SS, rh * SS,
                                   False, False)
        img.alpha_composite(sprite, (rx * SS - pad, ry * SS - pad))

    # footer
    fx0, fx1, fy = layout["footer"]
    draw = ImageDraw.Draw(img)
    draw.text((fx0 * SS, fy * SS), "Arrows to move   ·   Enter to run",
              font=_font(int(round(8.6 * SS))), fill=(152, 149, 176, 255),
              anchor="lm")
    draw.text((fx1 * SS, fy * SS), "Esc to close",
              font=_font(int(round(8.6 * SS))), fill=(152, 149, 176, 255),
              anchor="rm")

    return img.resize((w, h), Image.Resampling.LANCZOS)


@lru_cache(maxsize=40)
def _overlay(w: int, h: int, index: int,
             pressed: bool) -> tuple[Image.Image, tuple[int, int]]:
    """The focused card alone, at 1x, ready to drop on the static panel."""
    layout = panel_layout(w, h)
    rx, ry, rw, rh = layout["cards"][index]
    _key, label, hint, glyph = OPTIONS[index]
    sprite, pad = _card_sprite(glyph, label, hint, rw * SS, rh * SS,
                               True, pressed)
    small = sprite.resize((sprite.width // SS, sprite.height // SS),
                          Image.Resampling.LANCZOS)
    return small, (rx - pad // SS, ry - pad // SS)


def render_panel(w: int = PANEL_W, h: int = PANEL_H, count: int = 0,
                 hover: int = -1, focus: float = 1.0,
                 pressed: bool = False) -> Image.Image:
    """Vertical, scroll-driven action list inspired by a glowing text carousel."""
    selected = max(0, min(len(OPTIONS) - 1, int(hover))) if hover >= 0 else 0
    W, H = w * SS, h * SS
    img = _chrome(w, h, PANEL_RADIUS, PANEL_MARGIN).copy()
    draw = ImageDraw.Draw(img)
    x0 = 48 * SS
    draw.text((x0, 48 * SS), "LUSTRE", font=_font(10 * SS),
              fill=(*ACCENT_HI, 255), anchor="lm")
    draw.text((x0, 72 * SS), "CHOOSE AN ACTION", font=_font(16 * SS),
              fill=TEXT, anchor="lm")
    draw.text((W - 44 * SS, 54 * SS), f"{selected + 1:02d} / {len(OPTIONS):02d}",
              font=_font(8 * SS), fill=TEXT_DIM, anchor="rm")
    draw.line((42 * SS, 91 * SS, W - 42 * SS, 91 * SS),
              fill=(255, 255, 255, 30), width=SS)
    row_h, center_y = 66 * SS, 260 * SS
    for offset in (-2, -1, 0, 1, 2):
        index = (selected + offset) % len(OPTIONS)
        key, label, hint, glyph = OPTIONS[index]
        y = center_y + offset * row_h
        active = offset == 0
        inset = (28 if active else 42 + abs(offset) * 5) * SS
        left, right = inset, W - inset
        if active:
            glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ImageDraw.Draw(glow).rounded_rectangle(
                (left, y - 26 * SS, right, y + 26 * SS),
                radius=17 * SS, fill=(*ACCENT, 44))
            img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(14 * SS)))
            draw = ImageDraw.Draw(img)
            draw.rounded_rectangle((left, y - 26 * SS, right, y + 26 * SS),
                radius=17 * SS, fill=(90, 76, 146, 112),
                outline=(190, 174, 255, 115), width=SS)
            icon_color, text_color = ACCENT_HI, WHITE
            hint_color = (218, 211, 240, 255)
        else:
            dim = max(80, 220 - abs(offset) * 42)
            icon_color = (*TEXT_DIM, dim)
            text_color = (*TEXT_SOFT, dim)
            hint_color = (*TEXT_DIM, max(65, dim - 35))
        icon_x = left + 27 * SS
        _glyph(draw, glyph, icon_x, y, 22 * SS, icon_color)
        text_x = left + 54 * SS
        title_size = _fit(label, right - text_x - 22 * SS, 13 * SS, 9 * SS)
        if active:
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ImageDraw.Draw(layer).text((text_x, y - 7 * SS), label,
                font=_font(title_size), fill=(255, 255, 255, 170), anchor="lm")
            img.alpha_composite(layer.filter(ImageFilter.GaussianBlur(4 * SS)))
            draw = ImageDraw.Draw(img)
        draw.text((text_x, y - 7 * SS), label, font=_font(title_size),
                  fill=text_color, anchor="lm")
        draw.text((text_x, y + 13 * SS), hint, font=_font(8 * SS),
                  fill=hint_color, anchor="lm")
        if active:
            px, py = left - 12 * SS, y
            draw.polygon([(px - 4 * SS, py - 6 * SS),
                          (px - 4 * SS, py + 6 * SS),
                          (px + 6 * SS, py)], fill=ACCENT_HI)
    draw = ImageDraw.Draw(img)
    draw.line((42 * SS, 438 * SS, W - 42 * SS, 438 * SS),
              fill=(255, 255, 255, 28), width=SS)
    draw.text((W / 2, 456 * SS),
              f"{count} SELECTED  ·  SCROLL TO MOVE  ·  RELEASE TO RUN",
              font=_font(7 * SS), fill=TEXT_DIM, anchor="mm")
    return img.resize((w, h), Image.Resampling.LANCZOS)


# ----------------------------------------------------------------- progress


def _status_pill(img: Image.Image, right: float, cy: float, text: str,
                 color: tuple) -> None:
    draw = ImageDraw.Draw(img)
    font = _font(int(round(8.6 * SS)))
    tw = draw.textlength(text, font=font)
    height = 20 * SS
    width = tw + 34 * SS
    left = right - width
    pad = 3 * SS
    pw, ph = int(width + pad * 2), int(height + pad * 2)
    layer = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(
        [pad, pad, pw - pad - 1, ph - pad - 1], radius=height / 2,
        fill=(*color, 30), outline=(*color, 84), width=max(1, SS))
    img.alpha_composite(layer, (int(left - pad), int(cy - height / 2 - pad)))
    draw = ImageDraw.Draw(img)
    dot = left + 11 * SS
    draw.ellipse([dot - 2.6 * SS, cy - 2.6 * SS, dot + 2.6 * SS, cy + 2.6 * SS],
                 fill=(*color, 245))
    draw.text((left + 20 * SS, cy), text, font=font,
              fill=_blend(TEXT, color, 0.35), anchor="lm")


def render_progress(w: int = PROGRESS_W, h: int = PROGRESS_H, pct: float = 0.0,
                    stage: str = "", detail: str = "", state: str = "running",
                    action: str = "", foot: str = "",
                    phase: float = 0.0) -> Image.Image:
    """Processing card: a liquid ring over real progress, never a guess."""
    W = w * SS
    pct = _clamp(float(pct or 0.0), 0.0, 100.0)
    color, color_hi = STATE_COLORS.get(state, STATE_COLORS["running"])
    img = _chrome(w, h, PROGRESS_RADIUS, PROGRESS_MARGIN).copy()
    draw = ImageDraw.Draw(img)
    x0 = int(round(36 * SS))
    x1 = W - int(round(36 * SS))

    # header
    draw.text((x0, int(round(40 * SS))), action or "Processing",
              font=_font(int(round(12.4 * SS))), fill=TEXT, anchor="lm")
    _status_pill(img, x1, int(round(40 * SS)),
                 STATE_WORDS.get(state, STATE_WORDS["running"]), color)

    # ring — drawn on a small canvas so the sheen animation stays cheap
    cx, cy = W / 2, 128 * SS
    r, stroke = 52 * SS, 10 * SS
    span = int(round(2 * (r + stroke * 2)))
    rc = span / 2
    ring = Image.new("RGBA", (span, span), (0, 0, 0, 0))
    ImageDraw.Draw(ring).ellipse(
        [rc - r + stroke / 2, rc - r + stroke / 2,
         rc + r - stroke / 2, rc + r - stroke / 2],
        fill=(255, 255, 255, 7), outline=(255, 255, 255, 20),
        width=max(1, SS))
    track = Image.new("RGBA", (span, span), (255, 255, 255, 255))
    track.putalpha(_ring_mask(span, span, rc, rc, r, stroke).point(
        lambda v: v * 26 // 255))
    ring.alpha_composite(track)

    if pct > 0.4:
        stop = -90 + 360 * pct / 100.0
        arc = _arc_layer(span, span, rc, rc, r, stroke, -90, stop,
                         color, color_hi)
        ring.alpha_composite(arc.copy().filter(ImageFilter.GaussianBlur(6 * SS)))
        ring.alpha_composite(arc)
    elif state == "running":
        # a single bead, so a job that has not reported yet still reads as live
        ring.alpha_composite(_arc_layer(span, span, rc, rc, r, stroke,
                                        -95, -90, color, color_hi))

    if state == "running":
        start = (phase * 58.0) % 360 - 90
        ring.alpha_composite(_arc_layer(span, span, rc, rc, r, stroke,
                                        start, start + 44, WHITE, WHITE,
                                        alpha=34))

    img.alpha_composite(ring, (int(round(cx - rc)), int(round(cy - rc))))

    draw = ImageDraw.Draw(img)
    if state == "done":
        _check(draw, cx, cy, 34 * SS, color)
    elif state == "error":
        bar = 26 * SS
        draw.line([cx, cy - bar * 0.62, cx, cy + bar * 0.16],
                  fill=(*color_hi, 255), width=max(2, int(round(3.2 * SS))))
        draw.ellipse([cx - 2.2 * SS, cy + bar * 0.42,
                      cx + 2.2 * SS, cy + bar * 0.86], fill=(*color_hi, 255))
    else:
        label = f"{pct:.0f}%"
        font = _font(int(round(27 * SS)))
        draw.text((cx, cy + 1 * SS), label, font=font, fill=TEXT, anchor="mm")
        _spaced(draw, cx, cy + 26 * SS, "WORKING",
                _font(int(round(6.6 * SS))), (*color_hi, 200), 3.0 * SS)

    if stage:
        draw.text((cx, 208 * SS), stage, font=_font(int(round(10.8 * SS))),
                  fill=TEXT_SOFT, anchor="mm")
    if detail:
        draw.text((cx, 226 * SS), detail, font=_font(int(round(8.6 * SS))),
                  fill=TEXT_DIM, anchor="mm")

    # real progress echoed as a liquid track
    ty = 256 * SS
    th = 5 * SS
    bar_h = int(round(th))
    bar = Image.new("RGBA", (int(x1 - x0) + 1, bar_h + 1), (0, 0, 0, 0))
    ImageDraw.Draw(bar).rounded_rectangle(
        [0, 0, bar.width - 1, bar_h], radius=th / 2,
        fill=(255, 255, 255, 22))
    img.alpha_composite(bar, (int(x0), int(ty)))
    if pct > 0.4:
        fill_w = max(bar_h + 1, int(round((x1 - x0) * pct / 100.0)))
        seg = Image.new("RGBA", (fill_w, bar_h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(seg)
        sd.rounded_rectangle([0, 0, fill_w - 1, bar_h - 1], radius=bar_h / 2,
                             fill=(*color, 255))
        sd.line([bar_h / 2, 1, fill_w - bar_h / 2, 1],
                fill=(*color_hi, 110), width=max(1, SS))
        img.alpha_composite(seg, (int(x0), int(ty)))
        dot_size = int(th * 4) + 2
        dot = Image.new("RGBA", (dot_size, dot_size), (0, 0, 0, 0))
        ImageDraw.Draw(dot).ellipse([2, 2, dot_size - 3, dot_size - 3],
                                    fill=(*color_hi, 210))
        dot = dot.filter(ImageFilter.GaussianBlur(2 * SS))
        img.alpha_composite(dot, (int(x0 + fill_w - dot_size / 2),
                                  int(ty + th / 2 - dot_size / 2)))

    if foot:
        draw.text((cx, 282 * SS), foot, font=_font(int(round(8.4 * SS))),
                  fill=(126, 123, 150, 255), anchor="mm")

    return img.resize((w, h), Image.Resampling.LANCZOS)


def _check(draw: ImageDraw.ImageDraw, cx: float, cy: float, size: float,
           color: tuple) -> None:
    h = size / 2
    draw.line([cx - h * 0.78, cy + h * 0.06, cx - h * 0.18, cy + h * 0.62,
               cx + h * 0.84, cy - h * 0.58],
              fill=(*color, 255), width=max(2, int(round(size * 0.11))),
              joint="curve")


# -------------------------------------------------------------------- stage


def render_stage(w: int = STAGE_W, h: int = STAGE_H, hover: bool = False,
                 sub: str | None = None) -> Image.Image:
    """The compact idle pill that lives at the edge of the screen."""
    W, H = w * SS, h * SS
    m = STAGE_MARGIN * SS
    img = _chrome(w, h, STAGE_RADIUS, STAGE_MARGIN).copy()
    draw = ImageDraw.Draw(img)
    cy = H / 2

    if hover:
        glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        gd.rounded_rectangle([m, m, W - m, H - m],
                             radius=STAGE_RADIUS * SS, fill=(*ACCENT, 34))
        gd.ellipse([-W * 0.05, -H * 0.5, W * 0.52, H * 1.5],
                   fill=(*ACCENT, 60))
        glow = glow.filter(ImageFilter.GaussianBlur(9 * SS))
        img.alpha_composite(Image.composite(
            glow, Image.new("RGBA", (W, H)),
            _rr_mask((W, H), STAGE_RADIUS * SS, m)))
        draw = ImageDraw.Draw(img)

    _logo(img, 30 * SS, cy, 11 * SS)
    draw = ImageDraw.Draw(img)
    draw.text((50 * SS, cy - 7 * SS), "Lustre",
              font=_font(int(round(11.8 * SS))), fill=TEXT, anchor="lm")
    label = sub if sub is not None else ("Open menu" if hover else "Drop files")
    draw.text((50 * SS, cy + 9 * SS), label,
              font=_font(int(round(8.8 * SS))),
              fill=(ACCENT_HI if hover else TEXT_DIM), anchor="lm")

    hx = W - 18 * SS
    for i, a in enumerate((120, 190, 255)):
        draw.ellipse([hx - 1.5 * SS, cy + (i - 1) * 4.2 * SS - 1.5 * SS,
                      hx + 1.5 * SS, cy + (i - 1) * 4.2 * SS + 1.5 * SS],
                     fill=(196, 190, 226, a))

    return img.resize((w, h), Image.Resampling.LANCZOS)


# -------------------------------------------------------------------- toast


def render_toast(w: int = TOAST_W, h: int = TOAST_H, title: str = "",
                 sub: str = "", kind: str = "ok",
                 hover: bool = False) -> Image.Image:
    """Result toast — click it to open the folder the files landed in."""
    W, H = w * SS, h * SS
    img = _chrome(w, h, TOAST_RADIUS, TOAST_MARGIN).copy()
    color, color_hi = (ROSE, ROSE_HI) if kind == "error" else (ACCENT, ACCENT_HI)

    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([-W * 0.14, -H * 0.6, W * 0.42, H * 1.6],
                                 fill=(*color, 96 if hover else 66))
    glow = glow.filter(ImageFilter.GaussianBlur(16 * SS))
    img.alpha_composite(Image.composite(
        glow, Image.new("RGBA", (W, H)),
        _rr_mask((W, H), TOAST_RADIUS * SS, TOAST_MARGIN * SS)))

    ix, iy, ir = 38 * SS, H / 2, 16 * SS
    halo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(halo).ellipse([ix - ir, iy - ir, ix + ir, iy + ir],
                                 fill=(*color, 235))
    img.alpha_composite(halo)
    draw = ImageDraw.Draw(img)
    if kind == "error":
        draw.line([ix, iy - 6.5 * SS, ix, iy + 2 * SS],
                  fill=(255, 255, 255, 250), width=max(2, int(2.6 * SS)))
        draw.ellipse([ix - 1.5 * SS, iy + 5.4 * SS, ix + 1.5 * SS, iy + 8.4 * SS],
                     fill=(255, 255, 255, 250))
    else:
        _check(draw, ix, iy, 15 * SS, (255, 255, 255))

    draw.text((64 * SS, H / 2 - 9 * SS), title,
              font=_font(int(round(11.8 * SS))), fill=TEXT, anchor="lm")
    draw.text((64 * SS, H / 2 + 9 * SS), sub,
              font=_font(int(round(8.8 * SS))), fill=TEXT_DIM, anchor="lm")

    ax = W - 26 * SS
    draw.line([ax - 3 * SS, H / 2 - 5 * SS, ax + 2 * SS, H / 2,
               ax - 3 * SS, H / 2 + 5 * SS],
              fill=(*color_hi, 225), width=max(1, int(1.6 * SS)), joint="curve")

    if hover:
        om = _outline_mask((W, H), TOAST_RADIUS * SS, TOAST_MARGIN * SS,
                           max(1, int(1.4 * SS)))
        rim = Image.new("RGBA", (W, H), (*color, 255))
        rim.putalpha(ImageChops.multiply(om, _vg_alpha((W, H), 150, 90)))
        img.alpha_composite(rim)

    return img.resize((w, h), Image.Resampling.LANCZOS)


# ---------------------------------------------------------------- tray icon


def make_tray_icon(path: Path) -> None:
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    cx = cy = size / 2
    draw = ImageDraw.Draw(img)
    draw.ellipse([cx - 124, cy - 124, cx + 124, cy + 124], fill=(19, 19, 29, 255))
    _ring_gradient(img, cx, cy, 84, 118, ACCENT_HI, ACCENT_LO, alpha=255)
    draw = ImageDraw.Draw(img)
    draw.ellipse([cx - 78, cy - 78, cx + 78, cy + 78], fill=(13, 13, 20, 255))
    _sparkle(draw, cx, cy, 52, (232, 225, 255, 255))
    draw.ellipse([cx - 124, cy - 124, cx + 124, cy + 124],
                 outline=(255, 255, 255, 46), width=4)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64),
                          (128, 128), (256, 256)])


# Radial wheel renderer replaces the former card-sheet menu.
def panel_hit(x: float, y: float, w: int = PANEL_W, h: int = PANEL_H) -> int | str:
    cx, cy = w / 2, h / 2
    dx, dy = x - cx, y - cy
    radius = math.hypot(dx, dy)
    if radius < 78:
        return "close"
    if radius > min(w, h) * 0.47:
        return -1
    angle = (math.degrees(math.atan2(dy, dx)) + 90) % 360
    return int(angle // 45) % len(OPTIONS)


def render_panel(w: int = PANEL_W, h: int = PANEL_H, count: int = 0,
                 hover: int = -1, focus: float = 1.0,
                 pressed: bool = False) -> Image.Image:
    scale = SS
    W, H = w * scale, h * scale
    cx, cy = W // 2, H // 2
    outer, inner = int(min(W, H) * .465), 82 * scale
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    halo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(halo).ellipse((cx-outer-12*scale, cy-outer-12*scale,
                                  cx+outer+12*scale, cy+outer+12*scale),
                                 fill=(110, 91, 196, 32))
    img.alpha_composite(halo.filter(ImageFilter.GaussianBlur(18*scale)))
    draw = ImageDraw.Draw(img)
    draw.ellipse((cx-outer, cy-outer, cx+outer, cy+outer),
                 fill=(19, 19, 31, 247), outline=(181, 170, 226, 105), width=2*scale)
    r0, r1 = inner + 3*scale, outer - 8*scale
    for i, (key, label, hint, glyph) in enumerate(OPTIONS):
        angle = -90 + i*45
        start, end = angle-22.5, angle+22.5
        color = (103, 84, 192, 250) if i == hover else (43, 42, 61, 238)
        draw.pieslice((cx-r1, cy-r1, cx+r1, cy+r1), start=start, end=end, fill=color)
        a = math.radians(start)
        draw.line((cx+math.cos(a)*r0, cy+math.sin(a)*r0,
                   cx+math.cos(a)*r1, cy+math.sin(a)*r1),
                  fill=(7, 8, 16, 245), width=3*scale)
        mid = math.radians(angle)
        tx, ty = cx+math.cos(mid)*(r0+r1)/2, cy+math.sin(mid)*(r0+r1)/2
        title = "REMOVE BG" if key == "cutout" else label.upper()
        draw.text((tx, ty-7*scale), title,
                  font=_font((11 if len(title)>7 else 16)*scale),
                  fill=(250, 248, 255, 255), anchor="mm")
        draw.text((tx, ty+12*scale), hint,
                  font=_font(8*scale), fill=(188, 184, 208, 255), anchor="mm")
    draw.ellipse((cx-inner, cy-inner, cx+inner, cy+inner),
                 fill=(30, 17, 31, 255), outline=(218, 119, 160, 220), width=2*scale)
    draw.text((cx, cy-10*scale), "LUSTRE", font=_font(15*scale),
              fill=(249, 243, 252, 255), anchor="mm")
    draw.text((cx, cy+12*scale), "RELEASE TO RUN", font=_font(8*scale),
              fill=(235, 162, 188, 255), anchor="mm")
    if count:
        draw.text((cx, cy+30*scale), f"{count} IMAGE{'S' if count != 1 else ''}",
                  font=_font(7*scale), fill=(174, 167, 191, 255), anchor="mm")
    draw.ellipse((cx-outer+2*scale, cy-outer+2*scale,
                  cx+outer-2*scale, cy+outer-2*scale),
                 outline=(190, 181, 231, 105), width=scale)
    return img.resize((w, h), Image.Resampling.LANCZOS)
