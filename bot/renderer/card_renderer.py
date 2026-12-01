from __future__ import annotations

import base64
import hashlib
import json
from collections import OrderedDict
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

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


class CardRenderer:
    """High-craft HTML/CSS -> PNG renderer with Content-Hash Disk + LRU caching."""

    def __init__(
        self,
        pool: RenderPool,
        catalog: GameCatalog,
        assets_dir: Path,
        cache_dir: Path,
        lru_size: int = 128,
    ) -> None:
        self.pool = pool
        self.catalog = catalog
        self.assets_dir = Path(assets_dir)
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._lru_size = lru_size
        self._lru: OrderedDict[str, bytes] = OrderedDict()
        self._asset_b64_cache: dict[str, str] = {}

        tpl_dir = Path(__file__).resolve().parent / "templates"
        self.env = Environment(
            loader=FileSystemLoader(str(tpl_dir)),
            autoescape=select_autoescape(["html"]),
        )

    def _to_data_uri(self, path: Path) -> str:
        key = str(path.resolve())
        if key in self._asset_b64_cache:
            return self._asset_b64_cache[key]
        if not path.exists():
            return ""
        mime = "image/webp" if path.suffix.lower() == ".webp" else "image/png"
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        uri = f"data:{mime};base64,{b64}"
        self._asset_b64_cache[key] = uri
        return uri

    def _cache_get(self, key: str) -> bytes | None:
        if key in self._lru:
            self._lru.move_to_end(key)
            return self._lru[key]
        disk_path = self.cache_dir / f"{key}.png"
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

    def _cache_set(self, key: str, data: bytes) -> None:
        self._cache_put_mem(key, data)
        (self.cache_dir / f"{key}.png").write_bytes(data)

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

        cache_payload = {
            "v": 3,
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
        cache_key = hashlib.md5(json.dumps(cache_payload, sort_keys=True).encode()).hexdigest()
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
        png_bytes = await self.pool.render_html_to_png(html_str, width=960, height=560, selector="#canvas")
        if use_cache:
            self._cache_set(cache_key, png_bytes)
        return png_bytes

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
    ) -> bytes:
        """Render 1200x720 2.5D Floating Island screen showing up to 6 habitat plots and perched dragons."""
        slots_by_idx = {h["grid_slot"]: h for h in habitats}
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
                        "sprite_uri": self._to_data_uri(sp_path),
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
        return await self.pool.render_html_to_png(html_str, width=1200, height=720, selector="#canvas")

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
    ) -> bytes:
        """Render 1000x560 Breeding Chamber & Hatchery visual status (species stays hidden!)."""
        primary_breed = None
        if state["breeding_slots"]:
            b = state["breeding_slots"][0]
            sp1 = self.catalog.dragons[b["parent1_species_id"]]
            sp2 = self.catalog.dragons[b["parent2_species_id"]]
            el = self.catalog.elements[b["egg_element"]]
            p1_stage = get_evolution_stage(b["parent1_level"])
            p2_stage = get_evolution_stage(b["parent2_level"])
            primary_breed = {
                "p1_name": sp1.name_vi,
                "p1_level": b["parent1_level"],
                "p1_uri": self._to_data_uri(self.assets_dir / "dragons" / f"{sp1.id}_{sp1.slug}" / f"{p1_stage}.webp"),
                "p2_name": sp2.name_vi,
                "p2_level": b["parent2_level"],
                "p2_uri": self._to_data_uri(self.assets_dir / "dragons" / f"{sp2.id}_{sp2.slug}" / f"{p2_stage}.webp"),
                "egg_el_emoji": el.emoji,
                "egg_uri": self._to_data_uri(self.assets_dir / "eggs" / f"{el.code.lower()}.webp"),
                "remaining_str": self._fmt_duration(b["remaining_sec"]),
                "ready": b["ready"],
                "speedup_gems": b["speedup_gems"],
            }

        hatch_by_idx = {h["slot_index"]: h for h in state["hatchery_slots"]}
        max_hatch = int(state["max_hatch_slots"])
        hatch_cards = []
        for idx in range(1, 5):
            if idx > max_hatch:
                hatch_cards.append({"slot_index": idx, "state": "LOCKED"})
            elif idx not in hatch_by_idx:
                hatch_cards.append({"slot_index": idx, "state": "EMPTY"})
            else:
                h = hatch_by_idx[idx]
                el = self.catalog.elements[h["egg_element"]]
                hatch_cards.append(
                    {
                        "slot_index": idx,
                        "state": "ACTIVE",
                        "egg_el_emoji": el.emoji,
                        "egg_uri": self._to_data_uri(self.assets_dir / "eggs" / f"{el.code.lower()}.webp"),
                        "source": h["source"],
                        "progress_pct": h["progress_pct"],
                        "ready": h["ready"],
                        "remaining_str": self._fmt_duration(h["remaining_sec"]),
                        "speedup_gems": h["speedup_gems"],
                    }
                )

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
        return await self.pool.render_html_to_png(html_str, width=1000, height=560, selector="#canvas")

    async def render_evolution_splash(
        self,
        username: str,
        species_id: str,
        old_level: int,
        new_level: int,
        stars: int = 0,
        is_shiny: bool = False,
        nickname: str | None = None,
    ) -> bytes:
        """Render 960x520 Evolution Splash screen when crossing Lv10 (Warrior) or Lv25 (Lord)."""
        species = self.catalog.dragons[species_id]
        old_stage = get_evolution_stage(old_level)
        new_stage = get_evolution_stage(new_level)
        new_stats = calc_stats(species, new_level, stars)
        rarity = RARITY_META[species.rarity]

        unlocked_skill = None
        if new_stage == "warrior":
            sk = self.catalog.skills[species.skills[2]]
            unlocked_skill = {"name_vi": sk.name_vi, "power": sk.power, "emoji": self.catalog.elements[sk.element].emoji}
        elif new_stage == "lord":
            sk = self.catalog.skills[species.skills[3]]
            unlocked_skill = {"name_vi": sk.name_vi, "power": sk.power, "emoji": self.catalog.elements[sk.element].emoji}

        ddir = self.assets_dir / "dragons" / f"{species.id}_{species.slug}"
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
            old_uri=self._to_data_uri(ddir / f"{old_stage}.webp"),
            new_uri=self._to_data_uri(ddir / f"{new_stage}.webp"),
            new_stats=new_stats,
            unlocked_skill=unlocked_skill,
        )
        return await self.pool.render_html_to_png(html_str, width=960, height=520, selector="#canvas")

    async def render_wild_spawn(
        self,
        species_id: str,
        is_shiny: bool = False,
        party_buff_active: bool = False,
    ) -> bytes:
        """Render 880x480 Wild Chat Spawn silhouette + elemental color clue."""
        species = self.catalog.dragons[species_id]
        hint_el = self.catalog.elements[species.primary_element]
        rarity = RARITY_META[species.rarity]
        sil_path = self.assets_dir / "dragons" / f"{species.id}_{species.slug}" / "silhouette.webp"

        tpl = self.env.get_template("wild_spawn.html")
        html_str = tpl.render(
            hint_el=hint_el.model_dump(),
            rarity=rarity,
            rarity_code=species.rarity,
            is_shiny=is_shiny,
            party_buff_active=party_buff_active,
            silhouette_uri=self._to_data_uri(sil_path),
        )
        return await self.pool.render_html_to_png(html_str, width=880, height=480, selector="#canvas")

    async def render_battle_3v3(self, state: Any, rule_name: str) -> bytes:
        """Render 1200x640 3v3 Colosseum screen from BattleState."""
        def _serialize_unit(u: Any) -> dict[str, Any]:
            sp = self.catalog.dragons[u.species_id]
            stage = get_evolution_stage(u.level)
            sp_path = self.assets_dir / "dragons" / f"{sp.id}_{sp.slug}" / f"{stage}.webp"
            hp_pct = max(0, min(100, int(u.hp / max(1, u.max_hp) * 100)))
            hp_cls = "low" if hp_pct <= 25 else ("mid" if hp_pct <= 55 else "")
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
            return {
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
                "status_tags": [st_labels.get(k, k) for k in u.statuses.keys()],
                "sprite_uri": self._to_data_uri(sp_path),
            }

        p1_ser = [_serialize_unit(u) for u in state.p1_team]
        p2_ser = [_serialize_unit(u) for u in state.p2_team]
        p1_act = p1_ser[state.p1_active]
        p2_act = p2_ser[state.p2_active]
        p1_bench = [u for i, u in enumerate(p1_ser) if i != state.p1_active]
        p2_bench = [u for i, u in enumerate(p2_ser) if i != state.p2_active]
        winner_name = (
            state.p1_name if state.winner_side == 1 else (state.p2_name if state.winner_side == 2 else None)
        )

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
            recent_logs=[line.replace("**", "") for line in state.logs[-3:]],
        )
        return await self.pool.render_html_to_png(html_str, width=1200, height=640, selector="#canvas")

    async def render_heroic_race(
        self,
        season_no: int,
        heroic_species_id: str,
        remaining_sec: int,
        leaderboard: list[dict[str, Any]],
    ) -> bytes:
        """Render 1200x680 13-Player Heroic Race Track & Standings PNG."""
        sp = self.catalog.dragons[heroic_species_id]
        heroic_path = self.assets_dir / "dragons" / f"{sp.id}_{sp.slug}" / "lord.webp"
        palette = [
            "#facc15", "#38bdf8", "#f472b6", "#4ade80", "#fb923c",
            "#a78bfa", "#2dd4bf", "#f87171", "#fde047", "#60a5fa",
            "#c084fc", "#34d399", "#fbbf24",
        ]
        from bot.engine.race_engine import MAX_RACE_LAP, QUALIFY_LAP, TOTAL_RACE_NODES

        racers = []
        for idx, r in enumerate(leaderboard[:14]):
            nodes = int(r["nodes_cleared"])
            frac = r["progress_count"] / max(1, r["target_count"]) if not r.get("finished_at") else 0.0
            pct = max(4, min(97, int(((nodes + frac) / float(TOTAL_RACE_NODES)) * 100)))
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

        days, rem = divmod(max(0, int(remaining_sec)), 86400)
        hrs = rem // 3600
        time_left_str = f"{days} ngày {hrs} giờ" if days > 0 else self._fmt_duration(rem)

        tpl = self.env.get_template("heroic_race.html")
        html_str = tpl.render(
            season_no=season_no,
            total_racers=len(leaderboard),
            max_lap=MAX_RACE_LAP,
            qualify_lap=QUALIFY_LAP,
            heroic_name=sp.name_vi,
            heroic_uri=self._to_data_uri(heroic_path),
            time_left_str=time_left_str,
            racers=racers,
        )
        return await self.pool.render_html_to_png(html_str, width=1200, height=680, selector="#canvas")
