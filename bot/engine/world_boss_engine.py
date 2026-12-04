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
    execute_battle_turn,
)
from bot.engine.catalog import GameCatalog, calc_stats
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.empower_engine import grant_orbs_in_tx
from bot.engine.endgame_engine import get_prosperity_combat_gold_mult
from bot.engine.vip_engine import apply_vip_reward, get_player_vip_level, get_vip_spec

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

WORLD_BOSS_DAILY_ATTEMPTS = 3       # 3 lượt đánh Boss mỗi ngày / người
WORLD_BOSS_COOLDOWN_SEC = 45        # 45s giãn cách chống double-click
WORLD_BOSS_MIN_HP = 140_000         # Sàn HP cho server giai đoạn đầu
WORLD_BOSS_MAX_HP_CAP = 2_500_000   # Trần HP cho server endgame Lv.40 5★
WORLD_BOSS_MAX_HP = 220_000         # Giá trị mặc định khi chưa có dữ liệu người chơi
WORLD_BOSS_COMBAT_TURNS = 8         # Mỗi lượt đánh tối đa 8 hiệp 3v1
WORLD_BOSS_LEVEL = 20               # Cấp mặc định (sẽ tự động scale theo server khi spawn)

# Zero Last-Hit bonus (prevents KS / last-hit camping!), zero Gems/Shop-items!
LAST_HIT_BONUS_GEMS = 0
LAST_HIT_BONUS_ORBS = 0
LAST_HIT_BONUS_GOLD = 0
LAST_HIT_BONUS_GOLDEN_NETS = 0

# Base Co-op Clear Reward for EVERY participant who dealt damage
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
    if boss_level >= 36:
        return 3
    if boss_level >= 30:
        return 2
    if boss_level >= 22:
        return 1
    return 0


async def compute_dynamic_boss_scaling(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
) -> tuple[int, int]:
    """
    Dynamically scale daily World Boss (boss_level, max_hp) from the live server's dragon roster:
    - Keeps early-game servers (Lv.5-15) achievable (~140k-220k HP, Lv.16-22).
    - Scales smoothly as players reach Lv.30-40 3★-5★ (up to Lv.40, 2.5M HP) so 1 player can NEVER solo the Boss!
    """
    cur = await db.execute("SELECT user_id, species_id, level, stars FROM player_dragons")
    by_user: dict[int, list[tuple[int, int]]] = {}  # user_id -> list of (atk, level)
    for r in await cur.fetchall():
        sp = catalog.dragons.get(str(r["species_id"]))
        if sp is None:
            continue
        lv = int(r["level"])
        st = int(r["stars"])
        atk = calc_stats(sp, level=lv, stars=st)["atk"]
        by_user.setdefault(int(r["user_id"]), []).append((atk, lv))

    if not by_user:
        return WORLD_BOSS_LEVEL, WORLD_BOSS_MAX_HP

    player_est_1hit: list[float] = []
    top_player_lvs: list[float] = []
    for dragons in by_user.values():
        dragons.sort(key=lambda x: x[0], reverse=True)
        top3 = dragons[:3]
        avg_atk = sum(a for a, _ in top3) / len(top3)
        avg_lv = sum(lv for _, lv in top3) / len(top3)
        # Estimate ~1 raid attempt damage (~6-8 turns with counter skills) per player
        player_est_1hit.append(avg_atk * 14.0)
        top_player_lvs.append(avg_lv)

    top_player_lvs.sort(reverse=True)
    # Use top 5 players' average level so Boss stays challenging for top players without crushing newbies
    lead_lvs = top_player_lvs[: min(5, len(top_player_lvs))]
    avg_lead_lv = sum(lead_lvs) / len(lead_lvs)
    boss_level = max(16, min(40, int(round(avg_lead_lv + 6))))

    # Scale max_hp so:
    # 1) Server needs ~2.0 attempts from its active roster (~65% of total daily attempts) to slay the Boss
    # 2) Strongest single player doing 3 full attempts can at most deal ~25% of Boss HP (guarantees Co-op!)
    player_est_1hit.sort(reverse=True)
    roster_hp = sum(player_est_1hit[:13]) * 2.0
    anti_solo_floor = player_est_1hit[0] * 12.0  # 3 hits = ~25% max for #1 whale!
    raw_hp = max(roster_hp, anti_solo_floor)
    # Round nicely to nearest 10,000 HP and clamp to [WORLD_BOSS_MIN_HP, WORLD_BOSS_MAX_HP_CAP]
    scaled_hp = int(round(raw_hp / 10_000.0)) * 10_000
    scaled_hp = max(WORLD_BOSS_MIN_HP, min(WORLD_BOSS_MAX_HP_CAP, scaled_hp))
    return boss_level, scaled_hp


async def ensure_daily_world_boss(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    now: int | None = None,
) -> dict[str, Any]:
    """Ensure today's Co-op World Boss exists in SQLite (auto-spawns at 00:00 UTC+7 with dynamic server scaling)."""
    ts = int(now if now is not None else time.time())
    day = _vn_day_key(ts)

    cur = await db.execute("SELECT * FROM world_bosses WHERE day_key = ?", (day,))
    row = await cur.fetchone()
    if row is not None:
        return dict(row)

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
            return dict(existing)
        await db.execute(
            """
            INSERT INTO world_bosses (day_key, species_id, boss_name, max_hp, current_hp, boss_level, status, spawned_at)
            VALUES (?, ?, ?, ?, ?, ?, 'ACTIVE', ?)
            """,
            (day, sid, title, boss_max_hp, boss_max_hp, boss_level, ts),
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
    """Read today's World Boss status, damage leaderboard, and `user_id`'s attempts/claim status."""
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
            "SELECT total_damage, attacks_used, last_hit_at, claimed_clear FROM world_boss_attacks WHERE boss_id = ? AND user_id = ?",
            (boss_id, user_id),
        )
        mrow = await m_cur.fetchone()
        me = dict(mrow) if mrow is not None else {"total_damage": 0, "attacks_used": 0, "last_hit_at": 0, "claimed_clear": 0}

    killer_name = None
    if boss["killer_id"] is not None:
        k_cur = await db.execute("SELECT username FROM players WHERE user_id = ?", (int(boss["killer_id"]),))
        krow = await k_cur.fetchone()
        killer_name = krow["username"] if krow else f"Player {boss['killer_id']}"

    vip_lv = await get_player_vip_level(db, user_id)
    max_attempts = WORLD_BOSS_DAILY_ATTEMPTS + get_vip_spec(vip_lv).extra_boss_attempts
    attacks_used = int(me["attacks_used"])
    last_hit = int(me["last_hit_at"])
    cd_left = max(0, WORLD_BOSS_COOLDOWN_SEC - (ts - last_hit)) if last_hit > 0 else 0
    can_claim = (
        boss["status"] == "DEFEATED"
        and int(me["total_damage"]) > 0
        and not bool(me["claimed_clear"])
    )

    return {
        "boss": boss,
        "species": sp,
        "weak_elements": [catalog.elements[e] for e in primary_el.weak_against],
        "hp_pct": max(0, min(100, int(round(int(boss["current_hp"]) / max(1, int(boss["max_hp"])) * 100)))),
        "killer_name": killer_name,
        "leaderboard": lb,
        "my_damage": int(me["total_damage"]),
        "attacks_used": attacks_used,
        "attacks_max": max_attempts,
        "attacks_left": max(0, max_attempts - attacks_used),
        "cooldown_left_sec": cd_left,
        "can_claim_clear": can_claim,
        "claimed_clear": bool(me["claimed_clear"]),
    }


def _simulate_boss_raid_battle(
    catalog: GameCatalog,
    player_name: str,
    player_team: list[dict[str, Any]],
    boss_row: dict[str, Any],
    rng: random.Random,
) -> tuple[BattleState, int]:
    """Run up to 8 real combat turns against the Co-op World Boss and return (BattleState, damage_dealt)."""
    rule = RULES_BY_ID["open_masters"]
    p1_units = [build_combat_unit(catalog, rule, d) for d in player_team[:3]]
    boss_lv = int(boss_row["boss_level"])
    boss_unit = build_combat_unit(
        catalog,
        rule,
        {"species_id": str(boss_row["species_id"]), "level": boss_lv, "stars": _boss_stars_for_level(boss_lv)},
    )
    # Override Boss HP pool with shared World Boss HP (so damage is 100% genuine & capped at remaining HP!)
    cur_hp = max(1, int(boss_row["current_hp"]))
    boss_unit.max_hp = int(boss_row["max_hp"])
    boss_unit.hp = cur_hp
    # Keep boss ATK slightly tempered so all 13 teammates can land multiple exciting turns!
    boss_unit.atk = max(120, int(round(boss_unit.atk * 0.72)))

    # CRITICAL: World Boss (220k HP) must NEVER self-heal, stack %max_hp shields, rewind HP, or recoil %max_hp!
    boss_unit.passive_id = None
    boss_unit.titan_shield_active = False
    boss_unit.statuses["anti_heal"] = {"pct": 1.0, "turns": 99}
    banned_boss_effects = {"heal_self", "heal_team", "shield_self", "lifesteal", "recoil_self_hp"}
    clean_skills = [
        sk_id
        for sk_id in boss_unit.skills
        if not any(eff.get("type") in banned_boss_effects for eff in catalog.skills[sk_id].effects)
    ]
    boss_unit.skills = clean_skills or [boss_unit.skills[0]]

    state = BattleState(
        match_id=f"wb_{boss_row['boss_id']}_{rng.randint(1000, 9999)}",
        rule_id=rule.rule_id,
        p1_name=player_name,
        p2_name=str(boss_row["boss_name"]),
        p1_team=p1_units,
        p2_team=[boss_unit],
        logs=[f"🐉 **BOSS THẾ GIỚI**: {player_name} xung trận đối đầu **{boss_row['boss_name']}**!"],
    )

    for _ in range(WORLD_BOSS_COMBAT_TURNS):
        if state.winner_side is not None:
            break
        prev_hp = boss_unit.hp
        execute_battle_turn(
            catalog,
            state,
            choose_ai_action(catalog, state, 1),
            choose_ai_action(catalog, state, 2),
            rng=rng,
        )
        # Belt-and-suspenders: Boss HP can never increase & shield stays 0 in World Boss raids
        boss_unit.shield = 0
        if boss_unit.hp > prev_hp:
            boss_unit.hp = prev_hp

    damage_dealt = max(1, cur_hp - max(0, boss_unit.hp))
    return state, damage_dealt


async def attack_world_boss(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    player_name: str,
    player_team: list[dict[str, Any]],
    now: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """
    Execute 1 Co-op World Boss attempt using the player's 3v3 team:
    - Validates daily 3-attempt cap, 45s cooldown, and Boss ACTIVE status.
    - Runs 8 real combat turns against the shared Boss HP pool.
    - Atomically deducts shared Boss HP (`BEGIN IMMEDIATE`), grants per-hit Gold/Food,
      and awards Last-Hit Kill Bonus (+25 Gems, +25 Boss Orbs, +10k Gold) if this hit slays the Boss!
    """
    if not player_team:
        raise ValueError("Bạn chưa có rồng nào trong đội hình để đánh Boss!")
    ts = int(now if now is not None else time.time())
    rand = rng or random.Random()
    boss_init = await ensure_daily_world_boss(db, catalog, now=ts)
    boss_id = int(boss_init["boss_id"])

    # Pre-check limits before simulating combat
    if boss_init["status"] != "ACTIVE" or int(boss_init["current_hp"]) <= 0:
        raise ValueError("🏆 Boss Thế Giới hôm nay đã bị tiêu diệt! Hãy bấm **🎁 Nhận Quà Hạ Boss** hoặc chờ 00:00 ngày mai.")

    # Simulate combat outside lock, then apply damage atomically inside BEGIN IMMEDIATE!
    state, raw_damage = _simulate_boss_raid_battle(catalog, player_name, player_team, boss_init, rand)

    await db.execute("BEGIN IMMEDIATE")
    try:
        b_cur = await db.execute("SELECT * FROM world_bosses WHERE boss_id = ?", (boss_id,))
        boss = await b_cur.fetchone()
        if boss is None or boss["status"] != "ACTIVE" or int(boss["current_hp"]) <= 0:
            raise ValueError("🏆 Đồng đội vừa kết liễu Boss mất rồi! Bấm **🎁 Nhận Quà Hạ Boss** ngay!")

        a_cur = await db.execute(
            "SELECT total_damage, attacks_used, last_hit_at FROM world_boss_attacks WHERE boss_id = ? AND user_id = ?",
            (boss_id, user_id),
        )
        arow = await a_cur.fetchone()
        used = int(arow["attacks_used"]) if arow is not None else 0
        last_hit = int(arow["last_hit_at"]) if arow is not None else 0

        vip_lv = await get_player_vip_level(db, user_id)
        max_attempts = WORLD_BOSS_DAILY_ATTEMPTS + get_vip_spec(vip_lv).extra_boss_attempts
        if used >= max_attempts:
            raise ValueError(f"⚔️ Bạn đã dùng hết **{max_attempts}/{max_attempts} lượt đánh Boss hôm nay**!")
        if last_hit > 0 and (ts - last_hit) < WORLD_BOSS_COOLDOWN_SEC:
            wait_s = WORLD_BOSS_COOLDOWN_SEC - (ts - last_hit)
            raise ValueError(f"⏳ Chờ **{wait_s} giây** nữa để hồi sức trước lượt đánh Boss kế tiếp!")

        hp_before = int(boss["current_hp"])
        actual_damage = min(hp_before, max(1, raw_damage))
        hp_after = hp_before - actual_damage
        killed = hp_after == 0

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

        if killed:
            await db.execute(
                "UPDATE world_bosses SET current_hp = 0, status = 'DEFEATED', killer_id = ?, defeated_at = ? WHERE boss_id = ?",
                (user_id, ts, boss_id),
            )
        else:
            await db.execute(
                "UPDATE world_bosses SET current_hp = ? WHERE boss_id = ?",
                (hp_after, boss_id),
            )

        # Per-hit rewards proportional to damage dealt (+ VIP + Chúc Phúc Phú Quý +10% Gold bonus)
        prosp_mult = await get_prosperity_combat_gold_mult(db, user_id, now=ts)
        hit_gold = int(round(apply_vip_reward(min(6_000, max(1_500, int(round(actual_damage * 0.14)))), vip_lv) * prosp_mult))
        hit_food = apply_vip_reward(min(2_000, max(400, int(round(actual_damage * 0.05)))), vip_lv)
        await mutate_currency_in_tx(db, user_id, "gold", hit_gold, reason=f"wb_hit:{boss_id}:#{used+1}", ts=ts)
        await mutate_currency_in_tx(db, user_id, "food", hit_food, reason=f"wb_hit:{boss_id}:#{used+1}", ts=ts)

        # No Last-Hit bonus payout (prevents KS / last-hit camping; rewards go to Top 1-3 Damage + Co-op Clear!)
        last_hit_gems = 0
        last_hit_orbs = 0
        last_hit_gold = 0
        last_hit_golden_nets = 0
        boss_sid = str(boss["species_id"])

        await db.execute("COMMIT")
        # Sync battle state's boss HP to exact post-atomic HP for accurate render!
        state.p2_team[0].hp = hp_after
        if killed:
            state.winner_side = 1

        return {
            "boss_id": boss_id,
            "boss_name": str(boss["boss_name"]),
            "species_id": boss_sid,
            "species_name": catalog.dragons[boss_sid].name_vi,
            "damage_dealt": actual_damage,
            "hp_before": hp_before,
            "hp_after": hp_after,
            "max_hp": int(boss["max_hp"]),
            "killed": killed,
            "hit_gold": hit_gold,
            "hit_food": hit_food,
            "last_hit_gems": last_hit_gems,
            "last_hit_orbs": last_hit_orbs,
            "last_hit_gold": last_hit_gold,
            "last_hit_golden_nets": last_hit_golden_nets,
            "attacks_left": max(0, max_attempts - (used + 1)),
            "attacks_max": max_attempts,
            "battle_state": state,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def claim_world_boss_clear_reward(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Claim Co-op Clear Reward (+ Top 1 Damage MVP bonus) once today's World Boss is defeated."""
    ts = int(now if now is not None else time.time())
    boss = await ensure_daily_world_boss(db, catalog, now=ts)
    boss_id = int(boss["boss_id"])
    if boss["status"] != "DEFEATED":
        raise ValueError("⚔️ Boss Thế Giới vẫn chưa bị hạ gục! Hãy kêu gọi anh em cùng vào đánh tiếp!")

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
