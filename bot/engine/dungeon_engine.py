from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Any

import aiosqlite

from bot.engine.arena_rules import RULES_BY_ID, get_current_week_info
from bot.engine.battle_engine import BattleState, create_battle
from bot.engine.catalog import GameCatalog
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.equipment_engine import EQUIP_SLOT_ORDER, grant_equipment_in_tx, grant_equipment_materials_in_tx
from bot.engine.empower_engine import grant_orbs_in_tx
from bot.engine.endgame_engine import get_prosperity_combat_gold_mult
from bot.engine.vip_engine import apply_vip_reward, get_player_vip_level


@dataclass(frozen=True)
class DungeonStage:
    stage_no: int
    title_vi: str
    enemies: tuple[tuple[str, int, int], ...]  # (species_id, level, stars)
    gold_reward: int
    food_reward: int
    gems_reward: int = 0
    orb_species_id: str | None = None
    orb_amount: int = 0
    breed_stones_reward: int = 0
    golden_nets_reward: int = 0


@dataclass(frozen=True)
class DungeonWing:
    dungeon_id: str
    name_vi: str
    emoji: str
    description_vi: str
    stages: tuple[DungeonStage, ...]


DUNGEON_WINGS: dict[str, DungeonWing] = {
    "orb_tower": DungeonWing(
        dungeon_id="orb_tower",
        name_vi="Tháp Mảnh Rồng",
        emoji="🔮",
        description_vi="Chinh phục 6 tầng tháp săn Mảnh Rồng (Orbs) hiếm từ Rare → Legendary cùng Vàng & Trái Cây!",
        stages=(
            DungeonStage(1, "Tầng 1 — Tiền Đồn Lửa Đất", (("001", 6, 0), ("004", 6, 0)), 1_200, 300, orb_species_id="009", orb_amount=15),
            DungeonStage(2, "Tầng 2 — Rừng Sét Băng", (("017", 10, 0), ("020", 10, 0), ("023", 11, 0)), 2_200, 600, orb_species_id="025", orb_amount=20),
            DungeonStage(3, "Tầng 3 — Điện Quang Ám", (("027", 15, 0), ("033", 15, 0), ("037", 16, 0)), 3_500, 1_000, orb_species_id="039", orb_amount=20),
            DungeonStage(4, "Tầng 4 — Tinh Anh Hội Tụ", (("039", 21, 0), ("040", 21, 0), ("042", 22, 1)), 5_500, 1_800, orb_species_id="044", orb_amount=25),
            DungeonStage(5, "Tầng 5 — Cửa Ải Huyền Thoại", (("044", 27, 1), ("045", 27, 1), ("049", 28, 1)), 8_500, 3_000, orb_species_id="049", orb_amount=25),
            DungeonStage(6, "Tầng 6 — Đỉnh Tháp Thần Long (BOSS)", (("050", 33, 1), ("052", 33, 1), ("054", 35, 2)), 18_000, 6_000, orb_species_id="053", orb_amount=25),
        ),
    ),
    "food_trial": DungeonWing(
        dungeon_id="food_trial",
        name_vi="Vườn Cổ Tích (Săn Food)",
        emoji="🍖",
        description_vi="Đánh bại vệ binh khu vườn để thu lượng lớn Trái Cây nuôi rồng lên Lv.40!",
        stages=(
            DungeonStage(1, "Ải 1 — Bãi Dâu Rừng", (("003", 5, 0), ("011", 6, 0)), 800, 1_200),
            DungeonStage(2, "Ải 2 — Đầm Lầy Táo Ngọt", (("012", 10, 0), ("014", 10, 0), ("015", 11, 0)), 1_500, 2_800),
            DungeonStage(3, "Ải 3 — Rừng Tuyết Cổ", (("022", 15, 0), ("024", 16, 0), ("029", 16, 0)), 2_500, 5_500),
            DungeonStage(4, "Ải 4 — Linh Thụ Thủ Vệ", (("041", 21, 0), ("043", 21, 1), ("048", 22, 0)), 4_000, 9_500),
            DungeonStage(5, "Ải 5 — Vệ Thần Tự Nhiên", (("041", 27, 1), ("047", 27, 1), ("051", 28, 1)), 6_000, 15_000),
            DungeonStage(6, "Ải 6 — Hộ Vệ Trái Cấm (BOSS)", (("049", 32, 1), ("051", 33, 1), ("055", 34, 2)), 12_000, 28_000),
        ),
    ),
    "gold_vault": DungeonWing(
        dungeon_id="gold_vault",
        name_vi="Kho Báu Rồng Vàng",
        emoji="🪙",
        description_vi="Săn lượng Vàng khổng lồ cho nâng đảo, mua rồng và rèn luyện skill Lv.1→Lv.5!",
        stages=(
            DungeonStage(1, "Cửa 1 — Hầm Đá Sơ Khai", (("004", 6, 0), ("009", 7, 0)), 4_000, 250),
            DungeonStage(2, "Cửa 2 — Mỏ Kim Sa", (("019", 11, 0), ("030", 12, 0), ("010", 11, 0)), 8_500, 500),
            DungeonStage(3, "Cửa 3 — Pháo Đài Đen", (("034", 16, 0), ("036", 16, 0), ("031", 17, 0)), 15_000, 900),
            DungeonStage(4, "Cửa 4 — Cự Long Địa Chấn", (("046", 22, 0), ("042", 22, 1), ("039", 23, 0)), 24_000, 1_500),
            DungeonStage(5, "Cửa 5 — Kho Báu Hải Vương", (("050", 28, 1), ("052", 28, 1), ("046", 29, 1)), 38_000, 2_500),
            DungeonStage(6, "Cửa 6 — Chúa Tể Thời Không (BOSS)", (("052", 33, 1), ("053", 34, 1), ("056", 36, 2)), 65_000, 4_500),
        ),
    ),
}

WING_ORDER: tuple[str, ...] = ("orb_tower", "food_trial", "gold_vault")


async def get_dungeon_overview(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Return weekly dungeon progress across all 3 wings for `user_id`."""
    week_id, _ = get_current_week_info(now=now)
    cur = await db.execute(
        "SELECT dungeon_id, cleared_stage FROM dungeon_progress WHERE user_id = ? AND week_id = ?",
        (user_id, week_id),
    )
    cleared_map = {str(r["dungeon_id"]): int(r["cleared_stage"]) for r in await cur.fetchall()}

    wings_out: list[dict[str, Any]] = []
    for wid in WING_ORDER:
        wing = DUNGEON_WINGS[wid]
        cleared = cleared_map.get(wid, 0)
        total = len(wing.stages)
        next_stage = wing.stages[cleared] if cleared < total else None
        wings_out.append(
            {
                "dungeon_id": wid,
                "name_vi": wing.name_vi,
                "emoji": wing.emoji,
                "description_vi": wing.description_vi,
                "cleared_stage": cleared,
                "total_stages": total,
                "completed": cleared >= total,
                "next_stage": next_stage,
            }
        )
    return {"week_id": week_id, "wings": wings_out}


def build_dungeon_battle(
    catalog: GameCatalog,
    player_name: str,
    player_team: list[dict[str, Any]],
    dungeon_id: str,
    stage_no: int,
) -> tuple[BattleState, DungeonStage]:
    """Construct a real 3v3 BattleState against the specified Dungeon stage enemies."""
    if dungeon_id not in DUNGEON_WINGS:
        raise ValueError(f"Phó bản không tồn tại: {dungeon_id}")
    wing = DUNGEON_WINGS[dungeon_id]
    if not (1 <= stage_no <= len(wing.stages)):
        raise ValueError(f"Ải không hợp lệ: {stage_no}")
    stage = wing.stages[stage_no - 1]
    enemy_records = [
        {"species_id": sid, "level": lv, "stars": st}
        for sid, lv, st in stage.enemies
    ]
    rule = RULES_BY_ID["open_masters"]
    state = create_battle(
        catalog,
        rule,
        player_name,
        player_team,
        f"{wing.emoji} {stage.title_vi}",
        enemy_records,
    )
    return state, stage


async def claim_dungeon_stage_victory(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    dungeon_id: str,
    stage_no: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Atomically record weekly stage clear and grant Gold, Food, Gems, Orbs & Breed Stones (idempotent)."""
    if dungeon_id not in DUNGEON_WINGS:
        raise ValueError(f"Phó bản không tồn tại: {dungeon_id}")
    wing = DUNGEON_WINGS[dungeon_id]
    if not (1 <= stage_no <= len(wing.stages)):
        raise ValueError(f"Ải không hợp lệ: {stage_no}")
    stage = wing.stages[stage_no - 1]
    ts = int(now if now is not None else time.time())
    week_id, _ = get_current_week_info(now=ts)

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT cleared_stage FROM dungeon_progress WHERE user_id = ? AND week_id = ? AND dungeon_id = ?",
            (user_id, week_id, dungeon_id),
        )
        row = await cur.fetchone()
        cleared = int(row["cleared_stage"]) if row is not None else 0
        if stage_no <= cleared:
            await db.execute("COMMIT")
            return {"already_cleared": True, "week_id": week_id, "stage_no": stage_no}
        if stage_no != cleared + 1:
            raise ValueError(f"Hãy vượt qua Ải {cleared + 1} trước khi đánh Ải {stage_no}!")

        await db.execute(
            """
            INSERT INTO dungeon_progress (user_id, week_id, dungeon_id, cleared_stage, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id, week_id, dungeon_id) DO UPDATE SET
                cleared_stage = excluded.cleared_stage,
                updated_at = excluded.updated_at
            """,
            (user_id, week_id, dungeon_id, stage_no, ts),
        )

        vip_lv = await get_player_vip_level(db, user_id)
        prosp_mult = await get_prosperity_combat_gold_mult(db, user_id, now=ts)
        gold_out = int(round(apply_vip_reward(stage.gold_reward, vip_lv) * prosp_mult))
        food_out = apply_vip_reward(stage.food_reward, vip_lv)

        ref_base = f"dungeon:{week_id}:{dungeon_id}:s{stage_no}"
        if gold_out > 0:
            await mutate_currency_in_tx(db, user_id, "gold", gold_out, reason=ref_base, ref_id=f"{ref_base}:g", ts=ts)
        if food_out > 0:
            await mutate_currency_in_tx(db, user_id, "food", food_out, reason=ref_base, ref_id=f"{ref_base}:f", ts=ts)
        if stage.gems_reward > 0:
            await mutate_currency_in_tx(db, user_id, "gems", stage.gems_reward, reason=ref_base, ref_id=f"{ref_base}:gem", ts=ts)
        orb_name = ""
        if stage.orb_species_id and stage.orb_amount > 0:
            await grant_orbs_in_tx(db, user_id, stage.orb_species_id, stage.orb_amount)
            orb_name = catalog.dragons[stage.orb_species_id].name_vi
        if stage.breed_stones_reward > 0:
            await db.execute(
                "UPDATE players SET breed_stones = breed_stones + ?, updated_at = ? WHERE user_id = ?",
                (stage.breed_stones_reward, ts, user_id),
            )
        if stage.golden_nets_reward > 0:
            await db.execute(
                "UPDATE players SET golden_nets = golden_nets + ?, updated_at = ? WHERE user_id = ?",
                (stage.golden_nets_reward, ts, user_id),
            )

        drop_stones = 2 + (2 if stage_no >= 5 else 0)
        await grant_equipment_materials_in_tx(db, user_id, enhance_stones=drop_stones, now=ts)
        dropped_equip = None
        if stage_no >= 5 or random.random() < 0.35:
            drop_rar = "BLUE" if stage_no >= 6 else "GREEN"
            dropped_equip = await grant_equipment_in_tx(
                db, user_id, random.choice(EQUIP_SLOT_ORDER), drop_rar, now=ts
            )

        await db.execute("COMMIT")
        return {
            "already_cleared": False,
            "week_id": week_id,
            "dungeon_id": dungeon_id,
            "dungeon_name": wing.name_vi,
            "stage_no": stage_no,
            "stage_title": stage.title_vi,
            "gold_reward": gold_out,
            "food_reward": food_out,
            "gems_reward": stage.gems_reward,
            "orb_species_id": stage.orb_species_id,
            "orb_name": orb_name,
            "orb_amount": stage.orb_amount,
            "breed_stones_reward": stage.breed_stones_reward,
            "golden_nets_reward": stage.golden_nets_reward,
            "drop_enhance_stones": drop_stones,
            "dropped_equip": dropped_equip,
            "wing_completed": stage_no >= len(wing.stages),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
