"""
Lustre visual renderer — glossy, anti-aliased glass drawn with Pillow.

The donut, progress disc, stage pill and toast are rendered as images at 2x
and downsampled, then shown in borderless Tk windows clipped to a circle or
rounded rectangle. That gives smooth Apple-style edges without a browser.
"""

from __future__ import annotations

import math
import os
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

# ------------------------------------------------------------------ palette

INK = (9, 9, 13)
WHITE = (255, 255, 255)
TEXT = (245, 245, 251)
DIM = (160, 160, 180)
ACCENT = (124, 106, 255)
ACCENT_LIGHT = (198, 184, 255)
RED = (255, 108, 130)
RED_DIM = (190, 76, 96)

DISC_TOP = (30, 30, 43)
DISC_BOT = (13, 13, 19)
WEDGE_TOP = (48, 48, 66)
WEDGE_BOT = (27, 27, 39)
HOVER_TOP = (140, 120, 255)
HOVER_BOT = (78, 56, 224)

FONT_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
_FONTS = {
    "regular": FONT_DIR / "segoeui.ttf",
    "semibold": FONT_DIR / "seguisb.ttf",
    "bold": FONT_DIR / "segoeuib.ttf",
    "light": FONT_DIR / "segoeuil.ttf",
}

OPTIONS = [
    # key, big label, small label
    ("cutout", "REMOVE BG", "AI cutout"),
    ("png", "PNG", "Lossless"),
    ("jpg", "JPG", "Compact"),
    ("webp", "WEBP", "Modern"),
    ("pdf", "PDF", "Document"),
    ("ico", "ICO", "App icon"),
    ("bmp", "BMP", "Legacy"),
    ("tiff", "TIFF", "Print"),
]


def _font(size: float, weight: str = "regular") -> ImageFont.FreeTypeFont:
    path = _FONTS.get(weight, _FONTS["regular"])
    if not path.is_file():
        path = _FONTS["regular"]
    return ImageFont.truetype(str(path), max(6, int(round(size))))


@lru_cache(maxsize=48)
def _vgrad(w: int, h: int, top: tuple, bottom: tuple) -> Image.Image:
    grad = Image.new("RGB", (1, h))
    px = grad.load()
    for y in range(h):
        t = y / max(1, h - 1)
        px[0, y] = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
    return grad.resize((w, h), Image.Resampling.BILINEAR)


def _blend(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(len(a)))


def _alpha(color, a):
    return (color[0], color[1], color[2], int(a))


def _spaced(draw, cx, y, text, font, fill, spacing):
    widths = [draw.textlength(ch, font=font) for ch in text]
    total = sum(widths) + spacing * (len(text) - 1)
    x = cx - total / 2
    for ch, w in zip(text, widths):
        draw.text((x, y), ch, font=font, fill=fill, anchor="lm")
        x += w + spacing


def _sparkle(draw, cx, cy, r, fill):
    pts = []
    for i in range(8):
        ang = math.radians(-90 + i * 45)
        rad = r if i % 2 == 0 else r * 0.30
        pts.append((cx + math.cos(ang) * rad, cy + math.sin(ang) * rad))
    draw.polygon(pts, fill=fill)


def _ring_gradient(img: Image.Image, cx, cy, r_in, r_out, top, bottom, start=0, end=360,
                   width=None, alpha=255):
    """Draw a smooth radial-band gradient ring by painting many short arcs."""
    w = width or (r_out - r_in)
    r = (r_in + r_out) / 2
    steps = max(48, int(abs(end - start) * 1.6))
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for i in range(steps):
        t = i / max(1, steps - 1)
        a0 = start + (end - start) * t
        a1 = start + (end - start) * (t + 1.0 / steps) + 0.5
        col = _blend(top, bottom, t)
        d.arc([cx - r, cy - r, cx + r, cy + r], a0, a1,
              fill=_alpha(col, alpha), width=max(1, int(w)))
    img.alpha_composite(layer)


# ------------------------------------------------------------------- donut

def render_donut(size: int, options=OPTIONS, count: int = 1, hover: int = -1,
                 center_hover: bool = False) -> Image.Image:
    ss = 2
    S = size * ss
    cx = cy = S / 2
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    disc_r = S / 2 - 2 * ss
    ring_out = disc_r - 16 * ss
    ring_in = S * 0.196
    gap = 1.7

    # ---- base disc -------------------------------------------------------
    disc = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).ellipse([cx - disc_r, cy - disc_r, cx + disc_r, cy + disc_r], fill=255)
    disc.paste(_vgrad(S, S, DISC_TOP, DISC_BOT), (0, 0), mask)

    # soft top sheen
    sheen = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sheen)
    sd.ellipse([cx - disc_r * .85, cy - disc_r * 1.02, cx + disc_r * .85, cy + disc_r * .10],
               fill=(255, 255, 255, 16))
    sheen = sheen.filter(ImageFilter.GaussianBlur(18 * ss))
    disc.alpha_composite(Image.composite(sheen, Image.new("RGBA", (S, S)), mask))
    img.alpha_composite(disc)

    # ---- wedges ----------------------------------------------------------
    base_grad = _vgrad(S, S, WEDGE_TOP, WEDGE_BOT).convert("RGBA")
    hover_grad = _vgrad(S, S, HOVER_TOP, HOVER_BOT).convert("RGBA")
    n = len(options)
    step = 360 / n
    labels = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ld = ImageDraw.Draw(labels)

    for i, (key, big, small) in enumerate(options):
        start = -90 - step / 2 + i * step + gap / 2
        end = -90 - step / 2 + (i + 1) * step - gap / 2
        m = Image.new("L", (S, S), 0)
        md = ImageDraw.Draw(m)
        md.pieslice([cx - ring_out, cy - ring_out, cx + ring_out, cy + ring_out],
                    start, end, fill=255)
        md.ellipse([cx - ring_in, cy - ring_in, cx + ring_in, cy + ring_in], fill=0)

        if i == hover:
            img.paste(hover_grad, (0, 0), m)
            # glossy top highlight inside the active wedge
            gloss = Image.new("RGBA", (S, S), (0, 0, 0, 0))
            gd = ImageDraw.Draw(gloss)
            gd.ellipse([cx - ring_out * .9, cy - ring_out * 1.15,
                        cx + ring_out * .9, cy + ring_out * .35],
                       fill=(255, 255, 255, 68))
            gloss = gloss.filter(ImageFilter.GaussianBlur(22 * ss))
            img.alpha_composite(Image.composite(gloss, Image.new("RGBA", (S, S)), m))
            # crisp lit rim
            rim = Image.new("RGBA", (S, S), (0, 0, 0, 0))
            rd = ImageDraw.Draw(rim)
            rd.arc([cx - ring_out, cy - ring_out, cx + ring_out, cy + ring_out],
                   start, end, fill=(255, 255, 255, 120), width=2 * ss)
            rd.arc([cx - ring_in, cy - ring_in, cx + ring_in, cy + ring_in],
                   start, end, fill=(255, 255, 255, 55), width=2 * ss)
            img.alpha_composite(rim)
        else:
            img.paste(base_grad, (0, 0), m)

        # labels (drawn later, on a separate layer)
        ang = math.radians(-90 + i * step)
        lr = ring_in + (ring_out - ring_in) * 0.52
        lx = cx + math.cos(ang) * lr
        ly = cy + math.sin(ang) * lr
        active = i == hover
        big_size = 17.0 if key == "cutout" else 23.0
        if key == "cutout":
            big_size = 15.0
        f_big = _font(big_size * ss, "semibold")
        f_small = _font(9.4 * ss, "regular")
        ld.text((lx, ly - 5 * ss), big, font=f_big,
                fill=WHITE if active else TEXT, anchor="mm")
        ld.text((lx, ly + 15 * ss), small, font=f_small,
                fill=(255, 255, 255, 225) if active else (182, 182, 202),
                anchor="mm")

    # ---- separators: dark radial hairlines -------------------------------
    sep = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sep)
    for i in range(n):
        a = math.radians(-90 - step / 2 + i * step)
        x0, y0 = cx + math.cos(a) * ring_in, cy + math.sin(a) * ring_in
        x1, y1 = cx + math.cos(a) * ring_out, cy + math.sin(a) * ring_out
        sd.line([x0, y0, x1, y1], fill=(5, 5, 8, 150), width=max(1, int(1.2 * ss)))
    img.alpha_composite(sep)

    # outer + inner rim definition
    rim = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rim)
    rd.arc([cx - ring_out, cy - ring_out, cx + ring_out, cy + ring_out],
           0, 360, fill=(255, 255, 255, 34), width=max(1, int(1.1 * ss)))
    rd.arc([cx - ring_in, cy - ring_in, cx + ring_in, cy + ring_in],
           0, 360, fill=(255, 255, 255, 24), width=max(1, int(1.1 * ss)))
    img.alpha_composite(rim)

    # ---- centre ----------------------------------------------------------
    center = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    cm = Image.new("L", (S, S), 0)
    ImageDraw.Draw(cm).ellipse([cx - ring_in, cy - ring_in, cx + ring_in, cy + ring_in],
                               fill=255)
    if center_hover:
        center.paste(_vgrad(S, S, (54, 23, 33), (24, 12, 17)), (0, 0), cm)
    else:
        center.paste(_vgrad(S, S, (27, 27, 38), (12, 12, 18)), (0, 0), cm)

    # inner shadow
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    sd.ellipse([cx - ring_in + 3 * ss, cy - ring_in + 3 * ss,
                cx + ring_in - 3 * ss, cy + ring_in - 3 * ss],
               outline=(0, 0, 0, 120), width=7 * ss)
    sh = sh.filter(ImageFilter.GaussianBlur(6 * ss))
    center.alpha_composite(Image.composite(sh, Image.new("RGBA", (S, S)), cm))
    img.alpha_composite(center)

    # centre border
    cb = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    cd = ImageDraw.Draw(cb)
    cd.ellipse([cx - ring_in, cy - ring_in, cx + ring_in, cy + ring_in],
               outline=(255, 108, 130, 150) if center_hover else (255, 255, 255, 30),
               width=max(1, int(1.3 * ss)))
    img.alpha_composite(cb)

    # ---- centre text -----------------------------------------------------
    txt = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    td = ImageDraw.Draw(txt)
    if center_hover:
        td.text((cx, cy - 10 * ss), "CANCEL", font=_font(17 * ss, "semibold"),
                fill=(255, 148, 164), anchor="mm")
        td.text((cx, cy + 15 * ss), "click to close", font=_font(8.8 * ss),
                fill=(220, 140, 152), anchor="mm")
    else:
        _spaced(td, cx, cy - 56 * ss, "LUSTRE", _font(7.2 * ss, "semibold"),
                (150, 136, 255, 220), 3.4 * ss)
        word = f"{count} FILE" + ("S" if count != 1 else "")
        td.text((cx, cy - 10 * ss), word, font=_font(24 * ss, "semibold"),
                fill=TEXT, anchor="mm")
        td.text((cx, cy + 20 * ss),
                "click centre to cancel" if count else "pick a format",
                font=_font(8.7 * ss), fill=(158, 158, 178), anchor="mm")
    img.alpha_composite(txt)
    img.alpha_composite(labels)

    # ---- final vignette + outer rim -------------------------------------
    rad = Image.radial_gradient("L").resize((S, S), Image.Resampling.BILINEAR)
    dark = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    dark.putalpha(rad.point(lambda v: int(v * 0.22)))
    img.alpha_composite(Image.composite(dark, Image.new("RGBA", (S, S)), mask))

    edge = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ed = ImageDraw.Draw(edge)
    ed.arc([cx - disc_r + ss, cy - disc_r + ss, cx + disc_r - ss, cy + disc_r - ss],
           0, 360, fill=(255, 255, 255, 38), width=max(1, int(1.4 * ss)))
    img.alpha_composite(edge)

    return img.resize((size, size), Image.Resampling.LANCZOS)


# ---------------------------------------------------------------- progress

def render_progress(size: int, pct: float, stage: str = "", detail: str = "") -> Image.Image:
    ss = 2
    S = size * ss
    cx = cy = S / 2
    disc_r = S / 2 - 2 * ss
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).ellipse([cx - disc_r, cy - disc_r, cx + disc_r, cy + disc_r], fill=255)
    img.paste(_vgrad(S, S, (31, 31, 45), (12, 12, 18)), (0, 0), mask)

    sheen = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sheen)
    sd.ellipse([cx - disc_r * .8, cy - disc_r * 1.05, cx + disc_r * .8, cy + disc_r * .05],
               fill=(255, 255, 255, 14))
    sheen = sheen.filter(ImageFilter.GaussianBlur(18 * ss))
    img.alpha_composite(Image.composite(sheen, Image.new("RGBA", (S, S)), mask))

    r = S * 0.345
    w = 9 * ss
    track = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    td = ImageDraw.Draw(track)
    td.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(58, 58, 80, 255), width=int(w))
    td.ellipse([cx - r + w * .55, cy - r + w * .55, cx + r - w * .55, cy + r - w * .55],
               outline=(0, 0, 0, 90), width=max(1, int(1.5 * ss)))
    img.alpha_composite(track)

    pct = max(0.0, min(100.0, pct))
    if pct > 0.2:
        end = -90 + 360 * pct / 100
        glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        _ring_gradient(glow, cx, cy, r - w, r + w, (120, 100, 255), (200, 170, 255),
                       -90, end, width=int(w * 1.9), alpha=70)
        glow = glow.filter(ImageFilter.GaussianBlur(5 * ss))
        img.alpha_composite(glow)

        arc = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        _ring_gradient(arc, cx, cy, r, r, (108, 91, 255), (205, 178, 255),
                       -90, end, width=int(w))
        img.alpha_composite(arc)

        # rounded caps
        cap = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        cd = ImageDraw.Draw(cap)
        a0 = math.radians(-90)
        a1 = math.radians(end)
        cd.ellipse([cx + math.cos(a0) * r - w / 2, cy + math.sin(a0) * r - w / 2,
                    cx + math.cos(a0) * r + w / 2, cy + math.sin(a0) * r + w / 2],
                   fill=(108, 91, 255, 255))
        cd.ellipse([cx + math.cos(a1) * r - w / 2, cy + math.sin(a1) * r - w / 2,
                    cx + math.cos(a1) * r + w / 2, cy + math.sin(a1) * r + w / 2],
                   fill=(205, 178, 255, 255))
        img.alpha_composite(cap)

    # text
    txt = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    td = ImageDraw.Draw(txt)
    _spaced(td, cx, cy - 62 * ss, "LUSTRE", _font(6.8 * ss, "semibold"),
            (150, 136, 255, 210), 3.0 * ss)
    td.text((cx, cy - 12 * ss), f"{int(round(pct))}%", font=_font(34 * ss, "semibold"),
            fill=TEXT, anchor="mm")
    if stage:
        td.text((cx, cy + 25 * ss), stage, font=_font(8.9 * ss),
                fill=(176, 176, 196), anchor="mm")
    if detail:
        td.text((cx, cy + 42 * ss), detail, font=_font(8.0 * ss),
                fill=(130, 130, 152), anchor="mm")
    img.alpha_composite(txt)

    edge = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ed = ImageDraw.Draw(edge)
    ed.arc([cx - disc_r + ss, cy - disc_r + ss, cx + disc_r - ss, cy + disc_r - ss],
           0, 360, fill=(255, 255, 255, 40), width=max(1, int(1.3 * ss)))
    img.alpha_composite(edge)

    return img.resize((size, size), Image.Resampling.LANCZOS)


# ------------------------------------------------------------------- stage

def render_stage(w: int = 226, h: int = 58, hover: bool = False,
                 sub: str | None = None) -> Image.Image:
    ss = 2
    W, H = w * ss, h * ss
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    r = H // 2
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, W - 1, H - 1], radius=r, fill=255)
    img.paste(_vgrad(W, H, (48, 48, 67) if hover else (42, 42, 58),
                     (18, 18, 27) if hover else (15, 15, 22)), (0, 0), mask)

    # gloss
    gloss = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(gloss)
    gd.ellipse([-W * .1, -H * .7, W * 1.1, H * .62], fill=(255, 255, 255, 26 if hover else 18))
    gloss = gloss.filter(ImageFilter.GaussianBlur(7 * ss))
    img.alpha_composite(Image.composite(gloss, Image.new("RGBA", (W, H)), mask))

    # logo ring
    cx, cy = 31 * ss, H / 2
    _ring_gradient(img, cx, cy, 8 * ss, 12.5 * ss, (168, 150, 255), (92, 72, 240), alpha=255)
    d = ImageDraw.Draw(img)
    d.ellipse([cx - 7.2 * ss, cy - 7.2 * ss, cx + 7.2 * ss, cy + 7.2 * ss],
              fill=(17, 17, 25, 255))
    _sparkle(d, cx, cy, 5.4 * ss, (226, 219, 255, 255))

    d.text((52 * ss, 22 * ss), "Lustre", font=_font(12.4 * ss, "semibold"),
           fill=TEXT, anchor="lm")
    label = sub if sub is not None else ("Open menu" if hover else "Drop files")
    d.text((52 * ss, 38.5 * ss), label,
           font=_font(8.8 * ss), fill=(168, 150, 255) if hover else (150, 150, 172),
           anchor="lm")
    # little handle dot
    d.ellipse([W - 20 * ss, H / 2 - 1.2 * ss, W - 17.6 * ss, H / 2 + 1.2 * ss],
              fill=(110, 110, 132, 190))

    border = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(border).rounded_rectangle([0, 0, W - 1, H - 1], radius=r,
                                             outline=(255, 255, 255, 62 if hover else 34),
                                             width=max(1, int(1.2 * ss)))
    img.alpha_composite(border)
    return img.resize((w, h), Image.Resampling.LANCZOS)


# ------------------------------------------------------------------- toast

def render_toast(w: int = 384, h: int = 96, title: str = "", sub: str = "",
                 kind: str = "ok", hover: bool = False) -> Image.Image:
    ss = 2
    W, H = w * ss, h * ss
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    r = 24 * ss
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, W - 1, H - 1], radius=r, fill=255)
    img.paste(_vgrad(W, H, (39, 39, 54), (15, 15, 22)), (0, 0), mask)

    accent = RED if kind == "error" else ACCENT
    accent_light = RED_DIM if kind == "error" else (92, 74, 232)

    # left glow
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([-60 * ss, -20 * ss, 120 * ss, H + 20 * ss], fill=(*accent, 55))
    glow = glow.filter(ImageFilter.GaussianBlur(22 * ss))
    img.alpha_composite(Image.composite(glow, Image.new("RGBA", (W, H)), mask))

    # icon
    ix, iy = 38 * ss, H / 2
    _ring_gradient(img, ix, iy, 13 * ss, 17.5 * ss, accent, accent_light, alpha=255)
    d = ImageDraw.Draw(img)
    d.ellipse([ix - 12.4 * ss, iy - 12.4 * ss, ix + 12.4 * ss, iy + 12.4 * ss],
              fill=(*accent, 255))
    if kind == "error":
        d.line([ix, iy - 6 * ss, ix, iy + 2 * ss], fill=WHITE, width=int(2.4 * ss))
        d.ellipse([ix - 1.3 * ss, iy + 5 * ss, ix + 1.3 * ss, iy + 7.6 * ss], fill=WHITE)
    else:
        d.line([ix - 6.5 * ss, iy + 0.5 * ss, ix - 1.5 * ss, iy + 5.5 * ss,
                ix + 7 * ss, iy - 5.5 * ss], fill=WHITE, width=int(2.5 * ss),
               joint="curve")

    d.text((64 * ss, 36 * ss), title, font=_font(12.2 * ss, "semibold"),
           fill=TEXT, anchor="lm")
    d.text((64 * ss, 55 * ss), sub, font=_font(8.9 * ss),
           fill=(158, 158, 178), anchor="lm")
    d.text((W - 26 * ss, H / 2), "›", font=_font(17 * ss, "regular"),
           fill=(150, 140, 255, 220), anchor="mm")

    border = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(border).rounded_rectangle(
        [0, 0, W - 1, H - 1], radius=r,
        outline=(*accent, 120) if hover else (255, 255, 255, 32),
        width=max(1, int(1.2 * ss)))
    img.alpha_composite(border)
    return img.resize((w, h), Image.Resampling.LANCZOS)


# --------------------------------------------------------------- tray icon

def make_tray_icon(path: Path) -> None:
    ss = 2
    S = 256
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    cx = cy = S / 2
    d = ImageDraw.Draw(img)
    d.ellipse([cx - 124, cy - 124, cx + 124, cy + 124], fill=(20, 20, 29, 255))
    _ring_gradient(img, cx, cy, 86, 118, (168, 150, 255), (84, 62, 235), alpha=255)
    d.ellipse([cx - 80, cy - 80, cx + 80, cy + 80], fill=(13, 13, 19, 255))
    _sparkle(d, cx, cy, 54, (226, 219, 255, 255))
    d.ellipse([cx - 124, cy - 124, cx + 124, cy + 124], outline=(255, 255, 255, 40), width=3)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64),
                          (128, 128), (256, 256)])
