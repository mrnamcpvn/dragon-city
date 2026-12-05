from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass
from typing import Any

import aiosqlite

from bot.engine.arena_rules import RULES_BY_ID, get_current_week_info
from bot.engine.battle_engine import BattleState, create_battle, run_auto_battle
from bot.engine.catalog import GameCatalog
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.endgame_engine import get_prosperity_combat_gold_mult
from bot.engine.joker_engine import grant_joker_orbs_in_tx
from bot.engine.team_engine import resolve_battle_team

ROGUELIKE_MAZE_ENABLED = False
ROGUELIKE_MAZE_LOCKED_MSG = "🔒 Tính năng **Tháp Mê Cung** đang được tạm khóa để bảo trì & nâng cấp. Hẹn gặp lại bạn sau!"


@dataclass(frozen=True)
class RelicSpec:
    relic_id: str
    emoji: str
    name_vi: str
    description_vi: str


RELIC_SPECS: dict[str, RelicSpec] = {
    "fury_atk": RelicSpec("fury_atk", "🔥", "Huyết Chiến Cuồng Nộ", "Toàn đội +25% ATK cho đến hết lượt leo tháp."),
    "scale_hp": RelicSpec("scale_hp", "🛡️", "Giáp Long Lân", "Toàn đội +25% Max HP và hồi ngay 25% HP."),
    "wind_spd": RelicSpec("wind_spd", "⚡", "Đôi Cánh Phong Thần", "Toàn đội +20 SPD (luôn giành quyền đánh trước)."),
    "vamp_heal": RelicSpec("vamp_heal", "🩸", "Huyết Ấn Tái Tạo", "Hồi 35% Max HP cho toàn đội đang sống sau mỗi tầng thắng."),
    "crystal_shield": RelicSpec("crystal_shield", "💎", "Khiên Tinh Thể", "Bắt đầu mỗi tầng toàn đội nhận Khiên 20% Max HP."),
    "solar_sigil": RelicSpec("solar_sigil", "☀️", "Ấn Thái Dương", "Rồng hệ Lửa / Điện / Ánh Sáng +35% ATK."),
    "ocean_sigil": RelicSpec("ocean_sigil", "❄️", "Ấn Băng Hải", "Rồng hệ Biển / Băng / Tự Nhiên +35% ATK."),
    "void_sigil": RelicSpec("void_sigil", "🌑", "Ấn Hư Không", "Rồng hệ Bóng Tối / Thời Không / Thuần Khiết / Nguyên Thủy +35% ATK."),
    "holy_revive": RelicSpec("holy_revive", "💖", "Thánh Quang Hồi Sinh", "Hồi sinh ngay 1 rồng đã gục về 60% HP (hoặc hồi 50% HP toàn đội)."),
    "vanguard_strike": RelicSpec("vanguard_strike", "⚔️", "Đòn Phủ Đầu", "Rồng Tiên Phong (Slot 1) nhận +40% ATK."),
    "aegis_titan": RelicSpec("aegis_titan", "🛡️", "Thần Hộ Mệnh", "Rồng ra sân đầu mỗi tầng nhận Khiên Titan chặn 100% đòn đầu."),
    "fortune_chest": RelicSpec("fortune_chest", "🍀", "Kho Báu Cổ Đại", "+40% Vàng & Trái Cây từ các tầng vượt qua tiếp theo."),
}

RELIC_IDS: tuple[str, ...] = tuple(RELIC_SPECS.keys())

# Weekly 1-time milestone Joker Orbs (0 Free Gems, 0 Golden Nets, 0 Breed Stones!)
FLOOR_JOKER_MILESTONES: dict[int, tuple[str, int]] = {
    5: ("VR", 5),
    10: ("E", 6),
    15: ("L", 5),
}


def _generate_floor_enemies(catalog: GameCatalog, floor: int, week_id: str) -> list[dict[str, Any]]:
    """Deterministic weekly enemy lineup per floor so all 13 players face the exact same Tower."""
    rng = random.Random(f"roguelike:{week_id}:F{floor}")
    if floor <= 3:
        allowed = ("C", "R")
        lv = min(40, 8 + floor * 3)
        stars = 0
    elif floor <= 6:
        allowed = ("R", "VR")
        lv = min(40, 14 + floor * 2)
        stars = 1 if floor >= 5 else 0
    elif floor <= 10:
        allowed = ("VR", "E", "L") if floor == 10 else ("VR", "E")
        lv = min(40, 20 + floor * 2)
        stars = 2 if floor >= 9 else 1
    else:
        allowed = ("E", "L", "M", "H") if floor % 5 == 0 else ("E", "L")
        lv = min(40, 28 + (floor - 10) * 2)
        stars = min(5, 2 + (floor - 10) // 2)

    pool = [sp for sp in catalog.dragons.values() if sp.rarity in allowed]
    picks = rng.sample(pool, k=min(3, len(pool)))
    return [{"species_id": sp.id, "level": lv, "stars": stars} for sp in picks]


def _apply_relics_to_battle_team(state: BattleState, relics: list[str], team_hp: list[int]) -> None:
    """Apply persistent HP + stacked Roguelike Relic modifiers onto side-1 CombatUnits."""
    atk_mult_all = 1.0 + 0.25 * relics.count("fury_atk")
    hp_mult_all = 1.0 + 0.25 * relics.count("scale_hp")
    spd_add_all = 20 * relics.count("wind_spd")
    shield_pct = 0.20 * relics.count("crystal_shield")
    solar_mult = 1.0 + 0.35 * relics.count("solar_sigil")
    ocean_mult = 1.0 + 0.35 * relics.count("ocean_sigil")
    void_mult = 1.0 + 0.35 * relics.count("void_sigil")
    vanguard_mult = 1.0 + 0.40 * relics.count("vanguard_strike")
    has_aegis = "aegis_titan" in relics

    for idx, u in enumerate(state.p1_team):
        u.max_hp = int(round(u.max_hp * hp_mult_all))
        saved_hp = int(team_hp[idx]) if idx < len(team_hp) else u.max_hp
        u.hp = max(0, min(u.max_hp, saved_hp))
        el_mult = 1.0
        if any(e in ("FL", "EL", "LI") for e in u.elements):
            el_mult *= solar_mult
        if any(e in ("SE", "IC", "NA") for e in u.elements):
            el_mult *= ocean_mult
        if any(e in ("DA", "TI", "PU", "PR") for e in u.elements):
            el_mult *= void_mult
        slot_mult = vanguard_mult if idx == 0 else 1.0
        u.atk = int(round(u.atk * atk_mult_all * el_mult * slot_mult))
        u.spd = u.spd + spd_add_all
        if u.alive and shield_pct > 0:
            u.shield += int(round(u.max_hp * shield_pct))

    # Pick first alive unit as active
    first_alive = next((i for i, u in enumerate(state.p1_team) if u.alive), 0)
    state.p1_active = first_alive
    if has_aegis and state.p1_team[first_alive].alive:
        state.p1_team[first_alive].titan_shield_active = True


async def start_roguelike_run(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Start (or reset) a weekly Roguelike Tower run from Floor 1 using player's 3v3 team."""
    ts = int(now if now is not None else time.time())
    week_id, _ = get_current_week_info(now=ts)
    rule = RULES_BY_ID["open_masters"]
    team_res = await resolve_battle_team(db, catalog, user_id, rule, for_defense=False)
    if not team_res["ok"] or not team_res["team"]:
        raise ValueError("Bạn chưa có rồng nào trong đội hình để vào Tháp Mê Cung!")
    team = team_res["team"]

    # Snapshot team records + starting Max HP
    dummy = create_battle(catalog, rule, "P1", team, "Dummy", team[:1])
    team_hp = [int(u.max_hp) for u in dummy.p1_team]
    team_snap = [
        {
            "dragon_uid": d["dragon_uid"],
            "species_id": d["species_id"],
            "level": int(d["level"]),
            "stars": int(d.get("stars", 0)),
            "is_shiny": bool(d.get("is_shiny", False)),
            "skills": list(d.get("skills") or []),
            "skill_levels": d.get("skill_levels"),
            "kills": int(d.get("kills", 0)),
            "perks": list(d.get("perks") or []),
        }
        for d in team
    ]

    await db.execute("BEGIN IMMEDIATE")
    try:
        await db.execute(
            """
            INSERT INTO roguelike_runs (
                user_id, week_id, current_floor, status, team_json, team_hp_json,
                relics_json, pending_relics_json, total_gold_earned, total_food_earned, updated_at
            )
            VALUES (?, ?, 1, 'ACTIVE', ?, ?, '[]', '[]', 0, 0, ?)
            ON CONFLICT(user_id, week_id) DO UPDATE SET
                current_floor = 1,
                status = 'ACTIVE',
                team_json = excluded.team_json,
                team_hp_json = excluded.team_hp_json,
                relics_json = '[]',
                pending_relics_json = '[]',
                total_gold_earned = 0,
                total_food_earned = 0,
                updated_at = excluded.updated_at
            """,
            (user_id, week_id, json.dumps(team_snap), json.dumps(team_hp), ts),
        )
        await db.execute("COMMIT")
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise

    return await get_roguelike_state(db, catalog, user_id, now=ts)


async def get_roguelike_state(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    week_id, _ = get_current_week_info(now=ts)
    cur = await db.execute(
        "SELECT * FROM roguelike_runs WHERE user_id = ? AND week_id = ?",
        (user_id, week_id),
    )
    row = await cur.fetchone()
    rec_cur = await db.execute(
        "SELECT best_floor, best_floor_rewarded FROM roguelike_weekly_records WHERE week_id = ? AND user_id = ?",
        (week_id, user_id),
    )
    rec = await rec_cur.fetchone()
    best_floor = int(rec["best_floor"]) if rec else 0
    best_rewarded = int(rec["best_floor_rewarded"]) if rec else 0

    if row is None:
        return {
            "has_run": False,
            "week_id": week_id,
            "current_floor": 1,
            "status": "NONE",
            "team": [],
            "team_hp": [],
            "team_max_hp": [],
            "relics": [],
            "pending_relics": [],
            "total_gold_earned": 0,
            "total_food_earned": 0,
            "best_floor_this_week": best_floor,
            "best_floor_rewarded": best_rewarded,
        }

    team = json.loads(row["team_json"])
    team_hp = [int(x) for x in json.loads(row["team_hp_json"])]
    relics = list(json.loads(row["relics_json"]))
    pending = list(json.loads(row["pending_relics_json"]))
    rule = RULES_BY_ID["open_masters"]
    dummy = create_battle(catalog, rule, "P1", team, "Dummy", team[:1])
    _apply_relics_to_battle_team(dummy, relics, team_hp)
    team_max_hp = [int(u.max_hp) for u in dummy.p1_team]

    return {
        "has_run": True,
        "week_id": week_id,
        "current_floor": int(row["current_floor"]),
        "status": str(row["status"]),
        "team": team,
        "team_hp": team_hp,
        "team_max_hp": team_max_hp,
        "relics": relics,
        "pending_relics": pending,
        "total_gold_earned": int(row["total_gold_earned"]),
        "total_food_earned": int(row["total_food_earned"]),
        "best_floor_this_week": best_floor,
        "best_floor_rewarded": best_rewarded,
    }


async def fight_roguelike_floor_auto(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    *,
    now: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Run current Roguelike floor battle, persist surviving HP, grant 1st-time floor rewards & offer 3 Relics."""
    ts = int(now if now is not None else time.time())
    rand = rng or random.Random()
    st = await get_roguelike_state(db, catalog, user_id, now=ts)
    if not st["has_run"]:
        raise ValueError("Bạn chưa bắt đầu lượt leo Tháp tuần này — hãy bấm **Bắt Đầu Leo Tháp**!")
    if st["status"] == "PICK_RELIC":
        raise ValueError("Hãy chọn 1 trong 3 **Thẻ Cổ Vật** trước khi đánh tầng tiếp theo!")
    if st["status"] == "DEFEATED":
        raise ValueError("Đội hình đã toàn diệt ở lượt này — hãy bấm **Leo Lại Từ Tầng 1**!")

    floor = st["current_floor"]
    week_id = st["week_id"]
    pcur = await db.execute("SELECT username FROM players WHERE user_id = ?", (user_id,))
    prow = await pcur.fetchone()
    uname = str(prow["username"] or f"Player {user_id}") if prow else f"Player {user_id}"

    enemies = _generate_floor_enemies(catalog, floor, week_id)
    rule = RULES_BY_ID["open_masters"]
    bstate = create_battle(catalog, rule, uname, st["team"], f"🌀 Tháp Mê Cung — Tầng {floor}", enemies)
    _apply_relics_to_battle_team(bstate, st["relics"], st["team_hp"])
    run_auto_battle(catalog, bstate, rng=rand)

    won = bstate.winner_side == 1
    new_hp = [max(0, int(u.hp)) for u in bstate.p1_team]
    if won and "vamp_heal" in st["relics"]:
        heal_ratio = 0.35 * st["relics"].count("vamp_heal")
        for idx, u in enumerate(bstate.p1_team):
            if new_hp[idx] > 0:
                new_hp[idx] = min(u.max_hp, new_hp[idx] + int(round(u.max_hp * heal_ratio)))

    gold_reward = 0
    food_reward = 0
    joker_reward: tuple[str, int] | None = None
    relic_choices: list[str] = []

    await db.execute("BEGIN IMMEDIATE")
    try:
        rec_cur = await db.execute(
            "SELECT best_floor, best_floor_rewarded FROM roguelike_weekly_records WHERE week_id = ? AND user_id = ?",
            (week_id, user_id),
        )
        rec = await rec_cur.fetchone()
        prev_best = int(rec["best_floor"]) if rec else 0
        prev_rewarded = int(rec["best_floor_rewarded"]) if rec else 0

        if won:
            relic_choices = rand.sample(list(RELIC_IDS), k=3)
            # First-time weekly floor reward only (prevents infinite farm exploit!)
            if floor > prev_rewarded:
                fortune_mult = 1.0 + 0.40 * st["relics"].count("fortune_chest")
                prosp_mult = await get_prosperity_combat_gold_mult(db, user_id, now=ts)
                gold_reward = int(round((800 + floor * 350) * fortune_mult * prosp_mult))
                food_reward = int(round((300 + floor * 140) * fortune_mult))
                await mutate_currency_in_tx(
                    db, user_id, "gold", gold_reward, "roguelike_floor", ref_id=f"rogue:{week_id}:{user_id}:F{floor}:g", ts=ts
                )
                await mutate_currency_in_tx(
                    db, user_id, "food", food_reward, "roguelike_floor", ref_id=f"rogue:{week_id}:{user_id}:F{floor}:f", ts=ts
                )
                if floor in FLOOR_JOKER_MILESTONES:
                    jr, ja = FLOOR_JOKER_MILESTONES[floor]
                    await grant_joker_orbs_in_tx(db, user_id, jr, ja)
                    joker_reward = (jr, ja)
                new_rewarded = floor
            else:
                new_rewarded = prev_rewarded

            new_best = max(prev_best, floor)
            await db.execute(
                """
                INSERT INTO roguelike_weekly_records (week_id, user_id, username, best_floor, best_floor_rewarded, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(week_id, user_id) DO UPDATE SET
                    username = excluded.username,
                    best_floor = MAX(best_floor, excluded.best_floor),
                    best_floor_rewarded = MAX(best_floor_rewarded, excluded.best_floor_rewarded),
                    updated_at = excluded.updated_at
                """,
                (week_id, user_id, uname, new_best, new_rewarded, ts),
            )
            await db.execute(
                """
                UPDATE roguelike_runs
                SET status = 'PICK_RELIC', team_hp_json = ?, pending_relics_json = ?,
                    total_gold_earned = total_gold_earned + ?, total_food_earned = total_food_earned + ?, updated_at = ?
                WHERE user_id = ? AND week_id = ?
                """,
                (json.dumps(new_hp), json.dumps(relic_choices), gold_reward, food_reward, ts, user_id, week_id),
            )
        else:
            await db.execute(
                """
                UPDATE roguelike_runs
                SET status = 'DEFEATED', team_hp_json = ?, pending_relics_json = '[]', updated_at = ?
                WHERE user_id = ? AND week_id = ?
                """,
                (json.dumps(new_hp), ts, user_id, week_id),
            )
        await db.execute("COMMIT")
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise

    return {
        "won": won,
        "floor_cleared": floor if won else 0,
        "floor_attempted": floor,
        "battle_state": bstate,
        "team_hp_after": new_hp,
        "gold_reward": gold_reward,
        "food_reward": food_reward,
        "joker_reward": joker_reward,
        "relic_choices": relic_choices,
    }


async def pick_roguelike_relic(
    db: aiosqlite.Connection,
    user_id: int,
    relic_id: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Select 1 of the 3 offered Relic cards, apply immediate heal/revive effects, and advance to Floor + 1."""
    ts = int(now if now is not None else time.time())
    week_id, _ = get_current_week_info(now=ts)
    if relic_id not in RELIC_SPECS:
        raise ValueError(f"Thẻ Cổ Vật không hợp lệ: {relic_id}")

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT * FROM roguelike_runs WHERE user_id = ? AND week_id = ?",
            (user_id, week_id),
        )
        row = await cur.fetchone()
        if row is None or str(row["status"]) != "PICK_RELIC":
            raise ValueError("Hiện không ở bước chọn Thẻ Cổ Vật!")
        pending = list(json.loads(row["pending_relics_json"]))
        if relic_id not in pending:
            raise ValueError("Thẻ Cổ Vật này không nằm trong 3 lựa chọn hiện tại!")

        relics = list(json.loads(row["relics_json"]))
        team_hp = [int(x) for x in json.loads(row["team_hp_json"])]
        relics.append(relic_id)

        # Immediate heal / revive effects
        if relic_id == "scale_hp":
            team_hp = [int(round(hp * 1.25)) if hp > 0 else 0 for hp in team_hp]
        elif relic_id == "holy_revive":
            ko_idx = next((i for i, hp in enumerate(team_hp) if hp <= 0), None)
            if ko_idx is not None:
                ref_hp = max([hp for hp in team_hp if hp > 0] or [4000])
                team_hp[ko_idx] = max(1500, int(round(ref_hp * 0.70)))
            else:
                team_hp = [int(round(hp * 1.50)) for hp in team_hp]

        next_floor = int(row["current_floor"]) + 1
        await db.execute(
            """
            UPDATE roguelike_runs
            SET current_floor = ?, status = 'ACTIVE', relics_json = ?,
                team_hp_json = ?, pending_relics_json = '[]', updated_at = ?
            WHERE user_id = ? AND week_id = ?
            """,
            (next_floor, json.dumps(relics), json.dumps(team_hp), ts, user_id, week_id),
        )
        await db.execute("COMMIT")
        return {
            "current_floor": next_floor,
            "relic_picked": RELIC_SPECS[relic_id],
            "relics": relics,
            "team_hp": team_hp,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_roguelike_leaderboard(
    db: aiosqlite.Connection,
    now: int | None = None,
    limit: int = 13,
) -> list[dict[str, Any]]:
    ts = int(now if now is not None else time.time())
    week_id, _ = get_current_week_info(now=ts)
    cur = await db.execute(
        """
        SELECT user_id, username, best_floor
        FROM roguelike_weekly_records
        WHERE week_id = ? AND best_floor > 0
        ORDER BY best_floor DESC, updated_at ASC
        LIMIT ?
        """,
        (week_id, limit),
    )
    return [dict(r) for r in await cur.fetchall()]
