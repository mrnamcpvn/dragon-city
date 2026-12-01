from __future__ import annotations

import json
import math
import random
import time
from typing import Any

import aiosqlite

from bot.engine.catalog import GameCatalog
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.empower_engine import grant_orbs_in_tx
from bot.engine.joker_engine import grant_joker_orbs_in_tx
from bot.engine.perk_rank_engine import grant_perk_in_tx

MAX_RACE_LAP = 15
NODES_PER_LAP = 4
TOTAL_RACE_NODES = MAX_RACE_LAP * NODES_PER_LAP  # 60 nodes across 15 laps (Dragon City 2-week pace!)
QUALIFY_LAP = 5                                  # Reach Lap 5 to qualify for Top 1–5 ranked prizes

# 15 Laps x 4 Nodes = 60 structured race nodes with progressive anti-farm pool regen
RACE_NODES: dict[tuple[int, int], dict[str, Any]] = {}
_NODE_TEMPLATES = [
    ("collect_gold", "Thu Vàng Chuồng", 4, 3, 1800, 15),
    ("harvest_food", "Thu Hoạch Trái Cây", 3, 2, 1800, 18),
    ("feed_dragon", "Cho Rồng Ăn", 6, 4, 1500, 18),
    ("win_arena", "Thắng Đấu Trường 3v3", 2, 2, 2400, 25),
    ("breed_or_hatch", "Lai Tạo / Ấp Nở Rồng", 2, 1, 3600, 28),
    ("catch_wild", "Bắt Rồng Lạc", 2, 1, 2700, 25),
]

for _lap in range(1, MAX_RACE_LAP + 1):
    for _node in range(1, NODES_PER_LAP + 1):
        _idx = ((_lap - 1) * NODES_PER_LAP + (_node - 1)) % len(_NODE_TEMPLATES)
        _tt, _lbl, _base_tgt, _base_pool, _regen, _gems = _NODE_TEMPLATES[_idx]
        # Laps 1-4 preserve exact original scaling; Laps 5-15 ramp cleanly for a full 14-day race!
        scale = 1 + (_lap - 1) * 0.25
        tgt = max(1, int(round(_base_tgt * scale)))
        pool_scale = 1 + min(_lap - 1, 8) * 0.12
        pool_max = max(1, min(tgt, int(round(_base_pool * pool_scale))))
        regen_sec = int(round(_regen * (1 + max(0, _lap - 5) * 0.08)))
        RACE_NODES[(_lap, _node)] = {
            "task_type": _tt,
            "label_vi": _lbl,
            "target": tgt,
            "pool_max": pool_max,
            "pool_regen_sec": regen_sec,
            "skip_gems": min(65, _gems + (_lap - 1) * 4),
        }


def get_node_spec(lap: int, node: int) -> dict[str, Any]:
    return RACE_NODES[(max(1, min(MAX_RACE_LAP, lap)), max(1, min(NODES_PER_LAP, node)))]


def _next_step(lap: int, node: int) -> tuple[int, int, bool]:
    """Return (next_lap, next_node, finished_race)."""
    if node < NODES_PER_LAP:
        return lap, node + 1, False
    if lap < MAX_RACE_LAP:
        return lap + 1, 1, False
    return MAX_RACE_LAP, NODES_PER_LAP, True


async def start_heroic_race(
    db: aiosqlite.Connection,
    season_no: int,
    heroic_species_id: str = "056",
    duration_days: int = 7,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    ends_at = ts + duration_days * 86400
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            """
            INSERT INTO heroic_races (season_no, heroic_species_id, starts_at, ends_at, status)
            VALUES (?, ?, ?, ?, 'ACTIVE')
            """,
            (season_no, heroic_species_id, ts, ends_at),
        )
        race_id = cur.lastrowid
        # Auto-enroll all existing players at Lap 1 Node 1 so the starting grid is populated immediately
        spec1 = get_node_spec(1, 1)
        init_prog = json.dumps({"count": 0})
        init_pool = json.dumps({"available": spec1["pool_max"], "last_regen_at": ts})
        await db.execute(
            """
            INSERT OR IGNORE INTO race_progress (race_id, user_id, lap, node, task_progress_json, pool_json, finished_at, rewarded)
            SELECT ?, user_id, 1, 1, ?, ?, NULL, 0 FROM players
            """,
            (race_id, init_prog, init_pool),
        )
        await db.execute("COMMIT")
        return {
            "race_id": race_id,
            "season_no": season_no,
            "heroic_species_id": heroic_species_id,
            "starts_at": ts,
            "ends_at": ends_at,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def enroll_all_players_in_race(
    db: aiosqlite.Connection,
    race_id: int,
    now: int | None = None,
) -> int:
    """Idempotently enroll any players missing from race_progress at Lap 1 Node 1."""
    ts = int(now if now is not None else time.time())
    spec1 = get_node_spec(1, 1)
    init_prog = json.dumps({"count": 0})
    init_pool = json.dumps({"available": spec1["pool_max"], "last_regen_at": ts})
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            """
            INSERT OR IGNORE INTO race_progress (race_id, user_id, lap, node, task_progress_json, pool_json, finished_at, rewarded)
            SELECT ?, user_id, 1, 1, ?, ?, NULL, 0 FROM players
            """,
            (race_id, init_prog, init_pool),
        )
        added = cur.rowcount
        await db.execute("COMMIT")
        return max(0, added)
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


def calc_node_skip_gems(spec: dict[str, Any], current_count: int) -> int:
    """Proportional Gem cost to skip the remaining points of a Heroic Race node."""
    target = max(1, int(spec["target"]))
    rem = max(1, target - max(0, int(current_count)))
    return max(1, math.ceil(int(spec["skip_gems"]) * rem / target))


def compute_pool_status(spec: dict[str, Any], pool_json: str | None, ts: int) -> tuple[int, int, int]:
    """Return (available, new_last_regen_at, next_regen_in_sec) for a race node's anti-farm pool."""
    pool = json.loads(pool_json or "{}")
    pmax = int(spec["pool_max"])
    regen_sec = max(1, int(spec["pool_regen_sec"]))
    avail = int(pool.get("available", pmax))
    last_regen = int(pool.get("last_regen_at", ts))
    if avail >= pmax:
        return pmax, ts, 0
    if ts > last_regen:
        regened = (ts - last_regen) // regen_sec
        if regened > 0:
            avail = min(pmax, avail + regened)
            last_regen = last_regen + regened * regen_sec
    if avail >= pmax:
        return pmax, ts, 0
    next_in = max(1, regen_sec - max(0, ts - last_regen))
    return avail, last_regen, next_in


def format_race_credit_note(res: dict[str, Any]) -> str:
    """Format a compact 1-line progress (or pool-cooldown) notification for Heroic Race."""
    if not res or not res.get("active"):
        return ""
    if int(res.get("credited", 0)) <= 0:
        if res.get("pool_empty"):
            wait_sec = int(res.get("pool_regen_in_sec", 0))
            wait_min = max(1, (wait_sec + 59) // 60)
            return (
                f"\n⏳ **Đua Rồng (Vòng {res['lap']} • C{res['node']}: {res['progress']}/{res['target']}):** "
                f"Kho điểm chặng đang hồi — chờ **~{wait_min} phút** sẽ mở tiếp điểm kế tiếp (hoặc vào `/duarong` bấm **💎 Nhảy Nhanh**)!"
            )
        return ""
    if res.get("finished"):
        return f"\n🏁 **HEROIC RACE:** CHÚC MỪNG BẠN ĐÃ VỀ ĐÍCH VÒNG {MAX_RACE_LAP}!!"
    if res.get("node_completed") or res.get("advanced"):
        nspec = get_node_spec(int(res["lap"]), int(res["node"]))
        return f"\n🏁 **Đua Rồng:** Vượt chặng! Sang **Vòng {res['lap']} • C{res['node']}** ({nspec['label_vi']})"
    extra = ""
    if res.get("pool_empty_after"):
        wait_min = max(1, (int(res.get("pool_regen_in_sec", 0)) + 59) // 60)
        extra = f" *(⏳ điểm kế tiếp hồi sau ~{wait_min}p — hoặc nhảy nhanh tại `/duarong`)*"
    return f"\n🏁 **Đua Rồng:** +{res['credited']} tiến độ (**Vòng {res['lap']} • C{res['node']}**: {res['progress']}/{res['target']}){extra}"


async def get_active_race(db: aiosqlite.Connection) -> dict[str, Any] | None:
    cur = await db.execute(
        "SELECT * FROM heroic_races WHERE status = 'ACTIVE' ORDER BY race_id DESC LIMIT 1"
    )
    row = await cur.fetchone()
    return dict(row) if row is not None else None


async def _ensure_race_participant_in_tx(
    db: aiosqlite.Connection,
    race_id: int,
    user_id: int,
    ts: int,
) -> dict[str, Any]:
    cur = await db.execute(
        "SELECT * FROM race_progress WHERE race_id = ? AND user_id = ?",
        (race_id, user_id),
    )
    row = await cur.fetchone()
    if row is not None:
        return dict(row)

    spec = get_node_spec(1, 1)
    prog = {"count": 0}
    pool = {"available": spec["pool_max"], "last_regen_at": ts}
    await db.execute(
        """
        INSERT INTO race_progress (race_id, user_id, lap, node, task_progress_json, pool_json, finished_at, rewarded)
        VALUES (?, ?, 1, 1, ?, ?, NULL, 0)
        """,
        (race_id, user_id, json.dumps(prog), json.dumps(pool)),
    )
    cur2 = await db.execute(
        "SELECT * FROM race_progress WHERE race_id = ? AND user_id = ?",
        (race_id, user_id),
    )
    return dict(await cur2.fetchone())


async def record_race_action(
    db: aiosqlite.Connection,
    user_id: int,
    task_type: str,
    amount: int = 1,
    now: int | None = None,
) -> dict[str, Any]:
    """Credit progress toward current Heroic Race node, enforcing anti-farm pool regeneration."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        rc = await db.execute(
            "SELECT * FROM heroic_races WHERE status = 'ACTIVE' ORDER BY race_id DESC LIMIT 1"
        )
        race = await rc.fetchone()
        if race is None or ts > int(race["ends_at"]):
            await db.execute("COMMIT")
            return {"active": False, "credited": 0}

        race_id = int(race["race_id"])
        row = await _ensure_race_participant_in_tx(db, race_id, user_id, ts)
        if row["finished_at"] is not None:
            await db.execute("COMMIT")
            return {"active": True, "finished": True, "credited": 0, "lap": MAX_RACE_LAP, "node": NODES_PER_LAP}

        lap, node = int(row["lap"]), int(row["node"])
        spec = get_node_spec(lap, node)
        if spec["task_type"] != task_type:
            await db.execute("COMMIT")
            return {"active": True, "credited": 0, "lap": lap, "node": node, "expected_task": spec["task_type"]}

        prog = json.loads(row["task_progress_json"] or '{"count":0}')
        avail, last_regen, next_regen_in = compute_pool_status(spec, row["pool_json"], ts)

        credited = min(amount, avail, spec["target"] - int(prog.get("count", 0)))
        if credited <= 0:
            await db.execute("COMMIT")
            return {
                "active": True,
                "credited": 0,
                "pool_empty": avail <= 0,
                "pool_regen_in_sec": next_regen_in,
                "lap": lap,
                "node": node,
                "progress": int(prog.get("count", 0)),
                "target": spec["target"],
            }

        prev_avail = avail
        new_count = int(prog.get("count", 0)) + credited
        avail -= credited
        if prev_avail >= spec["pool_max"] and avail < spec["pool_max"]:
            last_regen = ts

        node_completed = new_count >= spec["target"]
        finished_at = None
        if node_completed:
            next_lap, next_node, finished = _next_step(lap, node)
            if finished:
                finished_at = ts
                prog = {"count": spec["target"]}
                pool = {"available": 0, "last_regen_at": ts}
            else:
                lap, node = next_lap, next_node
                nspec = get_node_spec(lap, node)
                prog = {"count": 0}
                pool = {"available": nspec["pool_max"], "last_regen_at": ts}
        else:
            prog = {"count": new_count}
            pool = {"available": avail, "last_regen_at": last_regen}

        await db.execute(
            """
            UPDATE race_progress
            SET lap = ?, node = ?, task_progress_json = ?, pool_json = ?, finished_at = ?
            WHERE race_id = ? AND user_id = ?
            """,
            (lap, node, json.dumps(prog), json.dumps(pool), finished_at, race_id, user_id),
        )
        await db.execute("COMMIT")
        regen_after = max(1, int(spec["pool_regen_sec"]) - max(0, ts - last_regen)) if (not node_completed and avail <= 0) else 0
        return {
            "active": True,
            "credited": credited,
            "node_completed": node_completed,
            "finished": finished_at is not None,
            "pool_empty_after": (not node_completed and avail <= 0),
            "pool_regen_in_sec": regen_after,
            "lap": lap,
            "node": node,
            "progress": prog["count"],
            "target": get_node_spec(lap, node)["target"],
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def skip_race_node_with_gems(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Spend Gems to instantly clear the current Heroic Race node."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        rc = await db.execute(
            "SELECT * FROM heroic_races WHERE status = 'ACTIVE' ORDER BY race_id DESC LIMIT 1"
        )
        race = await rc.fetchone()
        if race is None:
            raise ValueError("Hiện không có mùa Heroic Race nào đang diễn ra.")
        race_id = int(race["race_id"])
        row = await _ensure_race_participant_in_tx(db, race_id, user_id, ts)
        if row["finished_at"] is not None:
            raise ValueError(f"Bạn đã về đích Vòng {MAX_RACE_LAP} Chặng {NODES_PER_LAP} rồi!")

        lap, node = int(row["lap"]), int(row["node"])
        spec = get_node_spec(lap, node)
        cur_prog = json.loads(row["task_progress_json"] or '{"count":0}')
        cost = calc_node_skip_gems(spec, int(cur_prog.get("count", 0)))

        new_gems = await mutate_currency_in_tx(
            db, user_id, "gems", -cost, reason=f"race_skip:{race_id}:L{lap}N{node}", ts=ts
        )
        next_lap, next_node, finished = _next_step(lap, node)
        finished_at = ts if finished else None
        if finished:
            prog = {"count": spec["target"]}
            pool = {"available": 0, "last_regen_at": ts}
        else:
            nspec = get_node_spec(next_lap, next_node)
            prog = {"count": 0}
            pool = {"available": nspec["pool_max"], "last_regen_at": ts}

        await db.execute(
            """
            UPDATE race_progress
            SET lap = ?, node = ?, task_progress_json = ?, pool_json = ?, finished_at = ?
            WHERE race_id = ? AND user_id = ?
            """,
            (next_lap, next_node, json.dumps(prog), json.dumps(pool), finished_at, race_id, user_id),
        )
        await db.execute("COMMIT")
        return {
            "gems_spent": cost,
            "new_gems_balance": new_gems,
            "lap": next_lap,
            "node": next_node,
            "finished": finished,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_race_leaderboard(db: aiosqlite.Connection, race_id: int) -> list[dict[str, Any]]:
    cur = await db.execute(
        """
        SELECT rp.*, p.username
        FROM race_progress rp
        JOIN players p ON p.user_id = rp.user_id
        WHERE rp.race_id = ?
        """,
        (race_id,),
    )
    rows = [dict(r) for r in await cur.fetchall()]
    ts = int(time.time())
    for r in rows:
        prog = json.loads(r["task_progress_json"] or '{"count":0}')
        spec = get_node_spec(int(r["lap"]), int(r["node"]))
        cur_cnt = int(prog.get("count", 0))
        p_avail, _, p_next_in = compute_pool_status(spec, r["pool_json"], ts)
        r["progress_count"] = cur_cnt
        r["target_count"] = int(spec["target"])
        r["task_label"] = spec["label_vi"]
        r["skip_gems"] = calc_node_skip_gems(spec, cur_cnt)
        r["pool_available"] = p_avail
        r["pool_regen_in_sec"] = p_next_in
        # Total nodes cleared (0..60 across 15 laps)
        r["nodes_cleared"] = (
            TOTAL_RACE_NODES
            if r["finished_at"] is not None
            else ((int(r["lap"]) - 1) * NODES_PER_LAP + (int(r["node"]) - 1))
        )

    rows.sort(
        key=lambda x: (
            0 if x["finished_at"] is not None else 1,
            -x["nodes_cleared"],
            -(x["progress_count"] / max(1, x["target_count"])),
            x["finished_at"] if x["finished_at"] is not None else 9_999_999_999,
        )
    )
    for rank, r in enumerate(rows, start=1):
        r["rank"] = rank
    return rows


async def _deliver_egg_or_orbs_in_tx(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    species_id: str,
    fallback_orbs: int,
    ts: int,
) -> str:
    sp = catalog.dragons[species_id]
    p_cur = await db.execute("SELECT max_hatch_slots FROM players WHERE user_id = ?", (user_id,))
    max_hatch = int((await p_cur.fetchone())[0])
    h_cur = await db.execute(
        "SELECT slot_index FROM hatchery_slots WHERE user_id = ? AND claimed = 0",
        (user_id,),
    )
    used = {int(r[0]) for r in await h_cur.fetchall()}
    free_slot = next((i for i in range(1, max_hatch + 1) if i not in used), None)
    if free_slot is not None:
        hatch_sec = max(300, sp.hatch_seconds // 2)
        await db.execute(
            """
            INSERT INTO hatchery_slots (user_id, slot_index, species_id, is_shiny, source, started_at, finish_at, claimed)
            VALUES (?, ?, ?, 0, 'RACE', ?, ?, 0)
            """,
            (user_id, free_slot, species_id, ts, ts + hatch_sec),
        )
        return f"egg:{species_id}"
    await grant_orbs_in_tx(db, user_id, species_id, fallback_orbs)
    return f"orbs:{species_id}x{fallback_orbs}"


async def settle_heroic_race(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    race_id: int,
    now: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """
    Idempotently settle Heroic Race and distribute strictly tiered rewards:
    - Top 1 (ONLY 1 winner, Lap >= 5): Exclusive Heroic (H) dragon + 100k Gold + 50k Food + 50 Gems + Phoenix & Damage Perks
    - Top 2 (Lap >= 5): 1 random Legendary (L) dragon + 30 Heroic Orbs + 50k Gold + 25k Food + 25 Gems + Damage Perk
    - Top 3 (Lap >= 5): 1 random Epic (E) dragon + 20 Joker (L) + 35k Gold + 20k Food + 15 Gems
    - Top 4-5 (Lap >= 5): 40 random Legendary Orbs + 25k Gold + 15k Food + 15 Gems
    - Participation (Top 6+ or Lap < 5): 25 random Epic Orbs + 15k Gold + 15k Food + 10 Gems
    - Deep-Lap Milestones: Lap >= 10 (+1 Phoenix Perk), Finished Lap 15 (+25 Joker L, +15 Joker M)
    """
    ts = int(now if now is not None else time.time())
    rand = rng or random.Random()
    legendary_pool = sorted(sid for sid, sp in catalog.dragons.items() if sp.rarity == "L") or ["049"]
    epic_pool = sorted(sid for sid, sp in catalog.dragons.items() if sp.rarity == "E") or ["048"]

    await db.execute("BEGIN IMMEDIATE")
    try:
        rc = await db.execute("SELECT * FROM heroic_races WHERE race_id = ?", (race_id,))
        race = await rc.fetchone()
        if race is None:
            raise ValueError("Không tìm thấy mùa Heroic Race.")
        if race["status"] == "SETTLED":
            await db.execute("ROLLBACK")
            return {"already_settled": True, "payouts": []}

        heroic_sid = str(race["heroic_species_id"])
        lb = await get_race_leaderboard(db, race_id)
        payouts: list[dict[str, Any]] = []

        for entry in lb:
            if int(entry["rewarded"]) == 1:
                continue
            uid = int(entry["user_id"])
            rank = int(entry["rank"])
            lap = int(entry["lap"])
            finished = entry["finished_at"] is not None
            items: list[str] = []

            # Deep-lap milestone bonuses (stack on top of rank rewards)
            if lap >= 10:
                await grant_perk_in_tx(db, uid, "phoenix", 1)
                items.append("perk:phoenixx1")
            if finished:
                await grant_joker_orbs_in_tx(db, uid, "L", 25)
                await grant_joker_orbs_in_tx(db, uid, "M", 15)
                items.extend(["joker:Lx25", "joker:Mx15"])

            # Strictly tiered rank rewards (require Lap >= QUALIFY_LAP = 5 for Top 1-5)
            if rank == 1 and lap >= QUALIFY_LAP:
                items.append(await _deliver_egg_or_orbs_in_tx(db, catalog, uid, heroic_sid, 200, ts))
                await mutate_currency_in_tx(
                    db, uid, "gold", 100_000, f"race_reward:{race_id}", ref_id=f"race_au:{race_id}:{uid}", ts=ts
                )
                await mutate_currency_in_tx(
                    db, uid, "food", 50_000, f"race_reward:{race_id}", ref_id=f"race_f:{race_id}:{uid}", ts=ts
                )
                await mutate_currency_in_tx(
                    db, uid, "gems", 50, f"race_reward:{race_id}", ref_id=f"race_g:{race_id}:{uid}", ts=ts
                )
                await grant_perk_in_tx(db, uid, "phoenix", 1)
                await grant_perk_in_tx(db, uid, "damage", 1)
                items.extend(["gold:+100000", "food:+50000", "gems:+50", "perk:phoenixx1", "perk:damagex1"])
            elif rank == 2 and lap >= QUALIFY_LAP:
                rand_l = rand.choice(legendary_pool)
                items.append(await _deliver_egg_or_orbs_in_tx(db, catalog, uid, rand_l, 120, ts))
                await grant_orbs_in_tx(db, uid, heroic_sid, 30)
                await mutate_currency_in_tx(
                    db, uid, "gold", 50_000, f"race_reward:{race_id}", ref_id=f"race_au:{race_id}:{uid}", ts=ts
                )
                await mutate_currency_in_tx(
                    db, uid, "food", 25_000, f"race_reward:{race_id}", ref_id=f"race_f:{race_id}:{uid}", ts=ts
                )
                await mutate_currency_in_tx(
                    db, uid, "gems", 25, f"race_reward:{race_id}", ref_id=f"race_g:{race_id}:{uid}", ts=ts
                )
                await grant_perk_in_tx(db, uid, "damage", 1)
                items.extend([f"orbs:{heroic_sid}x30", "gold:+50000", "food:+25000", "gems:+25", "perk:damagex1"])
            elif rank == 3 and lap >= QUALIFY_LAP:
                rand_e = rand.choice(epic_pool)
                items.append(await _deliver_egg_or_orbs_in_tx(db, catalog, uid, rand_e, 100, ts))
                await grant_joker_orbs_in_tx(db, uid, "L", 20)
                await mutate_currency_in_tx(
                    db, uid, "gold", 35_000, f"race_reward:{race_id}", ref_id=f"race_au:{race_id}:{uid}", ts=ts
                )
                await mutate_currency_in_tx(
                    db, uid, "food", 20_000, f"race_reward:{race_id}", ref_id=f"race_f:{race_id}:{uid}", ts=ts
                )
                await mutate_currency_in_tx(
                    db, uid, "gems", 15, f"race_reward:{race_id}", ref_id=f"race_g:{race_id}:{uid}", ts=ts
                )
                items.extend(["joker:Lx20", "gold:+35000", "food:+20000", "gems:+15"])
            elif 4 <= rank <= 5 and lap >= QUALIFY_LAP:
                rand_l = rand.choice(legendary_pool)
                await grant_orbs_in_tx(db, uid, rand_l, 40)
                await mutate_currency_in_tx(
                    db, uid, "gold", 25_000, f"race_reward:{race_id}", ref_id=f"race_au:{race_id}:{uid}", ts=ts
                )
                await mutate_currency_in_tx(
                    db, uid, "food", 15_000, f"race_reward:{race_id}", ref_id=f"race_f:{race_id}:{uid}", ts=ts
                )
                await mutate_currency_in_tx(
                    db, uid, "gems", 15, f"race_reward:{race_id}", ref_id=f"race_g:{race_id}:{uid}", ts=ts
                )
                items.extend([f"orbs:{rand_l}x40", "gold:+25000", "food:+15000", "gems:+15"])
            else:
                rand_e = rand.choice(epic_pool)
                await grant_orbs_in_tx(db, uid, rand_e, 25)
                await mutate_currency_in_tx(
                    db, uid, "gold", 15_000, f"race_reward:{race_id}", ref_id=f"race_au:{race_id}:{uid}", ts=ts
                )
                await mutate_currency_in_tx(
                    db, uid, "food", 15_000, f"race_reward:{race_id}", ref_id=f"race_f:{race_id}:{uid}", ts=ts
                )
                await mutate_currency_in_tx(
                    db, uid, "gems", 10, f"race_reward:{race_id}", ref_id=f"race_g:{race_id}:{uid}", ts=ts
                )
                items.extend([f"orbs:{rand_e}x25", "gold:+15000", "food:+15000", "gems:+10"])

            await db.execute(
                "UPDATE race_progress SET rewarded = 1 WHERE race_id = ? AND user_id = ?",
                (race_id, uid),
            )
            payouts.append({"user_id": uid, "rank": rank, "lap": lap, "items": items})

        await db.execute("UPDATE heroic_races SET status = 'SETTLED' WHERE race_id = ?", (race_id,))
        await db.execute("COMMIT")
        return {"already_settled": False, "race_id": race_id, "payouts": payouts}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
