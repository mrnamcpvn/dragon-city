from __future__ import annotations

import datetime
import time
from typing import Any

import aiosqlite

from bot.engine.catalog import GameCatalog, RARITY_META
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.empower_engine import grant_orbs_in_tx
from bot.engine.equipment_engine import serialize_equipment_row

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))


def _fmt_vn_time(ts: int | None) -> str:
    if not ts:
        return "—"
    dt = datetime.datetime.fromtimestamp(int(ts), tz=VN_TZ)
    return dt.strftime("%H:%M %d/%m")


def _fmt_price(currency: str, amount: int) -> str:
    icon = "💎" if currency == "gems" else "🪙"
    return f"{int(amount):,} {icon}"


def _dragon_meta(catalog: GameCatalog, species_id: str | None) -> dict[str, Any]:
    sid = str(species_id or "").zfill(3) if species_id else ""
    sp = catalog.dragons.get(sid)
    if sp is None:
        return {
            "species_id": sid,
            "name_vi": f"#{sid}" if sid else "Rồng",
            "rarity": "C",
            "rarity_color": "#94a3b8",
            "sprite": "",
        }
    rmeta = RARITY_META[sp.rarity]
    return {
        "species_id": sp.id,
        "name_vi": sp.name_vi,
        "rarity": sp.rarity,
        "rarity_color": rmeta["color"],
        "sprite": f"/assets/dragons/{sp.id}_{sp.slug}/lord.webp",
    }


async def get_unified_trades_snapshot(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    *,
    include_history: bool = True,
    limit: int = 40,
) -> dict[str, Any]:
    """
    Aggregate all 3 Dragon Realm trade channels into a unified, JSON-ready snapshot:
      1. Dragon Market (`market_listings` where item_type = 'DRAGON')
      2. Food Market (`market_listings` where item_type = 'FOOD')
      3. Orb Swap Hub (`trade_offers`)
    """
    m_where = "" if include_history else "WHERE m.status = 'OPEN'"
    m_cur = await db.execute(
        f"""
        SELECT m.*,
               sp.username AS seller_name,
               bp.username AS buyer_name,
               d.species_id, d.level, d.stars, d.is_shiny, d.nickname,
               e.slot_type AS eq_slot_type, e.rarity AS eq_rarity, e.enhance_level AS eq_enhance_level,
               e.substats_json AS eq_substats_json, e.trade_count AS eq_trade_count, e.created_at AS eq_created_at
        FROM market_listings m
        LEFT JOIN players sp ON sp.user_id = m.seller_id
        LEFT JOIN players bp ON bp.user_id = m.buyer_id
        LEFT JOIN player_dragons d ON d.dragon_uid = m.dragon_uid
        LEFT JOIN player_equipment e ON e.equip_uid = m.equipment_uid
        {m_where}
        ORDER BY CASE WHEN m.status = 'OPEN' THEN 0 ELSE 1 END ASC, m.listing_id DESC
        LIMIT ?
        """,
        (int(limit),),
    )
    market_out: list[dict[str, Any]] = []
    for r in await m_cur.fetchall():
        row = dict(r)
        item_type = str(row["item_type"])
        curr = str(row["price_currency"])
        price = int(row["price_amount"])
        price_label = _fmt_price(curr, price)
        seller_name = str(row.get("seller_name") or f"Player {row['seller_id']}")
        buyer_name = str(row.get("buyer_name") or (f"Player {row['buyer_id']}" if row.get("buyer_id") else ""))

        if item_type == "DRAGON":
            dm = _dragon_meta(catalog, row.get("species_id"))
            lv = int(row.get("level") or 1)
            stars = int(row.get("stars") or 0)
            shiny = bool(row.get("is_shiny"))
            star_txt = f" {stars}★" if stars else ""
            shiny_txt = " ✨" if shiny else ""
            title = f"#{dm['species_id']} {row.get('nickname') or dm['name_vi']} ({dm['rarity']} • Lv.{lv}{star_txt}{shiny_txt})"
            notif_body = f"{seller_name} đăng bán {title} giá {price_label}"
            entry = {
                "listing_id": int(row["listing_id"]),
                "item_type": "DRAGON",
                "status": str(row["status"]),
                "version": int(row["version"]),
                "seller_id": int(row["seller_id"]),
                "seller_id_str": str(row["seller_id"]),
                "seller_name": seller_name,
                "buyer_id": int(row["buyer_id"]) if row.get("buyer_id") is not None else None,
                "buyer_id_str": str(row["buyer_id"]) if row.get("buyer_id") is not None else "",
                "buyer_name": buyer_name,
                "dragon_uid": row.get("dragon_uid"),
                "species_id": dm["species_id"],
                "name_vi": row.get("nickname") or dm["name_vi"],
                "rarity": dm["rarity"],
                "rarity_color": dm["rarity_color"],
                "sprite": dm["sprite"],
                "level": lv,
                "stars": stars,
                "is_shiny": shiny,
                "food_amount": 0,
                "price_currency": curr,
                "price_amount": price,
                "price_label": price_label,
                "title": title,
                "notif_body": notif_body,
                "created_at": int(row["created_at"]),
                "created_at_str": _fmt_vn_time(row["created_at"]),
                "sold_at_str": _fmt_vn_time(row.get("sold_at")),
            }
        elif item_type == "EQUIPMENT":
            eq_row = {
                "equip_uid": row.get("equipment_uid") or "",
                "user_id": row["seller_id"],
                "slot_type": row.get("eq_slot_type") or "CLAW",
                "rarity": row.get("eq_rarity") or "GREEN",
                "enhance_level": row.get("eq_enhance_level") or 0,
                "substats_json": row.get("eq_substats_json") or "[]",
                "equipped_dragon_uid": None,
                "trade_count": row.get("eq_trade_count") or 0,
                "created_at": row.get("eq_created_at") or row["created_at"],
            }
            eq_ser = serialize_equipment_row(eq_row, is_listed=(row["status"] == "OPEN"))
            title = eq_ser["title_vi"]
            notif_body = f"{seller_name} đăng bán {title} giá {price_label}"
            entry = {
                "listing_id": int(row["listing_id"]),
                "item_type": "EQUIPMENT",
                "status": str(row["status"]),
                "version": int(row["version"]),
                "seller_id": int(row["seller_id"]),
                "seller_id_str": str(row["seller_id"]),
                "seller_name": seller_name,
                "buyer_id": int(row["buyer_id"]) if row.get("buyer_id") is not None else None,
                "buyer_id_str": str(row["buyer_id"]) if row.get("buyer_id") is not None else "",
                "buyer_name": buyer_name,
                "dragon_uid": None,
                "equipment_uid": row.get("equipment_uid"),
                "equipment": eq_ser,
                "species_id": "",
                "name_vi": title,
                "rarity": eq_ser["rarity"],
                "rarity_color": eq_ser["rarity_color"],
                "sprite": "",
                "level": eq_ser["enhance_level"],
                "stars": 0,
                "is_shiny": False,
                "food_amount": 0,
                "price_currency": curr,
                "price_amount": price,
                "price_label": price_label,
                "title": title,
                "notif_body": notif_body,
                "created_at": int(row["created_at"]),
                "created_at_str": _fmt_vn_time(row["created_at"]),
                "sold_at_str": _fmt_vn_time(row.get("sold_at")),
            }
        else:
            food_amt = int(row.get("food_amount") or 0)
            title = f"{food_amt:,} 🍖 Trái Cây"
            notif_body = f"{seller_name} đăng bán {title} giá {price_label}"
            entry = {
                "listing_id": int(row["listing_id"]),
                "item_type": "FOOD",
                "status": str(row["status"]),
                "version": int(row["version"]),
                "seller_id": int(row["seller_id"]),
                "seller_id_str": str(row["seller_id"]),
                "seller_name": seller_name,
                "buyer_id": int(row["buyer_id"]) if row.get("buyer_id") is not None else None,
                "buyer_id_str": str(row["buyer_id"]) if row.get("buyer_id") is not None else "",
                "buyer_name": buyer_name,
                "dragon_uid": None,
                "species_id": "",
                "name_vi": title,
                "rarity": "FOOD",
                "rarity_color": "#4ade80",
                "sprite": "",
                "level": 0,
                "stars": 0,
                "is_shiny": False,
                "food_amount": food_amt,
                "price_currency": curr,
                "price_amount": price,
                "price_label": price_label,
                "title": title,
                "notif_body": notif_body,
                "created_at": int(row["created_at"]),
                "created_at_str": _fmt_vn_time(row["created_at"]),
                "sold_at_str": _fmt_vn_time(row.get("sold_at")),
            }
        market_out.append(entry)

    o_where = "" if include_history else "WHERE t.status = 'OPEN'"
    o_cur = await db.execute(
        f"""
        SELECT t.*,
               pp.username AS proposer_name,
               tp.username AS target_name,
               ap.username AS acceptor_name
        FROM trade_offers t
        LEFT JOIN players pp ON pp.user_id = t.proposer_id
        LEFT JOIN players tp ON tp.user_id = t.target_id
        LEFT JOIN players ap ON ap.user_id = t.acceptor_id
        {o_where}
        ORDER BY CASE WHEN t.status = 'OPEN' THEN 0 ELSE 1 END ASC, t.trade_id DESC
        LIMIT ?
        """,
        (int(limit),),
    )
    orb_out: list[dict[str, Any]] = []
    for r in await o_cur.fetchall():
        row = dict(r)
        give_m = _dragon_meta(catalog, row["give_species_id"])
        want_m = _dragon_meta(catalog, row["want_species_id"])
        amt = int(row["amount"])
        proposer_name = str(row.get("proposer_name") or f"Player {row['proposer_id']}")
        target_id = int(row["target_id"]) if row.get("target_id") is not None else None
        target_name = str(row.get("target_name") or (f"Player {target_id}" if target_id else ""))
        acceptor_id = int(row["acceptor_id"]) if row.get("acceptor_id") is not None else None
        acceptor_name = str(row.get("acceptor_name") or (f"Player {acceptor_id}" if acceptor_id else ""))
        proposer_tax = int(row.get("proposer_tax") or 0)
        acceptor_tax = int(row.get("acceptor_tax") or 0)
        completed_at = int(row["completed_at"]) if row.get("completed_at") is not None else None
        title = f"{amt}x #{give_m['species_id']} {give_m['name_vi']} ⇄ #{want_m['species_id']} {want_m['name_vi']}"
        notif_body = f"{proposer_name} muốn đổi {title}" + (f" (riêng cho {target_name})" if target_id else "")
        orb_out.append(
            {
                "trade_id": int(row["trade_id"]),
                "status": str(row["status"]),
                "version": int(row["version"]),
                "proposer_id": int(row["proposer_id"]),
                "proposer_id_str": str(row["proposer_id"]),
                "proposer_name": proposer_name,
                "target_id": target_id,
                "target_id_str": str(target_id) if target_id is not None else "",
                "target_name": target_name,
                "acceptor_id": acceptor_id,
                "acceptor_id_str": str(acceptor_id) if acceptor_id is not None else "",
                "acceptor_name": acceptor_name,
                "proposer_tax": proposer_tax,
                "acceptor_tax": acceptor_tax,
                "proposer_net": max(0, amt - proposer_tax),
                "acceptor_net": max(0, amt - acceptor_tax),
                "give_species_id": give_m["species_id"],
                "give_name": give_m["name_vi"],
                "give_rarity": give_m["rarity"],
                "give_rarity_color": give_m["rarity_color"],
                "give_sprite": give_m["sprite"],
                "want_species_id": want_m["species_id"],
                "want_name": want_m["name_vi"],
                "want_rarity": want_m["rarity"],
                "want_rarity_color": want_m["rarity_color"],
                "want_sprite": want_m["sprite"],
                "amount": amt,
                "title": title,
                "notif_body": notif_body,
                "created_at": int(row["created_at"]),
                "created_at_str": _fmt_vn_time(row["created_at"]),
                "completed_at": completed_at,
                "completed_at_str": _fmt_vn_time(completed_at),
            }
        )

    open_market = [m for m in market_out if m["status"] == "OPEN"]
    open_orbs = [o for o in orb_out if o["status"] == "OPEN"]
    latest_open_market_id = max((m["listing_id"] for m in open_market), default=0)
    latest_open_orb_id = max((o["trade_id"] for o in open_orbs), default=0)
    fp_parts = [f"M{m['listing_id']}:{m['status']}:{m['version']}" for m in market_out[:25]] + [
        f"O{o['trade_id']}:{o['status']}:{o['version']}" for o in orb_out[:25]
    ]

    return {
        "market_listings": market_out,
        "orb_trades": orb_out,
        "open_market_count": len(open_market),
        "open_dragon_count": sum(1 for m in open_market if m["item_type"] == "DRAGON"),
        "open_food_count": sum(1 for m in open_market if m["item_type"] == "FOOD"),
        "open_equipment_count": sum(1 for m in open_market if m["item_type"] == "EQUIPMENT"),
        "open_orb_count": len(open_orbs),
        "latest_open_market_id": latest_open_market_id,
        "latest_open_orb_id": latest_open_orb_id,
        "fingerprint": "|".join(fp_parts),
        "server_ts": int(time.time()),
    }


async def admin_cancel_market_listing(
    db: aiosqlite.Connection,
    listing_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Admin override: cancel any OPEN Dragon/Food listing and atomically refund escrowed Food to the seller."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT * FROM market_listings WHERE listing_id = ?", (listing_id,))
        row = await cur.fetchone()
        if row is None or row["status"] != "OPEN":
            raise ValueError("Tin rao bán không tồn tại hoặc đã hoàn tất/hủy trước đó.")
        seller_id = int(row["seller_id"])
        upd = await db.execute(
            "UPDATE market_listings SET status = 'CANCELLED', version = version + 1 WHERE listing_id = ? AND status = 'OPEN'",
            (listing_id,),
        )
        if upd.rowcount != 1:
            raise ValueError("Tin rao bán vừa được mua trước khi Admin hủy.")

        refunded_food = 0
        if row["item_type"] == "FOOD" and int(row["food_amount"]) > 0:
            refunded_food = int(row["food_amount"])
            await mutate_currency_in_tx(
                db,
                seller_id,
                "food",
                refunded_food,
                reason=f"Admin hoàn trái cây hủy Trade #{listing_id}",
                ref_id=f"admin_m_cancel:{listing_id}",
                ts=ts,
            )

        await db.execute("COMMIT")
        return {
            "listing_id": listing_id,
            "seller_id": seller_id,
            "item_type": str(row["item_type"]),
            "refunded_food": refunded_food,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def admin_cancel_trade_offer(
    db: aiosqlite.Connection,
    trade_id: int,
) -> dict[str, Any]:
    """Admin override: cancel any OPEN Orb trade offer and atomically refund escrowed Orbs to the proposer."""
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT * FROM trade_offers WHERE trade_id = ?", (trade_id,))
        row = await cur.fetchone()
        if row is None or row["status"] != "OPEN":
            raise ValueError("Lệnh đổi mảnh không tồn tại hoặc đã khớp/hủy trước đó.")
        proposer_id = int(row["proposer_id"])
        upd = await db.execute(
            "UPDATE trade_offers SET status = 'CANCELLED', version = version + 1 WHERE trade_id = ? AND status = 'OPEN'",
            (trade_id,),
        )
        if upd.rowcount != 1:
            raise ValueError("Lệnh đổi mảnh vừa được khớp trước khi Admin hủy.")

        give_sid = str(row["give_species_id"])
        amt = int(row["amount"])
        total_orbs = await grant_orbs_in_tx(db, proposer_id, give_sid, amt)
        await db.execute("COMMIT")
        return {
            "trade_id": trade_id,
            "proposer_id": proposer_id,
            "refunded_species_id": give_sid,
            "refunded_amount": amt,
            "total_orbs": total_orbs,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
