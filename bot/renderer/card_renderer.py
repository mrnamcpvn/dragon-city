from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import random
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

import discord
from jinja2 import Environment, FileSystemLoader, select_autoescape
from PIL import Image, ImageDraw, ImageFont

from bot.engine.catalog import (
    GameCatalog,
    RARITY_META,
    calc_gold_per_min,
    calc_stats,
    get_evolution_stage,
)
from bot.engine.perk_rank_engine import (
    PERK_SPECS,
    apply_rank_and_perk_stats,
    get_rank_spec,
)
from bot.engine.skill_engine import calc_effective_skill_power
from bot.renderer.pool import RenderPool

STAGE_LABEL_VI = {
    "baby": "Ấu Long",
    "warrior": "Chiến Binh",
    "lord": "Chúa Tể",
}


def _write_bytes_safe(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _read_or_make_thumb_webp(src: Path, thumb_path: Path, max_dim: int) -> bytes:
    if thumb_path.exists() and thumb_path.stat().st_mtime >= src.stat().st_mtime:
        return thumb_path.read_bytes()
    with Image.open(src) as im:
        im.thumbnail((max_dim, max_dim), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        im.save(buf, format="WEBP", quality=82, method=1)
        out = buf.getvalue()
    _write_bytes_safe(thumb_path, out)
    return out


def _load_captcha_font(size: int = 34) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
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


def _build_wild_captcha_image(code: str, challenge: dict[str, Any] | None = None) -> Image.Image:
    """
    Generate a human-clear, anti-OCR distorted challenge PIL Image with IN-IMAGE Vietnamese instructions:
      - COLOR_FILTER: 3 YELLOW target chars + 2 RED decoy chars
      - MATH: mental arithmetic expression (e.g. '17 + 8 = ?')
      - REVERSE: 4 chars to type right-to-left
      - DIRECT: 4 chars to type left-to-right
    """
    rng = random.SystemRandom()
    w, h = 268, 92
    bg_r, bg_g, bg_b = rng.randint(12, 24), rng.randint(18, 32), rng.randint(38, 58)
    img = Image.new("RGBA", (w, h), (bg_r, bg_g, bg_b, 255))
    draw = ImageDraw.Draw(img)

    spec = challenge or {
        "mode": "DIRECT",
        "prompt_vi": "GÕ ĐÚNG 4 KÝ TỰ",
        "glyphs": [{"ch": ch, "role": "normal"} for ch in code[:6]],
        "display_text": code[:6],
    }
    mode = str(spec.get("mode", "DIRECT"))
    prompt_vi = str(spec.get("prompt_vi", "GÕ ĐÚNG 4 KÝ TỰ"))

    # Background noise dots & thin interference lines
    for _ in range(85):
        x, y = rng.randint(0, w - 1), rng.randint(24, h - 1)
        draw.point((x, y), fill=(rng.randint(70, 140), rng.randint(80, 150), rng.randint(110, 180), 160))
    for _ in range(4):
        x1, y1 = rng.randint(0, w // 3), rng.randint(26, h - 2)
        x2, y2 = rng.randint(w * 2 // 3, w - 1), rng.randint(26, h - 2)
        draw.line((x1, y1, x2, y2), fill=(rng.randint(80, 140), rng.randint(95, 160), rng.randint(130, 200), 135), width=2)

    # Top in-image instruction strip (forces Vision AI to read Vietnamese semantics, defeats plain OCR)
    header_bg = (30, 41, 59, 245) if mode != "COLOR_FILTER" else (48, 38, 14, 245)
    header_fg = (253, 224, 71, 255) if mode in ("COLOR_FILTER", "REVERSE") else (125, 211, 252, 255)
    draw.rectangle((0, 0, w, 24), fill=header_bg)
    draw.line((0, 24, w, 24), fill=(250, 204, 21, 140), width=1)
    hfont = _load_captcha_font(13)
    draw.text((w // 2, 12), prompt_vi, font=hfont, fill=header_fg, anchor="mm")

    palette = [
        (253, 224, 71, 255),
        (125, 211, 252, 255),
        (249, 168, 212, 255),
        (134, 239, 172, 255),
        (253, 186, 116, 255),
        (248, 250, 252, 255),
    ]

    if mode == "MATH":
        expr = str(spec.get("display_text", code))
        tokens = [t for t in expr.split(" ") if t]
        font = _load_captcha_font(31)
        step_x = max(40, (w - 28) // max(1, len(tokens)))
        start_x = max(12, (w - step_x * len(tokens)) // 2)
        for idx, tok in enumerate(tokens):
            glyph = Image.new("RGBA", (62, 56), (0, 0, 0, 0))
            gd = ImageDraw.Draw(glyph)
            col = (253, 224, 71, 255) if tok.isdigit() else (125, 211, 252, 255)
            gd.text((31, 28), tok, font=font, fill=col, anchor="mm")
            rotated = glyph.rotate(rng.uniform(-11.0, 11.0), resample=Image.Resampling.BICUBIC, expand=False)
            px = start_x + idx * step_x + rng.randint(-2, 2) - 8
            py = 28 + rng.randint(-3, 4)
            img.alpha_composite(rotated, (px, py))
    else:
        glyphs = list(spec.get("glyphs") or [{"ch": ch, "role": "normal"} for ch in code[:6]])
        n = max(1, len(glyphs))
        font = _load_captcha_font(34 if n <= 4 else 32)
        step_x = (w - 32) // n
        start_x = 16
        for idx, g in enumerate(glyphs):
            ch = str(g["ch"])
            role = str(g.get("role", "normal"))
            glyph = Image.new("RGBA", (56, 56), (0, 0, 0, 0))
            gd = ImageDraw.Draw(glyph)
            if mode == "COLOR_FILTER":
                col = (253, 224, 71, 255) if role == "target" else (244, 63, 94, 255)
            else:
                col = rng.choice(palette)
            gd.text((28, 28), ch, font=font, fill=col, anchor="mm")
            rotated = glyph.rotate(rng.uniform(-17.0, 17.0), resample=Image.Resampling.BICUBIC, expand=False)
            px = start_x + idx * step_x + rng.randint(-3, 3) - 4
            py = 28 + rng.randint(-4, 5)
            img.alpha_composite(rotated, (px, py))

    # Subtle foreground strike-through lines to break simple glyph-box OCR
    for _ in range(2):
        y1 = rng.randint(32, h - 10)
        y2 = rng.randint(32, h - 10)
        draw.line((8, y1, w - 8, y2), fill=(rng.randint(160, 220), rng.randint(170, 230), rng.randint(190, 240), 105), width=2)

    return img


def _make_wild_captcha_data_uri(code: str, challenge: dict[str, Any] | None = None) -> str:
    img = _build_wild_captcha_image(code, challenge=challenge)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return f"data:image/png;base64,{base64.b64encode(buf.getvalue()).decode('ascii')}"


class CardRenderer:
    """High-craft HTML/CSS -> WebP/JPEG/PNG renderer with Thumbnail + 7/7 Content-Hash Caching."""

    def __init__(
        self,
        pool: RenderPool,
        catalog: GameCatalog,
        assets_dir: Path,
        cache_dir: Path,
        lru_size: int = 256,
    ) -> None:
        self.pool = pool
        self.catalog = catalog
        self.assets_dir = Path(assets_dir)
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._thumbs_dir = self.cache_dir / "thumbs"
        self._thumbs_dir.mkdir(parents=True, exist_ok=True)
        self._lru_size = max(32, int(lru_size))
        self._lru: OrderedDict[str, bytes] = OrderedDict()
        self._race_ttl_cache: dict[str, tuple[float, int, bytes]] = {}
        self._asset_b64_cache: dict[tuple[str, int | None], str] = {}

        tpl_dir = Path(__file__).resolve().parent / "templates"
        self.env = Environment(
            loader=FileSystemLoader(str(tpl_dir)),
            autoescape=select_autoescape(["html"]),
        )

    @property
    def image_ext(self) -> str:
        fmt = getattr(self.pool, "default_format", "png")
        if fmt == "jpeg":
            return "jpg"
        return str(fmt)

    def filename(self, stem: str) -> str:
        clean = stem.rsplit(".", 1)[0] if "." in stem else stem
        return f"{clean}.{self.image_ext}"

    def attachment_url(self, stem: str) -> str:
        return f"attachment://{self.filename(stem)}"

    def discord_file(self, data: bytes, stem: str) -> discord.File:
        return discord.File(io.BytesIO(data), filename=self.filename(stem))

    def render_antibot_challenge_png(self, challenge: dict[str, Any]) -> bytes:
        """Render standalone 268x92 PNG challenge image (pure Pillow, <5ms, zero Chromium overhead)."""
        code = str(challenge.get("answer", ""))
        img = _build_wild_captcha_image(code, challenge=challenge)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    def _to_data_uri(self, path: Path, max_dim: int | None = None) -> str:
        if not path.exists():
            return ""
        resolved = str(path.resolve())
        cache_key = (resolved, max_dim)
        cached = self._asset_b64_cache.get(cache_key)
        if cached is not None:
            return cached

        if max_dim is not None:
            h = hashlib.md5(resolved.encode("utf-8")).hexdigest()[:12]
            thumb_path = self._thumbs_dir / f"{path.stem}_{h}_{max_dim}.webp"
            raw = _read_or_make_thumb_webp(path, thumb_path, max_dim)
            mime = "image/webp"
        else:
            raw = path.read_bytes()
            mime = "image/webp" if path.suffix.lower() == ".webp" else "image/png"

        uri = f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
        self._asset_b64_cache[cache_key] = uri
        return uri

    def _cache_key(self, payload: dict[str, Any]) -> str:
        tagged = {
            "_fmt": getattr(self.pool, "default_format", "png"),
            "_q": getattr(self.pool, "quality", 86),
            "_dsf": getattr(self.pool, "device_scale_factor", 1.0),
            **payload,
        }
        return hashlib.md5(json.dumps(tagged, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()

    def _cache_get_mem(self, key: str) -> bytes | None:
        data = self._lru.get(key)
        if data is not None:
            self._lru.move_to_end(key)
        return data

    def _cache_get(self, key: str) -> bytes | None:
        mem = self._cache_get_mem(key)
        if mem is not None:
            return mem
        disk_path = self.cache_dir / f"{key}.{self.image_ext}"
        if disk_path.exists():
            data = disk_path.read_bytes()
            self._cache_put_mem(key, data)
            return data
        return None

    def _cache_put_mem(self, key: str, data: bytes) -> None:
        self._lru[key] = data
        self._lru.move_to_end(key)
        while len(self._lru) > self._lru_size:
            self._lru.popitem(last=False)

    async def _cache_set(self, key: str, data: bytes, *, persist_disk: bool = True) -> None:
        self._cache_put_mem(key, data)
        if persist_disk:
            disk_path = self.cache_dir / f"{key}.{self.image_ext}"
            await asyncio.to_thread(_write_bytes_safe, disk_path, data)

    async def render_dragon_card(
        self,
        species_id: str,
        level: int = 1,
        stars: int = 0,
        is_shiny: bool = False,
        nickname: str | None = None,
        use_cache: bool = True,
        custom_skills: list[str] | None = None,
        skill_levels: list[int] | None = None,
        kills: int = 0,
        perks: list[dict[str, Any]] | None = None,
    ) -> bytes:
        species = self.catalog.dragons[species_id]
        eff_skills = list(custom_skills) if custom_skills and len(custom_skills) == 4 else list(species.skills)
        eff_levels = (
            [max(1, int(x)) for x in skill_levels]
            if skill_levels and len(skill_levels) == 4
            else [1, 1, 1, 1]
        )
        eff_kills = max(0, int(kills or 0))
        eff_perks = [
            {"perk_type": str(p["perk_type"]), "perk_level": int(p.get("perk_level", 1))}
            for p in (perks or [])
            if str(p.get("perk_type", "")) in PERK_SPECS
        ]
        stage = get_evolution_stage(level)
        sprite_path = self.assets_dir / "dragons" / f"{species.id}_{species.slug}" / f"{stage}.webp"
        sprite_mtime = int(sprite_path.stat().st_mtime) if sprite_path.exists() else 0

        cache_key = self._cache_key(
            {
                "v": 4,
                "kind": "dragon_card",
                "species_id": species_id,
                "level": level,
                "stars": stars,
                "is_shiny": bool(is_shiny),
                "nickname": nickname or "",
                "skills": eff_skills,
                "skill_levels": eff_levels,
                "kills": eff_kills,
                "perks": eff_perks,
                "sprite_mtime": sprite_mtime,
            }
        )
        if use_cache:
            cached = self._cache_get(cache_key)
            if cached is not None:
                return cached

        stats = apply_rank_and_perk_stats(calc_stats(species, level, stars), kills=eff_kills, perks=eff_perks)
        rank_spec = get_rank_spec(eff_kills)
        rank_ctx = (
            {
                "emoji": rank_spec.emoji,
                "name_vi": rank_spec.name_vi,
                "bonus_pct": int(round(rank_spec.stat_bonus_pct * 100)),
                "kills": eff_kills,
            }
            if rank_spec.short_label
            else None
        )
        perks_ctx = [
            {
                "emoji": PERK_SPECS[p["perk_type"]].emoji,
                "name_vi": PERK_SPECS[p["perk_type"]].name_vi.replace("Ngọc ", ""),
                "level": p["perk_level"],
            }
            for p in eff_perks
        ]
        gpm = calc_gold_per_min(species, level, stars)
        primary_el = self.catalog.elements[species.primary_element]
        rarity_meta = RARITY_META[species.rarity]

        elements_ctx = [self.catalog.elements[e].model_dump() for e in species.elements]
        weak_ctx = [self.catalog.elements[e].model_dump() for e in primary_el.weak_against]
        strong_ctx = [self.catalog.elements[e].model_dump() for e in primary_el.strong_against]

        skills_ctx = []
        unlock_levels = (1, 1, 10, 25)
        for idx, sk_id in enumerate(eff_skills):
            sk = self.catalog.skills[sk_id]
            el = self.catalog.elements[sk.element]
            sk_lv = eff_levels[idx]
            skills_ctx.append(
                {
                    "id": sk.id,
                    "name_vi": sk.name_vi,
                    "power": calc_effective_skill_power(sk.power, sk_lv),
                    "base_power": sk.power,
                    "skill_level": sk_lv,
                    "cooldown": sk.cooldown,
                    "description_vi": sk.description_vi,
                    "element_emoji": el.emoji,
                    "element_color": el.color,
                    "unlocked": level >= unlock_levels[idx],
                    "unlock_lv": unlock_levels[idx],
                    "is_signature": sk.id.startswith("SIG_"),
                    "is_custom": sk.id != species.skills[idx],
                }
            )

        passive_ctx = (
            self.catalog.passives[species.passive_id].model_dump()
            if species.passive_id
            else None
        )

        # Stat progress bar percentages relative to Heroic Lv40 5* ceiling
        stat_pct = {
            "hp": min(100, int(stats["hp"] / 28000 * 100)),
            "atk": min(100, int(stats["atk"] / 6100 * 100)),
            "spd": min(100, int(stats["spd"] / 135 * 100)),
        }

        tpl = self.env.get_template("dragon_card.html")
        html_str = tpl.render(
            dragon=species.model_dump(),
            display_name=nickname or species.name_vi,
            level=level,
            stars=stars,
            is_shiny=is_shiny,
            stage=stage,
            stage_label=STAGE_LABEL_VI[stage],
            sprite_uri=self._to_data_uri(sprite_path),
            rarity=rarity_meta,
            primary_el=primary_el.model_dump(),
            elements=elements_ctx,
            weak_against=weak_ctx,
            strong_against=strong_ctx,
            stats=stats,
            stat_pct=stat_pct,
            gold_per_min=gpm,
            skills=skills_ctx,
            passive=passive_ctx,
            combat_rank=rank_ctx,
            perks=perks_ctx,
        )
        img_bytes = await self.pool.render_html(html_str, width=960, height=560, selector="#canvas")
        if use_cache:
            await self._cache_set(cache_key, img_bytes, persist_disk=True)
        return img_bytes

    async def render_island_view(
        self,
        username: str,
        island_slot: int,
        max_islands: int,
        gold: int,
        food: int,
        gems: int,
        arena_elo: int,
        habitats: list[dict[str, Any]],
        use_cache: bool = True,
    ) -> bytes:
        """Render 1200x720 2.5D Floating Island screen showing up to 6 habitat plots and perched dragons."""
        slots_by_idx = {h["grid_slot"]: h for h in habitats}
        cache_plots: list[dict[str, Any]] = []
        for idx in range(1, 7):
            h = slots_by_idx.get(idx)
            if h is None:
                cache_plots.append({"slot": idx, "occ": False})
                continue
            el = self.catalog.elements[h["element"]]
            all_hab_dragons = h.get("dragons", [])
            hab_lv = int(h.get("level", 1))
            max_d = int(
                h.get(
                    "max_dragons",
                    el.habitat.max_dragons_lv3
                    if hab_lv >= 3
                    else (el.habitat.max_dragons_lv2 if hab_lv == 2 else el.habitat.max_dragons_lv1),
                )
            )
            cap = max(1, int(h.get("capacity_gold", el.habitat.base_capacity_gold)))
            stored = min(cap, int(h.get("stored_gold", 0)))
            cache_plots.append(
                {
                    "slot": idx,
                    "el": el.code,
                    "lv": hab_lv,
                    "cnt": len(all_hab_dragons),
                    "max_d": max_d,
                    "stored": stored,
                    "cap": cap,
                    "dragons": [
                        [str(d["species_id"]), int(d["level"]), int(d.get("stars", 0)), bool(d.get("is_shiny", False))]
                        for d in all_hab_dragons[:4]
                    ],
                }
            )

        cache_key = self._cache_key(
            {
                "v": 2,
                "kind": "island_view",
                "username": username,
                "island_slot": int(island_slot),
                "max_islands": int(max_islands),
                "gold": int(gold),
                "food": int(food),
                "gems": int(gems),
                "arena_elo": int(arena_elo),
                "plots": cache_plots,
            }
        )
        if use_cache:
            cached = self._cache_get_mem(cache_key)
            if cached is not None:
                return cached

        plots: list[dict[str, Any]] = []
        for idx in range(1, 7):
            h = slots_by_idx.get(idx)
            if h is None:
                plots.append({"grid_slot": idx, "occupied": False})
                continue
            el = self.catalog.elements[h["element"]]
            hab_uri = self._to_data_uri(self.assets_dir / "habitats" / f"{el.code.lower()}.webp")
            dragons_rendered = []
            all_hab_dragons = h.get("dragons", [])
            for d in all_hab_dragons[:4]:
                sp = self.catalog.dragons[d["species_id"]]
                stage = get_evolution_stage(d["level"])
                sp_path = self.assets_dir / "dragons" / f"{sp.id}_{sp.slug}" / f"{stage}.webp"
                dragons_rendered.append(
                    {
                        "name_vi": sp.name_vi,
                        "level": d["level"],
                        "stars": d.get("stars", 0),
                        "is_shiny": d.get("is_shiny", False),
                        "sprite_uri": self._to_data_uri(sp_path, max_dim=144),
                    }
                )
            hab_lv = int(h.get("level", 1))
            max_d = int(
                h.get(
                    "max_dragons",
                    el.habitat.max_dragons_lv3
                    if hab_lv >= 3
                    else (el.habitat.max_dragons_lv2 if hab_lv == 2 else el.habitat.max_dragons_lv1),
                )
            )
            cap = max(1, int(h.get("capacity_gold", el.habitat.base_capacity_gold)))
            stored = min(cap, int(h.get("stored_gold", 0)))
            pct = int(stored / cap * 100)
            plots.append(
                {
                    "grid_slot": idx,
                    "occupied": True,
                    "element": el.model_dump(),
                    "level": hab_lv,
                    "habitat_uri": hab_uri,
                    "dragons": dragons_rendered,
                    "dragon_count": len(all_hab_dragons),
                    "max_dragons": max_d,
                    "stored_gold": stored,
                    "capacity_gold": cap,
                    "gold_pct": pct,
                    "is_full": pct >= 95,
                }
            )

        tpl = self.env.get_template("island_view.html")
        html_str = tpl.render(
            username=username,
            island_slot=island_slot,
            max_islands=max_islands,
            gold=gold,
            food=food,
            gems=gems,
            arena_elo=arena_elo,
            plots=plots,
        )
        img_bytes = await self.pool.render_html(html_str, width=1200, height=720, selector="#canvas")
        if use_cache:
            self._cache_put_mem(cache_key, img_bytes)
        return img_bytes

    @staticmethod
    def _fmt_duration(seconds: int) -> str:
        s = max(0, int(seconds))
        h, rem = divmod(s, 3600)
        m, sec = divmod(rem, 60)
        if h > 0:
            return f"{h:02d}:{m:02d}:{sec:02d}"
        return f"{m:02d}:{sec:02d}"

    async def render_breeding_hatchery(
        self,
        username: str,
        state: dict[str, Any],
        use_cache: bool = True,
    ) -> bytes:
        """Render 1000x560 Breeding Chamber & Hatchery visual status (species stays hidden!)."""
        primary_breed = None
        cache_breed = None
        if state["breeding_slots"]:
            b = state["breeding_slots"][0]
            sp1 = self.catalog.dragons[b["parent1_species_id"]]
            sp2 = self.catalog.dragons[b["parent2_species_id"]]
            el = self.catalog.elements[b["egg_element"]]
            p1_stage = get_evolution_stage(b["parent1_level"])
            p2_stage = get_evolution_stage(b["parent2_level"])
            rem_str = self._fmt_duration(b["remaining_sec"])
            primary_breed = {
                "p1_name": sp1.name_vi,
                "p1_level": b["parent1_level"],
                "p1_uri": self._to_data_uri(
                    self.assets_dir / "dragons" / f"{sp1.id}_{sp1.slug}" / f"{p1_stage}.webp", max_dim=256
                ),
                "p2_name": sp2.name_vi,
                "p2_level": b["parent2_level"],
                "p2_uri": self._to_data_uri(
                    self.assets_dir / "dragons" / f"{sp2.id}_{sp2.slug}" / f"{p2_stage}.webp", max_dim=256
                ),
                "egg_el_emoji": el.emoji,
                "egg_uri": self._to_data_uri(self.assets_dir / "eggs" / f"{el.code.lower()}.webp", max_dim=160),
                "remaining_str": rem_str,
                "ready": b["ready"],
                "speedup_gems": b["speedup_gems"],
            }
            cache_breed = [
                sp1.id, int(b["parent1_level"]), sp2.id, int(b["parent2_level"]),
                el.code, rem_str, bool(b["ready"]), int(b["speedup_gems"]),
            ]

        hatch_by_idx = {h["slot_index"]: h for h in state["hatchery_slots"]}
        max_hatch = int(state["max_hatch_slots"])
        hatch_cards = []
        cache_hatch = []
        for idx in range(1, 5):
            if idx > max_hatch:
                hatch_cards.append({"slot_index": idx, "state": "LOCKED"})
                cache_hatch.append([idx, "LOCKED"])
            elif idx not in hatch_by_idx:
                hatch_cards.append({"slot_index": idx, "state": "EMPTY"})
                cache_hatch.append([idx, "EMPTY"])
            else:
                h = hatch_by_idx[idx]
                el = self.catalog.elements[h["egg_element"]]
                rem_str = self._fmt_duration(h["remaining_sec"])
                hatch_cards.append(
                    {
                        "slot_index": idx,
                        "state": "ACTIVE",
                        "egg_el_emoji": el.emoji,
                        "egg_uri": self._to_data_uri(self.assets_dir / "eggs" / f"{el.code.lower()}.webp", max_dim=128),
                        "source": h["source"],
                        "progress_pct": h["progress_pct"],
                        "ready": h["ready"],
                        "remaining_str": rem_str,
                        "speedup_gems": h["speedup_gems"],
                    }
                )
                cache_hatch.append(
                    [idx, "ACTIVE", el.code, str(h["source"]), int(h["progress_pct"]), bool(h["ready"]), rem_str, int(h["speedup_gems"])]
                )

        cache_key = self._cache_key(
            {
                "v": 2,
                "kind": "breeding_hatchery",
                "username": username,
                "max_breed": int(state["max_breed_slots"]),
                "max_hatch": max_hatch,
                "active_breed": len(state["breeding_slots"]),
                "active_hatch": len(state["hatchery_slots"]),
                "pity": int(state["pity_breed"]),
                "breed": cache_breed,
                "hatch": cache_hatch,
            }
        )
        if use_cache:
            cached = self._cache_get_mem(cache_key)
            if cached is not None:
                return cached

        tpl = self.env.get_template("breeding_hatchery.html")
        html_str = tpl.render(
            username=username,
            max_breed_slots=state["max_breed_slots"],
            max_hatch_slots=max_hatch,
            active_breed_count=len(state["breeding_slots"]),
            active_hatch_count=len(state["hatchery_slots"]),
            pity_breed=state["pity_breed"],
            primary_breed=primary_breed,
            hatch_cards=hatch_cards,
        )
        img_bytes = await self.pool.render_html(html_str, width=1000, height=560, selector="#canvas")
        if use_cache:
            self._cache_put_mem(cache_key, img_bytes)
        return img_bytes

    async def render_evolution_splash(
        self,
        username: str,
        species_id: str,
        old_level: int,
        new_level: int,
        stars: int = 0,
        is_shiny: bool = False,
        nickname: str | None = None,
        use_cache: bool = True,
    ) -> bytes:
        """Render 960x520 Evolution Splash screen when crossing Lv10 (Warrior) or Lv25 (Lord)."""
        species = self.catalog.dragons[species_id]
        old_stage = get_evolution_stage(old_level)
        new_stage = get_evolution_stage(new_level)
        ddir = self.assets_dir / "dragons" / f"{species.id}_{species.slug}"
        old_path = ddir / f"{old_stage}.webp"
        new_path = ddir / f"{new_stage}.webp"
        mtime_pair = (
            int(old_path.stat().st_mtime) if old_path.exists() else 0,
            int(new_path.stat().st_mtime) if new_path.exists() else 0,
        )

        cache_key = self._cache_key(
            {
                "v": 2,
                "kind": "evolution_splash",
                "username": username,
                "species_id": species_id,
                "old_level": int(old_level),
                "new_level": int(new_level),
                "stars": int(stars),
                "is_shiny": bool(is_shiny),
                "nickname": nickname or "",
                "mtimes": mtime_pair,
            }
        )
        if use_cache:
            cached = self._cache_get(cache_key)
            if cached is not None:
                return cached

        new_stats = calc_stats(species, new_level, stars)
        rarity = RARITY_META[species.rarity]

        unlocked_skill = None
        if new_stage == "warrior":
            sk = self.catalog.skills[species.skills[2]]
            unlocked_skill = {"name_vi": sk.name_vi, "power": sk.power, "emoji": self.catalog.elements[sk.element].emoji}
        elif new_stage == "lord":
            sk = self.catalog.skills[species.skills[3]]
            unlocked_skill = {"name_vi": sk.name_vi, "power": sk.power, "emoji": self.catalog.elements[sk.element].emoji}

        tpl = self.env.get_template("evolution_splash.html")
        html_str = tpl.render(
            username=username,
            dragon=species.model_dump(),
            display_name=nickname or species.name_vi,
            rarity=rarity,
            is_shiny=is_shiny,
            old_level=old_level,
            new_level=new_level,
            old_stage_label=STAGE_LABEL_VI[old_stage],
            new_stage_label=STAGE_LABEL_VI[new_stage],
            old_uri=self._to_data_uri(old_path),
            new_uri=self._to_data_uri(new_path),
            new_stats=new_stats,
            unlocked_skill=unlocked_skill,
        )
        img_bytes = await self.pool.render_html(html_str, width=960, height=520, selector="#canvas")
        if use_cache:
            await self._cache_set(cache_key, img_bytes, persist_disk=True)
        return img_bytes

    async def render_wild_spawn(
        self,
        species_id: str,
        is_shiny: bool = False,
        party_buff_active: bool = False,
        use_cache: bool = True,
        captcha_code: str = "",
        challenge: dict[str, Any] | None = None,
    ) -> bytes:
        """Render 880x480 Wild Chat Spawn silhouette + anti-pixel aura + floating dynamic challenge."""
        species = self.catalog.dragons[species_id]
        sil_path = self.assets_dir / "dragons" / f"{species.id}_{species.slug}" / "silhouette.webp"
        sil_mtime = int(sil_path.stat().st_mtime) if sil_path.exists() else 0

        # Unique per-spawn CAPTCHA renders bypass disk cache to avoid bloat & ensure fresh noise/position
        has_challenge = bool(captcha_code or challenge)
        effective_cache = use_cache and not has_challenge
        cache_key = self._cache_key(
            {
                "v": 5,
                "kind": "wild_spawn",
                "species_id": species_id,
                "is_shiny": bool(is_shiny),
                "party_buff_active": bool(party_buff_active),
                "sil_mtime": sil_mtime,
            }
        )
        if effective_cache:
            cached = self._cache_get(cache_key)
            if cached is not None:
                return cached

        hint_el = self.catalog.elements[species.primary_element]
        rng = random.SystemRandom() if has_challenge else random.Random(f"{species_id}:{is_shiny}")
        captcha_uri = _make_wild_captcha_data_uri(captcha_code, challenge=challenge) if has_challenge else ""

        # Randomize floating CAPTCHA box corner + jitter to defeat fixed-coordinate crop scripts
        corner = rng.choice(("tl", "tr", "bl", "br"))
        hx = rng.randint(4, 34)
        vy = rng.randint(6, 26)
        pos_map = {
            "tl": f"top:{vy}px; left:{hx}px;",
            "tr": f"top:{vy}px; right:{hx}px;",
            "bl": f"bottom:{vy}px; left:{hx}px;",
            "br": f"bottom:{vy}px; right:{hx}px;",
        }
        captcha_style = pos_map[corner]

        tpl = self.env.get_template("wild_spawn.html")
        html_str = tpl.render(
            hint_el=hint_el.model_dump(),
            is_shiny=is_shiny,
            party_buff_active=party_buff_active,
            silhouette_uri=self._to_data_uri(sil_path),
            captcha_uri=captcha_uri,
            captcha_style=captcha_style,
            ring_dx=rng.randint(-36, 36),
            ring_dy=rng.randint(-12, 12),
            bg_x=rng.randint(36, 64),
            bg_y=rng.randint(38, 56),
        )
        img_bytes = await self.pool.render_html(html_str, width=880, height=480, selector="#canvas")
        if effective_cache:
            await self._cache_set(cache_key, img_bytes, persist_disk=True)
        return img_bytes

    async def render_battle_3v3(self, state: Any, rule_name: str, use_cache: bool = True) -> bytes:
        """Render 1200x640 3v3 Colosseum screen from BattleState."""
        st_labels = {
            "burn": "🔥 Đốt",
            "poison": "☠️ Độc",
            "stun": "💫 Choáng",
            "freeze": "❄️ Băng",
            "stasis": "⏳ Đình Trệ",
            "paralyze": "⚡ Tê Liệt",
            "blind": "☀️ Chói",
            "vulnerable": "💔 Dễ Tổn",
            "buff_atk": "⚔️ +ATK",
            "buff_spd": "💨 +SPD",
            "buff_dr": "🛡️ +DEF",
            "debuff_atk": "⬇️ -ATK",
            "debuff_spd": "🐌 -SPD",
            "anti_heal": "🚫 Hồi Máu",
        }

        def _serialize_unit(u: Any, is_active: bool) -> tuple[dict[str, Any], list[Any]]:
            sp = self.catalog.dragons[u.species_id]
            stage = get_evolution_stage(u.level)
            sp_path = self.assets_dir / "dragons" / f"{sp.id}_{sp.slug}" / f"{stage}.webp"
            hp_pct = max(0, min(100, int(u.hp / max(1, u.max_hp) * 100)))
            hp_cls = "low" if hp_pct <= 25 else ("mid" if hp_pct <= 55 else "")
            tags = [st_labels.get(k, k) for k in u.statuses.keys()]
            view_dict = {
                "name_vi": u.name_vi,
                "rarity": u.rarity,
                "level": u.level,
                "stars": u.stars,
                "hp": u.hp,
                "max_hp": u.max_hp,
                "hp_pct": hp_pct,
                "hp_cls": hp_cls,
                "alive": u.alive,
                "shield": u.shield,
                "titan_shield": u.titan_shield_active,
                "elements_str": "".join(self.catalog.elements[e].emoji for e in u.elements),
                "status_tags": tags,
                "sprite_uri": self._to_data_uri(sp_path, max_dim=None if is_active else 128),
            }
            sig = [
                sp.id, stage, int(u.level), int(u.stars), int(u.hp), int(u.max_hp),
                bool(u.alive), int(u.shield), bool(u.titan_shield_active), tags,
            ]
            return view_dict, sig

        p1_pairs = [_serialize_unit(u, i == state.p1_active) for i, u in enumerate(state.p1_team)]
        p2_pairs = [_serialize_unit(u, i == state.p2_active) for i, u in enumerate(state.p2_team)]
        p1_ser = [p[0] for p in p1_pairs]
        p2_ser = [p[0] for p in p2_pairs]
        p1_act = p1_ser[state.p1_active]
        p2_act = p2_ser[state.p2_active]
        p1_bench = [u for i, u in enumerate(p1_ser) if i != state.p1_active]
        p2_bench = [u for i, u in enumerate(p2_ser) if i != state.p2_active]
        winner_name = (
            state.p1_name if state.winner_side == 1 else (state.p2_name if state.winner_side == 2 else None)
        )
        recent_logs = [line.replace("**", "") for line in state.logs[-3:]]

        cache_key = self._cache_key(
            {
                "v": 2,
                "kind": "battle_3v3",
                "p1_name": state.p1_name,
                "p2_name": state.p2_name,
                "p1_act": int(state.p1_active),
                "p2_act": int(state.p2_active),
                "p1_sig": [p[1] for p in p1_pairs],
                "p2_sig": [p[1] for p in p2_pairs],
                "rule_name": rule_name,
                "turn": int(state.turn),
                "winner": winner_name or "",
                "last_hit": state.last_hit or {},
                "logs": recent_logs,
            }
        )
        if use_cache:
            cached = self._cache_get_mem(cache_key)
            if cached is not None:
                return cached

        tpl = self.env.get_template("battle_3v3.html")
        html_str = tpl.render(
            p1_name=state.p1_name,
            p2_name=state.p2_name,
            p1_team=p1_ser,
            p2_team=p2_ser,
            p1_act=p1_act,
            p2_act=p2_act,
            p1_bench=p1_bench,
            p2_bench=p2_bench,
            rule_name=rule_name,
            turn=state.turn,
            winner_name=winner_name,
            last_hit=state.last_hit,
            recent_logs=recent_logs,
        )
        img_bytes = await self.pool.render_html(html_str, width=1200, height=640, selector="#canvas")
        if use_cache:
            self._cache_put_mem(cache_key, img_bytes)
        return img_bytes

    async def render_heroic_race(
        self,
        season_no: int,
        heroic_species_id: str,
        remaining_sec: int,
        leaderboard: list[dict[str, Any]],
        max_lap: int | None = None,
        use_cache: bool = True,
    ) -> bytes:
        """Render 1200x680 13-Player Heroic Race Track & Standings (shared 15s TTL cache)."""
        sp = self.catalog.dragons[heroic_species_id]
        heroic_path = self.assets_dir / "dragons" / f"{sp.id}_{sp.slug}" / "lord.webp"
        palette = [
            "#facc15", "#38bdf8", "#f472b6", "#4ade80", "#fb923c",
            "#a78bfa", "#2dd4bf", "#f87171", "#fde047", "#60a5fa",
            "#c084fc", "#34d399", "#fbbf24",
        ]
        from bot.engine.race_engine import (
            MAX_RACE_LAP,
            NODES_PER_LAP,
            get_race_milestone_lap,
            get_race_qualify_lap,
        )

        inferred_max_lap = max_lap
        if inferred_max_lap is None and leaderboard:
            inferred_max_lap = leaderboard[0].get("max_lap")
        eff_max_lap = max(1, int(inferred_max_lap or MAX_RACE_LAP))
        total_nodes = eff_max_lap * NODES_PER_LAP
        qualify_lap = get_race_qualify_lap(eff_max_lap)
        milestone_lap = get_race_milestone_lap(eff_max_lap)

        racers = []
        for idx, r in enumerate(leaderboard[:14]):
            nodes = int(r["nodes_cleared"])
            frac = r["progress_count"] / max(1, r["target_count"]) if not r.get("finished_at") else 0.0
            pct = max(4, min(97, int(((nodes + frac) / float(total_nodes)) * 100)))
            uname = r.get("username") or f"P{r['user_id']}"
            racers.append(
                {
                    "rank": r["rank"],
                    "username": uname,
                    "initials": uname[:2].upper(),
                    "badge_color": palette[idx % len(palette)],
                    "lap": r["lap"],
                    "node": r["node"],
                    "progress_count": r["progress_count"],
                    "target_count": r["target_count"],
                    "task_label": r["task_label"],
                    "finished": r.get("finished_at") is not None,
                    "track_pct": pct,
                }
            )

        # Shared 15s TTL cache keyed by standings (so 13 players opening /duarong share 1 render)
        race_sig = self._cache_key(
            {
                "v": 3,
                "kind": "heroic_race",
                "season_no": int(season_no),
                "max_lap": eff_max_lap,
                "heroic_species_id": heroic_species_id,
                "total": len(leaderboard),
                "racers": racers,
            }
        )
        now_mono = time.monotonic()
        rem_int = max(0, int(remaining_sec))
        if use_cache and race_sig in self._race_ttl_cache:
            ts, cached_rem, cached_bytes = self._race_ttl_cache[race_sig]
            if (now_mono - ts) < 15.0 and abs(cached_rem - rem_int) <= 20:
                return cached_bytes

        days, rem = divmod(rem_int, 86400)
        hrs = rem // 3600
        time_left_str = f"{days} ngày {hrs} giờ" if days > 0 else self._fmt_duration(rem)
        qualify_pct = max(5, min(90, round(((qualify_lap - 1) * NODES_PER_LAP / float(total_nodes)) * 100)))
        milestone_pct = (
            max(10, min(95, round(((milestone_lap - 1) * NODES_PER_LAP / float(total_nodes)) * 100)))
            if milestone_lap is not None
            else None
        )

        tpl = self.env.get_template("heroic_race.html")
        html_str = tpl.render(
            season_no=season_no,
            total_racers=len(leaderboard),
            max_lap=eff_max_lap,
            qualify_lap=qualify_lap,
            milestone_lap=milestone_lap,
            qualify_pct=qualify_pct,
            milestone_pct=milestone_pct,
            heroic_name=sp.name_vi,
            heroic_uri=self._to_data_uri(heroic_path, max_dim=160),
            time_left_str=time_left_str,
            racers=racers,
        )
        img_bytes = await self.pool.render_html(html_str, width=1200, height=680, selector="#canvas")
        if use_cache:
            if len(self._race_ttl_cache) > 16:
                self._race_ttl_cache.clear()
            self._race_ttl_cache[race_sig] = (now_mono, rem_int, img_bytes)
        return img_bytes
