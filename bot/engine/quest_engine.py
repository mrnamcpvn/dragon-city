from __future__ import annotations

import datetime
import json
import time
from dataclasses import dataclass
from typing import Any

import aiosqlite

from bot.engine.economy import mutate_currency_in_tx
from bot.engine.joker_engine import grant_joker_orbs_in_tx
from bot.engine.perk_rank_engine import PERK_SPECS, grant_perk_in_tx

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))


@dataclass(frozen=True)
class QuestSpec:
    quest_id: str
    scope: str  # "daily" | "weekly"
    action_type: str
    title_vi: str
    target: int
    gold: int = 0
    food: int = 0
    breed_stones: int = 0
    golden_nets: int = 0
    joker_rarity: str | None = None
    joker_amount: int = 0
    perk_type: str | None = None
    perk_amount: int = 0
    pass_xp: int = 20


@dataclass(frozen=True)
class StreakRewardSpec:
    day: int
    gold: int
    food: int
    pass_xp: int
    breed_stones: int = 0
    golden_nets: int = 0
    joker_rarity: str | None = None
    joker_amount: int = 0
    perk_type: str | None = None
    perk_amount: int = 0


@dataclass(frozen=True)
class PassTierSpec:
    tier: int
    points_required: int
    gold: int = 0
    food: int = 0
    breed_stones: int = 0
    golden_nets: int = 0
    joker_rarity: str | None = None
    joker_amount: int = 0
    perk_type: str | None = None
    perk_amount: int = 0


# Strict Economy Rule:
# - 0 Free Gems across all Streak, Daily/Weekly Quests & Dragon Pass.
# - 0 Golden Nets / 0 Breed Stones in Streak & Daily/Weekly Quests (protects Gem Shop & Dungeons).
# - Phoenix Perk is reserved strictly for Dragon Pass Tier 15 (1/month max).
STREAK_REWARDS: tuple[StreakRewardSpec, ...] = (
    StreakRewardSpec(1, gold=2500, food=800, pass_xp=15),
    StreakRewardSpec(2, gold=3500, food=1200, pass_xp=15, joker_rarity="R", joker_amount=3),
    StreakRewardSpec(3, gold=4500, food=1600, pass_xp=20, joker_rarity="VR", joker_amount=2),
    StreakRewardSpec(4, gold=5500, food=2000, pass_xp=20, joker_rarity="VR", joker_amount=3),
    StreakRewardSpec(5, gold=7000, food=2500, pass_xp=25, joker_rarity="E", joker_amount=2),
    StreakRewardSpec(6, gold=9000, food=3200, pass_xp=25, joker_rarity="E", joker_amount=3),
    StreakRewardSpec(7, gold=15000, food=5000, pass_xp=40, joker_rarity="E", joker_amount=5, perk_type="damage", perk_amount=1),
)

DAILY_QUESTS: tuple[QuestSpec, ...] = (
    QuestSpec("d_collect_gold", "daily", "collect_gold", "Thu vàng từ 3 chuồng rồng", 3, gold=2000, food=600, pass_xp=20),
    QuestSpec("d_harvest_food", "daily", "harvest_food", "Thu hoạch 2 ô trang trại", 2, gold=1500, food=1000, pass_xp=20),
    QuestSpec("d_feed", "daily", "feed_dragon", "Cho rồng ăn tăng 5 cấp", 5, gold=2500, food=1200, pass_xp=25),
    QuestSpec("d_arena", "daily", "win_arena", "Thắng 2 trận Đấu Trường 3v3", 2, gold=3500, food=1500, joker_rarity="VR", joker_amount=2, pass_xp=30),
    QuestSpec("d_boss", "daily", "attack_boss", "Xuất kích Boss Thế Giới 1 lượt", 1, gold=3000, food=1200, pass_xp=25),
    QuestSpec("d_breed", "daily", "breed_or_hatch", "Lai tạo hoặc ấp nở 1 trứng", 1, gold=2500, food=1000, joker_rarity="R", joker_amount=3, pass_xp=25),
)

WEEKLY_QUESTS: tuple[QuestSpec, ...] = (
    QuestSpec("w_arena", "weekly", "win_arena", "Thắng 10 trận Đấu Trường 3v3", 10, gold=12000, food=4500, joker_rarity="E", joker_amount=5, pass_xp=80),
    QuestSpec("w_feed", "weekly", "feed_dragon", "Cho rồng ăn tăng 30 cấp", 30, gold=10000, food=5500, perk_type="damage", perk_amount=1, pass_xp=70),
    QuestSpec("w_breed", "weekly", "breed_or_hatch", "Lai tạo hoặc ấp nở 5 lần", 5, gold=10000, food=4000, joker_rarity="E", joker_amount=4, pass_xp=70),
    QuestSpec("w_boss_exp", "weekly", "coop_or_exp", "Đánh Boss hoặc nhận Thám Hiểm 6 lần", 6, gold=12000, food=4500, perk_type="health", perk_amount=1, pass_xp=80),
)

ALL_QUESTS: tuple[QuestSpec, ...] = DAILY_QUESTS + WEEKLY_QUESTS
QUESTS_BY_ID: dict[str, QuestSpec] = {q.quest_id: q for q in ALL_QUESTS}

PASS_POINTS_PER_TIER = 100
DRAGON_PASS_TIERS: tuple[PassTierSpec, ...] = (
    PassTierSpec(1, 100, gold=4000, food=1500),
    PassTierSpec(2, 200, gold=5000, food=2000, joker_rarity="R", joker_amount=6),
    PassTierSpec(3, 300, food=2500, joker_rarity="VR", joker_amount=4),
    PassTierSpec(4, 400, gold=7000, food=2500, joker_rarity="VR", joker_amount=5),
    PassTierSpec(5, 500, gold=8000, food=3000, perk_type="health", perk_amount=1),
    PassTierSpec(6, 600, gold=9000, joker_rarity="E", joker_amount=5),
    PassTierSpec(7, 700, food=4000, joker_rarity="E", joker_amount=6),
    PassTierSpec(8, 800, gold=10000, perk_type="damage", perk_amount=1),
    PassTierSpec(9, 900, food=5000, joker_rarity="L", joker_amount=4),
    PassTierSpec(10, 1000, gold=15000, food=5000, perk_type="breeding", perk_amount=1),
    PassTierSpec(11, 1100, gold=14000, food=5500, joker_rarity="L", joker_amount=5),
    PassTierSpec(12, 1200, food=6500, joker_rarity="L", joker_amount=6),
    PassTierSpec(13, 1300, gold=18000, food=6000, perk_type="damage", perk_amount=1),
    PassTierSpec(14, 1400, food=8000, joker_rarity="M", joker_amount=5),
    PassTierSpec(15, 1500, gold=25000, food=10000, joker_rarity="H", joker_amount=5, perk_type="phoenix", perk_amount=1),
)


def _period_keys(now: int | None = None) -> tuple[str, str, str, str, str]:
    ts = int(now if now is not None else time.time())
    dt = datetime.datetime.fromtimestamp(ts, tz=VN_TZ)
    day_str = dt.strftime("%Y-%m-%d")
    yesterday_str = (dt - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    iso_year, iso_week, _ = dt.isocalendar()
    daily_key = f"D:{day_str}"
    weekly_key = f"W:{iso_year}-W{iso_week:02d}"
    season_key = dt.strftime("%Y-%m")
    return day_str, yesterday_str, daily_key, weekly_key, season_key


def format_reward_summary(
    *,
    gold: int = 0,
    food: int = 0,
    breed_stones: int = 0,
    golden_nets: int = 0,
    joker_orbs: dict[str, int] | None = None,
    perks: dict[str, int] | None = None,
    pass_xp: int = 0,
) -> str:
    parts: list[str] = []
    if gold > 0:
        parts.append(f"+{gold:,} 🪙")
    if food > 0:
        parts.append(f"+{food:,} 🍖")
    if breed_stones > 0:
        parts.append(f"+{breed_stones} 🪨 Đá Lai")
    if golden_nets > 0:
        parts.append(f"+{golden_nets} 🕸️ Lưới Vàng")
    for rar, amt in (joker_orbs or {}).items():
        if amt > 0:
            parts.append(f"+{amt} 🃏 Vạn Năng ({rar})")
    for pt, amt in (perks or {}).items():
        if amt > 0 and pt in PERK_SPECS:
            sp = PERK_SPECS[pt]
            parts.append(f"+{amt} {sp.emoji} {sp.name_vi}")
    if pass_xp > 0:
        parts.append(f"+{pass_xp} 🎖️ Pass XP")
    return " • ".join(parts) if parts else "—"


async def _grant_reward_bundle_in_tx(
    db: aiosqlite.Connection,
    user_id: int,
    *,
    gold: int = 0,
    food: int = 0,
    breed_stones: int = 0,
    golden_nets: int = 0,
    joker_rarity: str | None = None,
    joker_amount: int = 0,
    perk_type: str | None = None,
    perk_amount: int = 0,
    reason: str,
    ref_prefix: str,
    ts: int,
) -> None:
    if gold > 0:
        await mutate_currency_in_tx(db, user_id, "gold", gold, reason, ref_id=f"{ref_prefix}:gold", ts=ts)
    if food > 0:
        await mutate_currency_in_tx(db, user_id, "food", food, reason, ref_id=f"{ref_prefix}:food", ts=ts)
    if breed_stones > 0 or golden_nets > 0:
        await db.execute(
            """
            UPDATE players
            SET breed_stones = breed_stones + ?, golden_nets = golden_nets + ?, version = version + 1, updated_at = ?
            WHERE user_id = ?
            """,
            (int(breed_stones), int(golden_nets), ts, user_id),
        )
    if joker_rarity and joker_amount > 0:
        await grant_joker_orbs_in_tx(db, user_id, joker_rarity, int(joker_amount))
    if perk_type and perk_amount > 0:
        await grant_perk_in_tx(db, user_id, perk_type, int(perk_amount))


async def _add_pass_xp_in_tx(
    db: aiosqlite.Connection,
    user_id: int,
    season_key: str,
    delta_xp: int,
    ts: int,
) -> int:
    if delta_xp <= 0:
        cur = await db.execute(
            "SELECT points FROM player_dragon_pass WHERE user_id = ? AND season_key = ?",
            (user_id, season_key),
        )
        row = await cur.fetchone()
        return int(row[0]) if row else 0
    await db.execute(
        """
        INSERT INTO player_dragon_pass (user_id, season_key, points, claimed_tiers_json, updated_at)
        VALUES (?, ?, ?, '[]', ?)
        ON CONFLICT(user_id, season_key) DO UPDATE SET
            points = points + excluded.points,
            updated_at = excluded.updated_at
        """,
        (user_id, season_key, int(delta_xp), ts),
    )
    cur = await db.execute(
        "SELECT points FROM player_dragon_pass WHERE user_id = ? AND season_key = ?",
        (user_id, season_key),
    )
    return int((await cur.fetchone())[0])


async def claim_daily_checkin(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Claim today's UTC+7 check-in streak reward (cycles 1..7, resets to Day 1 if a day is missed)."""
    ts = int(now if now is not None else time.time())
    day_str, yesterday_str, _, _, season_key = _period_keys(ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT streak_day, total_checkins, last_checkin_day FROM player_daily_streaks WHERE user_id = ?",
            (user_id,),
        )
        row = await cur.fetchone()
        if row is not None and row["last_checkin_day"] == day_str:
            raise ValueError("Hôm nay bạn đã điểm danh nhận quà rồi! Quay lại sau 00:00 để nối chuỗi nhé.")

        if row is None:
            new_streak = 1
            total_checkins = 1
        else:
            prev_day = row["last_checkin_day"]
            prev_streak = int(row["streak_day"])
            total_checkins = int(row["total_checkins"]) + 1
            if prev_day == yesterday_str:
                new_streak = (prev_streak % 7) + 1
            else:
                new_streak = 1

        spec = STREAK_REWARDS[new_streak - 1]
        await db.execute(
            """
            INSERT INTO player_daily_streaks (user_id, streak_day, total_checkins, last_checkin_day, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                streak_day = excluded.streak_day,
                total_checkins = excluded.total_checkins,
                last_checkin_day = excluded.last_checkin_day,
                updated_at = excluded.updated_at
            """,
            (user_id, new_streak, total_checkins, day_str, ts),
        )
        await _grant_reward_bundle_in_tx(
            db,
            user_id,
            gold=spec.gold,
            food=spec.food,
            breed_stones=spec.breed_stones,
            golden_nets=spec.golden_nets,
            joker_rarity=spec.joker_rarity,
            joker_amount=spec.joker_amount,
            perk_type=spec.perk_type,
            perk_amount=spec.perk_amount,
            reason="daily_checkin",
            ref_prefix=f"checkin:{user_id}:{day_str}",
            ts=ts,
        )
        new_pass_pts = await _add_pass_xp_in_tx(db, user_id, season_key, spec.pass_xp, ts)
        await db.execute("COMMIT")
        return {
            "day_str": day_str,
            "streak_day": new_streak,
            "total_checkins": total_checkins,
            "gold": spec.gold,
            "food": spec.food,
            "breed_stones": spec.breed_stones,
            "golden_nets": spec.golden_nets,
            "joker_rarity": spec.joker_rarity,
            "joker_amount": spec.joker_amount,
            "perk_type": spec.perk_type,
            "perk_amount": spec.perk_amount,
            "pass_xp": spec.pass_xp,
            "pass_points_after": new_pass_pts,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def record_quest_action(
    db: aiosqlite.Connection,
    user_id: int,
    action_type: str,
    amount: int = 1,
    now: int | None = None,
) -> dict[str, Any]:
    """Increment matching Daily & Weekly quest progress atomically. Returns newly completed quest titles."""
    amt = max(1, int(amount))
    ts = int(now if now is not None else time.time())
    _, _, daily_key, weekly_key, _ = _period_keys(ts)

    matched_actions = {action_type}
    if action_type in ("attack_boss", "claim_expedition"):
        matched_actions.add("coop_or_exp")

    matching = [q for q in ALL_QUESTS if q.action_type in matched_actions]
    if not matching:
        return {"updated": 0, "newly_completed": []}

    newly_completed: list[str] = []
    await db.execute("BEGIN IMMEDIATE")
    try:
        for q in matching:
            pkey = daily_key if q.scope == "daily" else weekly_key
            cur = await db.execute(
                "SELECT progress, claimed FROM player_quest_progress WHERE user_id = ? AND period_key = ? AND quest_id = ?",
                (user_id, pkey, q.quest_id),
            )
            row = await cur.fetchone()
            old_prog = int(row["progress"]) if row else 0
            new_prog = min(q.target, old_prog + amt)
            if old_prog < q.target and new_prog >= q.target:
                newly_completed.append(q.title_vi)
            await db.execute(
                """
                INSERT INTO player_quest_progress (user_id, period_key, quest_id, progress, claimed, updated_at)
                VALUES (?, ?, ?, ?, 0, ?)
                ON CONFLICT(user_id, period_key, quest_id) DO UPDATE SET
                    progress = MIN(?, progress + ?),
                    updated_at = excluded.updated_at
                """,
                (user_id, pkey, q.quest_id, new_prog, ts, q.target, amt),
            )
        await db.execute("COMMIT")
        return {"updated": len(matching), "newly_completed": newly_completed}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


def format_quest_credit_note(q_res: dict[str, Any] | None) -> str:
    if not q_res:
        return ""
    done = q_res.get("newly_completed") or []
    if not done:
        return ""
    if len(done) == 1:
        return f" • 🎯 Xong NV: **{done[0]}** (`/nhiemvu`)"
    return f" • 🎯 Xong **{len(done)} Nhiệm Vụ** (`/nhiemvu`)"


async def get_quest_hub_state(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    day_str, yesterday_str, daily_key, weekly_key, season_key = _period_keys(ts)

    scur = await db.execute(
        "SELECT streak_day, total_checkins, last_checkin_day FROM player_daily_streaks WHERE user_id = ?",
        (user_id,),
    )
    srow = await scur.fetchone()
    checked_in_today = bool(srow is not None and srow["last_checkin_day"] == day_str)
    if srow is None:
        current_streak = 0
        next_streak_day = 1
        total_checkins = 0
    else:
        total_checkins = int(srow["total_checkins"])
        prev_day = srow["last_checkin_day"]
        prev_streak = int(srow["streak_day"])
        if prev_day == day_str:
            current_streak = prev_streak
            next_streak_day = (prev_streak % 7) + 1
        elif prev_day == yesterday_str:
            current_streak = prev_streak
            next_streak_day = (prev_streak % 7) + 1
        else:
            current_streak = 0
            next_streak_day = 1

    qcur = await db.execute(
        """
        SELECT period_key, quest_id, progress, claimed
        FROM player_quest_progress
        WHERE user_id = ? AND period_key IN (?, ?)
        """,
        (user_id, daily_key, weekly_key),
    )
    qmap = {(str(r["period_key"]), str(r["quest_id"])): (int(r["progress"]), bool(r["claimed"])) for r in await qcur.fetchall()}

    def _build_list(specs: tuple[QuestSpec, ...], pkey: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for q in specs:
            prog, claimed = qmap.get((pkey, q.quest_id), (0, False))
            prog_clamped = min(q.target, prog)
            done = prog_clamped >= q.target
            out.append(
                {
                    "quest_id": q.quest_id,
                    "scope": q.scope,
                    "title_vi": q.title_vi,
                    "progress": prog_clamped,
                    "target": q.target,
                    "completed": done,
                    "claimed": claimed,
                    "claimable": done and not claimed,
                    "reward_text": format_reward_summary(
                        gold=q.gold,
                        food=q.food,
                        breed_stones=q.breed_stones,
                        golden_nets=q.golden_nets,
                        joker_orbs={q.joker_rarity: q.joker_amount} if q.joker_rarity else None,
                        perks={q.perk_type: q.perk_amount} if q.perk_type else None,
                        pass_xp=q.pass_xp,
                    ),
                }
            )
        return out

    daily_list = _build_list(DAILY_QUESTS, daily_key)
    weekly_list = _build_list(WEEKLY_QUESTS, weekly_key)

    pcur = await db.execute(
        "SELECT points, claimed_tiers_json FROM player_dragon_pass WHERE user_id = ? AND season_key = ?",
        (user_id, season_key),
    )
    prow = await pcur.fetchone()
    pass_points = int(prow["points"]) if prow else 0
    claimed_tiers = set(int(x) for x in json.loads(prow["claimed_tiers_json"])) if prow else set()

    pass_tiers: list[dict[str, Any]] = []
    claimable_pass = 0
    for t in DRAGON_PASS_TIERS:
        unlocked = pass_points >= t.points_required
        is_claimed = t.tier in claimed_tiers
        can_claim = unlocked and not is_claimed
        if can_claim:
            claimable_pass += 1
        pass_tiers.append(
            {
                "tier": t.tier,
                "points_required": t.points_required,
                "unlocked": unlocked,
                "claimed": is_claimed,
                "claimable": can_claim,
                "reward_text": format_reward_summary(
                    gold=t.gold,
                    food=t.food,
                    breed_stones=t.breed_stones,
                    golden_nets=t.golden_nets,
                    joker_orbs={t.joker_rarity: t.joker_amount} if t.joker_rarity else None,
                    perks={t.perk_type: t.perk_amount} if t.perk_type else None,
                ),
            }
        )

    claimable_daily = sum(1 for q in daily_list if q["claimable"])
    claimable_weekly = sum(1 for q in weekly_list if q["claimable"])
    return {
        "day_str": day_str,
        "weekly_key": weekly_key,
        "season_key": season_key,
        "checked_in_today": checked_in_today,
        "current_streak": current_streak,
        "next_streak_day": next_streak_day,
        "total_checkins": total_checkins,
        "daily": daily_list,
        "weekly": weekly_list,
        "claimable_daily": claimable_daily,
        "claimable_weekly": claimable_weekly,
        "pass_points": pass_points,
        "pass_max_points": DRAGON_PASS_TIERS[-1].points_required,
        "pass_tiers": pass_tiers,
        "claimable_pass": claimable_pass,
        "total_claimable": claimable_daily + claimable_weekly + claimable_pass,
    }


async def claim_all_quests_and_pass(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Atomically claim ALL completed Daily/Weekly quests AND any unlocked Dragon Pass tiers in 1 click."""
    ts = int(now if now is not None else time.time())
    _, _, daily_key, weekly_key, season_key = _period_keys(ts)

    total_gold = 0
    total_food = 0
    total_stones = 0
    total_nets = 0
    total_pass_xp = 0
    jokers: dict[str, int] = {}
    perks: dict[str, int] = {}
    quests_claimed = 0
    pass_tiers_claimed = 0

    await db.execute("BEGIN IMMEDIATE")
    try:
        qcur = await db.execute(
            """
            SELECT period_key, quest_id, progress, claimed
            FROM player_quest_progress
            WHERE user_id = ? AND period_key IN (?, ?) AND claimed = 0
            """,
            (user_id, daily_key, weekly_key),
        )
        rows = await qcur.fetchall()
        for r in rows:
            qid = str(r["quest_id"])
            pkey = str(r["period_key"])
            spec = QUESTS_BY_ID.get(qid)
            if spec is None:
                continue
            if int(r["progress"]) < spec.target:
                continue
            await db.execute(
                "UPDATE player_quest_progress SET claimed = 1, updated_at = ? WHERE user_id = ? AND period_key = ? AND quest_id = ?",
                (ts, user_id, pkey, qid),
            )
            await _grant_reward_bundle_in_tx(
                db,
                user_id,
                gold=spec.gold,
                food=spec.food,
                breed_stones=spec.breed_stones,
                golden_nets=spec.golden_nets,
                joker_rarity=spec.joker_rarity,
                joker_amount=spec.joker_amount,
                perk_type=spec.perk_type,
                perk_amount=spec.perk_amount,
                reason="quest_claim",
                ref_prefix=f"quest:{user_id}:{pkey}:{qid}",
                ts=ts,
            )
            total_gold += spec.gold
            total_food += spec.food
            total_stones += spec.breed_stones
            total_nets += spec.golden_nets
            total_pass_xp += spec.pass_xp
            if spec.joker_rarity and spec.joker_amount > 0:
                jokers[spec.joker_rarity] = jokers.get(spec.joker_rarity, 0) + spec.joker_amount
            if spec.perk_type and spec.perk_amount > 0:
                perks[spec.perk_type] = perks.get(spec.perk_type, 0) + spec.perk_amount
            quests_claimed += 1

        new_points = await _add_pass_xp_in_tx(db, user_id, season_key, total_pass_xp, ts)

        pcur = await db.execute(
            "SELECT points, claimed_tiers_json FROM player_dragon_pass WHERE user_id = ? AND season_key = ?",
            (user_id, season_key),
        )
        prow = await pcur.fetchone()
        if prow is not None:
            pts = int(prow["points"])
            claimed_set = set(int(x) for x in json.loads(prow["claimed_tiers_json"]))
            newly_claimed: list[int] = []
            for t in DRAGON_PASS_TIERS:
                if pts >= t.points_required and t.tier not in claimed_set:
                    claimed_set.add(t.tier)
                    newly_claimed.append(t.tier)
                    await _grant_reward_bundle_in_tx(
                        db,
                        user_id,
                        gold=t.gold,
                        food=t.food,
                        breed_stones=t.breed_stones,
                        golden_nets=t.golden_nets,
                        joker_rarity=t.joker_rarity,
                        joker_amount=t.joker_amount,
                        perk_type=t.perk_type,
                        perk_amount=t.perk_amount,
                        reason="dragon_pass_claim",
                        ref_prefix=f"pass:{user_id}:{season_key}:T{t.tier}",
                        ts=ts,
                    )
                    total_gold += t.gold
                    total_food += t.food
                    total_stones += t.breed_stones
                    total_nets += t.golden_nets
                    if t.joker_rarity and t.joker_amount > 0:
                        jokers[t.joker_rarity] = jokers.get(t.joker_rarity, 0) + t.joker_amount
                    if t.perk_type and t.perk_amount > 0:
                        perks[t.perk_type] = perks.get(t.perk_type, 0) + t.perk_amount
                    pass_tiers_claimed += 1
            if newly_claimed:
                await db.execute(
                    "UPDATE player_dragon_pass SET claimed_tiers_json = ?, updated_at = ? WHERE user_id = ? AND season_key = ?",
                    (json.dumps(sorted(claimed_set)), ts, user_id, season_key),
                )

        await db.execute("COMMIT")
        return {
            "quests_claimed": quests_claimed,
            "pass_tiers_claimed": pass_tiers_claimed,
            "total_gold": total_gold,
            "total_food": total_food,
            "total_breed_stones": total_stones,
            "total_golden_nets": total_nets,
            "joker_orbs": jokers,
            "perks": perks,
            "pass_xp_gained": total_pass_xp,
            "pass_points_after": new_points,
            "summary": format_reward_summary(
                gold=total_gold,
                food=total_food,
                breed_stones=total_stones,
                golden_nets=total_nets,
                joker_orbs=jokers,
                perks=perks,
                pass_xp=total_pass_xp,
            ),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
