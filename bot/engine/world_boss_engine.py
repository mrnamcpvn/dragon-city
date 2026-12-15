from __future__ import annotations

import datetime
import random
import time
from typing import Any

import aiosqlite

from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import (
    BattleState,
    build_combat_unit,
    choose_ai_action,
    create_battle,
    execute_battle_turn,
)
from bot.engine.catalog import GameCatalog, calc_stats
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.elo_war_engine import get_guild_elo_dominance_bonus
from bot.engine.equipment_engine import (
    EQUIP_SLOT_ORDER,
    get_dragons_equipment_map,
    grant_equipment_in_tx,
    grant_equipment_materials_in_tx,
)
from bot.engine.guild_tech_engine import get_player_guild_bonuses
from bot.engine.empower_engine import grant_orbs_in_tx
from bot.engine.endgame_engine import (
    calc_dragon_shrine_bonus,
    get_players_shrines_map,
    get_prosperity_combat_gold_mult,
)
from bot.engine.joker_engine import grant_joker_orbs_in_tx
from bot.engine.perk_rank_engine import (
    apply_rank_and_perk_stats,
    extract_crit_chance_pct,
    get_dragons_rank_perk_map,
)
from bot.engine.vip_engine import apply_vip_reward, get_player_vip_level, get_vip_spec

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

WORLD_BOSS_DAILY_ATTEMPTS = 3         # 3 lượt đánh Boss mỗi ngày / người
WORLD_BOSS_EXTRA_ATTEMPT_GEMS = 40    # 40 Gems để mua thêm 1 lượt đánh Boss Thế Giới
WORLD_BOSS_MAX_EXTRA_ATTEMPTS = 2     # Tối đa mua thêm 2 lượt/ngày
WORLD_BOSS_COOLDOWN_SEC = 45          # 45s giãn cách chống double-click
WORLD_BOSS_MIN_HP = 140_000           # Sàn HP cho server giai đoạn đầu
WORLD_BOSS_MAX_HP_CAP = 25_000_000    # Trần HP cho server endgame Lv.50 Rank 55 + Tempering
WORLD_BOSS_MAX_HP = 220_000           # Giá trị mặc định khi chưa có dữ liệu người chơi
WORLD_BOSS_COMBAT_TURNS = 8           # Mỗi lượt đánh tối đa 8 hiệp 3v1
WORLD_BOSS_LEVEL = 20                 # Cấp mặc định
WORLD_BOSS_BREAK_MAX = 4              # Thanh Giáp Phá (Break Gauge): 4 điểm
WORLD_BOSS_STAGGER_MULT = 2.20        # Khi phá giáp Boss: nhận 2.2x sát thương!
WORLD_BOSS_ULTIMATE_TURNS = (4, 7)    # Boss tích nộ tung Tuyệt Chiêu ở hiệp 4 & 7

# Zero Last-Hit bonus (prevents KS / last-hit camping!), zero Gems/Shop-items!
LAST_HIT_BONUS_GEMS = 0
LAST_HIT_BONUS_ORBS = 0
LAST_HIT_BONUS_GOLD = 0
LAST_HIT_BONUS_GOLDEN_NETS = 0

# Base Co-op Clear Reward for EVERY participant who dealt damage once Bar #1 is broken
CLEAR_REWARD_GEMS = 0
CLEAR_REWARD_ORBS = 8
CLEAR_REWARD_FOOD = 6_000
CLEAR_REWARD_GOLD = 10_000

# Rank-based damage bonuses (rewards genuine DPS contribution instead of KS!)
RANK_BONUSES: dict[int, dict[str, int]] = {
    1: {"orbs": 8, "gold": 15_000, "food": 4_000},
    2: {"orbs": 5, "gold": 10_000, "food": 2_500},
    3: {"orbs": 3, "gold": 6_000, "food": 1_500},
}
TOP1_BONUS_GEMS = 0
TOP1_BONUS_ORBS = RANK_BONUSES[1]["orbs"]
TOP1_BONUS_GOLD = RANK_BONUSES[1]["gold"]
TOP1_BONUS_FOOD = RANK_BONUSES[1]["food"]
TOP1_BONUS_BREED_STONES = 0

# Server-wide Multi-Bar Milestones (unlocked when total bars_broken >= target)
SERVER_BAR_MILESTONES: tuple[dict[str, Any], ...] = (
    {"key": "srv_bar_1", "bars": 1, "label": "Phá 1 Thanh Máu", "gold": 15_000, "food": 8_000, "arena_coins": 10, "joker_rarity": "L", "joker_qty": 5},
    {"key": "srv_bar_3", "bars": 3, "label": "Phá 3 Thanh Máu", "gold": 30_000, "food": 15_000, "arena_coins": 18, "joker_rarity": "L", "joker_qty": 10},
    {"key": "srv_bar_5", "bars": 5, "label": "Phá 5 Thanh Máu", "gold": 50_000, "food": 25_000, "arena_coins": 28, "joker_rarity": "M", "joker_qty": 8},
    {"key": "srv_bar_8", "bars": 8, "label": "Phá 8 Thanh Máu", "gold": 80_000, "food": 40_000, "arena_coins": 40, "joker_rarity": "H", "joker_qty": 5},
)

# Personal daily DPS Milestones (scaled dynamically as % of bar_max_hp with safe floors)
PERSONAL_DPS_TIERS: tuple[dict[str, Any], ...] = (
    {"key": "dps_1", "pct": 0.03, "min_dmg": 4_000, "label": "Tiên Phong", "gold": 8_000, "food": 3_500, "arena_coins": 5, "boss_orbs": 2},
    {"key": "dps_2", "pct": 0.08, "min_dmg": 12_000, "label": "Xung Kích", "gold": 15_000, "food": 7_000, "arena_coins": 10, "boss_orbs": 3},
    {"key": "dps_3", "pct": 0.16, "min_dmg": 28_000, "label": "Phá Giáp", "gold": 25_000, "food": 12_000, "arena_coins": 15, "boss_orbs": 4},
    {"key": "dps_4", "pct": 0.28, "min_dmg": 55_000, "label": "Kẻ Săn Thần", "gold": 40_000, "food": 20_000, "arena_coins": 22, "boss_orbs": 6},
    {"key": "dps_5", "pct": 0.45, "min_dmg": 100_000, "label": "Huyền Thoại Diệt Boss", "gold": 65_000, "food": 32_000, "arena_coins": 32, "boss_orbs": 8},
)

# Daily rotating Boss pool (all Phase 1 Legendary/Mythic/Heroic species -> guaranteed in active catalog + AI art!)
BOSS_ROTATION: tuple[tuple[str, str], ...] = (
    ("056", "Thiên Đế Thời Không (Boss Thế Giới)"),
    ("054", "Hỏa Thần Hộ Vệ (Boss Thế Giới)"),
    ("055", "Bá Tước Huyết Long (Boss Thế Giới)"),
    ("049", "Phượng Hoàng Hỏa Đế (Boss Thế Giới)"),
    ("050", "Thủy Tổ Hải Thần (Boss Thế Giới)"),
    ("051", "Hắc Long Độc Vương (Boss Thế Giới)"),
    ("052", "Thiên Lôi Chiến Thần (Boss Thế Giới)"),
    ("053", "Tinh Vân Thánh Long (Boss Thế Giới)"),
)


def _vn_day_key(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts, tz=VN_TZ).strftime("%Y-%m-%d")


def _boss_stars_for_level(boss_level: int) -> int:
    if boss_level >= 42:
        return 4
    if boss_level >= 36:
        return 3
    if boss_level >= 30:
        return 2
    if boss_level >= 22:
        return 1
    return 0


def calc_bar_hp_for_index(base_bar_hp: int, bars_broken: int) -> int:
    """Each subsequent bar grows +15% tankier so endless raid scales cleanly."""
    base = max(WORLD_BOSS_MIN_HP, int(base_bar_hp))
    return max(WORLD_BOSS_MIN_HP, int(round(base * (1.0 + 0.15 * max(0, int(bars_broken))) / 1_000.0)) * 1_000)


def _build_personal_milestones(bar_max_hp: int, my_damage: int, claimed_keys: set[str]) -> list[dict[str, Any]]:
    base = max(WORLD_BOSS_MIN_HP, int(bar_max_hp))
    out: list[dict[str, Any]] = []
    for t in PERSONAL_DPS_TIERS:
        target = max(int(t["min_dmg"]), int(round(base * float(t["pct"]) / 1_000.0)) * 1_000)
        claimed = t["key"] in claimed_keys
        out.append(
            {
                "key": t["key"],
                "scope": "personal",
                "label": t["label"],
                "target": target,
                "current": int(my_damage),
                "unlocked": int(my_damage) >= target,
                "claimed": claimed,
                "can_claim": int(my_damage) >= target and not claimed,
                "gold": t["gold"],
                "food": t["food"],
                "arena_coins": t["arena_coins"],
                "boss_orbs": t["boss_orbs"],
            }
        )
    return out


def _build_server_milestones(bars_broken: int, my_damage: int, claimed_keys: set[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in SERVER_BAR_MILESTONES:
        claimed = m["key"] in claimed_keys
        unlocked = int(bars_broken) >= int(m["bars"]) and int(my_damage) > 0
        out.append(
            {
                "key": m["key"],
                "scope": "server",
                "label": m["label"],
                "target_bars": int(m["bars"]),
                "current_bars": int(bars_broken),
                "unlocked": unlocked,
                "claimed": claimed,
                "can_claim": unlocked and not claimed,
                "gold": m["gold"],
                "food": m["food"],
                "arena_coins": m["arena_coins"],
                "joker_rarity": m["joker_rarity"],
                "joker_qty": m["joker_qty"],
            }
        )
    return out


async def compute_dynamic_boss_scaling(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
) -> tuple[int, int]:
    """
    Dynamically scale daily World Boss (boss_level, bar_max_hp) from the live server's FULL effective roster:
    - Includes Rank 55 (+135%), Bloodline Tempering (+100% ATK & Crit), Element Shrines (+35%), and Perks!
    - Keeps early-game servers (Lv.5-15) achievable (~140k-250k HP, Lv.16-20).
    - Scales all the way up to 25,000,000 HP per bar for endgame Lv.50 Rank 55 servers!
    """
    cur = await db.execute("SELECT dragon_uid, user_id, species_id, level, stars, shiny_awakened FROM player_dragons")
    rows = await cur.fetchall()
    if not rows:
        return WORLD_BOSS_LEVEL, WORLD_BOSS_MAX_HP

    rp_map = await get_dragons_rank_perk_map(db, [str(r["dragon_uid"]) for r in rows])
    equip_map = await get_dragons_equipment_map(db, [str(r["dragon_uid"]) for r in rows])
    shrines_by_user = await get_players_shrines_map(db, [int(r["user_id"]) for r in rows])

    by_user: dict[int, list[tuple[float, int]]] = {}
    for r in rows:
        sp = catalog.dragons.get(str(r["species_id"]))
        if sp is None:
            continue
        duid = str(r["dragon_uid"])
        uid = int(r["user_id"])
        lv = int(r["level"])
        st = int(r["stars"])
        rp = rp_map.get(duid, {"kills": 0, "unlocked_tier": 1, "perks": [], "tempering": {}})
        eq_bon = equip_map.get(duid, {}).get("bonuses", {})
        shrine_bonus = calc_dragon_shrine_bonus(sp.elements, shrines_by_user.get(uid))
        eff_stats = apply_rank_and_perk_stats(
            calc_stats(sp, level=lv, stars=st),
            kills=rp["kills"],
            perks=rp["perks"],
            unlocked_tier=rp.get("unlocked_tier", 1),
            tempering=rp.get("tempering"),
            shrine_bonus_pct=shrine_bonus,
            shiny_awakened=bool(r["shiny_awakened"] or 0),
            equip_bonuses=eq_bon,
        )
        crit_pct = extract_crit_chance_pct(rp.get("tempering")) + float(eq_bon.get("crit_pct", 0.0) or 0.0)
        eff_atk = float(eff_stats["atk"]) * (1.0 + crit_pct * 0.50)
        by_user.setdefault(uid, []).append((eff_atk, lv))

    if not by_user:
        return WORLD_BOSS_LEVEL, WORLD_BOSS_MAX_HP

    player_est_1hit: list[float] = []
    top_player_lvs: list[float] = []
    for dragons in by_user.values():
        dragons.sort(key=lambda x: x[0], reverse=True)
        top3 = dragons[:3]
        avg_atk = sum(a for a, _ in top3) / len(top3)
        avg_lv = sum(lv for _, lv in top3) / len(top3)
        # Estimate ~1 raid attempt damage (~8 turns + Break Gauge + Team Synergy)
        player_est_1hit.append(avg_atk * 18.0)
        top_player_lvs.append(avg_lv)

    top_player_lvs.sort(reverse=True)
    lead_lvs = top_player_lvs[: min(5, len(top_player_lvs))]
    avg_lead_lv = sum(lead_lvs) / len(lead_lvs)
    boss_level = max(16, min(50, int(round(avg_lead_lv + 4))))

    player_est_1hit.sort(reverse=True)
    roster_hp = sum(player_est_1hit[:13]) * 2.4
    anti_solo_floor = player_est_1hit[0] * 12.0  # 3 hits by #1 player <= ~25% of 1 Bar!
    raw_hp = max(roster_hp, anti_solo_floor)
    scaled_hp = int(round(raw_hp / 10_000.0)) * 10_000
    scaled_hp = max(WORLD_BOSS_MIN_HP, min(WORLD_BOSS_MAX_HP_CAP, scaled_hp))
    return boss_level, scaled_hp


async def ensure_daily_world_boss(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    now: int | None = None,
) -> dict[str, Any]:
    """Ensure today's Multi-Bar Endless World Boss exists in SQLite."""
    ts = int(now if now is not None else time.time())
    day = _vn_day_key(ts)

    cur = await db.execute("SELECT * FROM world_bosses WHERE day_key = ?", (day,))
    row = await cur.fetchone()
    if row is not None:
        d = dict(row)
        if not int(d.get("bar_max_hp") or 0):
            d["bar_max_hp"] = int(d["max_hp"])
        return d

    day_ord = datetime.datetime.fromtimestamp(ts, tz=VN_TZ).toordinal()
    sid, title = BOSS_ROTATION[day_ord % len(BOSS_ROTATION)]
    if sid not in catalog.dragons:
        sid, title = "049", "Phượng Hoàng Hỏa Đế (Boss Thế Giới)"

    boss_level, boss_max_hp = await compute_dynamic_boss_scaling(db, catalog)

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur2 = await db.execute("SELECT * FROM world_bosses WHERE day_key = ?", (day,))
        existing = await cur2.fetchone()
        if existing is not None:
            await db.execute("COMMIT")
            d = dict(existing)
            if not int(d.get("bar_max_hp") or 0):
                d["bar_max_hp"] = int(d["max_hp"])
            return d
        await db.execute(
            """
            INSERT INTO world_bosses (day_key, species_id, boss_name, max_hp, current_hp, boss_level, status, spawned_at, bars_broken, bar_max_hp, total_damage_dealt)
            VALUES (?, ?, ?, ?, ?, ?, 'ACTIVE', ?, 0, ?, 0)
            """,
            (day, sid, title, boss_max_hp, boss_max_hp, boss_level, ts, boss_max_hp),
        )
        cur3 = await db.execute("SELECT * FROM world_bosses WHERE day_key = ?", (day,))
        created = dict(await cur3.fetchone())
        await db.execute("COMMIT")
        return created
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_world_boss_snapshot(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Read today's Multi-Bar World Boss status, milestones, damage leaderboard, and attempts/claim status."""
    ts = int(now if now is not None else time.time())
    boss = await ensure_daily_world_boss(db, catalog, now=ts)
    boss_id = int(boss["boss_id"])
    sp = catalog.dragons[str(boss["species_id"])]
    primary_el = catalog.elements[sp.primary_element]

    lb_cur = await db.execute(
        """
        SELECT a.user_id, p.username, a.total_damage, a.attacks_used, a.last_hit_at, a.claimed_clear
        FROM world_boss_attacks a
        JOIN players p ON p.user_id = a.user_id
        WHERE a.boss_id = ?
        ORDER BY a.total_damage DESC, a.last_hit_at ASC
        LIMIT 15
        """,
        (boss_id,),
    )
    lb = [dict(r) for r in await lb_cur.fetchall()]
    me = next((r for r in lb if int(r["user_id"]) == user_id), None)
    if me is None:
        m_cur = await db.execute(
            "SELECT total_damage, attacks_used, extra_attempts_bought, last_hit_at, claimed_clear FROM world_boss_attacks WHERE boss_id = ? AND user_id = ?",
            (boss_id, user_id),
        )
        mrow = await m_cur.fetchone()
        me = dict(mrow) if mrow is not None else {"total_damage": 0, "attacks_used": 0, "extra_attempts_bought": 0, "last_hit_at": 0, "claimed_clear": 0}
    else:
        ex_cur = await db.execute(
            "SELECT extra_attempts_bought FROM world_boss_attacks WHERE boss_id = ? AND user_id = ?",
            (boss_id, user_id),
        )
        ex_row = await ex_cur.fetchone()
        me["extra_attempts_bought"] = int(ex_row["extra_attempts_bought"] or 0) if ex_row is not None else 0

    killer_name = None
    if boss["killer_id"] is not None:
        k_cur = await db.execute("SELECT username FROM players WHERE user_id = ?", (int(boss["killer_id"]),))
        krow = await k_cur.fetchone()
        killer_name = krow["username"] if krow else f"Player {boss['killer_id']}"

    cl_cur = await db.execute(
        "SELECT milestone_key FROM world_boss_milestone_claims WHERE boss_id = ? AND user_id = ?",
        (boss_id, user_id),
    )
    claimed_ms = {str(r["milestone_key"]) for r in await cl_cur.fetchall()}

    vip_lv = await get_player_vip_level(db, user_id)
    extra_bought = int(me.get("extra_attempts_bought") or 0)
    max_attempts = WORLD_BOSS_DAILY_ATTEMPTS + get_vip_spec(vip_lv).extra_boss_attempts + extra_bought
    attacks_used = int(me["attacks_used"])
    last_hit = int(me["last_hit_at"])
    cd_left = max(0, WORLD_BOSS_COOLDOWN_SEC - (ts - last_hit)) if last_hit > 0 else 0
    bars_broken = int(boss.get("bars_broken") or 0)
    bar_max_hp = int(boss.get("bar_max_hp") or boss["max_hp"])
    total_damage_dealt = int(boss.get("total_damage_dealt") or 0)
    my_damage = int(me["total_damage"])

    can_claim = (
        (boss["status"] == "DEFEATED" or bars_broken >= 1)
        and my_damage > 0
        and not bool(me["claimed_clear"])
    )
    guild_dom = await get_guild_elo_dominance_bonus(db, user_id)
    guild_bon = await get_player_guild_bonuses(db, user_id)
    total_boss_mult = float(guild_dom.get("boss_dmg_mult", 1.0)) + float(guild_bon.get("boss_dmg_pct", 0.0) or 0.0)

    return {
        "boss": boss,
        "species": sp,
        "weak_elements": [catalog.elements[e] for e in primary_el.weak_against],
        "hp_pct": max(0, min(100, int(round(int(boss["current_hp"]) / max(1, int(boss["max_hp"])) * 100)))),
        "current_bar": bars_broken + 1,
        "bars_broken": bars_broken,
        "bar_max_hp": bar_max_hp,
        "total_damage_dealt": total_damage_dealt,
        "killer_name": killer_name,
        "leaderboard": lb,
        "my_damage": my_damage,
        "attacks_used": attacks_used,
        "attacks_max": max_attempts,
        "attacks_left": max(0, max_attempts - attacks_used),
        "extra_attempts_bought": extra_bought,
        "extra_attempts_max": WORLD_BOSS_MAX_EXTRA_ATTEMPTS,
        "extra_attempt_gems": WORLD_BOSS_EXTRA_ATTEMPT_GEMS,
        "can_buy_attempt": boss["status"] == "ACTIVE" and extra_bought < WORLD_BOSS_MAX_EXTRA_ATTEMPTS,
        "cooldown_left_sec": cd_left,
        "can_claim_clear": can_claim,
        "claimed_clear": bool(me["claimed_clear"]),
        "guild_boss_bonus_pct": int(round((total_boss_mult - 1.0) * 100)),
        "personal_milestones": _build_personal_milestones(bar_max_hp, my_damage, claimed_ms),
        "server_milestones": _build_server_milestones(bars_broken, my_damage, claimed_ms),
    }


def create_boss_raid_context(
    catalog: GameCatalog,
    player_name: str,
    player_team: list[dict[str, Any]],
    boss_row: dict[str, Any],
    boss_dmg_mult: float = 1.0,
    match_id: str | None = None,
) -> dict[str, Any]:
    """
    Create a live 8-turn World Boss battle context with:
    - Full Team Synergy bonuses on the player's raid squad
    - Break Gauge (4/4): Counter-element hits (-2), normal/crit hits (-1) -> BREAK! (Boss stunned + 2.2x damage for 2 turns!)
    - Ultimate Telegraph on Turns 4 & 7 (1.65x Boss ATK unless Staggered!)
    - Infinite virtual HP buffer during the 8-turn duel so excess damage cleanly breaks multiple bars!
    """
    rule = RULES_BY_ID["open_masters"]
    boss_lv = int(boss_row["boss_level"])
    bars_broken = int(boss_row.get("bars_broken") or 0)
    boss_rec = {
        "species_id": str(boss_row["species_id"]),
        "level": boss_lv,
        "stars": _boss_stars_for_level(boss_lv),
    }
    state = create_battle(
        catalog,
        rule,
        player_name,
        player_team[:3],
        str(boss_row["boss_name"]),
        [boss_rec],
        match_id=match_id or f"wb_{boss_row['boss_id']}_{random.randint(1000, 9999)}",
    )
    boss_unit = state.p2_team[0]
    # Give Boss a giant virtual HP pool inside the 8-turn session so multi-bar overflow is measured cleanly
    virtual_hp = max(50_000_000, int(boss_row["max_hp"]) * 10)
    boss_unit.max_hp = virtual_hp
    boss_unit.hp = virtual_hp
    boss_unit.atk = max(120, int(round(boss_unit.atk * (0.74 + 0.06 * min(10, bars_broken)))))
    base_boss_atk = boss_unit.atk

    # Boss must NEVER heal, stack %max_hp shields, rewind HP, recoil %max_hp, or perma-CC lock players!
    boss_unit.passive_id = None
    boss_unit.titan_shield_active = False
    boss_unit.statuses["anti_heal"] = {"pct": 1.0, "turns": 99}
    banned_boss_effects = {"heal_self", "heal_team", "shield_self", "lifesteal", "recoil_self_hp", "stun", "freeze", "stasis"}
    clean_skills = [
        sk_id
        for sk_id in boss_unit.skills
        if not any(eff.get("type") in banned_boss_effects for eff in catalog.skills[sk_id].effects)
    ]
    boss_unit.skills = clean_skills or [boss_unit.skills[0]]
    state.logs = [
        f"🐉 **BOSS THẾ GIỚI (Thanh #{bars_broken + 1})**: {player_name} xung trận đối đầu **{boss_row['boss_name']}**!"
    ] + state.logs[1:]

    return {
        "state": state,
        "base_boss_atk": base_boss_atk,
        "virtual_hp_start": virtual_hp,
        "break_max": WORLD_BOSS_BREAK_MAX,
        "break_gauge": WORLD_BOSS_BREAK_MAX,
        "stagger_turns": 0,
        "breaks_triggered": 0,
        "turns_played": 0,
        "max_turns": WORLD_BOSS_COMBAT_TURNS,
        "boss_dmg_mult": max(1.0, float(boss_dmg_mult)),
        "total_damage_dealt": 0,
        "finished": False,
    }


def step_boss_raid_turn(
    catalog: GameCatalog,
    ctx: dict[str, Any],
    p1_action: dict[str, Any],
    rng: random.Random,
) -> dict[str, Any]:
    """Execute 1 tactical World Boss turn with Break Gauge, Stagger x2.2, and Turn 4/7 Ultimate."""
    state: BattleState = ctx["state"]
    boss_unit = state.p2_team[0]
    if ctx["finished"] or state.winner_side is not None or ctx["turns_played"] >= ctx["max_turns"]:
        ctx["finished"] = True
        return {"turn_damage": 0, "break_triggered": False, "ultimate_fired": False}

    turn_no = ctx["turns_played"] + 1
    was_staggered = ctx["stagger_turns"] > 0
    is_ultimate_turn = (turn_no in WORLD_BOSS_ULTIMATE_TURNS) and (not was_staggered)

    # Apply Stagger or Ultimate state before turn resolution
    if was_staggered:
        boss_unit.statuses["stun"] = {"pct": 0.0, "turns": 1}
        boss_unit.statuses["vulnerable"] = {"pct": WORLD_BOSS_STAGGER_MULT - 1.0, "turns": 1}
        boss_unit.atk = ctx["base_boss_atk"]
    elif is_ultimate_turn:
        boss_unit.atk = int(round(ctx["base_boss_atk"] * 1.65))
        state.logs.append(f"🌋 **THẦN UY HỦY DIỆT (Hiệp {turn_no})**: Boss tích tụ 165% sát thương!")
    else:
        boss_unit.atk = ctx["base_boss_atk"]

    hp_before = boss_unit.hp
    execute_battle_turn(
        catalog,
        state,
        p1_action,
        choose_ai_action(catalog, state, 2),
        rng=rng,
    )
    boss_unit.shield = 0
    if boss_unit.hp > hp_before:
        boss_unit.hp = hp_before

    raw_turn_dmg = max(0, hp_before - boss_unit.hp)
    # Apply Guild ELO Dominance Boss Buff (+10% damage) cleanly
    boosted_turn_dmg = int(round(raw_turn_dmg * ctx["boss_dmg_mult"]))
    if boosted_turn_dmg > raw_turn_dmg:
        boss_unit.hp = max(1, hp_before - boosted_turn_dmg)
    ctx["total_damage_dealt"] += boosted_turn_dmg
    ctx["turns_played"] = turn_no

    # Evaluate Break Gauge hits from this turn's events
    break_triggered = False
    if not was_staggered:
        gauge_drop = 0
        for ev in state.turn_events:
            if ev.get("kind") == "attack" and ev.get("atk_side") == 1 and int(ev.get("damage", 0)) > 0:
                if float(ev.get("elem_mult", 1.0)) >= 2.0:
                    gauge_drop += 2
                else:
                    gauge_drop += 1
                if ev.get("bloodline_crit"):
                    gauge_drop += 1
        if gauge_drop > 0:
            ctx["break_gauge"] = max(0, ctx["break_gauge"] - gauge_drop)
            if ctx["break_gauge"] == 0:
                break_triggered = True
                ctx["breaks_triggered"] += 1
                ctx["stagger_turns"] = 2
                boss_unit.statuses["stun"] = {"pct": 0.0, "turns": 1}
                boss_unit.statuses["vulnerable"] = {"pct": WORLD_BOSS_STAGGER_MULT - 1.0, "turns": 2}
                state.logs.append("💥 **PHÁ GIÁP THÀNH CÔNG (BREAK!)**: Boss bị Choáng & nhận x2.2 sát thương trong 2 hiệp!")
                state.turn_events.append(
                    {
                        "kind": "passive_trigger",
                        "side": 2,
                        "unit_idx": 0,
                        "unit_name": boss_unit.name_vi,
                        "passive_name": "💥 PHÁ GIÁP (BREAK x2.2)",
                        "effect": "boss_break",
                        "amount": 0,
                        "hp_after": int(boss_unit.hp),
                        "max_hp": int(boss_unit.max_hp),
                    }
                )
    else:
        ctx["stagger_turns"] = max(0, ctx["stagger_turns"] - 1)
        if ctx["stagger_turns"] == 0:
            ctx["break_gauge"] = ctx["break_max"]
            boss_unit.statuses.pop("vulnerable", None)
            state.logs.append("🛡️ Boss hồi phục Giáp Phá (4/4)!")

    # End after 8 turns or if all player dragons KO'd
    all_p1_dead = not any(u.alive for u in state.p1_team)
    if all_p1_dead or ctx["turns_played"] >= ctx["max_turns"] or state.winner_side is not None:
        ctx["finished"] = True

    return {
        "turn_damage": boosted_turn_dmg,
        "break_triggered": break_triggered,
        "ultimate_fired": is_ultimate_turn,
    }


def _simulate_boss_raid_battle(
    catalog: GameCatalog,
    player_name: str,
    player_team: list[dict[str, Any]],
    boss_row: dict[str, Any],
    rng: random.Random,
    boss_dmg_mult: float = 1.0,
) -> tuple[BattleState, int]:
    """Run up to 8 real combat turns with Break Gauge & Team Synergies and return (BattleState, damage_dealt)."""
    ctx = create_boss_raid_context(catalog, player_name, player_team, boss_row, boss_dmg_mult=boss_dmg_mult)
    state: BattleState = ctx["state"]
    while not ctx["finished"]:
        step_boss_raid_turn(catalog, ctx, choose_ai_action(catalog, state, 1), rng=rng)

    damage_dealt = max(1, int(ctx["total_damage_dealt"]))
    # Normalize displayed boss HP on BattleState against the bar snapshot for legacy renderers/tests
    cur_hp = max(1, int(boss_row["current_hp"]))
    state.p2_team[0].max_hp = int(boss_row["max_hp"])
    state.p2_team[0].hp = max(0, cur_hp - min(cur_hp, damage_dealt))
    return state, damage_dealt


async def commit_world_boss_damage(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    raw_damage: int,
    state: BattleState | None = None,
    breaks_triggered: int = 0,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Atomically apply raid damage to today's Multi-Bar Endless World Boss:
    - Enforces daily attempt limit & 45s cooldown inside BEGIN IMMEDIATE.
    - Rolls excess damage cleanly across consecutive Boss HP bars (+15% HP per broken bar).
    - Never prematurely locks out late-joining teammates (Boss stays ACTIVE all day!).
    """
    ts = int(now if now is not None else time.time())
    boss_init = await ensure_daily_world_boss(db, catalog, now=ts)
    boss_id = int(boss_init["boss_id"])

    await db.execute("BEGIN IMMEDIATE")
    try:
        b_cur = await db.execute("SELECT * FROM world_bosses WHERE boss_id = ?", (boss_id,))
        boss = await b_cur.fetchone()
        if boss is None or boss["status"] != "ACTIVE":
            raise ValueError("🏆 Boss Thế Giới hôm nay đã kết thúc! Hãy nhận quà hoặc chờ 00:00 ngày mai.")

        a_cur = await db.execute(
            "SELECT total_damage, attacks_used, extra_attempts_bought, last_hit_at FROM world_boss_attacks WHERE boss_id = ? AND user_id = ?",
            (boss_id, user_id),
        )
        arow = await a_cur.fetchone()
        used = int(arow["attacks_used"]) if arow is not None else 0
        extra_bought = int(arow["extra_attempts_bought"] or 0) if arow is not None else 0
        last_hit = int(arow["last_hit_at"]) if arow is not None else 0

        vip_lv = await get_player_vip_level(db, user_id)
        max_attempts = WORLD_BOSS_DAILY_ATTEMPTS + get_vip_spec(vip_lv).extra_boss_attempts + extra_bought
        if used >= max_attempts:
            raise ValueError(f"⚔️ Bạn đã dùng hết **{max_attempts}/{max_attempts} lượt đánh Boss hôm nay**!")
        if last_hit > 0 and (ts - last_hit) < WORLD_BOSS_COOLDOWN_SEC:
            wait_s = WORLD_BOSS_COOLDOWN_SEC - (ts - last_hit)
            raise ValueError(f"⏳ Chờ **{wait_s} giây** nữa để hồi sức trước lượt đánh Boss kế tiếp!")

        actual_damage = max(1, int(raw_damage))
        hp_before = int(boss["current_hp"])
        cur_max_hp = int(boss["max_hp"])
        base_bar_hp = int(boss["bar_max_hp"] or cur_max_hp)
        bars_broken_before = int(boss["bars_broken"] or 0)
        total_dmg_before = int(boss["total_damage_dealt"] or 0)

        # Roll damage across Multi-Bar Endless HP pool!
        rem = actual_damage
        cur_hp = hp_before
        bars_broken = bars_broken_before
        new_max_hp = cur_max_hp
        bars_broken_this_hit = 0
        while rem >= cur_hp:
            rem -= cur_hp
            bars_broken += 1
            bars_broken_this_hit += 1
            new_max_hp = calc_bar_hp_for_index(base_bar_hp, bars_broken)
            cur_hp = new_max_hp
        hp_after = max(1, cur_hp - rem)
        first_bar_cleared = bars_broken_before == 0 and bars_broken >= 1
        killer_id = boss["killer_id"] if boss["killer_id"] is not None else (user_id if first_bar_cleared else None)
        defeated_at = boss["defeated_at"] if boss["defeated_at"] is not None else (ts if first_bar_cleared else None)

        await db.execute(
            """
            INSERT INTO world_boss_attacks (boss_id, user_id, total_damage, attacks_used, last_hit_at, claimed_clear)
            VALUES (?, ?, ?, 1, ?, 0)
            ON CONFLICT(boss_id, user_id) DO UPDATE SET
                total_damage = total_damage + excluded.total_damage,
                attacks_used = attacks_used + 1,
                last_hit_at = excluded.last_hit_at
            """,
            (boss_id, user_id, actual_damage, ts),
        )

        await db.execute(
            """
            UPDATE world_bosses
            SET current_hp = ?, max_hp = ?, bars_broken = ?, bar_max_hp = ?,
                total_damage_dealt = ?, killer_id = ?, defeated_at = ?
            WHERE boss_id = ?
            """,
            (hp_after, new_max_hp, bars_broken, base_bar_hp, total_dmg_before + actual_damage, killer_id, defeated_at, boss_id),
        )

        prosp_mult = await get_prosperity_combat_gold_mult(db, user_id, now=ts)
        hit_gold = int(round(apply_vip_reward(min(12_000, max(1_500, int(round(actual_damage * 0.14)))), vip_lv) * prosp_mult))
        hit_food = apply_vip_reward(min(4_500, max(400, int(round(actual_damage * 0.05)))), vip_lv)
        await mutate_currency_in_tx(db, user_id, "gold", hit_gold, reason=f"wb_hit:{boss_id}:#{used+1}", ts=ts)
        await mutate_currency_in_tx(db, user_id, "food", hit_food, reason=f"wb_hit:{boss_id}:#{used+1}", ts=ts)

        drop_stones = 3 + min(4, bars_broken_this_hit * 2)
        await grant_equipment_materials_in_tx(db, user_id, enhance_stones=drop_stones, now=ts)
        dropped_equip = None
        if bars_broken_this_hit > 0 or random.random() < 0.35:
            drop_rar = "BLUE" if (bars_broken_this_hit > 0 or random.random() < 0.25) else "GREEN"
            dropped_equip = await grant_equipment_in_tx(
                db, user_id, random.choice(EQUIP_SLOT_ORDER), drop_rar, now=ts
            )

        boss_sid = str(boss["species_id"])
        await db.execute("COMMIT")

        if state is not None:
            state.p2_team[0].max_hp = new_max_hp
            state.p2_team[0].hp = hp_after

        return {
            "boss_id": boss_id,
            "boss_name": str(boss["boss_name"]),
            "species_id": boss_sid,
            "species_name": catalog.dragons[boss_sid].name_vi,
            "damage_dealt": actual_damage,
            "hp_before": hp_before,
            "hp_after": hp_after,
            "max_hp": new_max_hp,
            "bars_broken_this_hit": bars_broken_this_hit,
            "bars_broken_total": bars_broken,
            "current_bar": bars_broken + 1,
            "breaks_triggered": breaks_triggered,
            "killed": bars_broken_this_hit > 0,
            "hit_gold": hit_gold,
            "hit_food": hit_food,
            "drop_enhance_stones": drop_stones,
            "dropped_equip": dropped_equip,
            "last_hit_gems": LAST_HIT_BONUS_GEMS,
            "last_hit_orbs": LAST_HIT_BONUS_ORBS,
            "last_hit_gold": LAST_HIT_BONUS_GOLD,
            "last_hit_golden_nets": LAST_HIT_BONUS_GOLDEN_NETS,
            "attacks_left": max(0, max_attempts - (used + 1)),
            "attacks_max": max_attempts,
            "battle_state": state,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def attack_world_boss(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    player_name: str,
    player_team: list[dict[str, Any]],
    now: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Auto-battle 8-turn World Boss attack with Break Gauge, Team Synergies & Guild ELO Dominance bonus."""
    if not player_team:
        raise ValueError("Bạn chưa có rồng nào trong đội hình để đánh Boss!")
    ts = int(now if now is not None else time.time())
    rand = rng or random.Random()
    boss_init = await ensure_daily_world_boss(db, catalog, now=ts)

    if boss_init["status"] != "ACTIVE":
        raise ValueError("🏆 Boss Thế Giới hôm nay đã bị tiêu diệt! Hãy bấm **🎁 Nhận Quà Hạ Boss** hoặc chờ 00:00 ngày mai.")

    guild_dom = await get_guild_elo_dominance_bonus(db, user_id)
    guild_bon = await get_player_guild_bonuses(db, user_id)
    boss_dmg_mult = float(guild_dom.get("boss_dmg_mult", 1.0)) + float(guild_bon.get("boss_dmg_pct", 0.0) or 0.0)

    ctx = create_boss_raid_context(catalog, player_name, player_team, boss_init, boss_dmg_mult=boss_dmg_mult)
    state: BattleState = ctx["state"]
    while not ctx["finished"]:
        step_boss_raid_turn(catalog, ctx, choose_ai_action(catalog, state, 1), rng=rand)

    raw_damage = max(1, int(ctx["total_damage_dealt"]))
    return await commit_world_boss_damage(
        db,
        catalog,
        user_id,
        raw_damage,
        state=state,
        breaks_triggered=int(ctx["breaks_triggered"]),
        now=ts,
    )


async def claim_world_boss_clear_reward(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Claim Co-op Clear Reward (+ Top 1-3 Damage bonus) once Bar #1 is broken (or status == 'DEFEATED')."""
    ts = int(now if now is not None else time.time())
    boss = await ensure_daily_world_boss(db, catalog, now=ts)
    boss_id = int(boss["boss_id"])
    bars_broken = int(boss.get("bars_broken") or 0)
    if boss["status"] != "DEFEATED" and bars_broken < 1:
        raise ValueError("⚔️ Thanh máu đầu tiên của Boss Thế Giới vẫn chưa bị hạ gục! Hãy kêu gọi anh em cùng đánh tiếp!")

    await db.execute("BEGIN IMMEDIATE")
    try:
        a_cur = await db.execute(
            "SELECT total_damage, claimed_clear FROM world_boss_attacks WHERE boss_id = ? AND user_id = ?",
            (boss_id, user_id),
        )
        arow = await a_cur.fetchone()
        if arow is None or int(arow["total_damage"]) <= 0:
            raise ValueError("Bạn chưa tham gia đánh Boss hôm nay nên chưa đủ điều kiện nhận quà hạ Boss.")
        if bool(arow["claimed_clear"]):
            raise ValueError("Bạn đã nhận quà hạ Boss Thế Giới hôm nay rồi!")

        top_cur = await db.execute(
            "SELECT user_id FROM world_boss_attacks WHERE boss_id = ? ORDER BY total_damage DESC, last_hit_at ASC LIMIT 3",
            (boss_id,),
        )
        top_uids = [int(r["user_id"]) for r in await top_cur.fetchall()]
        rank = (top_uids.index(user_id) + 1) if user_id in top_uids else 0
        is_mvp = (rank == 1)
        rank_bonus = RANK_BONUSES.get(rank, {"orbs": 0, "gold": 0, "food": 0})

        upd = await db.execute(
            "UPDATE world_boss_attacks SET claimed_clear = 1 WHERE boss_id = ? AND user_id = ? AND claimed_clear = 0",
            (boss_id, user_id),
        )
        if upd.rowcount != 1:
            raise ValueError("Quà hạ Boss đã được nhận trước đó.")

        vip_lv = await get_player_vip_level(db, user_id)
        prosp_mult = await get_prosperity_combat_gold_mult(db, user_id, now=ts)
        gems = CLEAR_REWARD_GEMS
        orbs = CLEAR_REWARD_ORBS + rank_bonus["orbs"]
        food = apply_vip_reward(CLEAR_REWARD_FOOD + rank_bonus["food"], vip_lv)
        gold = int(round(apply_vip_reward(CLEAR_REWARD_GOLD + rank_bonus["gold"], vip_lv) * prosp_mult))
        breed_stones = 0
        boss_sid = str(boss["species_id"])

        ref = f"wb_clear:{boss_id}:{user_id}"
        if gems > 0:
            await mutate_currency_in_tx(db, user_id, "gems", gems, reason=ref, ref_id=f"{ref}:gem", ts=ts)
        if gold > 0:
            await mutate_currency_in_tx(db, user_id, "gold", gold, reason=ref, ref_id=f"{ref}:gold", ts=ts)
        if food > 0:
            await mutate_currency_in_tx(db, user_id, "food", food, reason=ref, ref_id=f"{ref}:food", ts=ts)
        await grant_orbs_in_tx(db, user_id, boss_sid, orbs)
        await db.execute("COMMIT")

        return {
            "boss_id": boss_id,
            "boss_name": str(boss["boss_name"]),
            "species_id": boss_sid,
            "species_name": catalog.dragons[boss_sid].name_vi,
            "rank": rank,
            "is_mvp": is_mvp,
            "gems_reward": gems,
            "gold_reward": gold,
            "orbs_reward": orbs,
            "food_reward": food,
            "breed_stones_reward": breed_stones,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def claim_world_boss_milestone(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    milestone_key: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Idempotently claim a Personal DPS Milestone or Server Bar-Break Milestone."""
    ts = int(now if now is not None else time.time())
    key = str(milestone_key or "").strip()
    boss = await ensure_daily_world_boss(db, catalog, now=ts)
    boss_id = int(boss["boss_id"])
    boss_sid = str(boss["species_id"])

    await db.execute("BEGIN IMMEDIATE")
    try:
        b_cur = await db.execute("SELECT bars_broken, bar_max_hp, max_hp FROM world_bosses WHERE boss_id = ?", (boss_id,))
        brow = await b_cur.fetchone()
        bars_broken = int(brow["bars_broken"] or 0)
        bar_max_hp = int(brow["bar_max_hp"] or brow["max_hp"])

        a_cur = await db.execute("SELECT total_damage FROM world_boss_attacks WHERE boss_id = ? AND user_id = ?", (boss_id, user_id))
        arow = await a_cur.fetchone()
        my_damage = int(arow["total_damage"]) if arow else 0

        p_spec = next((t for t in PERSONAL_DPS_TIERS if t["key"] == key), None)
        s_spec = next((m for m in SERVER_BAR_MILESTONES if m["key"] == key), None)
        if p_spec is None and s_spec is None:
            raise ValueError("Mốc thưởng Boss không hợp lệ.")

        if p_spec is not None:
            target = max(int(p_spec["min_dmg"]), int(round(max(WORLD_BOSS_MIN_HP, bar_max_hp) * float(p_spec["pct"]) / 1_000.0)) * 1_000)
            if my_damage < target:
                raise ValueError(f"Cần đạt {target:,} sát thương cá nhân (hiện có {my_damage:,}).")
            gold = int(p_spec["gold"])
            food = int(p_spec["food"])
            arena_coins = int(p_spec["arena_coins"])
            boss_orbs = int(p_spec["boss_orbs"])
            joker_rarity = None
            joker_qty = 0
            label = p_spec["label"]
        else:
            assert s_spec is not None
            if my_damage <= 0:
                raise ValueError("Bạn cần đánh Boss ít nhất 1 lượt hôm nay để mở rương toàn server!")
            if bars_broken < int(s_spec["bars"]):
                raise ValueError(f"Toàn server mới phá {bars_broken}/{s_spec['bars']} thanh máu Boss!")
            gold = int(s_spec["gold"])
            food = int(s_spec["food"])
            arena_coins = int(s_spec["arena_coins"])
            boss_orbs = 0
            joker_rarity = str(s_spec["joker_rarity"])
            joker_qty = int(s_spec["joker_qty"])
            label = s_spec["label"]

        ins = await db.execute(
            "INSERT OR IGNORE INTO world_boss_milestone_claims (boss_id, user_id, milestone_key, claimed_at) VALUES (?, ?, ?, ?)",
            (boss_id, user_id, key, ts),
        )
        if ins.rowcount != 1:
            raise ValueError("Bạn đã nhận mốc thưởng Boss này rồi!")

        ref = f"wb_ms:{boss_id}:{user_id}:{key}"
        if gold > 0:
            await mutate_currency_in_tx(db, user_id, "gold", gold, reason=ref, ref_id=f"{ref}:g", ts=ts)
        if food > 0:
            await mutate_currency_in_tx(db, user_id, "food", food, reason=ref, ref_id=f"{ref}:f", ts=ts)
        if arena_coins > 0:
            await db.execute(
                "UPDATE players SET arena_coins = arena_coins + ?, updated_at = ? WHERE user_id = ?",
                (arena_coins, ts, user_id),
            )
        if boss_orbs > 0:
            await grant_orbs_in_tx(db, user_id, boss_sid, boss_orbs)
        if joker_rarity and joker_qty > 0:
            await grant_joker_orbs_in_tx(db, user_id, joker_rarity, joker_qty)

        await db.execute("COMMIT")
        return {
            "milestone_key": key,
            "label": label,
            "gold": gold,
            "food": food,
            "arena_coins": arena_coins,
            "boss_orbs": boss_orbs,
            "joker_rarity": joker_rarity,
            "joker_qty": joker_qty,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def buy_world_boss_attempt(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Spend 40 Gems to buy +1 World Boss attack attempt today (max 2 extra attempts/day)."""
    ts = int(now if now is not None else time.time())
    boss_init = await ensure_daily_world_boss(db, catalog, now=ts)
    boss_id = int(boss_init["boss_id"])

    await db.execute("BEGIN IMMEDIATE")
    try:
        b_cur = await db.execute("SELECT status FROM world_bosses WHERE boss_id = ?", (boss_id,))
        boss = await b_cur.fetchone()
        if boss is None or boss["status"] != "ACTIVE":
            raise ValueError("🏆 Boss Thế Giới hôm nay đã kết thúc, không thể mua thêm lượt!")

        a_cur = await db.execute(
            "SELECT attacks_used, extra_attempts_bought FROM world_boss_attacks WHERE boss_id = ? AND user_id = ?",
            (boss_id, user_id),
        )
        arow = await a_cur.fetchone()
        used = int(arow["attacks_used"]) if arow is not None else 0
        extra_bought = int(arow["extra_attempts_bought"] or 0) if arow is not None else 0
        if extra_bought >= WORLD_BOSS_MAX_EXTRA_ATTEMPTS:
            raise ValueError(
                f"⚔️ Bạn đã mua tối đa **{WORLD_BOSS_MAX_EXTRA_ATTEMPTS}/{WORLD_BOSS_MAX_EXTRA_ATTEMPTS} lượt Boss thêm** hôm nay!"
            )

        new_extra = extra_bought + 1
        new_gems = await mutate_currency_in_tx(
            db,
            user_id,
            "gems",
            -WORLD_BOSS_EXTRA_ATTEMPT_GEMS,
            reason=f"wb_buy_attempt:{boss_id}:#{new_extra}",
            ts=ts,
        )
        await db.execute(
            """
            INSERT INTO world_boss_attacks (boss_id, user_id, total_damage, attacks_used, extra_attempts_bought, last_hit_at, claimed_clear)
            VALUES (?, ?, 0, 0, 1, 0, 0)
            ON CONFLICT(boss_id, user_id) DO UPDATE SET
                extra_attempts_bought = extra_attempts_bought + 1
            """,
            (boss_id, user_id),
        )
        vip_lv = await get_player_vip_level(db, user_id)
        max_attempts = WORLD_BOSS_DAILY_ATTEMPTS + get_vip_spec(vip_lv).extra_boss_attempts + new_extra
        await db.execute("COMMIT")
        return {
            "boss_id": boss_id,
            "extra_bought": new_extra,
            "extra_max": WORLD_BOSS_MAX_EXTRA_ATTEMPTS,
            "attacks_used": used,
            "attacks_max": max_attempts,
            "attacks_left": max(0, max_attempts - used),
            "gems_spent": WORLD_BOSS_EXTRA_ATTEMPT_GEMS,
            "new_gems_balance": new_gems,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
