"""
Kinetic Animated GIF CAPTCHA Generator (Anti-OCR & Anti-Single-Frame Vision AI).

Two human-friendly animated modes built with pure Pillow (zero extra dependencies):
  1. KINETIC_NOISE (Persistence-of-Vision Moving-Noise Mask):
     - Background and character interior use identical 50/50 4x4 macro-pixel binary noise
       with the exact same 2-color palette.
     - Background noise scrolls in one direction while the letter-interior noise scrolls
       in an opposing/orthogonal direction across 20 smooth frames (~17 fps, loop=0).
     - Any single static frame (and even naive frame-to-frame XOR) looks like pure noise
       to OCR and Vision LLMs, while the human visual cortex immediately pops out the
       4 chunky bold letters in motion.

  2. SEQ_FLASH (Sequential 1 -> 2 -> 3 -> 4 Flash):
     - Displays the 4 target characters strictly ONE AT A TIME across distinct frames,
       each tagged with a clear order pill (#1, #2, #3, #4), animated jitter, curves,
       and a dim crossed-out decoy glyph.
     - No single frame ever contains more than 1 target character, breaking single-frame
       OCR/Vision solvers completely while remaining effortless for humans (~2.9s loop).
"""

from __future__ import annotations

import io
import math
import random
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFont

KINETIC_MODE_NOISE = "KINETIC_NOISE"
KINETIC_MODE_SEQ_FLASH = "SEQ_FLASH"
KINETIC_MODES = (KINETIC_MODE_NOISE, KINETIC_MODE_SEQ_FLASH)

CANVAS_W = 320
HEADER_H = 26
FIELD_H = 104
CANVAS_H = HEADER_H + FIELD_H

_NOISE_BLOCK = 3
_NOISE_FRAMES = 20
_NOISE_FRAME_MS = 60

_DECOY_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def _load_font(size: int = 34) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
    )
    for fp in candidates:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _make_macro_noise(width: int, height: int, block: int, rng: random.Random) -> Image.Image:
    """Create a full-frame non-repeating 50/50 binary macro-pixel sheet (mode 'L', values 0 or 255)."""
    gw = math.ceil(width / block)
    gh = math.ceil(height / block)
    raw = bytes(255 if rng.getrandbits(1) else 0 for _ in range(gw * gh))
    small = Image.frombytes("L", (gw, gh), raw)
    return small.resize((gw * block, gh * block), Image.Resampling.NEAREST).crop((0, 0, width, height))


def _build_text_mask(code: str, width: int, height: int, rng: random.Random) -> Image.Image:
    """Render chunky, bold, slightly tilted 4-char glyphs onto an 'L' mask (0=bg, 255=fg)."""
    text = (code or "DRGN").strip().upper()
    mask = Image.new("L", (width, height), 0)
    n = max(1, len(text))
    pad_x = 16
    slot_w = (width - pad_x * 2) / n
    font = _load_font(64)

    for idx, ch in enumerate(text):
        glyph = Image.new("L", (96, 96), 0)
        gdraw = ImageDraw.Draw(glyph)
        # stroke_width=1 keeps interior counters (4, 8, B, R, P) wide open while >= 3 macro-blocks thick
        bbox = gdraw.textbbox((0, 0), ch, font=font, stroke_width=1)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        gx = (96 - tw) // 2 - bbox[0]
        gy = (96 - th) // 2 - bbox[1]
        gdraw.text((gx, gy), ch, font=font, fill=255, stroke_width=1, stroke_fill=255)

        angle = rng.uniform(-11.0, 11.0)
        rot = glyph.rotate(angle, resample=Image.Resampling.BILINEAR, expand=False)
        # Re-threshold rotated mask to crisp binary edges so there are no gray anti-alias halos
        rot = rot.point(lambda p: 255 if p >= 110 else 0)

        cx = int(pad_x + slot_w * (idx + 0.5) + rng.randint(-4, 4))
        cy = int(height // 2 + rng.randint(-5, 5))
        px = cx - 48
        py = cy - 48
        mask.paste(255, (px, py), rot)

    return mask


def _make_header_bar(text: str, width: int = CANVAS_W, height: int = HEADER_H) -> Image.Image:
    """Render crisp Vietnamese instruction header bar in RGB."""
    bar = Image.new("RGB", (width, height), (11, 18, 36))
    draw = ImageDraw.Draw(bar)
    font = _load_font(12)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = max(6, (width - tw) // 2 - bbox[0])
    ty = max(2, (height - th) // 2 - bbox[1] - 1)
    draw.text((tx, ty), text, font=font, fill=(253, 224, 71))
    draw.line([(0, height - 1), (width, height - 1)], fill=(51, 65, 85), width=1)
    return bar


def render_kinetic_noise_frames(
    code: str,
    rng: random.Random | None = None,
) -> tuple[list[Image.Image], list[int], Image.Image]:
    """
    Build frames for KINETIC_NOISE mode.
    Returns (paletted_frames, frame_durations_ms, binary_text_mask).
    """
    rand = rng or random.SystemRandom()
    mask = _build_text_mask(code, CANVAS_W, FIELD_H, rand)
    bg_sheet = _make_macro_noise(CANVAS_W, FIELD_H, _NOISE_BLOCK, rand)
    fg_sheet = _make_macro_noise(CANVAS_W, FIELD_H, _NOISE_BLOCK, rand)

    # Pick opposing/orthogonal non-zero velocity pairs (1-2px/frame on 3x3 blocks = smooth optical flow!)
    # Because BOTH bg and fg have non-zero velocity, naive frame[t] ^ frame[t+1] is also 50/50 noise!
    vel_pairs = (
        ((2, 0), (-1, -1)),
        ((-2, 0), (1, 1)),
        ((1, 1), (-2, 0)),
        ((-1, -1), (2, 0)),
        ((2, -1), (-1, 2)),
        ((-2, 1), (1, -2)),
    )
    (bg_vx, bg_vy), (fg_vx, fg_vy) = rand.choice(vel_pairs)

    header_rgb = _make_header_bar("XEM ẢNH ĐỘNG • GÕ 4 KÝ TỰ ĐANG CHUYỂN ĐỘNG")

    # Shared compact 4-color palette (index 0=dark, 1=bright, 2=gold, 3=divider)
    palette_data = [
        11, 18, 36,     # 0: #0b1224 dark slate
        226, 232, 240,  # 1: #e2e8f0 crisp frost white
        253, 224, 71,   # 2: #fde047 header gold
        51, 65, 85,     # 3: #334155 divider line
    ] + [0, 0, 0] * 252
    pal_img = Image.new("P", (1, 1))
    pal_img.putpalette(palette_data)

    # Quantize header once into the exact 4-color palette
    header_p = header_rgb.quantize(palette=pal_img, dither=Image.Dither.NONE)

    frames: list[Image.Image] = []
    durations: list[int] = []
    # Map L-mode 0 -> palette 0, 255 -> palette 1
    lut_01 = [0] * 128 + [1] * 128

    for t in range(_NOISE_FRAMES):
        bg_t = ImageChops.offset(bg_sheet, bg_vx * t, bg_vy * t)
        fg_t = ImageChops.offset(fg_sheet, fg_vx * t, fg_vy * t)
        # Composite fg where mask==255, bg where mask==0 (identical 2-color noise!)
        comp_l = Image.composite(fg_t, bg_t, mask)
        field_p = comp_l.point(lut_01, mode="P")
        field_p.putpalette(palette_data)

        full = Image.new("P", (CANVAS_W, CANVAS_H), 0)
        full.putpalette(palette_data)
        full.paste(header_p, (0, 0))
        full.paste(field_p, (0, HEADER_H))
        frames.append(full)
        durations.append(_NOISE_FRAME_MS)

    return frames, durations, mask


def render_seq_flash_frames(
    code: str,
    rng: random.Random | None = None,
) -> tuple[list[Image.Image], list[int]]:
    """
    Build frames for SEQ_FLASH mode: 4 characters appear strictly ONE AT A TIME
    tagged with #1 -> #2 -> #3 -> #4 so no single frame contains the full answer.
    """
    rand = rng or random.SystemRandom()
    text = (code or "DRGN").strip().upper()
    n = max(1, len(text))

    header_rgb = _make_header_bar(f"XEM ẢNH ĐỘNG • GÕ {n} KÝ TỰ THEO THỨ TỰ #1 → #{n}")
    font_big = _load_font(54)
    font_decoy = _load_font(34)
    font_pill = _load_font(15)
    font_small = _load_font(13)

    # Randomize X-zone assignment per character so positions aren't strictly left-to-right predictable
    zones = list(range(n))
    rand.shuffle(zones)
    zone_w = (CANVAS_W - 44) / n

    frames: list[Image.Image] = []
    durations: list[int] = []

    def _draw_bg_noise(draw: ImageDraw.ImageDraw) -> None:
        for _ in range(18):
            x0 = rand.randint(0, CANVAS_W)
            y0 = rand.randint(HEADER_H, CANVAS_H)
            x1 = x0 + rand.randint(-45, 45)
            y1 = y0 + rand.randint(-28, 28)
            c = rand.choice([(30, 41, 59), (51, 65, 85), (38, 52, 74)])
            draw.line([(x0, y0), (x1, y1)], fill=c, width=1)
        for _ in range(65):
            px = rand.randint(2, CANVAS_W - 3)
            py = rand.randint(HEADER_H + 2, CANVAS_H - 3)
            c = rand.choice([(51, 65, 85), (71, 85, 105), (30, 41, 59)])
            draw.point((px, py), fill=c)

    def _draw_progress_dots(draw: ImageDraw.ImageDraw, active_idx: int) -> None:
        dot_gap = 18
        start_x = CANVAS_W - 16 - (n - 1) * dot_gap
        dot_y = CANVAS_H - 12
        for k in range(n):
            cx = start_x + k * dot_gap
            r = 5 if k == active_idx else 3
            fill = (250, 204, 21) if k == active_idx else (71, 85, 105)
            draw.ellipse([cx - r, dot_y - r, cx + r, dot_y + r], fill=fill)

    for idx, ch in enumerate(text):
        z = zones[idx]
        base_cx = int(28 + zone_w * (z + 0.5) + rand.randint(-8, 8))
        base_cx = max(56, min(CANVAS_W - 56, base_cx))
        base_cy = HEADER_H + 46 + rand.randint(-4, 3)
        base_angle = rand.uniform(-14.0, 14.0)

        # Pick 1 dim red crossed-out decoy glyph far from target char
        decoy_choices = [c for c in _DECOY_ALPHABET if c != ch]
        decoy_ch = rand.choice(decoy_choices)
        decoy_x = 34 if base_cx > CANVAS_W // 2 else CANVAS_W - 64
        decoy_y = HEADER_H + rand.randint(22, FIELD_H - 46)

        # 3 animated display frames for this single character (~570ms total)
        for sub in range(3):
            img = Image.new("RGB", (CANVAS_W, CANVAS_H), (15, 23, 42))
            img.paste(header_rgb, (0, 0))
            draw = ImageDraw.Draw(img)
            _draw_bg_noise(draw)

            # Dim red decoy with centered strikethrough (distracts OCR, ignored by humans)
            db = draw.textbbox((decoy_x, decoy_y), decoy_ch, font=font_decoy)
            draw.text((decoy_x, decoy_y), decoy_ch, font=font_decoy, fill=(138, 46, 62))
            d_mid_y = (db[1] + db[3]) // 2
            draw.line(
                [(db[0] - 5, d_mid_y + 5), (db[2] + 5, d_mid_y - 5)],
                fill=(185, 58, 72),
                width=2,
            )

            # Subtle glowing halo behind target character
            jx = base_cx + rand.randint(-2, 2)
            jy = base_cy + rand.randint(-2, 2)
            draw.ellipse([jx - 34, jy - 33, jx + 34, jy + 33], fill=(22, 34, 62), outline=(56, 189, 248), width=2)

            # Target character rotated slightly
            glyph = Image.new("RGBA", (88, 88), (0, 0, 0, 0))
            gdraw = ImageDraw.Draw(glyph)
            bbox = gdraw.textbbox((0, 0), ch, font=font_big, stroke_width=1)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]
            gx = (88 - tw) // 2 - bbox[0]
            gy = (88 - th) // 2 - bbox[1]
            char_col = (254, 240, 138, 255) if sub != 1 else (125, 211, 252, 255)
            gdraw.text((gx, gy), ch, font=font_big, fill=char_col, stroke_width=1, stroke_fill=(11, 18, 36, 255))
            rot = glyph.rotate(base_angle + rand.uniform(-3.0, 3.0), resample=Image.Resampling.BICUBIC)
            img.paste(rot, (jx - 44, jy - 44), rot)

            # Order pill badge (#1, #2, #3, #4) right above-left of the halo
            pill_txt = f"#{idx + 1}"
            px = max(8, min(CANVAS_W - 44, jx - 46))
            py = max(HEADER_H + 4, jy - 44)
            draw.rounded_rectangle([px, py, px + 34, py + 21], radius=7, fill=(250, 204, 21))
            draw.text((px + 7, py + 2), pill_txt, font=font_pill, fill=(15, 23, 42))

            # 1 thin distractor curve across the field
            y_a = rand.randint(HEADER_H + 10, CANVAS_H - 12)
            y_b = rand.randint(HEADER_H + 10, CANVAS_H - 12)
            draw.line([(8, y_a), (CANVAS_W - 8, y_b)], fill=(71, 85, 105), width=1)

            _draw_progress_dots(draw, idx)
            frames.append(img.convert("P", palette=Image.Palette.ADAPTIVE, colors=48))
            durations.append(190)

        # Brief noise-transition frame between characters (except after last)
        if idx < n - 1:
            t_img = Image.new("RGB", (CANVAS_W, CANVAS_H), (12, 18, 34))
            t_img.paste(header_rgb, (0, 0))
            tdraw = ImageDraw.Draw(t_img)
            _draw_bg_noise(tdraw)
            _draw_progress_dots(tdraw, idx)
            frames.append(t_img.convert("P", palette=Image.Palette.ADAPTIVE, colors=32))
            durations.append(110)

    # Clear loop-restart pause frame so human instantly knows where #1 begins
    end_img = Image.new("RGB", (CANVAS_W, CANVAS_H), (11, 18, 36))
    end_img.paste(header_rgb, (0, 0))
    edraw = ImageDraw.Draw(end_img)
    _draw_bg_noise(edraw)
    msg = "↻ Lặp lại từ #1..."
    eb = edraw.textbbox((0, 0), msg, font=font_small)
    ew = eb[2] - eb[0]
    eh = eb[3] - eb[1]
    edraw.text(((CANVAS_W - ew) // 2, HEADER_H + (FIELD_H - eh) // 2 - 4), msg, font=font_small, fill=(148, 163, 184))
    frames.append(end_img.convert("P", palette=Image.Palette.ADAPTIVE, colors=32))
    durations.append(360)

    return frames, durations


def generate_kinetic_captcha_gif(
    code: str,
    mode: str = KINETIC_MODE_NOISE,
    rng: random.Random | None = None,
) -> bytes:
    """
    Generate an animated GIF CAPTCHA in bytes (loop=0, compact size).
    Supported modes: 'KINETIC_NOISE', 'SEQ_FLASH'.
    """
    m = (mode or KINETIC_MODE_NOISE).strip().upper()
    if m == KINETIC_MODE_SEQ_FLASH:
        frames, durations = render_seq_flash_frames(code, rng=rng)
    else:
        frames, durations, _ = render_kinetic_noise_frames(code, rng=rng)

    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        optimize=True,
        disposal=2,
    )
    return buf.getvalue()


def get_kinetic_mode_prompt_vi(mode: str) -> str:
    m = (mode or KINETIC_MODE_NOISE).strip().upper()
    if m == KINETIC_MODE_SEQ_FLASH:
        return "Xem ảnh GIF động bên trên, ghép **4 ký tự sáng lần lượt từ `#1 → #4`** (bỏ qua chữ đỏ bị gạch) rồi bấm nút nhập đáp án!"
    return "Nhìn kỹ **ảnh GIF động bên trên**, đọc **4 ký tự đang chuyển động nổi lên** rồi bấm nút nhập đáp án!"
