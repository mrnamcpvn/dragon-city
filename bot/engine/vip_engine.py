from __future__ import annotations

import datetime
import time
from dataclasses import dataclass
from typing import Any

import aiosqlite

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

# Admin/internal accounts excluded from the public Monthly Donate Leaderboard
DONATE_LEADERBOARD_EXCLUDED_USER_IDS: frozenset[int] = frozenset({454923120986292224})

_NON_DONATE_REASON_TOKENS: tuple[str, ...] = (
    "promo",
    "bonus",
    "khuyen",
    "khuyến",
    "gift",
    "no_vip",
    "denbu",
    "đền bù",
    "clawback",
)


def is_non_donate_reason(reason: str | None) -> bool:
    """Return True if a currency ledger reason represents promo/bonus/gift/clawback (must NEVER count as real Donate/VIP)."""
    low = str(reason or "").strip().lower()
    return any(tok in low for tok in _NON_DONATE_REASON_TOKENS)

MONTHLY_DONATE_REWARDS: tuple[dict[str, Any], ...] = (
    {
        "rank": 1,
        "medal": "👑",
        "title_vi": "Long Đế Tháng",
        "summary_vi": "1 Rồng Heroic ✨ Shiny tự chọn (Khóa Trade) + 40 🃏 Joker H + 2 🔥 Ngọc Phượng Hoàng + Thẻ Tháng 30d + 1 🎆 Pháo Hoa cả server",
    },
    {
        "rank": 2,
        "medal": "🥈",
        "title_vi": "Đại Hộ Pháp",
        "summary_vi": "1 Rồng Mythic ✨ Shiny tự chọn (Khóa Trade) + 25 🃏 Joker H + 30 🃏 Joker M + 1 🔥 Ngọc Phượng Hoàng + 3 🕸️ Lưới Vàng",
    },
    {
        "rank": 3,
        "medal": "🥉",
        "title_vi": "Mạnh Thường Quân",
        "summary_vi": "1 Rồng Legendary ✨ Shiny tự chọn (Khóa Trade) + 15 🃏 Joker H + 20 🃏 Joker M + 1 Rương Ngọc + 2 🕸️ Lưới Vàng",
    },
)


def get_vn_month_key(ts: int | None = None) -> str:
    now_ts = int(ts if ts is not None else time.time())
    return datetime.datetime.fromtimestamp(now_ts, tz=VN_TZ).strftime("%Y-%m")


def get_vn_month_bounds(month_key: str) -> tuple[int, int]:
    """Return [start_ts, end_ts) Unix timestamps in VN UTC+7 for a YYYY-MM key."""
    parts = str(month_key).strip().split("-")
    year, month = int(parts[0]), int(parts[1])
    start_dt = datetime.datetime(year, month, 1, 0, 0, 0, tzinfo=VN_TZ)
    if month == 12:
        next_dt = datetime.datetime(year + 1, 1, 1, 0, 0, 0, tzinfo=VN_TZ)
    else:
        next_dt = datetime.datetime(year, month + 1, 1, 0, 0, 0, tzinfo=VN_TZ)
    return int(start_dt.timestamp()), int(next_dt.timestamp())


def get_prev_vn_month_key(month_key: str) -> str:
    parts = str(month_key).strip().split("-")
    year, month = int(parts[0]), int(parts[1])
    if month == 1:
        return f"{year - 1:04d}-12"
    return f"{year:04d}-{month - 1:02d}"


def format_vn_month_label(month_key: str) -> str:
    parts = str(month_key).strip().split("-")
    if len(parts) == 2:
        return f"{parts[1]}/{parts[0]}"
    return str(month_key)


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
    if delta > 0:
        mkey = get_vn_month_key(ts)
        await db.execute(
            """
            INSERT INTO monthly_vip_donations (month_key, user_id, donated_gems, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(month_key, user_id) DO UPDATE SET
                donated_gems = monthly_vip_donations.donated_gems + excluded.donated_gems,
                updated_at = excluded.updated_at
            """,
            (mkey, user_id, delta, ts),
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
              AND LOWER(l.reason) NOT LIKE '%khuyen%'
              AND LOWER(l.reason) NOT LIKE '%khuyến%'
              AND LOWER(l.reason) NOT LIKE '%gift%'
              AND LOWER(l.reason) NOT LIKE '%no_vip%'
              AND LOWER(l.reason) NOT LIKE '%clawback%'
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


async def _query_month_donate_rows(
    db: aiosqlite.Connection,
    month_key: str,
    limit: int = 15,
) -> tuple[list[dict[str, Any]], int, int]:
    """Read-only monthly donate query: monthly_vip_donations is authoritative when present, else falls back to currency_ledger."""
    start_ts, end_ts = get_vn_month_bounds(month_key)
    excl_ids = sorted(DONATE_LEADERBOARD_EXCLUDED_USER_IDS)
    excl_sql = ""
    params: list[Any] = [start_ts, end_ts, month_key]
    if excl_ids:
        placeholders = ",".join("?" for _ in excl_ids)
        excl_sql = f" AND c.user_id NOT IN ({placeholders})"
        params.extend(excl_ids)

    cur = await db.execute(
        f"""
        WITH ledger_m AS (
            SELECT l.user_id,
                   SUM(l.delta) AS ledger_gems,
                   MAX(l.created_at) AS ledger_last_at
            FROM currency_ledger l
            WHERE l.currency = 'gems' AND l.delta > 0
              AND l.created_at >= ? AND l.created_at < ?
              AND (LOWER(l.reason) LIKE '%donate%' OR LOWER(l.reason) LIKE 'admin_%')
              AND LOWER(l.reason) NOT LIKE '%promo%'
              AND LOWER(l.reason) NOT LIKE '%bonus%'
              AND LOWER(l.reason) NOT LIKE '%khuyen%'
              AND LOWER(l.reason) NOT LIKE '%khuyến%'
              AND LOWER(l.reason) NOT LIKE '%gift%'
              AND LOWER(l.reason) NOT LIKE '%no_vip%'
              AND LOWER(l.reason) NOT LIKE '%clawback%'
            GROUP BY l.user_id
        ),
        table_m AS (
            SELECT user_id, donated_gems AS table_gems, updated_at AS table_last_at
            FROM monthly_vip_donations
            WHERE month_key = ?
        ),
        combined_ids AS (
            SELECT user_id FROM ledger_m
            UNION
            SELECT user_id FROM table_m
        )
        SELECT c.user_id,
               p.username,
               p.vip_level,
               CASE WHEN t.user_id IS NOT NULL THEN t.table_gems ELSE COALESCE(l.ledger_gems, 0) END AS donated_gems,
               MAX(COALESCE(t.table_last_at, 0), COALESCE(l.ledger_last_at, 0)) AS last_donate_at
        FROM combined_ids c
        JOIN players p ON p.user_id = c.user_id
        LEFT JOIN table_m t ON t.user_id = c.user_id
        LEFT JOIN ledger_m l ON l.user_id = c.user_id
        WHERE (CASE WHEN t.user_id IS NOT NULL THEN t.table_gems ELSE COALESCE(l.ledger_gems, 0) END) > 0
        {excl_sql}
        ORDER BY donated_gems DESC, last_donate_at ASC, c.user_id ASC
        """,
        tuple(params),
    )
    all_rows = await cur.fetchall()
    total_gems = sum(int(r["donated_gems"]) for r in all_rows)
    donor_count = len(all_rows)
    out: list[dict[str, Any]] = []
    for idx, r in enumerate(all_rows[: max(1, int(limit))], start=1):
        uid = int(r["user_id"])
        vlv = max(0, min(MAX_VIP_LEVEL, int(r["vip_level"] or 0)))
        out.append(
            {
                "rank": idx,
                "user_id": uid,
                "user_id_str": str(uid),
                "username": str(r["username"] or f"Player {uid}"),
                "donated_gems": int(r["donated_gems"]),
                "vip_level": vlv,
                "vip_badge": vip_badge(vlv),
                "last_donate_at": int(r["last_donate_at"] or 0),
            }
        )
    return out, total_gems, donor_count


async def get_monthly_donate_leaderboard(
    db: aiosqlite.Connection,
    month_key: str | None = None,
    limit: int = 15,
    now: int | None = None,
    include_prev: bool = True,
) -> dict[str, Any]:
    """Return Monthly Donate Leaderboard for VN month YYYY-MM (auto-resets every 1st of month 00:00 UTC+7)."""
    ts = int(now if now is not None else time.time())
    mkey = str(month_key).strip() if month_key else get_vn_month_key(ts)
    start_ts, end_ts = get_vn_month_bounds(mkey)
    rows, total_gems, donor_count = await _query_month_donate_rows(db, mkey, limit=limit)

    prev_data: dict[str, Any] | None = None
    if include_prev:
        prev_key = get_prev_vn_month_key(mkey)
        prev_rows, prev_total, prev_count = await _query_month_donate_rows(db, prev_key, limit=3)
        if prev_rows:
            prev_data = {
                "month_key": prev_key,
                "month_label": format_vn_month_label(prev_key),
                "total_gems": prev_total,
                "donor_count": prev_count,
                "top3": prev_rows,
            }

    return {
        "month_key": mkey,
        "month_label": format_vn_month_label(mkey),
        "starts_at": start_ts,
        "ends_at": end_ts,
        "ends_in_sec": max(0, end_ts - ts),
        "total_gems": total_gems,
        "donor_count": donor_count,
        "rewards_preview": [dict(x) for x in MONTHLY_DONATE_REWARDS],
        "leaderboard": rows,
        "prev_month": prev_data,
    }
