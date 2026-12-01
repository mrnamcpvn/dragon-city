from __future__ import annotations

from typing import Any

from bot.engine.catalog import GameCatalog, RARITY_META
from bot.engine.world_boss_engine import BOSS_ROTATION

ELEMENT_ORDER: tuple[str, ...] = ("FL", "SE", "NA", "TE", "EL", "IC", "LI", "DA", "CH", "TI", "PU", "PR")


def _el_badge(catalog: GameCatalog, code: str) -> dict[str, Any]:
    el = catalog.elements[code]
    return {
        "code": el.code,
        "name_vi": el.name_vi,
        "emoji": el.emoji,
        "color": el.color,
        "tier": el.tier,
    }


def _recommend_counter_dragons(
    catalog: GameCatalog,
    weak_codes: list[str],
    limit: int = 6,
) -> list[dict[str, Any]]:
    """Find top accessible & strong dragons in catalog that carry skills matching `weak_codes`."""
    weak_set = set(weak_codes)
    scored: list[tuple[tuple[int, int, int], dict[str, Any]]] = []
    for sp in catalog.dragons.values():
        matching_skills = sum(1 for sid in sp.skills if catalog.skills[sid].element in weak_set)
        el_overlap = len(set(sp.elements) & weak_set)
        if matching_skills == 0 and el_overlap == 0:
            continue
        r_ord = int(RARITY_META[sp.rarity]["order"])
        scored.append(
            (
                (matching_skills, el_overlap, r_ord),
                {
                    "id": sp.id,
                    "name_vi": sp.name_vi,
                    "rarity": sp.rarity,
                    "elements": [_el_badge(catalog, e) for e in sp.elements],
                    "matching_skills": matching_skills,
                },
            )
        )
    scored.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in scored[:limit]]


def build_counter_guide_context(
    catalog: GameCatalog,
    today_boss: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build 10x10 Element Matrix, Boss Counter Cheat-sheet, and interactive Target Counter payload."""
    ordered_codes = [c for c in ELEMENT_ORDER if c in catalog.elements]
    elements_list = []
    for code in ordered_codes:
        el = catalog.elements[code]
        elements_list.append(
            {
                "code": el.code,
                "name_vi": el.name_vi,
                "emoji": el.emoji,
                "color": el.color,
                "tier": el.tier,
                "strong_against": [_el_badge(catalog, c) for c in el.strong_against],
                "weak_against": [_el_badge(catalog, c) for c in el.weak_against],
                "strong_codes": list(el.strong_against),
                "weak_codes": list(el.weak_against),
            }
        )

    matrix_rows = []
    for atk_code in ordered_codes:
        atk_el = catalog.elements[atk_code]
        cells = []
        for def_code in ordered_codes:
            mult = catalog.get_element_multiplier(atk_code, def_code)
            cells.append({"def_code": def_code, "mult": mult})
        matrix_rows.append(
            {
                "code": atk_el.code,
                "name_vi": atk_el.name_vi,
                "emoji": atk_el.emoji,
                "color": atk_el.color,
                "cells": cells,
            }
        )

    boss_guides = []
    for sid, boss_title in BOSS_ROTATION:
        sp = catalog.dragons.get(sid)
        if sp is None:
            continue
        p_el = catalog.elements[sp.primary_element]
        weak_codes = list(p_el.weak_against)
        boss_guides.append(
            {
                "species_id": sp.id,
                "name_vi": sp.name_vi,
                "boss_title": boss_title,
                "rarity": sp.rarity,
                "sprite_url": f"/assets/dragons/{sp.id}_{sp.slug}/lord.webp",
                "primary_element": _el_badge(catalog, sp.primary_element),
                "all_elements": [_el_badge(catalog, e) for e in sp.elements],
                "counter_elements": [_el_badge(catalog, c) for c in weak_codes],
                "avoid_element": _el_badge(catalog, sp.primary_element),
                "recommended_dragons": _recommend_counter_dragons(catalog, weak_codes, limit=5),
            }
        )

    today_boss_guide = None
    if today_boss is not None:
        b_sid = str(today_boss["species_id"])
        match = next((b for b in boss_guides if b["species_id"] == b_sid), None)
        if match is not None:
            cur_hp = int(today_boss["current_hp"])
            max_hp = max(1, int(today_boss["max_hp"]))
            today_boss_guide = {
                **match,
                "day_key": today_boss["day_key"],
                "status": today_boss["status"],
                "current_hp": cur_hp,
                "max_hp": max_hp,
                "hp_pct": max(0, min(100, int(round(cur_hp / max_hp * 100)))),
            }

    # Compact JS payload for interactive "Pick any Dragon/Boss -> Instant Counter" tool
    dragons_js = []
    for sid in sorted(catalog.dragons.keys()):
        sp = catalog.dragons[sid]
        p_el = catalog.elements[sp.primary_element]
        dragons_js.append(
            {
                "id": sp.id,
                "name_vi": sp.name_vi,
                "rarity": sp.rarity,
                "primary_code": sp.primary_element,
                "element_codes": list(sp.elements),
                "weak_codes": list(p_el.weak_against),
                "strong_codes": list(p_el.strong_against),
                "sprite": f"/assets/dragons/{sp.id}_{sp.slug}/lord.webp",
                "skill_elements": [catalog.skills[sk_id].element for sk_id in sp.skills],
            }
        )

    return {
        "elements_list": elements_list,
        "matrix_rows": matrix_rows,
        "boss_guides": boss_guides,
        "today_boss_guide": today_boss_guide,
        "dragons_counter_js": dragons_js,
        "elements_counter_js": {e["code"]: e for e in elements_list},
    }
