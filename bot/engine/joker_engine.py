from __future__ import annotations

import datetime
import time
from typing import Any

import aiosqlite

from bot.engine.catalog import RARITY_META, RarityCode

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

JOKER_NORMAL_RATIO = 0.20          # Mon-Fri: fill up to 20% of Orb cost using matching-rarity Joker Orbs
JOKER_HAPPY_HOUR_MAX = 99          # Sat-Sun (Happy Hour): fill up to 99 Joker Orbs (still need >= 1 real species orb!)
RARITY_ORDER: tuple[RarityCode, ...] = ("C", "R", "VR", "E", "L", "M", "H")


def is_happy_hour(now: int | None = None) -> bool:
    """Weekend Happy Hour (Saturday & Sunday in UTC+7): allows up to 99 Joker Orbs for Summon & Empower!"""
    ts = int(now if now is not None else time.time())
    dt = datetime.datetime.fromtimestamp(ts, tz=VN_TZ)
    return dt.weekday() in (5, 6)  # 5=Saturday, 6=Sunday


def calc_max_joker_usable(cost_orbs: int, owned_species_orbs: int, happy_hour: bool) -> int:
    """
    Calculate maximum matching-rarity Joker Orbs allowed for an Empower or Summon operation:
    - Player MUST own >= 1 real species orb (prevents summoning locked dragons from 0 real orbs).
    - Normal days (Mon-Fri): up to floor(20% * cost_orbs).
    - Happy Hour (Sat-Sun): up to min(99, cost_orbs - 1).
    """
    if owned_species_orbs < 1 or cost_orbs <= 1:
        return 0
    if happy_hour:
        return min(JOKER_HAPPY_HOUR_MAX, cost_orbs - 1)
    return min(cost_orbs - 1, int(cost_orbs * JOKER_NORMAL_RATIO))


async def get_player_joker_orbs(db: aiosqlite.Connection, user_id: int) -> dict[str, int]:
    cur = await db.execute(
        "SELECT rarity, amount FROM player_joker_orbs WHERE user_id = ? AND amount > 0",
        (user_id,),
    )
    rows = {str(r["rarity"]): int(r["amount"]) for r in await cur.fetchall()}
    return {r: rows[r] for r in RARITY_ORDER if rows.get(r, 0) > 0}


async def grant_joker_orbs_in_tx(
    db: aiosqlite.Connection,
    user_id: int,
    rarity: str,
    amount: int,
) -> int:
    if rarity not in RARITY_META:
        raise ValueError(f"Bậc hiếm Joker Orb không hợp lệ: {rarity}")
    if amount <= 0:
        raise ValueError("Số lượng Joker Orb phải > 0")
    await db.execute(
        """
        INSERT INTO player_joker_orbs (user_id, rarity, amount) VALUES (?, ?, ?)
        ON CONFLICT(user_id, rarity) DO UPDATE SET amount = amount + excluded.amount
        """,
        (user_id, rarity, int(amount)),
    )
    cur = await db.execute(
        "SELECT amount FROM player_joker_orbs WHERE user_id = ? AND rarity = ?",
        (user_id, rarity),
    )
    return int((await cur.fetchone())[0])


async def deduct_orbs_with_joker_in_tx(
    db: aiosqlite.Connection,
    user_id: int,
    species_id: str,
    rarity: str,
    cost_orbs: int,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Atomically deduct `cost_orbs` using real species orbs first, then filling any remaining gap
    with matching-rarity Joker Orbs up to the allowed cap (20% normal / 99 during Weekend Happy Hour).
    """
    happy = is_happy_hour(now=now)
    cur = await db.execute(
        "SELECT amount FROM player_orbs WHERE user_id = ? AND species_id = ?",
        (user_id, species_id),
    )
    row = await cur.fetchone()
    have_real = int(row[0]) if row is not None else 0

    jcur = await db.execute(
        "SELECT amount FROM player_joker_orbs WHERE user_id = ? AND rarity = ?",
        (user_id, rarity),
    )
    jrow = await jcur.fetchone()
    have_joker = int(jrow[0]) if jrow is not None else 0

    if have_real >= cost_orbs:
        rem_real = have_real - cost_orbs
        await db.execute(
            "UPDATE player_orbs SET amount = ? WHERE user_id = ? AND species_id = ?",
            (rem_real, user_id, species_id),
        )
        return {
            "real_spent": cost_orbs,
            "joker_spent": 0,
            "remaining_real": rem_real,
            "remaining_joker": have_joker,
            "happy_hour": happy,
        }

    deficit = cost_orbs - have_real
    max_joker = calc_max_joker_usable(cost_orbs, have_real, happy)
    usable_joker = min(have_joker, max_joker)

    if usable_joker < deficit:
        mode_hint = (
            "🎉 **Happy Hour Cuối Tuần ĐANG MỞ** (dùng tối đa 99 Mảnh Vạn Năng, cần ≥1 mảnh thật)"
            if happy
            else f"Ngày thường chỉ dùng tối đa 20% ({int(cost_orbs * JOKER_NORMAL_RATIO)} Mảnh Vạn Năng) — chờ **Thứ 7 & Chủ Nhật (Happy Hour)** để dùng tối đa 99!"
        )
        raise ValueError(
            f"Không đủ Mảnh Rồng `#{species_id}` ({rarity}): đang có **{have_real}** mảnh thật + "
            f"**{have_joker}** 🃏 Mảnh Vạn Năng ({rarity}) [dùng được tối đa **{usable_joker}**], cần tổng **{cost_orbs}**.\n"
            f"💡 {mode_hint}"
        )

    # Spend all available real orbs + `deficit` Joker Orbs
    await db.execute(
        "UPDATE player_orbs SET amount = 0 WHERE user_id = ? AND species_id = ?",
        (user_id, species_id),
    )
    rem_joker = have_joker - deficit
    await db.execute(
        "UPDATE player_joker_orbs SET amount = ? WHERE user_id = ? AND rarity = ?",
        (rem_joker, user_id, rarity),
    )
    return {
        "real_spent": have_real,
        "joker_spent": deficit,
        "remaining_real": 0,
        "remaining_joker": rem_joker,
        "happy_hour": happy,
    }
