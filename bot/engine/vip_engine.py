from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import aiosqlite


@dataclass(frozen=True)
class VipTierSpec:
    level: int
    title_vi: str
    emoji: str
    min_donated_gems: int
    time_reduction: float       # 0.00 .. 0.30 (applies to breeding, hatching, farms, training, expeditions)
    resource_bonus: float       # 0.00 .. 0.30 (applies to Gold & Food from habitats, farms, arena, dungeons, boss, expeditions)
    extra_market_slots: int = 0
    market_gold_tax_free: bool = False
    extra_expedition_slots: int = 0
    extra_arena_energy: int = 0
    extra_boss_attempts: int = 0
    perk_summary_vi: str = ""


VIP_TIERS: tuple[VipTierSpec, ...] = (
    VipTierSpec(0, "Thành Viên", "▫️", 0, 0.00, 0.00, perk_summary_vi="Quyền lợi tiêu chuẩn"),
    VipTierSpec(1, "VIP Đồng", "🥉", 100, 0.05, 0.05, perk_summary_vi="Huy hiệu 🥉 VIP 1 trên /dao & /bxh"),
    VipTierSpec(2, "VIP Bạc", "🥈", 300, 0.10, 0.10, extra_market_slots=1, perk_summary_vi="+1 tin treo Chợ /trade (tối đa 6 tin)"),
    VipTierSpec(3, "VIP Vàng", "🥇", 600, 0.15, 0.15, extra_market_slots=1, market_gold_tax_free=True, perk_summary_vi="Giảm 50% thuế sàn /trade (10% → 5%) & mở khóa ⚡ Đánh Nhanh Chính Tuyến"),
    VipTierSpec(4, "VIP Bạch Kim", "💠", 1_200, 0.20, 0.20, extra_market_slots=1, market_gold_tax_free=True, extra_expedition_slots=1, perk_summary_vi="+1 chuyến Thám Hiểm song song (tối đa 3 chuyến)"),
    VipTierSpec(5, "VIP Kim Cương", "💎", 2_500, 0.25, 0.25, extra_market_slots=1, market_gold_tax_free=True, extra_expedition_slots=1, extra_arena_energy=1, perk_summary_vi="+1 Thể Lực Đấu Trường tối đa (7/7 lượt)"),
    VipTierSpec(6, "VIP Chí Tôn", "👑", 5_000, 0.30, 0.30, extra_market_slots=1, market_gold_tax_free=True, extra_expedition_slots=1, extra_arena_energy=1, extra_boss_attempts=1, perk_summary_vi="+1 lượt đánh Boss Thế Giới mỗi ngày (4/4 lượt)"),
)

MAX_VIP_LEVEL = VIP_TIERS[-1].level


def calc_vip_level(donated_gems: int) -> int:
    gems = max(0, int(donated_gems))
    lv = 0
    for tier in VIP_TIERS:
        if gems >= tier.min_donated_gems:
            lv = tier.level
    return lv


def get_vip_spec(vip_level: int) -> VipTierSpec:
    lv = max(0, min(MAX_VIP_LEVEL, int(vip_level)))
    return VIP_TIERS[lv]


def vip_badge(vip_level: int) -> str:
    lv = max(0, min(MAX_VIP_LEVEL, int(vip_level)))
    if lv <= 0:
        return ""
    return f"{VIP_TIERS[lv].emoji} VIP {lv}"


def apply_vip_time(base_seconds: int, vip_level: int) -> int:
    """Apply VIP waiting-time reduction cleanly with a safe floor."""
    if base_seconds <= 0:
        return 0
    spec = get_vip_spec(vip_level)
    if spec.time_reduction <= 0:
        return int(base_seconds)
    reduced = int(round(base_seconds * (1.0 - spec.time_reduction)))
    floor_sec = 60 if base_seconds >= 60 else 1
    return max(floor_sec, reduced)


def apply_vip_reward(base_amount: int, vip_level: int) -> int:
    """Apply VIP Gold/Food bonus cleanly."""
    if base_amount <= 0:
        return 0
    spec = get_vip_spec(vip_level)
    if spec.resource_bonus <= 0:
        return int(base_amount)
    return int(round(base_amount * (1.0 + spec.resource_bonus)))


async def get_player_vip_level(db: aiosqlite.Connection, user_id: int) -> int:
    cur = await db.execute("SELECT vip_level FROM players WHERE user_id = ?", (user_id,))
    row = await cur.fetchone()
    if row is None:
        return 0
    return max(0, min(MAX_VIP_LEVEL, int(row["vip_level"])))


async def get_player_vip_info(db: aiosqlite.Connection, user_id: int) -> dict[str, Any]:
    cur = await db.execute(
        """
        SELECT p.vip_level, COALESCE(v.donated_gems, 0) AS donated_gems
        FROM players p
        LEFT JOIN player_vip_stats v ON v.user_id = p.user_id
        WHERE p.user_id = ?
        """,
        (user_id,),
    )
    row = await cur.fetchone()
    if row is None:
        lv, donated = 0, 0
    else:
        donated = max(0, int(row["donated_gems"]))
        lv = max(int(row["vip_level"]), calc_vip_level(donated))
        lv = max(0, min(MAX_VIP_LEVEL, lv))

    spec = get_vip_spec(lv)
    next_spec = VIP_TIERS[lv + 1] if lv < MAX_VIP_LEVEL else None
    if next_spec is not None:
        span = max(1, next_spec.min_donated_gems - spec.min_donated_gems)
        prog = max(0, donated - spec.min_donated_gems)
        pct = min(100, int(round(prog / span * 100)))
        gems_to_next = max(0, next_spec.min_donated_gems - donated)
    else:
        pct = 100
        gems_to_next = 0

    return {
        "vip_level": lv,
        "donated_gems": donated,
        "spec": spec,
        "next_spec": next_spec,
        "gems_to_next": gems_to_next,
        "progress_pct": pct,
        "badge": vip_badge(lv),
    }


async def record_vip_donation_in_tx(
    db: aiosqlite.Connection,
    user_id: int,
    gems_delta: int,
    ts: int,
) -> dict[str, Any]:
    """Increment cumulative donated Gems and auto-upgrade players.vip_level inside an active transaction."""
    delta = max(0, int(gems_delta))
    p_cur = await db.execute("SELECT vip_level FROM players WHERE user_id = ?", (user_id,))
    prow = await p_cur.fetchone()
    old_lv = int(prow["vip_level"]) if prow is not None else 0

    await db.execute(
        """
        INSERT INTO player_vip_stats (user_id, donated_gems, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            donated_gems = donated_gems + excluded.donated_gems,
            updated_at = excluded.updated_at
        """,
        (user_id, delta, ts),
    )
    v_cur = await db.execute("SELECT donated_gems FROM player_vip_stats WHERE user_id = ?", (user_id,))
    new_total = int((await v_cur.fetchone())["donated_gems"])
    new_lv = max(old_lv, calc_vip_level(new_total))
    if new_lv != old_lv:
        await db.execute(
            "UPDATE players SET vip_level = ?, updated_at = ? WHERE user_id = ?",
            (new_lv, ts, user_id),
        )
    return {
        "user_id": user_id,
        "old_vip_level": old_lv,
        "new_vip_level": new_lv,
        "leveled_up": new_lv > old_lv,
        "donated_gems": new_total,
    }


async def record_vip_donation(
    db: aiosqlite.Connection,
    user_id: int,
    gems_delta: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        res = await record_vip_donation_in_tx(db, user_id, gems_delta, ts)
        await db.execute("COMMIT")
        return res
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def backfill_vip_from_ledger(
    db: aiosqlite.Connection,
    now: int | None = None,
) -> list[dict[str, Any]]:
    """
    Idempotently sync player_vip_stats & players.vip_level from historical approved donate Gems in currency_ledger.
    Uses MAX(existing_donated_gems, ledger_sum) so re-running never double-counts!
    """
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            """
            SELECT l.user_id, p.username, p.vip_level,
                   SUM(l.delta) AS ledger_gems,
                   COALESCE(v.donated_gems, 0) AS cur_donated
            FROM currency_ledger l
            JOIN players p ON p.user_id = l.user_id
            LEFT JOIN player_vip_stats v ON v.user_id = l.user_id
            WHERE l.currency = 'gems' AND l.delta > 0
              AND (LOWER(l.reason) LIKE '%donate%' OR LOWER(l.reason) LIKE 'admin_%')
              AND LOWER(l.reason) NOT LIKE '%promo%'
              AND LOWER(l.reason) NOT LIKE '%bonus%'
            GROUP BY l.user_id
            """
        )
        rows = await cur.fetchall()
        updated: list[dict[str, Any]] = []
        for r in rows:
            uid = int(r["user_id"])
            total = max(int(r["cur_donated"]), int(r["ledger_gems"]))
            old_lv = int(r["vip_level"])
            new_lv = max(old_lv, calc_vip_level(total))
            await db.execute(
                """
                INSERT INTO player_vip_stats (user_id, donated_gems, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    donated_gems = MAX(player_vip_stats.donated_gems, excluded.donated_gems),
                    updated_at = excluded.updated_at
                """,
                (uid, total, ts),
            )
            if new_lv != old_lv:
                await db.execute(
                    "UPDATE players SET vip_level = ?, updated_at = ? WHERE user_id = ?",
                    (new_lv, ts, uid),
                )
            updated.append(
                {
                    "user_id": uid,
                    "username": r["username"] or str(uid),
                    "donated_gems": total,
                    "old_vip_level": old_lv,
                    "new_vip_level": new_lv,
                }
            )
        await db.execute("COMMIT")
        return updated
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
