from __future__ import annotations

import time
import uuid
from typing import Any

import aiosqlite

from bot.engine.catalog import GameCatalog, RARITY_META
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.joker_engine import grant_joker_orbs_in_tx
from bot.engine.perk_rank_engine import PERK_SPECS, grant_perk_in_tx

ANTI_SNIPE_WINDOW_SEC = 30
ANTI_SNIPE_EXTEND_SEC = 30


def _build_auction_title(
    catalog: GameCatalog,
    reward_type: str,
    reward_code: str,
    reward_amount: int,
) -> str:
    if reward_type in ("dragon", "dragon_shiny"):
        sid = reward_code.zfill(3)
        if sid not in catalog.dragons:
            raise ValueError(f"Mã rồng không tồn tại: {reward_code}")
        sp = catalog.dragons[sid]
        shiny_tag = " ✨ SHINY ĐỘC BẢN" if reward_type == "dragon_shiny" else ""
        return f"🐉 #{sp.id} {sp.name_vi} ({sp.rarity}){shiny_tag}"
    if reward_type == "joker":
        rar = reward_code.upper().strip()
        if rar not in RARITY_META:
            raise ValueError(f"Bậc Mảnh Vạn Năng không hợp lệ: {reward_code}")
        return f"🃏 Gói {reward_amount} Mảnh Vạn Năng ({rar})"
    if reward_type == "perk":
        pt = reward_code.lower().strip()
        if pt not in PERK_SPECS:
            raise ValueError(f"Loại Ngọc Rồng không hợp lệ: {reward_code}")
        sp = PERK_SPECS[pt]
        return f"{sp.emoji} {reward_amount}× {sp.name_vi}"
    if reward_type == "golden_net":
        return f"🕸️ {reward_amount}× Lưới Hoàng Kim"
    if reward_type == "breed_stone":
        return f"🪨 {reward_amount}× Đá Bảo Toàn Lai"
    raise ValueError(f"Loại vật phẩm đấu giá không hợp lệ: {reward_type}")


async def create_server_auction(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    *,
    created_by: int,
    reward_type: str,
    reward_code: str = "",
    reward_amount: int = 1,
    start_price: int = 5_000,
    min_increment: int = 1_000,
    duration_sec: int = 1_800,
    now: int | None = None,
) -> dict[str, Any]:
    """Create a live server auction (Gold sink) with atomic escrow & anti-snipe protection."""
    amt = max(1, int(reward_amount))
    price = max(100, int(start_price))
    inc = max(100, int(min_increment))
    dur = max(60, min(86_400 * 3, int(duration_sec)))
    ts = int(now if now is not None else time.time())
    title = _build_auction_title(catalog, reward_type, reward_code, amt)
    norm_code = (
        reward_code.zfill(3)
        if reward_type in ("dragon", "dragon_shiny")
        else (reward_code.upper().strip() if reward_type == "joker" else reward_code.lower().strip())
    )

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            """
            INSERT INTO server_auctions (
                created_by, reward_type, reward_code, reward_amount, title_vi,
                start_price, min_increment, current_bid, ends_at, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (created_by, reward_type, norm_code, amt, title, price, inc, ts + dur, ts),
        )
        auc_id = int(cur.lastrowid)
        await db.execute("COMMIT")
        return {
            "auction_id": auc_id,
            "title_vi": title,
            "reward_type": reward_type,
            "reward_code": norm_code,
            "reward_amount": amt,
            "start_price": price,
            "min_increment": inc,
            "current_bid": 0,
            "ends_at": ts + dur,
            "status": "OPEN",
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_active_auctions(db: aiosqlite.Connection, now: int | None = None) -> list[dict[str, Any]]:
    cur = await db.execute(
        "SELECT * FROM server_auctions WHERE status = 'OPEN' ORDER BY ends_at ASC, auction_id DESC LIMIT 10"
    )
    rows = [dict(r) for r in await cur.fetchall()]
    ts = int(now if now is not None else time.time())
    for r in rows:
        r["remaining_sec"] = max(0, int(r["ends_at"]) - ts)
        r["ended"] = ts >= int(r["ends_at"])
        r["next_min_bid"] = (
            int(r["start_price"]) if int(r["current_bid"]) == 0 else int(r["current_bid"]) + int(r["min_increment"])
        )
    return rows


async def get_auction_by_id(db: aiosqlite.Connection, auction_id: int, now: int | None = None) -> dict[str, Any] | None:
    cur = await db.execute("SELECT * FROM server_auctions WHERE auction_id = ?", (auction_id,))
    row = await cur.fetchone()
    if row is None:
        return None
    d = dict(row)
    ts = int(now if now is not None else time.time())
    d["remaining_sec"] = max(0, int(d["ends_at"]) - ts)
    d["ended"] = ts >= int(d["ends_at"])
    d["next_min_bid"] = (
        int(d["start_price"]) if int(d["current_bid"]) == 0 else int(d["current_bid"]) + int(d["min_increment"])
    )
    return d


async def place_auction_bid(
    db: aiosqlite.Connection,
    auction_id: int,
    user_id: int,
    username: str,
    bid_amount: int,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Atomically escrow bidder's Gold, immediately refund previous highest bidder,
    and apply +30s anti-snipe if bid arrives within the final 30s.
    """
    bid = int(bid_amount)
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT * FROM server_auctions WHERE auction_id = ?", (auction_id,))
        auc = await cur.fetchone()
        if auc is None:
            raise ValueError("Phiên đấu giá không tồn tại!")
        if str(auc["status"]) != "OPEN":
            raise ValueError("Phiên đấu giá đã kết thúc!")
        ends_at = int(auc["ends_at"])
        if ts >= ends_at:
            raise ValueError("Phiên đấu giá đã hết giờ — hãy bấm Chốt Sổ để trao quà!")

        cur_bid = int(auc["current_bid"])
        min_req = int(auc["start_price"]) if cur_bid == 0 else cur_bid + int(auc["min_increment"])
        if bid < min_req:
            raise ValueError(f"Giá trả tối thiểu hiện tại là **{min_req:,} 🪙**!")

        prev_bidder_id = auc["highest_bidder_id"]
        prev_bidder_name = str(auc["highest_bidder_name"] or "")
        new_bid_count = int(auc["bid_count"]) + 1

        if prev_bidder_id is not None and int(prev_bidder_id) == user_id:
            # Self-raise: only deduct the positive delta
            delta = bid - cur_bid
            await mutate_currency_in_tx(
                db, user_id, "gold", -delta, "auction_bid_raise", ref_id=f"auc:{auction_id}:b{new_bid_count}", ts=ts, track_gem_spend=False
            )
        else:
            await mutate_currency_in_tx(
                db, user_id, "gold", -bid, "auction_bid_escrow", ref_id=f"auc:{auction_id}:b{new_bid_count}", ts=ts, track_gem_spend=False
            )
            if prev_bidder_id is not None and cur_bid > 0:
                await mutate_currency_in_tx(
                    db,
                    int(prev_bidder_id),
                    "gold",
                    cur_bid,
                    "auction_outbid_refund",
                    ref_id=f"auc:{auction_id}:outbid{new_bid_count}",
                    ts=ts,
                )

        anti_snipe_extended = False
        new_ends_at = ends_at
        if (ends_at - ts) <= ANTI_SNIPE_WINDOW_SEC:
            new_ends_at = ts + ANTI_SNIPE_EXTEND_SEC
            anti_snipe_extended = True

        await db.execute(
            """
            UPDATE server_auctions
            SET current_bid = ?, highest_bidder_id = ?, highest_bidder_name = ?,
                bid_count = ?, ends_at = ?
            WHERE auction_id = ?
            """,
            (bid, user_id, username, new_bid_count, new_ends_at, auction_id),
        )
        await db.execute("COMMIT")
        return {
            "auction_id": auction_id,
            "title_vi": str(auc["title_vi"]),
            "current_bid": bid,
            "highest_bidder_id": user_id,
            "highest_bidder_name": username,
            "outbid_user_id": int(prev_bidder_id) if (prev_bidder_id is not None and int(prev_bidder_id) != user_id) else None,
            "outbid_user_name": prev_bidder_name if (prev_bidder_id is not None and int(prev_bidder_id) != user_id) else "",
            "refunded_gold": cur_bid if (prev_bidder_id is not None and int(prev_bidder_id) != user_id) else 0,
            "anti_snipe_extended": anti_snipe_extended,
            "ends_at": new_ends_at,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def settle_auction(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    auction_id: int,
    *,
    force_admin: bool = False,
    now: int | None = None,
) -> dict[str, Any]:
    """Atomically settle an ended auction, grant prize to winner, and permanently sink winning Gold."""
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT * FROM server_auctions WHERE auction_id = ?", (auction_id,))
        auc = await cur.fetchone()
        if auc is None:
            raise ValueError("Phiên đấu giá không tồn tại!")
        status = str(auc["status"])
        if status in ("SETTLED", "EXPIRED", "CANCELLED"):
            await db.execute("COMMIT")
            return {"already_settled": True, "status": status, "auction_id": auction_id}

        if not force_admin and ts < int(auc["ends_at"]):
            rem = int(auc["ends_at"]) - ts
            raise ValueError(f"Phiên đấu giá chưa kết thúc (còn **{rem} giây** nữa)!")

        winner_id = auc["highest_bidder_id"]
        if winner_id is None or int(auc["current_bid"]) <= 0:
            await db.execute(
                "UPDATE server_auctions SET status = 'EXPIRED', settled_at = ? WHERE auction_id = ?",
                (ts, auction_id),
            )
            await db.execute("COMMIT")
            return {"already_settled": False, "status": "EXPIRED", "auction_id": auction_id, "title_vi": str(auc["title_vi"])}

        w_uid = int(winner_id)
        rtype = str(auc["reward_type"])
        rcode = str(auc["reward_code"])
        ramt = int(auc["reward_amount"])

        if rtype in ("dragon", "dragon_shiny"):
            is_shiny = 1 if rtype == "dragon_shiny" else 0
            for _ in range(ramt):
                await db.execute(
                    """
                    INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
                    VALUES (?, ?, ?, 1, 0, ?, NULL, 'IDLE', ?)
                    """,
                    (uuid.uuid4().hex, w_uid, rcode.zfill(3), is_shiny, ts),
                )
        elif rtype == "joker":
            await grant_joker_orbs_in_tx(db, w_uid, rcode.upper(), ramt)
        elif rtype == "perk":
            await grant_perk_in_tx(db, w_uid, rcode.lower(), ramt)
        elif rtype == "golden_net":
            await db.execute(
                "UPDATE players SET golden_nets = golden_nets + ?, version = version + 1, updated_at = ? WHERE user_id = ?",
                (ramt, ts, w_uid),
            )
        elif rtype == "breed_stone":
            await db.execute(
                "UPDATE players SET breed_stones = breed_stones + ?, version = version + 1, updated_at = ? WHERE user_id = ?",
                (ramt, ts, w_uid),
            )

        await db.execute(
            "UPDATE server_auctions SET status = 'SETTLED', settled_at = ? WHERE auction_id = ?",
            (ts, auction_id),
        )
        await db.execute("COMMIT")
        return {
            "already_settled": False,
            "status": "SETTLED",
            "auction_id": auction_id,
            "title_vi": str(auc["title_vi"]),
            "winner_user_id": w_uid,
            "winner_name": str(auc["highest_bidder_name"]),
            "winning_bid": int(auc["current_bid"]),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
