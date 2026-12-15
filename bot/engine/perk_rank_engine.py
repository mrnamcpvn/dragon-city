from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import aiosqlite

from bot.engine.catalog import GameCatalog
from bot.engine.economy import mutate_currency_in_tx

ROMAN_DIVISIONS: tuple[str, ...] = ("I", "II", "III", "IV", "V")


@dataclass(frozen=True)
class RankMajorSpec:
    major_tier: int
    major_key: str
    code_prefix: str
    name_vi: str
    short_prefix: str
    emoji: str
    color_primary: str
    color_secondary: str
    ascension_gold_cost: int
    kills_divs: tuple[int, int, int, int, int]
    bonus_divs: tuple[float, float, float, float, float]


@dataclass(frozen=True)
class RankSpec:
    code: str
    name_vi: str
    short_label: str
    emoji: str
    min_kills: int
    next_kills: int | None
    stat_bonus_pct: float
    major_tier: int = 0
    major_key: str = "unranked"
    major_name_vi: str = "Tân Binh"
    division: int = 0
    division_roman: str = ""
    color_primary: str = "#64748b"
    color_secondary: str = "#94a3b8"
    ascension_gold_cost: int = 0


RANK_MAJOR_TIERS: tuple[RankMajorSpec, ...] = (
    RankMajorSpec(
        major_tier=1,
        major_key="bronze",
        code_prefix="BRONZE",
        name_vi="Đồng",
        short_prefix="Đồng",
        emoji="🥉",
        color_primary="#cd7f32",
        color_secondary="#8c4a1c",
        ascension_gold_cost=0,
        kills_divs=(3, 7, 12, 18, 25),
        bonus_divs=(0.03, 0.04, 0.05, 0.06, 0.07),
    ),
    RankMajorSpec(
        major_tier=2,
        major_key="silver",
        code_prefix="SILVER",
        name_vi="Bạc",
        short_prefix="Bạc",
        emoji="🥈",
        color_primary="#cbd5e1",
        color_secondary="#64748b",
        ascension_gold_cost=15_000,
        kills_divs=(35, 46, 58, 71, 85),
        bonus_divs=(0.09, 0.10, 0.11, 0.12, 0.13),
    ),
    RankMajorSpec(
        major_tier=3,
        major_key="gold",
        code_prefix="GOLD",
        name_vi="Vàng",
        short_prefix="Vàng",
        emoji="🥇",
        color_primary="#fbbf24",
        color_secondary="#b45309",
        ascension_gold_cost=45_000,
        kills_divs=(105, 125, 148, 173, 200),
        bonus_divs=(0.15, 0.16, 0.17, 0.18, 0.20),
    ),
    RankMajorSpec(
        major_tier=4,
        major_key="platinum",
        code_prefix="PLAT",
        name_vi="Bạch Kim",
        short_prefix="BK",
        emoji="💠",
        color_primary="#38bdf8",
        color_secondary="#0369a1",
        ascension_gold_cost=120_000,
        kills_divs=(230, 265, 305, 350, 400),
        bonus_divs=(0.22, 0.24, 0.26, 0.28, 0.30),
    ),
    RankMajorSpec(
        major_tier=5,
        major_key="diamond",
        code_prefix="DIAMOND",
        name_vi="Kim Cương",
        short_prefix="KC",
        emoji="💎",
        color_primary="#60a5fa",
        color_secondary="#3730a3",
        ascension_gold_cost=300_000,
        kills_divs=(460, 525, 595, 675, 760),
        bonus_divs=(0.32, 0.34, 0.36, 0.38, 0.40),
    ),
    RankMajorSpec(
        major_tier=6,
        major_key="master",
        code_prefix="MASTER",
        name_vi="Tinh Anh",
        short_prefix="TA",
        emoji="🔮",
        color_primary="#c084fc",
        color_secondary="#7e22ce",
        ascension_gold_cost=650_000,
        kills_divs=(860, 970, 1_090, 1_215, 1_350),
        bonus_divs=(0.42, 0.44, 0.46, 0.48, 0.50),
    ),
    RankMajorSpec(
        major_tier=7,
        major_key="grandmaster",
        code_prefix="GM",
        name_vi="Cao Thủ",
        short_prefix="CT",
        emoji="⚔️",
        color_primary="#fb7185",
        color_secondary="#9f1239",
        ascension_gold_cost=1_250_000,
        kills_divs=(1_500, 1_675, 1_865, 2_075, 2_300),
        bonus_divs=(0.52, 0.54, 0.56, 0.58, 0.60),
    ),
    RankMajorSpec(
        major_tier=8,
        major_key="challenger",
        code_prefix="CHALL",
        name_vi="Thách Đấu",
        short_prefix="TĐ",
        emoji="🔥",
        color_primary="#f97316",
        color_secondary="#c2410c",
        ascension_gold_cost=2_200_000,
        kills_divs=(2_550, 2_825, 3_125, 3_450, 3_800),
        bonus_divs=(0.63, 0.66, 0.69, 0.72, 0.75),
    ),
    RankMajorSpec(
        major_tier=9,
        major_key="legend",
        code_prefix="LEGEND",
        name_vi="Huyền Thoại",
        short_prefix="HT",
        emoji="👑",
        color_primary="#fde047",
        color_secondary="#ca8a04",
        ascension_gold_cost=3_800_000,
        kills_divs=(4_200, 4_650, 5_125, 5_640, 6_200),
        bonus_divs=(0.78, 0.81, 0.84, 0.87, 0.90),
    ),
    RankMajorSpec(
        major_tier=10,
        major_key="mythic",
        code_prefix="MYTHIC",
        name_vi="Thần Thoại",
        short_prefix="TT",
        emoji="🌌",
        color_primary="#f472b6",
        color_secondary="#701a75",
        ascension_gold_cost=6_500_000,
        kills_divs=(6_800, 7_500, 8_250, 9_100, 10_000),
        bonus_divs=(0.94, 0.98, 1.02, 1.06, 1.10),
    ),
    RankMajorSpec(
        major_tier=11,
        major_key="eternal",
        code_prefix="ETERNAL",
        name_vi="Sử Thi",
        short_prefix="ST",
        emoji="⚡",
        color_primary="#22d3ee",
        color_secondary="#f59e0b",
        ascension_gold_cost=12_000_000,
        kills_divs=(11_000, 12_100, 13_300, 14_600, 16_000),
        bonus_divs=(1.14, 1.19, 1.24, 1.29, 1.35),
    ),
)

MAX_MAJOR_RANK_TIER = len(RANK_MAJOR_TIERS)
MAJOR_TIER_BY_INDEX: dict[int, RankMajorSpec] = {m.major_tier: m for m in RANK_MAJOR_TIERS}


def _build_rank_tiers() -> tuple[RankSpec, ...]:
    raw: list[dict[str, Any]] = [
        {
            "code": "UNRANKED",
            "name_vi": "Tân Binh",
            "short_label": "",
            "emoji": "",
            "min_kills": 0,
            "stat_bonus_pct": 0.00,
            "major_tier": 0,
            "major_key": "unranked",
            "major_name_vi": "Tân Binh",
            "division": 0,
            "division_roman": "",
            "color_primary": "#64748b",
            "color_secondary": "#334155",
            "ascension_gold_cost": 0,
        }
    ]
    for m in RANK_MAJOR_TIERS:
        for idx in range(5):
            div = idx + 1
            roman = ROMAN_DIVISIONS[idx]
            raw.append(
                {
                    "code": f"{m.code_prefix}_{div}",
                    "name_vi": f"{m.name_vi} {roman}",
                    "short_label": f"{m.short_prefix} {roman}",
                    "emoji": m.emoji,
                    "min_kills": m.kills_divs[idx],
                    "stat_bonus_pct": m.bonus_divs[idx],
                    "major_tier": m.major_tier,
                    "major_key": m.major_key,
                    "major_name_vi": m.name_vi,
                    "division": div,
                    "division_roman": roman,
                    "color_primary": m.color_primary,
                    "color_secondary": m.color_secondary,
                    "ascension_gold_cost": m.ascension_gold_cost if div == 1 else 0,
                }
            )
    built: list[RankSpec] = []
    for i, item in enumerate(raw):
        nxt = raw[i + 1]["min_kills"] if i + 1 < len(raw) else None
        built.append(RankSpec(next_kills=nxt, **item))
    return tuple(built)


RANK_TIERS: tuple[RankSpec, ...] = _build_rank_tiers()
RANK_BY_CODE: dict[str, RankSpec] = {r.code: r for r in RANK_TIERS}


@dataclass(frozen=True)
class PerkSpec:
    perk_type: str
    name_vi: str
    emoji: str
    description_vi: str
    values_by_level: tuple[float, float, float]  # Lv.1, Lv.2, Lv.3
    value_label: str


PERK_SPECS: dict[str, PerkSpec] = {
    "phoenix": PerkSpec(
        perk_type="phoenix",
        name_vi="Ngọc Phượng Hoàng",
        emoji="🔥",
        description_vi="Khi bị hạ gục lần đầu trong trận, tự hồi sinh ngay với % Max HP & thanh tẩy debuff (1 lần/trận).",
        values_by_level=(0.15, 0.22, 0.30),
        value_label="Hồi sinh",
    ),
    "damage": PerkSpec(
        perk_type="damage",
        name_vi="Ngọc Công Phá",
        emoji="⚔️",
        description_vi="Tăng vĩnh viễn chỉ số ATK chiến đấu cho con rồng được khảm.",
        values_by_level=(0.08, 0.14, 0.20),
        value_label="+ATK",
    ),
    "health": PerkSpec(
        perk_type="health",
        name_vi="Ngọc Sinh Mệnh",
        emoji="❤️",
        description_vi="Tăng vĩnh viễn chỉ số HP tối đa cho con rồng được khảm.",
        values_by_level=(0.08, 0.14, 0.20),
        value_label="+HP",
    ),
    "breeding": PerkSpec(
        perk_type="breeding",
        name_vi="Ngọc Lai Tạo",
        emoji="🥚",
        description_vi="Tăng tỉ lệ ra rồng bậc cao và mở khóa tỉ lệ đột biến rồng Thuần Khiết (Pure) / Nguyên Thủy (Primal) khi lai!",
        values_by_level=(0.15, 0.25, 0.35),
        value_label="+Lai Hiếm",
    ),
}

PERK_ORDER: tuple[str, ...] = ("phoenix", "damage", "health", "breeding")
MAX_PERK_SLOTS = 2
MAX_PERK_LEVEL = 3
# Stones needed to upgrade: Lv0->1 = 1 stone, Lv1->2 = 1 stone, Lv2->3 = 2 stones
PERK_UPGRADE_COST: dict[int, int] = {1: 1, 2: 1, 3: 2}
PERK_EQUIP_GOLD_COST: dict[int, int] = {1: 100_000, 2: 250_000, 3: 600_000}
PERK_UNEQUIP_GOLD_COST = 50_000


def get_rank_spec(kills: int, unlocked_tier: int | None = None) -> RankSpec:
    """
    Resolve effective Combat Rank from kills.
    - When `unlocked_tier` is provided (1..11), caps progression at `major_tier <= unlocked_tier`
      until the player performs a Gold Ascension Breakthrough to unlock the next Major Tier.
    - When `unlocked_tier` is None, returns the uncapped natural rank for `kills`.
    """
    k = max(0, int(kills))
    cap = None if unlocked_tier is None else max(1, min(MAX_MAJOR_RANK_TIER, int(unlocked_tier)))
    chosen = RANK_TIERS[0]
    for tier in RANK_TIERS:
        if cap is not None and tier.major_tier > cap:
            break
        if k >= tier.min_kills:
            chosen = tier
    return chosen


def get_rank_progress(kills: int, unlocked_tier: int = 1) -> dict[str, Any]:
    """Full rank progress & Gold Ascension Breakthrough readiness payload for UI and engines."""
    k = max(0, int(kills))
    cap = max(1, min(MAX_MAJOR_RANK_TIER, int(unlocked_tier)))
    current = get_rank_spec(k, unlocked_tier=cap)
    natural = get_rank_spec(k, unlocked_tier=None)

    idx = RANK_TIERS.index(current)
    next_tier = RANK_TIERS[idx + 1] if idx + 1 < len(RANK_TIERS) else None

    ascension_target: RankSpec | None = None
    ascension_ready = False
    ascension_gold_cost = 0
    if cap < MAX_MAJOR_RANK_TIER:
        nxt_major = MAJOR_TIER_BY_INDEX[cap + 1]
        ascension_target = RANK_BY_CODE[f"{nxt_major.code_prefix}_1"]
        ascension_gold_cost = int(nxt_major.ascension_gold_cost)
        ascension_ready = k >= ascension_target.min_kills

    if next_tier is None:
        progress_pct = 100
        kills_to_next = 0
    elif ascension_ready:
        progress_pct = 100
        kills_to_next = 0
    else:
        span = max(1, next_tier.min_kills - current.min_kills)
        progress_pct = max(0, min(100, int(round(((k - current.min_kills) / span) * 100))))
        kills_to_next = max(0, next_tier.min_kills - k)

    return {
        "kills": k,
        "unlocked_tier": cap,
        "rank": current,
        "natural_rank": natural,
        "next_rank": next_tier,
        "kills_to_next": kills_to_next,
        "progress_pct": progress_pct,
        "ascension_ready": ascension_ready,
        "ascension_target": ascension_target,
        "ascension_gold_cost": ascension_gold_cost,
        "is_max_rank": next_tier is None,
    }


def perk_value(perk_type: str, level: int) -> float:
    spec = PERK_SPECS[perk_type]
    idx = max(1, min(MAX_PERK_LEVEL, int(level))) - 1
    return spec.values_by_level[idx]


def format_perk_tag(perk_type: str, level: int) -> str:
    spec = PERK_SPECS[perk_type]
    pct = int(round(perk_value(perk_type, level) * 100))
    return f"{spec.emoji} {spec.name_vi} Lv.{level} ({spec.value_label} {pct}%)"


def format_perk_short(perk_type: str, level: int) -> str:
    spec = PERK_SPECS[perk_type]
    return f"{spec.emoji}Lv{level}"


SHINY_AWAKEN_GEM_COST = 150
SHINY_AWAKEN_STAT_BONUS = 0.05  # +5% HP & ATK vĩnh viễn khi Thức Tỉnh Shiny


def apply_rank_and_perk_stats(
    base_stats: dict[str, int],
    kills: int = 0,
    perks: list[dict[str, Any]] | None = None,
    *,
    unlocked_tier: int | None = None,
    tempering: dict[str, int] | None = None,
    shrine_bonus_pct: float = 0.0,
    guild_atk_pct: float = 0.0,
    guild_hp_pct: float = 0.0,
    guild_spd_flat: int = 0,
    shiny_awakened: bool = False,
    equip_bonuses: dict[str, float] | None = None,
) -> dict[str, int]:
    """
    Apply Combat Rank (+0%..+135% HP & ATK), Health/Damage Perks (+8%..+20%),
    Bloodline Tempering (HP/ATK +1.5%/lv, SPD +2/lv), Elemental Shrines (+1%/lv),
    Guild Skills (ATK/HP % & SPD flat), Shiny Awakening (+5% HP/ATK), and Equipment bonuses to base stats.
    Always returns exact {'hp', 'atk', 'spd'} keys.
    """
    rank = get_rank_spec(kills, unlocked_tier=unlocked_tier)
    shiny_bonus = SHINY_AWAKEN_STAT_BONUS if shiny_awakened else 0.0
    eq_hp_pct = float(equip_bonuses.get("hp_pct", 0.0) or 0.0) if equip_bonuses else 0.0
    eq_atk_pct = float(equip_bonuses.get("atk_pct", 0.0) or 0.0) if equip_bonuses else 0.0
    eq_hp_flat = int(round(float(equip_bonuses.get("hp_flat", 0.0) or 0.0))) if equip_bonuses else 0
    eq_atk_flat = int(round(float(equip_bonuses.get("atk_flat", 0.0) or 0.0))) if equip_bonuses else 0
    eq_spd_flat = int(round(float(equip_bonuses.get("spd_flat", 0.0) or 0.0))) if equip_bonuses else 0

    hp_mult = 1.0 + rank.stat_bonus_pct + max(0.0, float(shrine_bonus_pct)) + max(0.0, float(guild_hp_pct)) + shiny_bonus + max(0.0, eq_hp_pct)
    atk_mult = 1.0 + rank.stat_bonus_pct + max(0.0, float(shrine_bonus_pct)) + max(0.0, float(guild_atk_pct)) + shiny_bonus + max(0.0, eq_atk_pct)
    extra_spd = max(0, int(guild_spd_flat or 0)) + max(0, eq_spd_flat)

    if perks:
        for pk in perks:
            ptype = str(pk.get("perk_type", ""))
            plv = int(pk.get("perk_level", 1))
            if ptype == "health":
                hp_mult += perk_value("health", plv)
            elif ptype == "damage":
                atk_mult += perk_value("damage", plv)

    if tempering:
        hp_mult += max(0, int(tempering.get("hp_lv", 0))) * 0.015
        atk_mult += max(0, int(tempering.get("atk_lv", 0))) * 0.015
        extra_spd += max(0, int(tempering.get("spd_lv", 0))) * 2

    return {
        "hp": int(round(base_stats["hp"] * hp_mult)) + eq_hp_flat,
        "atk": int(round(base_stats["atk"] * atk_mult)) + eq_atk_flat,
        "spd": int(base_stats["spd"]) + extra_spd,
    }


def extract_crit_chance_pct(tempering: dict[str, int] | None = None) -> float:
    """Return Bloodline Tempering critical hit chance (0.0 .. 0.20, +1%/lv)."""
    if not tempering:
        return 0.0
    lv = max(0, min(20, int(tempering.get("crit_lv", 0))))
    return round(lv * 0.01, 4)


def extract_phoenix_revive_pct(perks: list[dict[str, Any]] | None) -> float:
    if not perks:
        return 0.0
    for pk in perks:
        if str(pk.get("perk_type", "")) == "phoenix":
            return perk_value("phoenix", int(pk.get("perk_level", 1)))
    return 0.0


def extract_breeding_perk_bonus(perks: list[dict[str, Any]] | None) -> float:
    if not perks:
        return 0.0
    for pk in perks:
        if str(pk.get("perk_type", "")) == "breeding":
            return perk_value("breeding", int(pk.get("perk_level", 1)))
    return 0.0


async def get_dragons_rank_perk_map(
    db: aiosqlite.Connection,
    dragon_uids: list[str],
) -> dict[str, dict[str, Any]]:
    """Batch-load Combat Rank kills/unlocked_tier, Perks, and Bloodline Tempering (zero N+1 queries!)."""
    out: dict[str, dict[str, Any]] = {
        uid: {
            "kills": 0,
            "unlocked_tier": 1,
            "rank": RANK_TIERS[0],
            "perks": [],
            "tempering": {"hp_lv": 0, "atk_lv": 0, "spd_lv": 0, "crit_lv": 0},
        }
        for uid in dragon_uids
    }
    if not dragon_uids:
        return out

    # Chunk in batches of 400 to stay safely below SQLite's parameter limit
    for start in range(0, len(dragon_uids), 400):
        chunk = dragon_uids[start : start + 400]
        ph = ",".join("?" for _ in chunk)

        rcur = await db.execute(
            f"SELECT dragon_uid, kills, unlocked_tier FROM dragon_ranks WHERE dragon_uid IN ({ph})",
            chunk,
        )
        for r in await rcur.fetchall():
            uid = str(r["dragon_uid"])
            k = int(r["kills"])
            ut = max(1, int(r["unlocked_tier"] or 1))
            out[uid]["kills"] = k
            out[uid]["unlocked_tier"] = ut
            out[uid]["rank"] = get_rank_spec(k, unlocked_tier=ut)

        pcur = await db.execute(
            f"""
            SELECT dragon_uid, slot_index, perk_type, perk_level
            FROM dragon_perks
            WHERE dragon_uid IN ({ph})
            ORDER BY slot_index ASC
            """,
            chunk,
        )
        for r in await pcur.fetchall():
            uid = str(r["dragon_uid"])
            out[uid]["perks"].append(
                {
                    "slot_index": int(r["slot_index"]),
                    "perk_type": str(r["perk_type"]),
                    "perk_level": int(r["perk_level"]),
                }
            )

        tcur = await db.execute(
            f"""
            SELECT dragon_uid, hp_lv, atk_lv, spd_lv, crit_lv
            FROM dragon_tempering
            WHERE dragon_uid IN ({ph})
            """,
            chunk,
        )
        for r in await tcur.fetchall():
            uid = str(r["dragon_uid"])
            out[uid]["tempering"] = {
                "hp_lv": int(r["hp_lv"]),
                "atk_lv": int(r["atk_lv"]),
                "spd_lv": int(r["spd_lv"]),
                "crit_lv": int(r["crit_lv"]),
            }
    return out


async def record_dragon_kills(
    db: aiosqlite.Connection,
    dragon_uids: list[str],
    kills_delta: int = 1,
    now: int | None = None,
) -> list[dict[str, Any]]:
    """
    Increment Combat Rank kills for participating player dragons (skips non-DB / bot UIDs cleanly).
    Divisions I->V within the unlocked Major Tier advance automatically; crossing into a new Major Tier
    records kills without loss and flags `ascension_ready=True` for Gold Breakthrough.
    """
    clean_uids = [u for u in dict.fromkeys(str(x) for x in dragon_uids if x)]
    if not clean_uids or kills_delta <= 0:
        return []
    ts = int(now if now is not None else time.time())

    ph = ",".join("?" for _ in clean_uids)
    ecur = await db.execute(
        f"SELECT dragon_uid FROM player_dragons WHERE dragon_uid IN ({ph})",
        clean_uids,
    )
    valid_uids = [str(r["dragon_uid"]) for r in await ecur.fetchall()]
    if not valid_uids:
        return []

    rank_ups: list[dict[str, Any]] = []
    await db.execute("BEGIN IMMEDIATE")
    try:
        for uid in valid_uids:
            cur = await db.execute(
                "SELECT kills, unlocked_tier FROM dragon_ranks WHERE dragon_uid = ?",
                (uid,),
            )
            row = await cur.fetchone()
            old_k = int(row["kills"]) if row is not None else 0
            ut = max(1, int(row["unlocked_tier"] or 1)) if row is not None else 1
            new_k = old_k + int(kills_delta)
            old_r = get_rank_spec(old_k, unlocked_tier=ut)
            new_r = get_rank_spec(new_k, unlocked_tier=ut)

            await db.execute(
                """
                INSERT INTO dragon_ranks (dragon_uid, kills, unlocked_tier, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(dragon_uid) DO UPDATE SET kills = excluded.kills, updated_at = excluded.updated_at
                """,
                (uid, new_k, ut, ts),
            )
            if new_r.code != old_r.code:
                rank_ups.append(
                    {
                        "dragon_uid": uid,
                        "old_rank": old_r,
                        "new_rank": new_r,
                        "kills": new_k,
                    }
                )
        await db.execute("COMMIT")
        return rank_ups
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def ascend_dragon_rank(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    dragon_uid: str,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Pay Gold to perform a Major Tier Ascension Breakthrough (e.g., Đồng V -> Bạc I, ..., Thần Thoại V -> Sử Thi I).
    Atomically deducts Gold via ledger and increments `dragon_ranks.unlocked_tier`.
    """
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        dcur = await db.execute(
            "SELECT species_id, nickname FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, user_id),
        )
        drow = await dcur.fetchone()
        if drow is None:
            raise ValueError("Không tìm thấy con rồng này thuộc sở hữu của bạn.")

        rcur = await db.execute(
            "SELECT kills, unlocked_tier FROM dragon_ranks WHERE dragon_uid = ?",
            (dragon_uid,),
        )
        rrow = await rcur.fetchone()
        kills = int(rrow["kills"]) if rrow is not None else 0
        ut = max(1, int(rrow["unlocked_tier"] or 1)) if rrow is not None else 1

        if ut >= MAX_MAJOR_RANK_TIER:
            raise ValueError("Rồng đã mở khóa Đại Cảnh Giới tối thượng (Sử Thi) rồi!")

        next_major = MAJOR_TIER_BY_INDEX[ut + 1]
        req_kills = next_major.kills_divs[0]
        if kills < req_kills:
            raise ValueError(
                f"Chưa đủ chiến tích để Đột Phá lên **{next_major.name_vi} I**! "
                f"Cần **{req_kills:,}** hạ gục (hiện có **{kills:,}**)."
            )

        cost_gold = int(next_major.ascension_gold_cost)
        old_rank = get_rank_spec(kills, unlocked_tier=ut)
        new_gold = await mutate_currency_in_tx(
            db,
            user_id,
            "gold",
            -cost_gold,
            reason=f"rank_ascend:{dragon_uid}:tier{next_major.major_tier}",
            ts=ts,
        )
        new_ut = ut + 1
        await db.execute(
            """
            INSERT INTO dragon_ranks (dragon_uid, kills, unlocked_tier, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(dragon_uid) DO UPDATE SET unlocked_tier = excluded.unlocked_tier, updated_at = excluded.updated_at
            """,
            (dragon_uid, kills, new_ut, ts),
        )
        await db.execute("COMMIT")

        new_rank = get_rank_spec(kills, unlocked_tier=new_ut)
        sp = catalog.dragons[str(drow["species_id"])]
        return {
            "dragon_uid": dragon_uid,
            "dragon_name": drow["nickname"] or sp.name_vi,
            "species_id": sp.id,
            "kills": kills,
            "old_unlocked_tier": ut,
            "new_unlocked_tier": new_ut,
            "old_rank": old_rank,
            "new_rank": new_rank,
            "cost_gold": cost_gold,
            "new_gold_balance": new_gold,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_player_perks(db: aiosqlite.Connection, user_id: int) -> dict[str, int]:
    cur = await db.execute(
        "SELECT perk_type, amount FROM player_perks WHERE user_id = ?",
        (user_id,),
    )
    bag = {pt: 0 for pt in PERK_ORDER}
    for r in await cur.fetchall():
        pt = str(r["perk_type"])
        if pt in bag:
            bag[pt] = int(r["amount"])
    return bag


async def grant_perk_in_tx(
    db: aiosqlite.Connection,
    user_id: int,
    perk_type: str,
    amount: int = 1,
) -> int:
    if perk_type not in PERK_SPECS:
        raise ValueError(f"Loại Ngọc Rồng không hợp lệ: {perk_type}")
    if amount <= 0:
        raise ValueError("Số lượng Ngọc phải > 0")
    await db.execute(
        """
        INSERT INTO player_perks (user_id, perk_type, amount) VALUES (?, ?, ?)
        ON CONFLICT(user_id, perk_type) DO UPDATE SET amount = amount + excluded.amount
        """,
        (user_id, perk_type, int(amount)),
    )
    cur = await db.execute(
        "SELECT amount FROM player_perks WHERE user_id = ? AND perk_type = ?",
        (user_id, perk_type),
    )
    return int((await cur.fetchone())[0])


async def equip_or_upgrade_perk(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    dragon_uid: str,
    perk_type: str,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Equip a Dragon Perk into an open slot (1..2) OR upgrade an already-equipped perk (Lv.1->2->3).
    """
    if perk_type not in PERK_SPECS:
        raise ValueError(f"Loại Ngọc Rồng không hợp lệ: {perk_type}")
    spec = PERK_SPECS[perk_type]
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        dcur = await db.execute(
            "SELECT * FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, user_id),
        )
        drow = await dcur.fetchone()
        if drow is None:
            raise ValueError("Không tìm thấy con rồng này thuộc sở hữu của bạn.")

        pcur = await db.execute(
            "SELECT slot_index, perk_type, perk_level FROM dragon_perks WHERE dragon_uid = ? ORDER BY slot_index ASC",
            (dragon_uid,),
        )
        equipped = [dict(r) for r in await pcur.fetchall()]
        existing = next((e for e in equipped if e["perk_type"] == perk_type), None)

        if existing is not None:
            cur_lv = int(existing["perk_level"])
            if cur_lv >= MAX_PERK_LEVEL:
                raise ValueError(f"{spec.emoji} **{spec.name_vi}** trên rồng này đã đạt tối đa **Lv.{MAX_PERK_LEVEL}**!")
            target_lv = cur_lv + 1
            slot_idx = int(existing["slot_index"])
            action = "UPGRADE"
        else:
            used_slots = {int(e["slot_index"]) for e in equipped}
            free_slot = next((i for i in range(1, MAX_PERK_SLOTS + 1) if i not in used_slots), None)
            if free_slot is None:
                raise ValueError(
                    f"Rồng này đã khảm đủ **{MAX_PERK_SLOTS}/{MAX_PERK_SLOTS} ô Ngọc**! Hãy tháo bớt 1 ô hoặc nâng cấp Ngọc đang có."
                )
            target_lv = 1
            slot_idx = free_slot
            action = "EQUIP"

        cost_stones = PERK_UPGRADE_COST[target_lv]
        bcur = await db.execute(
            "SELECT amount FROM player_perks WHERE user_id = ? AND perk_type = ?",
            (user_id, perk_type),
        )
        brow = await bcur.fetchone()
        have = int(brow["amount"]) if brow is not None else 0
        if have < cost_stones:
            raise ValueError(
                f"Không đủ {spec.emoji} **{spec.name_vi}** trong túi! Đang có **{have}**, cần **{cost_stones}** viên "
                f"(săn từ `/bosuutap` hoặc Rương Bang Hội `/banghoi`)."
            )

        cost_gold = int(PERK_EQUIP_GOLD_COST.get(target_lv, 10_000))
        new_gold = await mutate_currency_in_tx(
            db,
            user_id,
            "gold",
            -cost_gold,
            reason=f"perk_{action.lower()}:{dragon_uid}:{perk_type}:lv{target_lv}",
            ts=ts,
        )

        await db.execute(
            "UPDATE player_perks SET amount = amount - ? WHERE user_id = ? AND perk_type = ?",
            (cost_stones, user_id, perk_type),
        )
        if action == "EQUIP":
            await db.execute(
                """
                INSERT INTO dragon_perks (dragon_uid, slot_index, perk_type, perk_level, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (dragon_uid, slot_idx, perk_type, target_lv, ts),
            )
        else:
            await db.execute(
                "UPDATE dragon_perks SET perk_level = ?, updated_at = ? WHERE dragon_uid = ? AND slot_index = ?",
                (target_lv, ts, dragon_uid, slot_idx),
            )
        await db.execute("COMMIT")
        sp = catalog.dragons[str(drow["species_id"])]
        return {
            "action": action,
            "dragon_uid": dragon_uid,
            "dragon_name": drow["nickname"] or sp.name_vi,
            "species_id": sp.id,
            "slot_index": slot_idx,
            "perk_type": perk_type,
            "perk_name": spec.name_vi,
            "perk_emoji": spec.emoji,
            "new_level": target_lv,
            "stones_spent": cost_stones,
            "stones_left": have - cost_stones,
            "cost_gold": cost_gold,
            "new_gold_balance": new_gold,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def unequip_dragon_perk(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    dragon_uid: str,
    slot_index: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Remove a Dragon Perk from slot 1 or 2, charging a Gold fee and refunding 1 stone back to inventory."""
    if slot_index not in (1, 2):
        raise ValueError("Ô Ngọc phải là 1 hoặc 2.")
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        dcur = await db.execute(
            "SELECT species_id, nickname FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, user_id),
        )
        drow = await dcur.fetchone()
        if drow is None:
            raise ValueError("Không tìm thấy con rồng này.")

        pcur = await db.execute(
            "SELECT perk_type, perk_level FROM dragon_perks WHERE dragon_uid = ? AND slot_index = ?",
            (dragon_uid, slot_index),
        )
        prow = await pcur.fetchone()
        if prow is None:
            raise ValueError(f"Ô Ngọc #{slot_index} đang trống.")

        ptype = str(prow["perk_type"])
        plv = int(prow["perk_level"])
        new_gold = await mutate_currency_in_tx(
            db,
            user_id,
            "gold",
            -PERK_UNEQUIP_GOLD_COST,
            reason=f"perk_unequip:{dragon_uid}:s{slot_index}",
            ts=ts,
        )
        await db.execute(
            "DELETE FROM dragon_perks WHERE dragon_uid = ? AND slot_index = ?",
            (dragon_uid, slot_index),
        )
        refund = 1
        new_amt = await grant_perk_in_tx(db, user_id, ptype, refund)
        await db.execute("COMMIT")
        spec = PERK_SPECS[ptype]
        sp = catalog.dragons[str(drow["species_id"])]
        return {
            "dragon_name": drow["nickname"] or sp.name_vi,
            "slot_index": slot_index,
            "perk_type": ptype,
            "perk_name": spec.name_vi,
            "perk_emoji": spec.emoji,
            "old_level": plv,
            "refunded_stones": refund,
            "total_stones": new_amt,
            "cost_gold": PERK_UNEQUIP_GOLD_COST,
            "new_gold_balance": new_gold,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
