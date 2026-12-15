from __future__ import annotations

import math
import time
from typing import Any

import aiosqlite

from bot.engine.catalog import GameCatalog
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.resonance_engine import get_player_resonance_map
from bot.engine.vip_engine import apply_vip_time, get_player_vip_level

SKILL_UNLOCK_LEVELS: tuple[int, int, int, int] = (1, 1, 10, 25)
MAX_SKILL_LEVEL = 5
SKILL_LEVEL_POWER_BONUS = 0.10  # +10% power per level above Lv.1 (max +40% at Lv.5)
SKILL_SWAP_COST_GOLD = 2_500
SKILL_TRAINING_BASE_SLOTS = 1
SKILL_TRAINING_MAX_SLOTS = 2
SKILL_TRAINING_SECOND_SLOT_GEMS = 250

# Authentic Dragon City-style Training Center progression (meaningful endgame investment)
# Maps target_level -> (cost_gold, duration_sec)
SKILL_TRAINING_TABLE: dict[int, dict[str, int]] = {
    2: {"cost_gold": 5_000, "duration_sec": 21_600},    # 6 giờ
    3: {"cost_gold": 15_000, "duration_sec": 43_200},   # 12 giờ
    4: {"cost_gold": 40_000, "duration_sec": 86_400},   # 24 giờ
    5: {"cost_gold": 100_000, "duration_sec": 172_800}, # 48 giờ
}


def calc_effective_skill_power(base_power: int, skill_level: int = 1) -> int:
    """Compute effective skill power after Training Center upgrades (+10% per level above Lv.1)."""
    lv = max(1, min(MAX_SKILL_LEVEL, int(skill_level)))
    return int(round(base_power * (1.0 + SKILL_LEVEL_POWER_BONUS * (lv - 1))))


def calc_skill_speedup_gems(remaining_seconds: int) -> int:
    """Proportional Gem speed-up cost for Dragon City Training Center: 1 Gem per hour (min 1, cap 60)."""
    if remaining_seconds <= 0:
        return 0
    return max(1, min(60, math.ceil(remaining_seconds / 3600)))


async def is_dragon_training(db: aiosqlite.Connection, dragon_uid: str) -> bool:
    cur = await db.execute(
        "SELECT 1 FROM skill_training_slots WHERE dragon_uid = ? AND claimed = 0 LIMIT 1",
        (dragon_uid,),
    )
    return (await cur.fetchone()) is not None


async def get_dragons_skills_map(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    dragon_rows: list[dict[str, Any]],
) -> dict[str, tuple[list[str], list[int]]]:
    """
    Batch-load effective (skills[4], skill_levels[4]) for a list of dragons in a SINGLE SQL query.
    Avoids N+1 queries when listing a player's roster or building Arena teams.
    """
    if not dragon_rows:
        return {}
    uids = [str(r["dragon_uid"]) for r in dragon_rows]
    placeholders = ",".join("?" for _ in uids)
    cur = await db.execute(
        f"""
        SELECT dragon_uid, slot_index, skill_id, skill_level
        FROM dragon_custom_skills
        WHERE dragon_uid IN ({placeholders})
        """,
        uids,
    )
    overrides: dict[str, dict[int, tuple[str, int]]] = {}
    for row in await cur.fetchall():
        duid = str(row["dragon_uid"])
        overrides.setdefault(duid, {})[int(row["slot_index"])] = (
            str(row["skill_id"]),
            max(1, min(MAX_SKILL_LEVEL, int(row["skill_level"]))),
        )

    result: dict[str, tuple[list[str], list[int]]] = {}
    for r in dragon_rows:
        duid = str(r["dragon_uid"])
        sp = catalog.dragons.get(str(r["species_id"]))
        if sp is None:
            continue
        ov = overrides.get(duid, {})
        skills_out: list[str] = []
        levels_out: list[int] = []
        for slot in range(4):
            if slot in ov and ov[slot][0] in catalog.skills:
                sk_id, sk_lv = ov[slot]
            else:
                sk_id, sk_lv = sp.skills[slot], 1
            skills_out.append(sk_id)
            levels_out.append(sk_lv)
        result[duid] = (skills_out, levels_out)
    return result


async def get_dragon_effective_skills(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    dragon_uid: str,
    species_id: str,
    level: int,
) -> list[dict[str, Any]]:
    """Return detailed metadata for all 4 skill slots of a dragon (custom skill + level + next upgrade)."""
    sp = catalog.dragons[species_id]
    smap = await get_dragons_skills_map(
        db, catalog, [{"dragon_uid": dragon_uid, "species_id": species_id}]
    )
    skills, levels = smap[dragon_uid]
    out: list[dict[str, Any]] = []
    for slot in range(4):
        sk_id = skills[slot]
        sk_lv = levels[slot]
        sk = catalog.skills[sk_id]
        el = catalog.elements[sk.element]
        unlock_lv = SKILL_UNLOCK_LEVELS[slot]
        eff_power = calc_effective_skill_power(sk.power, sk_lv)
        nxt_cfg = SKILL_TRAINING_TABLE.get(sk_lv + 1)
        out.append(
            {
                "slot_index": slot,
                "skill_id": sk_id,
                "name_vi": sk.name_vi,
                "element": sk.element,
                "element_emoji": el.emoji,
                "element_color": el.color,
                "base_power": sk.power,
                "effective_power": eff_power,
                "cooldown": sk.cooldown,
                "description_vi": sk.description_vi,
                "skill_level": sk_lv,
                "max_skill_level": MAX_SKILL_LEVEL,
                "unlocked": level >= unlock_lv,
                "unlock_lv": unlock_lv,
                "default_skill_id": sp.skills[slot],
                "is_custom": sk_id != sp.skills[slot],
                "is_signature": sk_id.startswith("SIG_"),
                "next_cost_gold": nxt_cfg["cost_gold"] if nxt_cfg else 0,
                "next_duration_sec": nxt_cfg["duration_sec"] if nxt_cfg else 0,
                "next_power": calc_effective_skill_power(sk.power, sk_lv + 1) if nxt_cfg else eff_power,
            }
        )
    return out


def list_available_swap_skills(
    catalog: GameCatalog,
    species_id: str,
    current_skills: list[str],
    slot_index: int,
) -> list[dict[str, Any]]:
    """
    Dragon City-style skill swap pool for a given slot:
    - Any standard skill (non-SIG_) belonging to any of the dragon's elements
    - Plus the dragon's own default skill for this slot (so Signature skills can always be restored!)
    - Excludes skills already equipped in the other 3 slots and the currently equipped skill in this slot.
    """
    if not (0 <= slot_index <= 3):
        return []
    sp = catalog.dragons[species_id]
    current_id = current_skills[slot_index]
    other_equipped = {sk for i, sk in enumerate(current_skills) if i != slot_index}
    allowed_elements = set(sp.elements)

    candidate_ids: list[str] = []
    default_slot_sk = sp.skills[slot_index]
    if default_slot_sk != current_id and default_slot_sk not in other_equipped:
        candidate_ids.append(default_slot_sk)

    for sk_id, sk in catalog.skills.items():
        if sk_id.startswith("SIG_"):
            continue
        if sk.element not in allowed_elements:
            continue
        if sk_id == current_id or sk_id in other_equipped:
            continue
        if sk_id not in candidate_ids:
            candidate_ids.append(sk_id)

    el_order = {el: idx for idx, el in enumerate(sp.elements)}
    items: list[dict[str, Any]] = []
    for sk_id in candidate_ids:
        sk = catalog.skills[sk_id]
        el = catalog.elements[sk.element]
        items.append(
            {
                "skill_id": sk_id,
                "name_vi": sk.name_vi,
                "element": sk.element,
                "element_emoji": el.emoji,
                "element_name": el.name_vi,
                "power": sk.power,
                "cooldown": sk.cooldown,
                "description_vi": sk.description_vi,
                "is_signature": sk_id.startswith("SIG_"),
                "is_default": sk_id == default_slot_sk,
            }
        )
    items.sort(
        key=lambda x: (
            0 if x["is_default"] else 1,
            el_order.get(x["element"], 99),
            -x["power"],
            x["skill_id"],
        )
    )
    return items


async def swap_dragon_skill(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    dragon_uid: str,
    slot_index: int,
    new_skill_id: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Atomically replace a dragon's unlocked skill slot with an eligible skill from its elements (costs Gold)."""
    if not (0 <= slot_index <= 3):
        raise ValueError("Ô kỹ năng phải từ 1 đến 4.")
    if new_skill_id not in catalog.skills:
        raise ValueError(f"Kỹ năng không tồn tại: {new_skill_id}")
    ts = int(now if now is not None else time.time())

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
            raise ValueError(f"Rồng đang bận ({row['status']}), không thể đổi kỹ năng.")
        if await is_dragon_training(db, dragon_uid):
            raise ValueError("Rồng này đang rèn luyện kỹ năng trong Trung Tâm Rèn Luyện!")

        own_lv = int(row["level"])
        res_map = await get_player_resonance_map(db, user_id, catalog=catalog)
        eff_lv = max(own_lv, int(res_map.get("boosted_uids", {}).get(dragon_uid, own_lv)))
        req_lv = SKILL_UNLOCK_LEVELS[slot_index]
        if eff_lv < req_lv:
            raise ValueError(f"Ô kỹ năng #{slot_index + 1} cần rồng đạt **Lv.{req_lv}** mới mở khóa!")

        sp = catalog.dragons[str(row["species_id"])]
        smap = await get_dragons_skills_map(
            db, catalog, [{"dragon_uid": dragon_uid, "species_id": sp.id}]
        )
        cur_skills, cur_levels = smap[dragon_uid]
        old_skill_id = cur_skills[slot_index]
        old_level = cur_levels[slot_index]

        if new_skill_id == old_skill_id:
            raise ValueError("Rồng đã trang bị sẵn kỹ năng này ở ô hiện tại.")
        eligible = {c["skill_id"] for c in list_available_swap_skills(catalog, sp.id, cur_skills, slot_index)}
        if new_skill_id not in eligible:
            raise ValueError(
                "Kỹ năng không hợp lệ: chỉ được đổi sang chiêu thuộc Nguyên Tố của rồng (hoặc chiêu mặc định) và không trùng chiêu đang có."
            )

        new_gold = await mutate_currency_in_tx(
            db, user_id, "gold", -SKILL_SWAP_COST_GOLD, reason=f"skill_swap:{dragon_uid}:s{slot_index}:{new_skill_id}", ts=ts
        )
        await db.execute(
            """
            INSERT INTO dragon_custom_skills (dragon_uid, slot_index, skill_id, skill_level, updated_at)
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT(dragon_uid, slot_index) DO UPDATE SET
                skill_id = excluded.skill_id,
                skill_level = 1,
                updated_at = excluded.updated_at
            """,
            (dragon_uid, slot_index, new_skill_id, ts),
        )
        await db.execute("COMMIT")

        old_sk = catalog.skills[old_skill_id]
        new_sk = catalog.skills[new_skill_id]
        return {
            "dragon_uid": dragon_uid,
            "species_id": sp.id,
            "dragon_name": row["nickname"] or sp.name_vi,
            "slot_index": slot_index,
            "old_skill_id": old_skill_id,
            "old_skill_name": old_sk.name_vi,
            "old_skill_level": old_level,
            "new_skill_id": new_skill_id,
            "new_skill_name": new_sk.name_vi,
            "new_skill_level": 1,
            "cost_gold": SKILL_SWAP_COST_GOLD,
            "new_gold_balance": new_gold,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_training_slot_capacity(db: aiosqlite.Connection, user_id: int) -> int:
    cur = await db.execute("SELECT extra_training_slots FROM players WHERE user_id = ?", (user_id,))
    row = await cur.fetchone()
    extra = max(0, int(row["extra_training_slots"] or 0)) if row is not None else 0
    return min(SKILL_TRAINING_MAX_SLOTS, SKILL_TRAINING_BASE_SLOTS + extra)


async def unlock_second_training_slot(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Spend 250 Gems to permanently unlock the 2nd Skill Training Center slot."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT extra_training_slots FROM players WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        if row is None:
            raise ValueError("Không tìm thấy tài khoản người chơi.")
        if int(row["extra_training_slots"] or 0) >= 1:
            raise ValueError("Bạn đã mở khóa Ô Rèn Luyện Kỹ Năng thứ 2 rồi!")

        new_gems = await mutate_currency_in_tx(
            db,
            user_id,
            "gems",
            -SKILL_TRAINING_SECOND_SLOT_GEMS,
            reason="unlock_training_slot_2",
            ref_id=f"infra:train2:{user_id}",
            ts=ts,
        )
        await db.execute(
            "UPDATE players SET extra_training_slots = 1, updated_at = ? WHERE user_id = ?",
            (ts, user_id),
        )
        await db.execute("COMMIT")
        return {
            "max_slots": SKILL_TRAINING_MAX_SLOTS,
            "gems_spent": SKILL_TRAINING_SECOND_SLOT_GEMS,
            "new_gems_balance": new_gems,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


def _pack_training_row(catalog: GameCatalog, row: aiosqlite.Row, ts: int) -> dict[str, Any]:
    sp = catalog.dragons[str(row["species_id"])]
    sk = catalog.skills[str(row["target_skill_id"])]
    el = catalog.elements[sk.element]
    started = int(row["started_at"])
    finish = int(row["finish_at"])
    total = max(1, finish - started)
    rem = max(0, finish - ts)
    pct = min(100, int((total - rem) / total * 100))
    target_lv = int(row["target_level"])
    return {
        "training_id": int(row["training_id"]),
        "dragon_uid": str(row["dragon_uid"]),
        "species_id": sp.id,
        "dragon_name": row["nickname"] or sp.name_vi,
        "dragon_level": int(row["level"]),
        "slot_index": int(row["slot_index"]),
        "skill_id": sk.id,
        "skill_name": sk.name_vi,
        "element_emoji": el.emoji,
        "from_level": max(1, target_lv - 1),
        "target_level": target_lv,
        "from_power": calc_effective_skill_power(sk.power, max(1, target_lv - 1)),
        "target_power": calc_effective_skill_power(sk.power, target_lv),
        "started_at": started,
        "finish_at": finish,
        "remaining_sec": rem,
        "ready": rem == 0,
        "progress_pct": pct,
        "speedup_gems": calc_skill_speedup_gems(rem),
    }


async def get_active_trainings(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> list[dict[str, Any]]:
    """Return ALL active (unclaimed) Training Center sessions for the player."""
    ts = int(now if now is not None else time.time())
    cur = await db.execute(
        """
        SELECT t.*, d.species_id, d.nickname, d.level, d.stars, d.is_shiny
        FROM skill_training_slots t
        JOIN player_dragons d ON d.dragon_uid = t.dragon_uid
        WHERE t.user_id = ? AND t.claimed = 0
        ORDER BY t.training_id ASC
        """,
        (user_id,),
    )
    rows = await cur.fetchall()
    return [_pack_training_row(catalog, r, ts) for r in rows]


async def get_active_training(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any] | None:
    """Return the first active (unclaimed) Training Center session, or None if idle."""
    rows = await get_active_trainings(db, catalog, user_id, now=now)
    return rows[0] if rows else None


async def start_skill_training(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    dragon_uid: str,
    slot_index: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Start timed Dragon City-style Training Center session to upgrade an unlocked skill +1 level."""
    if not (0 <= slot_index <= 3):
        raise ValueError("Ô kỹ năng phải từ 1 đến 4.")
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        max_slots = await get_training_slot_capacity(db, user_id)
        active_cur = await db.execute(
            "SELECT COUNT(*) FROM skill_training_slots WHERE user_id = ? AND claimed = 0",
            (user_id,),
        )
        active_cnt = int((await active_cur.fetchone())[0])
        if active_cnt >= max_slots:
            hint = (
                f" (hoặc mở Ô Rèn #2 với {SKILL_TRAINING_SECOND_SLOT_GEMS} 💎)"
                if max_slots < SKILL_TRAINING_MAX_SLOTS
                else ""
            )
            raise ValueError(
                f"Trung Tâm Rèn Luyện đang bận ({active_cnt}/{max_slots} ô)! Hãy nhận kết quả hoặc tăng tốc phiên rèn hiện tại{hint}."
            )

        if await is_dragon_training(db, dragon_uid):
            raise ValueError("Con rồng này đang có một chiêu thức khác trong Trung Tâm Rèn Luyện!")

        cur = await db.execute(
            "SELECT * FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, user_id),
        )
        row = await cur.fetchone()
        if row is None:
            raise ValueError("Không tìm thấy con rồng này.")
        if row["status"] != "IDLE":
            raise ValueError(f"Rồng đang bận ({row['status']}), không thể vào Trung Tâm Rèn Luyện.")

        own_lv = int(row["level"])
        res_map = await get_player_resonance_map(db, user_id, catalog=catalog)
        eff_lv = max(own_lv, int(res_map.get("boosted_uids", {}).get(dragon_uid, own_lv)))
        req_lv = SKILL_UNLOCK_LEVELS[slot_index]
        if eff_lv < req_lv:
            raise ValueError(f"Ô kỹ năng #{slot_index + 1} cần rồng đạt **Lv.{req_lv}** mới mở khóa để rèn luyện!")

        sp = catalog.dragons[str(row["species_id"])]
        smap = await get_dragons_skills_map(
            db, catalog, [{"dragon_uid": dragon_uid, "species_id": sp.id}]
        )
        cur_skills, cur_levels = smap[dragon_uid]
        sk_id = cur_skills[slot_index]
        cur_lv = cur_levels[slot_index]
        if cur_lv >= MAX_SKILL_LEVEL:
            raise ValueError(f"Kỹ năng này đã đạt cấp tối đa **Lv.{MAX_SKILL_LEVEL}**!")

        target_lv = cur_lv + 1
        cfg = SKILL_TRAINING_TABLE[target_lv]
        cost_gold = cfg["cost_gold"]
        vip_lv = await get_player_vip_level(db, user_id)
        duration_sec = apply_vip_time(cfg["duration_sec"], vip_lv)

        new_gold = await mutate_currency_in_tx(
            db,
            user_id,
            "gold",
            -cost_gold,
            reason=f"skill_train:{dragon_uid}:s{slot_index}:lv{target_lv}",
            ts=ts,
        )
        finish_at = ts + duration_sec
        ins = await db.execute(
            """
            INSERT INTO skill_training_slots (
                user_id, dragon_uid, slot_index, action_type, target_skill_id,
                target_level, started_at, finish_at, claimed
            ) VALUES (?, ?, ?, 'UPGRADE', ?, ?, ?, ?, 0)
            """,
            (user_id, dragon_uid, slot_index, sk_id, target_lv, ts, finish_at),
        )
        await db.execute("COMMIT")

        sk = catalog.skills[sk_id]
        return {
            "training_id": ins.lastrowid,
            "dragon_uid": dragon_uid,
            "species_id": sp.id,
            "dragon_name": row["nickname"] or sp.name_vi,
            "slot_index": slot_index,
            "skill_id": sk_id,
            "skill_name": sk.name_vi,
            "from_level": cur_lv,
            "target_level": target_lv,
            "from_power": calc_effective_skill_power(sk.power, cur_lv),
            "target_power": calc_effective_skill_power(sk.power, target_lv),
            "cost_gold": cost_gold,
            "duration_sec": duration_sec,
            "finish_at": finish_at,
            "speedup_gems": calc_skill_speedup_gems(duration_sec),
            "new_gold_balance": new_gold,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def speedup_skill_training(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
    training_id: int | None = None,
) -> dict[str, Any]:
    """Spend proportional Gems (1 Gem / hour) to finish an active skill training immediately."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        if training_id is not None:
            cur = await db.execute(
                "SELECT * FROM skill_training_slots WHERE user_id = ? AND training_id = ? AND claimed = 0 LIMIT 1",
                (user_id, int(training_id)),
            )
        else:
            cur = await db.execute(
                "SELECT * FROM skill_training_slots WHERE user_id = ? AND claimed = 0 ORDER BY training_id ASC LIMIT 1",
                (user_id,),
            )
        row = await cur.fetchone()
        if row is None:
            raise ValueError("Không có phiên rèn luyện kỹ năng nào đang chạy.")
        rem = max(0, int(row["finish_at"]) - ts)
        if rem == 0:
            raise ValueError("Phiên rèn luyện đã hoàn tất rồi — hãy bấm **Nhận Kết Quả Rèn**!")
        gems = calc_skill_speedup_gems(rem)
        new_gems = await mutate_currency_in_tx(
            db, user_id, "gems", -gems, reason=f"speedup_training:{row['training_id']}", ts=ts
        )
        await db.execute(
            "UPDATE skill_training_slots SET finish_at = ? WHERE training_id = ?",
            (ts, int(row["training_id"])),
        )
        await db.execute("COMMIT")
        return {
            "training_id": int(row["training_id"]),
            "gems_spent": gems,
            "new_gems_balance": new_gems,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def claim_skill_training(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
    training_id: int | None = None,
) -> dict[str, Any]:
    """Claim a completed skill training session and apply the upgraded skill level."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        if training_id is not None:
            cur = await db.execute(
                """
                SELECT t.*, d.species_id, d.nickname
                FROM skill_training_slots t
                JOIN player_dragons d ON d.dragon_uid = t.dragon_uid
                WHERE t.user_id = ? AND t.training_id = ? AND t.claimed = 0
                LIMIT 1
                """,
                (user_id, int(training_id)),
            )
        else:
            cur = await db.execute(
                """
                SELECT t.*, d.species_id, d.nickname
                FROM skill_training_slots t
                JOIN player_dragons d ON d.dragon_uid = t.dragon_uid
                WHERE t.user_id = ? AND t.claimed = 0
                ORDER BY t.training_id ASC LIMIT 1
                """,
                (user_id,),
            )
        row = await cur.fetchone()
        if row is None:
            raise ValueError("Không có phiên rèn luyện nào đang chờ nhận.")
        rem = int(row["finish_at"]) - ts
        if rem > 0:
            hrs, rem_s = divmod(rem, 3600)
            mins = max(1, (rem_s + 59) // 60) if hrs == 0 else rem_s // 60
            rem_txt = f"{hrs}g {mins:02d}p" if hrs > 0 else f"{mins} phút"
            raise ValueError(f"Kỹ năng vẫn đang rèn luyện! Còn khoảng **{rem_txt}** nữa (hoặc dùng ⚡ Tăng Tốc Gems).")

        training_id = int(row["training_id"])
        duid = str(row["dragon_uid"])
        slot_index = int(row["slot_index"])
        sk_id = str(row["target_skill_id"])
        target_lv = int(row["target_level"])

        upd = await db.execute(
            "UPDATE skill_training_slots SET claimed = 1 WHERE training_id = ? AND claimed = 0",
            (training_id,),
        )
        if upd.rowcount != 1:
            raise ValueError("Phiên rèn luyện này đã được nhận trước đó.")

        await db.execute(
            """
            INSERT INTO dragon_custom_skills (dragon_uid, slot_index, skill_id, skill_level, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(dragon_uid, slot_index) DO UPDATE SET
                skill_id = excluded.skill_id,
                skill_level = excluded.skill_level,
                updated_at = excluded.updated_at
            """,
            (duid, slot_index, sk_id, target_lv, ts),
        )
        await db.execute("COMMIT")

        sp = catalog.dragons[str(row["species_id"])]
        sk = catalog.skills[sk_id]
        old_lv = max(1, target_lv - 1)
        return {
            "training_id": training_id,
            "dragon_uid": duid,
            "species_id": sp.id,
            "dragon_name": row["nickname"] or sp.name_vi,
            "slot_index": slot_index,
            "skill_id": sk_id,
            "skill_name": sk.name_vi,
            "old_level": old_lv,
            "new_level": target_lv,
            "old_power": calc_effective_skill_power(sk.power, old_lv),
            "new_power": calc_effective_skill_power(sk.power, target_lv),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
