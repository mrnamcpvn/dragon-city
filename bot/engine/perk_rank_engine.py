from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import aiosqlite

from bot.engine.catalog import GameCatalog


@dataclass(frozen=True)
class RankSpec:
    code: str
    name_vi: str
    short_label: str
    emoji: str
    min_kills: int
    next_kills: int | None
    stat_bonus_pct: float


RANK_TIERS: tuple[RankSpec, ...] = (
    RankSpec("UNRANKED", "Tân Binh", "", "", 0, 3, 0.00),
    RankSpec("BRONZE", "Đồng", "Đồng", "🥉", 3, 8, 0.05),
    RankSpec("SILVER", "Bạc", "Bạc", "🥈", 8, 16, 0.10),
    RankSpec("GOLD", "Vàng", "Vàng", "🥇", 16, 30, 0.18),
    RankSpec("PLAT1", "Bạch Kim I", "BK I", "💠", 30, 50, 0.24),
    RankSpec("PLAT2", "Bạch Kim II", "BK II", "💠", 50, 80, 0.30),
    RankSpec("PLAT3", "Bạch Kim III", "BK III", "👑", 80, None, 0.35),
)


@dataclass(frozen=True)
class PerkSpec:
    perk_type: str
    name_vi: str
    emoji: str
    description_vi: str
    values_by_level: tuple[float, float, float]  # Lv.1, Lv.2, Lv.3
    value_label: str


PERK_SPECS: dict[str, PerkSpec] = {
    "phoenix": PerkSpec(
        perk_type="phoenix",
        name_vi="Ngọc Phượng Hoàng",
        emoji="🔥",
        description_vi="Khi bị hạ gục lần đầu trong trận, tự hồi sinh ngay với % Max HP & thanh tẩy debuff (1 lần/trận).",
        values_by_level=(0.15, 0.22, 0.30),
        value_label="Hồi sinh",
    ),
    "damage": PerkSpec(
        perk_type="damage",
        name_vi="Ngọc Công Phá",
        emoji="⚔️",
        description_vi="Tăng vĩnh viễn chỉ số ATK chiến đấu cho con rồng được khảm.",
        values_by_level=(0.08, 0.14, 0.20),
        value_label="+ATK",
    ),
    "health": PerkSpec(
        perk_type="health",
        name_vi="Ngọc Sinh Mệnh",
        emoji="❤️",
        description_vi="Tăng vĩnh viễn chỉ số HP tối đa cho con rồng được khảm.",
        values_by_level=(0.08, 0.14, 0.20),
        value_label="+HP",
    ),
    "breeding": PerkSpec(
        perk_type="breeding",
        name_vi="Ngọc Lai Tạo",
        emoji="🥚",
        description_vi="Tăng tỉ lệ ra rồng bậc cao và mở khóa tỉ lệ đột biến rồng Thuần Khiết (Pure) / Nguyên Thủy (Primal) khi lai!",
        values_by_level=(0.15, 0.25, 0.35),
        value_label="+Lai Hiếm",
    ),
}

PERK_ORDER: tuple[str, ...] = ("phoenix", "damage", "health", "breeding")
MAX_PERK_SLOTS = 2
MAX_PERK_LEVEL = 3
# Stones needed to upgrade: Lv0->1 = 1 stone, Lv1->2 = 1 stone, Lv2->3 = 2 stones
PERK_UPGRADE_COST: dict[int, int] = {1: 1, 2: 1, 3: 2}


def get_rank_spec(kills: int) -> RankSpec:
    k = max(0, int(kills))
    chosen = RANK_TIERS[0]
    for tier in RANK_TIERS:
        if k >= tier.min_kills:
            chosen = tier
    return chosen


def perk_value(perk_type: str, level: int) -> float:
    spec = PERK_SPECS[perk_type]
    idx = max(1, min(MAX_PERK_LEVEL, int(level))) - 1
    return spec.values_by_level[idx]


def format_perk_tag(perk_type: str, level: int) -> str:
    spec = PERK_SPECS[perk_type]
    pct = int(round(perk_value(perk_type, level) * 100))
    return f"{spec.emoji} {spec.name_vi} Lv.{level} ({spec.value_label} {pct}%)"


def format_perk_short(perk_type: str, level: int) -> str:
    spec = PERK_SPECS[perk_type]
    return f"{spec.emoji}Lv{level}"


def apply_rank_and_perk_stats(
    base_stats: dict[str, int],
    kills: int = 0,
    perks: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Apply Combat Rank (+0%..+35% HP & ATK) and Health/Damage Perks (+8%..+20%) to base stats."""
    rank = get_rank_spec(kills)
    hp_mult = 1.0 + rank.stat_bonus_pct
    atk_mult = 1.0 + rank.stat_bonus_pct

    if perks:
        for pk in perks:
            ptype = str(pk.get("perk_type", ""))
            plv = int(pk.get("perk_level", 1))
            if ptype == "health":
                hp_mult += perk_value("health", plv)
            elif ptype == "damage":
                atk_mult += perk_value("damage", plv)

    return {
        "hp": int(round(base_stats["hp"] * hp_mult)),
        "atk": int(round(base_stats["atk"] * atk_mult)),
        "spd": int(base_stats["spd"]),
    }


def extract_phoenix_revive_pct(perks: list[dict[str, Any]] | None) -> float:
    if not perks:
        return 0.0
    for pk in perks:
        if str(pk.get("perk_type", "")) == "phoenix":
            return perk_value("phoenix", int(pk.get("perk_level", 1)))
    return 0.0


def extract_breeding_perk_bonus(perks: list[dict[str, Any]] | None) -> float:
    if not perks:
        return 0.0
    for pk in perks:
        if str(pk.get("perk_type", "")) == "breeding":
            return perk_value("breeding", int(pk.get("perk_level", 1)))
    return 0.0


async def get_dragons_rank_perk_map(
    db: aiosqlite.Connection,
    dragon_uids: list[str],
) -> dict[str, dict[str, Any]]:
    """Batch-load Combat Rank kills & equipped Perks for a list of dragon_uids (zero N+1 queries!)."""
    out: dict[str, dict[str, Any]] = {
        uid: {"kills": 0, "rank": RANK_TIERS[0], "perks": []}
        for uid in dragon_uids
    }
    if not dragon_uids:
        return out

    # Chunk in batches of 400 to stay safely below SQLite's parameter limit
    for start in range(0, len(dragon_uids), 400):
        chunk = dragon_uids[start : start + 400]
        ph = ",".join("?" for _ in chunk)

        rcur = await db.execute(
            f"SELECT dragon_uid, kills FROM dragon_ranks WHERE dragon_uid IN ({ph})",
            chunk,
        )
        for r in await rcur.fetchall():
            uid = str(r["dragon_uid"])
            k = int(r["kills"])
            out[uid]["kills"] = k
            out[uid]["rank"] = get_rank_spec(k)

        pcur = await db.execute(
            f"""
            SELECT dragon_uid, slot_index, perk_type, perk_level
            FROM dragon_perks
            WHERE dragon_uid IN ({ph})
            ORDER BY slot_index ASC
            """,
            chunk,
        )
        for r in await pcur.fetchall():
            uid = str(r["dragon_uid"])
            out[uid]["perks"].append(
                {
                    "slot_index": int(r["slot_index"]),
                    "perk_type": str(r["perk_type"]),
                    "perk_level": int(r["perk_level"]),
                }
            )
    return out


async def record_dragon_kills(
    db: aiosqlite.Connection,
    dragon_uids: list[str],
    kills_delta: int = 1,
    now: int | None = None,
) -> list[dict[str, Any]]:
    """
    Increment Combat Rank kills for participating player dragons (skips non-DB / bot UIDs cleanly).
    Returns list of rank-up notifications: [{'dragon_uid', 'old_rank', 'new_rank', 'kills'}].
    """
    clean_uids = [u for u in dict.fromkeys(str(x) for x in dragon_uids if x)]
    if not clean_uids or kills_delta <= 0:
        return []
    ts = int(now if now is not None else time.time())

    ph = ",".join("?" for _ in clean_uids)
    ecur = await db.execute(
        f"SELECT dragon_uid FROM player_dragons WHERE dragon_uid IN ({ph})",
        clean_uids,
    )
    valid_uids = [str(r["dragon_uid"]) for r in await ecur.fetchall()]
    if not valid_uids:
        return []

    rank_ups: list[dict[str, Any]] = []
    await db.execute("BEGIN IMMEDIATE")
    try:
        for uid in valid_uids:
            cur = await db.execute("SELECT kills FROM dragon_ranks WHERE dragon_uid = ?", (uid,))
            row = await cur.fetchone()
            old_k = int(row["kills"]) if row is not None else 0
            new_k = old_k + int(kills_delta)
            old_r = get_rank_spec(old_k)
            new_r = get_rank_spec(new_k)

            await db.execute(
                """
                INSERT INTO dragon_ranks (dragon_uid, kills, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(dragon_uid) DO UPDATE SET kills = excluded.kills, updated_at = excluded.updated_at
                """,
                (uid, new_k, ts),
            )
            if new_r.code != old_r.code:
                rank_ups.append(
                    {
                        "dragon_uid": uid,
                        "old_rank": old_r,
                        "new_rank": new_r,
                        "kills": new_k,
                    }
                )
        await db.execute("COMMIT")
        return rank_ups
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_player_perks(db: aiosqlite.Connection, user_id: int) -> dict[str, int]:
    cur = await db.execute(
        "SELECT perk_type, amount FROM player_perks WHERE user_id = ?",
        (user_id,),
    )
    bag = {pt: 0 for pt in PERK_ORDER}
    for r in await cur.fetchall():
        pt = str(r["perk_type"])
        if pt in bag:
            bag[pt] = int(r["amount"])
    return bag


async def grant_perk_in_tx(
    db: aiosqlite.Connection,
    user_id: int,
    perk_type: str,
    amount: int = 1,
) -> int:
    if perk_type not in PERK_SPECS:
        raise ValueError(f"Loại Ngọc Rồng không hợp lệ: {perk_type}")
    if amount <= 0:
        raise ValueError("Số lượng Ngọc phải > 0")
    await db.execute(
        """
        INSERT INTO player_perks (user_id, perk_type, amount) VALUES (?, ?, ?)
        ON CONFLICT(user_id, perk_type) DO UPDATE SET amount = amount + excluded.amount
        """,
        (user_id, perk_type, int(amount)),
    )
    cur = await db.execute(
        "SELECT amount FROM player_perks WHERE user_id = ? AND perk_type = ?",
        (user_id, perk_type),
    )
    return int((await cur.fetchone())[0])


async def equip_or_upgrade_perk(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    dragon_uid: str,
    perk_type: str,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Equip a Dragon Perk into an open slot (1..2) OR upgrade an already-equipped perk (Lv.1->2->3).
    """
    if perk_type not in PERK_SPECS:
        raise ValueError(f"Loại Ngọc Rồng không hợp lệ: {perk_type}")
    spec = PERK_SPECS[perk_type]
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        dcur = await db.execute(
            "SELECT * FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, user_id),
        )
        drow = await dcur.fetchone()
        if drow is None:
            raise ValueError("Không tìm thấy con rồng này thuộc sở hữu của bạn.")

        pcur = await db.execute(
            "SELECT slot_index, perk_type, perk_level FROM dragon_perks WHERE dragon_uid = ? ORDER BY slot_index ASC",
            (dragon_uid,),
        )
        equipped = [dict(r) for r in await pcur.fetchall()]
        existing = next((e for e in equipped if e["perk_type"] == perk_type), None)

        if existing is not None:
            cur_lv = int(existing["perk_level"])
            if cur_lv >= MAX_PERK_LEVEL:
                raise ValueError(f"{spec.emoji} **{spec.name_vi}** trên rồng này đã đạt tối đa **Lv.{MAX_PERK_LEVEL}**!")
            target_lv = cur_lv + 1
            slot_idx = int(existing["slot_index"])
            action = "UPGRADE"
        else:
            used_slots = {int(e["slot_index"]) for e in equipped}
            free_slot = next((i for i in range(1, MAX_PERK_SLOTS + 1) if i not in used_slots), None)
            if free_slot is None:
                raise ValueError(
                    f"Rồng này đã khảm đủ **{MAX_PERK_SLOTS}/{MAX_PERK_SLOTS} ô Ngọc**! Hãy tháo bớt 1 ô hoặc nâng cấp Ngọc đang có."
                )
            target_lv = 1
            slot_idx = free_slot
            action = "EQUIP"

        cost_stones = PERK_UPGRADE_COST[target_lv]
        bcur = await db.execute(
            "SELECT amount FROM player_perks WHERE user_id = ? AND perk_type = ?",
            (user_id, perk_type),
        )
        brow = await bcur.fetchone()
        have = int(brow["amount"]) if brow is not None else 0
        if have < cost_stones:
            raise ValueError(
                f"Không đủ {spec.emoji} **{spec.name_vi}** trong túi! Đang có **{have}**, cần **{cost_stones}** viên "
                f"(săn từ `/bosuutap` hoặc Rương Bang Hội `/banghoi`)."
            )

        await db.execute(
            "UPDATE player_perks SET amount = amount - ? WHERE user_id = ? AND perk_type = ?",
            (cost_stones, user_id, perk_type),
        )
        if action == "EQUIP":
            await db.execute(
                """
                INSERT INTO dragon_perks (dragon_uid, slot_index, perk_type, perk_level, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (dragon_uid, slot_idx, perk_type, target_lv, ts),
            )
        else:
            await db.execute(
                "UPDATE dragon_perks SET perk_level = ?, updated_at = ? WHERE dragon_uid = ? AND slot_index = ?",
                (target_lv, ts, dragon_uid, slot_idx),
            )
        await db.execute("COMMIT")
        sp = catalog.dragons[str(drow["species_id"])]
        return {
            "action": action,
            "dragon_uid": dragon_uid,
            "dragon_name": drow["nickname"] or sp.name_vi,
            "species_id": sp.id,
            "slot_index": slot_idx,
            "perk_type": perk_type,
            "perk_name": spec.name_vi,
            "perk_emoji": spec.emoji,
            "new_level": target_lv,
            "stones_spent": cost_stones,
            "stones_left": have - cost_stones,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def unequip_dragon_perk(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    dragon_uid: str,
    slot_index: int,
) -> dict[str, Any]:
    """Remove a Dragon Perk from slot 1 or 2 and refund 1 stone back to player's inventory."""
    if slot_index not in (1, 2):
        raise ValueError("Ô Ngọc phải là 1 hoặc 2.")

    await db.execute("BEGIN IMMEDIATE")
    try:
        dcur = await db.execute(
            "SELECT species_id, nickname FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, user_id),
        )
        drow = await dcur.fetchone()
        if drow is None:
            raise ValueError("Không tìm thấy con rồng này.")

        pcur = await db.execute(
            "SELECT perk_type, perk_level FROM dragon_perks WHERE dragon_uid = ? AND slot_index = ?",
            (dragon_uid, slot_index),
        )
        prow = await pcur.fetchone()
        if prow is None:
            raise ValueError(f"Ô Ngọc #{slot_index} đang trống.")

        ptype = str(prow["perk_type"])
        plv = int(prow["perk_level"])
        await db.execute(
            "DELETE FROM dragon_perks WHERE dragon_uid = ? AND slot_index = ?",
            (dragon_uid, slot_index),
        )
        refund = 1
        new_amt = await grant_perk_in_tx(db, user_id, ptype, refund)
        await db.execute("COMMIT")
        spec = PERK_SPECS[ptype]
        sp = catalog.dragons[str(drow["species_id"])]
        return {
            "dragon_name": drow["nickname"] or sp.name_vi,
            "slot_index": slot_index,
            "perk_type": ptype,
            "perk_name": spec.name_vi,
            "perk_emoji": spec.emoji,
            "old_level": plv,
            "refunded_stones": refund,
            "total_stones": new_amt,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
