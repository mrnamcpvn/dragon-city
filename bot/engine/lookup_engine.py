from __future__ import annotations

from typing import Any

from bot.engine.catalog import (
    DragonSpecies,
    GameCatalog,
    RARITY_META,
    calc_gold_per_min,
    calc_stats,
)
from bot.engine.dungeon_engine import DUNGEON_WINGS
from bot.engine.empower_engine import SUMMON_ORB_COSTS
from bot.engine.expedition_engine import EXPEDITION_ZONES
from bot.engine.world_boss_engine import BOSS_ROTATION

OBTAIN_METHOD_VI: dict[str, str] = {
    "starter": "🎁 Rồng khởi đầu miễn phí",
    "breeding": "🥚 Lai tạo tại Hang Lai (`/lai`)",
    "breeding_pure": "✨ Lai tạo hiếm (gắn 🥚 Ngọc Lai Tạo để tăng mạnh tỉ lệ!)",
    "wild_spawn": "🕸️ Săn Rồng Lạc ngẫu nhiên trong kênh chat",
    "wild_spawn_rare": "🕸️ Săn Rồng Lạc Hiếm trên kênh chat",
    "heroic_race": "🏆 Đua Top Heroic Race (`/duarong`)",
    "heroic_race_1": "🏆 Đua Top Heroic Race (`/duarong`)",
    "heroic_race_2": "🏆 Đua Top Heroic Race Mùa 2 (`/duarong`)",
    "heroic_race_3": "🏆 Đua Top Heroic Race Mùa 3 (`/duarong`)",
    "race_top5": "🏆 Đua Top 5 Bảng Xếp Hạng Heroic Race",
    "mythic_chest": "💎 Rương Thần Thoại (`/shop`)",
    "mythic_shop": "💎 Shop Thần Thoại (`/shop`)",
    "orbs_summon": "🔮 Triệu hồi từ Mảnh Rồng (`/trieuhoi`)",
    "summon_orbs": "🔮 Triệu hồi từ Mảnh Rồng (`/trieuhoi`)",
    "event": "🎁 Sự kiện / Bang Hội / Bộ Sưu Tập",
    "event_orbs": "🎁 Sự kiện / Mảnh Vạn Năng (`/banghoi`, `/bosuutap`)",
}


def find_dragon_species(catalog: GameCatalog, query: str) -> DragonSpecies | None:
    q = (query or "").strip().lower().lstrip("#")
    if not q:
        return None
    if q.isdigit():
        sid = q.zfill(3)
        if sid in catalog.dragons:
            return catalog.dragons[sid]
    # Exact match first
    for sp in catalog.dragons.values():
        if q in (sp.id, sp.name_vi.lower(), sp.name_en.lower(), sp.slug.lower()):
            return sp
    # Partial match
    for sp in catalog.dragons.values():
        if q in sp.name_vi.lower() or q in sp.name_en.lower() or q in sp.slug.lower():
            return sp
    return None


def _fmt_duration(sec: int) -> str:
    h, rem = divmod(max(0, sec), 3600)
    m = rem // 60
    if h and m:
        return f"{h}h {m:02d}p"
    if h:
        return f"{h} giờ"
    return f"{max(1, m)} phút"


def _suggest_free_breed_pairs(catalog: GameCatalog, target: DragonSpecies, max_pairs: int = 3) -> list[str]:
    """Find up to `max_pairs` accessible parent pairs whose combined elements cover `target.elements`."""
    if target.rarity in ("M", "H"):
        return []
    req = set(target.elements)
    # Prefer accessible low/mid rarity dragons (C -> R -> VR -> E)
    pool = sorted(
        [sp for sp in catalog.dragons.values() if sp.id != target.id and sp.rarity in ("C", "R", "VR", "E")],
        key=lambda s: (RARITY_META[s.rarity]["order"], len(s.elements), int(s.id)),
    )
    suggestions: list[str] = []
    seen_pairs: set[tuple[str, str]] = set()
    for i, a in enumerate(pool):
        el_a = set(a.elements)
        if not (el_a & req):
            continue
        for b in pool[i + 1 :]:
            pair = (a.id, b.id)
            if pair in seen_pairs:
                continue
            union = el_a | set(b.elements)
            # Tight element cover (minimal extra noise elements) maximizes target hit rate!
            if req.issubset(union) and len(union) <= max(len(req) + 1, 2):
                seen_pairs.add(pair)
                ea = "".join(catalog.elements[e].emoji for e in a.elements)
                eb = "".join(catalog.elements[e].emoji for e in b.elements)
                suggestions.append(f"`#{a.id}` {ea} **{a.name_vi}** + `#{b.id}` {eb} **{b.name_vi}**")
                if len(suggestions) >= max_pairs:
                    return suggestions
    return suggestions


def get_dragon_lookup_info(catalog: GameCatalog, species_id: str) -> dict[str, Any]:
    sp = catalog.dragons[species_id]
    primary_el = catalog.elements[sp.primary_element]

    # 1. Signature Recipes producing this species
    sig_recipes: list[dict[str, Any]] = []
    for rec in catalog.recipes:
        total_w = sum(o.weight for o in rec.outcomes)
        for o in rec.outcomes:
            if o.species_id == sp.id:
                p1 = catalog.dragons.get(rec.parents[0])
                p2 = catalog.dragons.get(rec.parents[1])
                if p1 and p2:
                    sig_recipes.append(
                        {
                            "p1_id": p1.id,
                            "p1_name": p1.name_vi,
                            "p2_id": p2.id,
                            "p2_name": p2.name_vi,
                            "pct": round(o.weight / max(1, total_w) * 100, 1),
                        }
                    )

    # 2. Free breeding suggestions
    free_pairs = _suggest_free_breed_pairs(catalog, sp) if sp.rarity not in ("M", "H") else []

    # 3. Check PvE / World Boss / Expedition orb drop sources
    drop_sources: list[str] = []
    for wing in DUNGEON_WINGS.values():
        for st in wing.stages:
            if st.orb_species_id == sp.id:
                drop_sources.append(f"🏰 Phó Bản **{wing.name_vi}** — {st.title_vi} (`+{st.orb_amount} Mảnh`)")
    for b_sid, b_title in BOSS_ROTATION:
        if b_sid == sp.id:
            drop_sources.append(f"🐉 Boss Thế Giới Co-op (`/boss`): **{b_title}**")
            break
    for z in EXPEDITION_ZONES.values():
        if sp.id in z.orb_pool:
            drop_sources.append(f"🧭 Thám Hiểm (`/thamhiem`): {z.emoji} **{z.name_vi}**")

    obtain_lines = [
        OBTAIN_METHOD_VI.get(m, m)
        for m in sp.obtain_methods
        if m not in ("shop_gold", "gold_shop", "gold_shop_island2", "gold_shop_island3")
    ]
    if f"🔮 Triệu hồi từ Mảnh Rồng (`/trieuhoi`)" not in obtain_lines:
        obtain_lines.append(f"🔮 Triệu hồi bằng **{SUMMON_ORB_COSTS[sp.rarity]} Mảnh** (`/trieuhoi`)")
    obtain_lines.append("🏪 Mua lại từ người chơi khác trên Chợ (`/trade`)")

    return {
        "species": sp,
        "rarity_meta": RARITY_META[sp.rarity],
        "elements": [catalog.elements[e] for e in sp.elements],
        "strong_against": [catalog.elements[e] for e in primary_el.strong_against],
        "weak_against": [catalog.elements[e] for e in primary_el.weak_against],
        "stats_lv1": calc_stats(sp, level=1, stars=0),
        "stats_lv40_0s": calc_stats(sp, level=40, stars=0),
        "stats_lv40_5s": calc_stats(sp, level=40, stars=5),
        "gold_per_min_lv40": calc_gold_per_min(sp, level=40),
        "hatch_time_str": _fmt_duration(sp.hatch_seconds),
        "summon_orbs": SUMMON_ORB_COSTS[sp.rarity],
        "passive": catalog.passives.get(sp.passive_id) if sp.passive_id else None,
        "signature_recipes": sig_recipes,
        "free_breed_pairs": free_pairs,
        "obtain_lines": obtain_lines,
        "drop_sources": drop_sources,
    }
