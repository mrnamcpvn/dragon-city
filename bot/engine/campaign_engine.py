from __future__ import annotations

import hashlib
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

import aiosqlite
import yaml

from bot.engine.arena_rules import CAMPAIGN_RESONANCE_RULE
from bot.engine.battle_engine import BattleState, create_battle, run_auto_battle
from bot.engine.catalog import RARITY_META, GameCatalog, calc_stats
from bot.engine.dragon_engine import calc_dragon_power
from bot.engine.economy import InsufficientFundsError, mutate_currency_in_tx
from bot.engine.empower_engine import grant_orbs_in_tx
from bot.engine.endgame_engine import get_prosperity_combat_gold_mult
from bot.engine.team_engine import get_player_squads
from bot.engine.vip_engine import apply_vip_reward, get_player_vip_level

_CAMPAIGN_YAML = Path(__file__).resolve().parents[2] / "data" / "campaign_maps.yaml"


@lru_cache(maxsize=2)
def _load_campaign_yaml(path_str: str) -> dict[str, Any]:
    with open(path_str, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    return data


def get_campaign_config() -> dict[str, Any]:
    data = _load_campaign_yaml(str(_CAMPAIGN_YAML))
    return dict(data.get("config") or {})


def get_campaign_maps() -> list[dict[str, Any]]:
    data = _load_campaign_yaml(str(_CAMPAIGN_YAML))
    return list(data.get("maps") or [])


def get_campaign_map(map_id: int) -> dict[str, Any]:
    for m in get_campaign_maps():
        if int(m["map_id"]) == int(map_id):
            return m
    raise ValueError(f"Không tìm thấy Chương Chính Tuyến #{map_id}.")


def resolve_campaign_species(catalog: GameCatalog, primary: str, fallback: str | None = None) -> str:
    if primary and primary in catalog.dragons:
        return primary
    if fallback and fallback in catalog.dragons:
        return fallback
    return "049" if "049" in catalog.dragons else next(iter(catalog.dragons))


def _calc_energy_regen(energy: int, last_regen_at: int, ts: int, max_energy: int, regen_sec: int) -> tuple[int, int, int]:
    if energy >= max_energy:
        return max_energy, ts, 0
    elapsed = max(0, ts - last_regen_at)
    gained = elapsed // regen_sec
    new_energy = min(max_energy, energy + gained)
    if new_energy >= max_energy:
        return max_energy, ts, 0
    new_last = last_regen_at + gained * regen_sec
    next_in = max(1, regen_sec - (ts - new_last))
    return new_energy, new_last, next_in


async def get_campaign_energy(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    cfg = get_campaign_config()
    max_en = int(cfg.get("max_energy", 10))
    regen_sec = int(cfg.get("regen_seconds", 1800))
    cd_sec = int(cfg.get("battle_cooldown_sec", 8))
    refill_gems = int(cfg.get("refill_gems", 25))
    ts = int(now if now is not None else time.time())

    cur = await db.execute(
        "SELECT energy, last_regen_at, last_battle_at FROM campaign_energy WHERE user_id = ?",
        (user_id,),
    )
    row = await cur.fetchone()
    if row is None:
        return {
            "energy": max_en,
            "max_energy": max_en,
            "next_regen_in_sec": 0,
            "regen_seconds": regen_sec,
            "refill_gems": refill_gems,
            "cooldown_left_sec": 0,
        }
    energy, _, next_in = _calc_energy_regen(int(row["energy"]), int(row["last_regen_at"]), ts, max_en, regen_sec)
    cd_left = max(0, cd_sec - (ts - int(row["last_battle_at"])))
    return {
        "energy": energy,
        "max_energy": max_en,
        "next_regen_in_sec": next_in,
        "regen_seconds": regen_sec,
        "refill_gems": refill_gems,
        "cooldown_left_sec": cd_left,
    }


async def refill_campaign_energy_with_gems(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    cfg = get_campaign_config()
    max_en = int(cfg.get("max_energy", 10))
    regen_sec = int(cfg.get("regen_seconds", 1800))
    cost = int(cfg.get("refill_gems", 25))
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT energy, last_regen_at, last_battle_at FROM campaign_energy WHERE user_id = ?",
            (user_id,),
        )
        row = await cur.fetchone()
        if row is not None:
            cur_en, _, _ = _calc_energy_regen(int(row["energy"]), int(row["last_regen_at"]), ts, max_en, regen_sec)
            if cur_en >= max_en:
                await db.execute("COMMIT")
                return {
                    "ok": False,
                    "reason": "FULL",
                    "energy": cur_en,
                    "max_energy": max_en,
                    "message": f"⚡ Thể lực Chính Tuyến đã đầy ({cur_en}/{max_en})!",
                }

        gems_after = await mutate_currency_in_tx(
            db, user_id, "gems", -cost, reason="campaign_refill", ref_id=f"camp_refill:{user_id}:{ts}", ts=ts
        )
        await db.execute(
            """
            INSERT INTO campaign_energy (user_id, energy, last_regen_at, last_battle_at)
            VALUES (?, ?, ?, 0)
            ON CONFLICT(user_id) DO UPDATE SET
                energy = excluded.energy,
                last_regen_at = excluded.last_regen_at
            """,
            (user_id, max_en, ts),
        )
        await db.execute("COMMIT")
        return {
            "ok": True,
            "energy": max_en,
            "max_energy": max_en,
            "gems_spent": cost,
            "gems_after": gems_after,
            "message": f"💎 Đã hồi đầy **{max_en}/{max_en}** Thể lực Chính Tuyến (-{cost} Gems)!",
        }
    except InsufficientFundsError:
        await db.execute("ROLLBACK")
        return {"ok": False, "reason": "NO_GEMS", "message": f"💎 Bạn cần **{cost} Gems** để hồi đầy Thể lực Chính Tuyến!"}
    except Exception:
        await db.execute("ROLLBACK")
        raise


def _interp_lane_cp(m: dict[str, Any], node_no: int, lane_idx: int) -> int:
    s = int(m["lane_cp_start"][lane_idx])
    mid = int(m["lane_cp_node20"][lane_idx])
    e = int(m["lane_cp_end"][lane_idx])
    if node_no <= 20:
        t = (node_no - 1) / 19.0
        return int(round(s + (mid - s) * t))
    t = (node_no - 20) / 20.0
    return int(round(mid + (e - mid) * t))


def _pick_lane_species(
    catalog: GameCatalog,
    m: dict[str, Any],
    node_no: int,
    lane_idx: int,
) -> list[str]:
    map_id = int(m["map_id"])
    elems = list(m["lane_elements"][lane_idx])
    pool = [
        sp.id
        for sp in sorted(catalog.dragons.values(), key=lambda x: x.id)
        if any(e in sp.elements for e in elems)
    ]
    if len(pool) < 3:
        pool = [sp.id for sp in sorted(catalog.dragons.values(), key=lambda x: x.id)]

    seed_bytes = hashlib.sha256(f"camp:{map_id}:{node_no}:{lane_idx}".encode()).digest()
    chosen: list[str] = []
    if lane_idx == 0 and node_no in (20, 40):
        boss_id = resolve_campaign_species(catalog, str(m["node40_dragon_species"]), m.get("node40_dragon_fallback"))
        chosen.append(boss_id)

    offset = int.from_bytes(seed_bytes[:4], "big")
    step = 0
    while len(chosen) < 3:
        cand = pool[(offset + step * 7) % len(pool)]
        if cand not in chosen or len(pool) < 3:
            chosen.append(cand)
        step += 1
    return chosen


def get_node_spec(catalog: GameCatalog, map_id: int, node_no: int) -> dict[str, Any]:
    cfg = get_campaign_config()
    nodes_per_map = int(cfg.get("nodes_per_map", 40))
    if not (1 <= node_no <= nodes_per_map):
        raise ValueError(f"Tiết điểm không hợp lệ ({node_no}). Phải từ 1 đến {nodes_per_map}.")

    m = get_campaign_map(map_id)
    sq_count = int(m["squad_count"])
    lanes: list[dict[str, Any]] = []
    total_cp = 0

    vis_lv = min(50, max(8, 8 + (map_id - 1) * 4 + node_no // 2))
    vis_stars = 0 if node_no < 10 else min(5, node_no // 10)

    for l_idx in range(sq_count):
        target_cp = _interp_lane_cp(m, node_no, l_idx)
        total_cp += target_cp
        sp_ids = _pick_lane_species(catalog, m, node_no, l_idx)
        raw_dragons = []
        raw_cp = 0
        for s_idx, sid in enumerate(sp_ids):
            sp = catalog.dragons[sid]
            st = calc_stats(sp, vis_lv, vis_stars)
            raw_cp += calc_dragon_power(st, crit_pct=0.0)
            raw_dragons.append({"species_id": sid, "level": vis_lv, "stars": vis_stars, "slot": s_idx + 1})
        scale = max(0.25, target_cp / max(1, raw_cp))

        enemy_dragons: list[dict[str, Any]] = []
        for idx, d in enumerate(raw_dragons):
            sp = catalog.dragons[d["species_id"]]
            enemy_dragons.append(
                {
                    "dragon_uid": f"camp_m{map_id}_n{node_no}_l{l_idx+1}_s{idx+1}",
                    "species_id": sp.id,
                    "name_vi": sp.name_vi,
                    "rarity": sp.rarity,
                    "level": d["level"],
                    "stars": d["stars"],
                    "is_shiny": bool(node_no in (20, 40) and l_idx == 0 and idx == 0),
                    "stat_scale": round(scale, 4),
                    "elements": [
                        {"code": e, "emoji": catalog.elements[e].emoji, "name_vi": catalog.elements[e].name_vi}
                        for e in sp.elements
                    ],
                    "sprite": f"/assets/dragons/{sp.id}_{sp.slug}/lord.webp",
                }
            )
        lanes.append(
            {
                "lane_index": l_idx + 1,
                "name_vi": f"Đội Địch {l_idx + 1}",
                "target_cp": target_cp,
                "elements": [
                    {"code": e, "emoji": catalog.elements[e].emoji, "name_vi": catalog.elements[e].name_vi}
                    for e in m["lane_elements"][l_idx]
                ],
                "dragons": enemy_dragons,
            }
        )

    gold_rw = int(m["gold_base"]) + (node_no - 1) * int(m["gold_step"])
    food_rw = int(m["food_base"]) + (node_no - 1) * int(m["food_step"])
    orb_species = resolve_campaign_species(catalog, str(m["node20_orb_species"]), m.get("node20_orb_fallback")) if node_no == 20 else None
    orb_amount = int(m.get("node20_orb_amount", 25)) if node_no == 20 else 0
    dragon_species = resolve_campaign_species(catalog, str(m["node40_dragon_species"]), m.get("node40_dragon_fallback")) if node_no == 40 else None

    return {
        "map_id": int(m["map_id"]),
        "node_no": int(node_no),
        "is_milestone": node_no in (20, 40),
        "is_boss": node_no == 40,
        "squad_count": sq_count,
        "total_enemy_cp": total_cp,
        "lanes": lanes,
        "rewards": {
            "gold": gold_rw,
            "food": food_rw,
            "orb_species": orb_species,
            "orb_species_name": catalog.dragons[orb_species].name_vi if orb_species else None,
            "orb_amount": orb_amount,
            "dragon_species": dragon_species,
            "dragon_species_name": catalog.dragons[dragon_species].name_vi if dragon_species else None,
            "dragon_trade_locked": bool(dragon_species),
        },
        "terrain_name_vi": m["terrain_name_vi"],
        "terrain_desc_vi": m["terrain_desc_vi"],
        "recommended_counters": [
            {"code": e, "emoji": catalog.elements[e].emoji, "name_vi": catalog.elements[e].name_vi}
            for e in m["recommended_counters"]
        ],
    }


def _is_node_unlocked(highest_map: int, highest_node: int, map_id: int, node_no: int) -> bool:
    if map_id < highest_map:
        return True
    if map_id == highest_map:
        return node_no <= highest_node + 1
    return False


async def _get_progress_row(db: aiosqlite.Connection, user_id: int) -> tuple[int, int, int]:
    cur = await db.execute(
        "SELECT highest_map, highest_node, total_clears FROM campaign_progress WHERE user_id = ?",
        (user_id,),
    )
    row = await cur.fetchone()
    if row is None:
        return 1, 0, 0
    return int(row["highest_map"]), int(row["highest_node"]), int(row["total_clears"])


async def get_campaign_overview(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    map_id: int | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    cfg = get_campaign_config()
    maps = get_campaign_maps()
    vip_lv = await get_player_vip_level(db, user_id)
    quick_min_vip = int(cfg.get("quick_clear_min_vip", 3))
    highest_map, highest_node, total_clears = await _get_progress_row(db, user_id)

    active_map_id = int(map_id if map_id is not None else min(highest_map, len(maps)))
    m_spec = get_campaign_map(active_map_id)

    cur_clears = await db.execute(
        "SELECT map_id, node_no FROM campaign_node_clears WHERE user_id = ?",
        (user_id,),
    )
    cleared_set = {(int(r["map_id"]), int(r["node_no"])) for r in await cur_clears.fetchall()}
    clears_by_map: dict[int, int] = {}
    for mid, _ in cleared_set:
        clears_by_map[mid] = clears_by_map.get(mid, 0) + 1

    maps_summary: list[dict[str, Any]] = []
    for m in maps:
        mid = int(m["map_id"])
        rw_sid = resolve_campaign_species(catalog, str(m["node40_dragon_species"]), m.get("node40_dragon_fallback"))
        sp = catalog.dragons[rw_sid]
        maps_summary.append(
            {
                "map_id": mid,
                "name_vi": m["name_vi"],
                "short_name": m["short_name"],
                "emoji": m["emoji"],
                "theme": m["theme"],
                "squad_count": int(m["squad_count"]),
                "unlocked": mid <= highest_map,
                "cleared_count": clears_by_map.get(mid, 0),
                "nodes_per_map": int(cfg.get("nodes_per_map", 40)),
                "node40_dragon": {
                    "species_id": sp.id,
                    "name_vi": sp.name_vi,
                    "rarity": sp.rarity,
                    "rarity_color": RARITY_META[sp.rarity]["color"],
                    "sprite": f"/assets/dragons/{sp.id}_{sp.slug}/lord.webp",
                    "trade_locked": True,
                },
                "node20_orb_amount": int(m.get("node20_orb_amount", 25)),
            }
        )

    nodes_per_map = int(cfg.get("nodes_per_map", 40))
    current_target_node = (
        1 if active_map_id == highest_map and highest_node == 0
        else min(nodes_per_map, highest_node + 1) if active_map_id == highest_map
        else nodes_per_map
    )
    nodes_list: list[dict[str, Any]] = []
    for n in range(1, nodes_per_map + 1):
        is_clr = (active_map_id, n) in cleared_set
        is_unlk = _is_node_unlocked(highest_map, highest_node, active_map_id, n)
        spec = get_node_spec(catalog, active_map_id, n)
        nodes_list.append(
            {
                "node_no": n,
                "cleared": is_clr,
                "unlocked": is_unlk,
                "is_current": (active_map_id == highest_map and n == min(nodes_per_map, highest_node + 1) and not is_clr),
                "total_enemy_cp": spec["total_enemy_cp"],
                "lane_cps": [l["target_cp"] for l in spec["lanes"]],
                "is_milestone": spec["is_milestone"],
                "is_boss": spec["is_boss"],
                "rewards": spec["rewards"],
                "lanes": spec["lanes"],
            }
        )

    energy = await get_campaign_energy(db, user_id, now=now)
    squads = await get_player_squads(db, catalog, user_id, table_name="campaign_squads")

    return {
        "ok": True,
        "vip_level": vip_lv,
        "quick_clear_min_vip": quick_min_vip,
        "quick_clear_unlocked": vip_lv >= quick_min_vip,
        "progress": {
            "highest_map": highest_map,
            "highest_node": highest_node,
            "total_clears": total_clears,
            "total_nodes": len(maps) * nodes_per_map,
            "current_target_node": current_target_node,
        },
        "energy": energy,
        "active_map": {
            "map_id": active_map_id,
            "name_vi": m_spec["name_vi"],
            "short_name": m_spec["short_name"],
            "emoji": m_spec["emoji"],
            "squad_count": int(m_spec["squad_count"]),
            "terrain_name_vi": m_spec["terrain_name_vi"],
            "terrain_desc_vi": m_spec["terrain_desc_vi"],
            "recommended_counters": [
                {"code": e, "emoji": catalog.elements[e].emoji, "name_vi": catalog.elements[e].name_vi}
                for e in m_spec["recommended_counters"]
            ],
            "lane_elements": [
                [{"code": e, "emoji": catalog.elements[e].emoji, "name_vi": catalog.elements[e].name_vi} for e in le]
                for le in m_spec["lane_elements"]
            ],
        },
        "maps": maps_summary,
        "nodes": nodes_list,
        "squads": squads,
    }


async def prepare_campaign_node(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    map_id: int,
    node_no: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    highest_map, highest_node, _ = await _get_progress_row(db, user_id)
    spec = get_node_spec(catalog, map_id, node_no)

    if not _is_node_unlocked(highest_map, highest_node, map_id, node_no):
        return {
            "ok": False,
            "reason": "LOCKED",
            "message": f"🔒 Tiết điểm **{map_id}-{node_no}** chưa mở khóa! Hãy vượt qua các tiết điểm trước đó.",
        }

    cur_clr = await db.execute(
        "SELECT 1 FROM campaign_node_clears WHERE user_id = ? AND map_id = ? AND node_no = ?",
        (user_id, map_id, node_no),
    )
    already_cleared = (await cur_clr.fetchone()) is not None

    energy = await get_campaign_energy(db, user_id, now=ts)
    if not already_cleared:
        if energy["cooldown_left_sec"] > 0:
            return {
                "ok": False,
                "reason": "COOLDOWN",
                "cooldown_left_sec": energy["cooldown_left_sec"],
                "message": f"⏳ Chờ **{energy['cooldown_left_sec']} giây** giữa 2 lần vượt ải mới nhé!",
            }
        if energy["energy"] < 1:
            mins, secs = divmod(int(energy["next_regen_in_sec"]), 60)
            return {
                "ok": False,
                "reason": "NO_ENERGY",
                "energy": energy,
                "message": (
                    f"⚡ Hết Thể lực Chính Tuyến (`0/{energy['max_energy']}`)! "
                    f"Hồi +1 sau **{mins}p{secs:02d}s** hoặc hồi đầy với **{energy['refill_gems']} Gems**."
                ),
            }

    sq_count = int(spec["squad_count"])
    squads_data = await get_player_squads(db, catalog, user_id, table_name="campaign_squads")
    p_cur = await db.execute("SELECT username FROM players WHERE user_id = ?", (user_id,))
    prow = await p_cur.fetchone()
    player_name = str(prow["username"]) if prow else f"HLV #{user_id}"

    player_lanes: list[list[dict[str, Any]]] = []
    for idx in range(1, sq_count + 1):
        dragons = squads_data["squads"][idx]["dragons"]
        if not dragons:
            return {
                "ok": False,
                "reason": "INCOMPLETE_SQUADS",
                "missing_squad": idx,
                "message": f"⚠️ Chương {map_id} yêu cầu **{sq_count} đội hình** khác nhau. **Đội {idx}** của bạn đang trống!",
            }
        player_lanes.append(dragons)

    lane_states: list[BattleState] = []
    for l_idx in range(sq_count):
        enemy_team = spec["lanes"][l_idx]["dragons"]
        st = create_battle(
            catalog,
            CAMPAIGN_RESONANCE_RULE,
            f"{player_name} (Đội {l_idx + 1})",
            player_lanes[l_idx],
            f"Thủ Vệ {map_id}-{node_no} · Làn {l_idx + 1}",
            enemy_team,
            match_id=f"camp_{user_id}_m{map_id}_n{node_no}_l{l_idx+1}_{uuid.uuid4().hex[:6]}",
        )
        lane_states.append(st)

    return {
        "ok": True,
        "already_cleared": already_cleared,
        "spec": spec,
        "lane_states": lane_states,
        "energy": energy,
    }


async def settle_prepared_campaign_node(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    map_id: int,
    node_no: int,
    lane_states: list[BattleState],
    now: int | None = None,
) -> dict[str, Any]:
    cfg = get_campaign_config()
    maps = get_campaign_maps()
    nodes_per_map = int(cfg.get("nodes_per_map", 40))
    max_en = int(cfg.get("max_energy", 10))
    regen_sec = int(cfg.get("regen_seconds", 1800))
    ts = int(now if now is not None else time.time())

    spec = get_node_spec(catalog, map_id, node_no)
    sq_count = int(spec["squad_count"])
    lane_wins = [1 if int(st.winner_side or 2) == 1 else 0 for st in lane_states[:sq_count]]
    won = len(lane_wins) == sq_count and all(w == 1 for w in lane_wins)

    if not won:
        energy_now = await get_campaign_energy(db, user_id, now=ts)
        return {
            "ok": True,
            "won": False,
            "first_clear": False,
            "energy_spent": 0,
            "lane_wins": lane_wins,
            "squad_count": sq_count,
            "energy": energy_now,
            "rewards_granted": None,
            "message": (
                f"💥 Thất bại tại **{map_id}-{node_no}** ({sum(lane_wins)}/{sq_count} đội thắng — bắt buộc thắng toàn bộ)! "
                f"**Không mất Thể lực**, hãy chỉnh hệ khắc chế và thử lại!"
            ),
        }

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur_clr = await db.execute(
            "SELECT 1 FROM campaign_node_clears WHERE user_id = ? AND map_id = ? AND node_no = ?",
            (user_id, map_id, node_no),
        )
        already_cleared = (await cur_clr.fetchone()) is not None

        energy_spent = 0
        rewards_granted: dict[str, Any] | None = None

        if not already_cleared:
            ecur = await db.execute(
                "SELECT energy, last_regen_at, last_battle_at FROM campaign_energy WHERE user_id = ?",
                (user_id,),
            )
            erow = await ecur.fetchone()
            if erow is None:
                cur_en, last_reg = max_en, ts
            else:
                cur_en, last_reg, _ = _calc_energy_regen(
                    int(erow["energy"]), int(erow["last_regen_at"]), ts, max_en, regen_sec
                )
            if cur_en < 1:
                await db.execute("ROLLBACK")
                return {
                    "ok": False,
                    "reason": "NO_ENERGY",
                    "message": "⚡ Không đủ Thể lực Chính Tuyến!",
                }

            was_full = cur_en >= max_en
            after_en = cur_en - 1
            new_last_reg = ts if was_full else last_reg
            await db.execute(
                """
                INSERT INTO campaign_energy (user_id, energy, last_regen_at, last_battle_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    energy = excluded.energy,
                    last_regen_at = excluded.last_regen_at,
                    last_battle_at = excluded.last_battle_at
                """,
                (user_id, after_en, new_last_reg, ts),
            )
            energy_spent = 1

            await db.execute(
                """
                INSERT INTO campaign_node_clears (user_id, map_id, node_no, squad_count, cleared_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, map_id, node_no, sq_count, ts),
            )

            h_map, h_node, tot_clr = await _get_progress_row(db, user_id)
            next_map, next_node = h_map, h_node
            if (map_id, node_no) > (h_map, h_node):
                if node_no >= nodes_per_map and map_id < len(maps):
                    next_map, next_node = map_id + 1, 0
                else:
                    next_map, next_node = map_id, node_no

            await db.execute(
                """
                INSERT INTO campaign_progress (user_id, highest_map, highest_node, total_clears, updated_at)
                VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    highest_map = excluded.highest_map,
                    highest_node = excluded.highest_node,
                    total_clears = campaign_progress.total_clears + 1,
                    updated_at = excluded.updated_at
                """,
                (user_id, next_map, next_node, ts),
            )

            vip_lv = await get_player_vip_level(db, user_id)
            prosp_mult = await get_prosperity_combat_gold_mult(db, user_id, now=ts)
            gold_out = int(round(apply_vip_reward(int(spec["rewards"]["gold"]), vip_lv) * prosp_mult))
            food_out = apply_vip_reward(int(spec["rewards"]["food"]), vip_lv)
            ref = f"camp:{map_id}:{node_no}"

            await mutate_currency_in_tx(db, user_id, "gold", gold_out, reason=ref, ref_id=f"{ref}:g", ts=ts)
            await mutate_currency_in_tx(db, user_id, "food", food_out, reason=ref, ref_id=f"{ref}:f", ts=ts)

            orb_sid = spec["rewards"]["orb_species"]
            orb_amt = int(spec["rewards"]["orb_amount"] or 0)
            if orb_sid and orb_amt > 0:
                await grant_orbs_in_tx(db, user_id, orb_sid, orb_amt)

            granted_dragon_uid = None
            dragon_sid = spec["rewards"]["dragon_species"]
            if dragon_sid:
                granted_dragon_uid = uuid.uuid4().hex
                await db.execute(
                    """
                    INSERT INTO player_dragons
                        (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, trade_count, created_at)
                    VALUES (?, ?, ?, 1, 0, 0, NULL, 'IDLE', 1, ?)
                    """,
                    (granted_dragon_uid, user_id, dragon_sid, ts),
                )

            rewards_granted = {
                "gold": gold_out,
                "food": food_out,
                "orb_species": orb_sid,
                "orb_species_name": spec["rewards"]["orb_species_name"],
                "orb_amount": orb_amt,
                "dragon_species": dragon_sid,
                "dragon_species_name": spec["rewards"]["dragon_species_name"],
                "dragon_uid": granted_dragon_uid,
                "dragon_trade_locked": bool(dragon_sid),
            }

        await db.execute("COMMIT")
        energy_now = await get_campaign_energy(db, user_id, now=ts)
        if node_no < nodes_per_map:
            adv_map, adv_node = map_id, node_no + 1
        elif map_id < len(maps):
            adv_map, adv_node = map_id + 1, 1
        else:
            adv_map, adv_node = map_id, nodes_per_map
        return {
            "ok": True,
            "won": True,
            "first_clear": not already_cleared,
            "energy_spent": energy_spent,
            "lane_wins": lane_wins,
            "squad_count": sq_count,
            "energy": energy_now,
            "rewards_granted": rewards_granted,
            "map_completed": bool(node_no >= nodes_per_map),
            "next_map_id": adv_map,
            "next_node_no": adv_node,
            "has_next_node": bool(node_no < nodes_per_map or map_id < len(maps)),
            "message": (
                f"🏆 Vượt qua **{map_id}-{node_no}** thành công ({sq_count}/{sq_count} đội thắng)!"
                if not already_cleared
                else f"⚔️ Thắng tập dượt **{map_id}-{node_no}** ({sq_count}/{sq_count} đội thắng) — ải đã nhận thưởng trước đó."
            ),
        }
    except Exception:
        await db.execute("ROLLBACK")
        raise


async def fight_campaign_node(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    map_id: int,
    node_no: int,
    *,
    quick_clear: bool = False,
    now: int | None = None,
    lane_runner: Any | None = None,
) -> dict[str, Any]:
    cfg = get_campaign_config()
    quick_min_vip = int(cfg.get("quick_clear_min_vip", 3))
    vip_lv = await get_player_vip_level(db, user_id)
    if quick_clear and vip_lv < quick_min_vip:
        return {
            "ok": False,
            "reason": "VIP_REQUIRED",
            "required_vip": quick_min_vip,
            "vip_level": vip_lv,
            "message": f"🔒 **Đánh Nhanh** Chính Tuyến chỉ mở khóa từ **VIP {quick_min_vip}**! Hãy bấm Chiến Đấu để theo dõi từng lượt.",
        }

    prep = await prepare_campaign_node(db, catalog, user_id, map_id, node_no, now=now)
    if not prep.get("ok"):
        return prep

    lane_states: list[BattleState] = prep["lane_states"]
    lane_replays: list[Any] = []
    for st in lane_states:
        if lane_runner is not None:
            lane_replays.append(lane_runner(catalog, st))
        else:
            run_auto_battle(catalog, st)
            lane_replays.append(None)

    res = await settle_prepared_campaign_node(db, catalog, user_id, map_id, node_no, lane_states, now=now)
    res["quick_clear"] = bool(quick_clear)
    res["vip_level"] = vip_lv
    res["quick_clear_unlocked"] = vip_lv >= quick_min_vip
    res["spec"] = prep["spec"]
    res["lane_states"] = lane_states
    res["lane_replays"] = lane_replays
    return res
