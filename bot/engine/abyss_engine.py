from __future__ import annotations

import datetime
import random
import time
from typing import Any

import aiosqlite

from bot.engine.arena_rules import RULES_BY_ID, get_current_week_info
from bot.engine.battle_engine import BattleState, create_battle, run_auto_battle
from bot.engine.catalog import GameCatalog, RARITY_META, calc_stats
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.joker_engine import grant_joker_orbs_in_tx

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

ABYSS_DAILY_ATTEMPTS = 10   # Hard cap 10 climbs/day (no infinite retry spam)
ABYSS_MAX_FLOOR = 150       # Expandable ceiling


def _vn_day_key(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts, tz=VN_TZ).strftime("%Y-%m-%d")


def _floor_reward_spec(floor_no: int) -> dict[str, Any]:
    """First-clear-only rewards per floor (strictly once ever per user_id + floor_no)."""
    f = max(1, int(floor_no))
    is_boss = (f % 5 == 0)
    gold = 8_000 + f * 2_200 + (22_000 if is_boss else 0)
    food = 3_500 + f * 950 + (10_000 if is_boss else 0)
    arena_coins = 10 + (f // 5) * 4 + (25 if is_boss else 0)
    gems = 10 if (f % 10 == 0) else (5 if is_boss else 0)
    joker_rarity = None
    joker_qty = 0
    if is_boss:
        if f >= 50:
            joker_rarity, joker_qty = "H", 5
        elif f >= 25:
            joker_rarity, joker_qty = "M", 8
        else:
            joker_rarity, joker_qty = "L", 8
    return {
        "gold": gold,
        "food": food,
        "arena_coins": arena_coins,
        "gems": gems,
        "joker_rarity": joker_rarity,
        "joker_qty": joker_qty,
    }


def _weekly_reward_for_floor(highest_floor: int) -> dict[str, Any]:
    f = max(0, int(highest_floor))
    if f <= 0:
        return {"gold": 0, "food": 0, "arena_coins": 0, "joker_rarity": None, "joker_qty": 0}
    gold = min(500_000, 15_000 + f * 3_500)
    food = min(240_000, 7_000 + f * 1_600)
    arena_coins = min(280, 20 + f * 3)
    if f >= 50:
        jr, jq = "H", 8
    elif f >= 25:
        jr, jq = "M", 10
    elif f >= 10:
        jr, jq = "L", 12
    else:
        jr, jq = "E", 10
    return {"gold": gold, "food": food, "arena_coins": arena_coins, "joker_rarity": jr, "joker_qty": jq}


def generate_abyss_floor_spec(catalog: GameCatalog, floor_no: int) -> dict[str, Any]:
    """
    Deterministic floor generator: every player faces the EXACT same enemy squad on Floor N!
    Every 5th floor is a Boss Floor with boosted stats and Heroic/Mythic leader.
    """
    f = max(1, min(ABYSS_MAX_FLOOR, int(floor_no)))
    is_boss = (f % 5 == 0)
    rng = random.Random(f * 7919 + 1337)

    if f <= 5:
        allowed_rarities = ("C", "R", "VR")
    elif f <= 15:
        allowed_rarities = ("R", "VR", "E")
    elif f <= 30:
        allowed_rarities = ("VR", "E", "L")
    elif f <= 55:
        allowed_rarities = ("E", "L", "M")
    else:
        allowed_rarities = ("L", "M", "H")

    pool = [sp for sp in catalog.dragons.values() if sp.rarity in allowed_rarities]
    if len(pool) < 3:
        pool = list(catalog.dragons.values())

    picked_sp = rng.sample(pool, k=min(3, len(pool)))
    if is_boss:
        boss_pool = [sp for sp in catalog.dragons.values() if sp.rarity in (("M", "H") if f >= 20 else ("L", "M"))]
        if boss_pool:
            picked_sp[0] = rng.choice(boss_pool)

    base_lv = min(50, 7 + int(f * 0.78))
    stars = min(5, f // 16)
    stat_scale = round((0.78 + f * 0.028) * (1.22 if is_boss else 1.0), 3)

    enemies: list[dict[str, Any]] = []
    for idx, sp in enumerate(picked_sp):
        lv_i = min(50, base_lv + (2 if (is_boss and idx == 0) else 0))
        st_i = min(5, stars + (1 if (is_boss and idx == 0) else 0))
        raw_st = calc_stats(sp, lv_i, st_i)
        enemies.append(
            {
                "species_id": sp.id,
                "name_vi": f"👑 [BOSS T{f}] {sp.name_vi}" if (is_boss and idx == 0) else sp.name_vi,
                "rarity": sp.rarity,
                "rarity_color": RARITY_META[sp.rarity]["color"],
                "level": lv_i,
                "stars": st_i,
                "stat_scale": stat_scale,
                "hp_preview": int(round(raw_st["hp"] * stat_scale)),
                "atk_preview": int(round(raw_st["atk"] * stat_scale)),
                "elements": [
                    {"code": e, "emoji": catalog.elements[e].emoji, "name_vi": catalog.elements[e].name_vi, "color": catalog.elements[e].color}
                    for e in sp.elements
                ],
                "sprite": f"/assets/dragons/{sp.id}_{sp.slug}/lord.webp",
            }
        )

    return {
        "floor_no": f,
        "is_boss": is_boss,
        "title_vi": f"💀 Tầng Boss #{f} — Vực Thẳm Vô Tận" if is_boss else f"🗼 Tầng #{f} — Vực Thẳm Vô Tận",
        "enemies": enemies,
        "first_clear_reward": _floor_reward_spec(f),
    }


async def _get_or_reset_daily_attempts(
    db: aiosqlite.Connection,
    user_id: int,
    day_key: str,
    ts: int,
) -> tuple[int, int]:
    """Return (highest_floor, attempts_today) resetting daily counter when day_key rolls over."""
    cur = await db.execute(
        "SELECT highest_floor, attempts_today, attempt_day_key FROM abyss_progress WHERE user_id = ?",
        (user_id,),
    )
    row = await cur.fetchone()
    if row is None:
        return 0, 0
    hf = int(row["highest_floor"] or 0)
    att = int(row["attempts_today"] or 0) if str(row["attempt_day_key"] or "") == day_key else 0
    return hf, att


async def get_abyss_snapshot(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    day_key = _vn_day_key(ts)
    week_id, _ = get_current_week_info(ts)

    highest_floor, attempts_used = await _get_or_reset_daily_attempts(db, user_id, day_key, ts)
    next_floor = min(ABYSS_MAX_FLOOR, highest_floor + 1)
    can_climb = highest_floor < ABYSS_MAX_FLOOR and attempts_used < ABYSS_DAILY_ATTEMPTS

    w_cur = await db.execute(
        "SELECT 1 FROM abyss_weekly_claims WHERE user_id = ? AND week_id = ?",
        (user_id, week_id),
    )
    weekly_claimed = (await w_cur.fetchone()) is not None

    lb_cur = await db.execute(
        """
        SELECT a.user_id, p.username, a.highest_floor, a.updated_at
        FROM abyss_progress a
        JOIN players p ON p.user_id = a.user_id
        WHERE a.highest_floor > 0
        ORDER BY a.highest_floor DESC, a.updated_at ASC
        LIMIT 15
        """
    )
    leaderboard = [
        {
            "rank": idx + 1,
            "user_id": int(r["user_id"]),
            "username": r["username"] or f"Player {r['user_id']}",
            "highest_floor": int(r["highest_floor"]),
        }
        for idx, r in enumerate(await lb_cur.fetchall())
    ]

    return {
        "day_key": day_key,
        "week_id": week_id,
        "highest_floor": highest_floor,
        "next_floor": next_floor,
        "max_floor": ABYSS_MAX_FLOOR,
        "attempts_used": attempts_used,
        "attempts_max": ABYSS_DAILY_ATTEMPTS,
        "attempts_left": max(0, ABYSS_DAILY_ATTEMPTS - attempts_used),
        "can_climb": can_climb,
        "next_floor_spec": generate_abyss_floor_spec(catalog, next_floor) if highest_floor < ABYSS_MAX_FLOOR else None,
        "weekly_reward": _weekly_reward_for_floor(highest_floor),
        "weekly_claimed": weekly_claimed,
        "can_claim_weekly": highest_floor >= 1 and not weekly_claimed,
        "leaderboard": leaderboard,
    }


async def consume_abyss_attempt(
    db: aiosqlite.Connection,
    user_id: int,
    expected_floor: int | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Atomically validate strict progression (`highest_floor + 1` ONLY) and deduct 1 daily attempt BEFORE combat!
    Anti-exploit: Prevents retry-scumming, floor skipping, or replay farming.
    """
    ts = int(now if now is not None else time.time())
    day_key = _vn_day_key(ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        hf, used = await _get_or_reset_daily_attempts(db, user_id, day_key, ts)
        target_floor = hf + 1
        if target_floor > ABYSS_MAX_FLOOR:
            raise ValueError(f"🏆 Bạn đã chinh phục tối đa Tầng {ABYSS_MAX_FLOOR} Vực Thẳm Vô Tận!")
        if expected_floor is not None and int(expected_floor) != target_floor:
            raise ValueError(
                f"🛡️ Chống gian lận: Bạn chỉ được khiêu chiến đúng **Tầng #{target_floor}** (không thể đánh lại tầng cũ hoặc nhảy tầng)!"
            )
        if used >= ABYSS_DAILY_ATTEMPTS:
            raise ValueError(f"⚡ Bạn đã dùng hết **{ABYSS_DAILY_ATTEMPTS}/{ABYSS_DAILY_ATTEMPTS}** lượt leo Vực Thẳm hôm nay!")

        new_used = used + 1
        await db.execute(
            """
            INSERT INTO abyss_progress (user_id, highest_floor, attempts_today, attempt_day_key, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                attempts_today = excluded.attempts_today,
                attempt_day_key = excluded.attempt_day_key,
                updated_at = excluded.updated_at
            """,
            (user_id, hf, new_used, day_key, ts),
        )
        await db.execute("COMMIT")
        return {
            "target_floor": target_floor,
            "attempts_used": new_used,
            "attempts_left": max(0, ABYSS_DAILY_ATTEMPTS - new_used),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def settle_abyss_floor_victory(
    db: aiosqlite.Connection,
    user_id: int,
    floor_no: int,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Atomically record first-clear victory for `floor_no`:
    - Strictly enforces `floor_no == highest_floor + 1` inside BEGIN IMMEDIATE.
    - Strictly locks first-clear rewards via `INSERT OR IGNORE INTO abyss_first_clears` (PK user_id, floor_no).
    """
    ts = int(now if now is not None else time.time())
    f = int(floor_no)
    rw = _floor_reward_spec(f)

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT highest_floor FROM abyss_progress WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        hf = int(row["highest_floor"]) if row else 0
        if f != hf + 1:
            await db.execute("ROLLBACK")
            return {"already_cleared": True, "floor_no": f, "reward": None}

        ins = await db.execute(
            "INSERT OR IGNORE INTO abyss_first_clears (user_id, floor_no, cleared_at) VALUES (?, ?, ?)",
            (user_id, f, ts),
        )
        if ins.rowcount != 1:
            await db.execute("ROLLBACK")
            return {"already_cleared": True, "floor_no": f, "reward": None}

        await db.execute(
            """
            INSERT INTO abyss_progress (user_id, highest_floor, attempts_today, attempt_day_key, updated_at)
            VALUES (?, ?, 1, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET highest_floor = ?, updated_at = ?
            """,
            (user_id, f, _vn_day_key(ts), ts, f, ts),
        )

        ref = f"abyss_fc:{user_id}:{f}"
        if rw["gold"] > 0:
            await mutate_currency_in_tx(db, user_id, "gold", rw["gold"], reason=ref, ref_id=f"{ref}:g", ts=ts)
        if rw["food"] > 0:
            await mutate_currency_in_tx(db, user_id, "food", rw["food"], reason=ref, ref_id=f"{ref}:f", ts=ts)
        if rw["gems"] > 0:
            await mutate_currency_in_tx(db, user_id, "gems", rw["gems"], reason=ref, ref_id=f"{ref}:gem", ts=ts)
        if rw["arena_coins"] > 0:
            await db.execute(
                "UPDATE players SET arena_coins = arena_coins + ?, updated_at = ? WHERE user_id = ?",
                (rw["arena_coins"], ts, user_id),
            )
        if rw["joker_rarity"] and rw["joker_qty"] > 0:
            await grant_joker_orbs_in_tx(db, user_id, str(rw["joker_rarity"]), int(rw["joker_qty"]))

        await db.execute("COMMIT")
        return {"already_cleared": False, "floor_no": f, "highest_floor": f, "reward": rw}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


def build_abyss_battle_state(
    catalog: GameCatalog,
    player_name: str,
    player_team: list[dict[str, Any]],
    floor_no: int,
) -> tuple[BattleState, dict[str, Any]]:
    spec = generate_abyss_floor_spec(catalog, floor_no)
    rule = RULES_BY_ID["open_masters"]
    enemy_records = [
        {
            "species_id": e["species_id"],
            "nickname": e["name_vi"],
            "level": e["level"],
            "stars": e["stars"],
            "stat_scale": e["stat_scale"],
        }
        for e in spec["enemies"]
    ]
    st = create_battle(
        catalog,
        rule,
        player_name,
        player_team[:3],
        spec["title_vi"],
        enemy_records,
        match_id=f"abyss_f{floor_no}_{random.randint(1000, 9999)}",
    )
    return st, spec


async def fight_abyss_floor_auto(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    player_name: str,
    player_team: list[dict[str, Any]],
    expected_floor: int | None = None,
    now: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    if not player_team:
        raise ValueError("Bạn chưa có rồng nào trong đội hình để leo Vực Thẳm!")
    ts = int(now if now is not None else time.time())
    rand = rng or random.Random()

    att = await consume_abyss_attempt(db, user_id, expected_floor=expected_floor, now=ts)
    floor_no = int(att["target_floor"])
    state, spec = build_abyss_battle_state(catalog, player_name, player_team, floor_no)
    run_auto_battle(catalog, state, rng=rand)

    won = state.winner_side == 1
    settled = None
    if won:
        settled = await settle_abyss_floor_victory(db, user_id, floor_no, now=ts)

    return {
        "floor_no": floor_no,
        "is_boss": bool(spec["is_boss"]),
        "title_vi": spec["title_vi"],
        "won": won,
        "turns": int(state.turn),
        "attempts_left": att["attempts_left"],
        "settled": settled,
        "battle_state": state,
    }


async def claim_abyss_weekly_reward(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    week_id, _ = get_current_week_info(ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT highest_floor FROM abyss_progress WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        hf = int(row["highest_floor"]) if row else 0
        if hf < 1:
            raise ValueError("Bạn cần vượt ít nhất **Tầng #1** Vực Thẳm để nhận rương tổng kết tuần!")

        ins = await db.execute(
            "INSERT OR IGNORE INTO abyss_weekly_claims (user_id, week_id, floor_snapshot, claimed_at) VALUES (?, ?, ?, ?)",
            (user_id, week_id, hf, ts),
        )
        if ins.rowcount != 1:
            raise ValueError("Bạn đã nhận thưởng tuần Vực Thẳm Vô Tận tuần này rồi!")

        rw = _weekly_reward_for_floor(hf)
        ref = f"abyss_wk:{user_id}:{week_id}"
        if rw["gold"] > 0:
            await mutate_currency_in_tx(db, user_id, "gold", rw["gold"], reason=ref, ref_id=f"{ref}:g", ts=ts)
        if rw["food"] > 0:
            await mutate_currency_in_tx(db, user_id, "food", rw["food"], reason=ref, ref_id=f"{ref}:f", ts=ts)
        if rw["arena_coins"] > 0:
            await db.execute(
                "UPDATE players SET arena_coins = arena_coins + ?, updated_at = ? WHERE user_id = ?",
                (rw["arena_coins"], ts, user_id),
            )
        if rw["joker_rarity"] and rw["joker_qty"] > 0:
            await grant_joker_orbs_in_tx(db, user_id, str(rw["joker_rarity"]), int(rw["joker_qty"]))

        await db.execute("COMMIT")
        return {"week_id": week_id, "floor_snapshot": hf, "reward": rw}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
