from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Any

from bot.engine.catalog import ElementCode, GameCatalog, RarityCode


@dataclass(frozen=True)
class ArenaRule:
    rule_id: str
    name_vi: str
    description_vi: str
    banned_rarities: tuple[RarityCode, ...] = ()
    banned_elements: tuple[ElementCode, ...] = ()
    max_mythics: int | None = None
    require_min_common_or_rare: int = 0
    atk_bonus_elements: tuple[ElementCode, ...] = ()
    atk_bonus_pct: float = 0.0
    hp_bonus_elements: tuple[ElementCode, ...] = ()
    hp_bonus_pct: float = 0.0
    spd_bonus_elements: tuple[ElementCode, ...] = ()
    spd_bonus_pct: float = 0.0
    disable_shields_and_heals: bool = False
    global_damage_mult: float = 1.0
    counter_damage_mult: float = 1.0
    non_counter_damage_mult: float = 1.0


WEEKLY_RULES: tuple[ArenaRule, ...] = (
    ArenaRule(
        rule_id="underdog_cup",
        name_vi="Giải Hạng Nhẹ (Underdog Cup)",
        description_vi="Chỉ dùng Rồng từ bậc Epic trở xuống (Cấm Legendary, Mythic, Heroic).",
        banned_rarities=("L", "M", "H"),
    ),
    ArenaRule(
        rule_id="fire_ice_fury",
        name_vi="Hỏa Ngục & Băng Giá",
        description_vi="Rồng hệ Lửa & Băng nhận +25% ATK; Cấm hệ Biển.",
        banned_elements=("SE",),
        atk_bonus_elements=("FL", "IC"),
        atk_bonus_pct=0.25,
    ),
    ArenaRule(
        rule_id="shadow_rising",
        name_vi="Bóng Đêm Trỗi Dậy",
        description_vi="Hệ Bóng Tối & Hỗn Mang nhận +20% HP & SPD; Cấm hệ Ánh Sáng.",
        banned_elements=("LI",),
        hp_bonus_elements=("DA", "CH"),
        hp_bonus_pct=0.20,
        spd_bonus_elements=("DA", "CH"),
        spd_bonus_pct=0.20,
    ),
    ArenaRule(
        rule_id="pure_academy",
        name_vi="Học Viện Thuần Chủng",
        description_vi="Bắt buộc mang ít nhất 1 con Common hoặc Rare trong đội hình 3 con.",
        require_min_common_or_rare=1,
    ),
    ArenaRule(
        rule_id="no_shield_blitz",
        name_vi="Tốc Chiến Không Khiên",
        description_vi="Vô hiệu hóa mọi Khiên & Hồi Máu; toàn bộ sát thương +20%.",
        disable_shields_and_heals=True,
        global_damage_mult=1.20,
    ),
    ArenaRule(
        rule_id="no_heroics",
        name_vi="Cấm Rồng Thần",
        description_vi="Cấm toàn bộ Heroic; tối đa 1 Mythic mỗi đội.",
        banned_rarities=("H",),
        max_mythics=1,
    ),
    ArenaRule(
        rule_id="nature_wrath",
        name_vi="Thiên Nhiên Nổi Giận",
        description_vi="Hệ Tự Nhiên, Đất, Sấm nhận +25% HP & ATK.",
        hp_bonus_elements=("NA", "TE", "EL"),
        hp_bonus_pct=0.25,
        atk_bonus_elements=("NA", "TE", "EL"),
        atk_bonus_pct=0.25,
    ),
    ArenaRule(
        rule_id="open_masters",
        name_vi="Đại Chiến Tự Do (Open Masters)",
        description_vi="Không giới hạn — bung hết đội hình Heroic/Mythic 5★ đua Top ELO!",
    ),
)

RULES_BY_ID: dict[str, ArenaRule] = {r.rule_id: r for r in WEEKLY_RULES}

CAMPAIGN_RESONANCE_RULE = ArenaRule(
    rule_id="campaign_resonance",
    name_vi="Cộng Hưởng Chính Tuyến",
    description_vi="Địa hình Chiến Dịch khuếch đại hệ Khắc Chế (x1.15) và giảm sát thương không khắc hệ (x0.72).",
    counter_damage_mult=1.15,
    non_counter_damage_mult=0.72,
)
RULES_BY_ID[CAMPAIGN_RESONANCE_RULE.rule_id] = CAMPAIGN_RESONANCE_RULE


def get_current_week_info(now: int | None = None) -> tuple[str, ArenaRule]:
    dt = (
        datetime.datetime.fromtimestamp(now, tz=datetime.timezone.utc)
        if now is not None
        else datetime.datetime.now(tz=datetime.timezone.utc)
    )
    iso_year, iso_week, _ = dt.isocalendar()
    week_id = f"{iso_year}-W{iso_week:02d}"
    idx = (iso_year * 53 + iso_week) % len(WEEKLY_RULES)
    return week_id, WEEKLY_RULES[idx]


def validate_team_for_rule(
    catalog: GameCatalog,
    rule: ArenaRule,
    species_ids: list[str],
) -> tuple[bool, str]:
    if not (1 <= len(species_ids) <= 3):
        return False, "Đội hình phải có từ 1 đến 3 con rồng."
    mythic_count = 0
    low_tier_count = 0
    for sid in species_ids:
        sp = catalog.dragons[sid]
        if sp.rarity in rule.banned_rarities:
            return False, f"Luật tuần **{rule.name_vi}** cấm rồng bậc `{sp.rarity}` ({sp.name_vi})."
        for el in sp.elements:
            if el in rule.banned_elements:
                return False, f"Luật tuần **{rule.name_vi}** cấm hệ {catalog.elements[el].name_vi} ({sp.name_vi})."
        if sp.rarity == "M":
            mythic_count += 1
        if sp.rarity in ("C", "R"):
            low_tier_count += 1

    if rule.max_mythics is not None and mythic_count > rule.max_mythics:
        return False, f"Luật tuần **{rule.name_vi}** chỉ cho phép tối đa {rule.max_mythics} rồng Mythic."
    if len(species_ids) == 3 and low_tier_count < rule.require_min_common_or_rare:
        return False, f"Luật tuần **{rule.name_vi}** yêu cầu ít nhất {rule.require_min_common_or_rare} con Common/Rare."
    return True, "OK"


def calc_elo_change(winner_elo: int, loser_elo: int, k_factor: int = 28) -> tuple[int, int]:
    """Return (new_winner_elo, new_loser_elo) clamped safely to delta [8..40] and floor 100."""
    expected = 1.0 / (1.0 + 10.0 ** ((loser_elo - winner_elo) / 400.0))
    delta = max(8, min(40, int(round(k_factor * (1.0 - expected)))))
    return winner_elo + delta, max(100, loser_elo - delta)
