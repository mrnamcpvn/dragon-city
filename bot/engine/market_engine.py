from __future__ import annotations

import math
import time
from typing import Any

import aiosqlite

from bot.engine.catalog import GameCatalog
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.equipment_engine import MAX_EQUIP_TRADES, serialize_equipment_row
from bot.engine.skill_engine import is_dragon_training
from bot.engine.vip_engine import get_player_vip_level, get_vip_spec

MARKET_MAX_OPEN_PER_PLAYER = 5
MAX_DRAGON_TRADES = 1  # Soulbound: mỗi con rồng chỉ được giao dịch qua Chợ tối đa 1 lần!
MARKET_LISTING_FEE_GOLD = 10_000  # Phí đăng tin chống spam (không hoàn khi hủy)
MARKET_GOLD_TAX_RATE = 0.10      # 10% thuế sàn Vàng
MARKET_VIP_GOLD_TAX_RATE = 0.05  # VIP 3+ giảm còn 5% thuế sàn Vàng
MARKET_GEM_TAX_RATE = 0.10       # 10% thuế sàn Gems (làm tròn lên tối thiểu 1 Gem)
MARKET_VIP_GEM_TAX_RATE = 0.05   # VIP 3+ giảm còn 5% thuế sàn Gems (tối thiểu 1 Gem)
FOOD_MIN_LIST_AMOUNT = 500
FOOD_MAX_LIST_AMOUNT = 200_000
GOLD_PRICE_MIN = 100
GOLD_PRICE_MAX = 5_000_000
GEM_PRICE_MIN = 5
GEM_PRICE_MAX = 10_000


def normalize_currency(raw: str) -> str:
    v = (raw or "").strip().lower()
    if v in ("gold", "coin", "coins", "vang", "vàng", "xu"):
        return "gold"
    if v in ("gem", "gems", "kimcuong", "kc"):
        return "gems"
    raise ValueError("Đơn vị tiền không hợp lệ! Hãy chọn `coin` (Vàng 🪙) hoặc `gem` (Gems 💎).")


def _validate_price(currency: str, price_amount: int) -> None:
    if currency == "gold":
        if not (GOLD_PRICE_MIN <= price_amount <= GOLD_PRICE_MAX):
            raise ValueError(f"Giá bán bằng Vàng phải từ **{GOLD_PRICE_MIN:,}** đến **{GOLD_PRICE_MAX:,} 🪙**.")
    else:
        if not (GEM_PRICE_MIN <= price_amount <= GEM_PRICE_MAX):
            raise ValueError(f"Giá bán bằng Gems phải từ **{GEM_PRICE_MIN:,}** đến **{GEM_PRICE_MAX:,} 💎**.")


async def is_dragon_listed(db: aiosqlite.Connection, dragon_uid: str) -> bool:
    cur = await db.execute(
        "SELECT 1 FROM market_listings WHERE dragon_uid = ? AND status = 'OPEN' LIMIT 1",
        (dragon_uid,),
    )
    return (await cur.fetchone()) is not None


async def is_dragon_on_expedition(db: aiosqlite.Connection, dragon_uid: str) -> bool:
    cur = await db.execute(
        """
        SELECT 1 FROM expedition_missions
        WHERE claimed = 0 AND (dragon1_uid = ? OR dragon2_uid = ? OR dragon3_uid = ?)
        LIMIT 1
        """,
        (dragon_uid, dragon_uid, dragon_uid),
    )
    return (await cur.fetchone()) is not None


async def is_dragon_on_tavern_bounty(db: aiosqlite.Connection, dragon_uid: str) -> bool:
    cur = await db.execute(
        "SELECT 1 FROM tavern_bounties WHERE status = 'RUNNING' AND dragon_uids_json LIKE ? LIMIT 1",
        (f'%"{dragon_uid}"%',),
    )
    return (await cur.fetchone()) is not None


async def is_equipment_listed(db: aiosqlite.Connection, equip_uid: str) -> bool:
    cur = await db.execute(
        "SELECT 1 FROM market_listings WHERE equipment_uid = ? AND status = 'OPEN' LIMIT 1",
        (equip_uid,),
    )
    return (await cur.fetchone()) is not None


async def list_equipment_for_sale(
    db: aiosqlite.Connection,
    seller_id: int,
    equip_uid: str,
    price_currency: str,
    price_amount: int,
    now: int | None = None,
) -> dict[str, Any]:
    """List an unequipped, tradeable (trade_count < 1) equipment piece on the Market for Gold or Gems."""
    curr = normalize_currency(price_currency)
    _validate_price(curr, int(price_amount))
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        seller_vip = await get_player_vip_level(db, seller_id)
        max_open = MARKET_MAX_OPEN_PER_PLAYER + get_vip_spec(seller_vip).extra_market_slots
        open_cur = await db.execute(
            "SELECT COUNT(*) FROM market_listings WHERE seller_id = ? AND status = 'OPEN'",
            (seller_id,),
        )
        if int((await open_cur.fetchone())[0]) >= max_open:
            raise ValueError(f"Bạn chỉ được treo tối đa **{max_open} tin bán** cùng lúc trên Chợ!")

        ecur = await db.execute(
            "SELECT * FROM player_equipment WHERE equip_uid = ? AND user_id = ?",
            (equip_uid, seller_id),
        )
        erow = await ecur.fetchone()
        if erow is None:
            raise ValueError("Không tìm thấy món trang bị này trong tài khoản của bạn.")
        if erow["equipped_dragon_uid"]:
            raise ValueError("Hãy tháo trang bị khỏi rồng trước khi đăng bán trên Chợ!")
        if int(erow["trade_count"] or 0) >= MAX_EQUIP_TRADES:
            raise ValueError(
                "🔒 Trang bị này đã bị **Khóa Giao Dịch vĩnh viễn (Soulbound)**, không thể đăng bán!"
            )
        if await is_equipment_listed(db, equip_uid):
            raise ValueError("Trang bị này hiện đã được đăng bán trên Chợ rồi!")

        await mutate_currency_in_tx(
            db, seller_id, "gold", -MARKET_LISTING_FEE_GOLD, reason="Phí đăng tin Trade trang bị", ts=ts
        )
        ins = await db.execute(
            """
            INSERT INTO market_listings
              (seller_id, item_type, dragon_uid, equipment_uid, food_amount, price_currency, price_amount, status, version, created_at)
            VALUES (?, 'EQUIPMENT', NULL, ?, 0, ?, ?, 'OPEN', 1, ?)
            """,
            (seller_id, equip_uid, curr, int(price_amount), ts),
        )
        listing_id = ins.lastrowid
        eq_out = serialize_equipment_row(erow, is_listed=True)
        await db.execute("COMMIT")
        return {
            "listing_id": listing_id,
            "item_type": "EQUIPMENT",
            "equipment_uid": equip_uid,
            "equipment": eq_out,
            "price_currency": curr,
            "price_amount": int(price_amount),
            "listing_fee_gold": MARKET_LISTING_FEE_GOLD,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def list_dragon_for_sale(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    seller_id: int,
    dragon_uid: str,
    price_currency: str,
    price_amount: int,
    now: int | None = None,
) -> dict[str, Any]:
    """List an owned IDLE dragon on the 13-player Market for Gold (coin) or Gems."""
    curr = normalize_currency(price_currency)
    _validate_price(curr, int(price_amount))
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        seller_vip = await get_player_vip_level(db, seller_id)
        max_open = MARKET_MAX_OPEN_PER_PLAYER + get_vip_spec(seller_vip).extra_market_slots
        open_cur = await db.execute(
            "SELECT COUNT(*) FROM market_listings WHERE seller_id = ? AND status = 'OPEN'",
            (seller_id,),
        )
        if int((await open_cur.fetchone())[0]) >= max_open:
            raise ValueError(f"Bạn chỉ được treo tối đa **{max_open} tin bán** cùng lúc trên Chợ!")

        cnt_cur = await db.execute("SELECT COUNT(*) FROM player_dragons WHERE user_id = ?", (seller_id,))
        if int((await cnt_cur.fetchone())[0]) <= 1:
            raise ValueError("Không thể đăng bán con rồng cuối cùng của bạn!")

        d_cur = await db.execute(
            "SELECT * FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, seller_id),
        )
        drow = await d_cur.fetchone()
        if drow is None:
            raise ValueError("Không tìm thấy con rồng này trong tài khoản của bạn.")
        if drow["status"] != "IDLE":
            raise ValueError(f"Rồng đang bận ({drow['status']}), không thể đăng bán.")
        if int(drow["trade_count"] or 0) >= MAX_DRAGON_TRADES:
            raise ValueError(
                "🔒 Con rồng này đã qua 1 lần giao dịch và bị **Khóa Trade vĩnh viễn (Soulbound)**, không thể đăng bán lại!"
            )
        if await is_dragon_training(db, dragon_uid):
            raise ValueError("Rồng đang rèn luyện kỹ năng trong Trung Tâm Rèn Luyện, không thể đăng bán.")
        if await is_dragon_on_expedition(db, dragon_uid):
            raise ValueError("Rồng đang đi Thám Hiểm (`/thamhiem`), hãy thu hoạch chuyến trước khi đăng bán.")
        if await is_dragon_on_tavern_bounty(db, dragon_uid):
            raise ValueError("Rồng đang đi Ủy Thác Quán Rượu, hãy hoàn thành hợp đồng trước khi đăng bán.")
        if await is_dragon_listed(db, dragon_uid):
            raise ValueError("Con rồng này hiện đã được đăng bán trên Chợ rồi!")

        sp = catalog.dragons[str(drow["species_id"])]
        await mutate_currency_in_tx(
            db, seller_id, "gold", -MARKET_LISTING_FEE_GOLD, reason="Phí đăng tin Trade rồng", ts=ts
        )
        ins = await db.execute(
            """
            INSERT INTO market_listings
              (seller_id, item_type, dragon_uid, food_amount, price_currency, price_amount, status, version, created_at)
            VALUES (?, 'DRAGON', ?, 0, ?, ?, 'OPEN', 1, ?)
            """,
            (seller_id, dragon_uid, curr, int(price_amount), ts),
        )
        listing_id = ins.lastrowid
        await db.execute("COMMIT")
        return {
            "listing_id": listing_id,
            "item_type": "DRAGON",
            "dragon_uid": dragon_uid,
            "species_id": sp.id,
            "name_vi": sp.name_vi,
            "rarity": sp.rarity,
            "level": int(drow["level"]),
            "stars": int(drow["stars"]),
            "is_shiny": bool(drow["is_shiny"]),
            "price_currency": curr,
            "price_amount": int(price_amount),
            "listing_fee_gold": MARKET_LISTING_FEE_GOLD,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def list_food_for_sale(
    db: aiosqlite.Connection,
    seller_id: int,
    food_amount: int,
    price_currency: str,
    price_amount: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Escrow seller's Food immediately and list it on the Market for Gold (coin) or Gems."""
    curr = normalize_currency(price_currency)
    amt = int(food_amount)
    if not (FOOD_MIN_LIST_AMOUNT <= amt <= FOOD_MAX_LIST_AMOUNT):
        raise ValueError(
            f"Lượng Trái Cây đăng bán phải từ **{FOOD_MIN_LIST_AMOUNT:,}** đến **{FOOD_MAX_LIST_AMOUNT:,} 🍖**."
        )
    _validate_price(curr, int(price_amount))
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        seller_vip = await get_player_vip_level(db, seller_id)
        max_open = MARKET_MAX_OPEN_PER_PLAYER + get_vip_spec(seller_vip).extra_market_slots
        open_cur = await db.execute(
            "SELECT COUNT(*) FROM market_listings WHERE seller_id = ? AND status = 'OPEN'",
            (seller_id,),
        )
        if int((await open_cur.fetchone())[0]) >= max_open:
            raise ValueError(f"Bạn chỉ được treo tối đa **{max_open} tin bán** cùng lúc trên Chợ!")

        # Deduct non-refundable Gold listing fee + escrow seller's food atomically
        await mutate_currency_in_tx(
            db, seller_id, "gold", -MARKET_LISTING_FEE_GOLD, reason="Phí đăng tin Trade trái cây", ts=ts
        )
        rem_food = await mutate_currency_in_tx(db, seller_id, "food", -amt, reason="Ký quỹ đăng bán Trade trái cây", ts=ts)
        ins = await db.execute(
            """
            INSERT INTO market_listings
              (seller_id, item_type, dragon_uid, food_amount, price_currency, price_amount, status, version, created_at)
            VALUES (?, 'FOOD', NULL, ?, ?, ?, 'OPEN', 1, ?)
            """,
            (seller_id, amt, curr, int(price_amount), ts),
        )
        listing_id = ins.lastrowid
        await db.execute("COMMIT")
        return {
            "listing_id": listing_id,
            "item_type": "FOOD",
            "food_amount": amt,
            "price_currency": curr,
            "price_amount": int(price_amount),
            "remaining_food": rem_food,
            "listing_fee_gold": MARKET_LISTING_FEE_GOLD,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def buy_market_listing(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    listing_id: int,
    buyer_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Atomically purchase an OPEN Dragon or Food market listing using Gold or Gems."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT * FROM market_listings WHERE listing_id = ?", (listing_id,))
        row = await cur.fetchone()
        if row is None or row["status"] != "OPEN":
            raise ValueError("Tin rao bán không tồn tại hoặc đã có người mua/hủy!")
        seller_id = int(row["seller_id"])
        if buyer_id == seller_id:
            raise ValueError("Bạn không thể tự mua tin rao bán của chính mình!")

        curr = str(row["price_currency"])
        price = int(row["price_amount"])
        ver = int(row["version"])
        item_type = str(row["item_type"])
        seller_vip = await get_player_vip_level(db, seller_id)
        vip_discount = get_vip_spec(seller_vip).market_gold_tax_free
        if curr == "gold":
            rate = MARKET_VIP_GOLD_TAX_RATE if vip_discount else MARKET_GOLD_TAX_RATE
            tax = int(price * rate)
        else:
            rate = MARKET_VIP_GEM_TAX_RATE if vip_discount else MARKET_GEM_TAX_RATE
            tax = min(price - 1, max(1, math.ceil(price * rate)))
        seller_net = max(1, price - tax)

        result_extra: dict[str, Any] = {}
        if item_type == "DRAGON":
            duid = str(row["dragon_uid"])
            cnt_cur = await db.execute("SELECT COUNT(*) FROM player_dragons WHERE user_id = ?", (seller_id,))
            if int((await cnt_cur.fetchone())[0]) <= 1:
                raise ValueError("Người bán hiện chỉ còn duy nhất 1 con rồng — giao dịch đã bị chặn để bảo vệ tài khoản.")
            from bot.engine.island_engine import assert_storage_space_in_tx

            await assert_storage_space_in_tx(db, buyer_id, needed=1)
            d_cur = await db.execute(
                "SELECT * FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
                (duid, seller_id),
            )
            drow = await d_cur.fetchone()
            if drow is None or drow["status"] != "IDLE":
                raise ValueError("Con rồng này hiện không còn ở trạng thái sẵn sàng giao dịch.")
            if int(drow["trade_count"] or 0) >= MAX_DRAGON_TRADES:
                raise ValueError("🔒 Con rồng này đã bị **Khóa Trade (Soulbound)**, không thể giao dịch thêm lần nữa!")
            if await is_dragon_training(db, duid) or await is_dragon_on_expedition(db, duid):
                raise ValueError("Con rồng này đang bận rèn luyện/thám hiểm, tạm chưa thể sang tên.")
            sp = catalog.dragons[str(drow["species_id"])]
            result_extra = {
                "dragon_uid": duid,
                "species_id": sp.id,
                "name_vi": sp.name_vi,
                "rarity": sp.rarity,
                "level": int(drow["level"]),
                "stars": int(drow["stars"]),
                "is_shiny": bool(drow["is_shiny"]),
            }
        elif item_type == "EQUIPMENT":
            eq_uid = str(row["equipment_uid"])
            ecur = await db.execute(
                "SELECT * FROM player_equipment WHERE equip_uid = ? AND user_id = ?",
                (eq_uid, seller_id),
            )
            erow = await ecur.fetchone()
            if erow is None:
                raise ValueError("Trang bị này không còn thuộc sở hữu của người bán.")
            if erow["equipped_dragon_uid"]:
                raise ValueError("Trang bị đang được gắn trên rồng, tạm chưa thể giao dịch.")
            if int(erow["trade_count"] or 0) >= MAX_EQUIP_TRADES:
                raise ValueError("🔒 Trang bị này đã bị **Khóa Giao Dịch (Soulbound)**, không thể giao dịch thêm!")
            result_extra = {
                "equipment_uid": eq_uid,
                "equipment": serialize_equipment_row(erow),
            }
        else:
            result_extra = {"food_amount": int(row["food_amount"])}

        # Deduct buyer payment & credit seller gross + separate floor tax row in ledger
        ref_base = f"market_buy:{listing_id}"
        item_label = (
            "Trade rồng"
            if item_type == "DRAGON"
            else ("Trade trang bị" if item_type == "EQUIPMENT" else "Trade trái cây")
        )
        await mutate_currency_in_tx(
            db, buyer_id, curr, -price, reason=f"Mua {item_label} #{listing_id}", ref_id=f"{ref_base}:pay", ts=ts, track_gem_spend=False
        )
        if tax > 0:
            await mutate_currency_in_tx(
                db, seller_id, curr, price, reason=f"Bán {item_label} #{listing_id}", ref_id=f"{ref_base}:recv", ts=ts
            )
            await mutate_currency_in_tx(
                db,
                seller_id,
                curr,
                -tax,
                reason=f"Thuế sàn {item_label} #{listing_id} ({int(round(rate * 100))}%)",
                ref_id=f"{ref_base}:tax",
                ts=ts,
                track_gem_spend=False,
            )
        else:
            await mutate_currency_in_tx(
                db, seller_id, curr, seller_net, reason=f"Bán {item_label} #{listing_id}", ref_id=f"{ref_base}:recv", ts=ts
            )

        upd = await db.execute(
            """
            UPDATE market_listings
            SET status = 'COMPLETED', buyer_id = ?, sold_at = ?, version = version + 1
            WHERE listing_id = ? AND status = 'OPEN' AND version = ?
            """,
            (buyer_id, ts, listing_id, ver),
        )
        if upd.rowcount != 1:
            raise ValueError("Tin rao bán vừa được người khác mua trước đó 1 tích tắc!")

        if item_type == "DRAGON":
            duid = str(row["dragon_uid"])
            # Remove from seller's arena team, Bo3 squads & habitat cleanly -> arrives in buyer's Storage (Kho Rồng)
            await db.execute("DELETE FROM player_arena_teams WHERE dragon_uid = ?", (duid,))
            await db.execute("DELETE FROM player_arena_squads WHERE dragon_uid = ?", (duid,))
            await db.execute(
                "UPDATE player_dragons SET user_id = ?, habitat_id = NULL, trade_count = trade_count + 1 WHERE dragon_uid = ?",
                (buyer_id, duid),
            )
            await db.execute(
                "UPDATE player_equipment SET equipped_dragon_uid = NULL WHERE equipped_dragon_uid = ?",
                (duid,),
            )
            result_extra["trade_locked"] = True
        elif item_type == "EQUIPMENT":
            eq_uid = str(row["equipment_uid"])
            await db.execute(
                "UPDATE player_equipment SET user_id = ?, equipped_dragon_uid = NULL, trade_count = trade_count + 1 WHERE equip_uid = ?",
                (buyer_id, eq_uid),
            )
            result_extra["trade_locked"] = True
        else:
            await mutate_currency_in_tx(
                db,
                buyer_id,
                "food",
                int(row["food_amount"]),
                reason=f"Nhận {item_label} #{listing_id}",
                ref_id=f"{ref_base}:food",
                ts=ts,
            )

        s_cur = await db.execute("SELECT username FROM players WHERE user_id = ?", (seller_id,))
        srow = await s_cur.fetchone()
        seller_name = (srow["username"] if srow and srow["username"] else f"Player {seller_id}")

        await db.execute("COMMIT")
        return {
            "listing_id": listing_id,
            "item_type": item_type,
            "seller_id": seller_id,
            "seller_name": seller_name,
            "buyer_id": buyer_id,
            "price_currency": curr,
            "price_amount": price,
            "tax_amount": tax,
            "seller_net": seller_net,
            **result_extra,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def cancel_market_listing(
    db: aiosqlite.Connection,
    listing_id: int,
    requester_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Cancel an OPEN listing (seller only) and refund escrowed Food if applicable."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT * FROM market_listings WHERE listing_id = ?", (listing_id,))
        row = await cur.fetchone()
        if row is None or row["status"] != "OPEN":
            raise ValueError("Tin rao bán không tồn tại hoặc đã hoàn tất/hủy.")
        if int(row["seller_id"]) != requester_id:
            raise ValueError("Chỉ người đăng bán mới có quyền hủy tin này.")

        upd = await db.execute(
            "UPDATE market_listings SET status = 'CANCELLED', version = version + 1 WHERE listing_id = ? AND status = 'OPEN'",
            (listing_id,),
        )
        if upd.rowcount != 1:
            raise ValueError("Tin rao bán vừa được mua trước khi hủy.")

        refunded_food = 0
        if row["item_type"] == "FOOD" and int(row["food_amount"]) > 0:
            refunded_food = int(row["food_amount"])
            await mutate_currency_in_tx(
                db,
                requester_id,
                "food",
                refunded_food,
                reason=f"Hoàn trái cây hủy Trade #{listing_id}",
                ref_id=f"market_cancel:{listing_id}",
                ts=ts,
            )

        await db.execute("COMMIT")
        return {
            "listing_id": listing_id,
            "item_type": str(row["item_type"]),
            "refunded_food": refunded_food,
            "dragon_uid": row["dragon_uid"],
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def list_open_market_listings(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    item_type: str | None = None,
) -> list[dict[str, Any]]:
    where = "m.status = 'OPEN'"
    params: list[Any] = []
    if item_type in ("DRAGON", "FOOD", "EQUIPMENT"):
        where += " AND m.item_type = ?"
        params.append(item_type)
    cur = await db.execute(
        f"""
        SELECT m.*, p.username AS seller_name,
               d.species_id, d.level, d.stars, d.is_shiny, d.nickname,
               e.slot_type AS eq_slot_type, e.rarity AS eq_rarity, e.enhance_level AS eq_enhance_level,
               e.substats_json AS eq_substats_json, e.trade_count AS eq_trade_count, e.created_at AS eq_created_at
        FROM market_listings m
        JOIN players p ON p.user_id = m.seller_id
        LEFT JOIN player_dragons d ON d.dragon_uid = m.dragon_uid
        LEFT JOIN player_equipment e ON e.equip_uid = m.equipment_uid
        WHERE {where}
        ORDER BY m.created_at DESC
        LIMIT 30
        """,
        tuple(params),
    )
    out: list[dict[str, Any]] = []
    for r in await cur.fetchall():
        d = dict(r)
        if d["item_type"] == "DRAGON" and d.get("species_id"):
            sp = catalog.dragons.get(str(d["species_id"]))
            d["name_vi"] = sp.name_vi if sp else f"#{d['species_id']}"
            d["rarity"] = sp.rarity if sp else "?"
        elif d["item_type"] == "EQUIPMENT" and d.get("eq_slot_type"):
            eq_row = {
                "equip_uid": d["equipment_uid"],
                "user_id": d["seller_id"],
                "slot_type": d["eq_slot_type"],
                "rarity": d["eq_rarity"],
                "enhance_level": d["eq_enhance_level"],
                "substats_json": d["eq_substats_json"],
                "equipped_dragon_uid": None,
                "trade_count": d["eq_trade_count"],
                "created_at": d["eq_created_at"],
            }
            eq_ser = serialize_equipment_row(eq_row, is_listed=True)
            d["equipment"] = eq_ser
            d["name_vi"] = eq_ser["title_vi"]
            d["rarity"] = eq_ser["rarity"]
        out.append(d)
    return out
