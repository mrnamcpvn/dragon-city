from __future__ import annotations

import datetime as _dt
import random
import time
from typing import Any

import aiosqlite

from bot.engine.catalog import (
    ElementCode,
    GameCatalog,
    LEVEL_LIMIT_BREAK_STAGES,
    LIMIT_BREAK_ELIGIBLE_RARITIES,
    MAX_BASE_LEVEL,
    MAX_LEVEL,
    get_effective_level_cap,
    get_limit_break_stages_for_rarity,
    get_rarity_base_level_cap,
    get_rarity_max_level_cap,
)
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.empower_engine import grant_orbs_in_tx
from bot.engine.joker_engine import grant_joker_orbs_in_tx
from bot.engine.perk_rank_engine import PERK_ORDER, PERK_SPECS, grant_perk_in_tx

# ==================== 1. DRAGON BLOODLINE TEMPERING (LÒ RÈN HUYẾT MẠCH) ====================

TEMPERING_SPECS: dict[str, dict[str, Any]] = {
    "hp": {
        "key": "hp",
        "col": "hp_lv",
        "name_vi": "Huyết Mạch Sinh Mệnh",
        "short_vi": "Sinh Mệnh (HP)",
        "max_level": 30,
        "per_level_value": 1.5,
        "unit": "% HP",
        "base_gold": 4_000,
        "exp": 1.92,
        "color": "#34d399",
        "desc_vi": "Tăng +1.5% HP tối đa mỗi cấp (tối đa +45% HP).",
    },
    "atk": {
        "key": "atk",
        "col": "atk_lv",
        "name_vi": "Huyết Mạch Cuồng Nộ",
        "short_vi": "Cuồng Nộ (ATK)",
        "max_level": 30,
        "per_level_value": 1.5,
        "unit": "% ATK",
        "base_gold": 4_000,
        "exp": 1.92,
        "color": "#f87171",
        "desc_vi": "Tăng +1.5% ATK chiến đấu mỗi cấp (tối đa +45% ATK).",
    },
    "spd": {
        "key": "spd",
        "col": "spd_lv",
        "name_vi": "Huyết Mạch Tốc Chiến",
        "short_vi": "Tốc Chiến (SPD)",
        "max_level": 20,
        "per_level_value": 2,
        "unit": " SPD",
        "base_gold": 8_000,
        "exp": 2.02,
        "color": "#38bdf8",
        "desc_vi": "Tăng +2 Tốc Độ mỗi cấp (tối đa +40 SPD) để giành quyền đánh trước!",
    },
    "crit": {
        "key": "crit",
        "col": "crit_lv",
        "name_vi": "Huyết Mạch Chí Mạng",
        "short_vi": "Chí Mạng (CRIT)",
        "max_level": 20,
        "per_level_value": 1.0,
        "unit": "% CRIT",
        "base_gold": 8_000,
        "exp": 2.02,
        "color": "#fbbf24",
        "desc_vi": "Tăng +1% tỉ lệ Chí Mạng x1.5 sát thương mỗi cấp (tối đa 20%).",
    },
}

TEMPERING_ORDER: tuple[str, ...] = ("hp", "atk", "spd", "crit")


def calc_tempering_step_cost(stat_key: str, current_level: int) -> int:
    """Gold cost to upgrade one level (from current_level -> current_level + 1)."""
    spec = TEMPERING_SPECS[stat_key]
    if current_level >= int(spec["max_level"]):
        return 0
    nxt = max(1, int(current_level) + 1)
    raw = float(spec["base_gold"]) * (nxt ** float(spec["exp"]))
    return max(1_000, int(round(raw / 500.0) * 500))


def calc_tempering_batch_cost(stat_key: str, current_level: int, steps: int) -> tuple[int, int]:
    """Return (actual_steps, total_gold_cost) capped cleanly at stat max_level."""
    spec = TEMPERING_SPECS[stat_key]
    max_lv = int(spec["max_level"])
    actual = max(0, min(int(steps), max_lv - int(current_level)))
    total = sum(calc_tempering_step_cost(stat_key, current_level + i) for i in range(actual))
    return actual, total


async def get_dragon_tempering(db: aiosqlite.Connection, dragon_uid: str) -> dict[str, int]:
    cur = await db.execute(
        "SELECT hp_lv, atk_lv, spd_lv, crit_lv FROM dragon_tempering WHERE dragon_uid = ?",
        (dragon_uid,),
    )
    row = await cur.fetchone()
    if row is None:
        return {"hp_lv": 0, "atk_lv": 0, "spd_lv": 0, "crit_lv": 0}
    return {
        "hp_lv": int(row["hp_lv"]),
        "atk_lv": int(row["atk_lv"]),
        "spd_lv": int(row["spd_lv"]),
        "crit_lv": int(row["crit_lv"]),
    }


async def upgrade_dragon_tempering(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    dragon_uid: str,
    stat_key: str,
    steps: int = 1,
    now: int | None = None,
) -> dict[str, Any]:
    """Upgrade a dragon's Bloodline Tempering stat (hp/atk/spd/crit) by +1..+5 levels using Gold."""
    key = stat_key.strip().lower()
    if key not in TEMPERING_SPECS:
        raise ValueError(f"Chỉ số Huyết Mạch không hợp lệ: {stat_key}")
    if steps < 1 or steps > 10:
        raise ValueError("Số bậc rèn mỗi lượt phải từ 1 đến 10.")

    spec = TEMPERING_SPECS[key]
    col = str(spec["col"])
    max_lv = int(spec["max_level"])
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        dcur = await db.execute(
            "SELECT species_id, nickname FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, user_id),
        )
        drow = await dcur.fetchone()
        if drow is None:
            raise ValueError("Không tìm thấy con rồng này thuộc sở hữu của bạn.")

        tcur = await db.execute(
            "SELECT hp_lv, atk_lv, spd_lv, crit_lv FROM dragon_tempering WHERE dragon_uid = ?",
            (dragon_uid,),
        )
        trow = await tcur.fetchone()
        state = (
            {
                "hp_lv": int(trow["hp_lv"]),
                "atk_lv": int(trow["atk_lv"]),
                "spd_lv": int(trow["spd_lv"]),
                "crit_lv": int(trow["crit_lv"]),
            }
            if trow is not None
            else {"hp_lv": 0, "atk_lv": 0, "spd_lv": 0, "crit_lv": 0}
        )
        old_lv = state[col]
        if old_lv >= max_lv:
            raise ValueError(f"{spec['name_vi']} đã đạt cấp tối đa Lv.{max_lv}!")

        actual_steps, total_gold = calc_tempering_batch_cost(key, old_lv, steps)
        new_lv = old_lv + actual_steps
        new_gold = await mutate_currency_in_tx(
            db,
            user_id,
            "gold",
            -total_gold,
            reason=f"temper:{dragon_uid}:{key}:{old_lv}->{new_lv}",
            ts=ts,
        )
        state[col] = new_lv
        await db.execute(
            """
            INSERT INTO dragon_tempering (dragon_uid, hp_lv, atk_lv, spd_lv, crit_lv, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(dragon_uid) DO UPDATE SET
                hp_lv = excluded.hp_lv,
                atk_lv = excluded.atk_lv,
                spd_lv = excluded.spd_lv,
                crit_lv = excluded.crit_lv,
                updated_at = excluded.updated_at
            """,
            (dragon_uid, state["hp_lv"], state["atk_lv"], state["spd_lv"], state["crit_lv"], ts),
        )
        await db.execute("COMMIT")

        sp = catalog.dragons[str(drow["species_id"])]
        return {
            "dragon_uid": dragon_uid,
            "dragon_name": drow["nickname"] or sp.name_vi,
            "stat_key": key,
            "stat_name": spec["name_vi"],
            "old_level": old_lv,
            "new_level": new_lv,
            "max_level": max_lv,
            "steps_added": actual_steps,
            "cost_gold": total_gold,
            "new_gold_balance": new_gold,
            "tempering": state,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


# ==================== 2. 12 ELEMENTAL SHRINES (ĐIỆN THỜ NGUYÊN TỐ) ====================

MAX_SHRINE_LEVEL = 25
SHRINE_STAT_PCT_PER_LV = 0.01  # +1.0% HP & ATK per level on primary element
SHRINE_SECONDARY_WEIGHT = 0.35  # 35% contribution for secondary elements
SHRINE_GOLD_MILESTONE_STEP = 5  # +2% habitat gold/min every 5 levels
SHRINE_GOLD_PCT_PER_MILESTONE = 0.02


def calc_shrine_step_cost(current_level: int) -> int:
    if current_level >= MAX_SHRINE_LEVEL:
        return 0
    nxt = max(1, int(current_level) + 1)
    raw = 12_000.0 * (nxt ** 1.95)
    return max(5_000, int(round(raw / 1000.0) * 1000))


async def get_player_shrines(db: aiosqlite.Connection, user_id: int) -> dict[str, int]:
    cur = await db.execute(
        "SELECT element, level FROM player_element_shrines WHERE user_id = ?",
        (user_id,),
    )
    return {str(r["element"]): int(r["level"]) for r in await cur.fetchall()}


async def get_players_shrines_map(
    db: aiosqlite.Connection,
    user_ids: list[int],
) -> dict[int, dict[str, int]]:
    """Batch-load Elemental Shrine levels for multiple players (zero N+1 queries for leaderboards)."""
    clean = list(dict.fromkeys(int(u) for u in user_ids))
    out: dict[int, dict[str, int]] = {u: {} for u in clean}
    if not clean:
        return out
    for start in range(0, len(clean), 400):
        chunk = clean[start : start + 400]
        ph = ",".join("?" for _ in chunk)
        cur = await db.execute(
            f"SELECT user_id, element, level FROM player_element_shrines WHERE user_id IN ({ph})",
            chunk,
        )
        for r in await cur.fetchall():
            out[int(r["user_id"])][str(r["element"])] = int(r["level"])
    return out


def calc_dragon_shrine_bonus(elements: list[ElementCode] | list[str], shrines: dict[str, int] | None) -> float:
    """
    Compute total HP/ATK bonus multiplier from player's Elemental Shrines for a dragon:
    - Primary element contributes 100% (Lv * 1.0%)
    - Each secondary element contributes 35% (Lv * 0.35%)
    """
    if not shrines or not elements:
        return 0.0
    total = 0.0
    for idx, el in enumerate(elements):
        lv = max(0, min(MAX_SHRINE_LEVEL, int(shrines.get(str(el), 0))))
        weight = 1.0 if idx == 0 else SHRINE_SECONDARY_WEIGHT
        total += lv * SHRINE_STAT_PCT_PER_LV * weight
    return round(total, 4)


def calc_shrine_gold_bonus_pct(primary_element: str, shrines: dict[str, int] | None) -> float:
    """Every 5 shrine levels on a dragon's primary element grants +2% Gold/min (max +10% at Lv.25)."""
    if not shrines:
        return 0.0
    lv = max(0, min(MAX_SHRINE_LEVEL, int(shrines.get(str(primary_element), 0))))
    return round((lv // SHRINE_GOLD_MILESTONE_STEP) * SHRINE_GOLD_PCT_PER_MILESTONE, 4)


async def upgrade_element_shrine(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    element: str,
    now: int | None = None,
) -> dict[str, Any]:
    el_code = element.strip().upper()
    if el_code not in catalog.elements:
        raise ValueError(f"Nguyên tố không hợp lệ: {element}")
    el_spec = catalog.elements[el_code]  # type: ignore[index]
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT level FROM player_element_shrines WHERE user_id = ? AND element = ?",
            (user_id, el_code),
        )
        row = await cur.fetchone()
        old_lv = int(row["level"]) if row is not None else 0
        if old_lv >= MAX_SHRINE_LEVEL:
            raise ValueError(f"Điện Thờ {el_spec.name_vi} đã đạt cấp tối đa Lv.{MAX_SHRINE_LEVEL}!")

        cost_gold = calc_shrine_step_cost(old_lv)
        new_lv = old_lv + 1
        new_gold = await mutate_currency_in_tx(
            db,
            user_id,
            "gold",
            -cost_gold,
            reason=f"shrine:{el_code}:{old_lv}->{new_lv}",
            ts=ts,
        )
        await db.execute(
            """
            INSERT INTO player_element_shrines (user_id, element, level, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, element) DO UPDATE SET level = excluded.level, updated_at = excluded.updated_at
            """,
            (user_id, el_code, new_lv, ts),
        )
        await db.execute("COMMIT")
        milestone_unlocked = (new_lv % SHRINE_GOLD_MILESTONE_STEP) == 0
        return {
            "element": el_code,
            "element_name": el_spec.name_vi,
            "element_emoji": el_spec.emoji,
            "element_color": el_spec.color,
            "old_level": old_lv,
            "new_level": new_lv,
            "max_level": MAX_SHRINE_LEVEL,
            "cost_gold": cost_gold,
            "new_gold_balance": new_gold,
            "stat_bonus_pct": int(round(new_lv * SHRINE_STAT_PCT_PER_LV * 100)),
            "gold_bonus_pct": int(round((new_lv // SHRINE_GOLD_MILESTONE_STEP) * SHRINE_GOLD_PCT_PER_MILESTONE * 100)),
            "milestone_unlocked": milestone_unlocked,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


# ==================== 3. IMPERIAL GOLD VAULT (THƯƠNG NHÂN HOÀNG KIM HÀNG NGÀY) ====================

def vn_day_key(now: int | None = None) -> str:
    ts = int(now if now is not None else time.time())
    vn_tz = _dt.timezone(_dt.timedelta(hours=7))
    return _dt.datetime.fromtimestamp(ts, tz=vn_tz).strftime("%Y-%m-%d")


GOLD_VAULT_ITEMS: dict[str, dict[str, Any]] = {
    "orb_mystery_box": {
        "item_id": "orb_mystery_box",
        "name_vi": "Rương Mảnh Rồng Hoàng Kim",
        "category": "orbs",
        "base_gold": 80_000,
        "price_scale": 1.50,
        "daily_limit": 5,
        "desc_vi": "Mở ngay 15 Mảnh Rồng ngẫu nhiên (ưu tiên bậc Tinh Anh / Huyền Thoại) để Triệu Hồi hoặc Nâng Sao!",
        "accent": "#fbbf24",
    },
    "joker_gold_pouch": {
        "item_id": "joker_gold_pouch",
        "name_vi": "Túi Mảnh Vạn Năng Đế Chế",
        "category": "joker",
        "base_gold": 180_000,
        "price_scale": 1.60,
        "daily_limit": 3,
        "desc_vi": "Nhận 10 Mảnh Vạn Năng ngẫu nhiên (VR / E / L) dùng bù khi Nâng Sao mọi loài rồng!",
        "accent": "#c084fc",
    },
    "perk_gold_forge": {
        "item_id": "perk_gold_forge",
        "name_vi": "Lò Đúc Ngọc Rồng Hoàng Kim",
        "category": "perk",
        "base_gold": 450_000,
        "price_scale": 1.80,
        "daily_limit": 2,
        "desc_vi": "Rèn trực tiếp 1 viên Ngọc Rồng ngẫu nhiên (Phượng Hoàng / Công Phá / Sinh Mệnh / Lai Tạo) bằng Vàng!",
        "accent": "#f472b6",
    },
    "food_caravan": {
        "item_id": "food_caravan",
        "name_vi": "Đoàn Xe Lương Thảo Hoàng Gia",
        "category": "food",
        "base_gold": 150_000,
        "price_scale": 1.50,
        "daily_limit": 5,
        "desc_vi": "Đổi Vàng lấy ngay +35,000 Trái Cây tức thì không cần chờ nông trại thu hoạch!",
        "accent": "#34d399",
    },
    "blessing_war": {
        "item_id": "blessing_war",
        "name_vi": "Chúc Phúc Chiến Thần (24h)",
        "category": "buff",
        "base_gold": 250_000,
        "price_scale": 1.00,
        "daily_limit": 1,
        "desc_vi": "Cộng +10% sát thương thực chiến trong Đấu Trường, Phó Bản, Tháp Vô Tận & Boss Thế Giới suốt 24 giờ!",
        "accent": "#fb7185",
    },
    "blessing_prosperity": {
        "item_id": "blessing_prosperity",
        "name_vi": "Chúc Phúc Phú Quý (24h)",
        "category": "buff",
        "base_gold": 200_000,
        "price_scale": 1.00,
        "daily_limit": 1,
        "desc_vi": "Tăng +15% sản lượng Trái Cây thu hoạch Trang Trại & +10% Vàng thưởng chiến đấu suốt 24 giờ!",
        "accent": "#38bdf8",
    },
}

GOLD_VAULT_ORDER: tuple[str, ...] = (
    "orb_mystery_box",
    "joker_gold_pouch",
    "perk_gold_forge",
    "food_caravan",
    "blessing_war",
    "blessing_prosperity",
)


def calc_vault_item_price(item_id: str, bought_today: int) -> int:
    spec = GOLD_VAULT_ITEMS[item_id]
    raw = float(spec["base_gold"]) * (float(spec["price_scale"]) ** max(0, int(bought_today)))
    return max(1_000, int(round(raw / 1000.0) * 1000))


PROSPERITY_FARM_BONUS = 0.15
PROSPERITY_COMBAT_GOLD_BONUS = 0.10


async def get_active_gold_buffs(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, dict[str, Any]]:
    ts = int(now if now is not None else time.time())
    cur = await db.execute(
        "SELECT buff_id, expires_at FROM player_gold_buffs WHERE user_id = ? AND expires_at > ?",
        (user_id, ts),
    )
    out: dict[str, dict[str, Any]] = {}
    for r in await cur.fetchall():
        bid = str(r["buff_id"])
        exp = int(r["expires_at"])
        out[bid] = {"buff_id": bid, "expires_at": exp, "remaining_sec": max(0, exp - ts)}
    return out


async def get_prosperity_combat_gold_mult(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> float:
    """Return 1.10 when Chúc Phúc Phú Quý (24h) is active (+10% combat Gold rewards), else 1.0."""
    buffs = await get_active_gold_buffs(db, user_id, now=now)
    return 1.0 + PROSPERITY_COMBAT_GOLD_BONUS if "blessing_prosperity" in buffs else 1.0


async def get_gold_vault_state(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    dkey = vn_day_key(ts)
    cur = await db.execute(
        "SELECT item_id, bought_count FROM player_gold_vault_daily WHERE user_id = ? AND day_key = ?",
        (user_id, dkey),
    )
    counts = {str(r["item_id"]): int(r["bought_count"]) for r in await cur.fetchall()}
    buffs = await get_active_gold_buffs(db, user_id, now=ts)

    items_out: list[dict[str, Any]] = []
    for iid in GOLD_VAULT_ORDER:
        spec = GOLD_VAULT_ITEMS[iid]
        bought = counts.get(iid, 0)
        limit = int(spec["daily_limit"])
        cur_price = calc_vault_item_price(iid, bought)
        active_buff = buffs.get(iid)
        items_out.append(
            {
                "item_id": iid,
                "name_vi": spec["name_vi"],
                "category": spec["category"],
                "desc_vi": spec["desc_vi"],
                "accent": spec["accent"],
                "bought_today": bought,
                "daily_limit": limit,
                "remaining_today": max(0, limit - bought),
                "current_price_gold": cur_price,
                "active_buff_remaining_sec": int(active_buff["remaining_sec"]) if active_buff else 0,
            }
        )
    return {"day_key": dkey, "items": items_out, "active_buffs": buffs}


async def buy_gold_vault_item(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    item_id: str,
    now: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Atomically purchase a daily Imperial Gold Vault item using Gold."""
    iid = item_id.strip().lower()
    if iid not in GOLD_VAULT_ITEMS:
        raise ValueError(f"Vật phẩm Kho Báu Vàng không tồn tại: {item_id}")
    spec = GOLD_VAULT_ITEMS[iid]
    ts = int(now if now is not None else time.time())
    dkey = vn_day_key(ts)
    rand = rng or random.Random()

    await db.execute("BEGIN IMMEDIATE")
    try:
        ccur = await db.execute(
            "SELECT bought_count FROM player_gold_vault_daily WHERE user_id = ? AND day_key = ? AND item_id = ?",
            (user_id, dkey, iid),
        )
        crow = await ccur.fetchone()
        bought = int(crow["bought_count"]) if crow is not None else 0
        limit = int(spec["daily_limit"])
        if bought >= limit:
            raise ValueError(f"Bạn đã mua tối đa {limit}/{limit} lượt **{spec['name_vi']}** hôm nay! Hãy quay lại ngày mai.")

        price = calc_vault_item_price(iid, bought)
        new_gold = await mutate_currency_in_tx(
            db,
            user_id,
            "gold",
            -price,
            reason=f"gold_vault:{iid}:{dkey}:{bought + 1}",
            ts=ts,
        )

        reward_summary = ""
        extra: dict[str, Any] = {}

        if iid == "orb_mystery_box":
            pool = [d for d in catalog.dragons.values() if d.rarity in ("R", "VR", "E", "L")]
            weights = [{"R": 10, "VR": 22, "E": 40, "L": 28}[d.rarity] for d in pool]
            chosen = rand.choices(pool, weights=weights, k=1)[0]
            amt = 15
            total_orbs = await grant_orbs_in_tx(db, user_id, chosen.id, amt)
            reward_summary = f"+{amt} Mảnh #{chosen.id} {chosen.name_vi} ({chosen.rarity})"
            extra = {"species_id": chosen.id, "species_name": chosen.name_vi, "rarity": chosen.rarity, "amount": amt, "total_orbs": total_orbs}

        elif iid == "joker_gold_pouch":
            rar = rand.choices(["VR", "E", "L"], weights=[30, 45, 25], k=1)[0]
            amt = 10
            total_j = await grant_joker_orbs_in_tx(db, user_id, rar, amt)
            reward_summary = f"+{amt} Mảnh Vạn Năng bậc {rar}"
            extra = {"rarity": rar, "amount": amt, "total_joker": total_j}

        elif iid == "perk_gold_forge":
            ptype = rand.choice(PERK_ORDER)
            pspec = PERK_SPECS[ptype]
            total_p = await grant_perk_in_tx(db, user_id, ptype, 1)
            reward_summary = f"+1 {pspec.emoji} {pspec.name_vi}"
            extra = {"perk_type": ptype, "perk_name": pspec.name_vi, "total_perk": total_p}

        elif iid == "food_caravan":
            food_gain = 35_000
            new_food = await mutate_currency_in_tx(
                db, user_id, "food", food_gain, reason=f"gold_vault_food:{dkey}:{bought + 1}", ts=ts
            )
            reward_summary = f"+{food_gain:,} Trái Cây tức thì"
            extra = {"food_gained": food_gain, "new_food_balance": new_food}

        elif iid in ("blessing_war", "blessing_prosperity"):
            bcur = await db.execute(
                "SELECT expires_at FROM player_gold_buffs WHERE user_id = ? AND buff_id = ?",
                (user_id, iid),
            )
            brow = await bcur.fetchone()
            base_exp = max(ts, int(brow["expires_at"])) if brow is not None else ts
            new_exp = base_exp + 86_400
            await db.execute(
                """
                INSERT INTO player_gold_buffs (user_id, buff_id, expires_at, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, buff_id) DO UPDATE SET expires_at = excluded.expires_at, updated_at = excluded.updated_at
                """,
                (user_id, iid, new_exp, ts),
            )
            reward_summary = f"Kích hoạt {spec['name_vi']} (+24 giờ)!"
            extra = {"buff_id": iid, "expires_at": new_exp}

        await db.execute(
            """
            INSERT INTO player_gold_vault_daily (user_id, day_key, item_id, bought_count, updated_at)
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT(user_id, day_key, item_id) DO UPDATE SET
                bought_count = bought_count + 1,
                updated_at = excluded.updated_at
            """,
            (user_id, dkey, iid, ts),
        )
        await db.execute("COMMIT")
        return {
            "item_id": iid,
            "item_name": spec["name_vi"],
            "cost_gold": price,
            "new_gold_balance": new_gold,
            "bought_today": bought + 1,
            "daily_limit": limit,
            "reward_summary": reward_summary,
            **extra,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


# ==================== 4. DRAGON LEVEL LIMIT BREAK (ĐỘT PHÁ CỰC HẠN LV.40 -> LV.50) ====================

def get_level_break_status(
    level: int,
    level_cap: int,
    stars: int,
    rarity: str = "L",
) -> dict[str, Any]:
    r = str(rarity or "L")
    cap = get_effective_level_cap(r, level_cap)
    max_possible = get_rarity_max_level_cap(r)
    if r not in LIMIT_BREAK_ELIGIBLE_RARITIES:
        return {
            "level_cap": cap,
            "max_possible_level": max_possible,
            "eligible_rarity": False,
            "is_max_cap": True,
            "next_stage": None,
            "can_break": False,
            "block_reason": f"Đột Phá Cực Hạn chỉ áp dụng cho rồng bậc L trở lên (rồng bậc {r} tối đa Lv.{cap})",
        }

    stages = get_limit_break_stages_for_rarity(r)
    nxt = next((st for st in stages if int(st["from_cap"]) == cap), None)
    if nxt is None:
        return {
            "level_cap": cap,
            "max_possible_level": max_possible,
            "eligible_rarity": True,
            "is_max_cap": True,
            "next_stage": None,
            "can_break": False,
            "block_reason": f"Đã đạt trần tối đa Lv.{max_possible}",
        }

    reasons: list[str] = []
    if int(level) < int(nxt["min_level"]):
        reasons.append(f"Cần đạt Lv.{nxt['min_level']}")
    if int(stars) < int(nxt["min_stars"]):
        reasons.append(f"Cần đạt ≥ {nxt['min_stars']}★")

    return {
        "level_cap": cap,
        "max_possible_level": max_possible,
        "eligible_rarity": True,
        "is_max_cap": False,
        "next_stage": dict(nxt),
        "can_break": len(reasons) == 0,
        "block_reason": " • ".join(reasons),
    }


async def limit_break_dragon(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    dragon_uid: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Unlock a Legendary/Mythic/Heroic dragon's level ceiling (+5/+10) using Gold + Food + Stars."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT * FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, user_id),
        )
        row = await cur.fetchone()
        if row is None:
            raise ValueError("Không tìm thấy con rồng này thuộc sở hữu của bạn.")

        sp = catalog.dragons[str(row["species_id"])]
        if sp.rarity not in LIMIT_BREAK_ELIGIBLE_RARITIES:
            base_cap = get_rarity_base_level_cap(sp.rarity)
            raise ValueError(
                f"Mở trần cấp độ (Đột Phá Cực Hạn) chỉ áp dụng cho rồng bậc L trở lên! Rồng bậc {sp.rarity} tối đa Lv.{base_cap}."
            )

        lv = int(row["level"])
        st = int(row["stars"])
        old_cap = get_effective_level_cap(sp.rarity, row["level_cap"])
        info = get_level_break_status(lv, old_cap, st, rarity=sp.rarity)
        if info["is_max_cap"] or info["next_stage"] is None:
            raise ValueError(f"Rồng này đã mở khóa trần tối đa Lv.{info['max_possible_level']} rồi!")
        if not info["can_break"]:
            raise ValueError(f"Chưa đủ điều kiện Đột Phá Cực Hạn: {info['block_reason']}!")

        stage = info["next_stage"]
        cost_gold = int(stage["cost_gold"])
        cost_food = int(stage["cost_food"])
        new_cap = int(stage["to_cap"])

        new_gold = await mutate_currency_in_tx(
            db, user_id, "gold", -cost_gold, reason=f"limit_break:{dragon_uid}:cap{new_cap}", ts=ts
        )
        new_food = await mutate_currency_in_tx(
            db, user_id, "food", -cost_food, reason=f"limit_break:{dragon_uid}:cap{new_cap}", ts=ts
        )
        await db.execute(
            "UPDATE player_dragons SET level_cap = ? WHERE dragon_uid = ?",
            (new_cap, dragon_uid),
        )
        await db.execute("COMMIT")

        sp = catalog.dragons[str(row["species_id"])]
        return {
            "dragon_uid": dragon_uid,
            "dragon_name": row["nickname"] or sp.name_vi,
            "species_id": sp.id,
            "old_level_cap": old_cap,
            "new_level_cap": new_cap,
            "cost_gold": cost_gold,
            "cost_food": cost_food,
            "new_gold_balance": new_gold,
            "new_food_balance": new_food,
            "title_vi": stage["title_vi"],
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
