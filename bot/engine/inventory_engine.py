from __future__ import annotations

import time
from typing import Any

import aiosqlite

from bot.engine.alliance_engine import ALLIANCES_BY_ID
from bot.engine.alliance_roles import ROLE_SPECS, get_member_role
from bot.engine.battle_engine import get_arena_energy
from bot.engine.catalog import GameCatalog, RARITY_META
from bot.engine.empower_engine import SUMMON_ORB_COSTS, calc_summon_gold_cost, get_player_orbs
from bot.engine.joker_engine import (
    calc_max_joker_usable,
    get_player_joker_orbs,
    is_happy_hour,
)
from bot.engine.perk_rank_engine import (
    PERK_ORDER,
    PERK_SPECS,
    get_player_perks,
)
from bot.engine.vip_engine import get_player_vip_info


async def get_player_inventory_snapshot(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Aggregate a player's complete inventory & profile in a clean read-only snapshot:
    - Resources (Gold, Food, Gems, Arena Energy, ELO, VIP)
    - Special Items (Golden Nets, Breed Stones, Monthly Pass, Farm Shield, Pity)
    - Dragon Perks (in-bag + currently equipped count across dragons)
    - Joker Orbs (by rarity) + live Weekend Happy Hour status
    - Species Orbs (sorted by Rarity DESC, Amount DESC with summon readiness + Joker coverage!)
    - Infrastructure & Collection summary
    """
    ts = int(now if now is not None else time.time())
    pcur = await db.execute("SELECT * FROM players WHERE user_id = ?", (user_id,))
    prow = await pcur.fetchone()
    if prow is None:
        raise ValueError(f"Không tìm thấy dữ liệu người chơi ({user_id}).")

    vip_info = await get_player_vip_info(db, user_id)
    energy_info = await get_arena_energy(db, user_id, now=ts)

    # Farm count & Farm Shield
    fcur = await db.execute("SELECT COUNT(*) FROM farms WHERE user_id = ?", (user_id,))
    farm_slots = int((await fcur.fetchone())[0] or 0)
    shcur = await db.execute("SELECT shield_until FROM farm_shields WHERE user_id = ?", (user_id,))
    shrow = await shcur.fetchone()
    shield_left_sec = max(0, int(shrow["shield_until"]) - ts) if shrow is not None else 0

    # Dragon collection summary
    dcur = await db.execute(
        """
        SELECT COUNT(*) AS total,
               COUNT(DISTINCT species_id) AS uniq,
               SUM(CASE WHEN is_shiny = 1 THEN 1 ELSE 0 END) AS shinies,
               SUM(CASE WHEN habitat_id IS NULL THEN 1 ELSE 0 END) AS in_storage
        FROM player_dragons WHERE user_id = ?
        """,
        (user_id,),
    )
    drow = await dcur.fetchone()

    # Alliance & Role
    aid, role_code = await get_member_role(db, user_id)
    alliance_info = None
    if aid and aid in ALLIANCES_BY_ID:
        adef = ALLIANCES_BY_ID[aid]
        rspec = ROLE_SPECS.get(role_code, ROLE_SPECS["member"])
        alliance_info = {
            "alliance_id": aid,
            "name_vi": adef.name_vi,
            "emoji": adef.emoji,
            "role_name": rspec.name_vi,
            "role_emoji": rspec.emoji,
        }

    # Perks in bag + equipped across player's dragons
    perk_bag = await get_player_perks(db, user_id)
    eq_cur = await db.execute(
        """
        SELECT dp.perk_type, COUNT(*) AS cnt
        FROM dragon_perks dp
        JOIN player_dragons pd ON pd.dragon_uid = dp.dragon_uid
        WHERE pd.user_id = ?
        GROUP BY dp.perk_type
        """,
        (user_id,),
    )
    equipped_perks = {pt: 0 for pt in PERK_ORDER}
    for r in await eq_cur.fetchall():
        pt = str(r["perk_type"])
        if pt in equipped_perks:
            equipped_perks[pt] = int(r["cnt"] or 0)

    # Joker Orbs & Happy Hour
    joker_orbs = await get_player_joker_orbs(db, user_id)
    happy = is_happy_hour(now=ts)

    # Species Orbs enriched with catalog metadata & summon readiness (including Joker Orbs!)
    raw_orbs = await get_player_orbs(db, user_id)
    species_orbs: list[dict[str, Any]] = []
    for sid, amt in raw_orbs.items():
        sp = catalog.dragons.get(sid)
        if sp is None:
            continue
        need = SUMMON_ORB_COSTS[sp.rarity]
        have_jk = int(joker_orbs.get(sp.rarity, 0))
        usable_jk = min(have_jk, calc_max_joker_usable(need, amt, happy))
        can_summon_direct = amt >= need
        can_summon_with_joker = (not can_summon_direct) and (amt + usable_jk >= need)
        species_orbs.append(
            {
                "species_id": sid,
                "name_vi": sp.name_vi,
                "rarity": sp.rarity,
                "rarity_order": int(RARITY_META[sp.rarity]["order"]),
                "elements_emoji": "".join(catalog.elements[e].emoji for e in sp.elements),
                "amount": amt,
                "summon_cost": need,
                "summon_gold_cost": calc_summon_gold_cost(sp.rarity),
                "usable_joker": usable_jk,
                "can_summon": can_summon_direct or can_summon_with_joker,
                "needs_joker_for_summon": can_summon_with_joker,
                "joker_needed": max(0, need - amt) if can_summon_with_joker else 0,
            }
        )
    species_orbs.sort(key=lambda x: (-x["rarity_order"], -x["amount"], int(x["species_id"])))

    pass_left_sec = max(0, int(prow["monthly_pass_until"]) - ts)
    pity_threshold = int(catalog.breeding_config.get("pity_epic_plus_threshold", 10))

    return {
        "user_id": user_id,
        "username": prow["username"] or f"Player {user_id}",
        "resources": {
            "gold": int(prow["gold"]),
            "food": int(prow["food"]),
            "gems": int(prow["gems"]),
            "arena_elo": int(prow["arena_elo"]),
            "energy": int(energy_info["energy"]),
            "max_energy": int(energy_info["max_energy"]),
        },
        "vip": {
            "level": int(vip_info["vip_level"]),
            "emoji": vip_info["spec"].emoji,
            "title_vi": vip_info["spec"].title_vi,
            "donated_gems": int(vip_info["donated_gems"]),
            "time_reduction": float(vip_info["spec"].time_reduction),
            "resource_bonus": float(vip_info["spec"].resource_bonus),
            "next_level": vip_info["next_spec"].level if vip_info["next_spec"] else None,
            "gems_to_next": int(vip_info["gems_to_next"]),
        },
        "alliance": alliance_info,
        "items": {
            "golden_nets": int(prow["golden_nets"]),
            "breed_stones": int(prow["breed_stones"]),
            "monthly_pass_left_sec": pass_left_sec,
            "farm_shield_left_sec": shield_left_sec,
            "pity_breed": min(pity_threshold, int(prow["pity_breed"])),
            "pity_breed_max": pity_threshold,
            "pity_gacha": int(prow["pity_gacha"]),
            "pity_gacha_max": 10,
        },
        "infra": {
            "max_islands": int(prow["max_islands"]),
            "max_breed_slots": int(prow["max_breed_slots"]),
            "max_hatch_slots": int(prow["max_hatch_slots"]),
            "max_storage_slots": int(prow["max_storage_slots"]) if "max_storage_slots" in prow.keys() else 50,
            "farm_slots": farm_slots,
        },
        "dragons": {
            "total": int(drow["total"] or 0),
            "unique": int(drow["uniq"] or 0),
            "catalog_size": len(catalog.dragons),
            "shiny": int(drow["shinies"] or 0),
            "in_storage": int(drow["in_storage"] or 0),
        },
        "perks": {
            "bag": perk_bag,
            "bag_total": sum(perk_bag.values()),
            "equipped": equipped_perks,
            "equipped_total": sum(equipped_perks.values()),
        },
        "joker_orbs": joker_orbs,
        "joker_total": sum(joker_orbs.values()),
        "happy_hour": happy,
        "species_orbs": species_orbs,
        "species_orbs_total": sum(x["amount"] for x in species_orbs),
        "summonable_count": sum(1 for x in species_orbs if x["can_summon"]),
    }
