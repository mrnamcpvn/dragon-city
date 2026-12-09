from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import aiosqlite

from bot.engine.alliance_engine import (
    ALLIANCE_DEFS,
    ALLIANCES_BY_ID,
    CHEST_TIERS,
    ensure_alliances_and_cycle,
    get_chest_tier_for_points,
)
from bot.engine.catalog import GameCatalog


@dataclass(frozen=True)
class RoleSpec:
    code: str
    name_vi: str
    emoji: str
    rank_order: int     # Higher = more authority (leader=4, co_leader=3, elder=2, member=1)
    max_per_alliance: int | None


ROLE_SPECS: dict[str, RoleSpec] = {
    "leader": RoleSpec("leader", "Bang Chủ", "👑", 4, 1),
    "co_leader": RoleSpec("co_leader", "Bang Phó", "⚔️", 3, 2),
    "elder": RoleSpec("elder", "Trưởng Lão", "🛡️", 2, 2),
    "member": RoleSpec("member", "Thành Viên", "🐉", 1, None),
}
ROLE_LADDER: tuple[str, ...] = ("member", "elder", "co_leader", "leader")

# Alliance Level XP thresholds (Lv.1 -> Lv.10, ~48-55 days for a 6-member active guild)
ALLIANCE_LEVEL_XP: tuple[int, ...] = (0, 2_000, 5_000, 9_500, 15_500, 23_000, 32_000, 42_500, 53_500, 65_000)


def calc_alliance_level(total_xp: int) -> tuple[int, int, int | None]:
    """Return (level 1..10, xp_in_level_or_total, next_level_xp_threshold_or_None)."""
    xp = max(0, int(total_xp))
    lv = 1
    for idx, req in enumerate(ALLIANCE_LEVEL_XP, start=1):
        if xp >= req:
            lv = idx
    next_req = ALLIANCE_LEVEL_XP[lv] if lv < len(ALLIANCE_LEVEL_XP) else None
    return lv, xp, next_req


async def ensure_alliance_leaders(
    db: aiosqlite.Connection,
    now: int | None = None,
) -> None:
    """
    Guarantee every non-empty Alliance has exactly 1 Bang Chủ (`leader`) and a `alliance_meta` row.
    Automatically promotes the highest-ranked / earliest-joined member if no leader exists.
    Safe & idempotent on existing production DBs!
    """
    ts = int(now if now is not None else time.time())
    await ensure_alliances_and_cycle(db, now=ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        for adef in ALLIANCE_DEFS:
            aid = adef.alliance_id
            # Seed alliance_meta row cleanly at Lv.1 (0 XP) without overwriting after v2 reset
            await db.execute(
                """
                INSERT OR IGNORE INTO alliance_meta (alliance_id, notice_vi, total_xp, xp_reset_v2, updated_by, updated_at)
                VALUES (?, ?, 0, 1, NULL, ?)
                """,
                (aid, adef.motto_vi, ts),
            )

            # Ensure all current members have a profile row with backfilled lifetime points
            mcur = await db.execute(
                """
                SELECT m.user_id, m.joined_at,
                       COALESCE(p.role, '') AS role,
                       (SELECT COALESCE(SUM(s.points), 0) FROM alliance_scores s WHERE s.user_id = m.user_id) AS hist_pts
                FROM alliance_members m
                LEFT JOIN alliance_member_profiles p ON p.user_id = m.user_id
                WHERE m.alliance_id = ?
                ORDER BY m.joined_at ASC
                """,
                (aid,),
            )
            members = [dict(r) for r in await mcur.fetchall()]
            if not members:
                continue

            for m in members:
                uid = int(m["user_id"])
                hpts = int(m["hist_pts"] or 0)
                if not m["role"]:
                    await db.execute(
                        """
                        INSERT OR IGNORE INTO alliance_member_profiles (user_id, role, total_points, updated_at)
                        VALUES (?, 'member', ?, ?)
                        """,
                        (uid, hpts, ts),
                    )
                    m["role"] = "member"
                else:
                    await db.execute(
                        "UPDATE alliance_member_profiles SET total_points = MAX(total_points, ?) WHERE user_id = ?",
                        (hpts, uid),
                    )

            leaders = [m for m in members if m["role"] == "leader"]
            if not leaders:
                # Crown highest-ranked (co_leader > elder > member), tie-break by earliest joined_at
                members.sort(
                    key=lambda x: (-ROLE_SPECS.get(x["role"], ROLE_SPECS["member"]).rank_order, int(x["joined_at"]))
                )
                chosen_uid = int(members[0]["user_id"])
                await db.execute(
                    "UPDATE alliance_member_profiles SET role = 'leader', updated_at = ? WHERE user_id = ?",
                    (ts, chosen_uid),
                )
        await db.execute("COMMIT")
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_member_role(db: aiosqlite.Connection, user_id: int) -> tuple[str | None, str]:
    """Return (alliance_id_or_None, role_code) for `user_id`."""
    cur = await db.execute(
        """
        SELECT m.alliance_id, COALESCE(p.role, 'member') AS role
        FROM alliance_members m
        LEFT JOIN alliance_member_profiles p ON p.user_id = m.user_id
        WHERE m.user_id = ?
        """,
        (user_id,),
    )
    row = await cur.fetchone()
    if row is None:
        return None, "member"
    return str(row["alliance_id"]), str(row["role"])


async def set_member_role(
    db: aiosqlite.Connection,
    actor_id: int,
    target_id: int,
    new_role: str,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Promote, demote, or transfer leadership inside an Alliance with strict RBAC:
    - Bang Chủ (`leader`): can set any member to `co_leader`, `elder`, `member`, or transfer `leader`!
    - Bang Phó (`co_leader`): can only promote/demote `member` <-> `elder`!
    """
    if new_role not in ROLE_SPECS:
        raise ValueError(f"Chức vụ không hợp lệ: {new_role}")
    if actor_id == target_id:
        raise ValueError("Bạn không thể tự thay đổi chức vụ của chính mình!")
    ts = int(now if now is not None else time.time())
    await ensure_alliance_leaders(db, now=ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        a_aid, a_role = await get_member_role(db, actor_id)
        t_aid, t_role = await get_member_role(db, target_id)
        if a_aid is None:
            raise ValueError("Bạn chưa gia nhập Bang Hội nào.")
        if t_aid != a_aid:
            raise ValueError("Người chơi này không thuộc cùng Bang Hội với bạn!")
        if t_role == new_role:
            raise ValueError(f"Thành viên này đã giữ chức **{ROLE_SPECS[new_role].name_vi}** rồi!")

        if a_role == "leader":
            pass
        elif a_role == "co_leader":
            if t_role in ("leader", "co_leader") or new_role in ("leader", "co_leader"):
                raise ValueError("⚔️ **Bang Phó** chỉ có quyền bổ nhiệm hoặc giáng chức **Trưởng Lão ↔ Thành Viên**!")
        else:
            raise ValueError("🚫 Chỉ **👑 Bang Chủ** hoặc **⚔️ Bang Phó** mới có quyền quản lý chức vụ!")

        # Enforce max slot cap for co_leader / elder
        spec = ROLE_SPECS[new_role]
        if spec.max_per_alliance is not None and new_role != "leader":
            cnt_cur = await db.execute(
                """
                SELECT COUNT(*) FROM alliance_members m
                JOIN alliance_member_profiles p ON p.user_id = m.user_id
                WHERE m.alliance_id = ? AND p.role = ?
                """,
                (a_aid, new_role),
            )
            cur_cnt = int((await cnt_cur.fetchone())[0] or 0)
            if cur_cnt >= spec.max_per_alliance:
                raise ValueError(
                    f"Bang đã đủ tối đa **{spec.max_per_alliance} {spec.emoji} {spec.name_vi}**! "
                    "Hãy giáng chức 1 người trước khi bổ nhiệm người mới."
                )

        if new_role == "leader":
            # Leadership transfer: old leader becomes co_leader (or elder if co_leaders already full)
            await db.execute(
                "UPDATE alliance_member_profiles SET role = 'co_leader', updated_at = ? WHERE user_id = ?",
                (ts, actor_id),
            )
            await db.execute(
                "UPDATE alliance_member_profiles SET role = 'leader', updated_at = ? WHERE user_id = ?",
                (ts, target_id),
            )
        else:
            await db.execute(
                "UPDATE alliance_member_profiles SET role = ?, updated_at = ? WHERE user_id = ?",
                (new_role, ts, target_id),
            )

        u_cur = await db.execute("SELECT username FROM players WHERE user_id = ?", (target_id,))
        urow = await u_cur.fetchone()
        t_name = urow["username"] if urow else f"Player {target_id}"
        await db.execute("COMMIT")
        return {
            "alliance_id": a_aid,
            "target_id": target_id,
            "target_name": t_name,
            "old_role": t_role,
            "new_role": new_role,
            "transferred_leadership": (new_role == "leader"),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def update_alliance_notice(
    db: aiosqlite.Connection,
    actor_id: int,
    notice_vi: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Allow Bang Chủ or Bang Phó to update their Alliance's custom banner notice/motto."""
    clean = " ".join((notice_vi or "").strip().split())
    if not clean:
        raise ValueError("Nội dung Thông Báo Bang không được để trống!")
    if len(clean) > 160:
        raise ValueError("Thông Báo Bang tối đa 160 ký tự.")
    ts = int(now if now is not None else time.time())
    await ensure_alliance_leaders(db, now=ts)

    a_aid, a_role = await get_member_role(db, actor_id)
    if a_aid is None:
        raise ValueError("Bạn chưa gia nhập Bang Hội nào.")
    if a_role not in ("leader", "co_leader"):
        raise ValueError("🚫 Chỉ **👑 Bang Chủ** hoặc **⚔️ Bang Phó** mới được sửa Thông Báo Bang!")

    await db.execute("BEGIN IMMEDIATE")
    try:
        await db.execute(
            "UPDATE alliance_meta SET notice_vi = ?, updated_by = ?, updated_at = ? WHERE alliance_id = ?",
            (clean, actor_id, ts, a_aid),
        )
        await db.execute("COMMIT")
        adef = ALLIANCES_BY_ID[a_aid]
        return {
            "alliance_id": a_aid,
            "alliance_name": adef.name_vi,
            "alliance_emoji": adef.emoji,
            "notice_vi": clean,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


KICK_REJOIN_COOLDOWN_SEC = 24 * 3600  # Bị kick khỏi Bang -> chờ 24h mới được vào lại chính Bang đó


async def kick_alliance_member(
    db: aiosqlite.Connection,
    actor_id: int,
    target_id: int,
    reason: str | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """Kick a lower-ranked member from the Alliance (Bang Chủ: all below; Bang Phó: Trưởng Lão & Thành Viên)."""
    if actor_id == target_id:
        raise ValueError("Không thể tự kick chính mình — hãy dùng nút **🚪 Rời Bang**!")
    ts = int(now if now is not None else time.time())
    await ensure_alliance_leaders(db, now=ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        a_aid, a_role = await get_member_role(db, actor_id)
        t_aid, t_role = await get_member_role(db, target_id)
        if a_aid is None or t_aid != a_aid:
            raise ValueError("Người chơi này không thuộc cùng Bang Hội với bạn.")
        if a_role == "leader":
            if t_role == "leader":
                raise ValueError("Không thể kick Bang Chủ.")
        elif a_role == "co_leader":
            if t_role not in ("member", "elder"):
                raise ValueError("⚔️ **Bang Phó** chỉ có thể kick **🛡️ Trưởng Lão** hoặc **🐉 Thành Viên**!")
        else:
            raise ValueError("🚫 Chỉ **👑 Bang Chủ** hoặc **⚔️ Bang Phó** mới có quyền kick thành viên khỏi bang!")

        u_cur = await db.execute("SELECT username FROM players WHERE user_id = ?", (target_id,))
        urow = await u_cur.fetchone()
        t_name = urow["username"] if urow else f"Player {target_id}"
        au_cur = await db.execute("SELECT username FROM players WHERE user_id = ?", (actor_id,))
        aurow = await au_cur.fetchone()
        a_name = aurow["username"] if aurow else f"Player {actor_id}"

        kicked_until = ts + KICK_REJOIN_COOLDOWN_SEC
        await db.execute("DELETE FROM guild_mine_garrisons WHERE user_id = ?", (target_id,))
        await db.execute("DELETE FROM alliance_members WHERE user_id = ?", (target_id,))
        await db.execute(
            """
            INSERT INTO alliance_member_profiles (user_id, role, total_points, kicked_from_alliance, kicked_until, updated_at)
            VALUES (?, 'member', 0, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                role = 'member',
                kicked_from_alliance = excluded.kicked_from_alliance,
                kicked_until = excluded.kicked_until,
                updated_at = excluded.updated_at
            """,
            (target_id, a_aid, kicked_until, ts),
        )
        await db.execute("COMMIT")
        adef = ALLIANCES_BY_ID[a_aid]
        clean_reason = " ".join((reason or "").strip().split())[:120]
        return {
            "alliance_id": a_aid,
            "alliance_name": adef.name_vi,
            "alliance_emoji": adef.emoji,
            "actor_id": actor_id,
            "actor_name": a_name,
            "actor_role": a_role,
            "target_id": target_id,
            "target_name": t_name,
            "target_old_role": t_role,
            "reason": clean_reason,
            "kicked_until": kicked_until,
            "rejoin_cooldown_hours": KICK_REJOIN_COOLDOWN_SEC // 3600,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def leave_alliance(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Leave current Alliance; if Bang Chủ leaves, auto-transfers leadership to highest-ranked remaining member."""
    ts = int(now if now is not None else time.time())
    await ensure_alliance_leaders(db, now=ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        aid, role = await get_member_role(db, user_id)
        if aid is None:
            raise ValueError("Bạn chưa tham gia Bang Hội nào.")
        await db.execute("DELETE FROM guild_mine_garrisons WHERE user_id = ?", (user_id,))
        await db.execute("DELETE FROM alliance_members WHERE user_id = ?", (user_id,))
        await db.execute(
            "UPDATE alliance_member_profiles SET role = 'member', updated_at = ? WHERE user_id = ?",
            (ts, user_id),
        )
        await db.execute("COMMIT")
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise

    # Auto-succeed new leader if the leader just left
    if role == "leader":
        await ensure_alliance_leaders(db, now=ts)
    adef = ALLIANCES_BY_ID[aid]
    return {"alliance_id": aid, "alliance_name": adef.name_vi, "alliance_emoji": adef.emoji, "was_leader": role == "leader"}


async def admin_assign_alliance_member(
    db: aiosqlite.Connection,
    target_id: int,
    alliance_id: str,
    role: str | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Admin override: add, move, set role, or remove (`alliance_id='none'`) any player across Alliances.
    Bypasses 2-faction balance guard, 7-day switch cooldown, and 24h kick rejoin block.
    """
    if alliance_id != "none" and alliance_id not in ALLIANCES_BY_ID:
        raise ValueError("Bang hội không hợp lệ (chọn Hỏa Diệm Hội, Băng Nguyệt Hội hoặc Gỡ khỏi Bang).")
    if role is not None and role not in ROLE_SPECS:
        raise ValueError(f"Chức vụ không hợp lệ: {role}")

    ts = int(now if now is not None else time.time())
    await ensure_alliances_and_cycle(db, now=ts)
    await ensure_alliance_leaders(db, now=ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        old_aid, old_role = await get_member_role(db, target_id)
        u_cur = await db.execute("SELECT username FROM players WHERE user_id = ?", (target_id,))
        urow = await u_cur.fetchone()
        t_name = urow["username"] if urow else f"Player {target_id}"

        if alliance_id == "none":
            await db.execute("DELETE FROM guild_mine_garrisons WHERE user_id = ?", (target_id,))
            await db.execute("DELETE FROM alliance_members WHERE user_id = ?", (target_id,))
            await db.execute(
                """
                INSERT INTO alliance_member_profiles (user_id, role, total_points, kicked_from_alliance, kicked_until, updated_at)
                VALUES (?, 'member', 0, NULL, 0, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    role = 'member',
                    kicked_from_alliance = NULL,
                    kicked_until = 0,
                    updated_at = excluded.updated_at
                """,
                (target_id, ts),
            )
            await db.execute("COMMIT")
            await ensure_alliance_leaders(db, now=ts)
            return {
                "action": "removed",
                "target_id": target_id,
                "target_name": t_name,
                "old_alliance_id": old_aid,
                "alliance_id": None,
                "alliance_name": "Không thuộc Bang nào",
                "alliance_emoji": "🚪",
                "role": "member",
            }

        target_role = role if role is not None else (old_role if old_aid == alliance_id else "member")
        if target_role == "leader":
            # Demote current leader of target alliance to co_leader before crowning new leader
            await db.execute(
                """
                UPDATE alliance_member_profiles
                SET role = 'co_leader', updated_at = ?
                WHERE role = 'leader'
                  AND user_id != ?
                  AND user_id IN (SELECT user_id FROM alliance_members WHERE alliance_id = ?)
                """,
                (ts, target_id, alliance_id),
            )

        if old_aid is not None and old_aid != alliance_id:
            await db.execute("DELETE FROM guild_mine_garrisons WHERE user_id = ?", (target_id,))
        await db.execute(
            """
            INSERT INTO alliance_members (user_id, alliance_id, joined_at, last_switch_at)
            VALUES (?, ?, ?, 0)
            ON CONFLICT(user_id) DO UPDATE SET
                alliance_id = excluded.alliance_id,
                joined_at = CASE WHEN alliance_members.alliance_id != excluded.alliance_id THEN excluded.joined_at ELSE alliance_members.joined_at END,
                last_switch_at = 0
            """,
            (target_id, alliance_id, ts),
        )
        await db.execute(
            """
            INSERT INTO alliance_member_profiles (user_id, role, total_points, kicked_from_alliance, kicked_until, updated_at)
            VALUES (?, ?, 0, NULL, 0, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                role = excluded.role,
                kicked_from_alliance = NULL,
                kicked_until = 0,
                updated_at = excluded.updated_at
            """,
            (target_id, target_role, ts),
        )
        await db.execute("COMMIT")
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise

    await ensure_alliance_leaders(db, now=ts)
    _, final_role = await get_member_role(db, target_id)
    adef = ALLIANCES_BY_ID[alliance_id]
    action = "updated" if old_aid == alliance_id else ("moved" if old_aid is not None else "added")
    return {
        "action": action,
        "target_id": target_id,
        "target_name": t_name,
        "old_alliance_id": old_aid,
        "alliance_id": alliance_id,
        "alliance_name": adef.name_vi,
        "alliance_emoji": adef.emoji,
        "role": final_role,
    }


async def get_alliance_room_snapshot(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    alliance_id: str,
    viewer_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Load the full dedicated room view for a single Alliance (Level, Notice, Hierarchy, Member CP & Contributions)."""
    if alliance_id not in ALLIANCES_BY_ID:
        raise ValueError(f"Bang hội không tồn tại: {alliance_id}")
    ts = int(now if now is not None else time.time())
    await ensure_alliance_leaders(db, now=ts)
    cyc = await ensure_alliances_and_cycle(db, now=ts)
    cid = cyc["cycle_id"]
    adef = ALLIANCES_BY_ID[alliance_id]

    acur = await db.execute("SELECT wins FROM alliances WHERE alliance_id = ?", (alliance_id,))
    wins = int((await acur.fetchone())["wins"])

    mcur = await db.execute(
        "SELECT notice_vi, total_xp, guild_fund, boss_energy, boss_aura_until FROM alliance_meta WHERE alliance_id = ?",
        (alliance_id,),
    )
    mrow = await mcur.fetchone()
    notice_vi = str(mrow["notice_vi"]) if mrow and mrow["notice_vi"] else adef.motto_vi
    total_xp = int(mrow["total_xp"]) if mrow else 0
    guild_fund = int(mrow["guild_fund"] or 0) if mrow else 0
    boss_energy = int(mrow["boss_energy"] or 0) if mrow else 0
    boss_aura_active = bool(mrow and int(mrow["boss_aura_until"] or 0) > ts)
    level, xp, next_xp = calc_alliance_level(total_xp)

    sk_cur = await db.execute("SELECT skill_id, level FROM guild_skills WHERE alliance_id = ?", (alliance_id,))
    skill_levels = {str(r["skill_id"]): int(r["level"]) for r in await sk_cur.fetchall()}
    mn_cur = await db.execute("SELECT COUNT(*) FROM guild_mines WHERE owner_alliance_id = ?", (alliance_id,))
    owned_mines = int((await mn_cur.fetchone())[0] or 0)
    bs_cur = await db.execute("SELECT tier, status, current_hp, max_hp FROM guild_boss_state WHERE alliance_id = ?", (alliance_id,))
    bs_row = await bs_cur.fetchone()
    boss_info = (
        {
            "tier": int(bs_row["tier"]),
            "status": str(bs_row["status"]),
            "current_hp": int(bs_row["current_hp"]),
            "max_hp": int(bs_row["max_hp"]),
        }
        if bs_row
        else {"tier": 1, "status": "IDLE", "current_hp": 180_000, "max_hp": 180_000}
    )

    # Current cycle points for this alliance & rival alliance
    tcur = await db.execute(
        "SELECT alliance_id, COALESCE(SUM(points), 0) AS tot FROM alliance_scores WHERE cycle_id = ? GROUP BY alliance_id",
        (cid,),
    )
    cyc_totals = {str(r["alliance_id"]): int(r["tot"] or 0) for r in await tcur.fetchall()}
    my_cyc_pts = cyc_totals.get(alliance_id, 0)
    other_id = "frost_legion" if alliance_id == "solar_vanguard" else "solar_vanguard"
    rival_cyc_pts = cyc_totals.get(other_id, 0)

    # Load members with role, cycle points, lifetime points, and top-3 dragon CP
    mem_cur = await db.execute(
        """
        SELECT m.user_id, p.username, m.joined_at,
               COALESCE(pr.role, 'member') AS role,
               COALESCE(pr.total_points, 0) AS lifetime_pts,
               COALESCE(s.points, 0) AS cycle_pts
        FROM alliance_members m
        JOIN players p ON p.user_id = m.user_id
        LEFT JOIN alliance_member_profiles pr ON pr.user_id = m.user_id
        LEFT JOIN alliance_scores s ON s.cycle_id = ? AND s.user_id = m.user_id
        WHERE m.alliance_id = ?
        """,
        (cid, alliance_id),
    )
    members_raw = [dict(r) for r in await mem_cur.fetchall()]

    from bot.engine.dragon_engine import calc_dragon_power, list_player_dragons

    members: list[dict[str, Any]] = []
    total_guild_cp = 0
    for m in members_raw:
        uid = int(m["user_id"])
        dragons = await list_player_dragons(db, catalog, uid)
        top3_cp = sum(sorted((calc_dragon_power(d["stats"]) for d in dragons), reverse=True)[:3])
        total_guild_cp += top3_cp
        role_code = str(m["role"]) if str(m["role"]) in ROLE_SPECS else "member"
        members.append(
            {
                "user_id": uid,
                "username": m["username"] or f"Player {uid}",
                "role": role_code,
                "role_spec": ROLE_SPECS[role_code],
                "cycle_points": int(m["cycle_pts"] or 0),
                "lifetime_points": int(m["lifetime_pts"] or 0),
                "top3_cp": top3_cp,
                "joined_at": int(m["joined_at"]),
            }
        )

    members.sort(
        key=lambda x: (-x["role_spec"].rank_order, -x["cycle_points"], -x["lifetime_points"], x["joined_at"])
    )

    viewer_aid, viewer_role = await get_member_role(db, viewer_id)
    cur_tier = get_chest_tier_for_points(my_cyc_pts)
    next_tier = next((t for t in CHEST_TIERS if my_cyc_pts < t.points_needed), None)

    return {
        "spec": adef,
        "alliance_id": alliance_id,
        "wins": wins,
        "level": level,
        "total_xp": xp,
        "next_level_xp": next_xp,
        "guild_fund": guild_fund,
        "boss_energy": boss_energy,
        "boss_aura_active": boss_aura_active,
        "skill_levels": skill_levels,
        "owned_mines": owned_mines,
        "boss_info": boss_info,
        "notice_vi": notice_vi,
        "total_guild_cp": total_guild_cp,
        "members": members,
        "member_count": len(members),
        "cycle": cyc,
        "cycle_points": my_cyc_pts,
        "rival_points": rival_cyc_pts,
        "rival_spec": ALLIANCES_BY_ID[other_id],
        "current_tier": cur_tier,
        "next_tier": next_tier,
        "viewer_alliance_id": viewer_aid,
        "viewer_role": viewer_role if viewer_aid == alliance_id else None,
        "can_manage": (viewer_aid == alliance_id and viewer_role in ("leader", "co_leader")),
    }
