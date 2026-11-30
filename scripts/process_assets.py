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


def _dp_min_alpha_seam(
    alpha_bytes: bytes,
    w: int,
    h: int,
    x_min: int,
    x_max: int,
) -> list[int]:
    """Find a minimum-alpha vertical seam (one x per row y) inside [x_min, x_max] via dynamic programming."""
    x_min = max(1, min(w - 2, x_min))
    x_max = max(x_min + 1, min(w - 2, x_max))
    span = x_max - x_min + 1
    inf = 10**12

    # Slight center bias breaks ties toward the middle of empty gaps
    center = (x_min + x_max) * 0.5
    prev_cost = [0.0] * span
    backptr: list[list[int]] = []

    for y in range(h):
        row_off = y * w
        cur_cost = [inf] * span
        row_bt = [0] * span
        for i in range(span):
            x = x_min + i
            a = alpha_bytes[row_off + x]
            # Transparent pixels cost nearly 0; opaque ink pixels carry steep penalty
            px_cost = (0.001 * abs(x - center)) if a <= 24 else (10.0 + a * 0.25)
            if y == 0:
                cur_cost[i] = px_cost
                row_bt[i] = i
            else:
                best_j = i
                best_v = prev_cost[i]
                if i > 0 and prev_cost[i - 1] + 0.08 < best_v:
                    best_v = prev_cost[i - 1] + 0.08
                    best_j = i - 1
                if i + 1 < span and prev_cost[i + 1] + 0.08 < best_v:
                    best_v = prev_cost[i + 1] + 0.08
                    best_j = i + 1
                cur_cost[i] = best_v + px_cost
                row_bt[i] = best_j
        prev_cost = cur_cost
        backptr.append(row_bt)

    best_end = min(range(span), key=lambda i: prev_cost[i])
    seam = [0] * h
    idx = best_end
    for y in range(h - 1, -1, -1):
        seam[y] = x_min + idx
        idx = backptr[y][idx]
    return seam


def _extract_components_2d(alpha_bytes: bytes, w: int, h: int, alpha_thresh: int = 24) -> list[dict]:
    """Fast 4-connected component extraction on flat alpha bytes."""
    n = w * h
    vis = bytearray(n)
    comps: list[dict] = []
    for start_idx in range(n):
        if alpha_bytes[start_idx] <= alpha_thresh or vis[start_idx]:
            continue
        vis[start_idx] = 1
        q: deque[int] = deque([start_idx])
        pixels: list[int] = []
        min_x = w
        max_x = 0
        min_y = h
        max_y = 0
        sum_x = 0
        while q:
            idx = q.popleft()
            pixels.append(idx)
            y, x = divmod(idx, w)
            sum_x += x
            if x < min_x:
                min_x = x
            if x > max_x:
                max_x = x
            if y < min_y:
                min_y = y
            if y > max_y:
                max_y = y
            if x > 0:
                ni = idx - 1
                if not vis[ni] and alpha_bytes[ni] > alpha_thresh:
                    vis[ni] = 1
                    q.append(ni)
            if x + 1 < w:
                ni = idx + 1
                if not vis[ni] and alpha_bytes[ni] > alpha_thresh:
                    vis[ni] = 1
                    q.append(ni)
            if y > 0:
                ni = idx - w
                if not vis[ni] and alpha_bytes[ni] > alpha_thresh:
                    vis[ni] = 1
                    q.append(ni)
            if y + 1 < h:
                ni = idx + w
                if not vis[ni] and alpha_bytes[ni] > alpha_thresh:
                    vis[ni] = 1
                    q.append(ni)
        area = len(pixels)
        comps.append(
            {
                "area": area,
                "min_x": min_x,
                "max_x": max_x,
                "min_y": min_y,
                "max_y": max_y,
                "cx": sum_x / area,
                "pixels": pixels,
            }
        )
    comps.sort(key=lambda c: c["area"], reverse=True)
    return comps


def _keep_largest_subcomponent(pixels: list[int], w: int, h: int) -> list[int]:
    """From a seam-sliced pixel set, keep the main connected body (drops severed neighbor wingtips!)."""
    if not pixels:
        return []
    present = bytearray(w * h)
    for idx in pixels:
        present[idx] = 1
    vis = bytearray(w * h)
    best: list[int] = []
    for start in pixels:
        if vis[start]:
            continue
        vis[start] = 1
        q: deque[int] = deque([start])
        comp: list[int] = []
        while q:
            idx = q.popleft()
            comp.append(idx)
            y, x = divmod(idx, w)
            if x > 0 and present[idx - 1] and not vis[idx - 1]:
                vis[idx - 1] = 1
                q.append(idx - 1)
            if x + 1 < w and present[idx + 1] and not vis[idx + 1]:
                vis[idx + 1] = 1
                q.append(idx + 1)
            if y > 0 and present[idx - w] and not vis[idx - w]:
                vis[idx - w] = 1
                q.append(idx - w)
            if y + 1 < h and present[idx + w] and not vis[idx + w]:
                vis[idx + w] = 1
                q.append(idx + w)
        if len(comp) > len(best):
            best = comp
    return best


def _segment_three_dragons(clean_full: Image.Image) -> list[Image.Image]:
    """
    2D Instance Segmentation for 1x3 Evolution Sheets:
    1. Extracts 2D connected components on an 800px working alpha mask.
    2. If 3 separate dragon bodies exist (even when wings overlap horizontally!), uses exact 2D multi-source
       Voronoi BFS from the 3 main bodies so floating flames/halos attach to their true owner with ZERO bleed.
    3. If 2 bodies touch by a few pixels, splits ONLY the touching pair with a curved DP minimum-alpha seam
       and strips any severed neighbor wingtip fragments.
    """
    w_full, h_full = clean_full.size
    sw = min(800, w_full)
    sh = max(1, int(round(h_full * sw / w_full)))
    alpha_sm = clean_full.getchannel("A").resize((sw, sh), Image.Resampling.BILINEAR)
    ab = alpha_sm.tobytes()

    comps = _extract_components_2d(ab, sw, sh, alpha_thresh=24)
    # Strip thin full/half-height vertical panel divider lines (<= 6px wide, >= 45% canvas height)
    divider_pixels: set[int] = set()
    filtered_comps: list[dict] = []
    for c in comps:
        cw = c["max_x"] - c["min_x"] + 1
        ch = c["max_y"] - c["min_y"] + 1
        if cw <= 6 and ch >= int(sh * 0.45):
            divider_pixels.update(c["pixels"])
            continue
        filtered_comps.append(c)
    comps = filtered_comps
    total_ink = sum(c["area"] for c in comps)
    if total_ink == 0:
        return [Image.new("RGBA", (w_full, h_full), (0, 0, 0, 0)) for _ in range(3)]

    major = [c for c in comps if c["area"] >= max(60, int(total_ink * 0.035))]

    bodies: list[list[int]] | None = None
    # Case A: 3 cleanly separated 2D dragon bodies!
    if len(major) >= 3:
        top3 = sorted(major[:3], key=lambda c: c["cx"])
        if (
            min(c["area"] for c in top3) >= total_ink * 0.04
            and (top3[1]["cx"] - top3[0]["cx"]) >= sw * 0.12
            and (top3[2]["cx"] - top3[1]["cx"]) >= sw * 0.12
        ):
            bodies = [c["pixels"] for c in top3]

    # Case B: 2 major bodies (one is cleanly isolated; the other is 2 dragons touching slightly)
    if bodies is None and len(major) == 2:
        pair = sorted(major, key=lambda c: c["cx"])
        c_left, c_right = pair[0], pair[1]
        span_l = c_left["max_x"] - c_left["min_x"]
        span_r = c_right["max_x"] - c_right["min_x"]
        if span_r >= span_l:
            # Split right blob (Warrior + Lord) along curved minimum-alpha seam
            seam = _dp_min_alpha_seam(
                ab,
                sw,
                sh,
                c_right["min_x"] + int(span_r * 0.28),
                c_right["min_x"] + int(span_r * 0.68),
            )
            mid_px = [idx for idx in c_right["pixels"] if (idx % sw) < seam[idx // sw]]
            rgt_px = [idx for idx in c_right["pixels"] if (idx % sw) >= seam[idx // sw]]
            bodies = [
                c_left["pixels"],
                _keep_largest_subcomponent(mid_px, sw, sh) or mid_px,
                _keep_largest_subcomponent(rgt_px, sw, sh) or rgt_px,
            ]
        else:
            # Split left blob (Baby + Warrior) along curved minimum-alpha seam
            seam = _dp_min_alpha_seam(
                ab,
                sw,
                sh,
                c_left["min_x"] + int(span_l * 0.28),
                c_left["min_x"] + int(span_l * 0.68),
            )
            lft_px = [idx for idx in c_left["pixels"] if (idx % sw) < seam[idx // sw]]
            mid_px = [idx for idx in c_left["pixels"] if (idx % sw) >= seam[idx // sw]]
            bodies = [
                _keep_largest_subcomponent(lft_px, sw, sh) or lft_px,
                _keep_largest_subcomponent(mid_px, sw, sh) or mid_px,
                c_right["pixels"],
            ]

    # Case C: 1 giant merged blob (all 3 dragons bridged by floor shadow / overlapping wings)
    if bodies is None:
        all_px = [idx for c in comps for idx in c["pixels"]]
        min_x = min(c["min_x"] for c in comps)
        max_x = max(c["max_x"] for c in comps)
        tot_w = max(3, max_x - min_x)
        seam1 = _dp_min_alpha_seam(ab, sw, sh, min_x + int(tot_w * 0.18), min_x + int(tot_w * 0.44))
        seam2 = _dp_min_alpha_seam(ab, sw, sh, min_x + int(tot_w * 0.52), min_x + int(tot_w * 0.78))
        b0 = [idx for idx in all_px if (idx % sw) < seam1[idx // sw]]
        b1 = [idx for idx in all_px if seam1[idx // sw] <= (idx % sw) < seam2[idx // sw]]
        b2 = [idx for idx in all_px if (idx % sw) >= seam2[idx // sw]]
        bodies = [
            _keep_largest_subcomponent(b0, sw, sh) or b0,
            _keep_largest_subcomponent(b1, sw, sh) or b1,
            _keep_largest_subcomponent(b2, sw, sh) or b2,
        ]

    # Multi-source BFS Voronoi ownership map from the 3 main bodies!
    # Every pixel in the canvas gets labeled 1 (baby), 2 (warrior), or 3 (lord) by exact 2D proximity.
    owner = bytearray(sw * sh)
    q: deque[int] = deque()
    for lbl, px_list in enumerate(bodies, start=1):
        for idx in px_list:
            if not owner[idx]:
                owner[idx] = lbl
                q.append(idx)

    while q:
        idx = q.popleft()
        lbl = owner[idx]
        y, x = divmod(idx, sw)
        if x > 0 and not owner[idx - 1]:
            owner[idx - 1] = lbl
            q.append(idx - 1)
        if x + 1 < sw and not owner[idx + 1]:
            owner[idx + 1] = lbl
            q.append(idx + 1)
        if y > 0 and not owner[idx - sw]:
            owner[idx - sw] = lbl
            q.append(idx - sw)
        if y + 1 < sh and not owner[idx + sw]:
            owner[idx + sw] = lbl
            q.append(idx + sw)

    # Keep small floating components intact (assign each entire small component to its majority owner label)
    # so detached flames/sparkles/halos never get sliced in half!
    seeded_mask = bytearray(sw * sh)
    for px_list in bodies:
        for idx in px_list:
            seeded_mask[idx] = 1
    for c in comps:
        if any(seeded_mask[idx] for idx in c["pixels"]):
            continue
        votes = [0, 0, 0, 0]
        for idx in c["pixels"]:
            votes[owner[idx]] += 1
        win_lbl = 1 if (votes[1] >= votes[2] and votes[1] >= votes[3]) else (2 if votes[2] >= votes[3] else 3)
        for idx in c["pixels"]:
            owner[idx] = win_lbl

    # Zero out any stripped vertical divider line pixels (+2px horizontal halo) from ownership map
    for idx in divider_pixels:
        y, x = divmod(idx, sw)
        for nx in range(max(0, x - 2), min(sw, x + 3)):
            owner[y * sw + nx] = 0

    # Upscale each stage's binary mask to full resolution and extract crisp RGBA pixels
    full_alpha = clean_full.getchannel("A")
    zero_img = Image.new("RGBA", (w_full, h_full), (0, 0, 0, 0))
    stage_imgs: list[Image.Image] = []
    for lbl in (1, 2, 3):
        m_bytes = bytes(255 if v == lbl else 0 for v in owner)
        m_sm = Image.frombytes("L", (sw, sh), m_bytes)
        m_full = m_sm.resize((w_full, h_full), Image.Resampling.NEAREST)
        # Composite clean_full using m_full mask so anti-aliased edges stay 100% crisp
        panel = Image.composite(clean_full, zero_img, m_full)
        # Ensure alpha channel is zero outside mask
        stage_imgs.append(panel)
    return stage_imgs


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
    stage_panels = _segment_three_dragons(clean_full)
    stages = ("baby", "warrior", "lord")
    saved: dict[str, Path] = {}

    for panel, stage in zip(stage_panels, stages):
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
