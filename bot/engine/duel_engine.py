from __future__ import annotations

import time
import uuid
from typing import Any

import aiosqlite

from bot.engine.economy import mutate_currency_in_tx

MAX_DUEL_WAGER_GOLD = 50_000
MAX_SPECTATOR_BET_GOLD = 20_000


async def create_live_duel(
    db: aiosqlite.Connection,
    p1_id: int,
    p1_name: str,
    p2_id: int,
    p2_name: str,
    wager_gold: int = 0,
    now: int | None = None,
) -> dict[str, Any]:
    """Create an OPEN live PvP duel lobby (wagers are locked when P2 accepts)."""
    if p1_id == p2_id:
        raise ValueError("Không thể tự thách đấu chính mình!")
    wager = int(wager_gold)
    if wager < 0 or wager > MAX_DUEL_WAGER_GOLD:
        raise ValueError(f"Mức cược Vàng phải từ 0 đến {MAX_DUEL_WAGER_GOLD:,} 🪙!")
    ts = int(now if now is not None else time.time())
    duel_id = f"duel_{uuid.uuid4().hex[:12]}"

    await db.execute("BEGIN IMMEDIATE")
    try:
        if wager > 0:
            cur = await db.execute("SELECT gold FROM players WHERE user_id = ?", (p1_id,))
            row = await cur.fetchone()
            if row is None or int(row["gold"]) < wager:
                raise ValueError(f"Bạn không đủ **{wager:,} 🪙** để mở kèo thách đấu!")
        await db.execute(
            """
            INSERT INTO live_duels (duel_id, p1_id, p1_name, p2_id, p2_name, wager_gold, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'OPEN', ?)
            """,
            (duel_id, p1_id, p1_name, p2_id, p2_name, wager, ts),
        )
        await db.execute("COMMIT")
        return {
            "duel_id": duel_id,
            "p1_id": p1_id,
            "p1_name": p1_name,
            "p2_id": p2_id,
            "p2_name": p2_name,
            "wager_gold": wager,
            "status": "OPEN",
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_duel_bet_summary(db: aiosqlite.Connection, duel_id: str) -> dict[str, Any]:
    cur = await db.execute(
        "SELECT user_id, username, side, amount_gold FROM live_duel_bets WHERE duel_id = ? ORDER BY amount_gold DESC",
        (duel_id,),
    )
    rows = [dict(r) for r in await cur.fetchall()]
    pool_1 = sum(int(r["amount_gold"]) for r in rows if int(r["side"]) == 1)
    pool_2 = sum(int(r["amount_gold"]) for r in rows if int(r["side"]) == 2)
    return {
        "bets": rows,
        "pool_1": pool_1,
        "pool_2": pool_2,
        "total_pool": pool_1 + pool_2,
        "count_1": sum(1 for r in rows if int(r["side"]) == 1),
        "count_2": sum(1 for r in rows if int(r["side"]) == 2),
    }


async def place_spectator_bet(
    db: aiosqlite.Connection,
    duel_id: str,
    user_id: int,
    username: str,
    side: int,
    amount_gold: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Escrow spectator gold bet on side 1 or 2 while duel lobby is OPEN."""
    if side not in (1, 2):
        raise ValueError("Bên đặt cược không hợp lệ!")
    amt = int(amount_gold)
    if amt <= 0 or amt > MAX_SPECTATOR_BET_GOLD:
        raise ValueError(f"Mức cược khán giả phải từ 1 đến {MAX_SPECTATOR_BET_GOLD:,} 🪙!")
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        dcur = await db.execute("SELECT * FROM live_duels WHERE duel_id = ?", (duel_id,))
        duel = await dcur.fetchone()
        if duel is None:
            raise ValueError("Kèo thách đấu không tồn tại!")
        if str(duel["status"]) != "OPEN":
            raise ValueError("Kèo đã bắt đầu hoặc kết thúc — đã khóa sổ đặt cược khán giả!")
        if user_id in (int(duel["p1_id"]), int(duel["p2_id"])):
            raise ValueError("Hai đấu thủ không được tự đặt cược ở quỹ khán giả!")

        bcur = await db.execute(
            "SELECT side, amount_gold FROM live_duel_bets WHERE duel_id = ? AND user_id = ?",
            (duel_id, user_id),
        )
        existing = await bcur.fetchone()
        if existing is not None:
            if int(existing["side"]) != side:
                raise ValueError("Bạn đã cược cho bên kia rồi — không thể cược cả hai đầu!")
            new_total = int(existing["amount_gold"]) + amt
            if new_total > MAX_SPECTATOR_BET_GOLD:
                raise ValueError(f"Tổng tiền cược khán giả mỗi trận tối đa {MAX_SPECTATOR_BET_GOLD:,} 🪙!")
            await mutate_currency_in_tx(db, user_id, "gold", -amt, "duel_spectator_bet", ref_id=f"bet:{duel_id}:{user_id}:{new_total}", ts=ts)
            await db.execute(
                "UPDATE live_duel_bets SET amount_gold = ?, username = ? WHERE duel_id = ? AND user_id = ?",
                (new_total, username, duel_id, user_id),
            )
        else:
            new_total = amt
            await mutate_currency_in_tx(db, user_id, "gold", -amt, "duel_spectator_bet", ref_id=f"bet:{duel_id}:{user_id}:{new_total}", ts=ts)
            await db.execute(
                """
                INSERT INTO live_duel_bets (duel_id, user_id, username, side, amount_gold, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (duel_id, user_id, username, side, amt, ts),
            )
        await db.execute("COMMIT")
        summary = await get_duel_bet_summary(db, duel_id)
        return {"user_total_bet": new_total, "side": side, **summary}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def accept_live_duel(
    db: aiosqlite.Connection,
    duel_id: str,
    accepter_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Lock both fighters' wagers atomically and transition duel OPEN -> ACTIVE."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        dcur = await db.execute("SELECT * FROM live_duels WHERE duel_id = ?", (duel_id,))
        duel = await dcur.fetchone()
        if duel is None:
            raise ValueError("Kèo thách đấu không tồn tại!")
        if int(duel["p2_id"]) != accepter_id:
            raise ValueError("Chỉ người được thách đấu mới có thể bấm Chấp Nhận!")
        if str(duel["status"]) != "OPEN":
            raise ValueError("Kèo thách đấu này không còn ở trạng thái chờ!")

        wager = int(duel["wager_gold"])
        p1_id = int(duel["p1_id"])
        p2_id = int(duel["p2_id"])
        if wager > 0:
            await mutate_currency_in_tx(db, p1_id, "gold", -wager, "duel_wager_escrow", ref_id=f"duel_escrow:{duel_id}:p1", ts=ts)
            await mutate_currency_in_tx(db, p2_id, "gold", -wager, "duel_wager_escrow", ref_id=f"duel_escrow:{duel_id}:p2", ts=ts)

        await db.execute("UPDATE live_duels SET status = 'ACTIVE' WHERE duel_id = ?", (duel_id,))
        await db.execute("COMMIT")
        return dict(duel) | {"status": "ACTIVE"}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def cancel_live_duel(
    db: aiosqlite.Connection,
    duel_id: str,
    reason: str = "cancelled",
    now: int | None = None,
) -> dict[str, Any]:
    """Cancel an OPEN or ACTIVE duel and refund 100% of escrowed wagers & spectator bets."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        dcur = await db.execute("SELECT * FROM live_duels WHERE duel_id = ?", (duel_id,))
        duel = await dcur.fetchone()
        if duel is None:
            await db.execute("COMMIT")
            return {"already_closed": True}
        status = str(duel["status"])
        if status in ("SETTLED", "CANCELLED"):
            await db.execute("COMMIT")
            return {"already_closed": True}

        wager = int(duel["wager_gold"])
        if status == "ACTIVE" and wager > 0:
            await mutate_currency_in_tx(db, int(duel["p1_id"]), "gold", wager, f"duel_refund:{reason}", ref_id=f"duel_ref:{duel_id}:p1", ts=ts)
            await mutate_currency_in_tx(db, int(duel["p2_id"]), "gold", wager, f"duel_refund:{reason}", ref_id=f"duel_ref:{duel_id}:p2", ts=ts)

        bcur = await db.execute("SELECT user_id, amount_gold FROM live_duel_bets WHERE duel_id = ?", (duel_id,))
        refunded_bets = 0
        for b in await bcur.fetchall():
            uid = int(b["user_id"])
            amt = int(b["amount_gold"])
            await mutate_currency_in_tx(db, uid, "gold", amt, f"duel_bet_refund:{reason}", ref_id=f"bet_ref:{duel_id}:{uid}", ts=ts)
            refunded_bets += 1

        await db.execute(
            "UPDATE live_duels SET status = 'CANCELLED', settled_at = ? WHERE duel_id = ?",
            (ts, duel_id),
        )
        await db.execute("COMMIT")
        return {"already_closed": False, "refunded_bets": refunded_bets}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def settle_live_duel(
    db: aiosqlite.Connection,
    duel_id: str,
    winner_side: int,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Atomically settle an ACTIVE duel (100% zero-sum, idempotent):
    - Winner fighter receives wager * 2 (zero gold printed).
    - Spectator pool: if BOTH sides have bets, winning-side bettors split total_pool proportionally
      (any rounding remainder goes to the biggest winning bettor so sum == total_pool exactly!).
      If only ONE side had bets, all bets are refunded 100%.
    """
    if winner_side not in (1, 2):
        raise ValueError("winner_side phải là 1 hoặc 2")
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        dcur = await db.execute("SELECT * FROM live_duels WHERE duel_id = ?", (duel_id,))
        duel = await dcur.fetchone()
        if duel is None:
            raise ValueError("Kèo thách đấu không tồn tại!")
        if str(duel["status"]) == "SETTLED":
            await db.execute("COMMIT")
            return {"already_settled": True, "duel_id": duel_id}
        if str(duel["status"]) != "ACTIVE":
            raise ValueError("Kèo chưa ở trạng thái đang đấu!")

        p1_id, p2_id = int(duel["p1_id"]), int(duel["p2_id"])
        winner_uid = p1_id if winner_side == 1 else p2_id
        winner_name = str(duel["p1_name"]) if winner_side == 1 else str(duel["p2_name"])
        wager = int(duel["wager_gold"])
        wager_payout = wager * 2

        if wager_payout > 0:
            await mutate_currency_in_tx(
                db, winner_uid, "gold", wager_payout, "duel_wager_win", ref_id=f"duel_win:{duel_id}", ts=ts
            )

        bcur = await db.execute(
            "SELECT user_id, username, side, amount_gold FROM live_duel_bets WHERE duel_id = ? ORDER BY amount_gold DESC, user_id ASC",
            (duel_id,),
        )
        bets = [dict(r) for r in await bcur.fetchall()]
        pool_1 = sum(int(b["amount_gold"]) for b in bets if int(b["side"]) == 1)
        pool_2 = sum(int(b["amount_gold"]) for b in bets if int(b["side"]) == 2)
        total_pool = pool_1 + pool_2
        bet_payouts: dict[int, int] = {}
        bets_refunded = False

        if total_pool > 0:
            if pool_1 == 0 or pool_2 == 0:
                # One-sided pool -> refund everyone cleanly
                bets_refunded = True
                for b in bets:
                    uid = int(b["user_id"])
                    amt = int(b["amount_gold"])
                    await mutate_currency_in_tx(
                        db, uid, "gold", amt, "duel_bet_one_sided_refund", ref_id=f"bet_settle:{duel_id}:{uid}", ts=ts
                    )
                    bet_payouts[uid] = amt
            else:
                win_bets = [b for b in bets if int(b["side"]) == winner_side]
                win_pool = pool_1 if winner_side == 1 else pool_2
                distributed = 0
                shares: list[tuple[int, int]] = []
                for b in win_bets:
                    uid = int(b["user_id"])
                    share = (int(b["amount_gold"]) * total_pool) // win_pool
                    shares.append((uid, share))
                    distributed += share
                rem = total_pool - distributed
                if rem > 0 and shares:
                    shares[0] = (shares[0][0], shares[0][1] + rem)
                for uid, payout in shares:
                    if payout > 0:
                        await mutate_currency_in_tx(
                            db, uid, "gold", payout, "duel_bet_win", ref_id=f"bet_settle:{duel_id}:{uid}", ts=ts
                        )
                        bet_payouts[uid] = payout

        await db.execute(
            "UPDATE live_duels SET status = 'SETTLED', winner_side = ?, settled_at = ? WHERE duel_id = ?",
            (winner_side, ts, duel_id),
        )
        await db.execute("COMMIT")
        return {
            "already_settled": False,
            "duel_id": duel_id,
            "winner_side": winner_side,
            "winner_user_id": winner_uid,
            "winner_name": winner_name,
            "wager_payout": wager_payout,
            "total_bet_pool": total_pool,
            "bets_refunded": bets_refunded,
            "bet_payouts": bet_payouts,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
