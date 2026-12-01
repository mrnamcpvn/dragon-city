from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import aiosqlite

from bot.engine.catalog import GameCatalog
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.joker_engine import grant_joker_orbs_in_tx
from bot.engine.perk_rank_engine import PERK_SPECS, grant_perk_in_tx


@dataclass(frozen=True)
class CollectionSet:
    collection_id: str
    name_vi: str
    emoji: str
    description_vi: str
    required_species: tuple[str, ...]
    gold_reward: int = 0
    food_reward: int = 0
    joker_rewards: tuple[tuple[str, int], ...] = ()   # ((rarity, amount), ...)
    perk_rewards: tuple[tuple[str, int], ...] = ()    # ((perk_type, amount), ...)


# STRICT ECONOMY RULE: 0 Gems, 0 Golden Nets, 0 Breed Stones — purely Gold, Food, Dragon Perks & Joker Orbs!
COLLECTION_SETS: tuple[CollectionSet, ...] = (
    CollectionSet(
        collection_id="starter_elements",
        name_vi="Tứ Đại Nguyên Tố",
        emoji="🌱",
        description_vi="Sở hữu trọn bộ 4 rồng sơ khai: Lửa, Biển, Mộc, Đất.",
        required_species=("001", "002", "003", "004"),
        gold_reward=3_000,
        food_reward=1_500,
        joker_rewards=(("R", 15),),
        perk_rewards=(("health", 1),),
    ),
    CollectionSet(
        collection_id="elemental_masters",
        name_vi="Bát Đại Nguyên Tố",
        emoji="⚡",
        description_vi="Thu thập đủ cả 8 rồng đơn hệ cơ bản & cao cấp (Lửa → Bóng Tối).",
        required_species=("001", "002", "003", "004", "005", "006", "007", "008"),
        gold_reward=8_000,
        food_reward=3_500,
        joker_rewards=(("VR", 20),),
        perk_rewards=(("damage", 1),),
    ),
    CollectionSet(
        collection_id="fire_and_ice",
        name_vi="Băng Hỏa Song Hành",
        emoji="❄️",
        description_vi="Tập hợp các chiến long lai Lửa, Băng & Địa Chấn đặc sắc.",
        required_species=("009", "016", "020", "025", "026"),
        gold_reward=6_500,
        food_reward=2_800,
        joker_rewards=(("E", 15),),
        perk_rewards=(("breeding", 1),),
    ),
    CollectionSet(
        collection_id="light_and_shadow",
        name_vi="Ánh Sáng & Bóng Tối",
        emoji="🌗",
        description_vi="Sưu tầm 6 rồng lai Quang Minh & Hắc Ám tiêu biểu.",
        required_species=("027", "031", "033", "037", "044", "045"),
        gold_reward=12_000,
        food_reward=5_000,
        joker_rewards=(("E", 25),),
        perk_rewards=(("phoenix", 1),),
    ),
    CollectionSet(
        collection_id="epic_vanguard",
        name_vi="Đội Tiên Phong Tinh Anh",
        emoji="🟣",
        description_vi="Sở hữu 5 chiến tướng Epic nòng cốt của Đấu Trường.",
        required_species=("039", "040", "041", "042", "043"),
        gold_reward=15_000,
        food_reward=6_500,
        joker_rewards=(("L", 20),),
        perk_rewards=(("damage", 1), ("health", 1)),
    ),
    CollectionSet(
        collection_id="legendary_pantheon",
        name_vi="Huyền Thoại Tụ Hội",
        emoji="🟠",
        description_vi="Quy tụ đủ 5 đại rồng Huyền Thoại Giai Đoạn 1.",
        required_species=("049", "050", "051", "052", "053"),
        gold_reward=35_000,
        food_reward=15_000,
        joker_rewards=(("L", 35),),
        perk_rewards=(("phoenix", 1), ("breeding", 1)),
    ),
    CollectionSet(
        collection_id="mythic_guardians",
        name_vi="Hộ Vệ Thần Thoại",
        emoji="🩷",
        description_vi="Chiêu mộ thành công bộ đôi Mythic đầu tiên: Hỏa Thần & Huyết Long.",
        required_species=("054", "055"),
        gold_reward=30_000,
        food_reward=12_000,
        joker_rewards=(("M", 25),),
        perk_rewards=(("phoenix", 1),),
    ),
    CollectionSet(
        collection_id="pure_sanctuary",
        name_vi="Thánh Điện Thuần Khiết (Pure)",
        emoji="✨",
        description_vi="Sưu tầm đủ bộ 4 rồng Hệ Thuần Khiết quý hiếm!",
        required_species=("121", "122", "123", "124"),
        gold_reward=40_000,
        food_reward=18_000,
        joker_rewards=(("L", 30), ("M", 15)),
        perk_rewards=(("phoenix", 2),),
    ),
    CollectionSet(
        collection_id="primal_awakening",
        name_vi="Kỷ Nguyên Nguyên Thủy (Primal)",
        emoji="🦖",
        description_vi="Chinh phục cả Nguyên Thủy Long & Bá Vương Nguyên Thủy!",
        required_species=("125", "126"),
        gold_reward=40_000,
        food_reward=18_000,
        joker_rewards=(("M", 25),),
        perk_rewards=(("damage", 2),),
    ),
)

COLLECTIONS_BY_ID: dict[str, CollectionSet] = {c.collection_id: c for c in COLLECTION_SETS}


def format_collection_rewards(c: CollectionSet) -> str:
    parts: list[str] = []
    if c.gold_reward:
        parts.append(f"+{c.gold_reward:,} 🪙")
    if c.food_reward:
        parts.append(f"+{c.food_reward:,} 🍖")
    for rar, amt in c.joker_rewards:
        parts.append(f"+{amt} 🃏 Vạn Năng ({rar})")
    for ptype, amt in c.perk_rewards:
        sp = PERK_SPECS[ptype]
        parts.append(f"+{amt} {sp.emoji} {sp.name_vi}")
    return " • ".join(parts)


async def get_player_collections_status(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
) -> dict[str, Any]:
    """Return all Dragon Book Collections with completion & claim status for `user_id`."""
    dcur = await db.execute(
        "SELECT DISTINCT species_id FROM player_dragons WHERE user_id = ?",
        (user_id,),
    )
    owned = {str(r["species_id"]) for r in await dcur.fetchall()}

    ccur = await db.execute(
        "SELECT collection_id, claimed_at FROM collection_claims WHERE user_id = ?",
        (user_id,),
    )
    claimed_ids = {str(r["collection_id"]) for r in await ccur.fetchall()}

    items: list[dict[str, Any]] = []
    claimable_count = 0
    completed_count = 0
    for c in COLLECTION_SETS:
        # Only display collections whose required species exist in active catalog
        if not all(sid in catalog.dragons for sid in c.required_species):
            continue
        have_list = [sid for sid in c.required_species if sid in owned]
        missing_list = [sid for sid in c.required_species if sid not in owned]
        is_complete = len(missing_list) == 0
        is_claimed = c.collection_id in claimed_ids
        if is_complete:
            completed_count += 1
        if is_complete and not is_claimed:
            claimable_count += 1
        items.append(
            {
                "spec": c,
                "collection_id": c.collection_id,
                "owned_species": have_list,
                "missing_species": missing_list,
                "progress": len(have_list),
                "total": len(c.required_species),
                "completed": is_complete,
                "claimed": is_claimed,
                "can_claim": is_complete and not is_claimed,
            }
        )

    return {
        "owned_unique_count": len(owned),
        "catalog_size": len(catalog.dragons),
        "collections": items,
        "completed_count": completed_count,
        "claimable_count": claimable_count,
    }


async def claim_collection_reward(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    collection_id: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Atomically verify species ownership and claim a Collection Set's rewards once (0 Gems)."""
    if collection_id not in COLLECTIONS_BY_ID:
        raise ValueError(f"Bộ sưu tập không tồn tại: {collection_id}")
    spec = COLLECTIONS_BY_ID[collection_id]
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        ccur = await db.execute(
            "SELECT 1 FROM collection_claims WHERE user_id = ? AND collection_id = ?",
            (user_id, collection_id),
        )
        if await ccur.fetchone() is not None:
            raise ValueError(f"Bạn đã nhận thưởng bộ **{spec.name_vi}** trước đó rồi!")

        dcur = await db.execute(
            "SELECT DISTINCT species_id FROM player_dragons WHERE user_id = ?",
            (user_id,),
        )
        owned = {str(r["species_id"]) for r in await dcur.fetchall()}
        missing = [sid for sid in spec.required_species if sid not in owned]
        if missing:
            miss_names = ", ".join(
                f"#{sid} {catalog.dragons[sid].name_vi}" if sid in catalog.dragons else f"#{sid}"
                for sid in missing
            )
            raise ValueError(f"Bộ **{spec.name_vi}** chưa đủ rồng! Còn thiếu: {miss_names}.")

        await db.execute(
            "INSERT INTO collection_claims (user_id, collection_id, claimed_at) VALUES (?, ?, ?)",
            (user_id, collection_id, ts),
        )

        ref = f"coll:{collection_id}:{user_id}"
        if spec.gold_reward > 0:
            await mutate_currency_in_tx(db, user_id, "gold", spec.gold_reward, reason=ref, ref_id=f"{ref}:g", ts=ts)
        if spec.food_reward > 0:
            await mutate_currency_in_tx(db, user_id, "food", spec.food_reward, reason=ref, ref_id=f"{ref}:f", ts=ts)
        for rar, amt in spec.joker_rewards:
            await grant_joker_orbs_in_tx(db, user_id, rar, amt)
        for ptype, amt in spec.perk_rewards:
            await grant_perk_in_tx(db, user_id, ptype, amt)

        await db.execute("COMMIT")
        return {
            "collection_id": collection_id,
            "name_vi": spec.name_vi,
            "emoji": spec.emoji,
            "gold_reward": spec.gold_reward,
            "food_reward": spec.food_reward,
            "joker_rewards": list(spec.joker_rewards),
            "perk_rewards": list(spec.perk_rewards),
            "reward_summary": format_collection_rewards(spec),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
