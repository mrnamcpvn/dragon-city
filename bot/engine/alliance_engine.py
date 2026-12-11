from __future__ import annotations

import datetime
import time
from dataclasses import dataclass
from typing import Any

import aiosqlite

from bot.engine.economy import mutate_currency_in_tx
from bot.engine.joker_engine import grant_joker_orbs_in_tx
from bot.engine.perk_rank_engine import PERK_SPECS, grant_perk_in_tx

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

CYCLE_DAYS = 3
CYCLE_SECONDS = CYCLE_DAYS * 86_400
SWITCH_COOLDOWN_SEC = 7 * 86_400      # 7 ngày mới được đổi bang (chống nhảy kèo cuối kỳ!)
MIN_PERSONAL_POINTS_FOR_CHEST = 300   # Đóng góp tối thiểu 300 điểm mới được mở rương (chống ăn ké!)
BALANCE_MAX_LEAD = 1                  # Không cho gia nhập bang đang đông hơn bang kia từ +2 người trở lên!


@dataclass(frozen=True)
class AllianceDef:
    alliance_id: str
    name_vi: str
    emoji: str
    motto_vi: str


ALLIANCE_DEFS: tuple[AllianceDef, ...] = (
    AllianceDef(
        alliance_id="solar_vanguard",
        name_vi="Hỏa Diệm Hội",
        emoji="🔥",
        motto_vi="Ngọn Lửa Bất Diệt — Bứt Tốc Chiếm Lĩnh Đỉnh Cao!",
    ),
    AllianceDef(
        alliance_id="frost_legion",
        name_vi="Băng Nguyệt Hội",
        emoji="❄️",
        motto_vi="Ánh Trăng Vĩnh Cửu — Lạnh Lùng Quyết Thắng!",
    ),
)
ALLIANCES_BY_ID: dict[str, AllianceDef] = {a.alliance_id: a for a in ALLIANCE_DEFS}


@dataclass(frozen=True)
class ChestTheme:
    theme_id: str
    name_vi: str
    emoji: str
    rule_vi: str
    points_per_action: int


CHEST_THEMES: tuple[ChestTheme, ...] = (
    ChestTheme(
        theme_id="hatch",
        name_vi="Ấp & Nở Trứng Rồng",
        emoji="🥚",
        rule_vi="Nở trứng từ Nhà Ấp (`/aptrung`): +15đ (Thường–VR), +25đ (Epic), +40đ (Legendary+).",
        points_per_action=15,
    ),
    ChestTheme(
        theme_id="breed",
        name_vi="Lai Tạo Rồng Mới",
        emoji="❤️",
        rule_vi="Bắt đầu ghép đôi trong Hang Lai (`/lai`): +15 điểm mỗi lượt lai.",
        points_per_action=15,
    ),
    ChestTheme(
        theme_id="arena_win",
        name_vi="Chinh Chiến Đấu Trường",
        emoji="⚔️",
        rule_vi="Chỉ tính PvP đánh thắng thành viên **Bang đối thủ** trong `/dau` (Web & Discord): **+18đ**/trận. *Đánh Bot Arena, người Tự do hoặc cùng Bang không cộng điểm Bang!*",
        points_per_action=18,
    ),
    ChestTheme(
        theme_id="harvest_food",
        name_vi="Thu Hoạch Nông Trại",
        emoji="🍖",
        rule_vi="Thu hoạch Trái Cây từ Nông Trại (`/nongtrai`): +4 điểm mỗi ô ruộng thu hoạch.",
        points_per_action=4,
    ),
)
THEMES_BY_ID: dict[str, ChestTheme] = {t.theme_id: t for t in CHEST_THEMES}


@dataclass(frozen=True)
class ChestTierReward:
    tier: int
    points_needed: int
    gold: int
    food: int
    joker_orbs: tuple[tuple[str, int], ...]
    perks: tuple[tuple[str, int], ...]


# STRICT ECONOMY RULE: 0 Gems, 0 Golden Nets, 0 Breed Stones!
CHEST_TIERS: tuple[ChestTierReward, ...] = (
    ChestTierReward(1, 40, 3_000, 1_500, (("E", 5),), ()),
    ChestTierReward(2, 90, 6_000, 3_000, (("E", 10),), (("breeding", 1),)),
    ChestTierReward(3, 160, 10_000, 5_000, (("L", 15),), (("health", 1),)),
    ChestTierReward(4, 260, 16_000, 8_000, (("L", 20),), (("damage", 1),)),
    ChestTierReward(5, 380, 25_000, 12_000, (("L", 25), ("M", 10)), (("phoenix", 1),)),
    ChestTierReward(6, 520, 40_000, 20_000, (("L", 35), ("M", 20)), (("phoenix", 1), ("damage", 1))),
)

# Extra Head-to-Head Victory Bonus for every qualifying (>= 300 pts) member of the winning Alliance each 3-day cycle!
# STRICT ECONOMY RULE: 0 Gems, 0 Golden Nets, 0 Breed Stones!
VICTORY_BONUS_GOLD = 500_000
VICTORY_BONUS_FOOD = 50_000
VICTORY_BONUS_JOKER: tuple[tuple[str, int], ...] = (("L", 25), ("M", 10), ("H", 5))
VICTORY_BONUS_PERKS: tuple[tuple[str, int], ...] = (("phoenix", 1), ("damage", 1))

# Extra MVP Bonus for Top 1 contributor(s) inside the winning Alliance (must also meet >= 300 pts)!
MVP_BONUS_GOLD = 25_000
MVP_BONUS_FOOD = 15_000
MVP_BONUS_JOKER: tuple[tuple[str, int], ...] = (("M", 10), ("H", 5))
MVP_BONUS_PERKS: tuple[tuple[str, int], ...] = ()


def _compute_cycle_window(ts: int) -> tuple[str, ChestTheme, int, int]:
    """Deterministic 3-day Alliance cycle anchored to VN midnight (UTC+7)."""
    dt = datetime.datetime.fromtimestamp(ts, tz=VN_TZ)
    day_ord = dt.toordinal()
    cycle_num = day_ord // CYCLE_DAYS
    start_ord = cycle_num * CYCLE_DAYS
    start_date = datetime.date.fromordinal(start_ord)
    start_dt = datetime.datetime(start_date.year, start_date.month, start_date.day, 0, 0, 0, tzinfo=VN_TZ)
    starts_at = int(start_dt.timestamp())
    ends_at = starts_at + CYCLE_SECONDS
    theme = CHEST_THEMES[cycle_num % len(CHEST_THEMES)]
    return f"C{cycle_num}", theme, starts_at, ends_at


def get_chest_tier_for_points(total_points: int) -> ChestTierReward | None:
    best: ChestTierReward | None = None
    for t in CHEST_TIERS:
        if total_points >= t.points_needed:
            best = t
    return best


def format_chest_tier_summary(tier: ChestTierReward | None, include_victory: bool = False) -> str:
    if tier is None:
        return "Chưa đạt mốc Rương Cấp 1"
    parts = [f"+{tier.gold:,} 🪙", f"+{tier.food:,} 🍖"]
    for rar, amt in tier.joker_orbs:
        parts.append(f"+{amt} 🃏({rar})")
    for pt, amt in tier.perks:
        parts.append(f"+{amt} {PERK_SPECS[pt].emoji}{PERK_SPECS[pt].name_vi}")
    if include_victory:
        vj = " ".join(f"+{a}🃏({r})" for r, a in VICTORY_BONUS_JOKER)
        vp = " ".join(f"+{a}{PERK_SPECS[p].emoji}{PERK_SPECS[p].name_vi}" for p, a in VICTORY_BONUS_PERKS)
        parts.append(f"🏆 Thắng Bang: +{VICTORY_BONUS_GOLD:,}🪙 +{VICTORY_BONUS_FOOD:,}🍖 {vj} {vp}".strip())
    return " • ".join(parts)


async def ensure_alliances_and_cycle(
    db: aiosqlite.Connection,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Idempotently seed the 2 rival alliances, auto-settle any finished past cycles,
    and ensure the current 3-day Alliance Chest cycle exists.
    """
    ts = int(now if now is not None else time.time())
    cycle_id, theme, starts_at, ends_at = _compute_cycle_window(ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        for a in ALLIANCE_DEFS:
            await db.execute(
                """
                INSERT OR IGNORE INTO alliances (alliance_id, name_vi, emoji, motto_vi, wins)
                VALUES (?, ?, ?, ?, 0)
                """,
                (a.alliance_id, a.name_vi, a.emoji, a.motto_vi),
            )

        # Auto-settle any past cycles whose ends_at <= ts
        pcur = await db.execute(
            "SELECT cycle_id FROM alliance_cycles WHERE settled = 0 AND ends_at <= ?",
            (ts,),
        )
        for prow in await pcur.fetchall():
            cid = str(prow["cycle_id"])
            scur = await db.execute(
                "SELECT alliance_id, SUM(points) AS tot FROM alliance_scores WHERE cycle_id = ? GROUP BY alliance_id",
                (cid,),
            )
            totals = {str(r["alliance_id"]): int(r["tot"] or 0) for r in await scur.fetchall()}
            a_pts = totals.get("solar_vanguard", 0)
            b_pts = totals.get("frost_legion", 0)
            winner: str | None = None
            if a_pts > b_pts and a_pts > 0:
                winner = "solar_vanguard"
            elif b_pts > a_pts and b_pts > 0:
                winner = "frost_legion"
            await db.execute(
                "UPDATE alliance_cycles SET winner_alliance_id = ?, settled = 1 WHERE cycle_id = ?",
                (winner, cid),
            )
            if winner is not None:
                await db.execute("UPDATE alliances SET wins = wins + 1 WHERE alliance_id = ?", (winner,))

        await db.execute(
            """
            INSERT OR IGNORE INTO alliance_cycles (cycle_id, theme_id, starts_at, ends_at, winner_alliance_id, settled)
            VALUES (?, ?, ?, ?, NULL, 0)
            """,
            (cycle_id, theme.theme_id, starts_at, ends_at),
        )
        await db.execute("COMMIT")
        return {
            "cycle_id": cycle_id,
            "theme": theme,
            "starts_at": starts_at,
            "ends_at": ends_at,
            "remaining_sec": max(0, ends_at - ts),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def join_or_switch_alliance(
    db: aiosqlite.Connection,
    user_id: int,
    alliance_id: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Join one of the 2 rival alliances (enforcing 2-faction balance guard & 7-day switch cooldown)."""
    if alliance_id not in ALLIANCES_BY_ID:
        raise ValueError("Bang hội không tồn tại.")
    ts = int(now if now is not None else time.time())
    await ensure_alliances_and_cycle(db, now=ts)
    target = ALLIANCES_BY_ID[alliance_id]
    other_id = "frost_legion" if alliance_id == "solar_vanguard" else "solar_vanguard"

    await db.execute("BEGIN IMMEDIATE")
    try:
        mcur = await db.execute(
            "SELECT alliance_id, joined_at, last_switch_at FROM alliance_members WHERE user_id = ?",
            (user_id,),
        )
        mrow = await mcur.fetchone()
        is_switch = mrow is not None
        if not is_switch:
            # Enforce 24h rejoin block if the player was recently kicked from this exact Alliance
            kcur = await db.execute(
                "SELECT kicked_from_alliance, kicked_until FROM alliance_member_profiles WHERE user_id = ?",
                (user_id,),
            )
            krow = await kcur.fetchone()
            if (
                krow is not None
                and krow["kicked_from_alliance"] == alliance_id
                and int(krow["kicked_until"] or 0) > ts
            ):
                rem_sec = int(krow["kicked_until"]) - ts
                hrs, rem = divmod(rem_sec, 3600)
                mins = max(1, rem // 60)
                t_str = f"{hrs}g {mins:02d}p" if hrs > 0 else f"{mins} phút"
                raise ValueError(
                    f"🚫 Bạn vừa bị kick khỏi {target.emoji} **{target.name_vi}** — "
                    f"cần chờ **~{t_str}** nữa mới có thể xin vào lại bang này!"
                )
        if is_switch:
            if str(mrow["alliance_id"]) == alliance_id:
                raise ValueError(f"Bạn đang là thành viên của {target.emoji} **{target.name_vi}** rồi!")
            last_sw = int(mrow["last_switch_at"]) or int(mrow["joined_at"])
            cd_left = SWITCH_COOLDOWN_SEC - (ts - last_sw)
            if cd_left > 0:
                days_left = max(1, (cd_left + 86399) // 86400)
                raise ValueError(
                    f"⏳ Chống nhảy kèo: Bạn cần chờ **{days_left} ngày** nữa mới được đổi sang bang đối thủ!"
                )

        # Fair 2-faction balance guard (keep ~6 vs 7 on a 13-player server)
        ccur = await db.execute(
            "SELECT alliance_id, COUNT(*) AS cnt FROM alliance_members GROUP BY alliance_id"
        )
        counts = {str(r["alliance_id"]): int(r["cnt"]) for r in await ccur.fetchall()}
        target_cnt = counts.get(alliance_id, 0)
        other_cnt = counts.get(other_id, 0)
        if is_switch:
            # Switching subtracts 1 from other_id and adds 1 to alliance_id
            projected_diff = (target_cnt + 1) - max(0, other_cnt - 1)
        else:
            projected_diff = (target_cnt + 1) - other_cnt
        if projected_diff > BALANCE_MAX_LEAD:
            other_def = ALLIANCES_BY_ID[other_id]
            raise ValueError(
                f"⚖️ **Cân Bằng 2 Bang Hội:** {target.emoji} **{target.name_vi}** đang đông hơn ({target_cnt} vs {other_cnt})! "
                f"Hãy gia nhập {other_def.emoji} **{other_def.name_vi}** để giữ thế cân bằng cạnh tranh (lệch tối đa 1 người)!"
            )

        assigned_role = "leader" if target_cnt == 0 else "member"
        if is_switch:
            await db.execute("DELETE FROM guild_mine_garrisons WHERE user_id = ?", (user_id,))
            await db.execute(
                "UPDATE alliance_members SET alliance_id = ?, last_switch_at = ? WHERE user_id = ?",
                (alliance_id, ts, user_id),
            )
            await db.execute(
                """
                INSERT INTO alliance_member_profiles (user_id, role, total_points, updated_at)
                VALUES (?, ?, 0, ?)
                ON CONFLICT(user_id) DO UPDATE SET role = excluded.role, updated_at = excluded.updated_at
                """,
                (user_id, assigned_role, ts),
            )
        else:
            await db.execute(
                "INSERT INTO alliance_members (user_id, alliance_id, joined_at, last_switch_at) VALUES (?, ?, ?, 0)",
                (user_id, alliance_id, ts),
            )
            await db.execute(
                """
                INSERT INTO alliance_member_profiles (user_id, role, total_points, updated_at)
                VALUES (?, ?, 0, ?)
                ON CONFLICT(user_id) DO UPDATE SET role = excluded.role, updated_at = excluded.updated_at
                """,
                (user_id, assigned_role, ts),
            )
        await db.execute("COMMIT")
        return {
            "alliance_id": alliance_id,
            "name_vi": target.name_vi,
            "emoji": target.emoji,
            "switched": is_switch,
            "assigned_role": assigned_role,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def record_alliance_action(
    db: aiosqlite.Connection,
    user_id: int,
    action_type: str,
    amount: int = 1,
    rarity: str | None = None,
    opponent_user_id: int | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Credit points to the player's Alliance if `action_type` matches the active 3-day Chest theme.
    - For `arena_win`: ONLY real PvP victories against a member of the rival Alliance grant points (+18đ).
      Bot Arena (`opponent_user_id is None`), freelance players without an alliance, and same-alliance teammates
      all grant 0 Alliance points!
    """
    if amount <= 0:
        return {"credited": False, "points_added": 0}
    ts = int(now if now is not None else time.time())
    cyc = await ensure_alliances_and_cycle(db, now=ts)
    theme: ChestTheme = cyc["theme"]
    if theme.theme_id != action_type:
        return {"credited": False, "points_added": 0}

    mcur = await db.execute("SELECT alliance_id FROM alliance_members WHERE user_id = ?", (user_id,))
    mrow = await mcur.fetchone()
    if mrow is None:
        return {"credited": False, "points_added": 0}
    alliance_id = str(mrow["alliance_id"])

    rival_bonus = False
    if action_type == "arena_win":
        if opponent_user_id is None:
            return {"credited": False, "points_added": 0, "non_rival_arena": True}
        ocur = await db.execute("SELECT alliance_id FROM alliance_members WHERE user_id = ?", (opponent_user_id,))
        orow = await ocur.fetchone()
        if orow is None:
            return {"credited": False, "points_added": 0, "non_rival_arena": True}
        opp_aid = str(orow["alliance_id"])
        if opp_aid == alliance_id:
            return {"credited": False, "points_added": 0, "same_alliance_spar": True}
        rival_bonus = True

    if action_type == "hatch":
        if rarity in ("L", "M", "H"):
            per_pts = 40
        elif rarity == "E":
            per_pts = 25
        else:
            per_pts = 15
        pts = per_pts * int(amount)
    else:
        pts = theme.points_per_action * int(amount)

    await db.execute("BEGIN IMMEDIATE")
    try:
        await db.execute(
            """
            INSERT INTO alliance_scores (cycle_id, alliance_id, user_id, points, claimed_chest)
            VALUES (?, ?, ?, ?, 0)
            ON CONFLICT(cycle_id, user_id) DO UPDATE SET
                points = points + excluded.points,
                alliance_id = excluded.alliance_id
            """,
            (cyc["cycle_id"], alliance_id, user_id, pts),
        )
        await db.execute(
            """
            INSERT INTO alliance_member_profiles (user_id, role, total_points, updated_at)
            VALUES (?, 'member', ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                total_points = total_points + excluded.total_points,
                updated_at = excluded.updated_at
            """,
            (user_id, pts, ts),
        )
        await db.execute(
            """
            INSERT INTO alliance_meta (alliance_id, notice_vi, total_xp, boss_energy, xp_reset_v2, updated_by, updated_at)
            VALUES (?, ?, ?, ?, 1, NULL, ?)
            ON CONFLICT(alliance_id) DO UPDATE SET
                total_xp = total_xp + excluded.total_xp,
                boss_energy = boss_energy + excluded.boss_energy,
                updated_at = excluded.updated_at
            """,
            (alliance_id, ALLIANCES_BY_ID[alliance_id].motto_vi, pts, max(1, pts // 4), ts),
        )
        await db.execute("COMMIT")
        adef = ALLIANCES_BY_ID[alliance_id]
        return {
            "credited": True,
            "cycle_id": cyc["cycle_id"],
            "alliance_id": alliance_id,
            "alliance_name": adef.name_vi,
            "alliance_emoji": adef.emoji,
            "points_added": pts,
            "rival_bonus": rival_bonus,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


def format_alliance_credit_note(res: dict[str, Any]) -> str:
    if not res:
        return ""
    if res.get("same_alliance_spar"):
        return " • 🤝 *(Giao hữu cùng Bang — không cộng điểm Bang)*"
    if res.get("non_rival_arena"):
        return " • ⚔️ *(Chỉ thắng **Bang đối thủ** mới cộng điểm Bang)*"
    if not res.get("credited") or int(res.get("points_added", 0)) <= 0:
        return ""
    r_tag = " *(Thắng Bang Đối Thủ!)*" if res.get("rival_bonus") else ""
    return f" • {res['alliance_emoji']} **+{res['points_added']}đ {res['alliance_name']}**{r_tag}"


async def get_alliance_hub_snapshot(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Load complete 2-Alliance rivalry dashboard: both factions, live 3-day scores, members, & claimable chest."""
    ts = int(now if now is not None else time.time())
    cyc = await ensure_alliances_and_cycle(db, now=ts)
    cid = cyc["cycle_id"]

    # Alliance win counts
    acur = await db.execute("SELECT alliance_id, wins FROM alliances")
    wins_map = {str(r["alliance_id"]): int(r["wins"]) for r in await acur.fetchall()}

    # Player membership
    mcur = await db.execute("SELECT alliance_id, joined_at, last_switch_at FROM alliance_members WHERE user_id = ?", (user_id,))
    mrow = await mcur.fetchone()
    my_alliance_id = str(mrow["alliance_id"]) if mrow is not None else None

    # Members + current cycle points per alliance
    factions: dict[str, dict[str, Any]] = {}
    for adef in ALLIANCE_DEFS:
        aid = adef.alliance_id
        mem_cur = await db.execute(
            """
            SELECT m.user_id, p.username, COALESCE(s.points, 0) AS pts
            FROM alliance_members m
            JOIN players p ON p.user_id = m.user_id
            LEFT JOIN alliance_scores s ON s.cycle_id = ? AND s.user_id = m.user_id
            WHERE m.alliance_id = ?
            ORDER BY pts DESC, m.joined_at ASC
            """,
            (cid, aid),
        )
        members = [dict(r) for r in await mem_cur.fetchall()]
        # Sum all points logged for this alliance in current cycle (includes switched members' historical points)
        tcur = await db.execute(
            "SELECT COALESCE(SUM(points), 0) FROM alliance_scores WHERE cycle_id = ? AND alliance_id = ?",
            (cid, aid),
        )
        total_pts = int((await tcur.fetchone())[0] or 0)
        cur_tier = get_chest_tier_for_points(total_pts)
        next_tier = next((t for t in CHEST_TIERS if total_pts < t.points_needed), None)
        factions[aid] = {
            "spec": adef,
            "wins": wins_map.get(aid, 0),
            "member_count": len(members),
            "members": members,
            "total_points": total_pts,
            "current_tier": cur_tier,
            "next_tier": next_tier,
        }

    # Check if player has an unclaimed settled past cycle chest!
    claimable_cycle: dict[str, Any] | None = None
    ccur = await db.execute(
        """
        SELECT s.cycle_id, s.alliance_id, s.points, c.theme_id, c.winner_alliance_id
        FROM alliance_scores s
        JOIN alliance_cycles c ON c.cycle_id = s.cycle_id
        WHERE s.user_id = ? AND s.claimed_chest = 0 AND c.settled = 1 AND s.points >= ?
        ORDER BY c.ends_at DESC
        LIMIT 1
        """,
        (user_id, MIN_PERSONAL_POINTS_FOR_CHEST),
    )
    crow = await ccur.fetchone()
    if crow is not None:
        past_cid = str(crow["cycle_id"])
        past_aid = str(crow["alliance_id"])
        tot_cur = await db.execute(
            "SELECT COALESCE(SUM(points), 0) FROM alliance_scores WHERE cycle_id = ? AND alliance_id = ?",
            (past_cid, past_aid),
        )
        past_total = int((await tot_cur.fetchone())[0] or 0)
        past_tier = get_chest_tier_for_points(past_total)
        won = (crow["winner_alliance_id"] == past_aid)
        mvp_cur = await db.execute(
            "SELECT MAX(points) FROM alliance_scores WHERE cycle_id = ? AND alliance_id = ?",
            (past_cid, past_aid),
        )
        max_pts = int((await mvp_cur.fetchone())[0] or 0)
        is_mvp = bool(won and max_pts >= MIN_PERSONAL_POINTS_FOR_CHEST and int(crow["points"]) == max_pts)
        if past_tier is not None or won:
            claimable_cycle = {
                "cycle_id": past_cid,
                "alliance_id": past_aid,
                "personal_points": int(crow["points"]),
                "alliance_total": past_total,
                "tier": past_tier,
                "won_rivalry": won,
                "is_mvp": is_mvp,
                "theme": THEMES_BY_ID.get(str(crow["theme_id"])),
            }

    return {
        "cycle": cyc,
        "my_alliance_id": my_alliance_id,
        "factions": factions,
        "claimable_cycle": claimable_cycle,
    }


async def claim_alliance_chest(
    db: aiosqlite.Connection,
    user_id: int,
    cycle_id: str | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """Atomically claim a settled 3-day Alliance Chest (+ Head-to-Head Victory Bonus if player's faction won!)."""
    ts = int(now if now is not None else time.time())
    await ensure_alliances_and_cycle(db, now=ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        if cycle_id is not None:
            cur = await db.execute(
                """
                SELECT s.cycle_id, s.alliance_id, s.points, s.claimed_chest, c.settled, c.winner_alliance_id
                FROM alliance_scores s
                JOIN alliance_cycles c ON c.cycle_id = s.cycle_id
                WHERE s.cycle_id = ? AND s.user_id = ?
                """,
                (cycle_id, user_id),
            )
        else:
            cur = await db.execute(
                """
                SELECT s.cycle_id, s.alliance_id, s.points, s.claimed_chest, c.settled, c.winner_alliance_id
                FROM alliance_scores s
                JOIN alliance_cycles c ON c.cycle_id = s.cycle_id
                WHERE s.user_id = ? AND s.claimed_chest = 0 AND c.settled = 1
                ORDER BY c.ends_at DESC
                LIMIT 1
                """,
                (user_id,),
            )
        row = await cur.fetchone()
        if row is None:
            raise ValueError("Chưa có Rương Bang Hội nào từ chu kỳ đã kết thúc để nhận!")
        if not bool(row["settled"]):
            raise ValueError("Chu kỳ Bang Hội 3 ngày này vẫn đang diễn ra — chờ hết giờ để mở Rương nhé!")
        if bool(row["claimed_chest"]):
            raise ValueError("Bạn đã nhận Rương Bang Hội của chu kỳ này rồi!")
        if int(row["points"]) < MIN_PERSONAL_POINTS_FOR_CHEST:
            raise ValueError(
                f"Bạn cần đóng góp tối thiểu **{MIN_PERSONAL_POINTS_FOR_CHEST} điểm** trong chu kỳ để mở Rương Bang Hội!"
            )

        cid = str(row["cycle_id"])
        aid = str(row["alliance_id"])
        tcur = await db.execute(
            "SELECT COALESCE(SUM(points), 0) FROM alliance_scores WHERE cycle_id = ? AND alliance_id = ?",
            (cid, aid),
        )
        total_pts = int((await tcur.fetchone())[0] or 0)
        tier = get_chest_tier_for_points(total_pts)
        won = (row["winner_alliance_id"] == aid)
        if tier is None and not won:
            raise ValueError(f"Bang hội của bạn chưa đạt mốc Rương Cấp 1 ({CHEST_TIERS[0].points_needed} điểm) ở chu kỳ {cid}.")

        mvp_cur = await db.execute(
            "SELECT MAX(points) FROM alliance_scores WHERE cycle_id = ? AND alliance_id = ?",
            (cid, aid),
        )
        max_pts = int((await mvp_cur.fetchone())[0] or 0)
        is_mvp = bool(won and max_pts >= MIN_PERSONAL_POINTS_FOR_CHEST and int(row["points"]) == max_pts)

        upd = await db.execute(
            "UPDATE alliance_scores SET claimed_chest = 1 WHERE cycle_id = ? AND user_id = ? AND claimed_chest = 0",
            (cid, user_id),
        )
        if upd.rowcount != 1:
            raise ValueError("Rương Bang Hội này đã được nhận trước đó.")

        gold = (tier.gold if tier else 0) + (VICTORY_BONUS_GOLD if won else 0) + (MVP_BONUS_GOLD if is_mvp else 0)
        food = (tier.food if tier else 0) + (VICTORY_BONUS_FOOD if won else 0) + (MVP_BONUS_FOOD if is_mvp else 0)
        jokers: dict[str, int] = {}
        perks: dict[str, int] = {}
        if tier:
            for r, a in tier.joker_orbs:
                jokers[r] = jokers.get(r, 0) + a
            for p, a in tier.perks:
                perks[p] = perks.get(p, 0) + a
        if won:
            for r, a in VICTORY_BONUS_JOKER:
                jokers[r] = jokers.get(r, 0) + a
            for p, a in VICTORY_BONUS_PERKS:
                perks[p] = perks.get(p, 0) + a
        if is_mvp:
            for r, a in MVP_BONUS_JOKER:
                jokers[r] = jokers.get(r, 0) + a
            for p, a in MVP_BONUS_PERKS:
                perks[p] = perks.get(p, 0) + a

        ref = f"ally_chest:{cid}:{user_id}"
        if gold > 0:
            await mutate_currency_in_tx(db, user_id, "gold", gold, reason=ref, ref_id=f"{ref}:g", ts=ts)
        if food > 0:
            await mutate_currency_in_tx(db, user_id, "food", food, reason=ref, ref_id=f"{ref}:f", ts=ts)
        for rar, amt in jokers.items():
            await grant_joker_orbs_in_tx(db, user_id, rar, amt)
        for ptype, amt in perks.items():
            await grant_perk_in_tx(db, user_id, ptype, amt)

        await db.execute("COMMIT")
        adef = ALLIANCES_BY_ID[aid]
        return {
            "cycle_id": cid,
            "alliance_id": aid,
            "alliance_name": adef.name_vi,
            "alliance_emoji": adef.emoji,
            "tier": tier.tier if tier else 0,
            "won_rivalry": won,
            "is_mvp": is_mvp,
            "gold_reward": gold,
            "food_reward": food,
            "joker_rewards": jokers,
            "perk_rewards": perks,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
