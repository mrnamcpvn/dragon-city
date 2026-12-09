from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Any

import aiosqlite

from bot.engine.alliance_engine import ALLIANCE_DEFS, ALLIANCES_BY_ID, ensure_alliances_and_cycle
from bot.engine.alliance_roles import ensure_alliance_leaders, get_member_role
from bot.engine.battle_engine import BattleState, choose_ai_action
from bot.engine.catalog import GameCatalog
from bot.engine.dragon_engine import list_player_dragons
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.elo_war_engine import get_guild_elo_dominance_bonus
from bot.engine.guild_tech_engine import append_guild_log_in_tx, get_player_guild_bonuses
from bot.engine.joker_engine import grant_joker_orbs_in_tx
from bot.engine.perk_rank_engine import PERK_SPECS, grant_perk_in_tx
from bot.engine.team_engine import resolve_battle_team
from bot.engine.world_boss_engine import (
    WORLD_BOSS_COOLDOWN_SEC,
    create_boss_raid_context,
    step_boss_raid_turn,
)
from bot.engine.arena_rules import RULES_BY_ID

GUILD_BOSS_MAX_TIER = 20
GUILD_BOSS_SUMMON_ENERGY = 500          # Energy required to summon Guild Guardian
GUILD_BOSS_WINDOW_SEC = 24 * 3600       # 24h window to defeat summoned Guardian
GUILD_BOSS_AURA_SEC = 24 * 3600         # 24h +10% Mine Output Aura upon defeat
GUILD_BOSS_ATTEMPTS_PER_EPOCH = 2       # 2 raid hits per member per summoned Guardian
GUILD_BOSS_MIN_HP = 150_000
GUILD_BOSS_MAX_HP_CAP = 35_000_000


@dataclass(frozen=True)
class GuildGuardianSpec:
    alliance_id: str
    species_id: str
    name_vi: str
    title_vi: str
    emoji: str


GUILD_GUARDIANS: dict[str, GuildGuardianSpec] = {
    "solar_vanguard": GuildGuardianSpec(
        alliance_id="solar_vanguard",
        species_id="054",
        name_vi="Viêm Hoàng Cổ Long",
        title_vi="Thần Thú Hỏa Diệm Hội",
        emoji="🔥",
    ),
    "frost_legion": GuildGuardianSpec(
        alliance_id="frost_legion",
        species_id="050",
        name_vi="Băng Phách Huyền Vũ",
        title_vi="Thần Thú Băng Nguyệt Hội",
        emoji="❄️",
    ),
}


def calc_guild_boss_tier_rewards(tier: int) -> dict[str, Any]:
    """Deterministic 0-Gem reward table for clearing Guild Guardian Tier 1..20."""
    t = max(1, min(GUILD_BOSS_MAX_TIER, int(tier)))
    gold = 30_000 + t * 10_000
    food = 15_000 + t * 5_000
    guild_coins = 120 + t * 20
    jokers: dict[str, int] = {"L": 8 + t}
    if t >= 3:
        jokers["M"] = 4 + (t // 2)
    if t >= 6:
        jokers["H"] = 2 + (t // 4)
    perks: dict[str, int] = {}
    if t % 5 == 0:
        perks["phoenix"] = 1
    elif t % 2 == 0:
        perks["damage" if (t // 2) % 2 == 1 else "health"] = 1
    guild_fund = 400 + t * 80
    guild_xp = 350 + t * 50
    return {
        "tier": t,
        "gold": gold,
        "food": food,
        "guild_coins": guild_coins,
        "jokers": jokers,
        "perks": perks,
        "guild_fund_clear": guild_fund,
        "guild_xp_clear": guild_xp,
    }


async def compute_guild_boss_scaling(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    alliance_id: str,
    tier: int,
) -> tuple[int, int]:
    """Scale Guild Guardian (boss_level, max_hp) to the Alliance's live roster and current Tier."""
    t = max(1, min(GUILD_BOSS_MAX_TIER, int(tier)))
    mcur = await db.execute("SELECT user_id FROM alliance_members WHERE alliance_id = ?", (alliance_id,))
    member_ids = [int(r["user_id"]) for r in await mcur.fetchall()]
    est_hits: list[float] = []
    lvs: list[float] = []
    for uid in member_ids:
        dragons = await list_player_dragons(db, catalog, uid)
        if not dragons:
            continue
        dragons.sort(key=lambda d: int(d["stats"]["atk"]), reverse=True)
        top3 = dragons[:3]
        avg_atk = sum(float(d["stats"]["atk"]) for d in top3) / len(top3)
        avg_lv = sum(float(d["level"]) for d in top3) / len(top3)
        est_hits.append(avg_atk * 18.0)
        lvs.append(avg_lv)

    if not est_hits:
        return min(60, 18 + t * 2), max(GUILD_BOSS_MIN_HP, int(180_000 * (1.0 + 0.22 * (t - 1))))

    avg_guild_lv = sum(lvs) / len(lvs)
    boss_lv = max(18, min(60, int(round(avg_guild_lv + 2 + t))))
    tier_mult = 1.0 + 0.22 * (t - 1)
    # Designed so ~5-6 active guildmates x 2 attempts = ~10-12 hits can clear Tier 1 cleanly, scaling up per Tier!
    raw_hp = max(sum(est_hits) * 1.45, max(est_hits) * 4.5) * tier_mult
    scaled_hp = int(round(raw_hp / 10_000.0)) * 10_000
    scaled_hp = max(GUILD_BOSS_MIN_HP, min(GUILD_BOSS_MAX_HP_CAP, scaled_hp))
    return boss_lv, scaled_hp


async def ensure_guild_boss_rows(db: aiosqlite.Connection, now: int | None = None) -> None:
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        for adef in ALLIANCE_DEFS:
            aid = adef.alliance_id
            g = GUILD_GUARDIANS[aid]
            await db.execute(
                """
                INSERT OR IGNORE INTO guild_boss_state
                    (alliance_id, tier, max_tier_cleared, raid_epoch, status, species_id, boss_name, max_hp, current_hp, boss_level)
                VALUES (?, 1, 0, 0, 'IDLE', ?, ?, 180000, 180000, 22)
                """,
                (aid, g.species_id, f"{g.name_vi} (Tầng 1)"),
            )
            # Auto-expire ACTIVE raids past 24h window back to IDLE
            await db.execute(
                """
                UPDATE guild_boss_state
                SET status = 'IDLE'
                WHERE alliance_id = ? AND status = 'ACTIVE' AND expires_at > 0 AND expires_at <= ?
                """,
                (aid, ts),
            )
        await db.execute("COMMIT")
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def summon_guild_boss(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    actor_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Summon the Alliance's Tiered Guild Guardian when `boss_energy >= 500`.
    - RBAC: Bang Chủ (`leader`), Bang Phó (`co_leader`), or Trưởng Lão (`elder`) so raids never stall!
    """
    ts = int(now if now is not None else time.time())
    await ensure_alliances_and_cycle(db, now=ts)
    await ensure_alliance_leaders(db, now=ts)
    await ensure_guild_boss_rows(db, now=ts)

    aid, role = await get_member_role(db, actor_id)
    if aid is None:
        raise ValueError("Bạn chưa gia nhập Bang Hội nào.")
    if role not in ("leader", "co_leader", "elder"):
        raise ValueError("🚫 Chỉ **👑 Bang Chủ**, **⚔️ Bang Phó** hoặc **🛡️ Trưởng Lão** mới có quyền Triệu Hồi Thần Thú Bang!")

    cur_pre = await db.execute("SELECT tier, status FROM guild_boss_state WHERE alliance_id = ?", (aid,))
    pre_row = await cur_pre.fetchone()
    if pre_row["status"] == "ACTIVE":
        raise ValueError("🐉 Thần Thú Bang đang xuất hiện và chờ cả Bang hợp lực tiêu diệt!")
    tier = int(pre_row["tier"])
    boss_lv, max_hp = await compute_guild_boss_scaling(db, catalog, aid, tier)
    gspec = GUILD_GUARDIANS[aid]
    sid = gspec.species_id if gspec.species_id in catalog.dragons else "049"
    boss_name = f"{gspec.name_vi} (Tầng {tier})"

    await db.execute("BEGIN IMMEDIATE")
    try:
        mcur = await db.execute("SELECT boss_energy FROM alliance_meta WHERE alliance_id = ?", (aid,))
        mrow = await mcur.fetchone()
        energy = int(mrow["boss_energy"] or 0) if mrow else 0
        if energy < GUILD_BOSS_SUMMON_ENERGY:
            raise ValueError(
                f"⚡ Chưa đủ Năng Lượng Triệu Hồi Thần Thú (đang có `{energy}/{GUILD_BOSS_SUMMON_ENERGY}`). "
                "Cả Bang hãy Cống Hiến hoặc chiếm Mỏ Khoáng để nạp thêm!"
            )

        bcur = await db.execute("SELECT raid_epoch, status FROM guild_boss_state WHERE alliance_id = ?", (aid,))
        brow = await bcur.fetchone()
        if brow["status"] == "ACTIVE":
            raise ValueError("Thần Thú Bang vừa được triệu hồi trước đó!")
        new_epoch = int(brow["raid_epoch"]) + 1
        expires_at = ts + GUILD_BOSS_WINDOW_SEC

        await db.execute(
            "UPDATE alliance_meta SET boss_energy = boss_energy - ?, updated_at = ? WHERE alliance_id = ?",
            (GUILD_BOSS_SUMMON_ENERGY, ts, aid),
        )
        await db.execute(
            """
            UPDATE guild_boss_state
            SET raid_epoch = ?, status = 'ACTIVE', species_id = ?, boss_name = ?,
                max_hp = ?, current_hp = ?, boss_level = ?,
                summoned_by = ?, summoned_at = ?, expires_at = ?, defeated_at = NULL
            WHERE alliance_id = ?
            """,
            (new_epoch, sid, boss_name, max_hp, max_hp, boss_lv, actor_id, ts, expires_at, aid),
        )

        ucur = await db.execute("SELECT username FROM players WHERE user_id = ?", (actor_id,))
        urow = await ucur.fetchone()
        actor_name = urow["username"] if urow else f"Player {actor_id}"
        await append_guild_log_in_tx(
            db,
            aid,
            "boss",
            f"🐉 {actor_name} đã TRIỆU HỒI {gspec.emoji} {boss_name} ({max_hp:,} HP • Lv.{boss_lv})! Cả Bang có 24 giờ hợp lực tiêu diệt!",
            actor_id=actor_id,
            ts=ts,
        )
        await db.execute("COMMIT")
        return {
            "alliance_id": aid,
            "tier": tier,
            "raid_epoch": new_epoch,
            "boss_name": boss_name,
            "species_id": sid,
            "max_hp": max_hp,
            "boss_level": boss_lv,
            "expires_at": expires_at,
            "remaining_energy": energy - GUILD_BOSS_SUMMON_ENERGY,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_guild_boss_dmg_mult(db: aiosqlite.Connection, user_id: int) -> tuple[float, int]:
    """Combine Guild ELO Dominance (+10%) and Guild Skill `boss_crit` (+1.5%/lv) into total Boss DMG multiplier."""
    guild_dom = await get_guild_elo_dominance_bonus(db, user_id)
    dom_extra = max(0.0, float(guild_dom.get("boss_dmg_mult", 1.0)) - 1.0)
    gbon = await get_player_guild_bonuses(db, user_id)
    skill_extra = max(0.0, float(gbon.get("boss_dmg_pct", 0.0) or 0.0))
    total_mult = round(1.0 + dom_extra + skill_extra, 4)
    return total_mult, int(round((total_mult - 1.0) * 100))


def create_guild_boss_raid_context(
    catalog: GameCatalog,
    player_name: str,
    player_team: list[dict[str, Any]],
    boss_row: dict[str, Any],
    boss_dmg_mult: float = 1.0,
    match_id: str | None = None,
) -> dict[str, Any]:
    """Create a live 8-turn Guild Guardian TCG battle context reusing World Boss Break Gauge mechanics."""
    adapter_row = {
        "boss_id": f"gb_{boss_row['alliance_id']}_{boss_row['raid_epoch']}",
        "species_id": str(boss_row["species_id"]),
        "boss_name": str(boss_row["boss_name"]),
        "boss_level": int(boss_row["boss_level"]),
        "max_hp": int(boss_row["max_hp"]),
        "bars_broken": max(0, int(boss_row["tier"]) - 1),
    }
    ctx = create_boss_raid_context(
        catalog,
        player_name,
        player_team,
        adapter_row,
        boss_dmg_mult=boss_dmg_mult,
        match_id=match_id or f"gb_{boss_row['alliance_id']}_{boss_row['raid_epoch']}_{random.randint(1000, 9999)}",
    )
    ctx["state"].logs[0] = (
        f"🔥 **THẦN THÚ BANG HỘI (Tầng {boss_row['tier']})**: {player_name} xung trận đối đầu **{boss_row['boss_name']}**!"
    )
    return ctx


async def commit_guild_boss_damage(
    db: aiosqlite.Connection,
    user_id: int,
    alliance_id: str,
    raid_epoch: int,
    damage: int,
    *,
    now: int | None = None,
) -> dict[str, Any]:
    """Atomically apply Guild Guardian damage; if HP hits 0, clear Tier, grant Aura & Guild Fund, advance Tier +1!"""
    ts = int(now if now is not None else time.time())
    dmg = max(1, int(damage))

    await db.execute("BEGIN IMMEDIATE")
    try:
        mcur = await db.execute("SELECT alliance_id FROM alliance_members WHERE user_id = ?", (user_id,))
        mrow = await mcur.fetchone()
        if mrow is None or str(mrow["alliance_id"]) != alliance_id:
            raise ValueError("Bạn không thuộc Bang Hội sở hữu Thần Thú này.")

        bcur = await db.execute("SELECT * FROM guild_boss_state WHERE alliance_id = ?", (alliance_id,))
        boss = dict(await bcur.fetchone())
        if int(boss["raid_epoch"]) != int(raid_epoch) or boss["status"] != "ACTIVE":
            raise ValueError("Phiên Thần Thú Bang này đã kết thúc hoặc đã bị tiêu diệt!")
        if int(boss["expires_at"]) <= ts:
            await db.execute("UPDATE guild_boss_state SET status = 'IDLE' WHERE alliance_id = ?", (alliance_id,))
            await db.execute("COMMIT")
            raise ValueError("⏳ Hết thời hạn 24 giờ khiêu chiến Thần Thú — hãy tích năng lượng triệu hồi lại!")

        acur = await db.execute(
            "SELECT attacks_used, last_hit_at FROM guild_boss_attacks WHERE alliance_id = ? AND raid_epoch = ? AND user_id = ?",
            (alliance_id, raid_epoch, user_id),
        )
        arow = await acur.fetchone()
        used = int(arow["attacks_used"]) if arow else 0
        last_hit = int(arow["last_hit_at"]) if arow else 0
        if used >= GUILD_BOSS_ATTEMPTS_PER_EPOCH:
            raise ValueError(f"Bạn đã dùng hết **{GUILD_BOSS_ATTEMPTS_PER_EPOCH}/{GUILD_BOSS_ATTEMPTS_PER_EPOCH}** lượt đánh Thần Thú đợt này!")
        if last_hit > 0 and (ts - last_hit) < WORLD_BOSS_COOLDOWN_SEC:
            raise ValueError(f"⏳ Chờ {WORLD_BOSS_COOLDOWN_SEC - (ts - last_hit)} giây trước khi đánh lượt tiếp theo!")

        cur_hp = int(boss["current_hp"])
        applied_dmg = min(cur_hp, dmg)
        new_hp = max(0, cur_hp - applied_dmg)
        defeated_now = new_hp <= 0
        cleared_tier = int(boss["tier"])

        await db.execute(
            """
            INSERT INTO guild_boss_attacks (alliance_id, raid_epoch, user_id, total_damage, attacks_used, last_hit_at, claimed_clear)
            VALUES (?, ?, ?, ?, 1, ?, 0)
            ON CONFLICT(alliance_id, raid_epoch, user_id) DO UPDATE SET
                total_damage = total_damage + excluded.total_damage,
                attacks_used = attacks_used + 1,
                last_hit_at = excluded.last_hit_at
            """,
            (alliance_id, raid_epoch, user_id, applied_dmg, ts),
        )

        # Every hit grants a modest participation Guild Coin + Gold payout (0 Gems!)
        hit_coins = 25
        hit_gold = 12_000
        await db.execute(
            "UPDATE players SET guild_coins = guild_coins + ?, updated_at = ? WHERE user_id = ?",
            (hit_coins, ts, user_id),
        )
        await mutate_currency_in_tx(
            db, user_id, "gold", hit_gold, reason=f"guild_boss_hit:{alliance_id}:{raid_epoch}", ts=ts
        )

        tier_rewards = calc_guild_boss_tier_rewards(cleared_tier)
        if defeated_now:
            next_tier = min(GUILD_BOSS_MAX_TIER, cleared_tier + 1)
            new_max_cleared = max(int(boss["max_tier_cleared"] or 0), cleared_tier)
            clear_dur = max(1, ts - int(boss["summoned_at"] or ts))
            await db.execute(
                """
                UPDATE guild_boss_state
                SET current_hp = 0,
                    status = 'DEFEATED',
                    defeated_at = ?,
                    tier = ?,
                    max_tier_cleared = ?,
                    clear_count = clear_count + 1,
                    last_clear_duration_sec = ?
                WHERE alliance_id = ?
                """,
                (ts, next_tier, new_max_cleared, clear_dur, alliance_id),
            )
            # Grant Guild Fund, Guild XP, and activate 24h Guardian Aura (+10% Mine yield!)
            await db.execute(
                """
                UPDATE alliance_meta
                SET guild_fund = guild_fund + ?,
                    total_xp = total_xp + ?,
                    boss_aura_until = MAX(boss_aura_until, ?),
                    updated_at = ?
                WHERE alliance_id = ?
                """,
                (
                    tier_rewards["guild_fund_clear"],
                    tier_rewards["guild_xp_clear"],
                    ts + GUILD_BOSS_AURA_SEC,
                    ts,
                    alliance_id,
                ),
            )
            ucur = await db.execute("SELECT username FROM players WHERE user_id = ?", (user_id,))
            urow = await ucur.fetchone()
            uname = urow["username"] if urow else f"Player {user_id}"
            await append_guild_log_in_tx(
                db,
                alliance_id,
                "boss",
                f"🏆 {uname} tung đòn kết liễu {boss['boss_name']}! Mở khóa Tầng {next_tier} • +{tier_rewards['guild_fund_clear']:,} Quỹ Bang • Kích hoạt Hào Quang +10% Mỏ 24h!",
                actor_id=user_id,
                ts=ts,
            )
        else:
            await db.execute(
                "UPDATE guild_boss_state SET current_hp = ? WHERE alliance_id = ?",
                (new_hp, alliance_id),
            )

        await db.execute("COMMIT")
        return {
            "alliance_id": alliance_id,
            "raid_epoch": raid_epoch,
            "damage_dealt": applied_dmg,
            "boss_hp_after": new_hp,
            "boss_max_hp": int(boss["max_hp"]),
            "defeated_now": defeated_now,
            "cleared_tier": cleared_tier if defeated_now else 0,
            "hit_coins": hit_coins,
            "hit_gold": hit_gold,
            "attacks_left": max(0, GUILD_BOSS_ATTEMPTS_PER_EPOCH - (used + 1)),
            "clear_fund_bonus": tier_rewards["guild_fund_clear"] if defeated_now else 0,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def fight_guild_boss_auto(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Quick auto-battle against active Guild Guardian using the exact same 8-turn Break Gauge engine."""
    ts = int(now if now is not None else time.time())
    rng = rng or random.Random()
    await ensure_guild_boss_rows(db, now=ts)

    aid, _ = await get_member_role(db, user_id)
    if aid is None:
        raise ValueError("Bạn chưa gia nhập Bang Hội nào.")
    bcur = await db.execute("SELECT * FROM guild_boss_state WHERE alliance_id = ?", (aid,))
    boss = dict(await bcur.fetchone())
    if boss["status"] != "ACTIVE":
        raise ValueError("Thần Thú Bang chưa được triệu hồi (hoặc đã bị hạ gục)!")

    p_res = await resolve_battle_team(db, catalog, user_id, RULES_BY_ID["open_masters"])
    team = (p_res.get("team") or p_res.get("dragons") or [])[:3]
    if not team:
        raise ValueError("Bạn chưa có đội hình Rồng để khiêu chiến Thần Thú!")
    ucur = await db.execute("SELECT username FROM players WHERE user_id = ?", (user_id,))
    urow = await ucur.fetchone()
    uname = urow["username"] if urow else f"Player {user_id}"

    boss_dmg_mult, bonus_pct = await get_guild_boss_dmg_mult(db, user_id)
    ctx = create_guild_boss_raid_context(catalog, uname, team, boss, boss_dmg_mult=boss_dmg_mult)
    state: BattleState = ctx["state"]
    while not ctx["finished"]:
        act = choose_ai_action(catalog, state, 1)
        step_boss_raid_turn(catalog, ctx, act, rng)

    res = await commit_guild_boss_damage(
        db,
        user_id,
        aid,
        int(boss["raid_epoch"]),
        int(ctx["total_damage_dealt"]),
        now=ts,
    )
    res["breaks_triggered"] = int(ctx["breaks_triggered"])
    res["turns_played"] = int(ctx["turns_played"])
    res["boss_bonus_pct"] = bonus_pct
    res["logs"] = state.logs[-14:]
    return res


async def claim_guild_boss_reward(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Claim Tier Clear Rewards for participating in a defeated Guild Guardian raid (STRICT 0 GEMS!)."""
    ts = int(now if now is not None else time.time())
    await ensure_guild_boss_rows(db, now=ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        mcur = await db.execute("SELECT alliance_id FROM alliance_members WHERE user_id = ?", (user_id,))
        mrow = await mcur.fetchone()
        if mrow is None:
            raise ValueError("Bạn chưa gia nhập Bang Hội nào.")
        aid = str(mrow["alliance_id"])

        bcur = await db.execute("SELECT * FROM guild_boss_state WHERE alliance_id = ?", (aid,))
        boss = dict(await bcur.fetchone())
        if boss["status"] != "DEFEATED":
            raise ValueError("Thần Thú Bang chưa bị tiêu diệt ở đợt này — hãy hợp lực đánh hạ trước nhé!")
        epoch = int(boss["raid_epoch"])
        cleared_tier = max(1, int(boss["max_tier_cleared"] or 1))
        # Use exact tier that was just cleared (tier advanced by +1 unless capped at 20)
        if int(boss["tier"]) > 1 and int(boss["clear_count"]) > 0:
            cleared_tier = min(int(boss["max_tier_cleared"]), max(1, int(boss["tier"]) - (0 if int(boss["tier"]) == GUILD_BOSS_MAX_TIER and int(boss["max_tier_cleared"]) == GUILD_BOSS_MAX_TIER else 1)))

        acur = await db.execute(
            "SELECT total_damage, claimed_clear FROM guild_boss_attacks WHERE alliance_id = ? AND raid_epoch = ? AND user_id = ?",
            (aid, epoch, user_id),
        )
        arow = await acur.fetchone()
        if arow is None or int(arow["total_damage"] or 0) <= 0:
            raise ValueError("Bạn cần gây sát thương lên Thần Thú ít nhất 1 lượt trong đợt này để nhận thưởng!")
        if bool(arow["claimed_clear"]):
            raise ValueError("Bạn đã nhận rương thưởng Thần Thú Bang của đợt này rồi!")

        upd = await db.execute(
            """
            UPDATE guild_boss_attacks
            SET claimed_clear = 1
            WHERE alliance_id = ? AND raid_epoch = ? AND user_id = ? AND claimed_clear = 0
            """,
            (aid, epoch, user_id),
        )
        if upd.rowcount != 1:
            raise ValueError("Phần thưởng này đã được nhận trước đó.")

        rew = calc_guild_boss_tier_rewards(cleared_tier)
        ref = f"gboss_clear:{aid}:{epoch}:{user_id}"
        await mutate_currency_in_tx(db, user_id, "gold", rew["gold"], reason=ref, ref_id=f"{ref}:g", ts=ts)
        await mutate_currency_in_tx(db, user_id, "food", rew["food"], reason=ref, ref_id=f"{ref}:f", ts=ts)
        await db.execute(
            "UPDATE players SET guild_coins = guild_coins + ?, updated_at = ? WHERE user_id = ?",
            (rew["guild_coins"], ts, user_id),
        )
        for rar, qty in rew["jokers"].items():
            await grant_joker_orbs_in_tx(db, user_id, rar, qty)
        for pt, qty in rew["perks"].items():
            await grant_perk_in_tx(db, user_id, pt, qty)

        await db.execute("COMMIT")
        return {
            "alliance_id": aid,
            "raid_epoch": epoch,
            "cleared_tier": cleared_tier,
            "gold": rew["gold"],
            "food": rew["food"],
            "guild_coins": rew["guild_coins"],
            "jokers": rew["jokers"],
            "perks": rew["perks"],
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_guild_boss_snapshot(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Load player's Alliance Guild Guardian status, damage leaderboard, claim status, and 2-Guild Tier Race!"""
    ts = int(now if now is not None else time.time())
    await ensure_alliances_and_cycle(db, now=ts)
    await ensure_alliance_leaders(db, now=ts)
    await ensure_guild_boss_rows(db, now=ts)

    aid, role = await get_member_role(db, user_id)

    # Race comparison across both Alliances
    rcur = await db.execute("SELECT * FROM guild_boss_state")
    states_by_aid = {str(r["alliance_id"]): dict(r) for r in await rcur.fetchall()}
    race_factions = []
    for adef in ALLIANCE_DEFS:
        st = states_by_aid[adef.alliance_id]
        gspec = GUILD_GUARDIANS[adef.alliance_id]
        race_factions.append(
            {
                "alliance_id": adef.alliance_id,
                "name_vi": adef.name_vi,
                "emoji": adef.emoji,
                "guardian_name": gspec.name_vi,
                "current_tier": int(st["tier"]),
                "max_tier_cleared": int(st["max_tier_cleared"]),
                "clear_count": int(st["clear_count"]),
                "status": str(st["status"]),
                "last_clear_duration_sec": int(st["last_clear_duration_sec"] or 0),
                "is_mine": adef.alliance_id == aid,
            }
        )

    if aid is None:
        return {
            "alliance_id": None,
            "has_guild": False,
            "race": race_factions,
        }

    boss = states_by_aid[aid]
    gspec = GUILD_GUARDIANS[aid]
    epoch = int(boss["raid_epoch"])
    sid = str(boss["species_id"])
    sp = catalog.dragons.get(sid) or catalog.dragons["049"]

    mcur = await db.execute("SELECT boss_energy, boss_aura_until FROM alliance_meta WHERE alliance_id = ?", (aid,))
    mrow = await mcur.fetchone()
    energy = int(mrow["boss_energy"] or 0) if mrow else 0
    aura_until = int(mrow["boss_aura_until"] or 0) if mrow else 0

    lb_cur = await db.execute(
        """
        SELECT a.user_id, p.username, a.total_damage, a.attacks_used, a.last_hit_at, a.claimed_clear
        FROM guild_boss_attacks a
        JOIN players p ON p.user_id = a.user_id
        WHERE a.alliance_id = ? AND a.raid_epoch = ?
        ORDER BY a.total_damage DESC, a.last_hit_at ASC
        LIMIT 15
        """,
        (aid, epoch),
    )
    lb = [dict(r) for r in await lb_cur.fetchall()]
    me = next((r for r in lb if int(r["user_id"]) == user_id), None)
    my_dmg = int(me["total_damage"]) if me else 0
    used = int(me["attacks_used"]) if me else 0
    last_hit = int(me["last_hit_at"]) if me else 0
    claimed = bool(me["claimed_clear"]) if me else False
    cd_left = max(0, WORLD_BOSS_COOLDOWN_SEC - (ts - last_hit)) if last_hit > 0 else 0

    _, boss_bonus_pct = await get_guild_boss_dmg_mult(db, user_id)
    preview_tier = int(boss["tier"])
    if boss["status"] == "DEFEATED" and int(boss["max_tier_cleared"] or 0) > 0:
        preview_tier = max(1, int(boss["max_tier_cleared"]))
    rew = calc_guild_boss_tier_rewards(preview_tier)
    rew_parts = [f"+{rew['gold']:,} 🪙", f"+{rew['food']:,} 🍖", f"+{rew['guild_coins']} 🏅 Xu Bang"]
    for r, q in rew["jokers"].items():
        rew_parts.append(f"+{q} 🃏({r})")
    for p, q in rew["perks"].items():
        rew_parts.append(f"+{q} {PERK_SPECS[p].emoji}{PERK_SPECS[p].name_vi}")

    can_summon = bool(
        role in ("leader", "co_leader", "elder")
        and boss["status"] != "ACTIVE"
        and energy >= GUILD_BOSS_SUMMON_ENERGY
    )
    can_claim = bool(boss["status"] == "DEFEATED" and my_dmg > 0 and not claimed)
    can_attack = bool(boss["status"] == "ACTIVE" and used < GUILD_BOSS_ATTEMPTS_PER_EPOCH and cd_left == 0)

    return {
        "alliance_id": aid,
        "has_guild": True,
        "role": role,
        "guardian": {
            "name_vi": gspec.name_vi,
            "title_vi": gspec.title_vi,
            "emoji": gspec.emoji,
            "species_id": sp.id,
            "sprite": f"/assets/dragons/{sp.id}_{sp.slug}/lord.webp",
            "primary_element": sp.primary_element,
            "weak_elements": [
                {"code": e, "emoji": catalog.elements[e].emoji, "name_vi": catalog.elements[e].name_vi}
                for e in catalog.elements[sp.primary_element].weak_against
            ],
        },
        "tier": int(boss["tier"]),
        "max_tier_cleared": int(boss["max_tier_cleared"]),
        "raid_epoch": epoch,
        "status": str(boss["status"]),
        "boss_name": str(boss["boss_name"]),
        "boss_level": int(boss["boss_level"]),
        "max_hp": int(boss["max_hp"]),
        "current_hp": int(boss["current_hp"]),
        "hp_pct": max(0, min(100, int(round(int(boss["current_hp"]) / max(1, int(boss["max_hp"])) * 100)))),
        "remaining_sec": max(0, int(boss["expires_at"] or 0) - ts) if boss["status"] == "ACTIVE" else 0,
        "energy": energy,
        "energy_required": GUILD_BOSS_SUMMON_ENERGY,
        "energy_pct": min(100, int(round(energy / max(1, GUILD_BOSS_SUMMON_ENERGY) * 100))),
        "aura_active": aura_until > ts,
        "aura_remaining_sec": max(0, aura_until - ts),
        "can_summon": can_summon,
        "can_attack": can_attack,
        "can_claim": can_claim,
        "claimed_clear": claimed,
        "my_damage": my_dmg,
        "attacks_used": used,
        "attacks_max": GUILD_BOSS_ATTEMPTS_PER_EPOCH,
        "attacks_left": max(0, GUILD_BOSS_ATTEMPTS_PER_EPOCH - used),
        "cooldown_left_sec": cd_left,
        "boss_bonus_pct": boss_bonus_pct,
        "reward_preview": rew,
        "reward_summary": " • ".join(rew_parts),
        "leaderboard": lb,
        "race": race_factions,
    }
