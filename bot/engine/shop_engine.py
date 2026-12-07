from __future__ import annotations

import random
import time
from typing import Any

import aiosqlite

from bot.engine.catalog import GameCatalog
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.empower_engine import grant_orbs_in_tx
from bot.engine.joker_engine import grant_joker_orbs_in_tx
from bot.engine.perk_rank_engine import PERK_ORDER, PERK_SPECS, grant_perk_in_tx

SHOP_ITEMS: dict[str, dict[str, Any]] = {
    "breed_slot_2": {
        "name_vi": "Mở Hang Lai Thứ 2 (Vĩnh Viễn)",
        "cost_gems": 250,
        "desc": "Lai tạo song song 2 cặp rồng cùng lúc!",
    },
    "hatch_slot_3": {
        "name_vi": "Mở Ô Ấp Thứ 3 (Vĩnh Viễn)",
        "cost_gems": 120,
        "desc": "Tăng sức chứa Nhà Ấp Trứng lên 3 ô.",
    },
    "hatch_slot_4": {
        "name_vi": "Mở Ô Ấp Thứ 4 (Vĩnh Viễn)",
        "cost_gems": 220,
        "desc": "Tăng sức chứa Nhà Ấp Trứng lên tối đa 4 ô.",
    },
    "storage_50": {
        "name_vi": "Mở Rộng Kho Rồng (+50 Ô)",
        "cost_gems": 100,
        "desc": "Tăng sức chứa Kho Rồng thêm +50 con (có thể mua nhiều lần).",
    },
    "golden_net": {
        "name_vi": "Lưới Hoàng Kim (Bắt 100%)",
        "cost_gems": 30,
        "desc": "Chắc chắn bắt 100% Rồng Lạc mọi độ hiếm kể cả Legendary/Shiny.",
    },
    "breed_stone": {
        "name_vi": "Đá Bảo Toàn Lai (+20% Bậc Cao)",
        "cost_gems": 45,
        "desc": "Tăng mạnh cơ hội ra rồng Epic/Legendary khi lai tạo.",
    },
    "monthly_pass": {
        "name_vi": "Thẻ Tháng Long Vương (30 ngày)",
        "cost_gems": 300,
        "desc": "+20% Vàng Chuồng & Trái Cây Trang Trại suốt 30 ngày + tặng 1 Lưới Vàng.",
    },
    "mythic_chest": {
        "name_vi": "Rương Thần Thoại Mythic (Pity 10)",
        "cost_gems": 80,
        "desc": "Quay Mythic (Hỏa Thần Titan / Bá Tước Vampire). Tối đa 10 lần chắc chắn ra Mythic!",
    },
    "party_fireworks": {
        "name_vi": "Pháo Hoa Đảo (Party Buff 1 Giờ)",
        "cost_gems": 100,
        "desc": "Kích hoạt x2 Rồng Lạc Hiếm & Shiny cho CẢ 13 NGƯỜI trong 60 phút + tặng chủ tiệc 1 Lưới Hoàng Kim!",
    },
    "perk_chest": {
        "name_vi": "Rương Ngọc Rồng Ngẫu Nhiên (1 Viên)",
        "cost_gems": 40,
        "desc": "Mở ngẫu nhiên 1 viên Ngọc Rồng (🔥 Phượng Hoàng / ⚔️ Công Phá / ❤️ Sinh Mệnh / 🥚 Lai Tạo) để khảm tại `/ngoc`.",
    },
    "perk_phoenix": {
        "name_vi": "Ngọc Phượng Hoàng (Chọn Thẳng 1 Viên)",
        "cost_gems": 65,
        "desc": "Nhận thẳng 1 viên 🔥 Ngọc Phượng Hoàng (hồi sinh 1 lần/trận khi bị hạ gục) để khảm hoặc nâng cấp tại `/ngoc`.",
    },
    "joker_l_pack": {
        "name_vi": "Gói 25 Mảnh Vạn Năng Huyền Thoại (L)",
        "cost_gems": 50,
        "desc": "Nhận ngay +25 🃏 Mảnh Vạn Năng bậc L để bù khi `/nangsao` hoặc `/trieuhoi` rồng Huyền Thoại (Cuối tuần Happy Hour dùng tới 99!).",
    },
    "joker_m_pack": {
        "name_vi": "Gói 20 Mảnh Vạn Năng Thần Thoại (M)",
        "cost_gems": 75,
        "desc": "Nhận ngay +20 🃏 Mảnh Vạn Năng bậc M để bù khi `/nangsao` hoặc `/trieuhoi` rồng Thần Thoại (Mythic).",
    },
}


async def buy_gem_shop_item(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    item_id: str,
    now: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Atomic Gem Shop purchase covering infrastructure upgrades, tools, Mythic Gacha (Pity 10) & Party Fireworks."""
    if item_id not in SHOP_ITEMS:
        raise ValueError(f"Vật phẩm không tồn tại: {item_id}")
    spec = SHOP_ITEMS[item_id]
    cost = int(spec["cost_gems"])
    ts = int(now if now is not None else time.time())
    rand = rng or random.Random()

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT * FROM players WHERE user_id = ?", (user_id,))
        prow = await cur.fetchone()
        if prow is None:
            raise ValueError(f"Player {user_id} not found")

        reward_summary = ""
        extra: dict[str, Any] = {}

        if item_id == "breed_slot_2":
            if int(prow["max_breed_slots"]) >= 2:
                raise ValueError("Bạn đã mở khóa Hang Lai Thứ 2 rồi!")
            new_gems = await mutate_currency_in_tx(
                db, user_id, "gems", -cost, "shop:breed_slot_2", ref_id=f"infra:breed2:{user_id}", ts=ts
            )
            await db.execute("UPDATE players SET max_breed_slots = 2, updated_at = ? WHERE user_id = ?", (ts, user_id))
            reward_summary = "Đã mở khóa vĩnh viễn **Hang Lai Thứ 2**!"

        elif item_id == "hatch_slot_3":
            if int(prow["max_hatch_slots"]) >= 3:
                raise ValueError("Bạn đã mở khóa Ô Ấp Thứ 3 rồi!")
            new_gems = await mutate_currency_in_tx(
                db, user_id, "gems", -cost, "shop:hatch_slot_3", ref_id=f"infra:hatch3:{user_id}", ts=ts
            )
            await db.execute("UPDATE players SET max_hatch_slots = 3, updated_at = ? WHERE user_id = ?", (ts, user_id))
            reward_summary = "Đã mở khóa vĩnh viễn **Ô Ấp Trứng Thứ 3**!"

        elif item_id == "hatch_slot_4":
            if int(prow["max_hatch_slots"]) < 3:
                raise ValueError("Hãy mở khóa Ô Ấp Thứ 3 trước!")
            if int(prow["max_hatch_slots"]) >= 4:
                raise ValueError("Bạn đã mở khóa Ô Ấp Thứ 4 rồi!")
            new_gems = await mutate_currency_in_tx(
                db, user_id, "gems", -cost, "shop:hatch_slot_4", ref_id=f"infra:hatch4:{user_id}", ts=ts
            )
            await db.execute("UPDATE players SET max_hatch_slots = 4, updated_at = ? WHERE user_id = ?", (ts, user_id))
            reward_summary = "Đã mở khóa vĩnh viễn **Ô Ấp Trứng Thứ 4**!"

        elif item_id == "storage_50":
            new_gems = await mutate_currency_in_tx(
                db, user_id, "gems", -cost, "shop:storage_50", ts=ts
            )
            await db.execute(
                "UPDATE players SET max_storage_slots = max_storage_slots + 50, updated_at = ? WHERE user_id = ?",
                (ts, user_id),
            )
            st_cur = await db.execute("SELECT max_storage_slots FROM players WHERE user_id = ?", (user_id,))
            new_cap = int((await st_cur.fetchone())[0])
            reward_summary = f"📦 Đã mở rộng **Kho Rồng thêm +50 ô** (Sức chứa mới: **{new_cap}** con)!"
            extra["max_storage_slots"] = new_cap

        elif item_id == "golden_net":
            new_gems = await mutate_currency_in_tx(db, user_id, "gems", -cost, "shop:golden_net", ts=ts)
            await db.execute("UPDATE players SET golden_nets = golden_nets + 1, updated_at = ? WHERE user_id = ?", (ts, user_id))
            reward_summary = "Nhận **+1 ✨ Lưới Hoàng Kim**!"

        elif item_id == "breed_stone":
            new_gems = await mutate_currency_in_tx(db, user_id, "gems", -cost, "shop:breed_stone", ts=ts)
            await db.execute("UPDATE players SET breed_stones = breed_stones + 1, updated_at = ? WHERE user_id = ?", (ts, user_id))
            reward_summary = "Nhận **+1 🔮 Đá Bảo Toàn Lai**!"

        elif item_id == "monthly_pass":
            new_gems = await mutate_currency_in_tx(db, user_id, "gems", -cost, "shop:monthly_pass", ts=ts)
            base_until = max(ts, int(prow["monthly_pass_until"]))
            new_until = base_until + 30 * 86400
            await db.execute(
                "UPDATE players SET monthly_pass_until = ?, golden_nets = golden_nets + 1, vip_level = MAX(vip_level, 1), updated_at = ? WHERE user_id = ?",
                (new_until, ts, user_id),
            )
            reward_summary = "Kích hoạt **Thẻ Tháng Long Vương (+30 ngày)** & tặng kèm **+1 Lưới Hoàng Kim**!"
            extra["monthly_pass_until"] = new_until

        elif item_id == "party_fireworks":
            new_gems = await mutate_currency_in_tx(db, user_id, "gems", -cost, "shop:party_fireworks", ts=ts)
            await db.execute("UPDATE players SET golden_nets = golden_nets + 1, updated_at = ? WHERE user_id = ?", (ts, user_id))
            party_until = ts + 3600
            reward_summary = "🎆 Đã bắn **Pháo Hoa Đảo** (x2 Rồng Lạc Hiếm & Shiny cho cả server trong 60 phút) + tặng bạn **+1 Lưới Hoàng Kim**!"
            extra["party_buff_until"] = party_until

        elif item_id == "perk_chest":
            new_gems = await mutate_currency_in_tx(db, user_id, "gems", -cost, "shop:perk_chest", ts=ts)
            picked = rand.choice(PERK_ORDER)
            sp_perk = PERK_SPECS[picked]
            total_stones = await grant_perk_in_tx(db, user_id, picked, 1)
            reward_summary = (
                f"💎 Mở **Rương Ngọc Rồng** nhận được **+1 {sp_perk.emoji} {sp_perk.name_vi}** "
                f"(Hiện có: **{total_stones}** viên — dùng `/ngoc` để khảm hoặc nâng cấp)!"
            )
            extra.update({"perk_type": picked, "perk_total": total_stones})

        elif item_id == "perk_phoenix":
            new_gems = await mutate_currency_in_tx(db, user_id, "gems", -cost, "shop:perk_phoenix", ts=ts)
            sp_perk = PERK_SPECS["phoenix"]
            total_stones = await grant_perk_in_tx(db, user_id, "phoenix", 1)
            reward_summary = (
                f"🔥 Nhận thẳng **+1 {sp_perk.emoji} {sp_perk.name_vi}** "
                f"(Hiện có: **{total_stones}** viên — dùng `/ngoc` để khảm hoặc nâng cấp)!"
            )
            extra.update({"perk_type": "phoenix", "perk_total": total_stones})

        elif item_id == "joker_l_pack":
            new_gems = await mutate_currency_in_tx(db, user_id, "gems", -cost, "shop:joker_l_pack", ts=ts)
            total_jk = await grant_joker_orbs_in_tx(db, user_id, "L", 25)
            reward_summary = (
                f"🃏 Nhận ngay **+25 Mảnh Vạn Năng Huyền Thoại (L)** "
                f"(Tổng hiện có: **{total_jk}** mảnh L — xem tại `/manh`)!"
            )
            extra.update({"joker_rarity": "L", "joker_added": 25, "joker_total": total_jk})

        elif item_id == "joker_m_pack":
            new_gems = await mutate_currency_in_tx(db, user_id, "gems", -cost, "shop:joker_m_pack", ts=ts)
            total_jk = await grant_joker_orbs_in_tx(db, user_id, "M", 20)
            reward_summary = (
                f"🃏 Nhận ngay **+20 Mảnh Vạn Năng Thần Thoại (M)** "
                f"(Tổng hiện có: **{total_jk}** mảnh M — xem tại `/manh`)!"
            )
            extra.update({"joker_rarity": "M", "joker_added": 20, "joker_total": total_jk})

        elif item_id == "mythic_chest":
            new_gems = await mutate_currency_in_tx(db, user_id, "gems", -cost, "shop:mythic_chest", ts=ts)
            pity = int(prow["pity_gacha"])
            mythics = [d.id for d in catalog.dragons.values() if d.rarity == "M"]
            legends = [d.id for d in catalog.dragons.values() if d.rarity == "L"]

            roll = rand.random()
            hit_mythic = (pity >= 9) or (roll < 0.12)
            if hit_mythic:
                sid = rand.choice(mythics)
                sp = catalog.dragons[sid]
                await db.execute("UPDATE players SET pity_gacha = 0, updated_at = ? WHERE user_id = ?", (ts, user_id))
                # Deliver to Hatchery or +150 Mythic Orbs
                max_hatch = int(prow["max_hatch_slots"])
                h_cur = await db.execute("SELECT slot_index FROM hatchery_slots WHERE user_id = ? AND claimed = 0", (user_id,))
                used = {int(r[0]) for r in await h_cur.fetchall()}
                free = next((i for i in range(1, max_hatch + 1) if i not in used), None)
                if free is not None:
                    await db.execute(
                        "INSERT INTO hatchery_slots (user_id, slot_index, species_id, is_shiny, source, started_at, finish_at, claimed) "
                        "VALUES (?, ?, ?, 0, 'GACHA', ?, ?, 0)",
                        (user_id, free, sid, ts, ts + sp.hatch_seconds // 2),
                    )
                    reward_summary = f"🌟 **NỔ HŨ MYTHIC!** Trúng trứng **{sp.name_vi}** vào Ô Ấp #{free}!"
                else:
                    await grant_orbs_in_tx(db, user_id, sid, 150)
                    reward_summary = f"🌟 **NỔ HŨ MYTHIC!** Trúng **150 Mảnh {sp.name_vi}** (đủ triệu hồi ngay)!"
                extra.update({"gacha_tier": "MYTHIC", "species_id": sid, "pity_after": 0})
            elif roll < 0.40:
                sid = rand.choice(legends)
                sp = catalog.dragons[sid]
                await db.execute("UPDATE players SET pity_gacha = ?, updated_at = ? WHERE user_id = ?", (pity + 1, ts, user_id))
                await grant_orbs_in_tx(db, user_id, sid, 60)
                reward_summary = f"✨ Trúng **60 Mảnh Huyền Thoại {sp.name_vi}**! (Pity Mythic: {pity + 1}/10)"
                extra.update({"gacha_tier": "LEGEND_ORBS", "species_id": sid, "pity_after": pity + 1})
            else:
                sid = rand.choice(mythics)
                sp = catalog.dragons[sid]
                await db.execute("UPDATE players SET pity_gacha = ?, updated_at = ? WHERE user_id = ?", (pity + 1, ts, user_id))
                await grant_orbs_in_tx(db, user_id, sid, 25)
                await mutate_currency_in_tx(db, user_id, "food", 8000, "gacha:bonus_food", ts=ts)
                reward_summary = f"🎁 Nhận **25 Mảnh {sp.name_vi}** + **8,000 🍖 Trái Cây**! (Pity Mythic: {pity + 1}/10)"
                extra.update({"gacha_tier": "MYTHIC_ORBS", "species_id": sid, "pity_after": pity + 1})

        await db.execute("COMMIT")
        return {
            "item_id": item_id,
            "cost_gems": cost,
            "new_gems_balance": new_gems,
            "summary": reward_summary,
            **extra,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
