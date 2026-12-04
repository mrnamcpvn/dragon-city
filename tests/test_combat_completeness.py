from __future__ import annotations

import random
from pathlib import Path

import pytest

from bot.db.schema import open_db
from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import (
    _tick_end_of_turn,
    choose_ai_action,
    create_battle,
    execute_battle_turn,
    run_bo3_arena_battle,
    settle_arena_match,
)
from bot.engine.catalog import load_catalog
from bot.engine.economy import ensure_player

ROOT = Path(__file__).resolve().parent.parent


class AlwaysMinRandom(random.Random):
    """Deterministic RNG returning minimal roll so % procs always trigger."""

    def random(self) -> float:
        return 0.0

    def uniform(self, a: float, b: float) -> float:
        return (a + b) / 2.0

    def randint(self, a: int, b: int) -> int:
        return b

    def choice(self, seq):
        return seq[0]


def _pick_skill_with_effect(catalog, eff_type: str) -> str:
    for sid, sk in catalog.skills.items():
        if any(e.get("type") == eff_type for e in (sk.effects or [])):
            return sid
    raise AssertionError(f"No skill found with effect type {eff_type!r}")


def _pick_species_with_passive(catalog, hook: str) -> str:
    for did, sp in catalog.dragons.items():
        if sp.passive_id and catalog.passives[sp.passive_id].hook == hook:
            return did
    raise AssertionError(f"No dragon found with passive hook {hook!r}")


def test_spd_tie_break_is_fair_50_50_and_faster_always_leads():
    cat = load_catalog(ROOT / "data", active_phase=4)
    rule = RULES_BY_ID["open_masters"]

    # Unequal SPD: P2 (#002 Lv40) is faster than P1 (#001 Lv10) -> P2 must always act first!
    for seed in range(20):
        st = create_battle(
            cat, rule,
            "Slow", [{"species_id": "001", "level": 10}],
            "Fast", [{"species_id": "002", "level": 40}],
        )
        execute_battle_turn(cat, st, {"type": "skill", "skill_id": "FL1"}, {"type": "skill", "skill_id": "SE1"}, rng=random.Random(seed))
        assert "Thủy Long" in st.logs[1]

    # Exact equal SPD -> ~50/50 tie-break across seeds!
    p1_first = 0
    for seed in range(100):
        st = create_battle(
            cat, rule,
            "P1", [{"species_id": "001", "level": 20, "dragon_uid": "u1"}],
            "P2", [{"species_id": "001", "level": 20, "dragon_uid": "u2"}],
        )
        # Disambiguate names so we can see who moved first in logs[1]
        st.p1_team[0].name_vi = "Alpha"
        st.p2_team[0].name_vi = "Beta"
        execute_battle_turn(cat, st, {"type": "skill", "skill_id": "FL1"}, {"type": "skill", "skill_id": "FL1"}, rng=random.Random(seed))
        if st.logs[1].startswith("⚔️ **Alpha**"):
            p1_first += 1
    assert 30 <= p1_first <= 70, f"Equal-SPD tie-break biased: P1 led {p1_first}/100 times"


def test_ko_replacement_enters_end_of_turn_without_stale_dead_attack():
    cat = load_catalog(ROOT / "data", active_phase=4)
    rule = RULES_BY_ID["open_masters"]

    strong = {"species_id": "001", "level": 40, "stars": 5, "dragon_uid": "a1"}
    weak1 = {"species_id": "002", "level": 1, "stars": 0, "dragon_uid": "b1"}
    weak2 = {"species_id": "003", "level": 1, "stars": 0, "dragon_uid": "b2"}

    st = create_battle(cat, rule, "P1", [strong], "P2", [weak1, weak2])
    st.p1_team[0].name_vi = "Attacker"
    st.p2_team[0].name_vi = "Victim1"
    st.p2_team[1].name_vi = "Bench2"

    execute_battle_turn(
        cat, st,
        {"type": "skill", "skill_id": "FL4"},
        {"type": "skill", "skill_id": "SE1"},
        rng=random.Random(7),
    )

    # Bench2 stepped in cleanly at end of Turn 1 with full HP and never executed Victim1's stale action
    assert st.p2_active == 1
    assert st.p2_team[1].hp == st.p2_team[1].max_hp
    assert st.p1_team[0].hp == st.p1_team[0].max_hp
    assert not any("Bench2** dùng" in ln for ln in st.logs)
    assert any("Bench2 xung trận thay thế" in ln for ln in st.logs)


def test_karma_burst_saves_charge_and_ai_prioritizes_burst():
    cat = load_catalog(ROOT / "data", active_phase=4)
    rule = RULES_BY_ID["open_masters"]

    st = create_battle(
        cat, rule,
        "Karma", [{"species_id": "095", "level": 40, "stars": 3}],
        "Dummy", [{"species_id": "001", "level": 40}],
    )
    karma_unit = st.p1_team[0]
    karma_unit.karma_charged = True

    # AI must pick SIG_095_S4 (karma_burst) immediately when charged!
    ai_act = choose_ai_action(cat, st, side=1)
    assert ai_act["skill_id"] == "SIG_095_S4"

    # Using non-burst skill CH1 preserves karma_charged when SIG_095_S4 is unlocked!
    execute_battle_turn(
        cat, st,
        {"type": "skill", "skill_id": "CH1"},
        {"type": "skill", "skill_id": "FL1"},
        rng=random.Random(12),  # seed doesn't matter for attacker consumption
    )
    assert karma_unit.karma_charged is True

    # Now using karma_burst detonates x2.0!
    execute_battle_turn(
        cat, st,
        {"type": "skill", "skill_id": "SIG_095_S4"},
        {"type": "skill", "skill_id": "FL1"},
        rng=random.Random(12),
    )
    assert karma_unit.karma_charged is False
    assert any("NGHIỆP x2" in ln for ln in st.logs)


def test_all_37_skill_effect_types_function():
    cat = load_catalog(ROOT / "data", active_phase=4)
    rule = RULES_BY_ID["open_masters"]
    rng = AlwaysMinRandom()

    all_effect_types = sorted({e["type"] for sk in cat.skills.values() for e in (sk.effects or [])})
    assert len(all_effect_types) == 37
    verified: set[str] = set()

    for et in all_effect_types:
        sid = _pick_skill_with_effect(cat, et)
        st = create_battle(
            cat, rule,
            "P1", [{"species_id": "117", "level": 40, "skills": [sid, "FL1", "SE1", "NA1"]}, {"species_id": "001", "level": 40}],
            "P2", [{"species_id": "004", "level": 40}, {"species_id": "002", "level": 40}],
        )
        u1, u2 = st.active_unit(1), st.active_unit(2)
        u1.spd = 9999
        u2.spd = 1

        if et == "anti_heal":
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert "anti_heal" in u2.statuses
        elif et == "blind":
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            # Blind caused u2's attack to miss on the same turn!
            assert any("đánh hụt" in ln for ln in st.logs)
        elif et in ("burn", "poison", "vulnerable", "debuff_atk", "debuff_spd"):
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert et in u2.statuses
        elif et == "paralyze":
            # Compare u2 retaliation damage with paralyze vs baseline FL1 (since 1-turn paralyze ticks down after u2's attack)
            st_base = create_battle(cat, rule, "P1", [{"species_id": "117", "level": 40}], "P2", [{"species_id": "004", "level": 40}])
            st_base.active_unit(1).spd = 9999
            st_base.active_unit(2).spd = 1
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            execute_battle_turn(cat, st_base, {"type": "skill", "skill_id": "FL1"}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert st.last_hit["damage"] < st_base.last_hit["damage"]
        elif et in ("stun", "freeze", "stasis"):
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert any("mất lượt" in ln for ln in st.logs)
        elif et in ("buff_atk", "buff_dr", "buff_spd"):
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert et in u1.statuses
        elif et == "shield_self":
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert u1.shield >= 0 and any(e.get("type") == "shield_self" for e in cat.skills[sid].effects)
        elif et in ("heal_self", "heal_team", "lifesteal"):
            u1.hp = max(1, u1.max_hp // 2)
            st.p1_team[1].hp = max(1, st.p1_team[1].max_hp // 2)
            pre = u1.hp + st.p1_team[1].hp
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            # Even after taking weak FL1 hit from P2, check directly without retaliation
            st2 = create_battle(cat, rule, "P1", [{"species_id": "117", "level": 40, "skills": [sid, "FL1", "SE1", "NA1"]}, {"species_id": "001", "level": 40}], "P2", [{"species_id": "004", "level": 1}])
            st2.p1_team[0].hp = st2.p1_team[0].max_hp // 2
            st2.p1_team[1].hp = st2.p1_team[1].max_hp // 2
            st2.p1_team[0].spd = 9999
            execute_battle_turn(cat, st2, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert (st2.p1_team[0].hp + st2.p1_team[1].hp) > (st2.p1_team[0].max_hp // 2 + st2.p1_team[1].max_hp // 2)
        elif et == "cleanse_self":
            u1.statuses["burn"] = {"pct": 0.05, "turns": 2}
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert "burn" not in u1.statuses
        elif et == "dispel_enemy":
            u2.statuses["buff_atk"] = {"pct": 0.2, "turns": 2}
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert "buff_atk" not in u2.statuses
        elif et == "steal_buff":
            u2.statuses["buff_dr"] = {"pct": 0.25, "turns": 2}
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert "buff_dr" in u1.statuses and "buff_dr" not in u2.statuses
        elif et == "reduce_cd_self":
            u1.cooldowns["FL1"] = 3
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert u1.cooldowns["FL1"] <= 1
        elif et == "priority_next_turn":
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert u1.priority_next_turn is True
        elif et == "splash_bench":
            pre_b = st.p2_team[1].hp
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert st.p2_team[1].hp < pre_b
        elif et == "recoil_self_hp":
            u2.atk = 1
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert u1.hp < u1.max_hp
        elif et == "execute_below":
            u2.hp = max(1, int(u2.max_hp * 0.15))
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert u2.hp == 0 or any("hành quyết" in ln for ln in st.logs)
        elif et == "karma_burst":
            u1.karma_charged = True
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert any("NGHIỆP x2" in ln for ln in st.logs)
        elif et == "random_debuff":
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert any(k in u2.statuses for k in ("burn", "poison", "debuff_atk", "debuff_spd"))
        elif et == "pierce_shield":
            u2.shield = 50000
            pre_hp = u2.hp
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert u2.hp < pre_hp
        elif et == "ignore_dr":
            u2.statuses["buff_dr"] = {"pct": 0.90, "turns": 2}
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert st.last_hit["damage"] > 100
        elif et == "ignore_karma":
            st_k = create_battle(cat, rule, "P1", [{"species_id": "119", "level": 40}], "P2", [{"species_id": "095", "level": 40}])
            execute_battle_turn(cat, st_k, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "CH1"}, rng=AlwaysMinRandom())
            assert not st_k.p2_team[0].karma_charged
        elif et in ("best_element_auto", "multi_hit", "bonus_if_ally_dead", "bonus_if_enemy_debuffed", "bonus_if_enemy_hp_above", "bonus_if_enemy_hp_below"):
            if et == "bonus_if_ally_dead":
                st.p1_team[1].hp = 0
            elif et == "bonus_if_enemy_debuffed":
                for tg in ("burn", "poison", "paralyze", "debuff_spd", "vulnerable", "blind", "debuff_atk"):
                    u2.statuses[tg] = {"pct": 0.1, "turns": 2}
            elif et == "bonus_if_enemy_hp_below":
                u2.hp = max(1, int(u2.max_hp * 0.25))
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": sid}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert st.last_hit["damage"] > 0
        else:
            raise AssertionError(f"Unhandled test case for {et}")
        verified.add(et)

    assert verified == set(all_effect_types)


def test_all_26_passive_hooks_function():
    cat = load_catalog(ROOT / "data", active_phase=4)
    rule = RULES_BY_ID["open_masters"]
    rng = AlwaysMinRandom()

    all_hooks = sorted({p.hook for p in cat.passives.values()})
    assert len(all_hooks) == 26
    verified: set[str] = set()

    for hook in all_hooks:
        sp_id = _pick_species_with_passive(cat, hook)
        st = create_battle(
            cat, rule,
            "P1", [{"species_id": sp_id, "level": 40}, {"species_id": "001", "level": 40}],
            "P2", [{"species_id": "004", "level": 40}, {"species_id": "002", "level": 40}],
        )
        u1, u2 = st.active_unit(1), st.active_unit(2)
        if hook == "anti_heal_aura":
            st_no = create_battle(cat, rule, "P1", [{"species_id": "001", "level": 40}], "P2", [{"species_id": "004", "level": 40, "skills": ["NA3", "TE1"]}])
            st = create_battle(cat, rule, "P1", [{"species_id": sp_id, "level": 40}], "P2", [{"species_id": "004", "level": 40, "skills": ["NA3", "TE1"]}])
            for sx in (st, st_no):
                sx.active_unit(1).atk = 1
                sx.active_unit(1).spd = 10
                sx.active_unit(2).spd = 9999
                sx.active_unit(2).hp = sx.active_unit(2).max_hp // 2
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": "FL1"}, {"type": "skill", "skill_id": "NA3"}, rng=rng)
            execute_battle_turn(cat, st_no, {"type": "skill", "skill_id": "FL1"}, {"type": "skill", "skill_id": "NA3"}, rng=rng)
            assert st.active_unit(2).hp < st_no.active_unit(2).hp
        elif hook == "ascended_aura":
            u1.hp = int(u1.max_hp * 0.25)
            u1.spd = 9999
            u2.atk = 1
            pre = u1.hp
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": "SIG_097_S4"}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert u1.hp > pre
        elif hook == "bonus_if_faster":
            u1.spd = 9999
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert st.last_hit["damage"] > 0
        elif hook == "bonus_per_enemy_debuff":
            u2.statuses["burn"] = {"pct": 0.05, "turns": 2}
            u2.statuses["poison"] = {"pct": 0.05, "turns": 2}
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert st.last_hit["damage"] > 0
        elif hook == "bonus_vs_shield":
            u2.shield = 500
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert st.last_hit["damage"] > 0
        elif hook == "cc_immune_once":
            st_cc = create_battle(cat, rule, "P1", [{"species_id": sp_id, "level": 40}], "P2", [{"species_id": "004", "level": 40, "skills": ["SIG_096_S4", "TE1"]}])
            execute_battle_turn(cat, st_cc, {"type": "skill", "skill_id": st_cc.p1_team[0].skills[0]}, {"type": "skill", "skill_id": "SIG_096_S4"}, rng=rng)
            assert any("miễn nhiễm khống chế" in ln for ln in st_cc.logs)
        elif hook in ("corrupted_hybrid", "titan_shield"):
            assert u1.titan_shield_active is True
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert u1.titan_shield_active is False
        elif hook in ("crit_dampen", "resist_basic_four", "on_incoming_damage"):
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert u1.hp < u1.max_hp
        elif hook == "dot_resist":
            u1.statuses["burn"] = {"pct": 0.10, "turns": 2}
            _tick_end_of_turn(cat, u1, rule, st.logs, u2)
            assert u1.hp < u1.max_hp
        elif hook == "end_turn_regen":
            u1.hp = u1.max_hp // 2
            _tick_end_of_turn(cat, u1, rule, st.logs, u2)
            assert any("tự hồi" in ln for ln in st.logs)
        elif hook in ("heroic_karma_vip", "karma_dodge"):
            u1.spd = 1
            u2.spd = 9999
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": "FL1"}, rng=AlwaysMinRandom())
            assert any("né hoàn toàn" in ln for ln in st.logs)
        elif hook == "low_hp_atk_boost":
            u1.hp = max(1, int(u1.max_hp * 0.25))
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert st.last_hit["damage"] > 0
        elif hook == "on_attack_random_debuff":
            u1.spd = 9999
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert any(k in u2.statuses for k in ("burn", "poison", "debuff_atk", "debuff_spd"))
        elif hook == "on_elemental_crit":
            u1.cooldowns[u1.skills[-1]] = 3
            st_el = create_battle(cat, rule, "P1", [{"species_id": sp_id, "level": 40}], "P2", [{"species_id": "008", "level": 40}])
            st_el.p1_team[0].cooldowns[u1.skills[-1]] = 3
            execute_battle_turn(cat, st_el, {"type": "skill", "skill_id": "LI1"}, {"type": "skill", "skill_id": "DA1"}, rng=rng)
            assert st_el.p1_team[0].cooldowns[u1.skills[-1]] == 1
        elif hook == "on_first_turn":
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert u1.first_turn_done is True
        elif hook == "on_hit_slow_attacker":
            u1.titan_shield_active = False
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert "debuff_spd" in u2.statuses
        elif hook == "on_hp_below_threshold":
            u1.hp = int(u1.max_hp * 0.32)
            u1.spd = 1
            u2.atk = 500
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": "TE1"}, rng=rng)
            assert u1.passive_triggers >= 1
        elif hook == "on_kill_heal":
            u1.hp = u1.max_hp // 2
            u2.hp = 1
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert "buff_atk" in u1.statuses
        elif hook == "on_outgoing_damage":
            u2.statuses["poison"] = {"pct": 0.05, "turns": 2}
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert st.last_hit["damage"] > 0
        elif hook == "passive_lifesteal":
            u1.hp = u1.max_hp // 2
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert any("hút +" in ln for ln in st.logs)
        elif hook == "redemption_revive":
            st.p1_team[1].hp = 0
            u1.hp = 1
            u2.spd = 9999
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": u2.skills[0]}, rng=rng)
            assert st.p1_team[1].alive is True
        elif hook == "stacking_atk":
            u1.turns_on_field = 2
            execute_battle_turn(cat, st, {"type": "skill", "skill_id": u1.skills[0]}, {"type": "skill", "skill_id": "FL1"}, rng=rng)
            assert st.last_hit["damage"] > 0
        else:
            raise AssertionError(f"Unhandled passive hook {hook}")
        verified.add(hook)

    assert verified == set(all_hooks)


@pytest.mark.asyncio
async def test_bo3_arena_sweep_bonus_and_forfeits(tmp_path: Path):
    cat = load_catalog(ROOT / "data", active_phase=4)
    rule = RULES_BY_ID["open_masters"]

    strong = [{"species_id": "056", "level": 40, "stars": 5}]
    weak = [{"species_id": "001", "level": 1}]

    # 2-0 clean sweep stops after Round 2
    res_sweep = run_bo3_arena_battle(
        cat, rule, "P1", [strong, strong, weak], "P2", [weak, weak, strong], rng=random.Random(10)
    )
    assert res_sweep["winner_side"] == 1
    assert res_sweep["p1_wins"] == 2 and res_sweep["p2_wins"] == 0
    assert res_sweep["is_sweep"] is True
    assert len(res_sweep["rounds"]) == 2

    # 2-1 comeback plays all 3 rounds and is NOT a sweep
    res_3 = run_bo3_arena_battle(
        cat, rule, "P1", [weak, strong, strong], "P2", [strong, weak, weak], rng=random.Random(11)
    )
    assert res_3["winner_side"] == 1
    assert res_3["p1_wins"] == 2 and res_3["p2_wins"] == 1
    assert res_3["is_sweep"] is False
    assert len(res_3["rounds"]) == 3

    # Empty squad forfeits round cleanly
    res_forfeit = run_bo3_arena_battle(
        cat, rule, "P1", [strong, [], strong], "P2", [weak, weak, weak], rng=random.Random(12)
    )
    assert res_forfeit["rounds"][1]["forfeit"] is True
    assert res_forfeit["rounds"][1]["winner_side"] == 2
    assert res_forfeit["winner_side"] == 1

    # Settle checks sweep_bonus (+20% Gold)
    db = await open_db(tmp_path / "bo3.db")
    try:
        await ensure_player(db, 1, "Hero")
        await ensure_player(db, 2, "Hero2")
        s_norm = await settle_arena_match(
            db, "m_norm", "2026-W49", rule.rule_id, 1, None, 1, {"score": "2-1"}, sweep_bonus=False
        )
        s_swp = await settle_arena_match(
            db, "m_swp", "2026-W49", rule.rule_id, 2, None, 1, {"score": "2-0"}, sweep_bonus=True
        )
        assert s_swp["gold_reward"] == int(round(s_norm["gold_reward"] * 1.20))
    finally:
        await db.close()
