from __future__ import annotations

import datetime
import time
from dataclasses import dataclass
from typing import Any

import aiosqlite

from bot.engine.alliance_engine import ALLIANCES_BY_ID, ensure_alliances_and_cycle
from bot.engine.alliance_roles import (
    ALLIANCE_LEVEL_XP,
    calc_alliance_level,
    ensure_alliance_leaders,
    get_member_role,
)
from bot.engine.arena_rules import get_current_week_info
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.joker_engine import grant_joker_orbs_in_tx
from bot.engine.perk_rank_engine import grant_perk_in_tx

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

DAILY_DONATION_LIMIT = 5
MAX_GUILD_SKILL_LEVEL = 10

# Per-level Guild Fund cost for ONE skill (Lv.0->1 .. Lv.9->10).
# Sum = 35,000 per skill; all 6 skills = 210,000 Guild Fund (~50-58 days for an active 6-member guild!).
GUILD_SKILL_LEVEL_COSTS: tuple[int, ...] = (
    800,
    1_300,
    1_900,
    2_500,
    3_200,
    3_900,
    4_600,
    5_200,
    5_600,
    6_000,
)


@dataclass(frozen=True)
class DonationOption:
    currency: str  # "gold" | "food"
    name_vi: str
    emoji: str
    cost: int
    fund_gain: int
    coins_gain: int
    xp_gain: int
    boss_energy_gain: int


DONATION_OPTIONS: dict[str, DonationOption] = {
    "gold": DonationOption(
        currency="gold",
        name_vi="Cống Hiến Vàng",
        emoji="🪙",
        cost=50_000,
        fund_gain=100,
        coins_gain=60,
        xp_gain=30,
        boss_energy_gain=20,
    ),
    "food": DonationOption(
        currency="food",
        name_vi="Cống Hiến Trái Cây",
        emoji="🍖",
        cost=20_000,
        fund_gain=120,
        coins_gain=75,
        xp_gain=35,
        boss_energy_gain=25,
    ),
}


@dataclass(frozen=True)
class GuildSkillSpec:
    skill_id: str
    name_vi: str
    emoji: str
    color: str
    short_stat: str
    desc_vi: str
    per_level_label: str
    max_level: int = MAX_GUILD_SKILL_LEVEL


GUILD_SKILLS: tuple[GuildSkillSpec, ...] = (
    GuildSkillSpec(
        skill_id="atk",
        name_vi="Chiến Hồn Bang",
        emoji="⚔️",
        color="#f87171",
        short_stat="ATK",
        desc_vi="Tăng vĩnh viễn chỉ số Tấn Công (ATK) cho mọi rồng của thành viên trong toàn bộ chế độ chiến đấu.",
        per_level_label="+1.5% ATK / cấp (tối đa +15%)",
    ),
    GuildSkillSpec(
        skill_id="hp",
        name_vi="Huyết Mạch Bang",
        emoji="❤️",
        color="#34d399",
        short_stat="HP",
        desc_vi="Tăng vĩnh viễn Máu Tối Đa (HP) cho toàn bộ đội hình rồng của thành viên Bang.",
        per_level_label="+1.5% HP / cấp (tối đa +15%)",
    ),
    GuildSkillSpec(
        skill_id="def",
        name_vi="Thiết Giáp Hộ Thể",
        emoji="🛡️",
        color="#60a5fa",
        short_stat="DEF",
        desc_vi="Giảm trực tiếp sát thương gánh chịu trong giao tranh PvP, Boss, Mỏ Khoáng và Tháp Vực Sâu.",
        per_level_label="-1.0% sát thương nhận / cấp (tối đa -10%)",
    ),
    GuildSkillSpec(
        skill_id="spd",
        name_vi="Thần Hành Tốc Chiến",
        emoji="⚡",
        color="#38bdf8",
        short_stat="SPD",
        desc_vi="Tăng trực tiếp Tốc Độ (SPD) để giành quyền ra đòn trước trong Arena & Công Mỏ.",
        per_level_label="+2 SPD / cấp (tối đa +20 SPD)",
    ),
    GuildSkillSpec(
        skill_id="boss_crit",
        name_vi="Tụ Lực Diệt Thần",
        emoji="🎯",
        color="#fbbf24",
        short_stat="CRIT & BOSS",
        desc_vi="Tăng tỉ lệ Chí Mạng (x1.5 DMG) mọi trận và tăng sát thương gây lên Boss Thế Giới & Thần Thú Bang.",
        per_level_label="+0.5% CRIT & +1.5% DMG Boss / cấp",
    ),
    GuildSkillSpec(
        skill_id="economy",
        name_vi="Phồn Vinh Kinh Tế",
        emoji="💰",
        color="#facc15",
        short_stat="KINH TẾ",
        desc_vi="Gia tăng sản lượng khai thác Mỏ Khoáng Bang Hội và sản lượng thu hoạch Vàng/Trái Cây trên Đảo.",
        per_level_label="+2.0% Mỏ Khoáng & +1.5% Thu Hoạch Đảo / cấp",
    ),
)
GUILD_SKILLS_BY_ID: dict[str, GuildSkillSpec] = {s.skill_id: s for s in GUILD_SKILLS}


@dataclass(frozen=True)
class GuildShopItem:
    item_id: str
    name_vi: str
    emoji: str
    desc_vi: str
    cost_coins: int
    weekly_limit: int
    reward_kind: str  # joker | perk | food | gold
    reward_key: str
    reward_amount: int


# STRICT 0-GEM RULE: Guild Shop never grants Gems, Golden Nets, or Breed Stones!
GUILD_SHOP_ITEMS: tuple[GuildShopItem, ...] = (
    GuildShopItem("gshop_joker_h_5", "5 Mảnh Joker Anh Hùng (H)", "👑", "Thay thế mảnh Rồng Heroic khi triệu hồi/nâng sao.", 520, 1, "joker", "H", 5),
    GuildShopItem("gshop_joker_m_10", "10 Mảnh Joker Thần Thoại (M)", "✨", "Thay thế mảnh Rồng Mythical khi nâng sao.", 450, 2, "joker", "M", 10),
    GuildShopItem("gshop_joker_l_15", "15 Mảnh Joker Huyền Thoại (L)", "🌟", "Thay thế mảnh Rồng Legendary.", 320, 2, "joker", "L", 15),
    GuildShopItem("gshop_joker_e_15", "15 Mảnh Joker Sử Thi (E)", "💜", "Thay thế mảnh Rồng Epic.", 180, 3, "joker", "E", 15),
    GuildShopItem("gshop_perk_phoenix", "Ngọc Phượng Hoàng ×1", "🔥", "Hồi sinh 1 lần trong trận khi rồng bị hạ gục.", 620, 1, "perk", "phoenix", 1),
    GuildShopItem("gshop_perk_damage", "Ngọc Công Phá ×1", "⚔️", "Tăng vĩnh viễn ATK cho rồng được khảm.", 420, 2, "perk", "damage", 1),
    GuildShopItem("gshop_perk_health", "Ngọc Sinh Mệnh ×1", "❤️", "Tăng vĩnh viễn HP cho rồng được khảm.", 420, 2, "perk", "health", 1),
    GuildShopItem("gshop_perk_breeding", "Ngọc Lai Tạo ×1", "🥚", "Tăng tỉ lệ ra rồng hiếm & Pure/Primal khi lai.", 360, 2, "perk", "breeding", 1),
    GuildShopItem("gshop_food_crate", "Rương 35,000 Trái Cây", "🍖", "Nguồn lương thực dồi dào cho đội hình rồng.", 180, 5, "food", "food", 35_000),
    GuildShopItem("gshop_gold_crate", "Rương 100,000 Vàng", "🪙", "Vàng trực tiếp đầu tư Chuồng, Điện Thờ & Lò Rèn.", 150, 5, "gold", "gold", 100_000),
)
GUILD_SHOP_BY_ID: dict[str, GuildShopItem] = {it.item_id: it for it in GUILD_SHOP_ITEMS}


def vn_day_key(ts: int | None = None) -> str:
    dt = datetime.datetime.fromtimestamp(int(ts if ts is not None else time.time()), tz=VN_TZ)
    return dt.strftime("%Y-%m-%d")


def calc_skill_upgrade_cost(current_level: int) -> int:
    lv = int(current_level)
    if lv < 0 or lv >= MAX_GUILD_SKILL_LEVEL:
        return 0
    return int(GUILD_SKILL_LEVEL_COSTS[lv])


def compute_bonuses_from_skill_levels(
    skill_levels: dict[str, int] | None,
    alliance_id: str | None = None,
) -> dict[str, Any]:
    """Pure computation of all Guild Tech combat & economy modifiers from skill level map."""
    lv = {s.skill_id: max(0, min(MAX_GUILD_SKILL_LEVEL, int((skill_levels or {}).get(s.skill_id, 0)))) for s in GUILD_SKILLS}
    return {
        "alliance_id": alliance_id,
        "skills": lv,
        "atk_pct": round(lv["atk"] * 0.015, 4),
        "hp_pct": round(lv["hp"] * 0.015, 4),
        "def_pct": round(lv["def"] * 0.010, 4),
        "spd_flat": lv["spd"] * 2,
        "crit_add": round(lv["boss_crit"] * 0.005, 4),
        "boss_dmg_pct": round(lv["boss_crit"] * 0.015, 4),
        "mine_bonus_pct": round(lv["economy"] * 0.020, 4),
        "harvest_bonus_pct": round(lv["economy"] * 0.015, 4),
    }


EMPTY_GUILD_BONUSES: dict[str, Any] = compute_bonuses_from_skill_levels(None, alliance_id=None)


async def append_guild_log_in_tx(
    db: aiosqlite.Connection,
    alliance_id: str,
    category: str,
    message_vi: str,
    actor_id: int | None = None,
    ts: int | None = None,
) -> None:
    now_ts = int(ts if ts is not None else time.time())
    await db.execute(
        """
        INSERT INTO guild_logs (alliance_id, category, actor_id, message_vi, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (alliance_id, category, actor_id, message_vi[:260], now_ts),
    )


async def get_guild_logs(
    db: aiosqlite.Connection,
    alliance_id: str,
    limit: int = 25,
) -> list[dict[str, Any]]:
    cur = await db.execute(
        """
        SELECT log_id, alliance_id, category, actor_id, message_vi, created_at
        FROM guild_logs
        WHERE alliance_id = ?
        ORDER BY created_at DESC, log_id DESC
        LIMIT ?
        """,
        (alliance_id, max(1, min(60, int(limit)))),
    )
    return [dict(r) for r in await cur.fetchall()]


async def get_alliance_skill_levels(
    db: aiosqlite.Connection,
    alliance_id: str,
) -> dict[str, int]:
    cur = await db.execute(
        "SELECT skill_id, level FROM guild_skills WHERE alliance_id = ?",
        (alliance_id,),
    )
    raw = {str(r["skill_id"]): int(r["level"]) for r in await cur.fetchall()}
    return {s.skill_id: max(0, min(MAX_GUILD_SKILL_LEVEL, raw.get(s.skill_id, 0))) for s in GUILD_SKILLS}


async def get_player_guild_bonuses(
    db: aiosqlite.Connection,
    user_id: int,
) -> dict[str, Any]:
    """Load active Guild Skill bonuses for a single player (zero side effects)."""
    cur = await db.execute("SELECT alliance_id FROM alliance_members WHERE user_id = ?", (int(user_id),))
    row = await cur.fetchone()
    if row is None:
        return dict(EMPTY_GUILD_BONUSES)
    aid = str(row["alliance_id"])
    levels = await get_alliance_skill_levels(db, aid)
    return compute_bonuses_from_skill_levels(levels, alliance_id=aid)


async def get_players_guild_bonuses_map(
    db: aiosqlite.Connection,
    user_ids: list[int],
) -> dict[int, dict[str, Any]]:
    """Batch-load Guild Skill bonuses for multiple players (2 tiny queries, zero N+1)."""
    clean = list(dict.fromkeys(int(u) for u in user_ids))
    out: dict[int, dict[str, Any]] = {u: dict(EMPTY_GUILD_BONUSES) for u in clean}
    if not clean:
        return out

    placeholders = ",".join("?" for _ in clean)
    mcur = await db.execute(
        f"SELECT user_id, alliance_id FROM alliance_members WHERE user_id IN ({placeholders})",
        tuple(clean),
    )
    user_to_aid = {int(r["user_id"]): str(r["alliance_id"]) for r in await mcur.fetchall()}
    if not user_to_aid:
        return out

    scur = await db.execute("SELECT alliance_id, skill_id, level FROM guild_skills")
    skills_by_aid: dict[str, dict[str, int]] = {}
    for r in await scur.fetchall():
        skills_by_aid.setdefault(str(r["alliance_id"]), {})[str(r["skill_id"])] = int(r["level"])

    bonuses_by_aid: dict[str, dict[str, Any]] = {
        aid: compute_bonuses_from_skill_levels(skills_by_aid.get(aid), alliance_id=aid)
        for aid in set(user_to_aid.values())
    }
    for uid, aid in user_to_aid.items():
        out[uid] = bonuses_by_aid[aid]
    return out


async def donate_to_guild(
    db: aiosqlite.Connection,
    user_id: int,
    currency: str = "gold",
    now: int | None = None,
) -> dict[str, Any]:
    """
    Daily Guild Donation (max 5/day/player):
    Spends Gold (50k) or Food (20k) -> grants Guild Fund, Guild Coins, Alliance XP, and Guild Boss Summon Energy.
    """
    key = str(currency or "gold").strip().lower()
    opt = DONATION_OPTIONS.get(key)
    if opt is None:
        raise ValueError("Chỉ hỗ trợ cống hiến bằng Vàng (`gold`) hoặc Trái Cây (`food`)!")

    ts = int(now if now is not None else time.time())
    day_key = vn_day_key(ts)
    await ensure_alliances_and_cycle(db, now=ts)
    await ensure_alliance_leaders(db, now=ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        mcur = await db.execute("SELECT alliance_id FROM alliance_members WHERE user_id = ?", (user_id,))
        mrow = await mcur.fetchone()
        if mrow is None:
            raise ValueError("Bạn cần gia nhập Bang Hội trước khi Cống Hiến!")
        aid = str(mrow["alliance_id"])

        cnt_cur = await db.execute(
            "SELECT COUNT(*) FROM guild_donations WHERE user_id = ? AND day_key = ?",
            (user_id, day_key),
        )
        used_today = int((await cnt_cur.fetchone())[0] or 0)
        if used_today >= DAILY_DONATION_LIMIT:
            raise ValueError(
                f"Bạn đã dùng hết **{DAILY_DONATION_LIMIT}/{DAILY_DONATION_LIMIT}** lượt Cống Hiến Bang hôm nay! Quay lại vào ngày mai nhé."
            )

        new_bal = await mutate_currency_in_tx(
            db,
            user_id,
            opt.currency,  # type: ignore[arg-type]
            -opt.cost,
            reason=f"guild_donate:{aid}:{opt.currency}",
            ts=ts,
        )
        await db.execute(
            "UPDATE players SET guild_coins = guild_coins + ?, updated_at = ? WHERE user_id = ?",
            (opt.coins_gain, ts, user_id),
        )
        await db.execute(
            """
            INSERT INTO alliance_meta (alliance_id, notice_vi, total_xp, guild_fund, boss_energy, xp_reset_v2, updated_by, updated_at)
            VALUES (?, ?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(alliance_id) DO UPDATE SET
                total_xp = total_xp + excluded.total_xp,
                guild_fund = guild_fund + excluded.guild_fund,
                boss_energy = boss_energy + excluded.boss_energy,
                updated_at = excluded.updated_at
            """,
            (aid, ALLIANCES_BY_ID[aid].motto_vi, opt.xp_gain, opt.fund_gain, opt.boss_energy_gain, user_id, ts),
        )
        await db.execute(
            """
            INSERT INTO guild_donations (user_id, alliance_id, day_key, currency, amount_spent, fund_added, coins_gained, xp_added, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, aid, day_key, opt.currency, opt.cost, opt.fund_gain, opt.coins_gain, opt.xp_gain, ts),
        )

        ucur = await db.execute("SELECT username, guild_coins FROM players WHERE user_id = ?", (user_id,))
        urow = await ucur.fetchone()
        uname = urow["username"] if urow else f"Player {user_id}"
        new_gcoins = int(urow["guild_coins"] or 0) if urow else opt.coins_gain

        acur = await db.execute(
            "SELECT total_xp, guild_fund, boss_energy FROM alliance_meta WHERE alliance_id = ?",
            (aid,),
        )
        arow = await acur.fetchone()
        total_xp = int(arow["total_xp"] or 0)
        guild_fund = int(arow["guild_fund"] or 0)
        boss_energy = int(arow["boss_energy"] or 0)
        new_lv, _, next_xp = calc_alliance_level(total_xp)

        await append_guild_log_in_tx(
            db,
            aid,
            "donate",
            f"{opt.emoji} {uname} cống hiến {opt.cost:,} {'Vàng' if opt.currency == 'gold' else 'Trái Cây'} (+{opt.fund_gain} Quỹ, +{opt.xp_gain} XP, +{opt.boss_energy_gain} NL Thần Thú).",
            actor_id=user_id,
            ts=ts,
        )
        await db.execute("COMMIT")
        return {
            "alliance_id": aid,
            "currency": opt.currency,
            "amount_spent": opt.cost,
            "new_currency_balance": new_bal,
            "fund_added": opt.fund_gain,
            "coins_gained": opt.coins_gain,
            "xp_added": opt.xp_gain,
            "boss_energy_added": opt.boss_energy_gain,
            "donations_used": used_today + 1,
            "donations_left": max(0, DAILY_DONATION_LIMIT - (used_today + 1)),
            "new_guild_coins": new_gcoins,
            "guild_fund": guild_fund,
            "guild_level": new_lv,
            "guild_xp": total_xp,
            "next_level_xp": next_xp,
            "boss_energy": boss_energy,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def upgrade_guild_skill(
    db: aiosqlite.Connection,
    actor_id: int,
    skill_id: str,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Upgrade a Guild-wide Skill using shared Guild Fund (`alliance_meta.guild_fund`).
    - Strict RBAC: Only Bang Chủ (`leader`) or Bang Phó (`co_leader`)!
    - Skill level is capped by current Guild Level (`Lv.1..Lv.10`), preventing instant rush before leveling the Guild.
    """
    sid = str(skill_id or "").strip().lower()
    spec = GUILD_SKILLS_BY_ID.get(sid)
    if spec is None:
        raise ValueError(f"Kỹ năng Bang không tồn tại: {skill_id}")

    ts = int(now if now is not None else time.time())
    await ensure_alliances_and_cycle(db, now=ts)
    await ensure_alliance_leaders(db, now=ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        aid, role = await get_member_role(db, actor_id)
        if aid is None:
            raise ValueError("Bạn chưa gia nhập Bang Hội nào.")
        if role not in ("leader", "co_leader"):
            raise ValueError("🚫 Chỉ **👑 Bang Chủ** hoặc **⚔️ Bang Phó** mới có quyền dùng Quỹ Bang nâng Kỹ Năng Bang!")

        mcur = await db.execute(
            "SELECT total_xp, guild_fund FROM alliance_meta WHERE alliance_id = ?",
            (aid,),
        )
        mrow = await mcur.fetchone()
        total_xp = int(mrow["total_xp"] or 0) if mrow else 0
        guild_fund = int(mrow["guild_fund"] or 0) if mrow else 0
        guild_lv, _, _ = calc_alliance_level(total_xp)

        scur = await db.execute(
            "SELECT level FROM guild_skills WHERE alliance_id = ? AND skill_id = ?",
            (aid, sid),
        )
        srow = await scur.fetchone()
        old_lv = int(srow["level"]) if srow else 0
        if old_lv >= spec.max_level:
            raise ValueError(f"{spec.emoji} **{spec.name_vi}** đã đạt cấp tối đa Lv.{spec.max_level}!")

        next_lv = old_lv + 1
        if next_lv > guild_lv:
            req_xp = ALLIANCE_LEVEL_XP[next_lv - 1]
            raise ValueError(
                f"🔒 Cần **Bang Hội đạt Cấp {next_lv}** (mốc `{req_xp:,} XP`, hiện tại Bang Cấp {guild_lv}) để mở khóa **{spec.name_vi} Lv.{next_lv}**!"
            )

        cost = calc_skill_upgrade_cost(old_lv)
        if guild_fund < cost:
            raise ValueError(
                f"Không đủ Quỹ Bang để nâng **{spec.name_vi} Lv.{next_lv}** (đang có `{guild_fund:,}`, cần `{cost:,}` Quỹ Bang)."
            )

        new_fund = guild_fund - cost
        await db.execute(
            "UPDATE alliance_meta SET guild_fund = ?, updated_at = ? WHERE alliance_id = ?",
            (new_fund, ts, aid),
        )
        await db.execute(
            """
            INSERT INTO guild_skills (alliance_id, skill_id, level, updated_by, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(alliance_id, skill_id) DO UPDATE SET
                level = excluded.level,
                updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
            """,
            (aid, sid, next_lv, actor_id, ts),
        )

        ucur = await db.execute("SELECT username FROM players WHERE user_id = ?", (actor_id,))
        urow = await ucur.fetchone()
        actor_name = urow["username"] if urow else f"Player {actor_id}"
        await append_guild_log_in_tx(
            db,
            aid,
            "skill",
            f"⚡ {actor_name} nâng {spec.emoji} {spec.name_vi} lên Lv.{next_lv}/{spec.max_level} (-{cost:,} Quỹ Bang)!",
            actor_id=actor_id,
            ts=ts,
        )
        await db.execute("COMMIT")
        return {
            "alliance_id": aid,
            "skill_id": sid,
            "skill_name": spec.name_vi,
            "emoji": spec.emoji,
            "old_level": old_lv,
            "new_level": next_lv,
            "max_level": spec.max_level,
            "cost_fund": cost,
            "new_guild_fund": new_fund,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def buy_guild_shop_item(
    db: aiosqlite.Connection,
    user_id: int,
    item_id: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Spend personal Guild Coins (`guild_coins`) in the weekly-capped 0-Gem Guild Shop."""
    spec = GUILD_SHOP_BY_ID.get(str(item_id or "").strip())
    if spec is None:
        raise ValueError("Vật phẩm không tồn tại trong Tiệm Bang Hội.")

    ts = int(now if now is not None else time.time())
    week_id, _ = get_current_week_info(ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        mcur = await db.execute("SELECT alliance_id FROM alliance_members WHERE user_id = ?", (user_id,))
        if (await mcur.fetchone()) is None:
            raise ValueError("Bạn cần gia nhập Bang Hội để mua vật phẩm tại Tiệm Bang Hội!")

        pcur = await db.execute("SELECT guild_coins FROM players WHERE user_id = ?", (user_id,))
        prow = await pcur.fetchone()
        if prow is None:
            raise ValueError("Không tìm thấy người chơi.")
        cur_coins = int(prow["guild_coins"] or 0)
        if cur_coins < spec.cost_coins:
            raise ValueError(f"Không đủ Xu Bang (đang có `{cur_coins:,}`, cần `{spec.cost_coins:,}`).")

        bcur = await db.execute(
            "SELECT qty FROM guild_shop_purchases WHERE user_id = ? AND week_id = ? AND item_id = ?",
            (user_id, week_id, spec.item_id),
        )
        brow = await bcur.fetchone()
        bought = int(brow["qty"]) if brow else 0
        if bought >= spec.weekly_limit:
            raise ValueError(f"Bạn đã mua tối đa `{spec.weekly_limit}/{spec.weekly_limit}` lần tuần này!")

        new_coins = cur_coins - spec.cost_coins
        await db.execute(
            "UPDATE players SET guild_coins = ?, updated_at = ? WHERE user_id = ?",
            (new_coins, ts, user_id),
        )
        await db.execute(
            """
            INSERT INTO guild_shop_purchases (user_id, week_id, item_id, qty, updated_at)
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT(user_id, week_id, item_id) DO UPDATE SET
                qty = qty + 1,
                updated_at = excluded.updated_at
            """,
            (user_id, week_id, spec.item_id, ts),
        )

        ref = f"gshop:{week_id}:{spec.item_id}:{bought + 1}"
        if spec.reward_kind == "joker":
            await grant_joker_orbs_in_tx(db, user_id, spec.reward_key, spec.reward_amount)
        elif spec.reward_kind == "perk":
            await grant_perk_in_tx(db, user_id, spec.reward_key, spec.reward_amount)
        elif spec.reward_kind == "food":
            await mutate_currency_in_tx(db, user_id, "food", spec.reward_amount, reason=ref, ts=ts)
        elif spec.reward_kind == "gold":
            await mutate_currency_in_tx(db, user_id, "gold", spec.reward_amount, reason=ref, ts=ts)

        await db.execute("COMMIT")
        return {
            "item_id": spec.item_id,
            "name_vi": spec.name_vi,
            "emoji": spec.emoji,
            "cost_coins": spec.cost_coins,
            "new_guild_coins": new_coins,
            "bought_this_week": bought + 1,
            "weekly_limit": spec.weekly_limit,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_guild_tech_snapshot(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Load Treasury, Donation status, 6 Guild Skills, Guild Shop, and Recent Activity Logs."""
    ts = int(now if now is not None else time.time())
    day_key = vn_day_key(ts)
    week_id, _ = get_current_week_info(ts)
    await ensure_alliances_and_cycle(db, now=ts)
    await ensure_alliance_leaders(db, now=ts)

    pcur = await db.execute("SELECT gold, food, guild_coins FROM players WHERE user_id = ?", (user_id,))
    prow = await pcur.fetchone()
    my_gold = int(prow["gold"] or 0) if prow else 0
    my_food = int(prow["food"] or 0) if prow else 0
    my_gcoins = int(prow["guild_coins"] or 0) if prow else 0

    aid, role = await get_member_role(db, user_id)
    can_upgrade = bool(aid and role in ("leader", "co_leader"))

    dc_cur = await db.execute(
        "SELECT COUNT(*) FROM guild_donations WHERE user_id = ? AND day_key = ?",
        (user_id, day_key),
    )
    donations_used = int((await dc_cur.fetchone())[0] or 0)

    guild_level = 1
    guild_xp = 0
    next_level_xp: int | None = ALLIANCE_LEVEL_XP[1]
    guild_fund = 0
    boss_energy = 0
    boss_aura_until = 0
    levels_map = {s.skill_id: 0 for s in GUILD_SKILLS}
    logs: list[dict[str, Any]] = []
    today_donors: list[dict[str, Any]] = []

    if aid:
        mcur = await db.execute(
            "SELECT total_xp, guild_fund, boss_energy, boss_aura_until FROM alliance_meta WHERE alliance_id = ?",
            (aid,),
        )
        mrow = await mcur.fetchone()
        if mrow:
            guild_xp = int(mrow["total_xp"] or 0)
            guild_fund = int(mrow["guild_fund"] or 0)
            boss_energy = int(mrow["boss_energy"] or 0)
            boss_aura_until = int(mrow["boss_aura_until"] or 0)
        guild_level, guild_xp, next_level_xp = calc_alliance_level(guild_xp)
        levels_map = await get_alliance_skill_levels(db, aid)
        logs = await get_guild_logs(db, aid, limit=25)

        td_cur = await db.execute(
            """
            SELECT d.user_id, p.username, COUNT(*) AS cnt, SUM(d.fund_added) AS total_fund
            FROM guild_donations d
            JOIN players p ON p.user_id = d.user_id
            WHERE d.alliance_id = ? AND d.day_key = ?
            GROUP BY d.user_id
            ORDER BY total_fund DESC, cnt DESC
            """,
            (aid, day_key),
        )
        today_donors = [dict(r) for r in await td_cur.fetchall()]

    bonuses = compute_bonuses_from_skill_levels(levels_map, alliance_id=aid)

    skills_out = []
    for spec in GUILD_SKILLS:
        lv = levels_map.get(spec.skill_id, 0)
        is_max = lv >= spec.max_level
        next_lv = None if is_max else lv + 1
        cost = 0 if is_max else calc_skill_upgrade_cost(lv)
        locked_by_guild_lv = bool(next_lv is not None and next_lv > guild_level)
        skills_out.append(
            {
                "skill_id": spec.skill_id,
                "name_vi": spec.name_vi,
                "emoji": spec.emoji,
                "color": spec.color,
                "short_stat": spec.short_stat,
                "desc_vi": spec.desc_vi,
                "per_level_label": spec.per_level_label,
                "level": lv,
                "max_level": spec.max_level,
                "is_max": is_max,
                "next_level": next_lv,
                "req_guild_level": next_lv or spec.max_level,
                "locked_by_guild_level": locked_by_guild_lv,
                "upgrade_cost": cost,
                "can_upgrade": bool(
                    can_upgrade and not is_max and not locked_by_guild_lv and guild_fund >= cost
                ),
            }
        )

    bcur = await db.execute(
        "SELECT item_id, qty FROM guild_shop_purchases WHERE user_id = ? AND week_id = ?",
        (user_id, week_id),
    )
    bought_map = {str(r["item_id"]): int(r["qty"]) for r in await bcur.fetchall()}
    shop_out = [
        {
            "item_id": it.item_id,
            "name_vi": it.name_vi,
            "emoji": it.emoji,
            "desc_vi": it.desc_vi,
            "cost_coins": it.cost_coins,
            "weekly_limit": it.weekly_limit,
            "bought_this_week": bought_map.get(it.item_id, 0),
            "remaining": max(0, it.weekly_limit - bought_map.get(it.item_id, 0)),
            "can_buy": bool(aid and my_gcoins >= it.cost_coins and bought_map.get(it.item_id, 0) < it.weekly_limit),
        }
        for it in GUILD_SHOP_ITEMS
    ]

    return {
        "day_key": day_key,
        "week_id": week_id,
        "alliance_id": aid,
        "role": role if aid else None,
        "can_upgrade_skills": can_upgrade,
        "guild_level": guild_level,
        "guild_xp": guild_xp,
        "next_level_xp": next_level_xp,
        "guild_fund": guild_fund,
        "boss_energy": boss_energy,
        "boss_aura_active": boss_aura_until > ts,
        "boss_aura_remaining_sec": max(0, boss_aura_until - ts),
        "my_guild_coins": my_gcoins,
        "donations_used": donations_used,
        "donations_limit": DAILY_DONATION_LIMIT,
        "donations_left": max(0, DAILY_DONATION_LIMIT - donations_used),
        "donation_options": [
            {
                "currency": opt.currency,
                "name_vi": opt.name_vi,
                "emoji": opt.emoji,
                "cost": opt.cost,
                "fund_gain": opt.fund_gain,
                "coins_gain": opt.coins_gain,
                "xp_gain": opt.xp_gain,
                "boss_energy_gain": opt.boss_energy_gain,
                "can_afford": (my_gold >= opt.cost if opt.currency == "gold" else my_food >= opt.cost)
                and bool(aid)
                and donations_used < DAILY_DONATION_LIMIT,
            }
            for opt in DONATION_OPTIONS.values()
        ],
        "today_donors": today_donors,
        "skills": skills_out,
        "bonuses": bonuses,
        "shop": shop_out,
        "logs": logs,
    }
