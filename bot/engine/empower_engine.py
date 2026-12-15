from __future__ import annotations

import math
import time
from typing import Any

import aiosqlite

from bot.engine.catalog import EMPOWER_ORB_COSTS, GameCatalog, MAX_STARS
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.joker_engine import deduct_orbs_with_joker_in_tx
from bot.engine.market_engine import is_dragon_listed, is_dragon_on_expedition, is_dragon_on_tavern_bounty
from bot.engine.skill_engine import is_dragon_training
from bot.engine.vip_engine import apply_vip_time, get_player_vip_level, get_vip_spec

SUMMON_ORB_COSTS: dict[str, int] = {
    "C": 40,
    "R": 60,
    "VR": 80,
    "E": 100,
    "L": 120,
    "M": 150,
    "H": 200,
}

# Gold sinks preventing free Recall <-> Summon <-> Hatch infinite loops
RECALL_GOLD_COSTS: dict[str, int] = {
    "C": 5_000,
    "R": 8_000,
    "VR": 15_000,
    "E": 25_000,
    "L": 40_000,
    "M": 60_000,
    "H": 90_000,
}

SUMMON_GOLD_COSTS: dict[str, int] = {
    "C": 10_000,
    "R": 18_000,
    "VR": 30_000,
    "E": 50_000,
    "L": 85_000,
    "M": 130_000,
    "H": 200_000,
}

EMPOWER_BASE_GOLD_BY_STAR: dict[int, int] = {
    1: 80_000,
    2: 180_000,
    3: 350_000,
    4: 700_000,
    5: 1_300_000,
}

EMPOWER_RARITY_GOLD_MULT: dict[str, float] = {
    "C": 0.5,
    "R": 0.75,
    "VR": 1.0,
    "E": 1.4,
    "L": 2.0,
    "M": 2.8,
    "H": 3.5,
}


def calc_recall_gold_cost(rarity: str) -> int:
    return int(RECALL_GOLD_COSTS.get(rarity, 5_000))


def calc_summon_gold_cost(rarity: str) -> int:
    return int(SUMMON_GOLD_COSTS.get(rarity, 10_000))


def calc_empower_gold_cost(rarity: str, target_star: int) -> int:
    base = int(EMPOWER_BASE_GOLD_BY_STAR.get(int(target_star), 80_000))
    mult = float(EMPOWER_RARITY_GOLD_MULT.get(rarity, 1.0))
    return max(10_000, int(round((base * mult) / 5_000.0) * 5_000))

TRADE_FEE_GOLD = 10_000
ORB_TAX_RATE = 0.10
ORB_VIP_TAX_RATE = 0.05


def calc_orb_trade_tax(amount: int, vip_level: int = 0) -> int:
    """Calculate orb floor tax (10%, VIP 3+: 5%, min 1 orb when amount >= 2)."""
    if amount < 2:
        return 0
    rate = ORB_VIP_TAX_RATE if get_vip_spec(vip_level).market_gold_tax_free else ORB_TAX_RATE
    return min(amount - 1, max(1, math.ceil(amount * rate)))


def calc_recall_orbs(level: int) -> int:
    if level >= 30:
        return 100
    if level >= 20:
        return 80
    if level >= 10:
        return 60
    return 40


async def get_player_orbs(db: aiosqlite.Connection, user_id: int) -> dict[str, int]:
    cur = await db.execute(
        "SELECT species_id, amount FROM player_orbs WHERE user_id = ? AND amount > 0 ORDER BY amount DESC",
        (user_id,),
    )
    return {str(r["species_id"]): int(r["amount"]) for r in await cur.fetchall()}


async def grant_orbs_in_tx(
    db: aiosqlite.Connection,
    user_id: int,
    species_id: str,
    amount: int,
) -> int:
    if amount <= 0:
        raise ValueError("Orb amount must be positive")
    await db.execute(
        """
        INSERT INTO player_orbs (user_id, species_id, amount) VALUES (?, ?, ?)
        ON CONFLICT(user_id, species_id) DO UPDATE SET amount = amount + excluded.amount
        """,
        (user_id, species_id, int(amount)),
    )
    cur = await db.execute(
        "SELECT amount FROM player_orbs WHERE user_id = ? AND species_id = ?",
        (user_id, species_id),
    )
    return int((await cur.fetchone())[0])


async def deduct_orbs_in_tx(
    db: aiosqlite.Connection,
    user_id: int,
    species_id: str,
    amount: int,
) -> int:
    if amount <= 0:
        raise ValueError("Orb amount must be positive")
    cur = await db.execute(
        "SELECT amount FROM player_orbs WHERE user_id = ? AND species_id = ?",
        (user_id, species_id),
    )
    row = await cur.fetchone()
    have = int(row[0]) if row is not None else 0
    if have < amount:
        raise ValueError(f"Không đủ Mảnh Rồng #{species_id}: đang có {have}, cần {amount}.")
    new_amt = have - amount
    await db.execute(
        "UPDATE player_orbs SET amount = ? WHERE user_id = ? AND species_id = ?",
        (new_amt, user_id, species_id),
    )
    return new_amt


async def recall_dragon(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    dragon_uid: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Recall (dismantle) a duplicate IDLE dragon into Orbs, charging a Gold service fee."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cnt_cur = await db.execute("SELECT COUNT(*) FROM player_dragons WHERE user_id = ?", (user_id,))
        if int((await cnt_cur.fetchone())[0]) <= 1:
            raise ValueError("Không thể phân rã con rồng cuối cùng của bạn!")

        cur = await db.execute(
            "SELECT * FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, user_id),
        )
        row = await cur.fetchone()
        if row is None:
            raise ValueError("Không tìm thấy con rồng này.")
        if row["status"] != "IDLE":
            raise ValueError(f"Rồng đang bận ({row['status']}), không thể phân rã.")
        if int(row["trade_count"] or 0) >= 1:
            raise ValueError(
                "🔒 Rồng này đã bị **Khóa Giao Dịch (Trade-Locked)** nên không thể Phân Mảnh/Phân Rã "
                "(chống lách luật chuyển đổi sang Mảnh để giao dịch)!"
            )
        if await is_dragon_training(db, dragon_uid):
            raise ValueError("Rồng đang rèn luyện kỹ năng trong Trung Tâm Rèn Luyện, không thể phân rã.")
        if await is_dragon_listed(db, dragon_uid):
            raise ValueError("Rồng đang được đăng bán trên Chợ (`/trade`), hãy hủy tin bán trước khi phân rã.")
        if await is_dragon_on_expedition(db, dragon_uid):
            raise ValueError("Rồng đang đi Thám Hiểm (`/thamhiem`), không thể phân rã.")
        if await is_dragon_on_tavern_bounty(db, dragon_uid):
            raise ValueError("Rồng đang đi Ủy Thác Quán Rượu, không thể phân rã.")

        # Protect equipped Dragon Perks from accidental permanent loss on CASCADE delete
        pk_cur = await db.execute(
            "SELECT COUNT(*) FROM dragon_perks WHERE dragon_uid = ?",
            (dragon_uid,),
        )
        if int((await pk_cur.fetchone())[0]) > 0:
            raise ValueError("💎 Rồng đang khảm Ngọc Rồng (`/ngoc`), hãy tháo Ngọc trước khi phân rã để tránh mất Ngọc!")

        # Belt-and-suspenders: ensure not in an active breeding slot, then clean finished historical rows (FK guard)
        ab_cur = await db.execute(
            "SELECT 1 FROM breeding_slots WHERE claimed = 0 AND (parent1_uid = ? OR parent2_uid = ?) LIMIT 1",
            (dragon_uid, dragon_uid),
        )
        if await ab_cur.fetchone() is not None:
            raise ValueError("Rồng đang trong Chuồng Lai (`/lai`), không thể phân rã.")

        sp = catalog.dragons[row["species_id"]]
        cost_gold = calc_recall_gold_cost(sp.rarity)
        new_gold = await mutate_currency_in_tx(
            db, user_id, "gold", -cost_gold, reason=f"recall:{sp.id}:{dragon_uid}", ts=ts
        )
        orbs = calc_recall_orbs(int(row["level"]))
        await db.execute(
            "DELETE FROM breeding_slots WHERE claimed = 1 AND (parent1_uid = ? OR parent2_uid = ?)",
            (dragon_uid, dragon_uid),
        )
        await db.execute(
            "UPDATE resonance_crystal_slots SET dragon_uid = NULL WHERE dragon_uid = ?",
            (dragon_uid,),
        )
        await db.execute(
            "UPDATE player_equipment SET equipped_dragon_uid = NULL WHERE equipped_dragon_uid = ?",
            (dragon_uid,),
        )
        await db.execute("DELETE FROM player_dragons WHERE dragon_uid = ?", (dragon_uid,))
        total_orbs = await grant_orbs_in_tx(db, user_id, sp.id, orbs)
        await db.execute("COMMIT")
        return {
            "species_id": sp.id,
            "name_vi": sp.name_vi,
            "orbs_gained": orbs,
            "total_orbs": total_orbs,
            "cost_gold": cost_gold,
            "new_gold_balance": new_gold,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def empower_dragon(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    dragon_uid: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Empower a dragon +1 Star (0★ -> 5★) by spending its matching species Orbs (+ optional Joker Orbs)."""
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT * FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, user_id),
        )
        row = await cur.fetchone()
        if row is None:
            raise ValueError("Không tìm thấy con rồng này.")
        if row["status"] != "IDLE":
            raise ValueError(f"Rồng đang bận ({row['status']}), không thể nâng sao.")
        cur_stars = int(row["stars"])
        if cur_stars >= MAX_STARS:
            raise ValueError(f"Rồng đã đạt tối đa {MAX_STARS}★!")

        next_star = cur_stars + 1
        cost_orbs = EMPOWER_ORB_COSTS[next_star]
        sp = catalog.dragons[row["species_id"]]
        cost_gold = calc_empower_gold_cost(sp.rarity, next_star)
        ts = int(now if now is not None else time.time())
        spend = await deduct_orbs_with_joker_in_tx(db, user_id, sp.id, sp.rarity, cost_orbs, now=ts)
        new_gold = await mutate_currency_in_tx(
            db, user_id, "gold", -cost_gold, reason=f"empower:{sp.id}:s{next_star}", ts=ts
        )

        await db.execute(
            "UPDATE player_dragons SET stars = ? WHERE dragon_uid = ?",
            (next_star, dragon_uid),
        )
        await db.execute("COMMIT")
        return {
            "dragon_uid": dragon_uid,
            "species_id": sp.id,
            "name_vi": sp.name_vi,
            "new_stars": next_star,
            "orbs_spent": cost_orbs,
            "real_orbs_spent": spend["real_spent"],
            "joker_orbs_used": spend["joker_spent"],
            "happy_hour": spend["happy_hour"],
            "remaining_orbs": spend["remaining_real"],
            "cost_gold": cost_gold,
            "new_gold_balance": new_gold,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def summon_dragon_from_orbs(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    species_id: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Spend Orbs to summon a dragon egg directly into a free Hatchery slot."""
    if species_id not in catalog.dragons:
        raise ValueError(f"Mã rồng không tồn tại: {species_id}")
    sp = catalog.dragons[species_id]
    cost_orbs = SUMMON_ORB_COSTS[sp.rarity]
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        p_cur = await db.execute("SELECT max_hatch_slots FROM players WHERE user_id = ?", (user_id,))
        prow = await p_cur.fetchone()
        if prow is None:
            raise ValueError(f"Player {user_id} not found")
        max_hatch = int(prow["max_hatch_slots"])
        h_cur = await db.execute(
            "SELECT slot_index FROM hatchery_slots WHERE user_id = ? AND claimed = 0",
            (user_id,),
        )
        used = {int(r[0]) for r in await h_cur.fetchall()}
        free_slot = next((i for i in range(1, max_hatch + 1) if i not in used), None)
        if free_slot is None:
            raise ValueError(f"Nhà Ấp Trứng đã đầy ({len(used)}/{max_hatch}). Hãy nở bớt trứng trước!")

        spend = await deduct_orbs_with_joker_in_tx(db, user_id, sp.id, sp.rarity, cost_orbs, now=ts)
        cost_gold = calc_summon_gold_cost(sp.rarity)
        new_gold = await mutate_currency_in_tx(
            db, user_id, "gold", -cost_gold, reason=f"summon:{sp.id}", ts=ts
        )
        vip_lv = await get_player_vip_level(db, user_id)
        hatch_sec = apply_vip_time(max(300, sp.hatch_seconds // 2), vip_lv)
        ins = await db.execute(
            """
            INSERT INTO hatchery_slots (user_id, slot_index, species_id, is_shiny, source, started_at, finish_at, claimed)
            VALUES (?, ?, ?, 0, 'SUMMON', ?, ?, 0)
            """,
            (user_id, free_slot, sp.id, ts, ts + hatch_sec),
        )
        await db.execute("COMMIT")
        return {
            "hatch_slot_id": ins.lastrowid,
            "slot_index": free_slot,
            "species_id": sp.id,
            "name_vi": sp.name_vi,
            "rarity": sp.rarity,
            "orbs_spent": cost_orbs,
            "real_orbs_spent": spend["real_spent"],
            "joker_orbs_used": spend["joker_spent"],
            "happy_hour": spend["happy_hour"],
            "remaining_orbs": spend["remaining_real"],
            "cost_gold": cost_gold,
            "new_gold_balance": new_gold,
            "hatch_seconds": hatch_sec,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


# ==================== 13-PLAYER ORB TRADE HUB ====================


async def create_trade_offer(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    proposer_id: int,
    give_species_id: str,
    want_species_id: str,
    amount: int,
    target_id: int | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    if give_species_id == want_species_id:
        raise ValueError("Không thể đổi 2 loài giống hệt nhau.")
    if give_species_id not in catalog.dragons or want_species_id not in catalog.dragons:
        raise ValueError("Mã loài rồng không hợp lệ.")
    if amount <= 0 or amount > 200:
        raise ValueError("Số lượng mảnh giao dịch phải từ 1 đến 200.")
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        # Escrow proposer's Orbs + Gold listing fee
        await mutate_currency_in_tx(db, proposer_id, "gold", -TRADE_FEE_GOLD, "Phí đăng tin Trade mảnh", ts=ts)
        rem = await deduct_orbs_in_tx(db, proposer_id, give_species_id, amount)
        cur = await db.execute(
            """
            INSERT INTO trade_offers (proposer_id, target_id, give_species_id, want_species_id, amount, status, version, created_at)
            VALUES (?, ?, ?, ?, ?, 'OPEN', 1, ?)
            """,
            (proposer_id, target_id, give_species_id, want_species_id, amount, ts),
        )
        trade_id = cur.lastrowid
        await db.execute("COMMIT")
        return {
            "trade_id": trade_id,
            "give_species_id": give_species_id,
            "want_species_id": want_species_id,
            "amount": amount,
            "remaining_give_orbs": rem,
            "fee_gold": TRADE_FEE_GOLD,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def accept_trade_offer(
    db: aiosqlite.Connection,
    trade_id: int,
    acceptor_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Atomically swap escrowed Orbs using optimistic version locking, with 10% (VIP 3+: 5%) orb floor tax."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT * FROM trade_offers WHERE trade_id = ?", (trade_id,))
        row = await cur.fetchone()
        if row is None or row["status"] != "OPEN":
            raise ValueError("Lệnh trao đổi không tồn tại hoặc đã hoàn tất/hủy.")
        proposer_id = int(row["proposer_id"])
        if acceptor_id == proposer_id:
            raise ValueError("Bạn không thể tự khớp lệnh trao đổi của chính mình.")
        if row["target_id"] is not None and int(row["target_id"]) != acceptor_id:
            raise ValueError("Lệnh trao đổi riêng này dành cho người chơi khác.")

        amt = int(row["amount"])
        give_sid = str(row["give_species_id"])
        want_sid = str(row["want_species_id"])
        ver = int(row["version"])

        proposer_vip = await get_player_vip_level(db, proposer_id)
        acceptor_vip = await get_player_vip_level(db, acceptor_id)
        proposer_tax = calc_orb_trade_tax(amt, proposer_vip)
        acceptor_tax = calc_orb_trade_tax(amt, acceptor_vip)
        proposer_net = max(1, amt - proposer_tax)
        acceptor_net = max(1, amt - acceptor_tax)

        await deduct_orbs_in_tx(db, acceptor_id, want_sid, amt)
        upd = await db.execute(
            """
            UPDATE trade_offers
            SET status = 'COMPLETED', acceptor_id = ?, proposer_tax = ?, acceptor_tax = ?, completed_at = ?, version = version + 1
            WHERE trade_id = ? AND status = 'OPEN' AND version = ?
            """,
            (acceptor_id, proposer_tax, acceptor_tax, ts, trade_id, ver),
        )
        if upd.rowcount != 1:
            raise ValueError("Lệnh trao đổi vừa bị thay đổi bởi người khác.")

        await grant_orbs_in_tx(db, acceptor_id, give_sid, acceptor_net)
        await grant_orbs_in_tx(db, proposer_id, want_sid, proposer_net)

        p_cur = await db.execute(
            "SELECT user_id, username FROM players WHERE user_id IN (?, ?)",
            (proposer_id, acceptor_id),
        )
        names = {int(r["user_id"]): str(r["username"] or f"Player {r['user_id']}") for r in await p_cur.fetchall()}

        await db.execute("COMMIT")
        return {
            "trade_id": trade_id,
            "proposer_id": proposer_id,
            "proposer_name": names.get(proposer_id, f"Player {proposer_id}"),
            "acceptor_id": acceptor_id,
            "acceptor_name": names.get(acceptor_id, f"Player {acceptor_id}"),
            "give_species_id": give_sid,
            "want_species_id": want_sid,
            "amount": amt,
            "proposer_tax": proposer_tax,
            "acceptor_tax": acceptor_tax,
            "proposer_net": proposer_net,
            "acceptor_net": acceptor_net,
            "completed_at": ts,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def cancel_trade_offer(
    db: aiosqlite.Connection,
    trade_id: int,
    requester_id: int,
) -> dict[str, Any]:
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT * FROM trade_offers WHERE trade_id = ?", (trade_id,))
        row = await cur.fetchone()
        if row is None or row["status"] != "OPEN":
            raise ValueError("Không thể hủy lệnh này (đã khớp hoặc đã hủy).")
        if int(row["proposer_id"]) != requester_id:
            raise ValueError("Chỉ người tạo lệnh mới được hủy.")
        upd = await db.execute(
            "UPDATE trade_offers SET status = 'CANCELLED', version = version + 1 WHERE trade_id = ? AND status = 'OPEN'",
            (trade_id,),
        )
        if upd.rowcount != 1:
            raise ValueError("Lệnh vừa bị khớp trước khi hủy.")
        refunded_total = await grant_orbs_in_tx(db, requester_id, str(row["give_species_id"]), int(row["amount"]))
        await db.execute("COMMIT")
        return {
            "trade_id": trade_id,
            "refunded_species_id": str(row["give_species_id"]),
            "refunded_amount": int(row["amount"]),
            "total_orbs": refunded_total,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def list_open_trades(db: aiosqlite.Connection) -> list[dict[str, Any]]:
    cur = await db.execute(
        """
        SELECT t.*, p.username AS proposer_name
        FROM trade_offers t
        JOIN players p ON p.user_id = t.proposer_id
        WHERE t.status = 'OPEN'
        ORDER BY t.created_at DESC LIMIT 20
        """
    )
    return [dict(r) for r in await cur.fetchall()]
