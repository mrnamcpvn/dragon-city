from __future__ import annotations

import json
import random
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import aiosqlite

from bot.engine.arena_rules import ArenaRule, RULES_BY_ID, calc_elo_change
from bot.engine.catalog import ElementCode, GameCatalog, calc_stats
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.endgame_engine import get_prosperity_combat_gold_mult
from bot.engine.perk_rank_engine import (
    apply_rank_and_perk_stats,
    extract_crit_chance_pct,
    extract_phoenix_revive_pct,
    get_rank_spec,
)
from bot.engine.skill_engine import SKILL_LEVEL_POWER_BONUS, calc_effective_skill_power
from bot.engine.synergy_engine import aggregate_synergy_modifiers, evaluate_team_synergies, serialize_synergies
from bot.engine.vip_engine import apply_vip_reward, get_player_vip_level, get_vip_spec


@dataclass
class CombatUnit:
    uid: str
    species_id: str
    name_vi: str
    rarity: str
    level: int
    stars: int
    is_shiny: bool
    elements: list[ElementCode]
    max_hp: int
    hp: int
    atk: int
    spd: int
    skills: list[str]
    skill_levels: dict[str, int] = field(default_factory=dict)
    passive_id: str | None = None
    shield: int = 0
    titan_shield_active: bool = False
    karma_charged: bool = False
    turns_on_field: int = 0
    cooldowns: dict[str, int] = field(default_factory=dict)
    statuses: dict[str, dict[str, Any]] = field(default_factory=dict)
    passive_triggers: int = 0
    first_turn_done: bool = False
    priority_next_turn: bool = False
    phoenix_revive_pct: float = 0.0
    phoenix_used: bool = False
    rank_label: str = ""
    crit_chance: float = 0.0
    war_blessing_mult: float = 1.0
    dmg_reduction_pct: float = 0.0
    armor_pen_pct: float = 0.0
    shiny_awakened: bool = False

    @property
    def alive(self) -> bool:
        return self.hp > 0

    @property
    def primary_element(self) -> ElementCode:
        return self.elements[0]

    def unlocked_skills(self) -> list[str]:
        unlock_lvs = (1, 1, 10, 25)
        return [sk for sk, req in zip(self.skills, unlock_lvs) if self.level >= req]

    def available_skills(self) -> list[str]:
        return [sk for sk in self.unlocked_skills() if self.cooldowns.get(sk, 0) <= 0]

    def skill_level(self, skill_id: str) -> int:
        return max(1, int(self.skill_levels.get(skill_id, 1)))

    def effective_skill_power(self, catalog: GameCatalog, skill_id: str) -> int:
        return calc_effective_skill_power(catalog.skills[skill_id].power, self.skill_level(skill_id))


@dataclass
class BattleState:
    match_id: str
    rule_id: str
    p1_name: str
    p2_name: str
    p1_team: list[CombatUnit]
    p2_team: list[CombatUnit]
    p1_active: int = 0
    p2_active: int = 0
    turn: int = 1
    winner_side: int | None = None
    logs: list[str] = field(default_factory=list)
    last_hit: dict[str, Any] = field(default_factory=dict)
    turn_events: list[dict[str, Any]] = field(default_factory=list)
    p1_synergies: list[dict[str, Any]] = field(default_factory=list)
    p2_synergies: list[dict[str, Any]] = field(default_factory=list)
    p1_syn_mods: dict[str, Any] = field(default_factory=dict)
    p2_syn_mods: dict[str, Any] = field(default_factory=dict)

    def active_unit(self, side: int) -> CombatUnit:
        return self.p1_team[self.p1_active] if side == 1 else self.p2_team[self.p2_active]

    def team(self, side: int) -> list[CombatUnit]:
        return self.p1_team if side == 1 else self.p2_team


def build_combat_unit(
    catalog: GameCatalog,
    rule: ArenaRule,
    dragon_record: dict[str, Any],
) -> CombatUnit:
    sp = catalog.dragons[dragon_record["species_id"]]
    lv = int(dragon_record.get("level", 1))
    stars = int(dragon_record.get("stars", 0))
    kills = int(dragon_record.get("kills", 0))
    unlocked_tier = dragon_record.get("unlocked_tier")
    perks = dragon_record.get("perks") or []
    tempering = dragon_record.get("tempering") or None
    shrine_bonus = float(dragon_record.get("shrine_bonus_pct", 0.0) or 0.0)
    g_atk_pct = float(dragon_record.get("guild_atk_pct", 0.0) or 0.0)
    g_hp_pct = float(dragon_record.get("guild_hp_pct", 0.0) or 0.0)
    g_def_pct = float(dragon_record.get("guild_def_pct", 0.0) or 0.0)
    g_spd_flat = int(dragon_record.get("guild_spd_flat", 0) or 0)
    g_crit_add = float(dragon_record.get("guild_crit_add", 0.0) or 0.0)
    war_mult = float(dragon_record.get("war_blessing_mult", 1.0) or 1.0)
    stat_scale = float(dragon_record.get("stat_scale", 1.0) or 1.0)
    shiny_awakened = bool(dragon_record.get("shiny_awakened", False))
    eq_bon = dragon_record.get("equipment_bonuses") or {}

    base = apply_rank_and_perk_stats(
        calc_stats(sp, lv, stars),
        kills=kills,
        perks=perks,
        unlocked_tier=unlocked_tier,
        tempering=tempering,
        shrine_bonus_pct=shrine_bonus,
        guild_atk_pct=g_atk_pct,
        guild_hp_pct=g_hp_pct,
        guild_spd_flat=g_spd_flat,
        shiny_awakened=shiny_awakened,
        equip_bonuses=eq_bon,
    )
    rank_spec = get_rank_spec(kills, unlocked_tier=unlocked_tier)
    rank_label = f"{rank_spec.emoji}{rank_spec.short_label}" if rank_spec.short_label else ""
    phoenix_pct = extract_phoenix_revive_pct(perks)
    crit_chance = min(0.75, extract_crit_chance_pct(tempering) + max(0.0, g_crit_add) + max(0.0, float(eq_bon.get("crit_pct", 0.0) or 0.0)))
    eq_dr = max(0.0, float(eq_bon.get("dmg_red_pct", 0.0) or 0.0))
    eq_pen = max(0.0, float(eq_bon.get("armor_pen_pct", 0.0) or 0.0))

    hp, atk, spd = base["hp"], base["atk"], base["spd"]
    if stat_scale != 1.0:
        hp = max(1, int(round(hp * stat_scale)))
        atk = max(1, int(round(atk * stat_scale)))
        spd_factor = min(1.38, max(0.85, stat_scale ** 0.22))
        spd = max(10, int(round(spd * spd_factor)))
    if any(el in rule.hp_bonus_elements for el in sp.elements):
        hp = int(round(hp * (1.0 + rule.hp_bonus_pct)))
    if any(el in rule.atk_bonus_elements for el in sp.elements):
        atk = int(round(atk * (1.0 + rule.atk_bonus_pct)))
    if any(el in rule.spd_bonus_elements for el in sp.elements):
        spd = int(round(spd * (1.0 + rule.spd_bonus_pct)))

    titan_on = False
    if sp.passive_id and not rule.disable_shields_and_heals:
        pa = catalog.passives[sp.passive_id]
        if pa.hook in ("titan_shield", "corrupted_hybrid") and pa.params.get("blocks_first_hit"):
            titan_on = True

    custom_skills = list(dragon_record.get("skills") or sp.skills)
    raw_levels = dragon_record.get("skill_levels")
    sk_lv_map: dict[str, int] = {}
    if isinstance(raw_levels, dict):
        sk_lv_map = {str(k): max(1, int(v)) for k, v in raw_levels.items()}
    elif isinstance(raw_levels, (list, tuple)):
        for sk_id, sk_lv in zip(custom_skills, raw_levels):
            sk_lv_map[str(sk_id)] = max(1, int(sk_lv))
    for sk_id in custom_skills:
        sk_lv_map.setdefault(str(sk_id), 1)

    return CombatUnit(
        uid=str(dragon_record.get("dragon_uid") or uuid.uuid4().hex),
        species_id=sp.id,
        name_vi=dragon_record.get("nickname") or sp.name_vi,
        rarity=sp.rarity,
        level=lv,
        stars=stars,
        is_shiny=bool(dragon_record.get("is_shiny", False)),
        elements=list(sp.elements),
        max_hp=hp,
        hp=hp,
        atk=atk,
        spd=spd,
        skills=custom_skills,
        skill_levels=sk_lv_map,
        passive_id=sp.passive_id,
        titan_shield_active=titan_on,
        phoenix_revive_pct=phoenix_pct,
        rank_label=rank_label,
        crit_chance=crit_chance,
        war_blessing_mult=war_mult,
        dmg_reduction_pct=min(0.40, max(0.0, g_def_pct + eq_dr)),
        armor_pen_pct=min(0.35, eq_pen),
        shiny_awakened=shiny_awakened,
    )


def _apply_team_synergy_stats(
    team: list[CombatUnit],
    opp_team: list[CombatUnit],
    mods: dict[str, Any],
    rule: ArenaRule,
) -> None:
    hp_pct = float(mods.get("hp_pct", 0.0) or 0.0)
    atk_pct = float(mods.get("atk_pct", 0.0) or 0.0)
    spd_pct = float(mods.get("spd_pct", 0.0) or 0.0)
    crit_add = float(mods.get("crit_add", 0.0) or 0.0)
    shield_pct = float(mods.get("shield_pct", 0.0) or 0.0)
    for u in team:
        if hp_pct > 0.0:
            u.max_hp = max(1, int(round(u.max_hp * (1.0 + hp_pct))))
            u.hp = u.max_hp
        if atk_pct > 0.0:
            u.atk = max(1, int(round(u.atk * (1.0 + atk_pct))))
        if spd_pct > 0.0:
            u.spd = max(10, int(round(u.spd * (1.0 + spd_pct))))
        if crit_add > 0.0:
            u.crit_chance = min(0.75, u.crit_chance + crit_add)
        if shield_pct > 0.0 and not rule.disable_shields_and_heals:
            u.shield += int(round(u.max_hp * shield_pct))
    if mods.get("opening_burn") and opp_team:
        opp_team[0].statuses["burn"] = {"pct": 0.06, "turns": 2}


def create_battle(
    catalog: GameCatalog,
    rule: ArenaRule,
    p1_name: str,
    p1_dragons: list[dict[str, Any]],
    p2_name: str,
    p2_dragons: list[dict[str, Any]],
    match_id: str | None = None,
) -> BattleState:
    t1 = [build_combat_unit(catalog, rule, d) for d in p1_dragons[:3]]
    t2 = [build_combat_unit(catalog, rule, d) for d in p2_dragons[:3]]
    p1_specs = evaluate_team_synergies(catalog, t1)
    p2_specs = evaluate_team_synergies(catalog, t2)
    p1_mods = aggregate_synergy_modifiers(p1_specs)
    p2_mods = aggregate_synergy_modifiers(p2_specs)
    _apply_team_synergy_stats(t1, t2, p1_mods, rule)
    _apply_team_synergy_stats(t2, t1, p2_mods, rule)

    init_logs = [f"⚔️ Khai chiến ({rule.name_vi}): {p1_name} vs {p2_name}!"]
    if p1_specs:
        names = " • ".join(f"{s.emoji} {s.name_vi}" for s in p1_specs)
        init_logs.append(f"✨ Cộng Hưởng [{p1_name}]: {names}")
    if p2_specs:
        names = " • ".join(f"{s.emoji} {s.name_vi}" for s in p2_specs)
        init_logs.append(f"✨ Cộng Hưởng [{p2_name}]: {names}")

    return BattleState(
        match_id=match_id or uuid.uuid4().hex,
        rule_id=rule.rule_id,
        p1_name=p1_name,
        p2_name=p2_name,
        p1_team=t1,
        p2_team=t2,
        logs=init_logs,
        p1_synergies=serialize_synergies(p1_specs),
        p2_synergies=serialize_synergies(p2_specs),
        p1_syn_mods=p1_mods,
        p2_syn_mods=p2_mods,
    )


def _heal_unit(
    catalog: GameCatalog,
    unit: CombatUnit,
    amount: int,
    rule: ArenaRule,
    opponent: CombatUnit | None = None,
) -> int:
    if rule.disable_shields_and_heals or not unit.alive or amount <= 0:
        return 0
    val = float(amount)
    if unit.passive_id:
        pa = catalog.passives[unit.passive_id]
        if pa.hook == "ascended_aura" and (unit.hp / max(1, unit.max_hp)) < 0.30:
            val *= 1.0 + float(pa.params.get("low_hp_heal_boost", 0.30))
    if "anti_heal" in unit.statuses:
        val *= 1.0 - unit.statuses["anti_heal"]["pct"]
    if opponent and opponent.alive and opponent.passive_id:
        opa = catalog.passives[opponent.passive_id]
        if opa.hook == "anti_heal_aura":
            val *= 1.0 - float(opa.params.get("reduce_pct", 0.50))
    before = unit.hp
    unit.hp = min(unit.max_hp, unit.hp + max(0, int(round(val))))
    return unit.hp - before


def _effective_spd(catalog: GameCatalog, unit: CombatUnit) -> int:
    spd = float(unit.spd)
    if unit.passive_id and not unit.first_turn_done:
        pa = catalog.passives[unit.passive_id]
        if pa.hook == "on_first_turn":
            spd += float(pa.params.get("bonus_spd", 0))
    if "buff_spd" in unit.statuses:
        spd *= 1.0 + unit.statuses["buff_spd"]["pct"]
    if "debuff_spd" in unit.statuses:
        spd *= max(0.3, 1.0 - unit.statuses["debuff_spd"]["pct"])
    return int(round(spd))


def _check_threshold_passive(
    catalog: GameCatalog,
    unit: CombatUnit,
    rule: ArenaRule,
    logs: list[str],
    opponent: CombatUnit | None = None,
    state: BattleState | None = None,
    side: int | None = None,
    unit_idx: int | None = None,
) -> None:
    if not unit.passive_id or not unit.alive:
        return
    pa = catalog.passives[unit.passive_id]
    if pa.hook != "on_hp_below_threshold":
        return
    if unit.passive_triggers >= int(pa.params.get("max_triggers", 1)):
        return
    if (unit.hp / max(1, unit.max_hp)) <= float(pa.params.get("threshold", 0.30)):
        unit.passive_triggers += 1
        if pa.params.get("cleanse"):
            for k in [k for k in unit.statuses if not k.startswith("buff_")]:
                unit.statuses.pop(k, None)
        if "rewind_to_pct" in pa.params:
            before_hp = unit.hp
            if not rule.disable_shields_and_heals:
                target_hp = int(round(unit.max_hp * float(pa.params["rewind_to_pct"])))
                unit.hp = max(unit.hp, target_hp)
            logs.append(f"⏳ [{pa.name_vi}] {unit.name_vi} tua ngược thời gian về {unit.hp:,} HP và thanh tẩy debuff!")
            if state is not None and side is not None:
                state.turn_events.append(
                    {
                        "kind": "passive_trigger",
                        "side": side,
                        "unit_idx": int(unit_idx or 0),
                        "unit_name": unit.name_vi,
                        "passive_name": pa.name_vi,
                        "effect": "rewind",
                        "amount": max(0, unit.hp - before_hp),
                        "hp_after": int(unit.hp),
                        "max_hp": int(unit.max_hp),
                    }
                )
        elif "heal_pct" in pa.params:
            healed = _heal_unit(catalog, unit, int(round(unit.max_hp * float(pa.params["heal_pct"]))), rule, opponent)
            logs.append(f"🔥 [{pa.name_vi}] {unit.name_vi} kích hoạt nội tại, hồi +{healed:,} HP và xóa debuff!")
            if state is not None and side is not None:
                state.turn_events.append(
                    {
                        "kind": "passive_trigger",
                        "side": side,
                        "unit_idx": int(unit_idx or 0),
                        "unit_name": unit.name_vi,
                        "passive_name": pa.name_vi,
                        "effect": "heal",
                        "amount": int(healed),
                        "hp_after": int(unit.hp),
                        "max_hp": int(unit.max_hp),
                    }
                )


def _try_phoenix_perk_revive(state: BattleState, unit: CombatUnit, side: int | None = None, unit_idx: int | None = None) -> bool:
    """Trigger equipped Phoenix Perk once per battle upon KO (revives with 15%/22%/30% Max HP & cleanses debuffs)."""
    if unit.alive or unit.phoenix_used or unit.phoenix_revive_pct <= 0.0:
        return False
    unit.phoenix_used = True
    rev_hp = max(1, int(round(unit.max_hp * unit.phoenix_revive_pct)))
    unit.hp = rev_hp
    for k in [k for k in unit.statuses if not k.startswith("buff_")]:
        unit.statuses.pop(k, None)
    state.logs.append(f"🔥 [Ngọc Phượng Hoàng] **{unit.name_vi}** bùng cháy hồi sinh với {rev_hp:,} HP!")
    if side is not None:
        state.turn_events.append(
            {
                "kind": "passive_trigger",
                "side": side,
                "unit_idx": int(unit_idx if unit_idx is not None else (state.p1_active if side == 1 else state.p2_active)),
                "unit_name": unit.name_vi,
                "passive_name": "Ngọc Phượng Hoàng",
                "effect": "phoenix_revive",
                "amount": int(rev_hp),
                "hp_after": int(unit.hp),
                "max_hp": int(unit.max_hp),
            }
        )
    return True


def _check_on_ko_passive(catalog: GameCatalog, state: BattleState, def_side: int, fallen: CombatUnit, rule: ArenaRule) -> None:
    if not fallen.passive_id or fallen.alive:
        return
    pa = catalog.passives[fallen.passive_id]
    team = state.team(def_side)

    if pa.hook == "redemption_revive" and fallen.passive_triggers < 1:
        fallen.passive_triggers += 1
        dead_ally = next((u for u in team if (not u.alive) and u is not fallen), None)
        if dead_ally is not None:
            rev_hp = max(1, int(round(dead_ally.max_hp * float(pa.params.get("revive_hp_pct", 0.45)))))
            dead_ally.hp = rev_hp
            dead_ally.statuses.clear()
            state.logs.append(f"👼 [{pa.name_vi}] {fallen.name_vi} hồi sinh {dead_ally.name_vi} với {rev_hp:,} HP!")
            dead_idx = team.index(dead_ally)
            state.turn_events.append(
                {
                    "kind": "passive_trigger",
                    "side": def_side,
                    "unit_idx": dead_idx,
                    "unit_name": dead_ally.name_vi,
                    "passive_name": pa.name_vi,
                    "effect": "redemption_revive",
                    "amount": int(rev_hp),
                    "hp_after": int(dead_ally.hp),
                    "max_hp": int(dead_ally.max_hp),
                }
            )
        else:
            alive_allies = [u for u in team if u.alive and u is not fallen]
            if alive_allies:
                lowest = min(alive_allies, key=lambda u: u.hp / max(1, u.max_hp))
                h = _heal_unit(catalog, lowest, int(round(lowest.max_hp * float(pa.params.get("fallback_heal_pct", 0.30)))), rule)
                state.logs.append(f"👼 [{pa.name_vi}] {fallen.name_vi} chúc phúc hồi +{h:,} HP cho {lowest.name_vi}!")
                state.turn_events.append(
                    {
                        "kind": "passive_trigger",
                        "side": def_side,
                        "unit_idx": team.index(lowest),
                        "unit_name": lowest.name_vi,
                        "passive_name": pa.name_vi,
                        "effect": "heal",
                        "amount": int(h),
                        "hp_after": int(lowest.hp),
                        "max_hp": int(lowest.max_hp),
                    }
                )

    elif pa.hook == "heroic_karma_vip" and fallen.passive_triggers < 1 and not rule.disable_shields_and_heals:
        fallen.passive_triggers += 1
        nxt_ally = next((u for u in team if u.alive and u is not fallen), None)
        if nxt_ally is not None:
            sh = int(round(nxt_ally.max_hp * float(pa.params.get("ko_ally_shield_pct", 0.20))))
            nxt_ally.shield += sh
            state.logs.append(f"☯️ [{pa.name_vi}] {fallen.name_vi} truyền Khiên +{sh:,} HP cho {nxt_ally.name_vi}!")
            state.turn_events.append(
                {
                    "kind": "passive_trigger",
                    "side": def_side,
                    "unit_idx": team.index(nxt_ally),
                    "unit_name": nxt_ally.name_vi,
                    "passive_name": pa.name_vi,
                    "effect": "ally_shield",
                    "amount": int(sh),
                    "shield_after": int(nxt_ally.shield),
                }
            )


def _tick_end_of_turn(
    catalog: GameCatalog,
    unit: CombatUnit,
    rule: ArenaRule,
    logs: list[str],
    opponent: CombatUnit | None = None,
    state: BattleState | None = None,
    side: int | None = None,
    unit_idx: int | None = None,
) -> None:
    if not unit.alive:
        return
    unit.turns_on_field += 1

    dot_mult = 1.0
    if unit.passive_id:
        pa = catalog.passives[unit.passive_id]
        if pa.hook == "dot_resist":
            dot_mult = 1.0 - float(pa.params.get("dot_dr", 0.25))

    for dot_key, label in (("burn", "🔥 Thiêu Đốt"), ("poison", "☠️ Trúng Độc")):
        if dot_key in unit.statuses:
            eff_hp_base = 20_000 if unit.max_hp > 50_000 else unit.max_hp
            dmg = max(1, int(round(eff_hp_base * unit.statuses[dot_key]["pct"] * dot_mult)))
            unit.hp = max(0, unit.hp - dmg)
            logs.append(f"{label}: {unit.name_vi} mất {dmg:,} HP!")
            if state is not None and side is not None:
                state.turn_events.append(
                    {
                        "kind": "dot_tick",
                        "side": side,
                        "unit_idx": int(unit_idx or 0),
                        "unit_name": unit.name_vi,
                        "status": dot_key,
                        "label": label,
                        "damage": int(dmg),
                        "hp_after": int(unit.hp),
                        "max_hp": int(unit.max_hp),
                        "ko": not unit.alive,
                    }
                )

    if unit.alive and unit.passive_id:
        pa = catalog.passives[unit.passive_id]
        if pa.hook == "end_turn_regen":
            healed = _heal_unit(catalog, unit, int(round(unit.max_hp * float(pa.params.get("heal_pct", 0.06)))), rule, opponent)
            if healed > 0:
                logs.append(f"🌿 [{pa.name_vi}] {unit.name_vi} tự hồi +{healed:,} HP!")
                if state is not None and side is not None:
                    state.turn_events.append(
                        {
                            "kind": "regen_tick",
                            "side": side,
                            "unit_idx": int(unit_idx or 0),
                            "unit_name": unit.name_vi,
                            "passive_name": pa.name_vi,
                            "amount": int(healed),
                            "hp_after": int(unit.hp),
                            "max_hp": int(unit.max_hp),
                        }
                    )

    if unit.alive and state is not None and side is not None:
        syn_mods = state.p1_syn_mods if side == 1 else state.p2_syn_mods
        syn_regen = float(syn_mods.get("regen_pct", 0.0) or 0.0)
        if syn_regen > 0.0:
            healed = _heal_unit(catalog, unit, int(round(unit.max_hp * syn_regen)), rule, opponent)
            if healed > 0:
                logs.append(f"🌿 [Cộng Hưởng] {unit.name_vi} hồi +{healed:,} HP cuối lượt!")
                state.turn_events.append(
                    {
                        "kind": "regen_tick",
                        "side": side,
                        "unit_idx": int(unit_idx or 0),
                        "unit_name": unit.name_vi,
                        "passive_name": "Đại Địa Sinh Trường",
                        "amount": int(healed),
                        "hp_after": int(unit.hp),
                        "max_hp": int(unit.max_hp),
                    }
                )

    for k in list(unit.statuses.keys()):
        unit.statuses[k]["turns"] -= 1
        if unit.statuses[k]["turns"] <= 0:
            unit.statuses.pop(k, None)
    for sk in list(unit.cooldowns.keys()):
        unit.cooldowns[sk] = max(0, unit.cooldowns[sk] - 1)


def _auto_swap_if_ko(state: BattleState, side: int, logs: list[str]) -> bool:
    team = state.team(side)
    cur_idx = state.p1_active if side == 1 else state.p2_active
    if team[cur_idx].alive:
        return True
    nxt = next((i for i, u in enumerate(team) if u.alive), None)
    if nxt is None:
        return False
    if side == 1:
        state.p1_active = nxt
    else:
        state.p2_active = nxt
    logs.append(f"🔄 {team[nxt].name_vi} xung trận thay thế!")
    state.turn_events.append(
        {
            "kind": "ko_swap",
            "side": side,
            "from_idx": int(cur_idx),
            "to_idx": int(nxt),
            "unit_name": team[nxt].name_vi,
        }
    )
    return True


def _fallback_skill_pool(attacker: CombatUnit) -> list[str]:
    """Return shortest-cooldown unlocked skill(s) when every unlocked skill is on cooldown."""
    pool = attacker.unlocked_skills() or attacker.skills[:1]
    if not pool:
        return []
    min_cd = min(attacker.cooldowns.get(sk, 0) for sk in pool)
    return [sk for sk in pool if attacker.cooldowns.get(sk, 0) <= min_cd] or pool[:1]


def choose_ai_action(catalog: GameCatalog, state: BattleState, side: int) -> dict[str, Any]:
    attacker = state.active_unit(side)
    defender = state.active_unit(2 if side == 1 else 1)
    avail = attacker.available_skills() or _fallback_skill_pool(attacker)

    best_sk = avail[0]
    best_score = -1.0
    for sk_id in avail:
        sk = catalog.skills[sk_id]
        mult = catalog.get_element_multiplier(sk.element, defender.primary_element)
        score = attacker.effective_skill_power(catalog, sk_id) * mult
        if attacker.hp / max(1, attacker.max_hp) < 0.45:
            if any(e.get("type") in ("heal_self", "heal_team", "lifesteal") for e in sk.effects):
                score += 45.0
        if any(e.get("type") == "bonus_if_enemy_debuffed" for e in sk.effects):
            eff_deb = next(e for e in sk.effects if e.get("type") == "bonus_if_enemy_debuffed")
            if any(tag in defender.statuses for tag in eff_deb.get("tags", [])):
                score += 25.0
        if attacker.karma_charged and any(e.get("type") == "karma_burst" for e in sk.effects):
            score += 150.0
        if score > best_score:
            best_score = score
            best_sk = sk_id
    return {"type": "skill", "skill_id": best_sk}


def _execute_single_attack(
    catalog: GameCatalog,
    rule: ArenaRule,
    state: BattleState,
    atk_side: int,
    action: dict[str, Any],
    went_first: bool,
    rng: random.Random,
) -> None:
    def_side = 2 if atk_side == 1 else 1
    atk_idx = state.p1_active if atk_side == 1 else state.p2_active
    def_idx = state.p2_active if atk_side == 1 else state.p1_active
    attacker = state.active_unit(atk_side)
    defender = state.active_unit(def_side)
    if not attacker.alive or not defender.alive:
        return

    if action.get("type") == "swap":
        target_idx = int(action["slot_index"])
        team = state.team(atk_side)
        if 0 <= target_idx < len(team) and team[target_idx].alive:
            if atk_side == 1:
                state.p1_active = target_idx
            else:
                state.p2_active = target_idx
            state.logs.append(f"🔄 Đội {atk_side} đổi sang **{team[target_idx].name_vi}**!")
            state.turn_events.append(
                {
                    "kind": "swap",
                    "side": atk_side,
                    "from_idx": int(atk_idx),
                    "to_idx": int(target_idx),
                    "unit_name": team[target_idx].name_vi,
                    "auto": False,
                }
            )
        return

    for cc_key, cc_lbl in (("stun", "💫 Choáng"), ("freeze", "❄️ Đóng Băng"), ("stasis", "⏳ Đình Trệ")):
        if cc_key in attacker.statuses:
            attacker.statuses.pop(cc_key, None)
            state.logs.append(f"{cc_lbl}: **{attacker.name_vi}** bị khống chế, mất lượt!")
            state.turn_events.append(
                {
                    "kind": "cc_skip",
                    "side": atk_side,
                    "unit_idx": int(atk_idx),
                    "unit_name": attacker.name_vi,
                    "status": cc_key,
                    "label": cc_lbl,
                }
            )
            return

    avail = attacker.available_skills()
    if avail:
        skill_id = action.get("skill_id") or avail[0]
        if skill_id not in avail:
            skill_id = avail[0]
    else:
        fallback = _fallback_skill_pool(attacker)
        req_skill = action.get("skill_id")
        skill_id = req_skill if req_skill in (attacker.unlocked_skills() or fallback) else fallback[0]
    sk = catalog.skills[skill_id]
    el_spec = catalog.elements[sk.element]
    if sk.cooldown > 0:
        attacker.cooldowns[skill_id] = sk.cooldown + 1

    if "blind" in attacker.statuses and rng.random() < attacker.statuses["blind"]["pct"]:
        state.logs.append(f"☀️ **{attacker.name_vi}** bị Chói Lòa nên đánh hụt **{sk.name_vi}**!")
        state.turn_events.append(
            {
                "kind": "miss",
                "atk_side": atk_side,
                "def_side": def_side,
                "atk_idx": int(atk_idx),
                "def_idx": int(def_idx),
                "unit_name": attacker.name_vi,
                "skill_id": sk.id,
                "skill_name": sk.name_vi,
                "element": sk.element,
                "element_color": el_spec.color,
                "element_emoji": el_spec.emoji,
                "reason": "blind",
            }
        )
        attacker.first_turn_done = True
        return

    pierce_shield = any(e.get("type") == "pierce_shield" for e in sk.effects)
    ignore_dr = any(e.get("type") == "ignore_dr" for e in sk.effects)
    ignore_karma = any(e.get("type") == "ignore_karma" for e in sk.effects)

    # Check Defender Karma / Mirage Dodge BEFORE damage!
    if defender.passive_id and not ignore_karma:
        dpa = catalog.passives[defender.passive_id]
        if dpa.hook in ("karma_dodge", "heroic_karma_vip"):
            if rng.random() < float(dpa.params.get("dodge_chance", 0.25)):
                karma_on = False
                if float(dpa.params.get("charge_mult", 1.0)) > 1.0:
                    defender.karma_charged = True
                    karma_on = True
                    state.logs.append(
                        f"☯️ [{dpa.name_vi}] **{defender.name_vi}** né hoàn toàn **{sk.name_vi}** và nạp Nghiệp Lực x2.0!"
                    )
                else:
                    state.logs.append(f"💨 [{dpa.name_vi}] **{defender.name_vi}** né hoàn toàn **{sk.name_vi}**!")
                state.last_hit = {"atk_side": atk_side, "skill_name": sk.name_vi, "damage": 0, "elem_mult": 1.0, "blocked": True}
                state.turn_events.append(
                    {
                        "kind": "dodge",
                        "atk_side": atk_side,
                        "def_side": def_side,
                        "atk_idx": int(atk_idx),
                        "def_idx": int(def_idx),
                        "attacker_name": attacker.name_vi,
                        "defender_name": defender.name_vi,
                        "skill_id": sk.id,
                        "skill_name": sk.name_vi,
                        "element": sk.element,
                        "element_color": el_spec.color,
                        "element_emoji": el_spec.emoji,
                        "karma_charged": karma_on,
                        "passive_name": dpa.name_vi,
                    }
                )
                attacker.first_turn_done = True
                return

    eff_atk = float(attacker.atk)
    if attacker.passive_id:
        apa = catalog.passives[attacker.passive_id]
        if apa.hook == "on_first_turn" and not attacker.first_turn_done:
            eff_atk *= 1.0 + float(apa.params.get("bonus_atk_pct", 0.0))
        elif apa.hook == "stacking_atk":
            bonus = min(float(apa.params.get("max_bonus", 0.24)), attacker.turns_on_field * float(apa.params.get("per_turn", 0.08)))
            eff_atk *= 1.0 + bonus
    if "buff_atk" in attacker.statuses:
        eff_atk *= 1.0 + attacker.statuses["buff_atk"]["pct"]
    if "debuff_atk" in attacker.statuses:
        eff_atk *= max(0.4, 1.0 - attacker.statuses["debuff_atk"]["pct"])

    # Element multiplier (supports High Elemental auto-best element!)
    if any(e.get("type") == "best_element_auto" for e in sk.effects):
        elem_mult = max(catalog.get_element_multiplier(el, defender.primary_element) for el in attacker.elements)
    else:
        elem_mult = catalog.get_element_multiplier(sk.element, defender.primary_element)

    # High Nebula crit dampen
    if elem_mult > 1.0 and defender.passive_id:
        dpa = catalog.passives[defender.passive_id]
        if dpa.hook == "crit_dampen":
            elem_mult *= 1.0 - float(dpa.params.get("crit_reduction", 0.20))

    # Campaign / Terrain elemental resonance modifiers
    if elem_mult > 1.0 and rule.counter_damage_mult != 1.0:
        elem_mult *= rule.counter_damage_mult
    elif atk_side == 1 and elem_mult <= 1.0 and rule.non_counter_damage_mult != 1.0:
        elem_mult *= rule.non_counter_damage_mult

    atk_syn = state.p1_syn_mods if atk_side == 1 else state.p2_syn_mods
    def_syn = state.p2_syn_mods if atk_side == 1 else state.p1_syn_mods
    if elem_mult > 1.0 and float(atk_syn.get("counter_bonus_pct", 0.0) or 0.0) > 0.0:
        elem_mult *= 1.0 + float(atk_syn["counter_bonus_pct"])

    sk_lv = attacker.skill_level(skill_id)
    power_eff = float(attacker.effective_skill_power(catalog, skill_id))
    for eff in sk.effects:
        if eff.get("type") == "multi_hit":
            hits = rng.randint(int(eff["min_hits"]), int(eff["max_hits"]))
            power_eff = 42.0 * hits * (1.0 + SKILL_LEVEL_POWER_BONUS * (sk_lv - 1))
    if float(atk_syn.get("skill_power_pct", 0.0) or 0.0) > 0.0:
        power_eff *= 1.0 + float(atk_syn["skill_power_pct"])

    dmg = eff_atk * (power_eff / 100.0) * elem_mult * rule.global_damage_mult * attacker.war_blessing_mult * rng.uniform(0.95, 1.05)

    # Bloodline Tempering Critical Hit (+1%/lv up to 20%, deals 1.5x damage!)
    bloodline_crit = False
    if attacker.crit_chance > 0.0 and rng.random() < attacker.crit_chance:
        bloodline_crit = True
        dmg *= 1.50

    # Consume Karma Charged x2.0 counter (prioritize dedicated karma_burst skills when unlocked!)
    has_karma_burst = any(e.get("type") == "karma_burst" for e in sk.effects)
    has_unlocked_karma_burst = any(
        any(e.get("type") == "karma_burst" for e in catalog.skills[s].effects)
        for s in attacker.unlocked_skills()
    )
    karma_fired = False
    if attacker.karma_charged and (has_karma_burst or not has_unlocked_karma_burst):
        attacker.karma_charged = False
        karma_fired = True
        dmg *= 2.0

    for eff in sk.effects:
        et = eff.get("type")
        if et == "bonus_if_enemy_hp_above" and (defender.hp / max(1, defender.max_hp)) > eff["threshold"]:
            dmg *= 1.0 + eff["pct"]
        elif et == "bonus_if_enemy_hp_below" and (defender.hp / max(1, defender.max_hp)) < eff["threshold"]:
            dmg *= 1.0 + eff["pct"]
        elif et == "bonus_if_enemy_debuffed" and any(tag in defender.statuses for tag in eff.get("tags", [])):
            dmg *= 1.0 + eff["pct"]
        elif et == "bonus_if_ally_dead" and any(not u.alive for u in state.team(atk_side)):
            dmg *= 1.0 + eff["pct"]
        elif et == "recoil_self_hp":
            recoil = max(1, int(round(attacker.hp * eff["pct"])))
            attacker.hp = max(1, attacker.hp - recoil)

    if attacker.passive_id:
        apa = catalog.passives[attacker.passive_id]
        if apa.hook == "on_outgoing_damage" and ("burn" in defender.statuses or "poison" in defender.statuses):
            dmg *= 1.0 + float(apa.params.get("bonus_vs_dot", 0.0))
        elif apa.hook == "low_hp_atk_boost" and (attacker.hp / max(1, attacker.max_hp)) < float(apa.params.get("threshold", 0.50)):
            dmg *= 1.0 + float(apa.params.get("bonus_dmg", 0.20))
        elif apa.hook == "bonus_vs_shield" and (defender.shield > 0 or defender.titan_shield_active):
            dmg *= 1.0 + float(apa.params.get("bonus_dmg", 0.20))
        elif apa.hook == "bonus_per_enemy_debuff":
            debuffs = sum(1 for k in defender.statuses if not k.startswith("buff_"))
            dmg *= 1.0 + min(float(apa.params.get("max_bonus", 0.30)), debuffs * float(apa.params.get("per_debuff", 0.10)))
        elif apa.hook == "bonus_if_faster" and went_first:
            dmg *= 1.0 + float(apa.params.get("bonus_dmg", 0.15))

    if "paralyze" in attacker.statuses:
        dmg *= 1.0 - attacker.statuses["paralyze"]["pct"]
    if "vulnerable" in defender.statuses:
        dmg *= 1.0 + defender.statuses["vulnerable"]["pct"]
    if not ignore_dr and "buff_dr" in defender.statuses:
        dmg *= 1.0 - defender.statuses["buff_dr"]["pct"]
    if not ignore_dr and float(def_syn.get("dr_pct", 0.0) or 0.0) > 0.0:
        dmg *= 1.0 - float(def_syn["dr_pct"])
    if not ignore_dr and defender.dmg_reduction_pct > 0.0:
        eff_dr = max(0.0, min(0.45, float(defender.dmg_reduction_pct)) - min(0.35, float(attacker.armor_pen_pct)))
        if eff_dr > 0.0:
            dmg *= 1.0 - eff_dr
    if attacker.armor_pen_pct > 0.0:
        dmg *= 1.0 + min(0.25, float(attacker.armor_pen_pct) * 0.35)

    if defender.passive_id and not ignore_dr:
        dpa = catalog.passives[defender.passive_id]
        if dpa.hook == "on_incoming_damage" and elem_mult <= 1.0:
            dmg *= 1.0 - float(dpa.params.get("non_crit_dr", 0.0))
        elif dpa.hook == "resist_basic_four" and sk.element in ("FL", "SE", "NA", "TE"):
            dmg *= 1.0 - float(dpa.params.get("dr", 0.15))

    final_dmg = max(1, int(round(dmg)))
    blocked_by_titan = False
    executed_flag = False
    reflect_dmg = 0
    shield_absorbed = 0

    if defender.titan_shield_active:
        defender.titan_shield_active = False
        blocked_by_titan = True
        final_dmg = 0
        state.logs.append(f"🛡️ [Khiên Titan] **{defender.name_vi}** chặn hoàn toàn **{sk.name_vi}** của {attacker.name_vi}!")
        if defender.passive_id:
            dpa = catalog.passives[defender.passive_id]
            refl_pct = float(dpa.params.get("break_reflect_atk_pct", 0.0))
            if refl_pct > 0:
                refl = max(1, int(round(defender.atk * refl_pct)))
                reflect_dmg = refl
                attacker.hp = max(0, attacker.hp - refl)
                state.logs.append(f"💥 Khiên vỡ phản ngược **{refl:,}** sát thương lên {attacker.name_vi}!")
            if dpa.params.get("break_freeze_chance") and rng.random() < float(dpa.params["break_freeze_chance"]):
                attacker.statuses["freeze"] = {"pct": 0.0, "turns": 1}
                state.logs.append(f"❄️ Khiên Băng vỡ làm Đóng Băng {attacker.name_vi}!")
            if dpa.params.get("break_heal_team_pct"):
                for ally in state.team(def_side):
                    _heal_unit(catalog, ally, int(round(ally.max_hp * float(dpa.params["break_heal_team_pct"]))), rule, attacker)
    else:
        hp_dmg = final_dmg
        if defender.shield > 0 and not pierce_shield:
            absorbed = min(defender.shield, hp_dmg)
            shield_absorbed = int(absorbed)
            defender.shield -= absorbed
            hp_dmg -= absorbed
        pre_ratio = defender.hp / max(1, defender.max_hp)
        defender.hp = max(0, defender.hp - hp_dmg)

        # Execute threshold (High Umbra)
        for eff in sk.effects:
            if eff.get("type") == "execute_below" and defender.alive and (defender.hp / max(1, defender.max_hp)) < float(eff["threshold"]):
                defender.hp = 0
                executed_flag = True
                state.logs.append(f"💀 **{sk.name_vi}** hành quyết ngay **{defender.name_vi}**!")

        if defender.hp == 0 and pre_ratio > 0.20 and defender.passive_id:
            dpa = catalog.passives[defender.passive_id]
            if dpa.hook == "on_hp_below_threshold" and "rewind_to_pct" in dpa.params and defender.passive_triggers < int(dpa.params.get("max_triggers", 1)):
                defender.hp = 1

        tag = " ☯️NGHIỆP x2!" if karma_fired else (" 🔥CRIT x2.0!" if elem_mult >= 2.0 else (" 🛡️KHÁNG x0.5" if elem_mult <= 0.5 else ""))
        if bloodline_crit:
            tag += " ⚡CHÍ MẠNG x1.5!"
        state.logs.append(f"⚔️ **{attacker.name_vi}** dùng **{sk.name_vi}** → **{defender.name_vi}** -{final_dmg:,} HP{tag}")

        # Defender on-hit slow passive
        if defender.alive and defender.passive_id:
            dpa = catalog.passives[defender.passive_id]
            if dpa.hook == "on_hit_slow_attacker":
                attacker.statuses["debuff_spd"] = {"pct": float(dpa.params.get("slow_pct", 0.15)), "turns": int(dpa.params.get("turns", 2))}

    state.last_hit = {
        "atk_side": atk_side,
        "skill_name": sk.name_vi,
        "damage": final_dmg,
        "elem_mult": elem_mult,
        "blocked": blocked_by_titan,
        "bloodline_crit": bloodline_crit,
    }

    atk_healed_total = 0
    atk_shield_gained = 0
    effects_applied: list[str] = []

    if elem_mult >= 2.0 and attacker.passive_id:
        apa = catalog.passives[attacker.passive_id]
        if apa.hook == "on_elemental_crit":
            red = int(apa.params.get("reduce_cd", 1))
            for k in list(attacker.cooldowns.keys()):
                attacker.cooldowns[k] = max(0, attacker.cooldowns[k] - red)
            state.logs.append(f"✨ [{apa.name_vi}] {attacker.name_vi} giảm {red} lượt hồi chiêu!")

    if not blocked_by_titan and final_dmg > 0 and float(atk_syn.get("lifesteal_pct", 0.0) or 0.0) > 0.0:
        syn_heal = _heal_unit(catalog, attacker, int(round(final_dmg * float(atk_syn["lifesteal_pct"]))), rule, defender)
        if syn_heal > 0:
            atk_healed_total += syn_heal
            state.logs.append(f"🩸 [Cộng Hưởng] {attacker.name_vi} hút +{syn_heal:,} HP!")

    if not blocked_by_titan and final_dmg > 0 and attacker.passive_id:
        apa = catalog.passives[attacker.passive_id]
        if apa.hook in ("passive_lifesteal", "corrupted_hybrid"):
            healed = _heal_unit(catalog, attacker, int(round(final_dmg * float(apa.params.get("lifesteal_pct", 0.15)))), rule, defender)
            if healed > 0:
                atk_healed_total += healed
                state.logs.append(f"🩸 [{apa.name_vi}] {attacker.name_vi} hút +{healed:,} HP!")
        elif apa.hook == "on_attack_random_debuff" and defender.alive and rng.random() < float(apa.params.get("chance", 0.25)):
            pick = rng.choice(("burn", "poison", "debuff_atk", "debuff_spd"))
            defender.statuses[pick] = {"pct": 0.10, "turns": 2}
            effects_applied.append(pick)

    for eff in sk.effects:
        et = eff.get("type")
        if rng.random() > float(eff.get("chance", 1.0)):
            continue
        if et in ("burn", "poison", "stun", "freeze", "stasis", "paralyze", "blind", "vulnerable", "debuff_atk", "debuff_spd", "anti_heal"):
            if defender.alive and not blocked_by_titan:
                # CC immunity once (Aurelius Rex)
                if et in ("stun", "freeze") and defender.passive_id:
                    dpa = catalog.passives[defender.passive_id]
                    if dpa.hook == "cc_immune_once" and defender.passive_triggers < int(dpa.params.get("max_triggers", 1)):
                        defender.passive_triggers += 1
                        state.logs.append(f"👑 [{dpa.name_vi}] {defender.name_vi} miễn nhiễm khống chế!")
                        continue
                defender.statuses[et] = {"pct": float(eff.get("pct", 0.0)), "turns": int(eff.get("turns", 1))}
                effects_applied.append(et)
        elif et == "random_debuff" and defender.alive and not blocked_by_titan:
            pick = rng.choice(("burn", "poison", "debuff_atk", "debuff_spd"))
            defender.statuses[pick] = {"pct": 0.10, "turns": int(eff.get("turns", 2))}
            effects_applied.append(pick)
        elif et in ("buff_atk", "buff_spd", "buff_dr"):
            attacker.statuses[et] = {"pct": float(eff.get("pct", 0.15)), "turns": int(eff.get("turns", 2))}
            effects_applied.append(et)
        elif et == "shield_self" and not rule.disable_shields_and_heals:
            gain_sh = int(round(attacker.max_hp * float(eff["pct"])))
            attacker.shield += gain_sh
            atk_shield_gained += gain_sh
            effects_applied.append("shield_self")
        elif et == "heal_self":
            atk_healed_total += _heal_unit(catalog, attacker, int(round(attacker.max_hp * float(eff["pct"]))), rule, defender)
        elif et == "heal_team":
            for ally in state.team(atk_side):
                h_ally = _heal_unit(catalog, ally, int(round(ally.max_hp * float(eff["pct"]))), rule, defender)
                if ally is attacker:
                    atk_healed_total += h_ally
        elif et == "lifesteal" and not blocked_by_titan and final_dmg > 0:
            atk_healed_total += _heal_unit(catalog, attacker, int(round(final_dmg * float(eff["pct"]))), rule, defender)
        elif et == "splash_bench" and not blocked_by_titan and final_dmg > 0:
            splash = max(1, int(round(final_dmg * float(eff["pct"]))))
            for idx, enemy in enumerate(state.team(def_side)):
                if idx != (state.p2_active if def_side == 2 else state.p1_active) and enemy.alive:
                    enemy.hp = max(1, enemy.hp - splash)
            effects_applied.append("splash_bench")
        elif et == "cleanse_self":
            for k in [k for k in attacker.statuses if not k.startswith("buff_")]:
                attacker.statuses.pop(k, None)
            effects_applied.append("cleanse_self")
        elif et == "dispel_enemy":
            for k in [k for k in defender.statuses if k.startswith("buff_")][: int(eff.get("count", 1))]:
                defender.statuses.pop(k, None)
        elif et == "steal_buff":
            for k in [k for k in defender.statuses if k.startswith("buff_")][: int(eff.get("count", 1))]:
                attacker.statuses[k] = defender.statuses.pop(k)
        elif et == "reduce_cd_self":
            amt = int(eff.get("amount", 1))
            for k in list(attacker.cooldowns.keys()):
                attacker.cooldowns[k] = max(0, attacker.cooldowns[k] - amt)
        elif et == "priority_next_turn":
            attacker.priority_next_turn = True

    state.turn_events.append(
        {
            "kind": "attack",
            "atk_side": atk_side,
            "def_side": def_side,
            "atk_idx": int(atk_idx),
            "def_idx": int(def_idx),
            "attacker_name": attacker.name_vi,
            "defender_name": defender.name_vi,
            "skill_id": sk.id,
            "skill_name": sk.name_vi,
            "skill_power": int(round(power_eff)),
            "element": sk.element,
            "element_name": el_spec.name_vi,
            "element_color": el_spec.color,
            "element_emoji": el_spec.emoji,
            "damage": int(final_dmg),
            "shield_absorbed": int(shield_absorbed),
            "reflect_dmg": int(reflect_dmg),
            "elem_mult": round(float(elem_mult), 2),
            "bloodline_crit": bool(bloodline_crit),
            "karma_fired": bool(karma_fired),
            "blocked_by_titan": bool(blocked_by_titan),
            "executed": bool(executed_flag),
            "healed": int(atk_healed_total),
            "shield_gained": int(atk_shield_gained),
            "effects_applied": effects_applied,
            "atk_hp_after": int(attacker.hp),
            "atk_max_hp": int(attacker.max_hp),
            "atk_shield_after": int(attacker.shield),
            "def_hp_after": int(defender.hp),
            "def_max_hp": int(defender.max_hp),
            "def_shield_after": int(defender.shield),
            "def_titan_after": bool(defender.titan_shield_active),
            "def_ko": not defender.alive,
        }
    )

    attacker.first_turn_done = True
    _check_threshold_passive(catalog, defender, rule, state.logs, opponent=attacker, state=state, side=def_side, unit_idx=def_idx)

    if not defender.alive:
        _try_phoenix_perk_revive(state, defender, side=def_side, unit_idx=def_idx)
    if not attacker.alive:
        _try_phoenix_perk_revive(state, attacker, side=atk_side, unit_idx=atk_idx)

    if not defender.alive:
        # On-kill passive (Dread Corsair)
        if attacker.alive and attacker.passive_id:
            apa = catalog.passives[attacker.passive_id]
            if apa.hook == "on_kill_heal":
                h_kill = _heal_unit(catalog, attacker, int(round(attacker.max_hp * float(apa.params.get("heal_pct", 0.25)))), rule)
                attacker.statuses["buff_atk"] = {"pct": float(apa.params.get("atk_pct", 0.15)), "turns": 2}
                if h_kill > 0:
                    state.turn_events.append(
                        {
                            "kind": "passive_trigger",
                            "side": atk_side,
                            "unit_idx": int(atk_idx),
                            "unit_name": attacker.name_vi,
                            "passive_name": apa.name_vi,
                            "effect": "heal",
                            "amount": int(h_kill),
                            "hp_after": int(attacker.hp),
                            "max_hp": int(attacker.max_hp),
                        }
                    )
        # On-KO passive (Redemption revive / High Master Karma ally shield!)
        _check_on_ko_passive(catalog, state, def_side, defender, rule)


def execute_battle_turn(
    catalog: GameCatalog,
    state: BattleState,
    p1_action: dict[str, Any],
    p2_action: dict[str, Any] | None = None,
    rng: random.Random | None = None,
) -> BattleState:
    if state.winner_side is not None:
        return state
    state.turn_events.clear()
    rule = RULES_BY_ID[state.rule_id]
    rand = rng or random.Random()
    act2 = p2_action or choose_ai_action(catalog, state, side=2)

    u1, u2 = state.active_unit(1), state.active_unit(2)

    def sort_key(act: dict[str, Any], unit: CombatUnit) -> tuple[int, int, int]:
        return (1 if act.get("type") == "swap" else 0, 1 if unit.priority_next_turn else 0, _effective_spd(catalog, unit))

    k1 = sort_key(p1_action, u1)
    k2 = sort_key(act2, u2)
    if k1 > k2:
        order = [(1, p1_action), (2, act2)]
    elif k2 > k1:
        order = [(2, act2), (1, p1_action)]
    else:
        order = [(1, p1_action), (2, act2)] if rand.random() < 0.5 else [(2, act2), (1, p1_action)]

    u1.priority_next_turn = False
    u2.priority_next_turn = False
    actor_before = {1: state.active_unit(1), 2: state.active_unit(2)}

    for idx_ord, (side, act) in enumerate(order):
        if state.winner_side is not None:
            break
        cur_actor = state.active_unit(side)
        if not cur_actor.alive or cur_actor is not actor_before[side]:
            continue
        _execute_single_attack(catalog, rule, state, side, act, went_first=(idx_ord == 0), rng=rand)
        if idx_ord == 0:
            other = 2 if side == 1 else 1
            if not state.active_unit(side).alive and state.active_unit(other).alive:
                if not _auto_swap_if_ko(state, side, state.logs):
                    state.winner_side = other
                    break

    ko_swapped_sides: set[int] = set()
    if state.winner_side is None:
        for chk in (1, 2):
            if not state.active_unit(chk).alive:
                if not _auto_swap_if_ko(state, chk, state.logs):
                    state.winner_side = 2 if chk == 1 else 1
                    break
                ko_swapped_sides.add(chk)

    if state.winner_side is None:
        for side in (1, 2):
            if side in ko_swapped_sides:
                continue
            opp = state.active_unit(2 if side == 1 else 1)
            cur_u_idx = state.p1_active if side == 1 else state.p2_active
            _tick_end_of_turn(catalog, state.active_unit(side), rule, state.logs, opponent=opp, state=state, side=side, unit_idx=cur_u_idx)
            if not state.active_unit(side).alive:
                _try_phoenix_perk_revive(state, state.active_unit(side), side=side, unit_idx=cur_u_idx)
            if not state.active_unit(side).alive:
                _check_on_ko_passive(catalog, state, side, state.active_unit(side), rule)
            if not _auto_swap_if_ko(state, side, state.logs):
                state.winner_side = 2 if side == 1 else 1
                break
        state.turn += 1
        if state.winner_side is None and state.turn > 50:
            state.winner_side = 1 if sum(u.hp for u in state.p1_team) >= sum(u.hp for u in state.p2_team) else 2
            state.logs.append("⏱️ Hết 50 lượt! Phân thắng bại theo tổng HP còn lại.")

    if state.winner_side is not None:
        wname = state.p1_name if state.winner_side == 1 else state.p2_name
        state.logs.append(f"🏆 **{wname}** giành chiến thắng sau {state.turn} lượt!")
    return state


def run_auto_battle(catalog: GameCatalog, state: BattleState, rng: random.Random | None = None) -> BattleState:
    rand = rng or random.Random()
    while state.winner_side is None:
        execute_battle_turn(
            catalog, state, choose_ai_action(catalog, state, 1), choose_ai_action(catalog, state, 2), rng=rand
        )
    return state


BO3_SQUAD_LABELS: tuple[str, ...] = ("Đội Trước", "Đội Giữa", "Đội Sau")


def run_bo3_arena_battle(
    catalog: GameCatalog,
    rule: ArenaRule,
    p1_name: str,
    p1_squads: list[list[dict[str, Any]]],
    p2_name: str,
    p2_squads: list[list[dict[str, Any]]],
    match_id: str | None = None,
    rng: random.Random | None = None,
    round_runner: Any | None = None,
) -> dict[str, Any]:
    """
    Execute a Best-of-3 Arena match across 3 squad positions (Trước / Giữa / Sau).
    Stops early on a clean 2-0 sweep; an empty squad forfeits its round cleanly.
    """
    rand = rng or random.Random()
    mid = match_id or uuid.uuid4().hex
    p1_wins = 0
    p2_wins = 0
    rounds: list[dict[str, Any]] = []

    for idx in range(3):
        if p1_wins >= 2 or p2_wins >= 2:
            break
        sq1 = (p1_squads[idx] if idx < len(p1_squads) else [])[:3]
        sq2 = (p2_squads[idx] if idx < len(p2_squads) else [])[:3]
        label = BO3_SQUAD_LABELS[idx]

        if not sq1 and not sq2:
            rounds.append(
                {
                    "round_no": idx + 1,
                    "label": label,
                    "winner_side": None,
                    "forfeit": True,
                    "turns": 0,
                    "state": None,
                    "extra": None,
                    "note": f"Ván {idx + 1} ({label}): Cả hai đội trống — bỏ qua.",
                }
            )
            continue
        if not sq1:
            p2_wins += 1
            rounds.append(
                {
                    "round_no": idx + 1,
                    "label": label,
                    "winner_side": 2,
                    "forfeit": True,
                    "turns": 0,
                    "state": None,
                    "extra": None,
                    "note": f"🏳️ Ván {idx + 1} ({label}): **{p1_name}** không có rồng — **{p2_name}** thắng ván!",
                }
            )
            continue
        if not sq2:
            p1_wins += 1
            rounds.append(
                {
                    "round_no": idx + 1,
                    "label": label,
                    "winner_side": 1,
                    "forfeit": True,
                    "turns": 0,
                    "state": None,
                    "extra": None,
                    "note": f"🏳️ Ván {idx + 1} ({label}): **{p2_name}** không có rồng — **{p1_name}** thắng ván!",
                }
            )
            continue

        st = create_battle(catalog, rule, p1_name, sq1, p2_name, sq2, match_id=f"{mid}_r{idx + 1}")
        extra = None
        if round_runner is not None:
            extra = round_runner(catalog, st, rand)
        else:
            run_auto_battle(catalog, st, rng=rand)

        rw = int(st.winner_side or 1)
        if rw == 1:
            p1_wins += 1
        else:
            p2_wins += 1
        rounds.append(
            {
                "round_no": idx + 1,
                "label": label,
                "winner_side": rw,
                "forfeit": False,
                "turns": int(st.turn),
                "state": st,
                "extra": extra,
                "note": f"Ván {idx + 1} ({label}): **{(p1_name if rw == 1 else p2_name)}** thắng sau {st.turn} lượt!",
            }
        )

    if p1_wins > p2_wins:
        overall_winner = 1
    elif p2_wins > p1_wins:
        overall_winner = 2
    else:
        overall_winner = 1 if any(p1_squads) else 2

    is_sweep = (p1_wins == 2 and p2_wins == 0) or (p2_wins == 2 and p1_wins == 0)
    return {
        "match_id": mid,
        "p1_name": p1_name,
        "p2_name": p2_name,
        "winner_side": overall_winner,
        "p1_wins": p1_wins,
        "p2_wins": p2_wins,
        "is_sweep": is_sweep,
        "rounds": rounds,
    }


ARENA_MAX_ENERGY = 6
ARENA_REGEN_SEC = 1800               # 1 lượt mỗi 30 phút
ARENA_COOLDOWN_SEC = 20              # tối thiểu 20 giây giữa 2 trận
ARENA_SAME_TARGET_COOLDOWN_SEC = 1800  # 30 phút mới được tái đấu cùng 1 đồng đội PvP
ARENA_REFILL_GEMS = 15               # 15 Gems nạp đầy 6/6 lượt


def _compute_regenerated_energy(
    energy: int,
    last_regen_at: int,
    ts: int,
    max_energy: int = ARENA_MAX_ENERGY,
) -> tuple[int, int, int]:
    """Return (new_energy, new_last_regen_at, next_regen_in_sec)."""
    if energy >= max_energy:
        return max_energy, ts, 0
    elapsed = max(0, ts - last_regen_at)
    gained = elapsed // ARENA_REGEN_SEC
    new_energy = min(max_energy, energy + gained)
    if new_energy >= max_energy:
        return max_energy, ts, 0
    new_last = last_regen_at + gained * ARENA_REGEN_SEC
    next_in = max(1, ARENA_REGEN_SEC - (ts - new_last))
    return new_energy, new_last, next_in


async def get_arena_energy(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Read current Arena Energy (with live auto-regen & VIP 5+ max-energy applied) without mutating DB."""
    ts = int(now if now is not None else time.time())
    vip_lv = await get_player_vip_level(db, user_id)
    max_en = ARENA_MAX_ENERGY + get_vip_spec(vip_lv).extra_arena_energy
    cur = await db.execute("SELECT energy, last_regen_at, last_battle_at FROM arena_energy WHERE user_id = ?", (user_id,))
    row = await cur.fetchone()
    if row is None:
        return {
            "energy": max_en,
            "max_energy": max_en,
            "next_regen_in_sec": 0,
            "cooldown_left_sec": 0,
        }
    energy, _, next_in = _compute_regenerated_energy(int(row["energy"]), int(row["last_regen_at"]), ts, max_energy=max_en)
    cd_left = max(0, ARENA_COOLDOWN_SEC - (ts - int(row["last_battle_at"])))
    return {
        "energy": energy,
        "max_energy": max_en,
        "next_regen_in_sec": next_in,
        "cooldown_left_sec": cd_left,
    }


async def consume_arena_energy(
    db: aiosqlite.Connection,
    user_id: int,
    target_user_id: int | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Atomically check anti-spam cooldowns + PvP same-target guard and deduct 1 Arena Energy.
    Returns structured dict {'ok': True/False, ...} for clean Discord UX.
    """
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        vip_lv = await get_player_vip_level(db, user_id)
        max_en = ARENA_MAX_ENERGY + get_vip_spec(vip_lv).extra_arena_energy
        cur = await db.execute("SELECT energy, last_regen_at, last_battle_at FROM arena_energy WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        if row is None:
            energy, last_regen, last_battle = max_en, ts, 0
            await db.execute(
                "INSERT INTO arena_energy (user_id, energy, last_regen_at, last_battle_at) VALUES (?, ?, ?, 0)",
                (user_id, max_en, ts),
            )
        else:
            energy, last_regen, last_battle = int(row["energy"]), int(row["last_regen_at"]), int(row["last_battle_at"])

        # 1. Per-match anti-spam cooldown (20s)
        cd_left = ARENA_COOLDOWN_SEC - (ts - last_battle)
        if last_battle > 0 and cd_left > 0:
            await db.execute("COMMIT")
            return {
                "ok": False,
                "reason": "COOLDOWN",
                "cooldown_left_sec": cd_left,
                "message": f"⏳ Đánh chậm lại chút! Chờ **{cd_left} giây** nữa mới có thể vào trận tiếp theo.",
            }

        # 2. PvP same-opponent anti-bullying guard (30m)
        if target_user_id is not None:
            pvp_cur = await db.execute(
                """
                SELECT created_at FROM arena_matches
                WHERE p1_id = ? AND p2_id = ? AND created_at > ?
                ORDER BY created_at DESC LIMIT 1
                """,
                (user_id, target_user_id, ts - ARENA_SAME_TARGET_COOLDOWN_SEC),
            )
            prev = await pvp_cur.fetchone()
            if prev is not None:
                wait_sec = ARENA_SAME_TARGET_COOLDOWN_SEC - (ts - int(prev["created_at"]))
                wait_min = max(1, (wait_sec + 59) // 60)
                await db.execute("COMMIT")
                return {
                    "ok": False,
                    "reason": "SAME_TARGET_COOLDOWN",
                    "wait_sec": wait_sec,
                    "message": (
                        f"🛡️ Chống farm 1 người: Bạn vừa thách đấu đồng đội này rồi! "
                        f"Hãy chờ **{wait_min} phút** nữa hoặc thách đấu người khác / đánh Bot Arena."
                    ),
                }

        # 3. Regenerate & deduct 1 Arena Energy
        new_energy, new_last_regen, next_in = _compute_regenerated_energy(energy, last_regen, ts, max_energy=max_en)
        if new_energy < 1:
            mins, secs = divmod(next_in, 60)
            await db.execute(
                "UPDATE arena_energy SET energy = ?, last_regen_at = ? WHERE user_id = ?",
                (new_energy, new_last_regen, user_id),
            )
            await db.execute("COMMIT")
            return {
                "ok": False,
                "reason": "NO_ENERGY",
                "energy": 0,
                "max_energy": max_en,
                "next_regen_in_sec": next_in,
                "message": (
                    f"⚡ Bạn đã hết lượt Đấu Trường (**0/{max_en}**)! "
                    f"Tự hồi 1 lượt sau **{mins} phút {secs:02d} giây**, hoặc bấm nút bên dưới để nạp đầy **{max_en}/{max_en} lượt ({ARENA_REFILL_GEMS} 💎)**."
                ),
            }

        after_energy = new_energy - 1
        save_regen_at = ts if new_energy >= max_en else new_last_regen
        await db.execute(
            "UPDATE arena_energy SET energy = ?, last_regen_at = ?, last_battle_at = ? WHERE user_id = ?",
            (after_energy, save_regen_at, ts, user_id),
        )
        await db.execute("COMMIT")
        next_after = max(1, ARENA_REGEN_SEC - (ts - save_regen_at)) if after_energy < max_en else 0
        return {
            "ok": True,
            "energy_left": after_energy,
            "max_energy": max_en,
            "next_regen_in_sec": next_after,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def refill_arena_energy_with_gems(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Refill Arena Energy back to full (6/6 or 7/7 for VIP 5+) for 15 Gems."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        vip_lv = await get_player_vip_level(db, user_id)
        max_en = ARENA_MAX_ENERGY + get_vip_spec(vip_lv).extra_arena_energy
        cur = await db.execute("SELECT energy, last_regen_at, last_battle_at FROM arena_energy WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        if row is None:
            cur_energy, last_battle = max_en, 0
        else:
            cur_energy, _, _ = _compute_regenerated_energy(int(row["energy"]), int(row["last_regen_at"]), ts, max_energy=max_en)
            last_battle = int(row["last_battle_at"])
        if cur_energy >= max_en:
            raise ValueError(f"Thể Lực Đấu Trường đã đầy ({max_en}/{max_en}), không cần nạp thêm!")

        new_gems = await mutate_currency_in_tx(
            db, user_id, "gems", -ARENA_REFILL_GEMS, reason="arena_energy_refill", ts=ts
        )
        await db.execute(
            """
            INSERT INTO arena_energy (user_id, energy, last_regen_at, last_battle_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET energy = excluded.energy, last_regen_at = excluded.last_regen_at
            """,
            (user_id, max_en, ts, last_battle),
        )
        await db.execute("COMMIT")
        return {
            "energy": max_en,
            "max_energy": max_en,
            "gems_spent": ARENA_REFILL_GEMS,
            "new_gems_balance": new_gems,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def settle_arena_match(
    db: aiosqlite.Connection,
    match_id: str,
    week_id: str,
    rule_id: str,
    p1_id: int,
    p2_id: int | None,
    winner_side: int,
    state_summary: dict[str, Any],
    now: int | None = None,
    sweep_bonus: bool = False,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    winner_id = p1_id if winner_side == 1 else p2_id

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT rewarded FROM arena_matches WHERE match_id = ?", (match_id,))
        existing = await cur.fetchone()
        if existing is not None and int(existing["rewarded"]) == 1:
            await db.execute("ROLLBACK")
            return {"already_settled": True}

        p1_cur = await db.execute("SELECT arena_elo FROM players WHERE user_id = ?", (p1_id,))
        p1_elo = int((await p1_cur.fetchone())["arena_elo"])
        is_pvp = p2_id is not None and int(p2_id) != int(p1_id)
        p2_elo = 1000
        if is_pvp:
            p2_cur = await db.execute("SELECT arena_elo FROM players WHERE user_id = ?", (p2_id,))
            p2_row = await p2_cur.fetchone()
            if p2_row is not None:
                p2_elo = int(p2_row["arena_elo"])

        vip_lv = await get_player_vip_level(db, p1_id)
        prosp_mult = await get_prosperity_combat_gold_mult(db, p1_id, now=ts)
        if winner_side == 1:
            sweep_mult = 1.20 if sweep_bonus else 1.0
            gold_reward = int(round(apply_vip_reward(600, vip_lv) * prosp_mult * sweep_mult))
            food_reward = apply_vip_reward(350, vip_lv)
        else:
            gold_reward = int(round(apply_vip_reward(150, vip_lv) * prosp_mult))
            food_reward = apply_vip_reward(100, vip_lv)

        # ELO only updates on real PvP matches (p2_id is not None); Bot Arena never awards or deducts ELO.
        new_p1_elo = p1_elo
        new_p2_elo = p2_elo
        arena_coins_reward = 0
        p2_arena_coins_reward = 0
        enemy_guild_hit = False
        bounty_triggered = False
        revenge_triggered = False

        if is_pvp:
            from bot.engine.elo_war_engine import (
                ATTACK_LOSS_MIN_ELO,
                BOUNTY_ELO_DIFF,
                BOUNTY_HIGH_ELO_WIN_COINS,
                DEFENSE_LOSS_MAX_ELO,
                DEFENSE_LOSS_RATIO,
                DEFENSE_WIN_COINS,
                DEFENSE_WIN_DAILY_COIN_CAP,
                DEFENSE_WIN_MIN_ELO,
                vn_day_start_ts,
            )

            # Check guild membership for Guild ELO War Bounty & Revenge rewards
            a_cur = await db.execute(
                "SELECT user_id, alliance_id FROM alliance_members WHERE user_id IN (?, ?)",
                (p1_id, p2_id),
            )
            a_map = {int(r["user_id"]): str(r["alliance_id"]) for r in await a_cur.fetchall()}
            p1_aid = a_map.get(int(p1_id))
            p2_aid = a_map.get(int(p2_id))
            is_enemy_guild = bool(p1_aid and p2_aid and p1_aid != p2_aid)

            if winner_side == 1:
                base_new_p1, _ = calc_elo_change(p1_elo, p2_elo)
                gain = max(1, base_new_p1 - p1_elo)
                # Defense loss softened (60% of attacker gain, capped at -16 ELO/match)
                loss = min(DEFENSE_LOSS_MAX_ELO, max(1, int(round(gain * DEFENSE_LOSS_RATIO))))
                arena_coins_reward += 5  # Base PvP victory Arena Coins
                if is_enemy_guild:
                    enemy_guild_hit = True
                    arena_coins_reward += 10
                    if (p2_elo - p1_elo) >= BOUNTY_ELO_DIFF:
                        bounty_triggered = True
                        arena_coins_reward += BOUNTY_HIGH_ELO_WIN_COINS  # Coins only (no ELO swing multiplier)
                rev_cur = await db.execute(
                    "SELECT 1 FROM arena_matches WHERE p1_id = ? AND p2_id = ? AND winner_id = ? AND created_at >= ? LIMIT 1",
                    (p2_id, p1_id, p2_id, ts - 86_400),
                )
                if await rev_cur.fetchone() is not None:
                    revenge_triggered = True
                    arena_coins_reward += 10
                new_p1_elo = p1_elo + gain
                new_p2_elo = max(100, p2_elo - loss)
            else:
                base_new_p2, base_new_p1 = calc_elo_change(p2_elo, p1_elo)
                att_loss = max(ATTACK_LOSS_MIN_ELO, p1_elo - base_new_p1)
                def_gain = max(DEFENSE_WIN_MIN_ELO, base_new_p2 - p2_elo)
                new_p1_elo = max(100, p1_elo - att_loss)
                new_p2_elo = p2_elo + def_gain

                day_start = vn_day_start_ts(ts)
                def_cur = await db.execute(
                    "SELECT COUNT(*) FROM arena_matches WHERE p2_id = ? AND winner_id = ? AND created_at >= ?",
                    (p2_id, p2_id, day_start),
                )
                def_wins_today = int((await def_cur.fetchone())[0])
                if def_wins_today < DEFENSE_WIN_DAILY_COIN_CAP:
                    p2_arena_coins_reward = DEFENSE_WIN_COINS

            await db.execute(
                "UPDATE players SET arena_elo = ?, arena_coins = arena_coins + ?, updated_at = ? WHERE user_id = ?",
                (new_p1_elo, arena_coins_reward, ts, p1_id),
            )
            await db.execute(
                "UPDATE players SET arena_elo = ?, arena_coins = arena_coins + ?, updated_at = ? WHERE user_id = ?",
                (new_p2_elo, p2_arena_coins_reward, ts, p2_id),
            )

        await mutate_currency_in_tx(db, p1_id, "gold", gold_reward, f"arena:{match_id}", ref_id=f"arena_g:{match_id}:{p1_id}", ts=ts)
        await mutate_currency_in_tx(db, p1_id, "food", food_reward, f"arena:{match_id}", ref_id=f"arena_f:{match_id}:{p1_id}", ts=ts)

        await db.execute(
            """
            INSERT OR REPLACE INTO arena_matches (match_id, week_id, rule_id, p1_id, p2_id, state_json, winner_id, version, rewarded, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, 1, ?)
            """,
            (match_id, week_id, rule_id, p1_id, p2_id, json.dumps(state_summary, ensure_ascii=False), winner_id, ts),
        )
        await db.execute("COMMIT")
        return {
            "already_settled": False,
            "is_pvp": is_pvp,
            "p1_elo_before": p1_elo,
            "p1_elo_after": new_p1_elo,
            "p2_elo_before": p2_elo,
            "p2_elo_after": new_p2_elo,
            "gold_reward": gold_reward,
            "food_reward": food_reward,
            "arena_coins_reward": arena_coins_reward,
            "p2_arena_coins_reward": p2_arena_coins_reward,
            "enemy_guild_hit": enemy_guild_hit,
            "bounty_triggered": bounty_triggered,
            "revenge_triggered": revenge_triggered,
            "winner_side": winner_side,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
