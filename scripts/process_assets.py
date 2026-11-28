"""
Asset Factory Processor:
1. Split 1x3 AI Evolution Sheets (assets/raw_sheets/<id>_<slug>.png) into baby/warrior/lord sprites.
2. Remove solid white background cleanly (rembg if installed, else border flood-fill + soft alpha feathering).
3. Auto-crop, anchor bottom-center into 512x512 WebP, and generate silhouette.webp for Wild Spawn.
4. --bootstrap-placeholders: generate crisp stylized placeholder assets for any dragon/egg/habitat/island
   that does not yet have a raw AI sheet so all 56 Phase-1 species are immediately runnable & testable.
"""
from __future__ import annotations

import argparse
import math
import sys
from collections import deque
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bot.engine.catalog import RARITY_META, load_catalog

SPRITE_SIZE = 512


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def remove_white_bg_floodfill(img: Image.Image, threshold: int = 240, soft_band: int = 18) -> Image.Image:
    """Fast dependency-free background removal for white/near-white studio sheets via border flood-fill."""
    rgba = img.convert("RGBA")
    w, h = rgba.size
    pix = rgba.load()

    def is_bg(r: int, g: int, b: int) -> bool:
        return r >= threshold and g >= threshold and b >= threshold and (max(r, g, b) - min(r, g, b) <= 22)

    visited = bytearray(w * h)
    q: deque[tuple[int, int]] = deque()

    for x in range(w):
        for y in (0, h - 1):
            r, g, b, a = pix[x, y]
            if is_bg(r, g, b):
                idx = y * w + x
                if not visited[idx]:
                    visited[idx] = 1
                    q.append((x, y))
    for y in range(h):
        for x in (0, w - 1):
            r, g, b, a = pix[x, y]
            if is_bg(r, g, b):
                idx = y * w + x
                if not visited[idx]:
                    visited[idx] = 1
                    q.append((x, y))

    while q:
        cx, cy = q.popleft()
        pix[cx, cy] = (255, 255, 255, 0)
        for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
            if 0 <= nx < w and 0 <= ny < h:
                idx = ny * w + nx
                if not visited[idx]:
                    r, g, b, a = pix[nx, ny]
                    if is_bg(r, g, b):
                        visited[idx] = 1
                        q.append((nx, ny))

    # Also punch out enclosed pure-white background holes (e.g., inside astrolabe rings or between wings/legs)
    # Keep tiny white eye catchlights (< 45 pixels) untouched!
    hole_visited = bytearray(w * h)
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            idx = y * w + x
            if visited[idx] or hole_visited[idx]:
                continue
            r, g, b, a = pix[x, y]
            if a > 0 and r >= 245 and g >= 245 and b >= 245 and (max(r, g, b) - min(r, g, b) <= 10):
                comp: list[tuple[int, int]] = []
                hq: deque[tuple[int, int]] = deque([(x, y)])
                hole_visited[idx] = 1
                while hq:
                    cx, cy = hq.popleft()
                    comp.append((cx, cy))
                    for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                        if 0 <= nx < w and 0 <= ny < h:
                            nidx = ny * w + nx
                            if not visited[nidx] and not hole_visited[nidx]:
                                nr, ng, nb, na = pix[nx, ny]
                                if na > 0 and nr >= 242 and ng >= 242 and nb >= 242 and (max(nr, ng, nb) - min(nr, ng, nb) <= 14):
                                    hole_visited[nidx] = 1
                                    hq.append((nx, ny))
                if len(comp) >= 45:
                    for cx, cy in comp:
                        pix[cx, cy] = (255, 255, 255, 0)

    # Anti-halo feathering on pixels adjacent to transparent background
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            r, g, b, a = pix[x, y]
            if a == 0:
                continue
            lum = (r + g + b) // 3
            if lum >= threshold - soft_band and (max(r, g, b) - min(r, g, b) <= 28):
                if (
                    pix[x - 1, y][3] == 0
                    or pix[x + 1, y][3] == 0
                    or pix[x, y - 1][3] == 0
                    or pix[x, y + 1][3] == 0
                ):
                    new_a = max(0, min(255, int((threshold - lum) / max(1, soft_band) * 220)))
                    pix[x, y] = (r, g, b, new_a)

    return rgba


def normalize_sprite(img: Image.Image, target_size: int = SPRITE_SIZE, margin_ratio: float = 0.08) -> Image.Image:
    """Auto-crop transparent margins and anchor creature bottom-center inside target_size x target_size."""
    rgba = img.convert("RGBA")
    bbox = rgba.getbbox()
    if bbox is None:
        return Image.new("RGBA", (target_size, target_size), (0, 0, 0, 0))
    cropped = rgba.crop(bbox)
    cw, ch = cropped.size
    usable = int(target_size * (1.0 - 2 * margin_ratio))
    scale = min(usable / max(1, cw), usable / max(1, ch))
    nw, nh = max(1, int(cw * scale)), max(1, int(ch * scale))
    resized = cropped.resize((nw, nh), Image.Resampling.LANCZOS)

    canvas = Image.new("RGBA", (target_size, target_size), (0, 0, 0, 0))
    ox = (target_size - nw) // 2
    oy = target_size - int(target_size * margin_ratio) - nh
    canvas.paste(resized, (ox, oy), resized)
    return canvas


def make_silhouette(sprite: Image.Image) -> Image.Image:
    """Generate mysterious dark-indigo silhouette for Wild Chat Spawn anti-bot screen."""
    rgba = sprite.convert("RGBA")
    alpha = rgba.getchannel("A")
    sil = Image.new("RGBA", rgba.size, (18, 22, 42, 255))
    sil.putalpha(alpha)
    return sil


def _find_three_horizontal_spans(rgba: Image.Image) -> list[tuple[int, int]]:
    """Find 3 creature horizontal spans via vertical alpha projection (prevents clipping wide Lord wings)."""
    w, h = rgba.size
    alpha = rgba.getchannel("A")
    # Downsample check per column for speed
    col_ink = [False] * w
    px = alpha.load()
    for x in range(w):
        for y in range(h):
            if px[x, y] > 20:
                col_ink[x] = True
                break

    # Extract raw ink runs
    runs: list[list[int]] = []
    in_run = False
    start = 0
    for x, has in enumerate(col_ink):
        if has and not in_run:
            in_run = True
            start = x
        elif not has and in_run:
            in_run = False
            runs.append([start, x - 1])
    if in_run:
        runs.append([start, w - 1])

    # Merge tiny gaps (e.g., floating flames/halos) while > 3 runs exist, always merging smallest gap first
    while len(runs) > 3:
        best_i = min(range(len(runs) - 1), key=lambda i: runs[i + 1][0] - runs[i][1])
        runs[best_i][1] = runs[best_i + 1][1]
        runs.pop(best_i + 1)

    if len(runs) == 3:
        pad = 6
        return [(max(0, r[0] - pad), min(w, r[1] + pad + 1)) for r in runs]

    # Fallback: equal thirds
    col_w = w // 3
    return [(0, col_w), (col_w, 2 * col_w), (2 * col_w, w)]


def _erase_vertical_dividers(img: Image.Image) -> Image.Image:
    """Erase full-height thin vertical panel divider lines (1-4px wide) without slicing dragon bodies."""
    rgba = img.convert("RGBA")
    w, h = rgba.size
    pix = rgba.load()
    cands: list[int] = []

    def _margin_match(x: int, y0: int, y1: int) -> bool:
        ys = range(max(0, y0), min(h, y1))
        if not ys:
            return False
        hits = 0
        for y in ys:
            r, g, b = pix[x, y][:3]
            if (r + g + b < 715) and (max(r, g, b) - min(r, g, b) <= 24):
                if sum(pix[max(0, x - 6), y][:3]) >= 730 and sum(pix[min(w - 1, x + 6), y][:3]) >= 730:
                    hits += 1
        return hits >= max(3, int(len(ys) * 0.60))

    ys = range(int(h * 0.03), int(h * 0.88), 2)
    min_line_hits = int(len(ys) * 0.78)
    for x in range(int(w * 0.18), int(w * 0.82)):
        if not (_margin_match(x, int(h * 0.01), int(h * 0.07)) or _margin_match(x, int(h * 0.88), int(h * 0.96))):
            continue
        line_hits = 0
        for y in ys:
            r, g, b = pix[x, y][:3]
            lw = sum(pix[max(0, x - 6), y][:3]) >= 725
            rw = sum(pix[min(w - 1, x + 6), y][:3]) >= 725
            if (r + g + b < 720) and (lw or rw):
                line_hits += 1
        if line_hits >= min_line_hits:
            cands.append(x)

    if cands:
        runs: list[list[int]] = []
        for x in cands:
            if not runs or x > runs[-1][1] + 2:
                runs.append([x, x])
            else:
                runs[-1][1] = x
        for run_l, run_r in runs:
            if (run_r - run_l) > 6:
                continue
            for y in range(h):
                lw = sum(pix[max(0, run_l - 4), y][:3]) >= 720
                rw = sum(pix[min(w - 1, run_r + 4), y][:3]) >= 720
                if not (lw or rw):
                    continue
                for nx in range(max(0, run_l - 2), min(w, run_r + 3)):
                    r, g, b, _ = pix[nx, y]
                    if (run_l <= nx <= run_r) or (max(r, g, b) - min(r, g, b) <= 32):
                        pix[nx, y] = (255, 255, 255, 255)
    return rgba


def process_evolution_sheet(sheet_path: Path, out_dir: Path) -> dict[str, Path]:
    """Split a 1x3 horizontal evolution sheet into baby/warrior/lord/silhouette WebP sprites."""
    out_dir.mkdir(parents=True, exist_ok=True)
    sheet = Image.open(sheet_path).convert("RGBA")
    # Downscale oversized 4K sheets to ~1600px wide before flood-fill (still >512px per stage, 10x faster)
    if sheet.width > 1600:
        scale = 1600 / sheet.width
        sheet = sheet.resize((1600, max(1, int(sheet.height * scale))), Image.Resampling.LANCZOS)
    sheet = _erase_vertical_dividers(sheet)
    clean_full = remove_white_bg_floodfill(sheet)
    spans = _find_three_horizontal_spans(clean_full)
    h = clean_full.size[1]
    stages = ("baby", "warrior", "lord")
    saved: dict[str, Path] = {}

    for (left, right), stage in zip(spans, stages):
        panel = clean_full.crop((left, 0, right, h))
        norm = normalize_sprite(panel, SPRITE_SIZE)
        dest = out_dir / f"{stage}.webp"
        norm.save(dest, format="WEBP", quality=92, method=4)
        saved[stage] = dest

        if stage == "warrior":
            sil_path = out_dir / "silhouette.webp"
            make_silhouette(norm).save(sil_path, format="WEBP", quality=85)
            saved["silhouette"] = sil_path

    return saved


def _draw_stylized_placeholder_dragon(
    primary_hex: str,
    accent_hex: str,
    rarity_hex: str,
    stage: str,
    dragon_id: str,
) -> Image.Image:
    """Create a clean, stylized semi-3D dragon crest placeholder (transparent 512x512)."""
    img = Image.new("RGBA", (SPRITE_SIZE, SPRITE_SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    c1 = _hex_to_rgb(primary_hex)
    c2 = _hex_to_rgb(accent_hex)
    cr = _hex_to_rgb(rarity_hex)

    scale_map = {"baby": 0.62, "warrior": 0.82, "lord": 0.96}
    sc = scale_map[stage]
    cx, cy = 256, int(310 - 30 * (sc - 0.6))

    # Glowing elemental aura backdrop (computed at 128x128 for 16x speedup)
    aura_small = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    ad = ImageDraw.Draw(aura_small)
    r_aura = int(44 * sc)
    acx, acy = cx // 4, cy // 4
    ad.ellipse((acx - r_aura, acy - r_aura, acx + r_aura, acy + r_aura), fill=(*c2, 95))
    aura = aura_small.filter(ImageFilter.GaussianBlur(7)).resize((SPRITE_SIZE, SPRITE_SIZE), Image.Resampling.BILINEAR)
    img.alpha_composite(aura)
    draw = ImageDraw.Draw(img)

    # Wings (larger per stage)
    wing_span = int(205 * sc)
    wing_h = int(150 * sc)
    left_wing = [
        (cx - int(25 * sc), cy - int(20 * sc)),
        (cx - wing_span, cy - wing_h),
        (cx - int(wing_span * 0.82), cy + int(20 * sc)),
        (cx - int(55 * sc), cy + int(45 * sc)),
    ]
    right_wing = [
        (cx + int(25 * sc), cy - int(20 * sc)),
        (cx + wing_span, cy - wing_h),
        (cx + int(wing_span * 0.82), cy + int(20 * sc)),
        (cx + int(55 * sc), cy + int(45 * sc)),
    ]
    draw.polygon(left_wing, fill=(*c1, 230), outline=(*cr, 255))
    draw.polygon(right_wing, fill=(*c1, 230), outline=(*cr, 255))

    # Tail curve
    tail_pts = [
        (cx - int(20 * sc), cy + int(85 * sc)),
        (cx - int(115 * sc), cy + int(125 * sc)),
        (cx - int(155 * sc), cy + int(75 * sc)),
        (cx - int(120 * sc), cy + int(102 * sc)),
        (cx - int(10 * sc), cy + int(110 * sc)),
    ]
    draw.polygon(tail_pts, fill=(*c1, 245), outline=(255, 255, 255, 180))

    # Body oval
    bw, bh = int(95 * sc), int(115 * sc)
    draw.ellipse((cx - bw, cy - bh // 2, cx + bw, cy + bh), fill=(*c1, 255), outline=(*cr, 255), width=4)
    # Belly shield
    draw.ellipse(
        (cx - int(bw * 0.62), cy - int(bh * 0.15), cx + int(bw * 0.62), cy + int(bh * 0.82)),
        fill=(*c2, 235),
    )

    # Head & Horns
    hr = int(68 * sc)
    hy = cy - int(80 * sc)
    draw.ellipse((cx - hr, hy - hr, cx + hr, hy + hr), fill=(*c1, 255), outline=(*cr, 255), width=4)

    # Horns grow with stage
    horn_len = int((40 if stage == "baby" else 75 if stage == "warrior" else 110) * sc)
    draw.polygon(
        [(cx - int(28 * sc), hy - int(45 * sc)), (cx - int(65 * sc), hy - int(45 * sc) - horn_len), (cx - int(5 * sc), hy - int(55 * sc))],
        fill=(*c2, 255),
        outline=(255, 255, 255, 220),
    )
    draw.polygon(
        [(cx + int(28 * sc), hy - int(45 * sc)), (cx + int(65 * sc), hy - int(45 * sc) - horn_len), (cx + int(5 * sc), hy - int(55 * sc))],
        fill=(*c2, 255),
        outline=(255, 255, 255, 220),
    )

    # Crown halo for Lord stage
    if stage == "lord":
        draw.arc((cx - 110, hy - 145, cx + 110, hy - 55), start=190, end=350, fill=(255, 225, 110, 240), width=6)

    # Expressive eyes
    ey = hy - int(8 * sc)
    er = max(6, int(14 * sc))
    for side in (-1, 1):
        ex = cx + side * int(26 * sc)
        draw.ellipse((ex - er, ey - er, ex + er, ey + er), fill=(255, 255, 255, 255))
        pr = max(3, int(er * 0.55))
        draw.ellipse((ex - pr + 2, ey - pr, ex + pr + 2, ey + pr), fill=(20, 20, 35, 255))

    return img


def _draw_egg(primary_hex: str, accent_hex: str) -> Image.Image:
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    c1 = _hex_to_rgb(primary_hex)
    c2 = _hex_to_rgb(accent_hex)
    draw.ellipse((58, 36, 198, 220), fill=(*c1, 255), outline=(*c2, 255), width=6)
    draw.pieslice((58, 36, 198, 220), start=210, end=330, fill=(*c2, 180))
    draw.ellipse((90, 72, 122, 114), fill=(255, 255, 255, 140))
    return img


def _draw_habitat(primary_hex: str, accent_hex: str) -> Image.Image:
    img = Image.new("RGBA", (320, 220), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    c1 = _hex_to_rgb(primary_hex)
    c2 = _hex_to_rgb(accent_hex)
    # Isometric floating platform
    top = [(160, 40), (295, 105), (160, 170), (25, 105)]
    base_l = [(25, 105), (160, 170), (160, 202), (25, 137)]
    base_r = [(295, 105), (160, 170), (160, 202), (295, 137)]
    draw.polygon(base_l, fill=(max(0, c1[0] - 45), max(0, c1[1] - 45), max(0, c1[2] - 45), 255))
    draw.polygon(base_r, fill=(max(0, c1[0] - 70), max(0, c1[1] - 70), max(0, c1[2] - 70), 255))
    draw.polygon(top, fill=(*c1, 245), outline=(*c2, 255))
    draw.ellipse((95, 76, 225, 136), fill=(*c2, 110))
    return img


def bootstrap_all_assets(active_phase: int = 1, force_placeholders: bool = False) -> dict[str, int]:
    catalog = load_catalog(ROOT / "data", active_phase=active_phase)
    raw_dir = ROOT / "assets" / "raw_sheets"
    dragons_dir = ROOT / "assets" / "dragons"
    eggs_dir = ROOT / "assets" / "eggs"
    habitats_dir = ROOT / "assets" / "habitats"
    for d in (raw_dir, dragons_dir, eggs_dir, habitats_dir):
        d.mkdir(parents=True, exist_ok=True)

    stats = {"processed_sheets": 0, "placeholder_dragons": 0, "eggs": 0, "habitats": 0}

    for did in sorted(catalog.dragons.keys()):
        d = catalog.dragons[did]
        out_dir = dragons_dir / f"{d.id}_{d.slug}"
        raw_sheet = None
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            cand = raw_dir / f"{d.id}_{d.slug}{ext}"
            if cand.exists():
                raw_sheet = cand
                break
        if raw_sheet is not None:
            process_evolution_sheet(raw_sheet, out_dir)
            stats["processed_sheets"] += 1
        elif force_placeholders or not (out_dir / "lord.webp").exists():
            out_dir.mkdir(parents=True, exist_ok=True)
            rarity_color = RARITY_META[d.rarity]["border"]
            for stage in ("baby", "warrior", "lord"):
                sp = _draw_stylized_placeholder_dragon(d.palette[0], d.palette[1], rarity_color, stage, d.id)
                sp.save(out_dir / f"{stage}.webp", format="WEBP", quality=90)
                if stage == "warrior":
                    make_silhouette(sp).save(out_dir / "silhouette.webp", format="WEBP", quality=85)
            stats["placeholder_dragons"] += 1

    for code, el in catalog.elements.items():
        egg_path = eggs_dir / f"{code.lower()}.webp"
        if force_placeholders or not egg_path.exists():
            _draw_egg(el.color, el.accent).save(egg_path, format="WEBP", quality=90)
            stats["eggs"] += 1
        hab_path = habitats_dir / f"{code.lower()}.webp"
        if force_placeholders or not hab_path.exists():
            _draw_habitat(el.color, el.accent).save(hab_path, format="WEBP", quality=90)
            stats["habitats"] += 1

    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Process 1x3 dragon evolution sheets and bootstrap missing assets.")
    parser.add_argument("--phase", type=int, default=1)
    parser.add_argument("--force-placeholders", action="store_true")
    args = parser.parse_args()
    res = bootstrap_all_assets(active_phase=args.phase, force_placeholders=args.force_placeholders)
    print(f"Asset pipeline complete: {res}")


if __name__ == "__main__":
    main()
