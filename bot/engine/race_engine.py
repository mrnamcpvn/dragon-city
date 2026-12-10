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
TOTAL_RACE_NODES = MAX_RACE_LAP * NODES_PER_LAP  # Default 60 nodes (15 laps) for backwards compat
QUALIFY_LAP = 5                                  # Default qualify lap on 14-15 lap race
SPEND_GEMS_RACE_LAPS: tuple[int, ...] = (7, 14)
SPEND_GEMS_RACE_TARGET = 200

# 4 Nodes per Lap with progressive anti-farm pool regen (lap count scales dynamically with race duration: 1 day = 1 lap)
RACE_NODES: dict[tuple[int, int], dict[str, Any]] = {}
_NODE_TEMPLATES = [
    ("collect_gold", "Thu Vàng Chuồng", 4, 3, 1800, 15),
    ("harvest_food", "Thu Hoạch Trái Cây", 3, 2, 1800, 18),
    ("feed_dragon", "Cho Rồng Ăn", 6, 4, 1500, 18),
    ("win_arena", "Thắng Đấu Trường PvP (Đánh Người)", 2, 2, 2400, 25),
    ("breed_or_hatch", "Lai Tạo / Ấp Nở Rồng", 2, 1, 3600, 28),
    ("catch_wild", "Bắt Rồng Lạc", 2, 1, 2700, 25),
]


def calc_race_laps(duration_days: int) -> int:
    """Compute total race laps dynamically from race duration (1 day = 1 lap: 7d -> 7 laps, 14d -> 14 laps)."""
    return max(1, int(duration_days))


def get_race_max_lap(race: Any) -> int:
    """Resolve max_lap for a heroic_races row (prefer stored max_lap, fallback to ends_at - starts_at)."""
    if race is None:
        return MAX_RACE_LAP
    try:
        stored = race["max_lap"]
    except (KeyError, IndexError, TypeError):
        stored = None
    if stored is not None and int(stored) >= 1:
        return int(stored)
    try:
        span = int(race["ends_at"]) - int(race["starts_at"])
        if span > 0:
            return max(1, round(span / 86400.0))
    except (KeyError, IndexError, TypeError, ValueError):
        pass
    return MAX_RACE_LAP


def get_race_qualify_lap(max_lap: int) -> int:
    """Minimum lap required to qualify for Top 1-5 ranked prizes (~1/3 of race laps: 7->3, 14->5, 15->5)."""
    eff = max(1, int(max_lap))
    return max(1, min(eff, math.ceil(eff / 3)))


def get_race_milestone_lap(max_lap: int) -> int | None:
    """Mid-late milestone lap (+1 Phoenix Perk, ~2/3 of race laps: 7->5, 14->10, 15->10); None if < 3 laps."""
    eff = max(1, int(max_lap))
    if eff < 3:
        return None
    qual = get_race_qualify_lap(eff)
    return max(qual + 1, min(eff, math.ceil((eff * 2) / 3)))


def _build_node_spec(lap: int, node: int) -> dict[str, Any]:
    if node == NODES_PER_LAP and lap in SPEND_GEMS_RACE_LAPS:
        return {
            "task_type": "spend_gems",
            "label_vi": "Tiêu Kim Cương (Shop / Tăng Tốc / Hồi Lực)",
            "target": SPEND_GEMS_RACE_TARGET,
            "pool_max": SPEND_GEMS_RACE_TARGET,
            "pool_regen_sec": 1,
            "skip_gems": SPEND_GEMS_RACE_TARGET,
        }
    idx = ((lap - 1) * NODES_PER_LAP + (node - 1)) % len(_NODE_TEMPLATES)
    tt, lbl, base_tgt, base_pool, regen, gems = _NODE_TEMPLATES[idx]
    scale = 1 + (lap - 1) * 0.25
    tgt = max(1, int(round(base_tgt * scale)))
    pool_scale = 1 + min(lap - 1, 8) * 0.12
    pool_max = max(1, min(tgt, int(round(base_pool * pool_scale))))
    regen_sec = int(round(regen * (1 + max(0, lap - 5) * 0.08)))
    return {
        "task_type": tt,
        "label_vi": lbl,
        "target": tgt,
        "pool_max": pool_max,
        "pool_regen_sec": regen_sec,
        "skip_gems": min(65, gems + (lap - 1) * 4),
    }


for _lap in range(1, MAX_RACE_LAP + 1):
    for _node in range(1, NODES_PER_LAP + 1):
        RACE_NODES[(_lap, _node)] = _build_node_spec(_lap, _node)


def get_node_spec(lap: int, node: int, max_lap: int | None = None) -> dict[str, Any]:
    eff_lap = max(1, min(max_lap, lap)) if max_lap is not None else max(1, lap)
    eff_node = max(1, min(NODES_PER_LAP, node))
    if eff_lap <= MAX_RACE_LAP:
        return RACE_NODES[(eff_lap, eff_node)]
    return _build_node_spec(eff_lap, eff_node)


def _next_step(lap: int, node: int, max_lap: int = MAX_RACE_LAP) -> tuple[int, int, bool]:
    """Return (next_lap, next_node, finished_race)."""
    eff_max = max(1, int(max_lap))
    if node < NODES_PER_LAP:
        return lap, node + 1, False
    if lap < eff_max:
        return lap + 1, 1, False
    return eff_max, NODES_PER_LAP, True


async def get_next_race_season_no(db: aiosqlite.Connection) -> int:
    """Return the next Heroic Race season number (MAX(season_no) + 1, starting at 1)."""
    cur = await db.execute("SELECT COALESCE(MAX(season_no), 0) + 1 FROM heroic_races")
    row = await cur.fetchone()
    return max(1, int(row[0])) if row is not None else 1


async def start_heroic_race(
    db: aiosqlite.Connection,
    season_no: int | None = None,
    heroic_species_id: str = "056",
    duration_days: int = 7,
    now: int | None = None,
) -> dict[str, Any]:
    dur = max(1, int(duration_days))
    max_lap = calc_race_laps(dur)
    ts = int(now if now is not None else time.time())
    ends_at = ts + dur * 86400
    await db.execute("BEGIN IMMEDIATE")
    try:
        act_cur = await db.execute("SELECT season_no FROM heroic_races WHERE status = 'ACTIVE' LIMIT 1")
        act_row = await act_cur.fetchone()
        if act_row is not None:
            raise ValueError(f"Đang có Heroic Race Mùa {act_row[0]} hoạt động, hãy chốt sổ trước khi mở mùa mới.")

        if season_no is None or int(season_no) <= 0:
            eff_season = await get_next_race_season_no(db)
        else:
            eff_season = int(season_no)
            dup_cur = await db.execute("SELECT 1 FROM heroic_races WHERE season_no = ? LIMIT 1", (eff_season,))
            if await dup_cur.fetchone() is not None:
                raise ValueError(
                    f"Mùa {eff_season} đã tồn tại — gợi ý tiếp theo là Mùa {await get_next_race_season_no(db)}."
                )

        cur = await db.execute(
            """
            INSERT INTO heroic_races (season_no, heroic_species_id, starts_at, ends_at, max_lap, status)
            VALUES (?, ?, ?, ?, ?, 'ACTIVE')
            """,
            (eff_season, heroic_species_id, ts, ends_at, max_lap),
        )
        race_id = cur.lastrowid
        # Auto-enroll all existing players at Lap 1 Node 1 so the starting grid is populated immediately
        spec1 = get_node_spec(1, 1, max_lap=max_lap)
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
            "season_no": eff_season,
            "heroic_species_id": heroic_species_id,
            "starts_at": ts,
            "ends_at": ends_at,
            "duration_days": dur,
            "max_lap": max_lap,
            "qualify_lap": get_race_qualify_lap(max_lap),
            "milestone_lap": get_race_milestone_lap(max_lap),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def update_active_race_prize(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    race_id: int,
    heroic_species_id: str,
) -> dict[str, Any]:
    """Update the Heroic prize species_id of an ACTIVE Heroic Race cleanly (before settlement)."""
    new_sid = str(heroic_species_id or "").strip().zfill(3)
    sp = catalog.dragons.get(new_sid)
    if sp is None or sp.rarity != "H":
        raise ValueError(f"Mã rồng #{new_sid} không phải Rồng Thần (Heroic) hợp lệ trong Giai đoạn hiện tại.")

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT race_id, season_no, heroic_species_id, status FROM heroic_races WHERE race_id = ?",
            (int(race_id),),
        )
        row = await cur.fetchone()
        if row is None:
            raise ValueError(f"Không tìm thấy mùa Heroic Race #{race_id}.")
        if str(row["status"]) != "ACTIVE":
            raise ValueError("Chỉ có thể đổi rồng giải nhất khi mùa Heroic Race đang diễn ra (ACTIVE).")

        old_sid = str(row["heroic_species_id"])
        await db.execute(
            "UPDATE heroic_races SET heroic_species_id = ? WHERE race_id = ? AND status = 'ACTIVE'",
            (new_sid, int(race_id)),
        )
        await db.execute("COMMIT")
        return {
            "race_id": int(row["race_id"]),
            "season_no": int(row["season_no"]),
            "old_species_id": old_sid,
            "new_species_id": new_sid,
            "new_name_vi": sp.name_vi,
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
    if spec.get("task_type") == "spend_gems":
        return rem
    return max(1, math.ceil(int(spec["skip_gems"]) * rem / target))


def compute_pool_status(spec: dict[str, Any], pool_json: str | None, ts: int) -> tuple[int, int, int]:
    """Return (available, new_last_regen_at, next_regen_in_sec) for a race node's anti-farm pool."""
    pmax = int(spec["pool_max"])
    if spec.get("task_type") == "spend_gems":
        return pmax, ts, 0
    pool = json.loads(pool_json or "{}")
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
        max_lap = int(res.get("max_lap", MAX_RACE_LAP))
        return f"\n🏁 **HEROIC RACE:** CHÚC MỪNG BẠN ĐÃ VỀ ĐÍCH VÒNG {max_lap}!!"
    if res.get("node_completed") or res.get("advanced"):
        nspec = get_node_spec(int(res["lap"]), int(res["node"]), max_lap=res.get("max_lap"))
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


async def record_race_action_in_tx(
    db: aiosqlite.Connection,
    user_id: int,
    task_type: str,
    amount: int = 1,
    ts: int | None = None,
) -> dict[str, Any]:
    """Credit progress toward current Heroic Race node inside an already-open transaction."""
    now_ts = int(ts if ts is not None else time.time())
    rc = await db.execute(
        "SELECT * FROM heroic_races WHERE status = 'ACTIVE' ORDER BY race_id DESC LIMIT 1"
    )
    race = await rc.fetchone()
    if race is None or now_ts > int(race["ends_at"]):
        return {"active": False, "credited": 0}

    race_id = int(race["race_id"])
    max_lap = get_race_max_lap(race)
    row = await _ensure_race_participant_in_tx(db, race_id, user_id, now_ts)
    if row["finished_at"] is not None:
        return {"active": True, "finished": True, "credited": 0, "lap": max_lap, "node": NODES_PER_LAP, "max_lap": max_lap}

    lap, node = int(row["lap"]), int(row["node"])
    spec = get_node_spec(lap, node, max_lap=max_lap)
    if spec["task_type"] != task_type:
        return {"active": True, "credited": 0, "lap": lap, "node": node, "max_lap": max_lap, "expected_task": spec["task_type"]}

    prog = json.loads(row["task_progress_json"] or '{"count":0}')
    avail, last_regen, next_regen_in = compute_pool_status(spec, row["pool_json"], now_ts)

    credited = min(amount, avail, spec["target"] - int(prog.get("count", 0)))
    if credited <= 0:
        return {
            "active": True,
            "credited": 0,
            "pool_empty": avail <= 0,
            "pool_regen_in_sec": next_regen_in,
            "lap": lap,
            "node": node,
            "max_lap": max_lap,
            "progress": int(prog.get("count", 0)),
            "target": spec["target"],
        }

    prev_avail = avail
    new_count = int(prog.get("count", 0)) + credited
    avail -= credited
    if prev_avail >= spec["pool_max"] and avail < spec["pool_max"]:
        last_regen = now_ts

    node_completed = new_count >= spec["target"]
    finished_at = None
    if node_completed:
        next_lap, next_node, finished = _next_step(lap, node, max_lap=max_lap)
        if finished:
            finished_at = now_ts
            prog = {"count": spec["target"]}
            pool = {"available": 0, "last_regen_at": now_ts}
        else:
            lap, node = next_lap, next_node
            nspec = get_node_spec(lap, node, max_lap=max_lap)
            prog = {"count": 0}
            pool = {"available": nspec["pool_max"], "last_regen_at": now_ts}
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
    regen_after = max(1, int(spec["pool_regen_sec"]) - max(0, now_ts - last_regen)) if (not node_completed and avail <= 0) else 0
    return {
        "active": True,
        "credited": credited,
        "node_completed": node_completed,
        "finished": finished_at is not None,
        "pool_empty_after": (not node_completed and avail <= 0),
        "pool_regen_in_sec": regen_after,
        "lap": lap,
        "node": node,
        "max_lap": max_lap,
        "progress": prog["count"],
        "target": get_node_spec(lap, node, max_lap=max_lap)["target"],
    }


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
        res = await record_race_action_in_tx(db, user_id, task_type, amount=amount, ts=ts)
        await db.execute("COMMIT")
        return res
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
        max_lap = get_race_max_lap(race)
        row = await _ensure_race_participant_in_tx(db, race_id, user_id, ts)
        if row["finished_at"] is not None:
            raise ValueError(f"Bạn đã về đích Vòng {max_lap} Chặng {NODES_PER_LAP} rồi!")

        lap, node = int(row["lap"]), int(row["node"])
        spec = get_node_spec(lap, node, max_lap=max_lap)
        cur_prog = json.loads(row["task_progress_json"] or '{"count":0}')
        cost = calc_node_skip_gems(spec, int(cur_prog.get("count", 0)))

        new_gems = await mutate_currency_in_tx(
            db, user_id, "gems", -cost, reason=f"race_skip:{race_id}:L{lap}N{node}", ts=ts, track_gem_spend=False
        )
        next_lap, next_node, finished = _next_step(lap, node, max_lap=max_lap)
        finished_at = ts if finished else None
        if finished:
            prog = {"count": spec["target"]}
            pool = {"available": 0, "last_regen_at": ts}
        else:
            nspec = get_node_spec(next_lap, next_node, max_lap=max_lap)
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
            "max_lap": max_lap,
            "finished": finished,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_race_leaderboard(db: aiosqlite.Connection, race_id: int) -> list[dict[str, Any]]:
    rc = await db.execute("SELECT * FROM heroic_races WHERE race_id = ?", (race_id,))
    race_row = await rc.fetchone()
    max_lap = get_race_max_lap(race_row)
    total_nodes = max_lap * NODES_PER_LAP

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
        spec = get_node_spec(int(r["lap"]), int(r["node"]), max_lap=max_lap)
        cur_cnt = int(prog.get("count", 0))
        p_avail, _, p_next_in = compute_pool_status(spec, r["pool_json"], ts)
        r["progress_count"] = cur_cnt
        r["target_count"] = int(spec["target"])
        r["task_label"] = spec["label_vi"]
        r["skip_gems"] = calc_node_skip_gems(spec, cur_cnt)
        r["pool_available"] = p_avail
        r["pool_regen_in_sec"] = p_next_in
        r["max_lap"] = max_lap
        # Total nodes cleared (0..total_nodes across max_lap laps)
        r["nodes_cleared"] = (
            total_nodes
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
    Idempotently settle Heroic Race and distribute strictly tiered rewards (0 Gems — 100% Fairplay):
    - Top 1 (ONLY 1 winner, Lap >= 5): Exclusive Heroic (H) dragon + 100k Gold + 50k Food + Phoenix & Damage Perks
    - Top 2 (Lap >= 5): 1 random Legendary (L) dragon + 30 Heroic Orbs + 50k Gold + 25k Food + Damage Perk
    - Top 3 (Lap >= 5): 1 random Epic (E) dragon + 20 Joker (L) + 35k Gold + 20k Food
    - Top 4-5 (Lap >= 5): 40 random Legendary Orbs + 25k Gold + 15k Food
    - Participation (Top 6+ or Lap < 5): 25 random Epic Orbs + 15k Gold + 15k Food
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
        max_lap = get_race_max_lap(race)
        qualify_lap = get_race_qualify_lap(max_lap)
        milestone_lap = get_race_milestone_lap(max_lap)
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
            if milestone_lap is not None and lap >= milestone_lap:
                await grant_perk_in_tx(db, uid, "phoenix", 1)
                items.append("perk:phoenixx1")
            if finished:
                await grant_joker_orbs_in_tx(db, uid, "L", 25)
                await grant_joker_orbs_in_tx(db, uid, "M", 15)
                items.extend(["joker:Lx25", "joker:Mx15"])

            # Strictly tiered rank rewards (0 Gems — require Lap >= qualify_lap for Top 1-5)
            if rank == 1 and lap >= qualify_lap:
                items.append(await _deliver_egg_or_orbs_in_tx(db, catalog, uid, heroic_sid, 200, ts))
                await mutate_currency_in_tx(
                    db, uid, "gold", 100_000, f"race_reward:{race_id}", ref_id=f"race_au:{race_id}:{uid}", ts=ts
                )
                await mutate_currency_in_tx(
                    db, uid, "food", 50_000, f"race_reward:{race_id}", ref_id=f"race_f:{race_id}:{uid}", ts=ts
                )
                await grant_perk_in_tx(db, uid, "phoenix", 1)
                await grant_perk_in_tx(db, uid, "damage", 1)
                items.extend(["gold:+100000", "food:+50000", "perk:phoenixx1", "perk:damagex1"])
            elif rank == 2 and lap >= qualify_lap:
                rand_l = rand.choice(legendary_pool)
                items.append(await _deliver_egg_or_orbs_in_tx(db, catalog, uid, rand_l, 120, ts))
                await grant_orbs_in_tx(db, uid, heroic_sid, 30)
                await mutate_currency_in_tx(
                    db, uid, "gold", 50_000, f"race_reward:{race_id}", ref_id=f"race_au:{race_id}:{uid}", ts=ts
                )
                await mutate_currency_in_tx(
                    db, uid, "food", 25_000, f"race_reward:{race_id}", ref_id=f"race_f:{race_id}:{uid}", ts=ts
                )
                await grant_perk_in_tx(db, uid, "damage", 1)
                items.extend([f"orbs:{heroic_sid}x30", "gold:+50000", "food:+25000", "perk:damagex1"])
            elif rank == 3 and lap >= qualify_lap:
                rand_e = rand.choice(epic_pool)
                items.append(await _deliver_egg_or_orbs_in_tx(db, catalog, uid, rand_e, 100, ts))
                await grant_joker_orbs_in_tx(db, uid, "L", 20)
                await mutate_currency_in_tx(
                    db, uid, "gold", 35_000, f"race_reward:{race_id}", ref_id=f"race_au:{race_id}:{uid}", ts=ts
                )
                await mutate_currency_in_tx(
                    db, uid, "food", 20_000, f"race_reward:{race_id}", ref_id=f"race_f:{race_id}:{uid}", ts=ts
                )
                items.extend(["joker:Lx20", "gold:+35000", "food:+20000"])
            elif 4 <= rank <= 5 and lap >= qualify_lap:
                rand_l = rand.choice(legendary_pool)
                await grant_orbs_in_tx(db, uid, rand_l, 40)
                await mutate_currency_in_tx(
                    db, uid, "gold", 25_000, f"race_reward:{race_id}", ref_id=f"race_au:{race_id}:{uid}", ts=ts
                )
                await mutate_currency_in_tx(
                    db, uid, "food", 15_000, f"race_reward:{race_id}", ref_id=f"race_f:{race_id}:{uid}", ts=ts
                )
                items.extend([f"orbs:{rand_l}x40", "gold:+25000", "food:+15000"])
            else:
                rand_e = rand.choice(epic_pool)
                await grant_orbs_in_tx(db, uid, rand_e, 25)
                await mutate_currency_in_tx(
                    db, uid, "gold", 15_000, f"race_reward:{race_id}", ref_id=f"race_au:{race_id}:{uid}", ts=ts
                )
                await mutate_currency_in_tx(
                    db, uid, "food", 15_000, f"race_reward:{race_id}", ref_id=f"race_f:{race_id}:{uid}", ts=ts
                )
                items.extend([f"orbs:{rand_e}x25", "gold:+15000", "food:+15000"])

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
