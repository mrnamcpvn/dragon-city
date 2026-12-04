from __future__ import annotations

import time
import uuid
from typing import Any

import aiosqlite

from bot.engine.catalog import (
    GameCatalog,
    MAX_BASE_LEVEL,
    MAX_LEVEL,
    RARITY_META,
    calc_stats,
    get_evolution_stage,
)
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.endgame_engine import (
    calc_dragon_shrine_bonus,
    get_active_gold_buffs,
    get_player_shrines,
    get_players_shrines_map,
)
from bot.engine.perk_rank_engine import (
    apply_rank_and_perk_stats,
    extract_crit_chance_pct,
    get_dragons_rank_perk_map,
)
from bot.engine.skill_engine import get_dragons_skills_map
from bot.engine.vip_engine import apply_vip_time, get_player_vip_level

# Starter / Pure-element dragons purchasable with Gold (matching Phase 1 catalog)
GOLD_SHOP_DRAGONS: dict[str, dict[str, Any]] = {
    "001": {"cost_gold": 500, "min_islands": 1},
    "002": {"cost_gold": 1_200, "min_islands": 1},
    "003": {"cost_gold": 1_200, "min_islands": 1},
    "004": {"cost_gold": 500, "min_islands": 1},
    "005": {"cost_gold": 6_000, "min_islands": 2},
    "006": {"cost_gold": 6_000, "min_islands": 2},
    "007": {"cost_gold": 25_000, "min_islands": 3},
    "008": {"cost_gold": 25_000, "min_islands": 3},
}


def food_cost_for_next_level(current_level: int) -> int:
    """
    Smooth Dragon City-style food curve:
    - Lv 1 -> 10: ~4,200 food total (quick early evolution excitement!)
    - Lv 1 -> 25: ~165,000 food total
    - Lv 1 -> 40: ~1,850,000 food total (meaningful endgame food sink)
    """
    if current_level >= MAX_LEVEL:
        return 0
    lv = max(1, current_level)
    return int(round(35 * (lv ** 2.38)))


def calc_dragon_power(stats: dict[str, int], crit_pct: float = 0.0) -> int:
    """Combat Power (Lực Chiến) index for a dragon based on effective HP/ATK/SPD + Bloodline Crit."""
    base_cp = stats["hp"] * 0.25 + stats["atk"] * 1.8 + stats["spd"] * 15
    crit_mult = 1.0 + max(0.0, float(crit_pct)) * 0.60
    return int(round(base_cp * crit_mult))


async def get_dragon_leaderboards(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    limit: int = 15,
) -> dict[str, Any]:
    """
    Compute server-wide dragon leaderboards:
    - top_dragons: strongest individual dragons by Combat Power (CP)
    - top_teams: players ranked by sum of their top 3 dragons' CP
    - top_collectors: players ranked by unique dragon species collected
    """
    cur = await db.execute(
        """
        SELECT d.dragon_uid, d.user_id, p.username, d.species_id, d.nickname,
               d.level, d.stars, d.is_shiny, d.created_at
        FROM player_dragons d
        JOIN players p ON p.user_id = d.user_id
        """
    )
    rows = await cur.fetchall()
    rp_map = await get_dragons_rank_perk_map(db, [str(r["dragon_uid"]) for r in rows])
    shrines_by_user = await get_players_shrines_map(db, [int(r["user_id"]) for r in rows])

    all_dragons: list[dict[str, Any]] = []
    by_user: dict[int, dict[str, Any]] = {}

    for r in rows:
        sid = str(r["species_id"])
        if sid not in catalog.dragons:
            continue
        sp = catalog.dragons[sid]
        lv = int(r["level"])
        st = int(r["stars"])
        shiny = bool(r["is_shiny"])
        duid = str(r["dragon_uid"])
        uid = int(r["user_id"])
        rp = rp_map.get(duid, {"kills": 0, "unlocked_tier": 1, "perks": [], "tempering": {}})
        shrine_bonus = calc_dragon_shrine_bonus(sp.elements, shrines_by_user.get(uid))
        stats = apply_rank_and_perk_stats(
            calc_stats(sp, lv, st),
            kills=rp["kills"],
            perks=rp["perks"],
            unlocked_tier=rp.get("unlocked_tier", 1),
            tempering=rp.get("tempering"),
            shrine_bonus_pct=shrine_bonus,
        )
        crit_pct = extract_crit_chance_pct(rp.get("tempering"))
        power = calc_dragon_power(stats, crit_pct=crit_pct)
        stage = get_evolution_stage(lv)
        uname = r["username"] or f"Player {uid}"
        rmeta = RARITY_META[sp.rarity]
        rk = rp.get("rank")

        entry = {
            "dragon_uid": r["dragon_uid"],
            "owner_id": uid,
            "owner_name": uname,
            "species_id": sid,
            "name_vi": r["nickname"] or sp.name_vi,
            "species_name": sp.name_vi,
            "rarity": sp.rarity,
            "rarity_color": rmeta["color"],
            "level": lv,
            "stars": st,
            "is_shiny": shiny,
            "power": power,
            "hp": stats["hp"],
            "atk": stats["atk"],
            "spd": stats["spd"],
            "crit_pct": int(round(crit_pct * 100)),
            "rank_code": rk.code if rk else "UNRANKED",
            "rank_major_key": rk.major_key if rk else "unranked",
            "rank_name_vi": rk.name_vi if rk else "Tân Binh",
            "rank_short": rk.short_label if rk else "",
            "rank_division_roman": rk.division_roman if rk else "",
            "rank_color": rk.color_primary if rk else "#64748b",
            "sprite": f"/assets/dragons/{sp.id}_{sp.slug}/{stage}.webp",
        }
        all_dragons.append(entry)

        u = by_user.setdefault(
            uid,
            {
                "user_id": uid,
                "username": uname,
                "species_set": set(),
                "total_dragons": 0,
                "shiny_count": 0,
                "powers": [],
                "best_dragon": None,
            },
        )
        u["species_set"].add(sid)
        u["total_dragons"] += 1
        if shiny:
            u["shiny_count"] += 1
        u["powers"].append(power)
        if u["best_dragon"] is None or power > u["best_dragon"]["power"]:
            u["best_dragon"] = entry

    all_dragons.sort(
        key=lambda x: (x["power"], x["level"], x["stars"], RARITY_META[x["rarity"]]["order"]),
        reverse=True,
    )
    top_dragons = [{**d, "rank": i + 1} for i, d in enumerate(all_dragons[:limit])]

    player_summaries: list[dict[str, Any]] = []
    for u in by_user.values():
        sorted_p = sorted(u["powers"], reverse=True)
        top3_power = sum(sorted_p[:3])
        best = u["best_dragon"]
        player_summaries.append(
            {
                "user_id": u["user_id"],
                "username": u["username"],
                "unique_species": len(u["species_set"]),
                "total_dragons": u["total_dragons"],
                "shiny_count": u["shiny_count"],
                "top3_power": top3_power,
                "best_dragon_name": best["name_vi"] if best else "",
                "best_dragon_species_id": best["species_id"] if best else "",
                "best_dragon_level": best["level"] if best else 0,
                "best_dragon_power": best["power"] if best else 0,
            }
        )

    top_teams = sorted(
        player_summaries,
        key=lambda x: (x["top3_power"], x["best_dragon_power"], x["unique_species"]),
        reverse=True,
    )[:limit]
    top_teams = [{**p, "rank": i + 1} for i, p in enumerate(top_teams)]

    top_collectors = sorted(
        player_summaries,
        key=lambda x: (x["unique_species"], x["shiny_count"], x["total_dragons"], x["top3_power"]),
        reverse=True,
    )[:limit]
    top_collectors = [{**p, "rank": i + 1} for i, p in enumerate(top_collectors)]

    return {
        "catalog_size": len(catalog.dragons),
        "top_dragons": top_dragons,
        "top_teams": top_teams,
        "top_collectors": top_collectors,
    }


def total_food_cost(from_level: int, levels_to_add: int, level_cap: int = MAX_LEVEL) -> int:
    cap = max(MAX_BASE_LEVEL, min(MAX_LEVEL, int(level_cap or MAX_LEVEL)))
    target = min(cap, from_level + max(0, levels_to_add))
    return sum(food_cost_for_next_level(lv) for lv in range(from_level, target))


async def list_player_dragons(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
) -> list[dict[str, Any]]:
    """Return all dragons of a player in a STABLE, fixed order by Dragon Species ID (#001..#120) then rowid."""
    cur = await db.execute(
        """
        SELECT rowid AS stable_id, * FROM player_dragons
        WHERE user_id = ?
        ORDER BY CAST(species_id AS INTEGER) ASC, created_at ASC, rowid ASC
        """,
        (user_id,),
    )
    rows = await cur.fetchall()
    skills_map = await get_dragons_skills_map(
        db,
        catalog,
        [{"dragon_uid": r["dragon_uid"], "species_id": r["species_id"]} for r in rows],
    )
    rp_map = await get_dragons_rank_perk_map(db, [str(r["dragon_uid"]) for r in rows])
    shrines = await get_player_shrines(db, user_id)
    gold_buffs = await get_active_gold_buffs(db, user_id)
    war_mult = 1.10 if "blessing_war" in gold_buffs else 1.0

    out = []
    for r in rows:
        sp = catalog.dragons.get(str(r["species_id"]))
        if sp is None:
            continue
        lv = int(r["level"])
        lcap = max(MAX_BASE_LEVEL, int(r["level_cap"] or MAX_BASE_LEVEL))
        st = int(r["stars"])
        duid = str(r["dragon_uid"])
        eff_skills, eff_levels = skills_map.get(duid, (list(sp.skills), [1, 1, 1, 1]))
        rp = rp_map.get(
            duid,
            {
                "kills": 0,
                "unlocked_tier": 1,
                "rank": None,
                "perks": [],
                "tempering": {"hp_lv": 0, "atk_lv": 0, "spd_lv": 0, "crit_lv": 0},
            },
        )
        shrine_bonus = calc_dragon_shrine_bonus(sp.elements, shrines)
        eff_stats = apply_rank_and_perk_stats(
            calc_stats(sp, lv, st),
            kills=rp["kills"],
            perks=rp["perks"],
            unlocked_tier=rp.get("unlocked_tier", 1),
            tempering=rp.get("tempering"),
            shrine_bonus_pct=shrine_bonus,
        )
        crit_pct = extract_crit_chance_pct(rp.get("tempering"))
        out.append(
            {
                "stable_id": int(r["stable_id"]),
                "dragon_uid": duid,
                "species_id": r["species_id"],
                "name_vi": sp.name_vi,
                "nickname": r["nickname"],
                "rarity": sp.rarity,
                "elements": sp.elements,
                "level": lv,
                "level_cap": lcap,
                "stars": st,
                "stage": get_evolution_stage(lv),
                "is_shiny": bool(r["is_shiny"]),
                "trade_count": int(r["trade_count"] or 0),
                "trade_locked": int(r["trade_count"] or 0) >= 1,
                "habitat_id": r["habitat_id"],
                "status": r["status"],
                "stats": eff_stats,
                "kills": int(rp["kills"]),
                "unlocked_tier": int(rp.get("unlocked_tier", 1)),
                "rank": rp["rank"],
                "perks": list(rp["perks"]),
                "tempering": dict(rp.get("tempering") or {"hp_lv": 0, "atk_lv": 0, "spd_lv": 0, "crit_lv": 0}),
                "shrine_bonus_pct": shrine_bonus,
                "crit_pct": crit_pct,
                "war_blessing_mult": war_mult,
                "skills": eff_skills,
                "skill_levels": eff_levels,
                "next_level_food": food_cost_for_next_level(lv) if lv < lcap else 0,
            }
        )
    return out


def resolve_player_dragon(dragons: list[dict[str, Any]], query: str | int | None) -> dict[str, Any] | None:
    """
    Resolve a player's dragon stably by:
    1) exact dragon_uid (from Discord autocomplete / dropdown),
    2) exact species_id (#001..#120, e.g. '009' or '9' or '#009'),
    3) exact stable_id (e.g. 'id:15'),
    4) 1-based position in the stable ID-ordered list (backward-compatible),
    5) case-insensitive Vietnamese name substring.
    """
    if not dragons:
        return None
    if query is None or str(query).strip() == "":
        return dragons[0]

    q = str(query).strip()
    # 1. Exact UID match
    for d in dragons:
        if d["dragon_uid"] == q:
            return d

    # 2. Explicit stable_id prefix
    if q.lower().startswith("id:") and q[3:].isdigit():
        sid_num = int(q[3:])
        for d in dragons:
            if d["stable_id"] == sid_num:
                return d

    # 3. Numeric query -> prioritize Dragon Species ID (#001..#120), fallback to stable 1-based list index
    clean_num = q.lstrip("#")
    if clean_num.isdigit():
        sp_code = clean_num.zfill(3)
        for d in dragons:
            if d["species_id"] == sp_code:
                return d
        idx = int(clean_num)
        if 1 <= idx <= len(dragons):
            return dragons[idx - 1]
        return None

    # 4. Name substring match
    q_low = q.lower()
    for d in dragons:
        if q_low in d["name_vi"].lower() or (d.get("nickname") and q_low in d["nickname"].lower()):
            return d
    return None


async def feed_dragon(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    dragon_uid: str,
    levels: int = 1,
    now: int | None = None,
) -> dict[str, Any]:
    """Feed a dragon +N levels atomically, detecting evolution milestones (Lv10 Warrior, Lv25 Lord)."""
    if levels < 1:
        raise ValueError("Số cấp muốn tăng phải ≥ 1.")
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

        old_lv = int(row["level"])
        level_cap = max(MAX_BASE_LEVEL, min(MAX_LEVEL, int(row["level_cap"] or MAX_BASE_LEVEL)))
        if old_lv >= level_cap:
            if level_cap < MAX_LEVEL:
                raise ValueError(
                    f"Rồng đã chạm trần Lv.{level_cap}! Hãy dùng Đột Phá Cực Hạn (tối đa Lv.{MAX_LEVEL}) trong mục Nâng Cấp Rồng."
                )
            raise ValueError(f"Rồng đã đạt trần cấp tối đa Lv.{MAX_LEVEL}! Hãy Rèn Huyết Mạch hoặc Nâng Sao để mạnh thêm.")

        actual_add = min(levels, level_cap - old_lv)
        new_lv = old_lv + actual_add
        cost = total_food_cost(old_lv, actual_add, level_cap=level_cap)

        new_food = await mutate_currency_in_tx(
            db, user_id, "food", -cost, reason=f"feed:{dragon_uid}:{old_lv}->{new_lv}", ts=ts
        )
        await db.execute(
            "UPDATE player_dragons SET level = ? WHERE dragon_uid = ?",
            (new_lv, dragon_uid),
        )
        await db.execute("COMMIT")

        sp = catalog.dragons[row["species_id"]]
        old_stage = get_evolution_stage(old_lv)
        new_stage = get_evolution_stage(new_lv)
        return {
            "dragon_uid": dragon_uid,
            "species_id": sp.id,
            "name_vi": row["nickname"] or sp.name_vi,
            "old_level": old_lv,
            "new_level": new_lv,
            "stars": int(row["stars"]),
            "is_shiny": bool(row["is_shiny"]),
            "food_spent": cost,
            "new_food_balance": new_food,
            "old_stage": old_stage,
            "new_stage": new_stage,
            "evolved": new_stage != old_stage,
            "new_stats": calc_stats(sp, new_lv, int(row["stars"])),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def buy_gold_shop_dragon(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    species_id: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Purchase a base pure-element dragon from Gold Shop and place egg into Hatchery."""
    if species_id not in GOLD_SHOP_DRAGONS:
        raise ValueError("Loài rồng này không bán trong Shop Vàng.")
    shop_cfg = GOLD_SHOP_DRAGONS[species_id]
    sp = catalog.dragons[species_id]
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        p_cur = await db.execute("SELECT max_islands, max_hatch_slots FROM players WHERE user_id = ?", (user_id,))
        prow = await p_cur.fetchone()
        if prow is None:
            raise ValueError(f"Player {user_id} not found")
        if int(prow["max_islands"]) < shop_cfg["min_islands"]:
            raise ValueError(f"Cần mở khóa Đảo #{shop_cfg['min_islands']} để mua {sp.name_vi}.")

        h_cur = await db.execute(
            "SELECT slot_index FROM hatchery_slots WHERE user_id = ? AND claimed = 0",
            (user_id,),
        )
        used = {int(r[0]) for r in await h_cur.fetchall()}
        max_slots = int(prow["max_hatch_slots"])
        free_slot = next((i for i in range(1, max_slots + 1) if i not in used), None)
        if free_slot is None:
            raise ValueError(f"Nhà Ấp Trứng đã đầy ({len(used)}/{max_slots}). Hãy nở trứng cũ trước!")

        new_gold = await mutate_currency_in_tx(
            db, user_id, "gold", -shop_cfg["cost_gold"], reason=f"buy_dragon:{species_id}", ts=ts
        )
        vip_lv = await get_player_vip_level(db, user_id)
        hatch_sec = apply_vip_time(max(60, sp.hatch_seconds // 2), vip_lv)
        finish_at = ts + hatch_sec
        cur = await db.execute(
            """
            INSERT INTO hatchery_slots (user_id, slot_index, species_id, is_shiny, source, started_at, finish_at, claimed)
            VALUES (?, ?, ?, 0, 'SHOP', ?, ?, 0)
            """,
            (user_id, free_slot, species_id, ts, finish_at),
        )
        await db.execute("COMMIT")
        return {
            "hatch_slot_id": cur.lastrowid,
            "slot_index": free_slot,
            "species_id": species_id,
            "name_vi": sp.name_vi,
            "cost_gold": shop_cfg["cost_gold"],
            "finish_at": finish_at,
            "hatch_seconds": hatch_sec,
            "new_gold_balance": new_gold,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
