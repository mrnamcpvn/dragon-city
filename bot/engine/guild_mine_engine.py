from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Any

import aiosqlite

from bot.engine.alliance_engine import ALLIANCES_BY_ID, ensure_alliances_and_cycle
from bot.engine.alliance_roles import ensure_alliance_leaders
from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import run_bo3_arena_battle
from bot.engine.catalog import GameCatalog
from bot.engine.dragon_engine import calc_dragon_power, list_player_dragons
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.guild_tech_engine import (
    append_guild_log_in_tx,
    get_player_guild_bonuses,
    vn_day_key,
)
from bot.engine.team_engine import resolve_arena_bo3_squads

MAX_GARRISON_SLOTS = 2
MINE_DAILY_ATTACKS = 3
MINE_CAPTURE_SHIELD_SEC = 45 * 60      # 45-minute protection shield after capture
MINE_MAX_ACCRUAL_SEC = 12 * 3600       # Max 12 hours of uncollected yield
MINE_MIN_CLAIM_SEC = 60                # At least 1 minute of accrual before claiming
GARRISON_DEFENDER_BONUS_PCT = 0.20     # +20% personal yield while garrisoned in a mine
GUARDIAN_AURA_MINE_BONUS_PCT = 0.10    # +10% mine yield while Guild Guardian 24h aura is active

# Capture & battle victory rewards (STRICT 0 GEMS!)
MINE_SIEGE_WIN_COINS = 35
MINE_SIEGE_WIN_GOLD = 25_000
MINE_CAPTURE_BONUS_COINS = 45
MINE_CAPTURE_BONUS_GOLD = 35_000
MINE_CAPTURE_GUILD_FUND = 150
MINE_CAPTURE_BOSS_ENERGY = 40
MINE_CAPTURE_GUILD_XP = 40


@dataclass(frozen=True)
class MineSpec:
    mine_id: str
    name_vi: str
    emoji: str
    theme_color: str
    desc_vi: str
    gold_per_hour: int
    food_per_hour: int
    fund_per_hour: int
    guardian_species: tuple[str, str, str]


MINE_SPECS: tuple[MineSpec, ...] = (
    MineSpec(
        mine_id="gold_vein",
        name_vi="Mỏ Hoàng Kim Đại Mạch",
        emoji="🪙",
        theme_color="#facc15",
        desc_vi="Mỏ quặng vàng thuần khiết — cung cấp sản lượng Vàng liên tục theo giờ cho toàn Bang chiếm giữ.",
        gold_per_hour=15_000,
        food_per_hour=0,
        fund_per_hour=0,
        guardian_species=("009", "012", "018"),
    ),
    MineSpec(
        mine_id="food_valley",
        name_vi="Thung Lũng Linh Quả",
        emoji="🍖",
        theme_color="#34d399",
        desc_vi="Vườn cổ thụ linh quả — sản xuất Trái Cây dồi dào mỗi giờ để nuôi Rồng Trụ Cột.",
        gold_per_hour=0,
        food_per_hour=6_500,
        fund_per_hour=0,
        guardian_species=("011", "015", "020"),
    ),
    MineSpec(
        mine_id="crystal_spire",
        name_vi="Mạch Tinh Thể Bang Hội",
        emoji="🔮",
        theme_color="#c084fc",
        desc_vi="Mạch tinh thể cổ đại — vừa sản xuất Vàng & Trái Cây, vừa bơm Quỹ Bang nâng Kỹ Năng Bang!",
        gold_per_hour=8_000,
        food_per_hour=3_500,
        fund_per_hour=15,
        guardian_species=("016", "021", "025"),
    ),
)
MINES_BY_ID: dict[str, MineSpec] = {m.mine_id: m for m in MINE_SPECS}


async def ensure_guild_mines(db: aiosqlite.Connection) -> None:
    await db.execute("BEGIN IMMEDIATE")
    try:
        for m in MINE_SPECS:
            await db.execute(
                """
                INSERT OR IGNORE INTO guild_mines (mine_id, owner_alliance_id, captured_at, shield_until, total_captures)
                VALUES (?, NULL, 0, 0, 0)
                """,
                (m.mine_id,),
            )
        await db.execute("COMMIT")
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


def _calc_mine_pending(
    spec: MineSpec,
    elapsed_sec: int,
    *,
    is_defending: bool,
    econ_mine_bonus: float,
    aura_active: bool,
) -> tuple[int, int, int, float]:
    clamped = max(0, min(MINE_MAX_ACCRUAL_SEC, int(elapsed_sec)))
    if clamped < MINE_MIN_CLAIM_SEC:
        return 0, 0, 0, 1.0
    hours = clamped / 3600.0
    mult = (
        1.0
        + max(0.0, float(econ_mine_bonus))
        + (GARRISON_DEFENDER_BONUS_PCT if is_defending else 0.0)
        + (GUARDIAN_AURA_MINE_BONUS_PCT if aura_active else 0.0)
    )
    gold = int(round(spec.gold_per_hour * hours * mult)) if spec.gold_per_hour > 0 else 0
    food = int(round(spec.food_per_hour * hours * mult)) if spec.food_per_hour > 0 else 0
    fund = int(round(spec.fund_per_hour * hours)) if spec.fund_per_hour > 0 else 0
    return gold, food, fund, round(mult, 3)


def _build_neutral_guardian_bo3_squads(
    catalog: GameCatalog,
    spec: MineSpec,
    attacker_squads: list[list[dict[str, Any]]],
) -> list[list[dict[str, Any]]]:
    """Build fair Bo3 neutral mine guardian squads (~62% power of each non-empty attacker squad)."""
    out: list[list[dict[str, Any]]] = []
    for sq_idx, sq in enumerate(attacker_squads[:3]):
        if not sq:
            out.append([])
            continue
        avg_lv = int(round(sum(int(d.get("level", 10)) for d in sq) / max(1, len(sq))))
        g_lv = max(6, min(36, int(round(avg_lv * 0.62))))
        team_size = max(1, min(3, len(sq)))
        rot = spec.guardian_species[sq_idx % len(spec.guardian_species) :] + spec.guardian_species[: sq_idx % len(spec.guardian_species)]
        squad_units = []
        for sid in rot[:team_size]:
            sp_id = sid if sid in catalog.dragons else "001"
            squad_units.append(
                {
                    "species_id": sp_id,
                    "level": g_lv,
                    "stars": 0,
                    "stat_scale": 0.62,
                }
            )
        out.append(squad_units)
    while len(out) < 3:
        out.append([])
    return out


async def get_guild_mines_snapshot(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Load all 3 contested mines, their garrisons, shield timers, and player's claimable yields."""
    ts = int(now if now is not None else time.time())
    day_key = vn_day_key(ts)
    await ensure_alliances_and_cycle(db, now=ts)
    await ensure_alliance_leaders(db, now=ts)
    await ensure_guild_mines(db)

    mcur = await db.execute("SELECT alliance_id, joined_at FROM alliance_members WHERE user_id = ?", (user_id,))
    mrow = await mcur.fetchone()
    my_aid = str(mrow["alliance_id"]) if mrow else None
    my_joined_at = int(mrow["joined_at"]) if mrow else ts

    bonuses = await get_player_guild_bonuses(db, user_id)
    econ_mine_bonus = float(bonuses.get("mine_bonus_pct", 0.0) or 0.0)

    aura_active = False
    my_guild_member_count = 0
    if my_aid:
        acur = await db.execute("SELECT boss_aura_until FROM alliance_meta WHERE alliance_id = ?", (my_aid,))
        arow = await acur.fetchone()
        aura_active = bool(arow and int(arow["boss_aura_until"] or 0) > ts)
        mc_cur = await db.execute("SELECT COUNT(*) FROM alliance_members WHERE alliance_id = ?", (my_aid,))
        my_guild_member_count = int((await mc_cur.fetchone())[0] or 0)

    atk_cur = await db.execute(
        "SELECT attacks_used FROM guild_mine_attacks WHERE user_id = ? AND day_key = ?",
        (user_id, day_key),
    )
    atk_row = await atk_cur.fetchone()
    attacks_used = int(atk_row["attacks_used"]) if atk_row else 0
    attacks_left = max(0, MINE_DAILY_ATTACKS - attacks_used)

    # Load all mine rows
    mines_cur = await db.execute("SELECT * FROM guild_mines")
    mine_rows = {str(r["mine_id"]): dict(r) for r in await mines_cur.fetchall()}

    # Load all garrisons with player usernames
    gar_cur = await db.execute(
        """
        SELECT g.mine_id, g.slot_index, g.user_id, g.alliance_id, g.deployed_at, p.username, p.arena_elo
        FROM guild_mine_garrisons g
        JOIN players p ON p.user_id = g.user_id
        ORDER BY g.mine_id ASC, g.slot_index ASC
        """
    )
    gar_rows = [dict(r) for r in await gar_cur.fetchall()]

    # Compute top-3 CP for garrisoned players
    garrison_by_mine: dict[str, list[dict[str, Any]]] = {m.mine_id: [] for m in MINE_SPECS}
    my_garrison_mine_id: str | None = None
    for g in gar_rows:
        guid = int(g["user_id"])
        if guid == user_id:
            my_garrison_mine_id = str(g["mine_id"])
        dragons = await list_player_dragons(db, catalog, guid)
        top3_cp = sum(sorted((calc_dragon_power(d["stats"], crit_pct=d.get("crit_pct", 0.0)) for d in dragons), reverse=True)[:3])
        garrison_by_mine.setdefault(str(g["mine_id"]), []).append(
            {
                "slot_index": int(g["slot_index"]),
                "user_id": guid,
                "username": g["username"] or f"Player {guid}",
                "alliance_id": str(g["alliance_id"]),
                "arena_elo": int(g["arena_elo"] or 1000),
                "top3_cp": top3_cp,
                "deployed_at": int(g["deployed_at"]),
                "is_me": guid == user_id,
            }
        )

    # Load player's last claim timestamps
    cl_cur = await db.execute("SELECT mine_id, last_claimed_at FROM guild_mine_claims WHERE user_id = ?", (user_id,))
    claim_map = {str(r["mine_id"]): int(r["last_claimed_at"]) for r in await cl_cur.fetchall()}

    mines_out: list[dict[str, Any]] = []
    total_pending_gold = 0
    total_pending_food = 0
    total_pending_fund = 0

    for spec in MINE_SPECS:
        mr = mine_rows[spec.mine_id]
        owner_aid = str(mr["owner_alliance_id"]) if mr["owner_alliance_id"] else None
        owner_def = ALLIANCES_BY_ID.get(owner_aid) if owner_aid else None
        captured_at = int(mr["captured_at"] or 0)
        shield_until = int(mr["shield_until"] or 0)
        shield_left = max(0, shield_until - ts)
        garrisons = garrison_by_mine.get(spec.mine_id, [])
        is_mine_owned = bool(my_aid and owner_aid == my_aid)
        is_me_defending = my_garrison_mine_id == spec.mine_id

        pending_gold = 0
        pending_food = 0
        pending_fund = 0
        elapsed_sec = 0
        yield_mult = 1.0
        if is_mine_owned and captured_at > 0:
            anchor = max(captured_at, my_joined_at, claim_map.get(spec.mine_id, 0))
            elapsed_sec = max(0, min(MINE_MAX_ACCRUAL_SEC, ts - anchor))
            pending_gold, pending_food, pending_fund, yield_mult = _calc_mine_pending(
                spec,
                elapsed_sec,
                is_defending=is_me_defending,
                econ_mine_bonus=econ_mine_bonus,
                aura_active=aura_active,
            )
            total_pending_gold += pending_gold
            total_pending_food += pending_food
            total_pending_fund += pending_fund

        can_deploy = bool(
            is_mine_owned
            and not is_me_defending
            and my_garrison_mine_id is None
            and len(garrisons) < MAX_GARRISON_SLOTS
        )
        last_breaker_id = int(mr["last_breaker_id"]) if mr.get("last_breaker_id") is not None else None
        blocked_by_coop = bool(
            my_aid
            and not is_mine_owned
            and len(garrisons) > 0
            and my_guild_member_count >= 2
            and last_breaker_id == user_id
        )
        can_attack = bool(
            my_aid
            and not is_mine_owned
            and shield_left <= 0
            and attacks_left > 0
            and not blocked_by_coop
        )

        mines_out.append(
            {
                "mine_id": spec.mine_id,
                "name_vi": spec.name_vi,
                "emoji": spec.emoji,
                "theme_color": spec.theme_color,
                "desc_vi": spec.desc_vi,
                "gold_per_hour": spec.gold_per_hour,
                "food_per_hour": spec.food_per_hour,
                "fund_per_hour": spec.fund_per_hour,
                "owner_alliance_id": owner_aid,
                "owner_name_vi": owner_def.name_vi if owner_def else "Vô Chủ (Hộ Vệ Hoang Dã)",
                "owner_emoji": owner_def.emoji if owner_def else "🏔️",
                "is_owned_by_my_guild": is_mine_owned,
                "captured_at": captured_at,
                "shield_remaining_sec": shield_left,
                "total_captures": int(mr["total_captures"] or 0),
                "garrisons": garrisons,
                "max_garrison_slots": MAX_GARRISON_SLOTS,
                "is_me_defending": is_me_defending,
                "can_deploy": can_deploy,
                "can_attack": can_attack,
                "blocked_by_coop": blocked_by_coop,
                "pending_gold": pending_gold,
                "pending_food": pending_food,
                "pending_fund": pending_fund,
                "accrual_sec": elapsed_sec,
                "max_accrual_sec": MINE_MAX_ACCRUAL_SEC,
                "yield_mult": yield_mult,
            }
        )

    return {
        "day_key": day_key,
        "my_alliance_id": my_aid,
        "my_garrison_mine_id": my_garrison_mine_id,
        "attacks_used": attacks_used,
        "attacks_max": MINE_DAILY_ATTACKS,
        "attacks_left": attacks_left,
        "econ_mine_bonus_pct": int(round(econ_mine_bonus * 100)),
        "aura_active": aura_active,
        "aura_bonus_pct": int(round(GUARDIAN_AURA_MINE_BONUS_PCT * 100)) if aura_active else 0,
        "total_pending_gold": total_pending_gold,
        "total_pending_food": total_pending_food,
        "total_pending_fund": total_pending_fund,
        "can_claim_any": (total_pending_gold + total_pending_food + total_pending_fund) > 0,
        "mines": mines_out,
    }


async def deploy_mine_garrison(
    db: aiosqlite.Connection,
    user_id: int,
    mine_id: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Deploy the player's defense team into an owned Guild Mine (strictly max 1 mine per player!)."""
    mid = str(mine_id or "").strip()
    spec = MINES_BY_ID.get(mid)
    if spec is None:
        raise ValueError("Mỏ Khoáng không tồn tại.")

    ts = int(now if now is not None else time.time())
    await ensure_guild_mines(db)

    await db.execute("BEGIN IMMEDIATE")
    try:
        mcur = await db.execute("SELECT alliance_id FROM alliance_members WHERE user_id = ?", (user_id,))
        mrow = await mcur.fetchone()
        if mrow is None:
            raise ValueError("Bạn cần gia nhập Bang Hội để đóng quân thủ mỏ!")
        aid = str(mrow["alliance_id"])

        mine_cur = await db.execute("SELECT owner_alliance_id FROM guild_mines WHERE mine_id = ?", (mid,))
        mine_row = await mine_cur.fetchone()
        if mine_row is None or str(mine_row["owner_alliance_id"] or "") != aid:
            raise ValueError(f"Bang của bạn hiện chưa chiếm giữ {spec.emoji} **{spec.name_vi}**!")

        cur_g = await db.execute("SELECT mine_id FROM guild_mine_garrisons WHERE user_id = ?", (user_id,))
        existing_g = await cur_g.fetchone()
        if existing_g is not None:
            old_spec = MINES_BY_ID.get(str(existing_g["mine_id"]))
            old_name = old_spec.name_vi if old_spec else str(existing_g["mine_id"])
            raise ValueError(
                f"⚖️ Luật chống ôm mỏ: Mỗi thành viên chỉ được thủ tối đa **1 Mỏ Khoáng**! Bạn đang đóng quân tại **{old_name}** — hãy Rút Quân trước khi đổi mỏ."
            )

        slots_cur = await db.execute(
            "SELECT slot_index FROM guild_mine_garrisons WHERE mine_id = ? ORDER BY slot_index ASC",
            (mid,),
        )
        taken = {int(r["slot_index"]) for r in await slots_cur.fetchall()}
        free_slot = next((s for s in range(1, MAX_GARRISON_SLOTS + 1) if s not in taken), None)
        if free_slot is None:
            raise ValueError(f"{spec.emoji} **{spec.name_vi}** đã đủ {MAX_GARRISON_SLOTS}/{MAX_GARRISON_SLOTS} tướng thủ mỏ!")

        await db.execute(
            """
            INSERT INTO guild_mine_garrisons (mine_id, slot_index, user_id, alliance_id, deployed_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (mid, free_slot, user_id, aid, ts),
        )
        ucur = await db.execute("SELECT username FROM players WHERE user_id = ?", (user_id,))
        urow = await ucur.fetchone()
        uname = urow["username"] if urow else f"Player {user_id}"
        await append_guild_log_in_tx(
            db,
            aid,
            "mine",
            f"🛡️ {uname} đóng quân Thủ Mỏ tại {spec.emoji} {spec.name_vi} (Ô #{free_slot}, +20% sản lượng cá nhân).",
            actor_id=user_id,
            ts=ts,
        )
        await db.execute("COMMIT")
        return {
            "mine_id": mid,
            "mine_name": spec.name_vi,
            "slot_index": free_slot,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def withdraw_mine_garrison(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Withdraw the player from whichever mine they are currently defending."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT mine_id, alliance_id FROM guild_mine_garrisons WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        if row is None:
            raise ValueError("Bạn hiện chưa đóng quân thủ Mỏ Khoáng nào.")
        mid = str(row["mine_id"])
        aid = str(row["alliance_id"])
        spec = MINES_BY_ID.get(mid)
        await db.execute("DELETE FROM guild_mine_garrisons WHERE user_id = ?", (user_id,))
        ucur = await db.execute("SELECT username FROM players WHERE user_id = ?", (user_id,))
        urow = await ucur.fetchone()
        uname = urow["username"] if urow else f"Player {user_id}"
        await append_guild_log_in_tx(
            db,
            aid,
            "mine",
            f"🚶 {uname} rút quân khỏi {spec.emoji if spec else '⛏️'} {spec.name_vi if spec else mid}.",
            actor_id=user_id,
            ts=ts,
        )
        await db.execute("COMMIT")
        return {"mine_id": mid, "mine_name": spec.name_vi if spec else mid}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def prepare_guild_mine_siege(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    attacker_id: int,
    mine_id: str,
    target_slot: int | None = None,
    squad_order: list[int] | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Validate and assemble Bo3 attacker & defender squads for a Guild Mine Siege (auto or interactive TCG).
    - Uses full 3-Squad Bo3 (`/doihinh`, rule `open_masters`) for both Attacker & Garrison Defender!
    - Supports explicit `target_slot` (1 or 2) to challenge a specific enemy defender!
    """
    mid = str(mine_id or "").strip()
    spec = MINES_BY_ID.get(mid)
    if spec is None:
        raise ValueError("Mỏ Khoáng không tồn tại.")

    ts = int(now if now is not None else time.time())
    day_key = vn_day_key(ts)
    await ensure_alliances_and_cycle(db, now=ts)
    await ensure_alliance_leaders(db, now=ts)
    await ensure_guild_mines(db)

    mcur = await db.execute("SELECT alliance_id FROM alliance_members WHERE user_id = ?", (attacker_id,))
    mrow = await mcur.fetchone()
    if mrow is None:
        raise ValueError("Bạn cần gia nhập Bang Hội để tham gia tranh đoạt Mỏ Khoáng!")
    my_aid = str(mrow["alliance_id"])

    mine_cur = await db.execute("SELECT * FROM guild_mines WHERE mine_id = ?", (mid,))
    mine_row = dict(await mine_cur.fetchone())
    old_owner_aid = str(mine_row["owner_alliance_id"]) if mine_row["owner_alliance_id"] else None
    if old_owner_aid == my_aid:
        raise ValueError(f"{spec.emoji} **{spec.name_vi}** đang thuộc quyền kiểm soát của Bang bạn!")
    shield_left = max(0, int(mine_row["shield_until"] or 0) - ts)
    if shield_left > 0:
        mins = max(1, (shield_left + 59) // 60)
        raise ValueError(f"🛡️ {spec.emoji} **{spec.name_vi}** đang có Khiên Bảo Vệ (còn **~{mins} phút** nữa mới có thể công chiếm)!")

    atk_cur = await db.execute(
        "SELECT attacks_used FROM guild_mine_attacks WHERE user_id = ? AND day_key = ?",
        (attacker_id, day_key),
    )
    atk_row = await atk_cur.fetchone()
    if (int(atk_row["attacks_used"]) if atk_row else 0) >= MINE_DAILY_ATTACKS:
        raise ValueError(f"⚔️ Bạn đã dùng hết **{MINE_DAILY_ATTACKS}/{MINE_DAILY_ATTACKS}** lượt Công Mỏ hôm nay!")

    rule = RULES_BY_ID["open_masters"]
    p1_res = await resolve_arena_bo3_squads(
        db, catalog, attacker_id, rule, for_defense=False, squad_order=squad_order
    )
    p1_squads: list[list[dict[str, Any]]] = p1_res.get("squads") or [[], [], []]
    if not p1_res.get("ok") or not any(p1_squads):
        raise ValueError(str(p1_res.get("error") or "Bạn chưa có đội hình Rồng Bo3 để xuất chiến Công Mỏ!"))

    ucur = await db.execute("SELECT username FROM players WHERE user_id = ?", (attacker_id,))
    urow = await ucur.fetchone()
    attacker_name = urow["username"] if urow else f"Player {attacker_id}"

    gcur = await db.execute(
        """
        SELECT g.slot_index, g.user_id, p.username
        FROM guild_mine_garrisons g
        JOIN players p ON p.user_id = g.user_id
        WHERE g.mine_id = ?
        ORDER BY g.slot_index ASC
        """,
        (mid,),
    )
    garrisons = [dict(r) for r in await gcur.fetchall()]

    # Enforce 2-player guild coordination: 1 player can only break at most 1 garrison slot per capture wave
    # when the mine still has remaining defender(s) and the attacker's guild has >= 2 members!
    if garrisons:
        last_breaker = int(mine_row["last_breaker_id"]) if mine_row.get("last_breaker_id") is not None else None
        if last_breaker == attacker_id:
            mc_cur = await db.execute("SELECT COUNT(*) FROM alliance_members WHERE alliance_id = ?", (my_aid,))
            guild_members_cnt = int((await mc_cur.fetchone())[0] or 0)
            if guild_members_cnt >= 2:
                raise ValueError(
                    f"🤝 **Luật Phối Hợp Bang:** Bạn vừa đánh bật 1 tướng thủ tại {spec.emoji} **{spec.name_vi}**! "
                    "Hãy kêu gọi **1 đồng đội khác trong Bang** hạ nốt chốt còn lại để chiếm mỏ nhé!"
                )

    chosen_def: dict[str, Any] | None = None
    if garrisons:
        if target_slot is not None:
            chosen_def = next((g for g in garrisons if int(g["slot_index"]) == int(target_slot)), None)
            if chosen_def is None:
                raise ValueError(f"Ô Thủ Mỏ #{target_slot} hiện đang trống hoặc vừa bị đồng đội bạn đánh hạ — hãy làm mới danh sách!")
        else:
            chosen_def = garrisons[0]

    defender_id: int | None = None
    defender_slot: int | None = None
    if chosen_def is not None:
        defender_id = int(chosen_def["user_id"])
        defender_slot = int(chosen_def["slot_index"])
        defender_name = chosen_def["username"] or f"Player {defender_id}"
        p2_res = await resolve_arena_bo3_squads(db, catalog, defender_id, rule, for_defense=True)
        p2_squads = p2_res.get("squads") or [[], [], []]
        if not p2_res.get("ok") or not any(p2_squads):
            p2_squads = _build_neutral_guardian_bo3_squads(catalog, spec, p1_squads)
    else:
        defender_name = f"Hộ Vệ {spec.name_vi}"
        p2_squads = _build_neutral_guardian_bo3_squads(catalog, spec, p1_squads)

    return {
        "mine_id": mid,
        "spec": spec,
        "my_aid": my_aid,
        "old_owner_aid": old_owner_aid,
        "rule": rule,
        "attacker_id": attacker_id,
        "attacker_name": attacker_name,
        "p1_squads": p1_squads,
        "defender_id": defender_id,
        "defender_slot": defender_slot,
        "defender_name": defender_name,
        "p2_squads": p2_squads,
        "garrisons_count": len(garrisons),
        "ts": ts,
    }


async def consume_mine_attack_attempt(
    db: aiosqlite.Connection,
    attacker_id: int,
    mine_id: str,
    my_aid: str,
    now: int | None = None,
) -> int:
    """Atomically verify shield/ownership & consume 1 daily mine attack attempt (used when starting interactive TCG)."""
    ts = int(now if now is not None else time.time())
    day_key = vn_day_key(ts)
    await db.execute("BEGIN IMMEDIATE")
    try:
        m2 = await db.execute("SELECT owner_alliance_id, shield_until FROM guild_mines WHERE mine_id = ?", (mine_id,))
        m2r = await m2.fetchone()
        if m2r is None:
            raise ValueError("Mỏ Khoáng không tồn tại.")
        if str(m2r["owner_alliance_id"] or "") == my_aid:
            raise ValueError("Mỏ Khoáng này vừa được đồng đội của bạn chiếm thành công!")
        if int(m2r["shield_until"] or 0) > ts:
            raise ValueError("Mỏ Khoáng vừa kích hoạt Khiên Bảo Vệ 45 phút!")

        a2 = await db.execute(
            "SELECT attacks_used FROM guild_mine_attacks WHERE user_id = ? AND day_key = ?",
            (attacker_id, day_key),
        )
        a2r = await a2.fetchone()
        used_now = int(a2r["attacks_used"]) if a2r else 0
        if used_now >= MINE_DAILY_ATTACKS:
            raise ValueError(f"Bạn đã dùng hết {MINE_DAILY_ATTACKS}/{MINE_DAILY_ATTACKS} lượt Công Mỏ hôm nay!")

        await db.execute(
            """
            INSERT INTO guild_mine_attacks (user_id, day_key, attacks_used, updated_at)
            VALUES (?, ?, 1, ?)
            ON CONFLICT(user_id, day_key) DO UPDATE SET
                attacks_used = attacks_used + 1,
                updated_at = excluded.updated_at
            """,
            (attacker_id, day_key, ts),
        )
        await db.execute("COMMIT")
        return max(0, MINE_DAILY_ATTACKS - (used_now + 1))
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def settle_guild_mine_siege(
    db: aiosqlite.Connection,
    *,
    attacker_id: int,
    attacker_name: str,
    my_aid: str,
    mine_id: str,
    won: bool,
    defender_id: int | None,
    defender_slot: int | None,
    defender_name: str,
    old_owner_aid: str | None,
    p1_wins: int,
    p2_wins: int,
    consume_attempt: bool = True,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Atomically settle a completed Bo3 Guild Mine Siege (auto or interactive TCG):
    - If attacker WINS: knocks out targeted garrison defender; if 0 defenders remain, flips mine & activates 45m shield.
    - If attacker LOSES: defender stays intact (full HP on next challenge — no persistent chip damage).
    """
    spec = MINES_BY_ID[mine_id]
    ts = int(now if now is not None else time.time())
    day_key = vn_day_key(ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        m2 = await db.execute(
            "SELECT owner_alliance_id, shield_until, last_breaker_id FROM guild_mines WHERE mine_id = ?",
            (mine_id,),
        )
        m2r = await m2.fetchone()
        cur_owner_aid = str(m2r["owner_alliance_id"]) if (m2r and m2r["owner_alliance_id"]) else None
        shield_until_cur = int(m2r["shield_until"] or 0) if m2r else 0
        prev_breaker_id = int(m2r["last_breaker_id"]) if (m2r and m2r["last_breaker_id"] is not None) else None

        if consume_attempt:
            if cur_owner_aid == my_aid:
                raise ValueError("Mỏ Khoáng này vừa được đồng đội của bạn chiếm thành công!")
            if shield_until_cur > ts:
                raise ValueError("Mỏ Khoáng vừa kích hoạt Khiên Bảo Vệ 45 phút!")
            a2 = await db.execute(
                "SELECT attacks_used FROM guild_mine_attacks WHERE user_id = ? AND day_key = ?",
                (attacker_id, day_key),
            )
            a2r = await a2.fetchone()
            used_now = int(a2r["attacks_used"]) if a2r else 0
            if used_now >= MINE_DAILY_ATTACKS:
                raise ValueError(f"Bạn đã dùng hết {MINE_DAILY_ATTACKS}/{MINE_DAILY_ATTACKS} lượt Công Mỏ hôm nay!")
            await db.execute(
                """
                INSERT INTO guild_mine_attacks (user_id, day_key, attacks_used, updated_at)
                VALUES (?, ?, 1, ?)
                ON CONFLICT(user_id, day_key) DO UPDATE SET
                    attacks_used = attacks_used + 1,
                    updated_at = excluded.updated_at
                """,
                (attacker_id, day_key, ts),
            )
            attacks_left = max(0, MINE_DAILY_ATTACKS - (used_now + 1))
        else:
            a2 = await db.execute(
                "SELECT attacks_used FROM guild_mine_attacks WHERE user_id = ? AND day_key = ?",
                (attacker_id, day_key),
            )
            a2r = await a2.fetchone()
            attacks_left = max(0, MINE_DAILY_ATTACKS - (int(a2r["attacks_used"]) if a2r else 0))

        captured = False
        auto_garrisoned = False
        coins_gained = 0
        gold_gained = 0
        rcur0 = await db.execute("SELECT COUNT(*) FROM guild_mine_garrisons WHERE mine_id = ?", (mine_id,))
        remaining_defenders = int((await rcur0.fetchone())[0] or 0)

        already_flipped = (cur_owner_aid == my_aid) or (shield_until_cur > ts)
        score_txt = f"Bo3 {p1_wins}-{p2_wins}"
        slot_tag = f" (Ô #{defender_slot})" if defender_slot else ""

        if won and not already_flipped:
            if defender_id is not None:
                await db.execute(
                    "DELETE FROM guild_mine_garrisons WHERE mine_id = ? AND user_id = ?",
                    (mine_id, defender_id),
                )
            rcur = await db.execute("SELECT COUNT(*) FROM guild_mine_garrisons WHERE mine_id = ?", (mine_id,))
            remaining_defenders = int((await rcur.fetchone())[0] or 0)

            coins_gained = MINE_SIEGE_WIN_COINS
            gold_gained = MINE_SIEGE_WIN_GOLD

            if remaining_defenders == 0:
                captured = True
                coins_gained += MINE_CAPTURE_BONUS_COINS
                gold_gained += MINE_CAPTURE_BONUS_GOLD
                shield_until = ts + MINE_CAPTURE_SHIELD_SEC
                await db.execute(
                    """
                    UPDATE guild_mines
                    SET owner_alliance_id = ?, captured_at = ?, shield_until = ?, total_captures = total_captures + 1, last_breaker_id = NULL
                    WHERE mine_id = ?
                    """,
                    (my_aid, ts, shield_until, mine_id),
                )
                chk_g = await db.execute("SELECT 1 FROM guild_mine_garrisons WHERE user_id = ?", (attacker_id,))
                if (await chk_g.fetchone()) is None:
                    await db.execute(
                        """
                        INSERT INTO guild_mine_garrisons (mine_id, slot_index, user_id, alliance_id, deployed_at)
                        VALUES (?, 1, ?, ?, ?)
                        """,
                        (mine_id, attacker_id, my_aid, ts),
                    )
                    auto_garrisoned = True
                # If a teammate broke the first defender in this wave and has no garrison yet, auto-place them in Slot #2!
                if prev_breaker_id is not None and prev_breaker_id != attacker_id:
                    pb_m = await db.execute(
                        "SELECT alliance_id FROM alliance_members WHERE user_id = ?",
                        (prev_breaker_id,),
                    )
                    pb_mr = await pb_m.fetchone()
                    if pb_mr is not None and str(pb_mr["alliance_id"]) == my_aid:
                        chk_pb = await db.execute(
                            "SELECT 1 FROM guild_mine_garrisons WHERE user_id = ?",
                            (prev_breaker_id,),
                        )
                        if (await chk_pb.fetchone()) is None:
                            slot_for_pb = 2 if auto_garrisoned else 1
                            await db.execute(
                                """
                                INSERT OR IGNORE INTO guild_mine_garrisons (mine_id, slot_index, user_id, alliance_id, deployed_at)
                                VALUES (?, ?, ?, ?, ?)
                                """,
                                (mine_id, slot_for_pb, prev_breaker_id, my_aid, ts),
                            )

                await db.execute(
                    """
                    UPDATE alliance_meta
                    SET guild_fund = guild_fund + ?,
                        boss_energy = boss_energy + ?,
                        total_xp = total_xp + ?,
                        updated_at = ?
                    WHERE alliance_id = ?
                    """,
                    (MINE_CAPTURE_GUILD_FUND, MINE_CAPTURE_BOSS_ENERGY, MINE_CAPTURE_GUILD_XP, ts, my_aid),
                )
                my_def = ALLIANCES_BY_ID[my_aid]
                await append_guild_log_in_tx(
                    db,
                    my_aid,
                    "mine",
                    f"🚩 {attacker_name} đánh bại {defender_name}{slot_tag} ({score_txt}) & chiếm thành công {spec.emoji} {spec.name_vi}! (Khiên 45p • +{MINE_CAPTURE_GUILD_FUND} Quỹ • +{MINE_CAPTURE_BOSS_ENERGY} NL Thần Thú)",
                    actor_id=attacker_id,
                    ts=ts,
                )
                if old_owner_aid and old_owner_aid != my_aid:
                    await append_guild_log_in_tx(
                        db,
                        old_owner_aid,
                        "mine",
                        f"🔥 CẢNH BÁO: {spec.emoji} {spec.name_vi} vừa bị {my_def.emoji} {my_def.name_vi} ({attacker_name} hạ {defender_name}{slot_tag}, {score_txt}) đánh chiếm!",
                        actor_id=attacker_id,
                        ts=ts,
                    )
            else:
                await db.execute(
                    "UPDATE guild_mines SET last_breaker_id = ? WHERE mine_id = ?",
                    (attacker_id, mine_id),
                )
                await append_guild_log_in_tx(
                    db,
                    my_aid,
                    "mine",
                    f"⚔️ {attacker_name} hạ tướng thủ {defender_name}{slot_tag} ({score_txt}) tại {spec.emoji} {spec.name_vi} (còn {remaining_defenders} chốt — gọi đồng đội hạ nốt để chiếm mỏ)!",
                    actor_id=attacker_id,
                    ts=ts,
                )
                if old_owner_aid and old_owner_aid != my_aid:
                    await append_guild_log_in_tx(
                        db,
                        old_owner_aid,
                        "mine",
                        f"⚠️ Tướng thủ {defender_name}{slot_tag} tại {spec.emoji} {spec.name_vi} vừa bị {attacker_name} đánh bật ({score_txt}, còn {remaining_defenders} tướng thủ)!",
                        actor_id=attacker_id,
                        ts=ts,
                    )

            await db.execute(
                "UPDATE players SET guild_coins = guild_coins + ?, updated_at = ? WHERE user_id = ?",
                (coins_gained, ts, attacker_id),
            )
            await mutate_currency_in_tx(
                db,
                attacker_id,
                "gold",
                gold_gained,
                reason=f"mine_attack_win:{mine_id}",
                ts=ts,
            )
        elif won and already_flipped:
            # Edge case: mine was already captured by a teammate while interactive match was playing
            coins_gained = MINE_SIEGE_WIN_COINS
            gold_gained = MINE_SIEGE_WIN_GOLD
            await db.execute(
                "UPDATE players SET guild_coins = guild_coins + ?, updated_at = ? WHERE user_id = ?",
                (coins_gained, ts, attacker_id),
            )
            await mutate_currency_in_tx(
                db, attacker_id, "gold", gold_gained, reason=f"mine_attack_win:{mine_id}", ts=ts
            )

        await db.execute("COMMIT")
        return {
            "mine_id": mine_id,
            "mine_name": spec.name_vi,
            "mine_emoji": spec.emoji,
            "won": won,
            "captured": captured,
            "auto_garrisoned": auto_garrisoned,
            "defender_name": defender_name,
            "defender_id": defender_id,
            "defender_slot": defender_slot,
            "remaining_defenders": remaining_defenders,
            "p1_wins": int(p1_wins),
            "p2_wins": int(p2_wins),
            "coins_gained": coins_gained,
            "gold_gained": gold_gained,
            "attacks_left": attacks_left,
            "attacker_name": attacker_name,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def attack_guild_mine(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    attacker_id: int,
    mine_id: str,
    target_slot: int | None = None,
    squad_order: list[int] | None = None,
    now: int | None = None,
    rng: random.Random | None = None,
    round_runner: Any | None = None,
) -> dict[str, Any]:
    """
    Quick Auto Bo3 Guild Mine Siege (synced with Arena `/doihinh` 3-squad Bo3):
    - Enforces 3 attacks/day/player and 45-min post-capture shield.
    - Allows picking exact defender slot (`target_slot=1` or `2`).
    - If attacker loses, defender remains intact at full HP for future battles.
    """
    ts = int(now if now is not None else time.time())
    rng = rng or random.Random()
    prep = await prepare_guild_mine_siege(
        db,
        catalog,
        attacker_id,
        mine_id,
        target_slot=target_slot,
        squad_order=squad_order,
        now=ts,
    )
    bo3 = run_bo3_arena_battle(
        catalog,
        prep["rule"],
        prep["attacker_name"],
        prep["p1_squads"],
        prep["defender_name"],
        prep["p2_squads"],
        match_id=f"mine_{prep['mine_id']}_{ts}_{rng.randint(100, 999)}",
        rng=rng,
        round_runner=round_runner,
    )
    won = int(bo3["winner_side"]) == 1
    settled = await settle_guild_mine_siege(
        db,
        attacker_id=attacker_id,
        attacker_name=prep["attacker_name"],
        my_aid=prep["my_aid"],
        mine_id=prep["mine_id"],
        won=won,
        defender_id=prep["defender_id"],
        defender_slot=prep["defender_slot"],
        defender_name=prep["defender_name"],
        old_owner_aid=prep["old_owner_aid"],
        p1_wins=int(bo3["p1_wins"]),
        p2_wins=int(bo3["p2_wins"]),
        consume_attempt=True,
        now=ts,
    )
    settled["bo3"] = bo3
    settled["p1_squads"] = prep["p1_squads"]
    settled["p2_squads"] = prep["p2_squads"]
    return settled


async def claim_guild_mine_yields(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Atomically harvest accumulated Gold, Food, and Guild Fund from all mines owned by the player's Alliance."""
    ts = int(now if now is not None else time.time())
    await ensure_alliances_and_cycle(db, now=ts)
    await ensure_alliance_leaders(db, now=ts)
    await ensure_guild_mines(db)

    bonuses = await get_player_guild_bonuses(db, user_id)
    econ_mine_bonus = float(bonuses.get("mine_bonus_pct", 0.0) or 0.0)

    await db.execute("BEGIN IMMEDIATE")
    try:
        mcur = await db.execute("SELECT alliance_id, joined_at FROM alliance_members WHERE user_id = ?", (user_id,))
        mrow = await mcur.fetchone()
        if mrow is None:
            raise ValueError("Bạn cần gia nhập Bang Hội để thu hoạch Mỏ Khoáng!")
        my_aid = str(mrow["alliance_id"])
        my_joined_at = int(mrow["joined_at"])

        acur = await db.execute("SELECT boss_aura_until FROM alliance_meta WHERE alliance_id = ?", (my_aid,))
        arow = await acur.fetchone()
        aura_active = bool(arow and int(arow["boss_aura_until"] or 0) > ts)

        gcur = await db.execute("SELECT mine_id FROM guild_mine_garrisons WHERE user_id = ?", (user_id,))
        grow = await gcur.fetchone()
        my_garrison_mid = str(grow["mine_id"]) if grow else None

        owned_cur = await db.execute(
            "SELECT mine_id, captured_at FROM guild_mines WHERE owner_alliance_id = ?",
            (my_aid,),
        )
        owned_mines = [dict(r) for r in await owned_cur.fetchall()]
        if not owned_mines:
            raise ValueError("Bang của bạn hiện chưa chiếm giữ Mỏ Khoáng nào — hãy ra quân đánh chiếm ngay!")

        cl_cur = await db.execute("SELECT mine_id, last_claimed_at FROM guild_mine_claims WHERE user_id = ?", (user_id,))
        claim_map = {str(r["mine_id"]): int(r["last_claimed_at"]) for r in await cl_cur.fetchall()}

        total_gold = 0
        total_food = 0
        total_fund = 0
        claimed_mines: list[str] = []

        for om in owned_mines:
            mid = str(om["mine_id"])
            spec = MINES_BY_ID.get(mid)
            if spec is None:
                continue
            captured_at = int(om["captured_at"] or 0)
            if captured_at <= 0:
                continue
            anchor = max(captured_at, my_joined_at, claim_map.get(mid, 0))
            elapsed = max(0, min(MINE_MAX_ACCRUAL_SEC, ts - anchor))
            g, f, fd, _ = _calc_mine_pending(
                spec,
                elapsed,
                is_defending=(my_garrison_mid == mid),
                econ_mine_bonus=econ_mine_bonus,
                aura_active=aura_active,
            )
            if (g + f + fd) <= 0:
                continue
            total_gold += g
            total_food += f
            total_fund += fd
            claimed_mines.append(spec.name_vi)
            await db.execute(
                """
                INSERT INTO guild_mine_claims (user_id, mine_id, last_claimed_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id, mine_id) DO UPDATE SET last_claimed_at = excluded.last_claimed_at
                """,
                (user_id, mid, ts),
            )

        if (total_gold + total_food + total_fund) <= 0:
            raise ValueError("Sản lượng Mỏ Khoáng mới tích lũy chưa đủ 1 phút — hãy quay lại sau ít phút nhé!")

        if total_gold > 0:
            await mutate_currency_in_tx(db, user_id, "gold", total_gold, reason=f"guild_mine_claim:{my_aid}", ts=ts)
        if total_food > 0:
            await mutate_currency_in_tx(db, user_id, "food", total_food, reason=f"guild_mine_claim:{my_aid}", ts=ts)
        if total_fund > 0:
            await db.execute(
                "UPDATE alliance_meta SET guild_fund = guild_fund + ?, updated_at = ? WHERE alliance_id = ?",
                (total_fund, ts, my_aid),
            )

        await db.execute("COMMIT")
        return {
            "alliance_id": my_aid,
            "gold_gained": total_gold,
            "food_gained": total_food,
            "fund_added": total_fund,
            "claimed_mines": claimed_mines,
            "aura_active": aura_active,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
