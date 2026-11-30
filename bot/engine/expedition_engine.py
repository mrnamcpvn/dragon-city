from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Any

import aiosqlite

from bot.engine.catalog import ElementCode, GameCatalog, RARITY_META
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.empower_engine import grant_orbs_in_tx
from bot.engine.market_engine import is_dragon_listed, is_dragon_on_expedition
from bot.engine.skill_engine import is_dragon_training
from bot.engine.vip_engine import apply_vip_reward, apply_vip_time, get_player_vip_level, get_vip_spec

MAX_ACTIVE_EXPEDITIONS = 2


@dataclass(frozen=True)
class ExpeditionZone:
    zone_id: str
    name_vi: str
    emoji: str
    description_vi: str
    favored_elements: tuple[ElementCode, ...]
    base_gold: int
    base_food: int
    orb_pool: tuple[str, ...]
    special_item: str  # 'golden_nets' or 'breed_stones'


EXPEDITION_ZONES: dict[str, ExpeditionZone] = {
    "ember_ruins": ExpeditionZone(
        zone_id="ember_ruins",
        name_vi="Tàn Tích Hỏa Ngục",
        emoji="🌋",
        description_vi="Săn Vàng lớn & Mảnh Rồng Lửa / Đất / Bóng Tối từ các cổ mộ rực lửa.",
        favored_elements=("FL", "TE", "DA"),
        base_gold=3_200,
        base_food=900,
        orb_pool=("009", "010", "019", "034", "039", "044"),
        special_item="golden_nets",
    ),
    "coral_abyss": ExpeditionZone(
        zone_id="coral_abyss",
        name_vi="Vực Sâu San Hô",
        emoji="🌊",
        description_vi="Khai thác kho Trái Cây dồi dào & Mảnh Rồng Nước / Băng / Thiên Nhiên.",
        favored_elements=("SE", "IC", "NA"),
        base_gold=1_800,
        base_food=2_400,
        orb_pool=("011", "012", "020", "022", "041", "043"),
        special_item="golden_nets",
    ),
    "storm_spire": ExpeditionZone(
        zone_id="storm_spire",
        name_vi="Đỉnh Tháp Bão Tố",
        emoji="⚡",
        description_vi="Săn Mảnh Rồng Sét / Ánh Sáng bậc Tinh Anh cùng Vàng & Trái Cây.",
        favored_elements=("EL", "LI", "FL"),
        base_gold=2_600,
        base_food=1_400,
        orb_pool=("017", "023", "027", "033", "040", "045"),
        special_item="none",
    ),
    "astral_rift": ExpeditionZone(
        zone_id="astral_rift",
        name_vi="Khe Nứt Tinh Không",
        emoji="🌌",
        description_vi="Viễn chinh không gian săn Mảnh Rồng Huyền Thoại (#049–#053) cùng Vàng & Trái Cây!",
        favored_elements=("CH", "TI", "LI", "DA"),
        base_gold=3_500,
        base_food=1_600,
        orb_pool=("046", "049", "050", "051", "052", "053"),
        special_item="none",
    ),
}

ZONE_ORDER: tuple[str, ...] = ("ember_ruins", "coral_abyss", "storm_spire", "astral_rift")

DURATION_META: dict[int, dict[str, Any]] = {
    4: {"label": "4 giờ (Nhanh)", "mult": 1.0, "orb_chance": 0.40, "orb_min": 4, "orb_max": 8, "special_chance": 0.00},
    8: {"label": "8 giờ (Tiêu Chuẩn)", "mult": 2.1, "orb_chance": 0.75, "orb_min": 6, "orb_max": 11, "special_chance": 0.00},
    12: {"label": "12 giờ (Viễn Chinh — 100% Mảnh)", "mult": 3.4, "orb_chance": 1.00, "orb_min": 8, "orb_max": 15, "special_chance": 0.00},
}


async def _get_busy_dragon_uids(db: aiosqlite.Connection, user_id: int) -> set[str]:
    busy: set[str] = set()
    cur1 = await db.execute(
        "SELECT dragon_uid FROM skill_training_slots WHERE user_id = ? AND claimed = 0", (user_id,)
    )
    busy.update(str(r[0]) for r in await cur1.fetchall())

    cur2 = await db.execute(
        "SELECT dragon_uid FROM market_listings WHERE seller_id = ? AND status = 'OPEN' AND dragon_uid IS NOT NULL",
        (user_id,),
    )
    busy.update(str(r[0]) for r in await cur2.fetchall())

    cur3 = await db.execute(
        "SELECT dragon1_uid, dragon2_uid, dragon3_uid FROM expedition_missions WHERE user_id = ? AND claimed = 0",
        (user_id,),
    )
    for r in await cur3.fetchall():
        for col in ("dragon1_uid", "dragon2_uid", "dragon3_uid"):
            if r[col]:
                busy.add(str(r[col]))
    return busy


async def pick_best_expedition_dragons(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    zone_id: str,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Auto-pick up to 3 idle dragons for an expedition: prefers Kho Rồng (habitat_id IS NULL) & favored elements."""
    if zone_id not in EXPEDITION_ZONES:
        raise ValueError(f"Vùng thám hiểm không tồn tại: {zone_id}")
    zone = EXPEDITION_ZONES[zone_id]
    fav = set(zone.favored_elements)
    busy = await _get_busy_dragon_uids(db, user_id)

    cur = await db.execute(
        "SELECT * FROM player_dragons WHERE user_id = ? AND status = 'IDLE'",
        (user_id,),
    )
    candidates: list[tuple[tuple[int, int, int, int], dict[str, Any]]] = []
    for row in await cur.fetchall():
        duid = str(row["dragon_uid"])
        if duid in busy:
            continue
        sp = catalog.dragons.get(str(row["species_id"]))
        if sp is None:
            continue
        in_storage = 1 if row["habitat_id"] is None else 0
        el_matches = len(set(sp.elements) & fav)
        r_order = int(RARITY_META[sp.rarity]["order"])
        lv = int(row["level"])
        d = dict(row)
        d["name_vi"] = sp.name_vi
        d["rarity"] = sp.rarity
        d["elements"] = sp.elements
        candidates.append(((in_storage, el_matches, lv, r_order), d))

    candidates.sort(key=lambda x: x[0], reverse=True)
    return [d for _, d in candidates[:limit]]


def _calc_bonus_pct(catalog: GameCatalog, zone: ExpeditionZone, dragons: list[dict[str, Any]]) -> int:
    fav = set(zone.favored_elements)
    matched = sum(1 for d in dragons if set(catalog.dragons[str(d["species_id"])].elements) & fav)
    avg_lv = sum(int(d["level"]) for d in dragons) / max(1, len(dragons))
    count_bonus = (len(dragons) - 1) * 10  # +0 / +10 / +20% for sending 1 / 2 / 3 dragons
    el_bonus = matched * 15               # up to +45%
    lv_bonus = min(35, int(avg_lv * 0.9)) # up to +35%
    return min(100, count_bonus + el_bonus + lv_bonus)


async def get_expedition_hub(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    cur = await db.execute(
        "SELECT * FROM expedition_missions WHERE user_id = ? AND claimed = 0 ORDER BY finish_at ASC",
        (user_id,),
    )
    missions_out: list[dict[str, Any]] = []
    for row in await cur.fetchall():
        m = dict(row)
        zone = EXPEDITION_ZONES.get(m["zone_id"]) or EXPEDITION_ZONES[ZONE_ORDER[0]]
        duids = [u for u in (m["dragon1_uid"], m["dragon2_uid"], m["dragon3_uid"]) if u]
        d_names: list[str] = []
        if duids:
            ph = ",".join("?" for _ in duids)
            dc = await db.execute(
                f"SELECT species_id, level FROM player_dragons WHERE dragon_uid IN ({ph})",
                tuple(duids),
            )
            for dr in await dc.fetchall():
                sp = catalog.dragons.get(str(dr["species_id"]))
                d_names.append(f"{sp.name_vi if sp else dr['species_id']} (Lv.{dr['level']})")
        rem = max(0, int(m["finish_at"]) - ts)
        missions_out.append(
            {
                "mission_id": int(m["mission_id"]),
                "zone_id": m["zone_id"],
                "zone_name": zone.name_vi,
                "zone_emoji": zone.emoji,
                "duration_h": int(m["duration_h"]),
                "bonus_pct": int(m["bonus_pct"]),
                "dragon_names": d_names,
                "remaining_sec": rem,
                "ready": rem == 0,
            }
        )

    busy = await _get_busy_dragon_uids(db, user_id)
    dcur = await db.execute(
        "SELECT dragon_uid, habitat_id FROM player_dragons WHERE user_id = ? AND status = 'IDLE'",
        (user_id,),
    )
    idle_total = 0
    idle_storage = 0
    for r in await dcur.fetchall():
        if str(r["dragon_uid"]) not in busy:
            idle_total += 1
            if r["habitat_id"] is None:
                idle_storage += 1

    vip_lv = await get_player_vip_level(db, user_id)
    max_missions = MAX_ACTIVE_EXPEDITIONS + get_vip_spec(vip_lv).extra_expedition_slots
    return {
        "missions": missions_out,
        "max_missions": max_missions,
        "ready_count": sum(1 for m in missions_out if m["ready"]),
        "idle_available": idle_total,
        "idle_storage": idle_storage,
    }


async def start_expedition(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    zone_id: str,
    duration_h: int,
    dragon_uids: list[str],
    now: int | None = None,
) -> dict[str, Any]:
    if zone_id not in EXPEDITION_ZONES:
        raise ValueError(f"Vùng thám hiểm không tồn tại: {zone_id}")
    if duration_h not in DURATION_META:
        raise ValueError("Thời gian thám hiểm hợp lệ: `4`, `8`, hoặc `12` giờ.")
    unique_uids = list(dict.fromkeys(u for u in dragon_uids if u))[:3]
    if not unique_uids:
        raise ValueError("Không có con rồng rảnh rỗi nào để cử đi Thám Hiểm!")

    zone = EXPEDITION_ZONES[zone_id]
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        vip_lv = await get_player_vip_level(db, user_id)
        max_missions = MAX_ACTIVE_EXPEDITIONS + get_vip_spec(vip_lv).extra_expedition_slots
        duration_sec = apply_vip_time(int(duration_h) * 3600, vip_lv)
        finish_at = ts + duration_sec

        cnt_cur = await db.execute(
            "SELECT COUNT(*) FROM expedition_missions WHERE user_id = ? AND claimed = 0",
            (user_id,),
        )
        if int((await cnt_cur.fetchone())[0]) >= max_missions:
            raise ValueError(
                f"Bạn đã có tối đa **{max_missions}/{max_missions} chuyến Thám Hiểm** đang chạy! Hãy thu hoạch chuyến xong trước."
            )

        ph = ",".join("?" for _ in unique_uids)
        d_cur = await db.execute(
            f"SELECT * FROM player_dragons WHERE user_id = ? AND dragon_uid IN ({ph})",
            (user_id, *unique_uids),
        )
        rows = [dict(r) for r in await d_cur.fetchall()]
        if len(rows) != len(unique_uids):
            raise ValueError("Một số rồng được chọn không thuộc sở hữu của bạn.")

        for r in rows:
            duid = str(r["dragon_uid"])
            sp_name = catalog.dragons[str(r["species_id"])].name_vi
            if r["status"] != "IDLE":
                raise ValueError(f"Rồng **{sp_name}** đang bận ({r['status']}), không thể đi thám hiểm.")
            if await is_dragon_training(db, duid):
                raise ValueError(f"Rồng **{sp_name}** đang rèn luyện kỹ năng!")
            if await is_dragon_listed(db, duid):
                raise ValueError(f"Rồng **{sp_name}** đang được đăng bán trên Chợ (`/trade`)!")
            if await is_dragon_on_expedition(db, duid):
                raise ValueError(f"Rồng **{sp_name}** đang trong một chuyến Thám Hiểm khác!")

        bonus_pct = _calc_bonus_pct(catalog, zone, rows)
        d1 = unique_uids[0]
        d2 = unique_uids[1] if len(unique_uids) > 1 else None
        d3 = unique_uids[2] if len(unique_uids) > 2 else None

        ins = await db.execute(
            """
            INSERT INTO expedition_missions
              (user_id, zone_id, duration_h, dragon1_uid, dragon2_uid, dragon3_uid, bonus_pct, started_at, finish_at, claimed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (user_id, zone_id, duration_h, d1, d2, d3, bonus_pct, ts, finish_at),
        )
        mission_id = ins.lastrowid
        await db.execute("COMMIT")
        return {
            "mission_id": mission_id,
            "zone_id": zone_id,
            "zone_name": zone.name_vi,
            "zone_emoji": zone.emoji,
            "duration_h": duration_h,
            "bonus_pct": bonus_pct,
            "dragon_names": [f"{catalog.dragons[str(r['species_id'])].name_vi} (Lv.{r['level']})" for r in rows],
            "finish_at": finish_at,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def claim_expedition(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    mission_id: int | None = None,
    now: int | None = None,
    rng: random.Random | None = None,
) -> list[dict[str, Any]]:
    """Claim one finished expedition (or all ready expeditions if mission_id is None). Grants ZERO Gems."""
    ts = int(now if now is not None else time.time())
    rand = rng or random.Random()

    await db.execute("BEGIN IMMEDIATE")
    try:
        if mission_id is not None:
            cur = await db.execute(
                "SELECT * FROM expedition_missions WHERE mission_id = ? AND user_id = ? AND claimed = 0",
                (mission_id, user_id),
            )
            rows = [dict(r) for r in await cur.fetchall()]
            if not rows:
                raise ValueError("Chuyến Thám Hiểm không tồn tại hoặc đã thu hoạch rồi.")
            if int(rows[0]["finish_at"]) > ts:
                rem_m = max(1, (int(rows[0]["finish_at"]) - ts + 59) // 60)
                raise ValueError(f"⏳ Chuyến Thám Hiểm chưa về! Còn khoảng **{rem_m} phút** nữa.")
        else:
            cur = await db.execute(
                "SELECT * FROM expedition_missions WHERE user_id = ? AND claimed = 0 AND finish_at <= ? ORDER BY finish_at ASC",
                (user_id, ts),
            )
            rows = [dict(r) for r in await cur.fetchall()]
            if not rows:
                raise ValueError("⏳ Hiện chưa có chuyến Thám Hiểm nào hoàn tất để thu hoạch!")

        results: list[dict[str, Any]] = []
        for m in rows:
            mid = int(m["mission_id"])
            upd = await db.execute(
                "UPDATE expedition_missions SET claimed = 1 WHERE mission_id = ? AND claimed = 0",
                (mid,),
            )
            if upd.rowcount != 1:
                continue

            zone = EXPEDITION_ZONES.get(m["zone_id"]) or EXPEDITION_ZONES[ZONE_ORDER[0]]
            meta = DURATION_META.get(int(m["duration_h"]), DURATION_META[4])
            mult = float(meta["mult"]) * (1.0 + int(m["bonus_pct"]) / 100.0)
            variance = rand.uniform(0.92, 1.12)
            vip_lv = await get_player_vip_level(db, user_id)
            gold_gain = apply_vip_reward(int(round(zone.base_gold * mult * variance)), vip_lv)
            food_gain = apply_vip_reward(int(round(zone.base_food * mult * variance)), vip_lv)

            ref = f"expedition:{mid}"
            await mutate_currency_in_tx(db, user_id, "gold", gold_gain, reason=ref, ref_id=f"{ref}:g", ts=ts)
            await mutate_currency_in_tx(db, user_id, "food", food_gain, reason=ref, ref_id=f"{ref}:f", ts=ts)

            orb_sid: str | None = None
            orb_name = ""
            orb_qty = 0
            orb_chance = min(1.0, float(meta["orb_chance"]) + int(m["bonus_pct"]) * 0.0025)
            valid_pool = [sid for sid in zone.orb_pool if sid in catalog.dragons]
            if valid_pool and rand.random() < orb_chance:
                orb_sid = rand.choice(valid_pool)
                orb_qty = rand.randint(int(meta["orb_min"]), int(meta["orb_max"]))
                await grant_orbs_in_tx(db, user_id, orb_sid, orb_qty)
                orb_name = catalog.dragons[orb_sid].name_vi

            golden_nets_gain = 0
            breed_stones_gain = 0
            special_chance = float(meta["special_chance"]) * (1.0 + int(m["bonus_pct"]) * 0.005)
            if special_chance > 0 and rand.random() < special_chance:
                if zone.special_item == "breed_stones":
                    breed_stones_gain = 1
                    await db.execute(
                        "UPDATE players SET breed_stones = breed_stones + 1, updated_at = ? WHERE user_id = ?",
                        (ts, user_id),
                    )
                else:
                    golden_nets_gain = 1
                    await db.execute(
                        "UPDATE players SET golden_nets = golden_nets + 1, updated_at = ? WHERE user_id = ?",
                        (ts, user_id),
                    )

            results.append(
                {
                    "mission_id": mid,
                    "zone_name": zone.name_vi,
                    "zone_emoji": zone.emoji,
                    "duration_h": int(m["duration_h"]),
                    "bonus_pct": int(m["bonus_pct"]),
                    "gold_gained": gold_gain,
                    "food_gained": food_gain,
                    "orb_species_id": orb_sid,
                    "orb_name": orb_name,
                    "orb_amount": orb_qty,
                    "golden_nets_gained": golden_nets_gain,
                    "breed_stones_gained": breed_stones_gain,
                }
            )

        await db.execute("COMMIT")
        return results
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
