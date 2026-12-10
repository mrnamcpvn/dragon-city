from __future__ import annotations

import datetime
import random
import time
import uuid
from dataclasses import dataclass
from typing import Any

import aiosqlite

from bot.engine.catalog import GameCatalog
from bot.engine.joker_engine import grant_joker_orbs_in_tx
from bot.engine.perk_rank_engine import PERK_ORDER, PERK_SPECS, grant_perk_in_tx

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


MONTHLY_DONATE_RANK_RARITY: dict[int, str] = {1: "H", 2: "M", 3: "L"}


async def get_party_buff_until(db: aiosqlite.Connection) -> int:
    """Read cross-process Party Fireworks expiration timestamp from SQLite."""
    cur = await db.execute(
        "SELECT flag_int FROM server_runtime_flags WHERE flag_key = 'party_buff_until'"
    )
    row = await cur.fetchone()
    return int(row["flag_int"]) if row is not None else 0


async def set_party_buff_until_in_tx(
    db: aiosqlite.Connection,
    until_ts: int,
    note: str = "",
    ts: int | None = None,
) -> int:
    now_ts = int(ts if ts is not None else time.time())
    cur = await db.execute(
        "SELECT flag_int FROM server_runtime_flags WHERE flag_key = 'party_buff_until'"
    )
    row = await cur.fetchone()
    eff_until = max(int(row["flag_int"]) if row is not None else 0, int(until_ts))
    await db.execute(
        """
        INSERT INTO server_runtime_flags (flag_key, flag_int, note, updated_at)
        VALUES ('party_buff_until', ?, ?, ?)
        ON CONFLICT(flag_key) DO UPDATE SET
            flag_int = excluded.flag_int,
            note = excluded.note,
            updated_at = excluded.updated_at
        """,
        (eff_until, str(note or ""), now_ts),
    )
    return eff_until


async def get_monthly_donate_payouts(
    db: aiosqlite.Connection,
    month_key: str,
) -> dict[int, dict[str, Any]]:
    """Return already-granted Top 1-3 payouts keyed by rank for a given YYYY-MM."""
    cur = await db.execute(
        """
        SELECT p.month_key, p.rank, p.user_id, pl.username, p.dragon_species_id, p.dragon_uid, p.summary_vi, p.granted_at
        FROM monthly_donate_payouts p
        LEFT JOIN players pl ON pl.user_id = p.user_id
        WHERE p.month_key = ?
        ORDER BY p.rank ASC
        """,
        (str(month_key).strip(),),
    )
    out: dict[int, dict[str, Any]] = {}
    for r in await cur.fetchall():
        d = dict(r)
        out[int(d["rank"])] = d
    return out


async def grant_monthly_donate_rank_reward(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    month_key: str,
    rank: int,
    dragon_species_id: str,
    *,
    activate_fireworks: bool = True,
    now: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """
    Idempotently grant the exact Top 1 / Top 2 / Top 3 Monthly Donate reward pack:
    - Top 1: Chosen Heroic (H) ✨ Shiny Trade-Locked + 40 Joker H + 2 Phoenix Perks + Monthly Pass 30d + 1 Golden Net + optional 60m Party Fireworks!
    - Top 2: Chosen Mythic (M) ✨ Shiny Trade-Locked + 25 Joker H + 30 Joker M + 1 Phoenix Perk + 3 Golden Nets
    - Top 3: Chosen Legendary (L) ✨ Shiny Trade-Locked + 15 Joker H + 20 Joker M + 1 Random Perk Chest + 2 Golden Nets
    """
    rk = int(rank)
    if rk not in (1, 2, 3):
        raise ValueError("Chỉ hỗ trợ trao thưởng Top 1, Top 2 hoặc Top 3.")
    mkey = str(month_key or "").strip()
    if not mkey:
        raise ValueError("Thiếu mã tháng (YYYY-MM).")

    sid = str(dragon_species_id or "").strip().zfill(3)
    sp = catalog.dragons.get(sid)
    req_rar = MONTHLY_DONATE_RANK_RARITY[rk]
    if sp is None:
        raise ValueError(f"Mã rồng #{sid} không tồn tại trong Giai đoạn hiện tại.")
    if sp.rarity != req_rar:
        raise ValueError(f"Top {rk} yêu cầu rồng bậc {req_rar}, nhưng #{sid} {sp.name_vi} là bậc {sp.rarity}!")

    ts = int(now if now is not None else time.time())
    rand = rng or random.Random()
    lb = await get_monthly_donate_leaderboard(db, month_key=mkey, limit=3, now=ts, include_prev=False)
    target = next((r for r in lb["leaderboard"] if int(r["rank"]) == rk), None)
    if target is None:
        raise ValueError(f"Tháng {lb['month_label']} chưa có người chơi ở hạng Top {rk}.")

    uid = int(target["user_id"])
    uname = str(target["username"])

    await db.execute("BEGIN IMMEDIATE")
    try:
        ex_cur = await db.execute(
            "SELECT user_id, summary_vi FROM monthly_donate_payouts WHERE month_key = ? AND rank = ?",
            (mkey, rk),
        )
        ex = await ex_cur.fetchone()
        if ex is not None:
            raise ValueError(f"Quà Top {rk} tháng {lb['month_label']} đã được trao trước đó ({ex['summary_vi']})!")

        pcur = await db.execute("SELECT monthly_pass_until FROM players WHERE user_id = ?", (uid,))
        prow = await pcur.fetchone()
        if prow is None:
            raise ValueError(f"Không tìm thấy người chơi ID {uid}.")

        # 1. Grant chosen ✨ Shiny Trade-Locked dragon (trade_count = 1 prevents Market/Trade sale)
        duid = uuid.uuid4().hex
        await db.execute(
            """
            INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, trade_count, created_at)
            VALUES (?, ?, ?, 1, 0, 1, NULL, 'IDLE', 1, ?)
            """,
            (duid, uid, sid, ts),
        )

        parts = [f"1 Rồng #{sid} {sp.name_vi} ({sp.rarity} ✨ Shiny • Khóa Trade)"]
        party_until = 0

        if rk == 1:
            await grant_joker_orbs_in_tx(db, uid, "H", 40)
            await grant_perk_in_tx(db, uid, "phoenix", 2)
            base_until = max(ts, int(prow["monthly_pass_until"] or 0))
            new_until = base_until + 30 * 86400
            await db.execute(
                "UPDATE players SET monthly_pass_until = ?, golden_nets = golden_nets + 1, updated_at = ? WHERE user_id = ?",
                (new_until, ts, uid),
            )
            parts.extend(["+40 🃏 Joker H", "+2 🔥 Ngọc Phượng Hoàng", "Thẻ Tháng +30 ngày", "+1 🕸️ Lưới Vàng"])
            if activate_fireworks:
                party_until = await set_party_buff_until_in_tx(
                    db, ts + 3600, note=f"Top 1 Donate {lb['month_label']}: {uname}", ts=ts
                )
                parts.append("🎆 Đã bắn Pháo Hoa Đảo 60 phút cho cả server")
        elif rk == 2:
            await grant_joker_orbs_in_tx(db, uid, "H", 25)
            await grant_joker_orbs_in_tx(db, uid, "M", 30)
            await grant_perk_in_tx(db, uid, "phoenix", 1)
            await db.execute(
                "UPDATE players SET golden_nets = golden_nets + 3, updated_at = ? WHERE user_id = ?",
                (ts, uid),
            )
            parts.extend(["+25 🃏 Joker H", "+30 🃏 Joker M", "+1 🔥 Ngọc Phượng Hoàng", "+3 🕸️ Lưới Vàng"])
        else:
            await grant_joker_orbs_in_tx(db, uid, "H", 15)
            await grant_joker_orbs_in_tx(db, uid, "M", 20)
            picked_perk = rand.choice(PERK_ORDER)
            perk_spec = PERK_SPECS[picked_perk]
            await grant_perk_in_tx(db, uid, picked_perk, 1)
            await db.execute(
                "UPDATE players SET golden_nets = golden_nets + 2, updated_at = ? WHERE user_id = ?",
                (ts, uid),
            )
            parts.extend([
                "+15 🃏 Joker H",
                "+20 🃏 Joker M",
                f"+1 {perk_spec.emoji} {perk_spec.name_vi} (Rương Ngọc)",
                "+2 🕸️ Lưới Vàng",
            ])

        summary_vi = " • ".join(parts)
        await db.execute(
            """
            INSERT INTO monthly_donate_payouts (month_key, rank, user_id, dragon_species_id, dragon_uid, summary_vi, granted_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (mkey, rk, uid, sid, duid, summary_vi, ts),
        )
        await db.execute("COMMIT")
        return {
            "month_key": mkey,
            "month_label": lb["month_label"],
            "rank": rk,
            "user_id": uid,
            "username": uname,
            "dragon_uid": duid,
            "dragon_species_id": sid,
            "dragon_name_vi": sp.name_vi,
            "party_buff_until": party_until,
            "summary_vi": summary_vi,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


ADMIN_GIFT_ITEMS: tuple[tuple[str, str], ...] = (
    ("joker_H", "🃏 Mảnh Vạn Năng Heroic (H)"),
    ("joker_M", "🃏 Mảnh Vạn Năng Mythic (M)"),
    ("joker_L", "🃏 Mảnh Vạn Năng Legendary (L)"),
    ("joker_E", "🃏 Mảnh Vạn Năng Epic (E)"),
    ("perk_phoenix", "🔥 Ngọc Phượng Hoàng"),
    ("perk_damage", "⚔️ Ngọc Công Phá"),
    ("perk_health", "❤️ Ngọc Sinh Mệnh"),
    ("perk_breeding", "🥚 Ngọc Lai Tạo"),
    ("perk_chest", "💎 Rương Ngọc Ngẫu Nhiên"),
    ("golden_nets", "🕸️ Lưới Hoàng Kim (Bắt 100%)"),
    ("breed_stones", "🔮 Đá Bảo Toàn Lai"),
    ("monthly_pass_30d", "👑 Thẻ Tháng Long Vương (+30 ngày / lượt)"),
    ("party_fireworks", "🎆 Kích Hoạt Pháo Hoa Đảo (x2 Rồng Lạc & Shiny 60p/lượt)"),
)


async def admin_grant_item_package(
    db: aiosqlite.Connection,
    user_id: int,
    item_type: str,
    amount: int = 1,
    *,
    now: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Admin helper to grant Joker Orbs, Perks, Golden Nets, Breed Stones, Monthly Pass, or Party Fireworks."""
    qty = max(1, min(999, int(amount)))
    key = str(item_type or "").strip()
    ts = int(now if now is not None else time.time())
    rand = rng or random.Random()

    await db.execute("BEGIN IMMEDIATE")
    try:
        pcur = await db.execute("SELECT username, monthly_pass_until FROM players WHERE user_id = ?", (user_id,))
        prow = await pcur.fetchone()
        if prow is None:
            raise ValueError(f"Không tìm thấy người chơi ID {user_id}.")
        uname = str(prow["username"] or user_id)

        if key in ("joker_H", "joker_M", "joker_L", "joker_E"):
            rar = key.split("_", 1)[1]
            total = await grant_joker_orbs_in_tx(db, user_id, rar, qty)
            summary = f"+{qty} 🃏 Mảnh Vạn Năng bậc {rar} (Tổng: {total})"
        elif key in ("perk_phoenix", "perk_damage", "perk_health", "perk_breeding"):
            ptype = key.split("_", 1)[1]
            spec = PERK_SPECS[ptype]
            total = await grant_perk_in_tx(db, user_id, ptype, qty)
            summary = f"+{qty} {spec.emoji} {spec.name_vi} (Tổng: {total})"
        elif key == "perk_chest":
            counts: dict[str, int] = {}
            for _ in range(qty):
                picked = rand.choice(PERK_ORDER)
                await grant_perk_in_tx(db, user_id, picked, 1)
                counts[picked] = counts.get(picked, 0) + 1
            got_str = ", ".join(f"+{v} {PERK_SPECS[k].emoji}{PERK_SPECS[k].name_vi}" for k, v in counts.items())
            summary = f"Mở {qty} Rương Ngọc: {got_str}"
        elif key == "golden_nets":
            await db.execute(
                "UPDATE players SET golden_nets = golden_nets + ?, updated_at = ? WHERE user_id = ?",
                (qty, ts, user_id),
            )
            summary = f"+{qty} 🕸️ Lưới Hoàng Kim"
        elif key == "breed_stones":
            await db.execute(
                "UPDATE players SET breed_stones = breed_stones + ?, updated_at = ? WHERE user_id = ?",
                (qty, ts, user_id),
            )
            summary = f"+{qty} 🔮 Đá Bảo Toàn Lai"
        elif key == "monthly_pass_30d":
            days = 30 * qty
            base_until = max(ts, int(prow["monthly_pass_until"] or 0))
            new_until = base_until + days * 86400
            await db.execute(
                "UPDATE players SET monthly_pass_until = ?, updated_at = ? WHERE user_id = ?",
                (new_until, ts, user_id),
            )
            summary = f"Kích hoạt Thẻ Tháng Long Vương (+{days} ngày)"
        elif key == "party_fireworks":
            mins = 60 * qty
            await set_party_buff_until_in_tx(db, ts + mins * 60, note=f"Admin Pháo Hoa ({uname})", ts=ts)
            await db.execute(
                "UPDATE players SET golden_nets = golden_nets + ?, updated_at = ? WHERE user_id = ?",
                (qty, ts, user_id),
            )
            summary = f"🎆 Đã bắn Pháo Hoa Đảo ({mins} phút x2 Rồng Lạc & Shiny toàn server) + {qty} 🕸️ Lưới Vàng"
        else:
            raise ValueError(f"Loại vật phẩm không hợp lệ: {key}")

        await db.execute("COMMIT")
        return {"user_id": user_id, "username": uname, "item_type": key, "amount": qty, "summary_vi": summary}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
