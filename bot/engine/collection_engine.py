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
    required_species: tuple[str, ...] = ()
    required_shiny_count: int = 0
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
    # --- PHASE 2 COLLECTIONS (Automatically appear when active_phase >= 2) ---
    CollectionSet(
        collection_id="p2_tropical_tempest",
        name_vi="Bão Tố Nhiệt Đới (Phase 2)",
        emoji="🌊",
        description_vi="Sưu tầm 6 loài R / VR khai mở Kỷ nguyên Giai đoạn 2 (#057 → #062).",
        required_species=("057", "058", "059", "060", "061", "062"),
        gold_reward=22_000,
        food_reward=10_000,
        joker_rewards=(("VR", 25), ("E", 15)),
        perk_rewards=(("breeding", 1),),
    ),
    CollectionSet(
        collection_id="p2_epic_legion",
        name_vi="Quân Đoàn Tinh Anh II (Phase 2)",
        emoji="⚔️",
        description_vi="Quy tụ 6 chiến long Epic Giai đoạn 2 (#063 → #068).",
        required_species=("063", "064", "065", "066", "067", "068"),
        gold_reward=32_000,
        food_reward=15_000,
        joker_rewards=(("E", 30), ("L", 20)),
        perk_rewards=(("damage", 1), ("health", 1)),
    ),
    CollectionSet(
        collection_id="p2_legendary_lords",
        name_vi="Ngũ Đại Lãnh Chúa II (Phase 2)",
        emoji="👑",
        description_vi="Sở hữu trọn bộ 5 rồng Huyền Thoại Giai đoạn 2 (#069 → #073).",
        required_species=("069", "070", "071", "072", "073"),
        gold_reward=55_000,
        food_reward=25_000,
        joker_rewards=(("L", 40),),
        perk_rewards=(("phoenix", 1), ("damage", 1)),
    ),
    CollectionSet(
        collection_id="p2_titans_and_vampire",
        name_vi="Hộ Vệ & Huyết Tộc (Phase 2)",
        emoji="🛡️",
        description_vi="Thu phục bộ ba Mythic Giai đoạn 2: Băng Thần, Hải Thần & Nữ Hoàng Huyết Tộc.",
        required_species=("074", "075", "076"),
        gold_reward=70_000,
        food_reward=32_000,
        joker_rewards=(("M", 30),),
        perk_rewards=(("phoenix", 2),),
    ),
    CollectionSet(
        collection_id="p2_solar_umbra_duality",
        name_vi="Nhật Nguyệt Chí Tôn (Phase 2)",
        emoji="☀️",
        description_vi="Chinh phục song hùng Heroic Giai đoạn 2: Quang Minh Thần Long & Vực Thẳm Hắc Đế!",
        required_species=("077", "078"),
        gold_reward=120_000,
        food_reward=55_000,
        joker_rewards=(("H", 25), ("M", 25)),
        perk_rewards=(("phoenix", 2), ("damage", 2), ("health", 2)),
    ),
    # --- SHINY MILESTONE COLLECTIONS ---
    CollectionSet(
        collection_id="shiny_first",
        name_vi="Thợ Săn Shiny Tập Sự (1 Shiny)",
        emoji="✨",
        description_vi="Sở hữu ít nhất 1 loài Rồng Shiny đột biến bất kỳ (lai tạo hoặc săn Rồng Lạc).",
        required_shiny_count=1,
        gold_reward=10_000,
        food_reward=4_500,
        joker_rewards=(("E", 20),),
        perk_rewards=(("breeding", 1),),
    ),
    CollectionSet(
        collection_id="shiny_trio",
        name_vi="Bộ Ba Ánh Sao (3 Loài Shiny)",
        emoji="🌟",
        description_vi="Sở hữu 3 loài Rồng Shiny khác nhau trong Bộ Sưu Tập.",
        required_shiny_count=3,
        gold_reward=25_000,
        food_reward=10_000,
        joker_rewards=(("L", 25),),
        perk_rewards=(("phoenix", 1), ("damage", 1)),
    ),
    CollectionSet(
        collection_id="shiny_master",
        name_vi="Bậc Thầy Đột Biến (6 Loài Shiny)",
        emoji="💫",
        description_vi="Sở hữu 6 loài Rồng Shiny khác nhau — minh chứng nhân phẩm đỉnh cao!",
        required_shiny_count=6,
        gold_reward=50_000,
        food_reward=22_000,
        joker_rewards=(("L", 30), ("M", 20)),
        perk_rewards=(("phoenix", 2),),
    ),
    CollectionSet(
        collection_id="shiny_legend",
        name_vi="Huyền Thoại Shiny (10 Loài Shiny)",
        emoji="👑",
        description_vi="Chinh phục 10 loài Rồng Shiny khác nhau — vinh danh Vua Săn Shiny toàn server!",
        required_shiny_count=10,
        gold_reward=90_000,
        food_reward=40_000,
        joker_rewards=(("M", 35), ("H", 20)),
        perk_rewards=(("phoenix", 2), ("damage", 2)),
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
        "SELECT DISTINCT species_id, is_shiny FROM player_dragons WHERE user_id = ?",
        (user_id,),
    )
    owned: set[str] = set()
    owned_shiny: set[str] = set()
    for r in await dcur.fetchall():
        sid = str(r["species_id"])
        owned.add(sid)
        if bool(r["is_shiny"]):
            owned_shiny.add(sid)

    ccur = await db.execute(
        "SELECT collection_id, claimed_at FROM collection_claims WHERE user_id = ?",
        (user_id,),
    )
    claimed_ids = {str(r["collection_id"]) for r in await ccur.fetchall()}

    items: list[dict[str, Any]] = []
    claimable_count = 0
    completed_count = 0
    shiny_list_sorted = sorted(s for s in owned_shiny if s in catalog.dragons)
    for c in COLLECTION_SETS:
        if c.required_shiny_count > 0:
            prog = min(len(owned_shiny), c.required_shiny_count)
            total = c.required_shiny_count
            is_complete = len(owned_shiny) >= c.required_shiny_count
            have_list = shiny_list_sorted
            missing_list: list[str] = []
        else:
            # Only display collections whose required species exist in active catalog
            if not all(sid in catalog.dragons for sid in c.required_species):
                continue
            have_list = [sid for sid in c.required_species if sid in owned]
            missing_list = [sid for sid in c.required_species if sid not in owned]
            prog = len(have_list)
            total = len(c.required_species)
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
                "progress": prog,
                "total": total,
                "completed": is_complete,
                "claimed": is_claimed,
                "can_claim": is_complete and not is_claimed,
                "is_shiny_set": c.required_shiny_count > 0,
            }
        )

    return {
        "owned_unique_count": len(owned),
        "owned_shiny_count": len(owned_shiny),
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

        if spec.required_shiny_count > 0:
            scur = await db.execute(
                "SELECT COUNT(DISTINCT species_id) FROM player_dragons WHERE user_id = ? AND is_shiny = 1",
                (user_id,),
            )
            have_shiny = int((await scur.fetchone())[0] or 0)
            if have_shiny < spec.required_shiny_count:
                raise ValueError(
                    f"Bộ **{spec.name_vi}** cần **{spec.required_shiny_count} loài Rồng Shiny** khác nhau "
                    f"(bạn hiện có **{have_shiny}/{spec.required_shiny_count}**)."
                )
        else:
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
