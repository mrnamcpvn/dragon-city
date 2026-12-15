from __future__ import annotations

import time
from typing import Any

import aiosqlite

from bot.engine.catalog import (
    GameCatalog,
    RARITY_META,
    calc_stats,
    get_effective_level_cap,
    get_evolution_stage,
)
from bot.engine.economy import mutate_currency_in_tx

RESONANCE_ANCHOR_COUNT = 9          # Top 9 highest-level dragons determine the Crystal Level (matches 3 Bo3 squads!)
RESONANCE_FREE_SLOTS = 3            # 3 free slots by default
RESONANCE_MAX_SLOTS = 12            # Max 12 slots total (3 free + 9 purchasable)
RESONANCE_SLOT_GEM_COST = 50        # 50 Gems per extra slot
RESONANCE_REMOVE_COOLDOWN_SEC = 6 * 3600  # 6-hour slot cooldown after removing a dragon (anti-swap exploit!)
RESONANCE_CLEAR_COOLDOWN_GEMS = 20  # 20 Gems to immediately clear 6-hour slot cooldown


async def get_player_resonance_map(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
    catalog: GameCatalog | None = None,
) -> dict[str, Any]:
    """
    Fast lookup for combat/stat calculation:
    Returns {'crystal_level': int, 'anchor_uids': set[str], 'boosted_uids': dict[str, int]}.
    Resonated dragons TRANSCEND their rarity level cap and inherit the full `crystal_level` in combat
    (just like IDLE GOG / AFK Arena — while high-rarity L/M/H anchors are still required to push the Crystal up to Lv.50-60!).
    """
    cur = await db.execute(
        """
        SELECT dragon_uid, level, stars, created_at
        FROM player_dragons
        WHERE user_id = ?
        ORDER BY level DESC, stars DESC, created_at ASC
        """,
        (user_id,),
    )
    rows = await cur.fetchall()
    if not rows:
        return {"crystal_level": 1, "anchor_uids": set(), "boosted_uids": {}}

    anchors = rows[:RESONANCE_ANCHOR_COUNT]
    anchor_uids = {str(r["dragon_uid"]) for r in anchors}
    crystal_level = int(anchors[-1]["level"])

    s_cur = await db.execute(
        "SELECT slot_index, dragon_uid FROM resonance_crystal_slots WHERE user_id = ? AND dragon_uid IS NOT NULL",
        (user_id,),
    )
    boosted: dict[str, int] = {}
    own_lv_map = {str(r["dragon_uid"]): int(r["level"]) for r in rows}
    for sr in await s_cur.fetchall():
        duid = str(sr["dragon_uid"])
        if duid in own_lv_map and duid not in anchor_uids and crystal_level > own_lv_map[duid]:
            boosted[duid] = crystal_level
    return {"crystal_level": crystal_level, "anchor_uids": anchor_uids, "boosted_uids": boosted}


async def get_resonance_crystal_snapshot(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    cur = await db.execute(
        """
        SELECT dragon_uid, species_id, nickname, level, level_cap, stars, is_shiny, status, created_at
        FROM player_dragons
        WHERE user_id = ?
        ORDER BY level DESC, stars DESC, created_at ASC
        """,
        (user_id,),
    )
    rows = [dict(r) for r in await cur.fetchall()]
    anchors_raw = rows[:RESONANCE_ANCHOR_COUNT]
    anchor_uids = {str(r["dragon_uid"]) for r in anchors_raw}
    crystal_level = int(anchors_raw[-1]["level"]) if anchors_raw else 1

    st_cur = await db.execute("SELECT extra_slots FROM resonance_crystal_state WHERE user_id = ?", (user_id,))
    st_row = await st_cur.fetchone()
    extra_slots = int(st_row["extra_slots"]) if st_row is not None else 0
    unlocked_slots = min(RESONANCE_MAX_SLOTS, RESONANCE_FREE_SLOTS + extra_slots)

    sl_cur = await db.execute(
        "SELECT slot_index, dragon_uid, cooldown_until, assigned_at FROM resonance_crystal_slots WHERE user_id = ?",
        (user_id,),
    )
    sl_map = {int(r["slot_index"]): dict(r) for r in await sl_cur.fetchall()}
    by_uid = {str(r["dragon_uid"]): r for r in rows}
    assigned_uids: set[str] = set()

    def _pack_dr(r: dict[str, Any], eff_lv: int) -> dict[str, Any]:
        sp = catalog.dragons[str(r["species_id"])]
        rar_cap = get_effective_level_cap(sp.rarity, r.get("level_cap"))
        stage = get_evolution_stage(eff_lv)
        return {
            "dragon_uid": str(r["dragon_uid"]),
            "species_id": sp.id,
            "name_vi": r.get("nickname") or sp.name_vi,
            "rarity": sp.rarity,
            "rarity_color": RARITY_META[sp.rarity]["color"],
            "own_level": int(r["level"]),
            "level_cap": rar_cap,
            "effective_level": int(eff_lv),
            "resonated_target_level": max(int(r["level"]), crystal_level),
            "stars": int(r["stars"]),
            "is_shiny": bool(r["is_shiny"]),
            "sprite": f"/assets/dragons/{sp.id}_{sp.slug}/{stage}.webp",
            "elements": [
                {"code": e, "emoji": catalog.elements[e].emoji, "name_vi": catalog.elements[e].name_vi, "color": catalog.elements[e].color}
                for e in sp.elements
            ],
        }

    anchors_out = [_pack_dr(r, int(r["level"])) for r in anchors_raw]

    slots_out: list[dict[str, Any]] = []
    for idx in range(1, unlocked_slots + 1):
        sr = sl_map.get(idx)
        duid = str(sr["dragon_uid"]) if (sr and sr.get("dragon_uid")) else ""
        cd_until = int(sr["cooldown_until"]) if sr else 0
        cd_left = max(0, cd_until - ts) if not duid else 0
        dr_obj = None
        if duid and duid in by_uid and duid not in anchor_uids:
            assigned_uids.add(duid)
            r = by_uid[duid]
            dr_obj = _pack_dr(r, max(int(r["level"]), crystal_level))
        slots_out.append(
            {
                "slot_index": idx,
                "is_free_slot": idx <= RESONANCE_FREE_SLOTS,
                "dragon": dr_obj,
                "cooldown_left_sec": cd_left,
            }
        )

    candidates_out = [
        _pack_dr(r, int(r["level"]))
        for r in rows
        if str(r["dragon_uid"]) not in anchor_uids
        and str(r["dragon_uid"]) not in assigned_uids
        and int(r["level"]) < crystal_level
    ]

    return {
        "anchor_count": RESONANCE_ANCHOR_COUNT,
        "crystal_level": crystal_level,
        "free_slots": RESONANCE_FREE_SLOTS,
        "unlocked_slots": unlocked_slots,
        "max_slots": RESONANCE_MAX_SLOTS,
        "can_unlock_more": unlocked_slots < RESONANCE_MAX_SLOTS,
        "next_slot_gem_cost": RESONANCE_SLOT_GEM_COST,
        "clear_cd_gem_cost": RESONANCE_CLEAR_COOLDOWN_GEMS,
        "cooldown_hours": RESONANCE_REMOVE_COOLDOWN_SEC // 3600,
        "anchors": anchors_out,
        "slots": slots_out,
        "candidates": candidates_out,
    }


async def unlock_resonance_slot(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT extra_slots FROM resonance_crystal_state WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        extra = int(row["extra_slots"]) if row is not None else 0
        if RESONANCE_FREE_SLOTS + extra >= RESONANCE_MAX_SLOTS:
            raise ValueError(f"Đài Cộng Hưởng đã mở tối đa {RESONANCE_MAX_SLOTS}/{RESONANCE_MAX_SLOTS} ô!")

        new_gems = await mutate_currency_in_tx(
            db, user_id, "gems", -RESONANCE_SLOT_GEM_COST, reason="resonance_slot_unlock", ts=ts
        )
        new_extra = extra + 1
        await db.execute(
            """
            INSERT INTO resonance_crystal_state (user_id, extra_slots, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET extra_slots = excluded.extra_slots, updated_at = excluded.updated_at
            """,
            (user_id, new_extra, ts),
        )
        await db.execute("COMMIT")
        return {
            "unlocked_slots": RESONANCE_FREE_SLOTS + new_extra,
            "gems_spent": RESONANCE_SLOT_GEM_COST,
            "new_gems_balance": new_gems,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def assign_resonance_slot(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    slot_index: int,
    dragon_uid: str,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    sl_idx = int(slot_index)
    duid = str(dragon_uid or "").strip()
    if sl_idx < 1 or sl_idx > RESONANCE_MAX_SLOTS:
        raise ValueError("Ô Đài Cộng Hưởng không hợp lệ.")

    await db.execute("BEGIN IMMEDIATE")
    try:
        st_cur = await db.execute("SELECT extra_slots FROM resonance_crystal_state WHERE user_id = ?", (user_id,))
        st_row = await st_cur.fetchone()
        unlocked = RESONANCE_FREE_SLOTS + (int(st_row["extra_slots"]) if st_row else 0)
        if sl_idx > unlocked:
            raise ValueError(f"Ô #{sl_idx} chưa mở khóa! Hãy dùng {RESONANCE_SLOT_GEM_COST} 💎 để mở thêm ô.")

        d_cur = await db.execute(
            "SELECT dragon_uid, species_id, level, level_cap, stars, created_at FROM player_dragons WHERE user_id = ? ORDER BY level DESC, stars DESC, created_at ASC",
            (user_id,),
        )
        all_rows = await d_cur.fetchall()
        anchor_uids = {str(r["dragon_uid"]) for r in all_rows[:RESONANCE_ANCHOR_COUNT]}
        row_map = {str(r["dragon_uid"]): r for r in all_rows}
        own_map = {str(r["dragon_uid"]): int(r["level"]) for r in all_rows}
        crystal_lv = int(all_rows[min(len(all_rows), RESONANCE_ANCHOR_COUNT) - 1]["level"]) if all_rows else 1

        if duid not in own_map:
            raise ValueError("Không tìm thấy rồng này trong đàn của bạn.")
        if duid in anchor_uids:
            raise ValueError("Rồng này thuộc Top 9 Rồng Trụ Cột — không cần đặt vào ô Cộng Hưởng!")
        if own_map[duid] >= crystal_lv:
            raise ValueError(f"Rồng này đã đạt cấp {own_map[duid]} (≥ mốc Đài Lv.{crystal_lv})!")

        dup_cur = await db.execute(
            "SELECT slot_index FROM resonance_crystal_slots WHERE user_id = ? AND dragon_uid = ?",
            (user_id, duid),
        )
        if await dup_cur.fetchone() is not None:
            raise ValueError("Rồng này đã đang được cộng hưởng ở ô khác rồi!")

        cur_sl = await db.execute(
            "SELECT dragon_uid, cooldown_until FROM resonance_crystal_slots WHERE user_id = ? AND slot_index = ?",
            (user_id, sl_idx),
        )
        sl_row = await cur_sl.fetchone()
        if sl_row is not None:
            if sl_row["dragon_uid"] and str(sl_row["dragon_uid"]) in own_map and str(sl_row["dragon_uid"]) not in anchor_uids:
                raise ValueError(f"Ô #{sl_idx} đang có rồng — hãy gỡ rồng cũ ra trước!")
            if not sl_row["dragon_uid"] and int(sl_row["cooldown_until"]) > ts:
                wait_m = max(1, (int(sl_row["cooldown_until"]) - ts + 59) // 60)
                raise ValueError(f"⏳ Ô #{sl_idx} đang hồi năng lượng (còn {wait_m} phút nữa mới gắn rồng mới được)!")

        await db.execute(
            """
            INSERT INTO resonance_crystal_slots (user_id, slot_index, dragon_uid, cooldown_until, assigned_at)
            VALUES (?, ?, ?, 0, ?)
            ON CONFLICT(user_id, slot_index) DO UPDATE SET dragon_uid = excluded.dragon_uid, cooldown_until = 0, assigned_at = excluded.assigned_at
            """,
            (user_id, sl_idx, duid, ts),
        )
        await db.execute("COMMIT")
        return {"slot_index": sl_idx, "dragon_uid": duid, "crystal_level": crystal_lv}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def remove_resonance_slot(
    db: aiosqlite.Connection,
    user_id: int,
    slot_index: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    sl_idx = int(slot_index)
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT dragon_uid FROM resonance_crystal_slots WHERE user_id = ? AND slot_index = ?",
            (user_id, sl_idx),
        )
        row = await cur.fetchone()
        if row is None or not row["dragon_uid"]:
            raise ValueError(f"Ô #{sl_idx} hiện đang trống.")
        cd_until = ts + RESONANCE_REMOVE_COOLDOWN_SEC
        await db.execute(
            "UPDATE resonance_crystal_slots SET dragon_uid = NULL, cooldown_until = ?, assigned_at = 0 WHERE user_id = ? AND slot_index = ?",
            (cd_until, user_id, sl_idx),
        )
        await db.execute("COMMIT")
        return {"slot_index": sl_idx, "cooldown_until": cd_until, "cooldown_sec": RESONANCE_REMOVE_COOLDOWN_SEC}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def clear_resonance_slot_cooldown(
    db: aiosqlite.Connection,
    user_id: int,
    slot_index: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Spend 20 Gems to immediately clear the 6-hour removal cooldown on an empty Resonance slot."""
    ts = int(now if now is not None else time.time())
    sl_idx = int(slot_index)
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT dragon_uid, cooldown_until FROM resonance_crystal_slots WHERE user_id = ? AND slot_index = ?",
            (user_id, sl_idx),
        )
        row = await cur.fetchone()
        if row is None:
            raise ValueError(f"Ô #{sl_idx} chưa có dữ liệu hồi chiêu.")
        if row["dragon_uid"]:
            raise ValueError(f"Ô #{sl_idx} đang có rồng cộng hưởng, không ở trạng thái hồi chiêu.")
        if int(row["cooldown_until"] or 0) <= ts:
            raise ValueError(f"Ô #{sl_idx} đã sẵn sàng gắn rồng mới, không cần xóa hồi chiêu!")

        new_gems = await mutate_currency_in_tx(
            db,
            user_id,
            "gems",
            -RESONANCE_CLEAR_COOLDOWN_GEMS,
            reason=f"resonance_clear_cd:s{sl_idx}",
            ts=ts,
        )
        await db.execute(
            "UPDATE resonance_crystal_slots SET cooldown_until = 0 WHERE user_id = ? AND slot_index = ?",
            (user_id, sl_idx),
        )
        await db.execute("COMMIT")
        return {
            "slot_index": sl_idx,
            "gems_spent": RESONANCE_CLEAR_COOLDOWN_GEMS,
            "new_gems_balance": new_gems,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
