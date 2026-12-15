from __future__ import annotations

import datetime
import time
from dataclasses import dataclass
from typing import Any

import aiosqlite

from bot.engine.alliance_engine import ALLIANCES_BY_ID
from bot.engine.arena_rules import get_current_week_info
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.joker_engine import grant_joker_orbs_in_tx
from bot.engine.perk_rank_engine import grant_perk_in_tx

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

GUILD_DOMINANCE_GOLD_BONUS = 0.15
GUILD_DOMINANCE_FOOD_BONUS = 0.15
GUILD_DOMINANCE_BOSS_DMG_BONUS = 0.10

ENEMY_GUILD_WIN_COINS = 15
BOUNTY_ELO_DIFF = 150            # Phải chênh >= 150 ELO mới kích hoạt Bounty
BOUNTY_HIGH_ELO_WIN_COINS = 15   # +15 Xu Vinh Quang khi hạ thành viên Bang đối thủ hơn >= 150 ELO (không nhân vào ELO)
BOUNTY_ELO_SWING_MULT = 1.0      # Bỏ nhân x1.40 vào ELO
DEFENSE_LOSS_RATIO = 0.60        # Người thủ thua chỉ mất 60% lượng ELO người công nhận
DEFENSE_LOSS_MAX_ELO = 16        # Trần tối đa mất -16 ELO/trận khi phòng thủ thua
ATTACK_LOSS_MIN_ELO = 14         # Chủ động đi công mà thua mất tối thiểu -14 ELO
DEFENSE_WIN_MIN_ELO = 12         # Thủ thành công PvP nhận tối thiểu +12 ELO
DEFENSE_WIN_COINS = 10           # +10 Xu Đấu Trường khi thủ thành công PvP
DEFENSE_WIN_DAILY_COIN_CAP = 5   # Tối đa 5 lần nhận Xu thủ thành công mỗi ngày
REVENGE_WIN_COINS = 20
REVENGE_WINDOW_SEC = 86_400      # 24 hours


@dataclass(frozen=True)
class EloTierSpec:
    tier_id: str
    name_vi: str
    emoji: str
    color: str
    min_elo: int
    daily_coins: int
    daily_gold: int


ELO_TIERS: tuple[EloTierSpec, ...] = (
    EloTierSpec("dragon_king", "Long Vương", "👑", "#facc15", 2600, 165, 220_000),
    EloTierSpec("master", "Cao Thủ", "🔥", "#f97316", 2300, 125, 150_000),
    EloTierSpec("diamond", "Kim Cương", "💎", "#38bdf8", 2000, 90, 100_000),
    EloTierSpec("platinum", "Bạch Kim", "💠", "#2dd4bf", 1700, 65, 65_000),
    EloTierSpec("gold", "Vàng", "🥇", "#fbbf24", 1400, 45, 40_000),
    EloTierSpec("silver", "Bạc", "🥈", "#cbd5e1", 1100, 30, 22_000),
    EloTierSpec("bronze", "Đồng", "🥉", "#d97706", 0, 20, 10_000),
)

TOP_RANK_BONUS: dict[int, tuple[int, int]] = {
    1: (60, 80_000),
    2: (40, 50_000),
    3: (25, 30_000),
}


@dataclass(frozen=True)
class ArenaShopItem:
    item_id: str
    name_vi: str
    emoji: str
    desc_vi: str
    cost_coins: int
    weekly_limit: int
    reward_kind: str  # joker | perk | food | gold
    reward_key: str
    reward_amount: int


ARENA_SHOP_ITEMS: tuple[ArenaShopItem, ...] = (
    ArenaShopItem("joker_h_10", "10 Mảnh Joker Anh Hùng (H)", "👑", "Dùng thay thế mảnh Rồng Heroic khi triệu hồi/nâng sao.", 900, 1, "joker", "H", 10),
    ArenaShopItem("joker_m_15", "15 Mảnh Joker Thần Thoại (M)", "✨", "Dùng thay thế mảnh Rồng Mythical khi nâng sao.", 650, 2, "joker", "M", 15),
    ArenaShopItem("joker_l_20", "20 Mảnh Joker Huyền Thoại (L)", "🌟", "Dùng thay thế mảnh Rồng Legendary.", 420, 2, "joker", "L", 20),
    ArenaShopItem("perk_phoenix", "Ngọc Phượng Hoàng ×1", "🔥", "Hồi sinh 1 lần trong trận khi rồng bị hạ gục.", 750, 1, "perk", "phoenix", 1),
    ArenaShopItem("perk_damage", "Ngọc Sát Thương ×1", "⚔️", "Tăng vĩnh viễn chỉ số ATK cho rồng được khảm.", 550, 2, "perk", "damage", 1),
    ArenaShopItem("perk_health", "Ngọc Sinh Mệnh ×1", "💚", "Tăng vĩnh viễn chỉ số HP cho rồng được khảm.", 550, 2, "perk", "health", 1),
    ArenaShopItem("food_crate", "Rương 40,000 Trái Cây", "🍖", "Nguồn lương thực lớn để nâng cấp Rồng Trụ Cột.", 240, 5, "food", "food", 40_000),
    ArenaShopItem("gold_crate", "Rương 120,000 Vàng", "🪙", "Vàng trực tiếp đầu tư Chuồng, Thánh Điện & Rèn.", 200, 5, "gold", "gold", 120_000),
)
ARENA_SHOP_BY_ID: dict[str, ArenaShopItem] = {it.item_id: it for it in ARENA_SHOP_ITEMS}


def vn_day_key(ts: int | None = None) -> str:
    dt = datetime.datetime.fromtimestamp(int(ts if ts is not None else time.time()), tz=VN_TZ)
    return dt.strftime("%Y-%m-%d")


def vn_day_start_ts(ts: int | None = None) -> int:
    dt = datetime.datetime.fromtimestamp(int(ts if ts is not None else time.time()), tz=VN_TZ)
    start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(start.timestamp())


def get_elo_production_modifier(elo: int) -> dict[str, Any]:
    """Return Gold & Food production multiplier bonus/penalty based on Arena ELO milestones."""
    e = int(elo)
    if e >= 3000:
        return {
            "elo": e,
            "bonus_pct": 0.10,
            "pct_int": 10,
            "tier": "glory_3000",
            "label_vi": "🏆 Mốc ELO ≥3000: +10% Vàng & Trái Cây",
        }
    if e >= 2000:
        return {
            "elo": e,
            "bonus_pct": 0.05,
            "pct_int": 5,
            "tier": "master_2000",
            "label_vi": "⚔️ Mốc ELO ≥2000: +5% Vàng & Trái Cây",
        }
    if e < 300:
        return {
            "elo": e,
            "bonus_pct": -0.10,
            "pct_int": -10,
            "tier": "penalty_300",
            "label_vi": "🔻 ELO <300: Phạt -10% Vàng & Trái Cây",
        }
    if e < 500:
        return {
            "elo": e,
            "bonus_pct": -0.05,
            "pct_int": -5,
            "tier": "penalty_500",
            "label_vi": "⚠️ ELO <500: Phạt -5% Vàng & Trái Cây",
        }
    return {
        "elo": e,
        "bonus_pct": 0.0,
        "pct_int": 0,
        "tier": "neutral",
        "label_vi": "",
    }


def tier_for_elo(elo: int) -> EloTierSpec:
    e = int(elo)
    for t in ELO_TIERS:
        if e >= t.min_elo:
            return t
    return ELO_TIERS[-1]


async def get_guild_elo_standings(db: aiosqlite.Connection) -> dict[str, Any]:
    """Compute live Guild ELO Domination War standings between Hỏa Diệm Hội & Băng Nguyệt Hội."""
    cur = await db.execute(
        """
        SELECT am.alliance_id, COUNT(*) AS members, COALESCE(SUM(p.arena_elo), 0) AS total_elo,
               COALESCE(AVG(p.arena_elo), 0) AS avg_elo
        FROM alliance_members am
        JOIN players p ON p.user_id = am.user_id
        GROUP BY am.alliance_id
        """
    )
    rows = {str(r["alliance_id"]): dict(r) for r in await cur.fetchall()}

    guilds: list[dict[str, Any]] = []
    for aid in ("solar_vanguard", "frost_legion"):
        adef = ALLIANCES_BY_ID[aid]
        r = rows.get(aid) or {"members": 0, "total_elo": 0, "avg_elo": 0}
        guilds.append(
            {
                "alliance_id": aid,
                "name_vi": adef.name_vi,
                "emoji": adef.emoji,
                "members": int(r["members"]),
                "total_elo": int(r["total_elo"]),
                "avg_elo": int(round(float(r["avg_elo"] or 0))),
            }
        )

    leader_id: str | None = None
    if guilds[0]["total_elo"] > guilds[1]["total_elo"] and guilds[0]["members"] > 0:
        leader_id = guilds[0]["alliance_id"]
    elif guilds[1]["total_elo"] > guilds[0]["total_elo"] and guilds[1]["members"] > 0:
        leader_id = guilds[1]["alliance_id"]

    lead_margin = abs(guilds[0]["total_elo"] - guilds[1]["total_elo"])
    return {
        "guilds": guilds,
        "leader_alliance_id": leader_id,
        "leader_name_vi": ALLIANCES_BY_ID[leader_id].name_vi if leader_id else "Đang Hòa",
        "leader_emoji": ALLIANCES_BY_ID[leader_id].emoji if leader_id else "⚖️",
        "lead_margin": lead_margin,
        "buffs": {
            "gold_pct": int(GUILD_DOMINANCE_GOLD_BONUS * 100),
            "food_pct": int(GUILD_DOMINANCE_FOOD_BONUS * 100),
            "boss_dmg_pct": int(GUILD_DOMINANCE_BOSS_DMG_BONUS * 100),
        },
    }


async def get_guild_elo_dominance_bonus(db: aiosqlite.Connection, user_id: int) -> dict[str, Any]:
    """Check if user belongs to the currently leading ELO guild for live passive buffs."""
    standings = await get_guild_elo_standings(db)
    leader_id = standings["leader_alliance_id"]
    if not leader_id:
        return {"has_buff": False, "gold_bonus": 0.0, "food_bonus": 0.0, "boss_dmg_mult": 1.0, "alliance_id": None}
    cur = await db.execute("SELECT alliance_id FROM alliance_members WHERE user_id = ?", (user_id,))
    row = await cur.fetchone()
    my_aid = str(row["alliance_id"]) if row is not None else None
    has_buff = bool(my_aid and my_aid == leader_id)
    return {
        "has_buff": has_buff,
        "gold_bonus": GUILD_DOMINANCE_GOLD_BONUS if has_buff else 0.0,
        "food_bonus": GUILD_DOMINANCE_FOOD_BONUS if has_buff else 0.0,
        "boss_dmg_mult": (1.0 + GUILD_DOMINANCE_BOSS_DMG_BONUS) if has_buff else 1.0,
        "alliance_id": my_aid,
        "leader_alliance_id": leader_id,
    }


async def get_revenge_attacker_ids(db: aiosqlite.Connection, user_id: int, now: int | None = None) -> set[int]:
    """Return user_ids who defeated `user_id` as challenger in PvP within the last 24h."""
    ts = int(now if now is not None else time.time())
    cur = await db.execute(
        """
        SELECT DISTINCT p1_id FROM arena_matches
        WHERE p2_id = ? AND winner_id = p1_id AND created_at >= ?
        """,
        (user_id, ts - REVENGE_WINDOW_SEC),
    )
    return {int(r["p1_id"]) for r in await cur.fetchall() if r["p1_id"] is not None}


async def get_elo_war_snapshot(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    day_key = vn_day_key(ts)
    week_id, _ = get_current_week_info(ts)

    p_cur = await db.execute("SELECT arena_elo, arena_coins FROM players WHERE user_id = ?", (user_id,))
    prow = await p_cur.fetchone()
    if prow is None:
        raise ValueError("Không tìm thấy người chơi.")
    my_elo = int(prow["arena_elo"])
    my_coins = int(prow["arena_coins"] or 0)

    rank_cur = await db.execute(
        "SELECT COUNT(*) + 1 FROM players WHERE arena_elo > ?",
        (my_elo,),
    )
    my_rank = int((await rank_cur.fetchone())[0])
    tier = tier_for_elo(my_elo)
    rank_coins, rank_gold = TOP_RANK_BONUS.get(my_rank, (0, 0))
    total_daily_coins = tier.daily_coins + rank_coins
    total_daily_gold = tier.daily_gold + rank_gold

    cl_cur = await db.execute(
        "SELECT 1 FROM arena_tribute_claims WHERE user_id = ? AND day_key = ?",
        (user_id, day_key),
    )
    tribute_claimed = (await cl_cur.fetchone()) is not None

    standings = await get_guild_elo_standings(db)
    am_cur = await db.execute("SELECT alliance_id FROM alliance_members WHERE user_id = ?", (user_id,))
    am_row = await am_cur.fetchone()
    my_aid = str(am_row["alliance_id"]) if am_row else None
    has_dominance_buff = bool(my_aid and standings["leader_alliance_id"] == my_aid)

    revenge_ids = await get_revenge_attacker_ids(db, user_id, now=ts)

    # Enemy guild targets (highlight bounty when enemy_elo > my_elo)
    bounty_targets: list[dict[str, Any]] = []
    if my_aid:
        e_cur = await db.execute(
            """
            SELECT p.user_id, p.username, p.arena_elo, am.alliance_id
            FROM alliance_members am
            JOIN players p ON p.user_id = am.user_id
            WHERE am.alliance_id != ?
            ORDER BY p.arena_elo DESC
            """,
            (my_aid,),
        )
        for r in await e_cur.fetchall():
            uid = int(r["user_id"])
            elo_val = int(r["arena_elo"])
            is_bounty = (elo_val - my_elo) >= BOUNTY_ELO_DIFF
            is_revenge = uid in revenge_ids
            bounty_targets.append(
                {
                    "user_id": uid,
                    "username": r["username"] or f"Player {uid}",
                    "arena_elo": elo_val,
                    "alliance_id": str(r["alliance_id"]),
                    "is_bounty": is_bounty,
                    "is_revenge": is_revenge,
                    "coin_reward": ENEMY_GUILD_WIN_COINS + (BOUNTY_HIGH_ELO_WIN_COINS if is_bounty else 0) + (REVENGE_WIN_COINS if is_revenge else 0),
                }
            )

    # Shop purchase counts this week
    sh_cur = await db.execute(
        "SELECT item_id, qty FROM arena_shop_purchases WHERE user_id = ? AND week_id = ?",
        (user_id, week_id),
    )
    bought_map = {str(r["item_id"]): int(r["qty"]) for r in await sh_cur.fetchall()}
    shop_items = [
        {
            "item_id": it.item_id,
            "name_vi": it.name_vi,
            "emoji": it.emoji,
            "desc_vi": it.desc_vi,
            "cost_coins": it.cost_coins,
            "weekly_limit": it.weekly_limit,
            "bought_this_week": bought_map.get(it.item_id, 0),
            "remaining": max(0, it.weekly_limit - bought_map.get(it.item_id, 0)),
            "can_buy": my_coins >= it.cost_coins and bought_map.get(it.item_id, 0) < it.weekly_limit,
        }
        for it in ARENA_SHOP_ITEMS
    ]

    prod_mod = get_elo_production_modifier(my_elo)
    return {
        "day_key": day_key,
        "week_id": week_id,
        "arena_elo": my_elo,
        "arena_coins": my_coins,
        "elo_rank": my_rank,
        "production_mod": prod_mod,
        "tier": {
            "tier_id": tier.tier_id,
            "name_vi": tier.name_vi,
            "emoji": tier.emoji,
            "color": tier.color,
            "min_elo": tier.min_elo,
        },
        "tribute": {
            "claimed_today": tribute_claimed,
            "base_coins": tier.daily_coins,
            "rank_bonus_coins": rank_coins,
            "total_coins": total_daily_coins,
            "base_gold": tier.daily_gold,
            "rank_bonus_gold": rank_gold,
            "total_gold": total_daily_gold,
        },
        "my_alliance_id": my_aid,
        "has_dominance_buff": has_dominance_buff,
        "guild_war": standings,
        "revenge_user_ids": sorted(revenge_ids),
        "bounty_targets": bounty_targets,
        "shop": shop_items,
    }


async def claim_daily_elo_tribute(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    day_key = vn_day_key(ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        ins = await db.execute(
            """
            INSERT OR IGNORE INTO arena_tribute_claims (user_id, day_key, elo_snapshot, coins_granted, gold_granted, claimed_at)
            VALUES (?, ?, 0, 0, 0, ?)
            """,
            (user_id, day_key, ts),
        )
        if ins.rowcount != 1:
            raise ValueError("Bạn đã nhận Cống Phẩm ELO hôm nay rồi! Quay lại vào ngày mai nhé.")

        p_cur = await db.execute("SELECT arena_elo, arena_coins FROM players WHERE user_id = ?", (user_id,))
        prow = await p_cur.fetchone()
        if prow is None:
            raise ValueError("Không tìm thấy tài khoản người chơi.")
        my_elo = int(prow["arena_elo"])
        rank_cur = await db.execute("SELECT COUNT(*) + 1 FROM players WHERE arena_elo > ?", (my_elo,))
        my_rank = int((await rank_cur.fetchone())[0])

        tier = tier_for_elo(my_elo)
        rank_coins, rank_gold = TOP_RANK_BONUS.get(my_rank, (0, 0))
        coins = tier.daily_coins + rank_coins
        gold = tier.daily_gold + rank_gold

        await db.execute(
            """
            UPDATE arena_tribute_claims
            SET elo_snapshot = ?, coins_granted = ?, gold_granted = ?
            WHERE user_id = ? AND day_key = ?
            """,
            (my_elo, coins, gold, user_id, day_key),
        )
        await db.execute(
            "UPDATE players SET arena_coins = arena_coins + ?, updated_at = ? WHERE user_id = ?",
            (coins, ts, user_id),
        )
        new_gold = await mutate_currency_in_tx(
            db, user_id, "gold", gold, reason=f"elo_tribute:{day_key}", ref_id=f"elo_trib:{user_id}:{day_key}", ts=ts
        )
        c_cur = await db.execute("SELECT arena_coins FROM players WHERE user_id = ?", (user_id,))
        new_coins = int((await c_cur.fetchone())[0])
        await db.execute("COMMIT")
        return {
            "day_key": day_key,
            "tier_name": f"{tier.emoji} {tier.name_vi}",
            "elo_rank": my_rank,
            "coins_gained": coins,
            "gold_gained": gold,
            "new_arena_coins": new_coins,
            "new_gold": new_gold,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def buy_arena_shop_item(
    db: aiosqlite.Connection,
    user_id: int,
    item_id: str,
    now: int | None = None,
) -> dict[str, Any]:
    spec = ARENA_SHOP_BY_ID.get(str(item_id or "").strip())
    if spec is None:
        raise ValueError("Vật phẩm không tồn tại trong Cửa Hàng Vinh Quang.")
    ts = int(now if now is not None else time.time())
    week_id, _ = get_current_week_info(ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        p_cur = await db.execute("SELECT arena_coins FROM players WHERE user_id = ?", (user_id,))
        prow = await p_cur.fetchone()
        if prow is None:
            raise ValueError("Không tìm thấy người chơi.")
        cur_coins = int(prow["arena_coins"] or 0)
        if cur_coins < spec.cost_coins:
            raise ValueError(f"Không đủ Xu Vinh Quang (đang có {cur_coins:,}, cần {spec.cost_coins:,}).")

        b_cur = await db.execute(
            "SELECT qty FROM arena_shop_purchases WHERE user_id = ? AND week_id = ? AND item_id = ?",
            (user_id, week_id, spec.item_id),
        )
        brow = await b_cur.fetchone()
        bought = int(brow["qty"]) if brow else 0
        if bought >= spec.weekly_limit:
            raise ValueError(f"Bạn đã mua tối đa {spec.weekly_limit}/{spec.weekly_limit} lần tuần này!")

        new_coins = cur_coins - spec.cost_coins
        await db.execute(
            "UPDATE players SET arena_coins = ?, updated_at = ? WHERE user_id = ?",
            (new_coins, ts, user_id),
        )
        await db.execute(
            """
            INSERT INTO arena_shop_purchases (user_id, week_id, item_id, qty, updated_at)
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT(user_id, week_id, item_id) DO UPDATE SET qty = qty + 1, updated_at = excluded.updated_at
            """,
            (user_id, week_id, spec.item_id, ts),
        )

        ref = f"arena_shop:{user_id}:{week_id}:{spec.item_id}:{bought + 1}"
        if spec.reward_kind == "joker":
            await grant_joker_orbs_in_tx(db, user_id, spec.reward_key, spec.reward_amount)
        elif spec.reward_kind == "perk":
            await grant_perk_in_tx(db, user_id, spec.reward_key, spec.reward_amount)
        elif spec.reward_kind == "food":
            await mutate_currency_in_tx(db, user_id, "food", spec.reward_amount, reason=f"arena_shop:{spec.item_id}", ref_id=ref, ts=ts)
        elif spec.reward_kind == "gold":
            await mutate_currency_in_tx(db, user_id, "gold", spec.reward_amount, reason=f"arena_shop:{spec.item_id}", ref_id=ref, ts=ts)

        await db.execute("COMMIT")
        return {
            "item_id": spec.item_id,
            "name_vi": spec.name_vi,
            "cost_coins": spec.cost_coins,
            "new_arena_coins": new_coins,
            "bought_this_week": bought + 1,
            "weekly_limit": spec.weekly_limit,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
