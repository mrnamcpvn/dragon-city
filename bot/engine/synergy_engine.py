from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from bot.engine.catalog import ElementCode, GameCatalog


@dataclass(frozen=True)
class SynergySpec:
    synergy_id: str
    name_vi: str
    emoji: str
    color: str
    requirement_vi: str
    summary_vi: str
    hp_pct: float = 0.0
    atk_pct: float = 0.0
    spd_pct: float = 0.0
    crit_add: float = 0.0
    shield_pct: float = 0.0
    dr_pct: float = 0.0
    lifesteal_pct: float = 0.0
    regen_pct: float = 0.0
    counter_bonus_pct: float = 0.0
    skill_power_pct: float = 0.0
    opening_burn: bool = False


SYNERGY_SPECS: dict[str, SynergySpec] = {
    "inferno_3": SynergySpec(
        synergy_id="inferno_3",
        name_vi="Hỏa Ngục Cực Đại",
        emoji="🔥",
        color="#f97316",
        requirement_vi="3 Rồng mang hệ Lửa",
        summary_vi="+28% ATK & Thiêu Đốt địch ngay lượt 1",
        atk_pct=0.28,
        opening_burn=True,
    ),
    "inferno_2": SynergySpec(
        synergy_id="inferno_2",
        name_vi="Hỏa Ngục",
        emoji="🔥",
        color="#fb923c",
        requirement_vi="2 Rồng mang hệ Lửa",
        summary_vi="+18% ATK toàn đội",
        atk_pct=0.18,
    ),
    "frost_tide": SynergySpec(
        synergy_id="frost_tide",
        name_vi="Hàn Thủy Hộ Thể",
        emoji="❄️",
        color="#38bdf8",
        requirement_vi="Có hệ Biển & Băng trong đội",
        summary_vi="Khiên 18% HP đầu trận & -12% sát thương nhận",
        shield_pct=0.18,
        dr_pct=0.12,
    ),
    "verdant_earth": SynergySpec(
        synergy_id="verdant_earth",
        name_vi="Đại Địa Sinh Trường",
        emoji="🌿",
        color="#22c55e",
        requirement_vi="Có hệ Tự Nhiên & Đất trong đội",
        summary_vi="+15% Max HP & Hồi 5% HP mỗi cuối lượt",
        hp_pct=0.15,
        regen_pct=0.05,
    ),
    "storm_radiance": SynergySpec(
        synergy_id="storm_radiance",
        name_vi="Lôi Quang Tốc Chiến",
        emoji="⚡",
        color="#facc15",
        requirement_vi="Có hệ Sấm & Ánh Sáng trong đội",
        summary_vi="+18% SPD & +12% Chí Mạng toàn đội",
        spd_pct=0.18,
        crit_add=0.12,
    ),
    "abyss_chaos": SynergySpec(
        synergy_id="abyss_chaos",
        name_vi="Huyết Ma Hỗn Mang",
        emoji="🌑",
        color="#a855f7",
        requirement_vi="Có hệ Bóng Tối & Hỗn Mang trong đội",
        summary_vi="+12% ATK & Hút Máu 15% mọi đòn đánh",
        atk_pct=0.12,
        lifesteal_pct=0.15,
    ),
    "celestial_order": SynergySpec(
        synergy_id="celestial_order",
        name_vi="Thời Không Thuần Khiết",
        emoji="⏳",
        color="#e2e8f0",
        requirement_vi="≥ 2 Rồng hệ Thời Gian / Thuần Khiết / Nguyên Thủy",
        summary_vi="+15% Sát thương Kỹ năng & +10% SPD",
        spd_pct=0.10,
        skill_power_pct=0.15,
    ),
    "prismatic_harmony": SynergySpec(
        synergy_id="prismatic_harmony",
        name_vi="Tứ Linh Hòa Hợp",
        emoji="🌈",
        color="#ec4899",
        requirement_vi="Đội 3 Rồng phủ ≥ 5 Nguyên Tố khác nhau",
        summary_vi="+12% HP/ATK/SPD & +15% Sát thương Khắc Hệ",
        hp_pct=0.12,
        atk_pct=0.12,
        spd_pct=0.12,
        counter_bonus_pct=0.15,
    ),
    "underdog_rebellion": SynergySpec(
        synergy_id="underdog_rebellion",
        name_vi="Nghịch Thiên Quân",
        emoji="🛡️",
        color="#14b8a6",
        requirement_vi="Đội 3 Rồng bậc Thường → Tinh Anh (C/R/VR/E)",
        summary_vi="+20% Max HP & +30% Sát thương Khắc Hệ",
        hp_pct=0.20,
        counter_bonus_pct=0.30,
    ),
}


def evaluate_team_synergies(
    catalog: GameCatalog,
    members: list[dict[str, Any]] | list[Any],
) -> list[SynergySpec]:
    """
    Evaluate active Team Synergies (Elemental Auras) for a 1..3 dragon squad.
    Accepts either dicts with `species_id` / `elements` / `rarity` or CombatUnit objects.
    """
    if len(members) < 3:
        return []

    unit_elements: list[set[ElementCode]] = []
    rarities: list[str] = []
    all_elements: set[ElementCode] = set()

    for m in members[:3]:
        if isinstance(m, dict):
            sid = str(m.get("species_id") or "")
            sp = catalog.dragons.get(sid)
            els = set(sp.elements) if sp else set(m.get("elements") or [])
            rar = sp.rarity if sp else str(m.get("rarity") or "C")
        else:
            els = set(getattr(m, "elements", []) or [])
            rar = str(getattr(m, "rarity", "C"))
        unit_elements.append(els)
        rarities.append(rar)
        all_elements.update(els)

    active: list[SynergySpec] = []

    fire_cnt = sum(1 for els in unit_elements if "FL" in els)
    if fire_cnt >= 3:
        active.append(SYNERGY_SPECS["inferno_3"])
    elif fire_cnt >= 2:
        active.append(SYNERGY_SPECS["inferno_2"])

    if "SE" in all_elements and "IC" in all_elements:
        active.append(SYNERGY_SPECS["frost_tide"])

    if "NA" in all_elements and "TE" in all_elements:
        active.append(SYNERGY_SPECS["verdant_earth"])

    if "EL" in all_elements and "LI" in all_elements:
        active.append(SYNERGY_SPECS["storm_radiance"])

    if "DA" in all_elements and "CH" in all_elements:
        active.append(SYNERGY_SPECS["abyss_chaos"])

    celestial_cnt = sum(1 for els in unit_elements if any(e in els for e in ("TI", "PU", "PR")))
    if celestial_cnt >= 2:
        active.append(SYNERGY_SPECS["celestial_order"])

    if len(all_elements) >= 5:
        active.append(SYNERGY_SPECS["prismatic_harmony"])

    if all(r in ("C", "R", "VR", "E") for r in rarities):
        active.append(SYNERGY_SPECS["underdog_rebellion"])

    # Cap at top 3 active synergies per squad so stacking never gets chaotic
    return active[:3]


def serialize_synergies(specs: list[SynergySpec]) -> list[dict[str, Any]]:
    return [
        {
            "synergy_id": s.synergy_id,
            "name_vi": s.name_vi,
            "emoji": s.emoji,
            "color": s.color,
            "requirement_vi": s.requirement_vi,
            "summary_vi": s.summary_vi,
        }
        for s in specs
    ]


def aggregate_synergy_modifiers(specs: list[SynergySpec]) -> dict[str, Any]:
    return {
        "hp_pct": sum(s.hp_pct for s in specs),
        "atk_pct": sum(s.atk_pct for s in specs),
        "spd_pct": sum(s.spd_pct for s in specs),
        "crit_add": sum(s.crit_add for s in specs),
        "shield_pct": sum(s.shield_pct for s in specs),
        "dr_pct": min(0.30, sum(s.dr_pct for s in specs)),
        "lifesteal_pct": min(0.25, sum(s.lifesteal_pct for s in specs)),
        "regen_pct": min(0.12, sum(s.regen_pct for s in specs)),
        "counter_bonus_pct": sum(s.counter_bonus_pct for s in specs),
        "skill_power_pct": sum(s.skill_power_pct for s in specs),
        "opening_burn": any(s.opening_burn for s in specs),
    }
