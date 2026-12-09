from __future__ import annotations

import time
import uuid
from typing import Literal

import aiosqlite

CurrencyType = Literal["gold", "food", "gems"]


class InsufficientFundsError(ValueError):
    pass


class DuplicateTransactionError(ValueError):
    pass


async def player_exists(db: aiosqlite.Connection, user_id: int) -> bool:
    """Read-only check whether a Discord user is already registered in Dragon Realm (never auto-creates)."""
    cur = await db.execute("SELECT 1 FROM players WHERE user_id = ? LIMIT 1", (int(user_id),))
    return (await cur.fetchone()) is not None


async def ensure_player(
    db: aiosqlite.Connection,
    user_id: int,
    username: str = "",
    now: int | None = None,
) -> dict:
    """Idempotently initialize a new player with Starter Island, 2 Habitats (FL, TE) and 2 Starter Dragons."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT * FROM players WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        if row is not None:
            if username and row["username"] != username:
                await db.execute(
                    "UPDATE players SET username = ?, updated_at = ? WHERE user_id = ?",
                    (username, ts, user_id),
                )
            await db.execute("COMMIT")
            return dict(row)

        await db.execute(
            """
            INSERT INTO players (user_id, username, gold, food, gems, created_at, updated_at)
            VALUES (?, ?, 1500, 500, 30, ?, ?)
            """,
            (user_id, username, ts, ts),
        )
        await db.execute(
            "INSERT INTO islands (user_id, slot_index, theme, unlocked_at) VALUES (?, 1, 'starter', ?)",
            (user_id, ts),
        )
        cur_fl = await db.execute(
            """
            INSERT INTO habitats (user_id, island_slot, grid_slot, element, level, last_collected_at, created_at)
            VALUES (?, 1, 1, 'FL', 1, ?, ?)
            """,
            (user_id, ts, ts),
        )
        fl_hab_id = cur_fl.lastrowid

        cur_te = await db.execute(
            """
            INSERT INTO habitats (user_id, island_slot, grid_slot, element, level, last_collected_at, created_at)
            VALUES (?, 1, 2, 'TE', 1, ?, ?)
            """,
            (user_id, ts, ts),
        )
        te_hab_id = cur_te.lastrowid

        # Starter Farm slot 1
        await db.execute(
            "INSERT INTO farms (user_id, slot_index, claimed) VALUES (?, 1, 1)",
            (user_id,),
        )

        # Starter Dragons: #001 Flame Dragon & #004 Terra Dragon
        await db.execute(
            """
            INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
            VALUES (?, ?, '001', 4, 0, 0, ?, 'IDLE', ?)
            """,
            (uuid.uuid4().hex, user_id, fl_hab_id, ts),
        )
        await db.execute(
            """
            INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
            VALUES (?, ?, '004', 4, 0, 0, ?, 'IDLE', ?)
            """,
            (uuid.uuid4().hex, user_id, te_hab_id, ts),
        )

        for cur_name, init_val in (("gold", 1500), ("food", 500), ("gems", 30)):
            await db.execute(
                """
                INSERT INTO currency_ledger (user_id, currency, delta, balance_after, reason, ref_id, created_at)
                VALUES (?, ?, ?, ?, 'starter_grant', ?, ?)
                """,
                (user_id, cur_name, init_val, init_val, f"starter:{user_id}:{cur_name}", ts),
            )

        cur2 = await db.execute("SELECT * FROM players WHERE user_id = ?", (user_id,))
        created = dict(await cur2.fetchone())
        await db.execute("COMMIT")
        return created
    except Exception:
        await db.execute("ROLLBACK")
        raise


async def mutate_currency_in_tx(
    db: aiosqlite.Connection,
    user_id: int,
    currency: CurrencyType,
    delta: int,
    reason: str,
    ref_id: str | None = None,
    ts: int | None = None,
    *,
    track_gem_spend: bool = True,
) -> int:
    """
    Execute currency mutation + ledger insert INSIDE an already-open BEGIN IMMEDIATE transaction.
    Single Source of Truth for all engines combining state changes with currency updates.
    """
    if currency not in ("gold", "food", "gems"):
        raise ValueError(f"Unsupported currency: {currency}")
    now_ts = int(ts if ts is not None else time.time())

    if ref_id is not None:
        dup_cur = await db.execute(
            "SELECT balance_after FROM currency_ledger WHERE user_id = ? AND currency = ? AND ref_id = ?",
            (user_id, currency, ref_id),
        )
        if await dup_cur.fetchone() is not None:
            raise DuplicateTransactionError(f"Transaction already applied: {ref_id}")

    cur = await db.execute(f"SELECT {currency} FROM players WHERE user_id = ?", (user_id,))
    row = await cur.fetchone()
    if row is None:
        raise ValueError(f"Player {user_id} does not exist")

    current_balance = int(row[0])
    new_balance = current_balance + int(delta)
    if new_balance < 0:
        raise InsufficientFundsError(f"Insufficient {currency}: have {current_balance}, delta {delta}")

    await db.execute(
        f"UPDATE players SET {currency} = ?, version = version + 1, updated_at = ? WHERE user_id = ?",
        (new_balance, now_ts, user_id),
    )
    await db.execute(
        """
        INSERT INTO currency_ledger (user_id, currency, delta, balance_after, reason, ref_id, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (user_id, currency, int(delta), new_balance, reason, ref_id, now_ts),
    )
    if track_gem_spend and currency == "gems" and int(delta) < 0:
        from bot.engine.race_engine import record_race_action_in_tx

        await record_race_action_in_tx(db, user_id, "spend_gems", amount=abs(int(delta)), ts=now_ts)
    return new_balance


async def apply_currency_delta(
    db: aiosqlite.Connection,
    user_id: int,
    currency: CurrencyType,
    delta: int,
    reason: str,
    ref_id: str | None = None,
    now: int | None = None,
    *,
    track_gem_spend: bool = False,
) -> int:
    """
    Single Source of Truth for standalone gold/food/gems mutations.
    - Uses BEGIN IMMEDIATE atomic transaction.
    - Enforces non-negative balance & idempotency via currency_ledger.
    """
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        new_balance = await mutate_currency_in_tx(
            db, user_id, currency, delta, reason, ref_id=ref_id, ts=ts, track_gem_spend=track_gem_spend
        )
        await db.execute("COMMIT")
        return new_balance
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_balances(db: aiosqlite.Connection, user_id: int) -> dict[str, int]:
    cur = await db.execute("SELECT gold, food, gems FROM players WHERE user_id = ?", (user_id,))
    row = await cur.fetchone()
    if row is None:
        raise ValueError(f"Player {user_id} does not exist")
    return {"gold": int(row["gold"]), "food": int(row["food"]), "gems": int(row["gems"])}
