from __future__ import annotations

import datetime
import json
import random
import time
import uuid
from typing import Any

import aiosqlite

from bot.engine.economy import mutate_currency_in_tx

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

MAX_EQUIP_ENHANCE = 15
MAX_EQUIP_TRADES = 1  # Cho phép giao dịch qua Chợ 1 lần; sau đó khóa vĩnh viễn (Soulbound)

FORGE_GEM_COST_1 = 50
FORGE_GEM_COST_10 = 450

EQUIP_SLOTS: dict[str, dict[str, Any]] = {
    "CLAW": {
        "slot_type": "CLAW",
        "name_vi": "Long Trảo",
        "emoji": "⚔️",
        "main_label": "+ATK & Chí Mạng",
        "base_atk": 95,
        "base_crit_pct": 0.02,
    },
    "ARMOR": {
        "slot_type": "ARMOR",
        "name_vi": "Long Giáp",
        "emoji": "🛡️",
        "main_label": "+HP & Giảm Sát Thương",
        "base_hp": 720,
        "base_dmg_red_pct": 0.02,
    },
    "WING": {
        "slot_type": "WING",
        "name_vi": "Long Dực",
        "emoji": "🪽",
        "main_label": "+SPD & HP",
        "base_spd": 8,
        "base_hp": 320,
    },
    "SEAL": {
        "slot_type": "SEAL",
        "name_vi": "Long Ấn",
        "emoji": "💍",
        "main_label": "+%ATK, +%HP & Xuyên Giáp",
        "base_atk_pct": 0.03,
        "base_hp_pct": 0.03,
        "base_pen_pct": 0.02,
    },
}
EQUIP_SLOT_ORDER: tuple[str, ...] = ("CLAW", "ARMOR", "WING", "SEAL")

EQUIP_RARITIES: dict[str, dict[str, Any]] = {
    "GREEN": {
        "rarity": "GREEN",
        "order": 1,
        "name_vi": "Xanh Lá",
        "emoji": "🟢",
        "color": "#22c55e",
        "next_rarity": "BLUE",
        "main_mult": 1.0,
        "substat_count": 0,
        "sub_scale": 1.0,
        "merge_gold": 10_000,
        "merge_cores": 0,
        "reroll_gold": 0,
        "dismantle_stones": 3,
    },
    "BLUE": {
        "rarity": "BLUE",
        "order": 2,
        "name_vi": "Xanh Dương",
        "emoji": "🔵",
        "color": "#38bdf8",
        "next_rarity": "PURPLE",
        "main_mult": 1.45,
        "substat_count": 1,
        "sub_scale": 1.0,
        "merge_gold": 25_000,
        "merge_cores": 0,
        "reroll_gold": 12_000,
        "dismantle_stones": 7,
    },
    "PURPLE": {
        "rarity": "PURPLE",
        "order": 3,
        "name_vi": "Tím",
        "emoji": "🟣",
        "color": "#a855f7",
        "next_rarity": "ORANGE",
        "main_mult": 2.05,
        "substat_count": 2,
        "sub_scale": 1.25,
        "merge_gold": 60_000,
        "merge_cores": 0,
        "reroll_gold": 25_000,
        "dismantle_stones": 15,
    },
    "ORANGE": {
        "rarity": "ORANGE",
        "order": 4,
        "name_vi": "Cam",
        "emoji": "🟠",
        "color": "#f97316",
        "next_rarity": "GOLD",
        "main_mult": 2.85,
        "substat_count": 3,
        "sub_scale": 1.55,
        "merge_gold": 140_000,
        "merge_cores": 0,
        "reroll_gold": 45_000,
        "dismantle_stones": 32,
    },
    "GOLD": {
        "rarity": "GOLD",
        "order": 5,
        "name_vi": "Vàng",
        "emoji": "🟡",
        "color": "#eab308",
        "next_rarity": "PRISMATIC",
        "main_mult": 3.85,
        "substat_count": 4,
        "sub_scale": 1.90,
        "merge_gold": 320_000,
        "merge_cores": 1,
        "reroll_gold": 75_000,
        "dismantle_stones": 70,
    },
    "PRISMATIC": {
        "rarity": "PRISMATIC",
        "order": 6,
        "name_vi": "7 Màu",
        "emoji": "🌈",
        "color": "#ec4899",
        "next_rarity": None,
        "main_mult": 5.20,
        "substat_count": 4,
        "sub_scale": 2.40,
        "merge_gold": 0,
        "merge_cores": 0,
        "reroll_gold": 120_000,
        "dismantle_stones": 160,
    },
}
EQUIP_RARITY_ORDER: tuple[str, ...] = ("GREEN", "BLUE", "PURPLE", "ORANGE", "GOLD", "PRISMATIC")

SUBSTAT_SPECS: dict[str, dict[str, Any]] = {
    "atk_pct": {"label": "%ATK", "min": 2.0, "max": 4.5, "unit": "%", "is_int": False},
    "hp_pct": {"label": "%HP", "min": 2.0, "max": 4.5, "unit": "%", "is_int": False},
    "spd_flat": {"label": "SPD", "min": 2, "max": 5, "unit": "", "is_int": True},
    "crit_pct": {"label": "%Chí Mạng", "min": 1.5, "max": 3.5, "unit": "%", "is_int": False},
    "dmg_red_pct": {"label": "%Giảm ST", "min": 1.0, "max": 2.8, "unit": "%", "is_int": False},
    "pen_pct": {"label": "%Xuyên Giáp", "min": 1.5, "max": 3.5, "unit": "%", "is_int": False},
}
SUBSTAT_KEYS: tuple[str, ...] = tuple(SUBSTAT_SPECS.keys())

EQUIP_MATERIAL_SHOP: dict[str, dict[str, Any]] = {
    "protect_stone": {
        "mat_id": "protect_stone",
        "col": "protect_stones",
        "name_vi": "Đá Bảo Hộ (+10→+15)",
        "emoji": "🛡️",
        "cost_gems": 20,
        "desc_vi": "Chống tụt cấp & tăng +15% tỉ lệ thành công khi cường hóa từ +10 đến +15.",
    },
    "lock_stone": {
        "mat_id": "lock_stone",
        "col": "lock_stones",
        "name_vi": "Đá Khóa Dòng Phụ",
        "emoji": "🔒",
        "cost_gems": 20,
        "desc_vi": "Giữ nguyên 1 dòng phụ ưng ý khi Tẩy Dòng trang bị 🔵→🌈.",
    },
    "prismatic_core": {
        "mat_id": "prismatic_core",
        "col": "prismatic_cores",
        "name_vi": "Hồn Thạch 7 Màu",
        "emoji": "🌈",
        "cost_gems": 120,
        "desc_vi": "Nguyên liệu bắt buộc để ghép 3 món 🟡 Vàng lên bậc tối thượng 🌈 7 Màu.",
    },
}

# Enhance table for target level (1..15)
ENHANCE_COSTS: dict[int, dict[str, Any]] = {
    1: {"gold": 2_000, "stones": 1, "rate": 1.00},
    2: {"gold": 3_500, "stones": 1, "rate": 1.00},
    3: {"gold": 5_500, "stones": 2, "rate": 1.00},
    4: {"gold": 8_000, "stones": 2, "rate": 1.00},
    5: {"gold": 12_000, "stones": 3, "rate": 1.00},
    6: {"gold": 18_000, "stones": 4, "rate": 1.00},
    7: {"gold": 26_000, "stones": 5, "rate": 1.00},
    8: {"gold": 36_000, "stones": 6, "rate": 1.00},
    9: {"gold": 48_000, "stones": 8, "rate": 1.00},
    10: {"gold": 65_000, "stones": 10, "rate": 0.75},
    11: {"gold": 85_000, "stones": 12, "rate": 0.65},
    12: {"gold": 110_000, "stones": 15, "rate": 0.55},
    13: {"gold": 145_000, "stones": 18, "rate": 0.45},
    14: {"gold": 185_000, "stones": 22, "rate": 0.35},
    15: {"gold": 240_000, "stones": 28, "rate": 0.25},
}


def _vn_day_key(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts, tz=VN_TZ).strftime("%Y-%m-%d")


def _roll_one_substat(rarity: str, exclude_keys: set[str], rng: random.Random) -> dict[str, Any]:
    rmeta = EQUIP_RARITIES[rarity]
    scale = float(rmeta["sub_scale"])
    pool = [k for k in SUBSTAT_KEYS if k not in exclude_keys] or list(SUBSTAT_KEYS)
    key = rng.choice(pool)
    spec = SUBSTAT_SPECS[key]
    raw_val = rng.uniform(float(spec["min"]) * scale, float(spec["max"]) * scale)
    val: int | float = max(1, int(round(raw_val))) if spec["is_int"] else round(raw_val, 1)
    return {"type": key, "value": val}


def roll_substats_for_rarity(rarity: str, rng: random.Random | None = None) -> list[dict[str, Any]]:
    r = rng or random.Random()
    count = int(EQUIP_RARITIES[rarity]["substat_count"])
    out: list[dict[str, Any]] = []
    used: set[str] = set()
    for _ in range(count):
        sub = _roll_one_substat(rarity, used, r)
        used.add(sub["type"])
        out.append(sub)
    return out


def calc_equipment_stats(
    slot_type: str,
    rarity: str,
    enhance_level: int,
    substats: list[dict[str, Any]],
) -> dict[str, float]:
    """Compute exact stat contributions of a single equipment piece."""
    sl = EQUIP_SLOTS[slot_type]
    rm = EQUIP_RARITIES[rarity]
    enh = max(0, min(MAX_EQUIP_ENHANCE, int(enhance_level)))
    mult = float(rm["main_mult"]) * (1.0 + 0.10 * enh)

    stats: dict[str, float] = {
        "hp_flat": 0.0,
        "atk_flat": 0.0,
        "spd_flat": 0.0,
        "hp_pct": 0.0,
        "atk_pct": 0.0,
        "crit_pct": 0.0,
        "dmg_red_pct": 0.0,
        "armor_pen_pct": 0.0,
    }
    if "base_atk" in sl:
        stats["atk_flat"] += round(sl["base_atk"] * mult)
    if "base_hp" in sl:
        stats["hp_flat"] += round(sl["base_hp"] * mult)
    if "base_spd" in sl:
        stats["spd_flat"] += round(sl["base_spd"] * (1.0 + 0.25 * (rm["order"] - 1)) * (1.0 + 0.06 * enh))
    if "base_crit_pct" in sl:
        stats["crit_pct"] += round(sl["base_crit_pct"] * (1.0 + 0.25 * (rm["order"] - 1)) * (1.0 + 0.04 * enh), 4)
    if "base_dmg_red_pct" in sl:
        stats["dmg_red_pct"] += round(sl["base_dmg_red_pct"] * (1.0 + 0.25 * (rm["order"] - 1)) * (1.0 + 0.04 * enh), 4)
    if "base_atk_pct" in sl:
        stats["atk_pct"] += round(sl["base_atk_pct"] * (1.0 + 0.30 * (rm["order"] - 1)) * (1.0 + 0.05 * enh), 4)
    if "base_hp_pct" in sl:
        stats["hp_pct"] += round(sl["base_hp_pct"] * (1.0 + 0.30 * (rm["order"] - 1)) * (1.0 + 0.05 * enh), 4)
    if "base_pen_pct" in sl:
        stats["armor_pen_pct"] += round(sl["base_pen_pct"] * (1.0 + 0.30 * (rm["order"] - 1)) * (1.0 + 0.04 * enh), 4)

    for sub in substats:
        st = str(sub.get("type", ""))
        val = float(sub.get("value", 0) or 0)
        if st == "atk_pct":
            stats["atk_pct"] += val / 100.0
        elif st == "hp_pct":
            stats["hp_pct"] += val / 100.0
        elif st == "spd_flat":
            stats["spd_flat"] += val
        elif st == "crit_pct":
            stats["crit_pct"] += val / 100.0
        elif st == "dmg_red_pct":
            stats["dmg_red_pct"] += val / 100.0
        elif st == "pen_pct":
            stats["armor_pen_pct"] += val / 100.0
    return stats


def aggregate_equipment_bonuses(items: list[dict[str, Any]]) -> dict[str, float]:
    """Sum stat contributions across all equipped items of a dragon."""
    total: dict[str, float] = {
        "hp_flat": 0.0,
        "atk_flat": 0.0,
        "spd_flat": 0.0,
        "hp_pct": 0.0,
        "atk_pct": 0.0,
        "crit_pct": 0.0,
        "dmg_red_pct": 0.0,
        "armor_pen_pct": 0.0,
    }
    for it in items:
        s = it.get("stats") or calc_equipment_stats(
            it["slot_type"], it["rarity"], it["enhance_level"], it.get("substats") or []
        )
        for k in total:
            total[k] += float(s.get(k, 0.0) or 0.0)
    return total


def serialize_equipment_row(row: aiosqlite.Row | dict[str, Any], *, is_listed: bool = False) -> dict[str, Any]:
    slot = str(row["slot_type"])
    rar = str(row["rarity"])
    enh = int(row["enhance_level"] or 0)
    try:
        subs = json.loads(row["substats_json"] or "[]")
        if not isinstance(subs, list):
            subs = []
    except Exception:
        subs = []
    sl_meta = EQUIP_SLOTS[slot]
    rm_meta = EQUIP_RARITIES[rar]
    tc = int(row["trade_count"] or 0)
    stats = calc_equipment_stats(slot, rar, enh, subs)
    sub_display = []
    for s in subs:
        sp = SUBSTAT_SPECS.get(str(s.get("type", "")))
        if sp:
            sub_display.append(f"+{s['value']}{sp['unit']} {sp['label']}")
    return {
        "equip_uid": str(row["equip_uid"]),
        "user_id": int(row["user_id"]),
        "slot_type": slot,
        "slot_name": sl_meta["name_vi"],
        "slot_emoji": sl_meta["emoji"],
        "rarity": rar,
        "rarity_name": rm_meta["name_vi"],
        "rarity_emoji": rm_meta["emoji"],
        "rarity_color": rm_meta["color"],
        "rarity_order": rm_meta["order"],
        "next_rarity": rm_meta["next_rarity"],
        "enhance_level": enh,
        "max_enhance": MAX_EQUIP_ENHANCE,
        "substats": subs,
        "substats_text": sub_display,
        "stats": stats,
        "equipped_dragon_uid": row["equipped_dragon_uid"],
        "trade_count": tc,
        "trade_locked": tc >= MAX_EQUIP_TRADES,
        "is_listed": is_listed,
        "created_at": int(row["created_at"] or 0),
        "title_vi": f"{sl_meta['emoji']} {sl_meta['name_vi']} {rm_meta['emoji']} {rm_meta['name_vi']}"
        + (f" +{enh}" if enh > 0 else ""),
    }


async def get_dragons_equipment_map(
    db: aiosqlite.Connection,
    dragon_uids: list[str],
) -> dict[str, dict[str, Any]]:
    """Batch-load equipped items and aggregated stat bonuses for a list of dragon_uids (single SQL query)."""
    out: dict[str, dict[str, Any]] = {
        uid: {"items": [], "bonuses": aggregate_equipment_bonuses([])}
        for uid in dragon_uids
    }
    if not dragon_uids:
        return out
    for start in range(0, len(dragon_uids), 400):
        chunk = dragon_uids[start : start + 400]
        ph = ",".join("?" for _ in chunk)
        cur = await db.execute(
            f"SELECT * FROM player_equipment WHERE equipped_dragon_uid IN ({ph})",
            chunk,
        )
        for r in await cur.fetchall():
            duid = str(r["equipped_dragon_uid"])
            if duid in out:
                out[duid]["items"].append(serialize_equipment_row(r))
    for duid, bundle in out.items():
        bundle["items"].sort(key=lambda x: EQUIP_SLOT_ORDER.index(x["slot_type"]))
        bundle["bonuses"] = aggregate_equipment_bonuses(bundle["items"])
    return out


async def grant_equipment_in_tx(
    db: aiosqlite.Connection,
    user_id: int,
    slot_type: str,
    rarity: str,
    *,
    enhance_level: int = 0,
    trade_count: int = 0,
    rng: random.Random | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """Insert a newly rolled equipment piece inside an active transaction."""
    ts = int(now if now is not None else time.time())
    uid = f"eq_{uuid.uuid4().hex[:14]}"
    subs = roll_substats_for_rarity(rarity, rng=rng)
    await db.execute(
        """
        INSERT INTO player_equipment
            (equip_uid, user_id, slot_type, rarity, enhance_level, substats_json, equipped_dragon_uid, trade_count, created_at)
        VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?)
        """,
        (uid, user_id, slot_type, rarity, int(enhance_level), json.dumps(subs), int(trade_count), ts),
    )
    row_cur = await db.execute("SELECT * FROM player_equipment WHERE equip_uid = ?", (uid,))
    row = await row_cur.fetchone()
    return serialize_equipment_row(row)


async def grant_equipment_materials_in_tx(
    db: aiosqlite.Connection,
    user_id: int,
    *,
    enhance_stones: int = 0,
    protect_stones: int = 0,
    lock_stones: int = 0,
    prismatic_cores: int = 0,
    now: int | None = None,
) -> None:
    ts = int(now if now is not None else time.time())
    await db.execute(
        """
        INSERT INTO player_equipment_materials
            (user_id, enhance_stones, protect_stones, lock_stones, prismatic_cores, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            enhance_stones  = enhance_stones  + excluded.enhance_stones,
            protect_stones  = protect_stones  + excluded.protect_stones,
            lock_stones     = lock_stones     + excluded.lock_stones,
            prismatic_cores = prismatic_cores + excluded.prismatic_cores,
            updated_at      = excluded.updated_at
        """,
        (user_id, max(0, enhance_stones), max(0, protect_stones), max(0, lock_stones), max(0, prismatic_cores), ts),
    )


async def _get_materials_row(db: aiosqlite.Connection, user_id: int) -> dict[str, Any]:
    cur = await db.execute("SELECT * FROM player_equipment_materials WHERE user_id = ?", (user_id,))
    row = await cur.fetchone()
    if row is None:
        return {
            "enhance_stones": 0,
            "protect_stones": 0,
            "lock_stones": 0,
            "prismatic_cores": 0,
            "pity_10": 0,
            "pity_40": 0,
            "free_forge_day": "",
        }
    return dict(row)


async def get_equipment_inventory(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    day_key = _vn_day_key(ts)
    mats = await _get_materials_row(db, user_id)

    l_cur = await db.execute(
        "SELECT equipment_uid FROM market_listings WHERE item_type = 'EQUIPMENT' AND status = 'OPEN' AND equipment_uid IS NOT NULL"
    )
    listed_uids = {str(r["equipment_uid"]) for r in await l_cur.fetchall()}

    e_cur = await db.execute(
        "SELECT * FROM player_equipment WHERE user_id = ? ORDER BY enhance_level DESC, created_at DESC",
        (user_id,),
    )
    items = [
        serialize_equipment_row(r, is_listed=(str(r["equip_uid"]) in listed_uids))
        for r in await e_cur.fetchall()
    ]
    items.sort(
        key=lambda x: (EQUIP_RARITIES[x["rarity"]]["order"], x["enhance_level"], x["created_at"]),
        reverse=True,
    )

    p_cur = await db.execute("SELECT gold, gems FROM players WHERE user_id = ?", (user_id,))
    prow = await p_cur.fetchone()
    return {
        "player": {
            "gold": int(prow["gold"]) if prow else 0,
            "gems": int(prow["gems"]) if prow else 0,
        },
        "materials": {
            "enhance_stones": int(mats["enhance_stones"]),
            "protect_stones": int(mats["protect_stones"]),
            "lock_stones": int(mats["lock_stones"]),
            "prismatic_cores": int(mats["prismatic_cores"]),
        },
        "forge": {
            "pity_10": int(mats["pity_10"]),
            "pity_40": int(mats["pity_40"]),
            "free_available": str(mats["free_forge_day"]) != day_key,
            "cost_1_gems": FORGE_GEM_COST_1,
            "cost_10_gems": FORGE_GEM_COST_10,
        },
        "shop": list(EQUIP_MATERIAL_SHOP.values()),
        "enhance_table": ENHANCE_COSTS,
        "rarities": EQUIP_RARITIES,
        "slots": EQUIP_SLOTS,
        "items": items,
    }


async def equip_item(
    db: aiosqlite.Connection,
    user_id: int,
    equip_uid: str,
    dragon_uid: str,
) -> dict[str, Any]:
    await db.execute("BEGIN IMMEDIATE")
    try:
        ecur = await db.execute(
            "SELECT * FROM player_equipment WHERE equip_uid = ? AND user_id = ?",
            (equip_uid, user_id),
        )
        erow = await ecur.fetchone()
        if erow is None:
            raise ValueError("Không tìm thấy món trang bị này.")

        lcur = await db.execute(
            "SELECT 1 FROM market_listings WHERE equipment_uid = ? AND status = 'OPEN' LIMIT 1",
            (equip_uid,),
        )
        if await lcur.fetchone() is not None:
            raise ValueError("Trang bị đang được treo bán trên Chợ, không thể lắp lên rồng!")

        dcur = await db.execute(
            "SELECT dragon_uid, species_id, nickname FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, user_id),
        )
        drow = await dcur.fetchone()
        if drow is None:
            raise ValueError("Không tìm thấy con rồng này trong tài khoản của bạn.")

        slot_type = str(erow["slot_type"])
        await db.execute(
            "UPDATE player_equipment SET equipped_dragon_uid = NULL WHERE equipped_dragon_uid = ? AND slot_type = ?",
            (dragon_uid, slot_type),
        )
        await db.execute(
            "UPDATE player_equipment SET equipped_dragon_uid = ? WHERE equip_uid = ?",
            (dragon_uid, equip_uid),
        )
        await db.execute("COMMIT")
        new_cur = await db.execute("SELECT * FROM player_equipment WHERE equip_uid = ?", (equip_uid,))
        return {
            "equipment": serialize_equipment_row(await new_cur.fetchone()),
            "dragon_uid": dragon_uid,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def unequip_item(
    db: aiosqlite.Connection,
    user_id: int,
    equip_uid: str,
) -> dict[str, Any]:
    await db.execute("BEGIN IMMEDIATE")
    try:
        ecur = await db.execute(
            "SELECT * FROM player_equipment WHERE equip_uid = ? AND user_id = ?",
            (equip_uid, user_id),
        )
        erow = await ecur.fetchone()
        if erow is None:
            raise ValueError("Không tìm thấy món trang bị này.")
        if not erow["equipped_dragon_uid"]:
            raise ValueError("Trang bị này chưa được lắp lên rồng nào.")
        await db.execute(
            "UPDATE player_equipment SET equipped_dragon_uid = NULL WHERE equip_uid = ?",
            (equip_uid,),
        )
        await db.execute("COMMIT")
        new_cur = await db.execute("SELECT * FROM player_equipment WHERE equip_uid = ?", (equip_uid,))
        return {"equipment": serialize_equipment_row(await new_cur.fetchone())}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def enhance_equipment(
    db: aiosqlite.Connection,
    user_id: int,
    equip_uid: str,
    *,
    use_protect: bool = False,
    rng: random.Random | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    rand = rng or random.Random()
    await db.execute("BEGIN IMMEDIATE")
    try:
        ecur = await db.execute(
            "SELECT * FROM player_equipment WHERE equip_uid = ? AND user_id = ?",
            (equip_uid, user_id),
        )
        erow = await ecur.fetchone()
        if erow is None:
            raise ValueError("Không tìm thấy món trang bị này.")
        cur_lv = int(erow["enhance_level"] or 0)
        if cur_lv >= MAX_EQUIP_ENHANCE:
            raise ValueError(f"Trang bị đã đạt cường hóa tối đa **+{MAX_EQUIP_ENHANCE}**!")

        lcur = await db.execute(
            "SELECT 1 FROM market_listings WHERE equipment_uid = ? AND status = 'OPEN' LIMIT 1",
            (equip_uid,),
        )
        if await lcur.fetchone() is not None:
            raise ValueError("Trang bị đang treo bán trên Chợ, không thể cường hóa!")

        target_lv = cur_lv + 1
        cfg = ENHANCE_COSTS[target_lv]
        gold_cost = int(cfg["gold"])
        stone_cost = int(cfg["stones"])
        base_rate = float(cfg["rate"])

        mats = await _get_materials_row(db, user_id)
        if int(mats["enhance_stones"]) < stone_cost:
            raise ValueError(
                f"Cần **{stone_cost} Đá Cường Hóa** (bạn đang có {mats['enhance_stones']}). Hãy săn Boss/Vực Thẳm/Lò Đúc!"
            )

        protect_used = False
        if use_protect and target_lv >= 10:
            if int(mats["protect_stones"]) < 1:
                raise ValueError("Bạn không còn **Đá Bảo Hộ** trong túi (mua 20 💎/viên)!")
            protect_used = True

        new_gold = await mutate_currency_in_tx(
            db, user_id, "gold", -gold_cost, reason=f"equip_enhance:{equip_uid}:+{target_lv}", ts=ts
        )
        await db.execute(
            """
            UPDATE player_equipment_materials
            SET enhance_stones = enhance_stones - ?,
                protect_stones = protect_stones - ?,
                updated_at = ?
            WHERE user_id = ?
            """,
            (stone_cost, 1 if protect_used else 0, ts, user_id),
        )

        eff_rate = min(1.0, base_rate + (0.15 if protect_used else 0.0))
        success = rand.random() < eff_rate
        if success:
            new_lv = target_lv
        elif target_lv >= 10 and not protect_used:
            new_lv = max(9, cur_lv - 1)
        else:
            new_lv = cur_lv

        await db.execute(
            "UPDATE player_equipment SET enhance_level = ? WHERE equip_uid = ?",
            (new_lv, equip_uid),
        )
        await db.execute("COMMIT")
        new_cur = await db.execute("SELECT * FROM player_equipment WHERE equip_uid = ?", (equip_uid,))
        return {
            "success": success,
            "old_level": cur_lv,
            "new_level": new_lv,
            "protect_used": protect_used,
            "effective_rate_pct": int(round(eff_rate * 100)),
            "gold_spent": gold_cost,
            "stones_spent": stone_cost,
            "new_gold_balance": new_gold,
            "equipment": serialize_equipment_row(await new_cur.fetchone()),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def merge_equipment(
    db: aiosqlite.Connection,
    user_id: int,
    equip_uids: list[str],
    *,
    rng: random.Random | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Merge 3 unequipped, unlisted items of the same slot & rarity into 1 next-tier item.
    - Keeps max(enhance_level) of the 3 inputs.
    - Upgrading GOLD -> PRISMATIC requires 1 Hồn Thạch 7 Màu.
    - TRADE-LOCK PROPAGATION: if ANY of the 3 inputs has trade_count >= 1, the output is ALSO trade-locked (trade_count = 1)!
    """
    clean_uids = list(dict.fromkeys(str(u).strip() for u in equip_uids if str(u).strip()))
    if len(clean_uids) != 3:
        raise ValueError("Cần chọn đúng **3 món trang bị khác nhau** để ghép lên bậc!")

    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        ph = ",".join("?" for _ in clean_uids)
        cur = await db.execute(
            f"SELECT * FROM player_equipment WHERE equip_uid IN ({ph}) AND user_id = ?",
            [*clean_uids, user_id],
        )
        rows = await cur.fetchall()
        if len(rows) != 3:
            raise ValueError("Không tìm thấy đủ 3 món trang bị thuộc sở hữu của bạn.")

        lcur = await db.execute(
            f"SELECT 1 FROM market_listings WHERE equipment_uid IN ({ph}) AND status = 'OPEN' LIMIT 1",
            clean_uids,
        )
        if await lcur.fetchone() is not None:
            raise ValueError("Không thể ghép trang bị đang treo bán trên Chợ!")

        slots = {str(r["slot_type"]) for r in rows}
        rars = {str(r["rarity"]) for r in rows}
        if len(slots) != 1 or len(rars) != 1:
            raise ValueError("Cả 3 món nguyên liệu phải **cùng loại ô** và **cùng bậc phẩm chất**!")
        for r in rows:
            if r["equipped_dragon_uid"]:
                raise ValueError("Hãy tháo hết 3 món trang bị khỏi rồng trước khi ghép!")

        slot_type = next(iter(slots))
        rarity = next(iter(rars))
        rmeta = EQUIP_RARITIES[rarity]
        next_rar = rmeta["next_rarity"]
        if not next_rar:
            raise ValueError("🌈 Trang bị bậc **7 Màu** đã đạt phẩm chất tối đa!")

        gold_cost = int(rmeta["merge_gold"])
        cores_needed = int(rmeta["merge_cores"])
        if cores_needed > 0:
            mats = await _get_materials_row(db, user_id)
            if int(mats["prismatic_cores"]) < cores_needed:
                raise ValueError(
                    f"Ghép lên 🌈 **7 Màu** cần **{cores_needed} Hồn Thạch 7 Màu** (bạn đang có {mats['prismatic_cores']})!"
                )

        new_gold = await mutate_currency_in_tx(
            db, user_id, "gold", -gold_cost, reason=f"equip_merge:{rarity}->{next_rar}", ts=ts
        )
        if cores_needed > 0:
            await db.execute(
                "UPDATE player_equipment_materials SET prismatic_cores = prismatic_cores - ?, updated_at = ? WHERE user_id = ?",
                (cores_needed, ts, user_id),
            )

        best_enh = max(int(r["enhance_level"] or 0) for r in rows)
        any_locked = any(int(r["trade_count"] or 0) >= MAX_EQUIP_TRADES for r in rows)
        new_trade_count = MAX_EQUIP_TRADES if any_locked else 0

        await db.execute(f"DELETE FROM player_equipment WHERE equip_uid IN ({ph})", clean_uids)
        created = await grant_equipment_in_tx(
            db,
            user_id,
            slot_type,
            next_rar,
            enhance_level=best_enh,
            trade_count=new_trade_count,
            rng=rng,
            now=ts,
        )
        await db.execute("COMMIT")
        return {
            "equipment": created,
            "inherited_lock": any_locked,
            "gold_spent": gold_cost,
            "cores_spent": cores_needed,
            "new_gold_balance": new_gold,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def reroll_equipment_substats(
    db: aiosqlite.Connection,
    user_id: int,
    equip_uid: str,
    locked_indices: list[int] | None = None,
    *,
    rng: random.Random | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    rand = rng or random.Random()
    locked_set = sorted({int(i) for i in (locked_indices or [])})

    await db.execute("BEGIN IMMEDIATE")
    try:
        ecur = await db.execute(
            "SELECT * FROM player_equipment WHERE equip_uid = ? AND user_id = ?",
            (equip_uid, user_id),
        )
        erow = await ecur.fetchone()
        if erow is None:
            raise ValueError("Không tìm thấy món trang bị này.")

        rarity = str(erow["rarity"])
        rmeta = EQUIP_RARITIES[rarity]
        sub_cnt = int(rmeta["substat_count"])
        if sub_cnt <= 0:
            raise ValueError("Trang bị bậc 🟢 Xanh Lá chưa có dòng phụ để tẩy (cần từ 🔵 Xanh Dương trở lên)!")

        cur_subs = json.loads(erow["substats_json"] or "[]")
        for idx in locked_set:
            if idx < 0 or idx >= len(cur_subs):
                raise ValueError("Vị trí dòng phụ muốn khóa không hợp lệ.")
        if len(locked_set) >= len(cur_subs):
            raise ValueError("Không thể khóa tất cả dòng phụ (cần ít nhất 1 dòng để tẩy)!")

        lock_cost = len(locked_set)
        if lock_cost > 0:
            mats = await _get_materials_row(db, user_id)
            if int(mats["lock_stones"]) < lock_cost:
                raise ValueError(
                    f"Cần **{lock_cost} Đá Khóa Dòng** (bạn đang có {mats['lock_stones']})!"
                )

        gold_cost = int(rmeta["reroll_gold"])
        new_gold = await mutate_currency_in_tx(
            db, user_id, "gold", -gold_cost, reason=f"equip_reroll:{equip_uid}", ts=ts
        )
        if lock_cost > 0:
            await db.execute(
                "UPDATE player_equipment_materials SET lock_stones = lock_stones - ?, updated_at = ? WHERE user_id = ?",
                (lock_cost, ts, user_id),
            )

        used_types = {str(cur_subs[i]["type"]) for i in locked_set}
        new_subs: list[dict[str, Any]] = []
        for idx in range(len(cur_subs)):
            if idx in locked_set:
                new_subs.append(cur_subs[idx])
            else:
                sub = _roll_one_substat(rarity, used_types, rand)
                used_types.add(sub["type"])
                new_subs.append(sub)

        await db.execute(
            "UPDATE player_equipment SET substats_json = ? WHERE equip_uid = ?",
            (json.dumps(new_subs), equip_uid),
        )
        await db.execute("COMMIT")
        new_cur = await db.execute("SELECT * FROM player_equipment WHERE equip_uid = ?", (equip_uid,))
        return {
            "equipment": serialize_equipment_row(await new_cur.fetchone()),
            "gold_spent": gold_cost,
            "lock_stones_spent": lock_cost,
            "new_gold_balance": new_gold,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


def _roll_forge_rarity(pity_10: int, pity_40: int, rng: random.Random) -> tuple[str, int, int]:
    """Return (rarity, next_pity_10, next_pity_40)."""
    p10 = pity_10 + 1
    p40 = pity_40 + 1
    if p40 >= 40:
        rar = "GOLD" if rng.random() < 0.25 else "ORANGE"
        return rar, 0, 0
    if p10 >= 10:
        roll = rng.random()
        if roll < 0.05:
            return "GOLD", 0, 0
        if roll < 0.25:
            return "ORANGE", 0, p40
        return "PURPLE", 0, p40

    roll = rng.random()
    if roll < 0.015:
        return "GOLD", 0, 0
    if roll < 0.065:
        return "ORANGE", 0, p40
    if roll < 0.22:
        return "PURPLE", 0, p40
    if roll < 0.58:
        return "BLUE", p10, p40
    return "GREEN", p10, p40


async def forge_equipment(
    db: aiosqlite.Connection,
    user_id: int,
    count: int = 1,
    *,
    use_free: bool = False,
    rng: random.Random | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """Roll 1x (50 Gems or 1 free/day) or 10x (450 Gems) in the Equipment Forge."""
    if use_free:
        count = 1
    if count not in (1, 10):
        raise ValueError("Lò Đúc chỉ hỗ trợ quay 1 lượt hoặc 10 lượt!")

    ts = int(now if now is not None else time.time())
    day_key = _vn_day_key(ts)
    rand = rng or random.Random()

    await db.execute("BEGIN IMMEDIATE")
    try:
        mats = await _get_materials_row(db, user_id)
        p10 = int(mats["pity_10"])
        p40 = int(mats["pity_40"])

        gems_spent = 0
        if use_free:
            if str(mats["free_forge_day"]) == day_key:
                raise ValueError("Bạn đã dùng lượt Đúc Miễn Phí hôm nay rồi! Quay lại vào ngày mai hoặc đúc bằng Gems.")
            await db.execute(
                """
                INSERT INTO player_equipment_materials (user_id, free_forge_day, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET free_forge_day = excluded.free_forge_day, updated_at = excluded.updated_at
                """,
                (user_id, day_key, ts),
            )
            pcur = await db.execute("SELECT gems FROM players WHERE user_id = ?", (user_id,))
            new_gems = int((await pcur.fetchone())["gems"])
        else:
            gems_spent = FORGE_GEM_COST_1 if count == 1 else FORGE_GEM_COST_10
            new_gems = await mutate_currency_in_tx(
                db, user_id, "gems", -gems_spent, reason=f"equip_forge:{count}x", ts=ts
            )

        rolled_items: list[dict[str, Any]] = []
        bonus_stones = 0
        for _ in range(count):
            rar, p10, p40 = _roll_forge_rarity(p10, p40, rand)
            slot = rand.choice(EQUIP_SLOT_ORDER)
            item = await grant_equipment_in_tx(db, user_id, slot, rar, rng=rand, now=ts)
            rolled_items.append(item)
            bonus_stones += rand.randint(2, 4)

        await db.execute(
            """
            INSERT INTO player_equipment_materials (user_id, enhance_stones, pity_10, pity_40, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                enhance_stones = enhance_stones + excluded.enhance_stones,
                pity_10 = excluded.pity_10,
                pity_40 = excluded.pity_40,
                updated_at = excluded.updated_at
            """,
            (user_id, bonus_stones, p10, p40, ts),
        )
        await db.execute("COMMIT")
        return {
            "count": count,
            "used_free": use_free,
            "gems_spent": gems_spent,
            "new_gems_balance": new_gems,
            "bonus_enhance_stones": bonus_stones,
            "pity_10": p10,
            "pity_40": p40,
            "items": rolled_items,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def buy_equipment_material(
    db: aiosqlite.Connection,
    user_id: int,
    mat_id: str,
    qty: int = 1,
    now: int | None = None,
) -> dict[str, Any]:
    if mat_id not in EQUIP_MATERIAL_SHOP:
        raise ValueError("Vật phẩm phụ trợ không tồn tại.")
    q = max(1, min(20, int(qty)))
    spec = EQUIP_MATERIAL_SHOP[mat_id]
    cost = int(spec["cost_gems"]) * q
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        new_gems = await mutate_currency_in_tx(
            db, user_id, "gems", -cost, reason=f"equip_mat:{mat_id}x{q}", ts=ts
        )
        kwargs = {spec["col"]: q, "now": ts}
        await grant_equipment_materials_in_tx(db, user_id, **kwargs)
        await db.execute("COMMIT")
        return {
            "mat_id": mat_id,
            "name_vi": spec["name_vi"],
            "qty": q,
            "gems_spent": cost,
            "new_gems_balance": new_gems,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def dismantle_equipment(
    db: aiosqlite.Connection,
    user_id: int,
    equip_uid: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Dismantle an unequipped, unlisted equipment item into Enhance Stones (+ partial stone refund if enhanced)."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        ecur = await db.execute(
            "SELECT * FROM player_equipment WHERE equip_uid = ? AND user_id = ?",
            (equip_uid, user_id),
        )
        erow = await ecur.fetchone()
        if erow is None:
            raise ValueError("Không tìm thấy món trang bị này.")
        if erow["equipped_dragon_uid"]:
            raise ValueError("Hãy tháo trang bị khỏi rồng trước khi phân giải!")
        lcur = await db.execute(
            "SELECT 1 FROM market_listings WHERE equipment_uid = ? AND status = 'OPEN' LIMIT 1",
            (equip_uid,),
        )
        if await lcur.fetchone() is not None:
            raise ValueError("Trang bị đang treo bán trên Chợ, không thể phân giải!")

        rarity = str(erow["rarity"])
        enh = int(erow["enhance_level"] or 0)
        stones = int(EQUIP_RARITIES[rarity]["dismantle_stones"]) + enh * 2
        await db.execute("DELETE FROM player_equipment WHERE equip_uid = ?", (equip_uid,))
        await grant_equipment_materials_in_tx(db, user_id, enhance_stones=stones, now=ts)
        await db.execute("COMMIT")
        return {"equip_uid": equip_uid, "stones_gained": stones}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
