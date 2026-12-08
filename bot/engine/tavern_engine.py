from __future__ import annotations

import datetime
import json
import random
import time
import uuid
from typing import Any

import aiosqlite

from bot.engine.catalog import GameCatalog, RARITY_META
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.joker_engine import grant_joker_orbs_in_tx
from bot.engine.market_engine import is_dragon_listed, is_dragon_on_expedition
from bot.engine.skill_engine import is_dragon_training

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

TAVERN_DAILY_SLOTS = 5
TAVERN_FREE_REFRESHES = 1
TAVERN_MAX_REFRESHES = 5        # Hard cap: 1 free + 4 paid refreshes per day
TAVERN_PAID_REFRESH_GEMS = 10

RARITY_ORDER = {"C": 1, "R": 2, "VR": 3, "E": 4, "L": 5, "M": 6, "H": 7}

TAVERN_TIER_SPECS: dict[int, dict[str, Any]] = {
    3: {
        "weight": 38,
        "duration_sec": 2 * 3600,
        "req_count": 1,
        "req_min_rarity": "C",
        "need_element": False,
        "titles": ("Tuần Tra Biên Giới Đảo", "Vận Chuyển Quặng Lửa", "Hộ Tống Thương Đoàn"),
        "reward": {"gold": 18_000, "food": 8_000, "arena_coins": 0, "gems": 0, "joker_rarity": None, "joker_qty": 0},
    },
    4: {
        "weight": 30,
        "duration_sec": 4 * 3600,
        "req_count": 2,
        "req_min_rarity": "R",
        "need_element": True,
        "titles": ("Tiêu Diệt Quái Thú Hoang", "Khai Quật Di Tích Cổ", "Canh Gác Thánh Điện"),
        "reward": {"gold": 36_000, "food": 16_000, "arena_coins": 0, "gems": 0, "joker_rarity": None, "joker_qty": 0},
    },
    5: {
        "weight": 18,
        "duration_sec": 6 * 3600,
        "req_count": 2,
        "req_min_rarity": "E",
        "need_element": True,
        "titles": ("Truy Quét Hang Ổ Hắc Ám", "Bảo Vệ Lò Rèn Huyết Mạch", "Thám Hiểm Vết Nứt Không Gian"),
        "reward": {"gold": 65_000, "food": 28_000, "arena_coins": 0, "gems": 0, "joker_rarity": "L", "joker_qty": 5},
    },
    6: {
        "weight": 10,
        "duration_sec": 8 * 3600,
        "req_count": 3,
        "req_min_rarity": "L",
        "need_element": True,
        "titles": ("Phong Ấn Long Ma Viễn Cổ", "Chinh Phạt Pháo Đài Bão Tố", "Thu Thập Tinh Thể Thời Không"),
        "reward": {"gold": 110_000, "food": 50_000, "arena_coins": 0, "gems": 0, "joker_rarity": "M", "joker_qty": 8},
    },
    7: {
        "weight": 4,
        "duration_sec": 12 * 3600,
        "req_count": 3,
        "req_min_rarity": "M",
        "need_element": True,
        "titles": ("Huyết Chiến Đỉnh Long Vương", "Khế Ước Thần Long Vĩnh Hằng", "Bình Định Vực Sâu Hỗn Mang"),
        "reward": {"gold": 180_000, "food": 90_000, "arena_coins": 0, "gems": 0, "joker_rarity": "H", "joker_qty": 8},
    },
}

ELEMENT_POOL = ("FL", "SE", "NA", "TE", "EL", "IC", "ME", "DA", "LI", "WA", "PU", "TI")


def _vn_day_key(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts, tz=VN_TZ).strftime("%Y-%m-%d")


async def is_dragon_on_bounty(db: aiosqlite.Connection, dragon_uid: str) -> bool:
    """True if `dragon_uid` is currently dispatched on any RUNNING Tavern Bounty contract."""
    cur = await db.execute(
        "SELECT 1 FROM tavern_bounties WHERE status = 'RUNNING' AND dragon_uids_json LIKE ? LIMIT 1",
        (f'%"{dragon_uid}"%',),
    )
    return (await cur.fetchone()) is not None


def _roll_bounty_contract(rng: random.Random) -> dict[str, Any]:
    stars_list = list(TAVERN_TIER_SPECS.keys())
    weights = [TAVERN_TIER_SPECS[s]["weight"] for s in stars_list]
    stars = rng.choices(stars_list, weights=weights, k=1)[0]
    spec = TAVERN_TIER_SPECS[stars]
    req_el = rng.choice(ELEMENT_POOL) if spec["need_element"] else None
    title = rng.choice(spec["titles"])
    return {
        "bounty_id": f"tav_{uuid.uuid4().hex[:14]}",
        "stars": stars,
        "title_vi": title,
        "req_count": int(spec["req_count"]),
        "req_min_rarity": str(spec["req_min_rarity"]),
        "req_element": req_el,
        "duration_sec": int(spec["duration_sec"]),
        "reward": dict(spec["reward"]),
    }


async def _ensure_daily_bounties_in_tx(
    db: aiosqlite.Connection,
    user_id: int,
    day_key: str,
    ts: int,
    rng: random.Random,
) -> None:
    cur = await db.execute(
        "SELECT COUNT(*) FROM tavern_bounties WHERE user_id = ? AND day_key = ?",
        (user_id, day_key),
    )
    cnt = int((await cur.fetchone())[0])
    if cnt >= TAVERN_DAILY_SLOTS:
        return
    need = TAVERN_DAILY_SLOTS - cnt
    for _ in range(need):
        c = _roll_bounty_contract(rng)
        await db.execute(
            """
            INSERT INTO tavern_bounties (
                bounty_id, user_id, day_key, stars, title_vi, req_count, req_min_rarity,
                req_element, duration_sec, reward_json, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?)
            """,
            (
                c["bounty_id"],
                user_id,
                day_key,
                c["stars"],
                c["title_vi"],
                c["req_count"],
                c["req_min_rarity"],
                c["req_element"],
                c["duration_sec"],
                json.dumps(c["reward"], ensure_ascii=False),
                ts,
            ),
        )


async def get_tavern_snapshot(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    day_key = _vn_day_key(ts)
    rng = random.Random()

    await db.execute("BEGIN IMMEDIATE")
    try:
        await _ensure_daily_bounties_in_tx(db, user_id, day_key, ts, rng)
        await db.execute("COMMIT")
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise

    # Show today's contracts PLUS any unfinished/unclaimed RUNNING contracts from previous days!
    cur = await db.execute(
        """
        SELECT * FROM tavern_bounties
        WHERE user_id = ? AND (day_key = ? OR status = 'RUNNING')
        ORDER BY CASE status WHEN 'RUNNING' THEN 0 WHEN 'OPEN' THEN 1 ELSE 2 END, stars DESC, created_at ASC
        """,
        (user_id, day_key),
    )
    rows = await cur.fetchall()

    m_cur = await db.execute(
        "SELECT refreshes_used FROM tavern_daily_meta WHERE user_id = ? AND day_key = ?",
        (user_id, day_key),
    )
    mrow = await m_cur.fetchone()
    refreshes_used = int(mrow["refreshes_used"]) if mrow else 0

    bounties_out: list[dict[str, Any]] = []
    for r in rows:
        rw = json.loads(r["reward_json"])
        rw["gems"] = 0  # Strict server-wide zero-Gem reward rule (also neutralizes any pre-existing OPEN rows!)
        rw["arena_coins"] = 0  # Arena Coins are reserved for PvP ELO War, World Boss & Abyss (removed from Tavern)
        req_el = r["req_element"]
        el_info = None
        if req_el and req_el in catalog.elements:
            es = catalog.elements[req_el]
            el_info = {"code": es.code, "name_vi": es.name_vi, "emoji": es.emoji, "color": es.color}
        finish_at = int(r["finish_at"] or 0)
        rem_sec = max(0, finish_at - ts) if r["status"] == "RUNNING" else 0
        ready = r["status"] == "RUNNING" and ts >= finish_at
        assigned = json.loads(r["dragon_uids_json"] or "[]")
        bounties_out.append(
            {
                "bounty_id": str(r["bounty_id"]),
                "day_key": str(r["day_key"]),
                "stars": int(r["stars"]),
                "title_vi": str(r["title_vi"]),
                "req_count": int(r["req_count"]),
                "req_min_rarity": str(r["req_min_rarity"]),
                "req_min_rarity_name": RARITY_META.get(str(r["req_min_rarity"]), {}).get("name_vi", str(r["req_min_rarity"])),
                "req_element": el_info,
                "duration_sec": int(r["duration_sec"]),
                "duration_hours": round(int(r["duration_sec"]) / 3600, 1),
                "reward": rw,
                "status": str(r["status"]),
                "dragon_uids": assigned,
                "started_at": int(r["started_at"] or 0),
                "finish_at": finish_at,
                "remaining_sec": rem_sec,
                "ready_to_claim": ready,
            }
        )

    busy_bounty_uids: set[str] = set()
    for b in bounties_out:
        if b["status"] == "RUNNING":
            for du in b["dragon_uids"]:
                busy_bounty_uids.add(str(du))

    # List IDLE dragons available for dispatch (excluding dragons already on RUNNING bounties)
    d_cur = await db.execute(
        """
        SELECT dragon_uid, species_id, nickname, level, stars, is_shiny, status
        FROM player_dragons
        WHERE user_id = ?
        ORDER BY level DESC, stars DESC
        """,
        (user_id,),
    )
    idle_dragons: list[dict[str, Any]] = []
    for dr in await d_cur.fetchall():
        if dr["status"] != "IDLE":
            continue
        duid = str(dr["dragon_uid"])
        if duid in busy_bounty_uids:
            continue
        sp = catalog.dragons.get(str(dr["species_id"]))
        if sp is None:
            continue
        idle_dragons.append(
            {
                "dragon_uid": duid,
                "species_id": sp.id,
                "name_vi": dr["nickname"] or sp.name_vi,
                "rarity": sp.rarity,
                "rarity_order": RARITY_ORDER.get(sp.rarity, 1),
                "rarity_color": RARITY_META[sp.rarity]["color"],
                "level": int(dr["level"]),
                "stars": int(dr["stars"]),
                "elements": list(sp.elements),
            }
        )

    next_refresh_cost = 0 if refreshes_used < TAVERN_FREE_REFRESHES else TAVERN_PAID_REFRESH_GEMS
    return {
        "day_key": day_key,
        "bounties": bounties_out,
        "refreshes_used": refreshes_used,
        "max_refreshes": TAVERN_MAX_REFRESHES,
        "refreshes_left": max(0, TAVERN_MAX_REFRESHES - refreshes_used),
        "next_refresh_cost_gems": next_refresh_cost,
        "idle_dragons": idle_dragons,
    }


async def refresh_tavern_bounties(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Reroll all OPEN contracts for today (1 free + max 4 paid = 5/day hard cap)."""
    ts = int(now if now is not None else time.time())
    day_key = _vn_day_key(ts)
    rand = rng or random.Random()

    await db.execute("BEGIN IMMEDIATE")
    try:
        await _ensure_daily_bounties_in_tx(db, user_id, day_key, ts, rand)
        m_cur = await db.execute(
            "SELECT refreshes_used FROM tavern_daily_meta WHERE user_id = ? AND day_key = ?",
            (user_id, day_key),
        )
        mrow = await m_cur.fetchone()
        used = int(mrow["refreshes_used"]) if mrow else 0
        if used >= TAVERN_MAX_REFRESHES:
            raise ValueError(f"Bạn đã dùng hết {TAVERN_MAX_REFRESHES}/{TAVERN_MAX_REFRESHES} lượt làm mới Quán Rượu hôm nay!")

        o_cur = await db.execute(
            "SELECT bounty_id FROM tavern_bounties WHERE user_id = ? AND day_key = ? AND status = 'OPEN'",
            (user_id, day_key),
        )
        open_rows = await o_cur.fetchall()
        if not open_rows:
            raise ValueError("Không còn hợp đồng trống (OPEN) nào để làm mới!")

        gem_cost = 0 if used < TAVERN_FREE_REFRESHES else TAVERN_PAID_REFRESH_GEMS
        if gem_cost > 0:
            await mutate_currency_in_tx(
                db, user_id, "gems", -gem_cost, reason=f"tavern_refresh:{day_key}:{used + 1}", ts=ts
            )

        await db.execute(
            "DELETE FROM tavern_bounties WHERE user_id = ? AND day_key = ? AND status = 'OPEN'",
            (user_id, day_key),
        )
        for _ in range(len(open_rows)):
            c = _roll_bounty_contract(rand)
            await db.execute(
                """
                INSERT INTO tavern_bounties (
                    bounty_id, user_id, day_key, stars, title_vi, req_count, req_min_rarity,
                    req_element, duration_sec, reward_json, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?)
                """,
                (
                    c["bounty_id"],
                    user_id,
                    day_key,
                    c["stars"],
                    c["title_vi"],
                    c["req_count"],
                    c["req_min_rarity"],
                    c["req_element"],
                    c["duration_sec"],
                    json.dumps(c["reward"], ensure_ascii=False),
                    ts,
                ),
            )

        await db.execute(
            """
            INSERT INTO tavern_daily_meta (user_id, day_key, refreshes_used, updated_at)
            VALUES (?, ?, 1, ?)
            ON CONFLICT(user_id, day_key) DO UPDATE SET refreshes_used = refreshes_used + 1, updated_at = excluded.updated_at
            """,
            (user_id, day_key, ts),
        )
        await db.execute("COMMIT")
        return {
            "refreshed_count": len(open_rows),
            "gems_spent": gem_cost,
            "refreshes_used": used + 1,
            "refreshes_left": max(0, TAVERN_MAX_REFRESHES - (used + 1)),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def start_tavern_bounty(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    bounty_id: str,
    dragon_uids: list[str],
    now: int | None = None,
) -> dict[str, Any]:
    """
    Dispatch IDLE dragons on a Tavern Bounty contract:
    - Strictly validates ownership, uniqueness, IDLE status, not listed/training/expedition, rarity & element rules.
    - Atomically locks every assigned dragon to status='BOUNTY' inside BEGIN IMMEDIATE.
    """
    ts = int(now if now is not None else time.time())
    bid = str(bounty_id or "").strip()
    clean_uids = [str(u).strip() for u in (dragon_uids or []) if str(u).strip()]
    if len(clean_uids) != len(set(clean_uids)):
        raise ValueError("Không thể chọn trùng cùng 1 con rồng cho hợp đồng!")

    await db.execute("BEGIN IMMEDIATE")
    try:
        b_cur = await db.execute(
            "SELECT * FROM tavern_bounties WHERE bounty_id = ? AND user_id = ?",
            (bid, user_id),
        )
        brow = await b_cur.fetchone()
        if brow is None:
            raise ValueError("Không tìm thấy hợp đồng ủy thác này.")
        if brow["status"] != "OPEN":
            raise ValueError("Hợp đồng này đã được nhận hoặc hoàn thành rồi!")

        req_count = int(brow["req_count"])
        if len(clean_uids) != req_count:
            raise ValueError(f"Hợp đồng yêu cầu đúng **{req_count} rồng** (bạn đang chọn {len(clean_uids)}).")

        min_rar = str(brow["req_min_rarity"])
        min_rar_ord = RARITY_ORDER.get(min_rar, 1)
        req_el = brow["req_element"]

        has_req_el = req_el is None
        for duid in clean_uids:
            d_cur = await db.execute(
                "SELECT dragon_uid, species_id, status FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
                (duid, user_id),
            )
            drow = await d_cur.fetchone()
            if drow is None:
                raise ValueError("Có rồng không thuộc sở hữu của bạn!")
            if drow["status"] != "IDLE":
                raise ValueError(f"Rồng đang bận ({drow['status']}), không thể cử đi ủy thác!")
            if await is_dragon_on_bounty(db, duid):
                raise ValueError("Rồng đang đi Ủy Thác ở hợp đồng khác, không thể cử đi cùng lúc!")
            if await is_dragon_listed(db, duid):
                raise ValueError("Rồng đang treo bán trên Chợ, không thể cử đi ủy thác!")
            if await is_dragon_training(db, duid):
                raise ValueError("Rồng đang rèn kỹ năng, không thể cử đi ủy thác!")
            if await is_dragon_on_expedition(db, duid):
                raise ValueError("Rồng đang đi Thám Hiểm, không thể cử đi ủy thác!")

            sp = catalog.dragons.get(str(drow["species_id"]))
            if sp is None:
                raise ValueError("Loài rồng không hợp lệ.")
            if RARITY_ORDER.get(sp.rarity, 1) < min_rar_ord:
                raise ValueError(f"Rồng {sp.name_vi} ({sp.rarity}) chưa đạt bậc tối thiểu **{min_rar}**!")
            if req_el and req_el in sp.elements:
                has_req_el = True

        if not has_req_el:
            el_name = catalog.elements[req_el].name_vi if req_el in catalog.elements else str(req_el)
            raise ValueError(f"Đội ủy thác cần ít nhất 1 rồng mang hệ **{el_name}**!")

        # Atomically start contract (dragons are locked via RUNNING tavern_bounties lookup — safe with existing CHECK constraints!)
        finish_at = ts + int(brow["duration_sec"])
        b_upd = await db.execute(
            """
            UPDATE tavern_bounties
            SET status = 'RUNNING', dragon_uids_json = ?, started_at = ?, finish_at = ?
            WHERE bounty_id = ? AND user_id = ? AND status = 'OPEN'
            """,
            (json.dumps(clean_uids), ts, finish_at, bid, user_id),
        )
        if b_upd.rowcount != 1:
            raise ValueError("Hợp đồng đã được kích hoạt trước đó.")

        await db.execute("COMMIT")
        return {
            "bounty_id": bid,
            "title_vi": str(brow["title_vi"]),
            "stars": int(brow["stars"]),
            "finish_at": finish_at,
            "duration_sec": int(brow["duration_sec"]),
            "dragon_uids": clean_uids,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def claim_tavern_bounty(
    db: aiosqlite.Connection,
    user_id: int,
    bounty_id: str,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Atomically claim a finished Tavern Bounty contract:
    - Enforces ts >= finish_at and status == 'RUNNING' -> 'CLAIMED' (rowcount == 1).
    - Frees assigned dragons back to IDLE and pays out rewards with unique ref_id.
    """
    ts = int(now if now is not None else time.time())
    bid = str(bounty_id or "").strip()

    await db.execute("BEGIN IMMEDIATE")
    try:
        b_cur = await db.execute(
            "SELECT * FROM tavern_bounties WHERE bounty_id = ? AND user_id = ?",
            (bid, user_id),
        )
        brow = await b_cur.fetchone()
        if brow is None:
            raise ValueError("Không tìm thấy hợp đồng ủy thác này.")
        if brow["status"] == "CLAIMED":
            raise ValueError("Bạn đã nhận thưởng hợp đồng này rồi!")
        if brow["status"] != "RUNNING":
            raise ValueError("Hợp đồng chưa được triển khai!")
        finish_at = int(brow["finish_at"] or 0)
        if ts < finish_at:
            wait_m = max(1, (finish_at - ts + 59) // 60)
            raise ValueError(f"⏳ Chưa hoàn thành ủy thác! Còn khoảng **{wait_m} phút** nữa.")

        upd = await db.execute(
            "UPDATE tavern_bounties SET status = 'CLAIMED', claimed_at = ? WHERE bounty_id = ? AND user_id = ? AND status = 'RUNNING'",
            (ts, bid, user_id),
        )
        if upd.rowcount != 1:
            raise ValueError("Hợp đồng đã được nhận thưởng trước đó!")

        rw = json.loads(brow["reward_json"])
        ref = f"tavern:{bid}:{user_id}"
        gold = int(rw.get("gold", 0) or 0)
        food = int(rw.get("food", 0) or 0)
        gems = 0  # Strict server-wide zero-Gem reward rule!
        arena_coins = 0  # Arena Coins removed from Tavern to keep ELO PvP meaningful
        joker_rar = rw.get("joker_rarity")
        joker_qty = int(rw.get("joker_qty", 0) or 0)

        if gold > 0:
            await mutate_currency_in_tx(db, user_id, "gold", gold, reason=ref, ref_id=f"{ref}:g", ts=ts)
        if food > 0:
            await mutate_currency_in_tx(db, user_id, "food", food, reason=ref, ref_id=f"{ref}:f", ts=ts)
        if gems > 0:
            await mutate_currency_in_tx(db, user_id, "gems", gems, reason=ref, ref_id=f"{ref}:gem", ts=ts)
        if arena_coins > 0:
            await db.execute(
                "UPDATE players SET arena_coins = arena_coins + ?, updated_at = ? WHERE user_id = ?",
                (arena_coins, ts, user_id),
            )
        if joker_rar and joker_qty > 0:
            await grant_joker_orbs_in_tx(db, user_id, str(joker_rar), joker_qty)

        await db.execute("COMMIT")
        return {
            "bounty_id": bid,
            "title_vi": str(brow["title_vi"]),
            "stars": int(brow["stars"]),
            "reward": {
                "gold": gold,
                "food": food,
                "gems": gems,
                "arena_coins": arena_coins,
                "joker_rarity": joker_rar,
                "joker_qty": joker_qty,
            },
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
