from __future__ import annotations

import datetime
from typing import Any

import aiosqlite

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

LEDGER_CATEGORIES: list[tuple[str, str]] = [
    ("all", "Tất cả lý do"),
    ("harvest", "🌾 Thu hoạch & Trồng trọt"),
    ("trade", "🏪 Giao dịch Chợ (Rồng / Trái cây / Mảnh)"),
    ("fee_tax", "💸 Phí đăng tin & Thuế sàn"),
    ("combat_boss", "⚔️ Đấu trường, Boss & Phó bản"),
    ("upgrade_shop", "🛠️ Nâng cấp, Cho ăn, Shop & Gacha"),
    ("raid_event", "🏴‍☠️ Cướp farm, Đua rồng, Thám hiểm & Q"),
    ("admin", "👑 Admin & Donate / Khởi tạo"),
]


def classify_ledger_reason(raw_reason: str | None) -> tuple[str, str]:
    """Return (category_key, clear_vietnamese_label) for both legacy codes and new Vietnamese reasons."""
    r = str(raw_reason or "").strip()
    low = r.lower()

    if not r:
        return ("admin", "Không rõ lý do")

    # 1. Fees & floor taxes
    if "thuế sàn" in low or "phí đăng tin" in low or low in ("market_list_fee_dragon", "market_list_fee_food", "trade_list_fee"):
        if low == "market_list_fee_dragon":
            return ("fee_tax", "Phí đăng tin Trade rồng")
        if low == "market_list_fee_food":
            return ("fee_tax", "Phí đăng tin Trade trái cây")
        if low == "trade_list_fee":
            return ("fee_tax", "Phí đăng tin Trade mảnh")
        return ("fee_tax", r)

    # 2. Trade & Market & Auction
    if (
        "trade rồng" in low
        or "trade trái cây" in low
        or "trade mảnh" in low
        or low.startswith("market_buy:")
        or low.startswith("market_cancel_refund:")
        or low.startswith("admin_market_cancel_refund:")
        or low == "market_escrow_food"
        or low.startswith("auction_")
    ):
        if low.startswith("market_buy:"):
            lid = r.split(":", 1)[1] if ":" in r else ""
            return ("trade", f"Giao dịch Chợ #{lid}".strip())
        if low == "market_escrow_food":
            return ("trade", "Ký quỹ đăng bán Trade trái cây")
        if low.startswith("market_cancel_refund:"):
            lid = r.split(":", 1)[1] if ":" in r else ""
            return ("trade", f"Hoàn trái cây hủy Trade #{lid}".strip())
        if low.startswith("admin_market_cancel_refund:"):
            lid = r.split(":", 1)[1] if ":" in r else ""
            return ("trade", f"Admin hoàn trái cây hủy Trade #{lid}".strip())
        if low.startswith("auction_"):
            return ("trade", f"Đấu giá server ({r})")
        return ("trade", r)

    # 3. Harvest & Farm & Habitat Gold
    if (
        "thu hoạch" in low
        or "trồng cây" in low
        or low == "collect_habitats"
        or low.startswith("harvest_farms:")
        or low.startswith("plant_crop:")
        or low.startswith("speedup_farms:")
    ):
        if low == "collect_habitats":
            return ("harvest", "Thu hoạch vàng chuồng rồng")
        if low.startswith("harvest_farms:"):
            cnt = r.split(":", 1)[1]
            return ("harvest", f"Thu hoạch trái cây ({cnt} ô)")
        if low.startswith("plant_crop:"):
            detail = r.split(":", 1)[1]
            return ("harvest", f"Trồng cây trang trại ({detail})")
        if low.startswith("speedup_farms:"):
            cnt = r.split(":", 1)[1]
            return ("harvest", f"Tăng tốc chín trái cây ({cnt} ô)")
        return ("harvest", r)

    # 4. Combat, Arena, Boss, Dungeons, Roguelike, Duels
    if (
        low.startswith("arena")
        or low.startswith("wb_")
        or low.startswith("world_boss")
        or low.startswith("dungeon")
        or low.startswith("roguelike")
        or low.startswith("duel_")
    ):
        if low == "arena_energy_refill":
            return ("combat_boss", "Nạp thể lực Đấu trường")
        if low.startswith("arena:"):
            return ("combat_boss", f"Thưởng trận Đấu trường ({r.split(':', 1)[1]})")
        if low.startswith("wb_hit:"):
            return ("combat_boss", f"Đánh Boss Thế Giới ({r.split(':', 1)[1]})")
        if low.startswith("wb_") or low.startswith("world_boss"):
            return ("combat_boss", f"Thưởng Boss Thế Giới ({r})")
        if low.startswith("dungeon"):
            return ("combat_boss", f"Vượt Phó bản ({r})")
        if low.startswith("roguelike"):
            return ("combat_boss", f"Tháp Vô Tận ({r})")
        if low.startswith("duel_"):
            return ("combat_boss", f"Thách đấu PvP ({r})")
        return ("combat_boss", r)

    # 5. Upgrades, Feeding, Shop, Gacha, Skills, Island/Habitat building
    if (
        low.startswith("feed:")
        or low.startswith("buy_dragon:")
        or low.startswith("shop:")
        or low.startswith("gacha:")
        or low.startswith("build_habitat:")
        or low.startswith("upgrade_habitat:")
        or low.startswith("unlock_island:")
        or low.startswith("unlock_farm")
        or low == "unlock_vip_farm"
        or low.startswith("skill_")
        or low.startswith("speedup_")
        or low.startswith("limit_break:")
        or low.startswith("rank_ascend:")
        or low.startswith("gold_vault")
    ):
        if low.startswith("feed:"):
            parts = r.split(":")
            lv = parts[2] if len(parts) > 2 else ""
            return ("upgrade_shop", f"Cho rồng ăn nâng cấp ({lv})".strip())
        if low.startswith("buy_dragon:"):
            return ("upgrade_shop", f"Mua rồng shop vàng (#{r.split(':', 1)[1]})")
        if low.startswith("shop:"):
            return ("upgrade_shop", f"Mua vật phẩm Shop Gems ({r.split(':', 1)[1]})")
        if low.startswith("gacha:"):
            return ("upgrade_shop", f"Quay Gacha / Rương ({r.split(':', 1)[1]})")
        if low.startswith("build_habitat:"):
            return ("upgrade_shop", f"Xây chuồng rồng ({r.split(':', 1)[1]})")
        if low.startswith("upgrade_habitat:"):
            return ("upgrade_shop", f"Nâng cấp chuồng rồng ({r.split(':', 1)[1]})")
        if low.startswith("unlock_island:"):
            return ("upgrade_shop", f"Mở khóa Đảo #{r.split(':', 1)[1]}")
        if low == "unlock_vip_farm":
            return ("upgrade_shop", "Mở khóa Nông Trại Pha Lê VIP")
        if low.startswith("unlock_farm"):
            return ("upgrade_shop", f"Mở thêm ô Nông trại ({r})")
        if low.startswith("skill_swap:"):
            return ("upgrade_shop", "Đổi kỹ năng rồng")
        if low.startswith("skill_train:"):
            return ("upgrade_shop", f"Rèn luyện kỹ năng ({r.split(':')[-1]})")
        if low.startswith("speedup_breed:"):
            return ("upgrade_shop", "Tăng tốc lai rồng")
        if low.startswith("speedup_hatch:"):
            return ("upgrade_shop", "Tăng tốc ấp trứng")
        if low.startswith("speedup_training:"):
            return ("upgrade_shop", "Tăng tốc rèn kỹ năng")
        if low.startswith("limit_break:"):
            return ("upgrade_shop", f"Đột phá giới hạn cấp ({r.split(':')[-1]})")
        if low.startswith("rank_ascend:"):
            return ("upgrade_shop", f"Thăng bậc chiến công ({r.split(':')[-1]})")
        if low.startswith("gold_vault"):
            return ("upgrade_shop", "Kho Báu Vàng Đổi Quà")
        return ("upgrade_shop", r)

    # 6. Raids, Quests, Race, Expeditions, Alliances, Collections
    if (
        low.startswith("raid_")
        or low.startswith("farm_shield:")
        or low.startswith("race_")
        or low.startswith("quest")
        or low == "daily_checkin"
        or low == "dragon_pass_claim"
        or low.startswith("expedition")
        or low.startswith("exp:")
        or low.startswith("alliance")
        or low.startswith("collection")
    ):
        if low == "daily_checkin":
            return ("raid_event", "Điểm danh hàng ngày")
        if low == "quest_claim":
            return ("raid_event", "Nhận thưởng Nhiệm vụ")
        if low == "dragon_pass_claim":
            return ("raid_event", "Nhận thưởng Dragon Pass")
        if low.startswith("raid_farm_gain:") or low.startswith("raid_vault_gain:"):
            return ("raid_event", f"Cướp farm thành công ({r.split(':', 1)[1]})")
        if low.startswith("raid_vault_loss:"):
            return ("raid_event", f"Bị cướp kho trái cây ({r.split(':', 1)[1]})")
        if low.startswith("raid_caught_fine:"):
            return ("raid_event", f"Bị bắt khi đi cướp farm ({r.split(':', 1)[1]})")
        if low.startswith("raid_guard_reward:"):
            return ("raid_event", f"Thưởng bắt trộm farm ({r.split(':', 1)[1]})")
        if low.startswith("farm_shield:"):
            return ("raid_event", f"Mua khiên bảo vệ nông trại ({r.split(':', 1)[1]})")
        if low.startswith("race_skip:"):
            return ("raid_event", f"Nhảy chặng Heroic Race ({r.split(':', 1)[1]})")
        return ("raid_event", r)

    # 7. Admin / Donate / Starter
    if low == "starter_grant":
        return ("admin", "Quà khởi tạo tài khoản mới")
    if low == "promo_bonus":
        return ("admin", "Khuyến mãi Donate (không tính VIP)")
    if low.startswith("admin_clawback"):
        detail = r.split(":", 1)[1].strip() if ":" in r else ""
        return ("admin", f"Admin thu hồi tài nguyên ({detail})" if detail else "Admin thu hồi tài nguyên")
    if "donate" in low or low.startswith("admin"):
        if low == "admin_donate_approved":
            return ("admin", "Admin duyệt Donate")
        return ("admin", r)

    return ("admin", r)


def format_ledger_entry(row: dict[str, Any]) -> dict[str, Any]:
    cat, label_vi = classify_ledger_reason(row.get("reason"))
    ts = int(row.get("created_at") or 0)
    time_str = datetime.datetime.fromtimestamp(ts, tz=VN_TZ).strftime("%H:%M %d/%m/%Y") if ts else "—"
    return {
        **row,
        "category": cat,
        "reason_vi": label_vi,
        "created_at_str": time_str,
    }


async def query_ledger_entries(
    db: aiosqlite.Connection,
    *,
    user_id: int | None = None,
    currency: str | None = None,
    direction: str | None = None,
    category: str | None = None,
    q: str | None = None,
    limit: int = 80,
) -> list[dict[str, Any]]:
    """Query currency_ledger with optional player, currency, direction, category, and keyword filters."""
    where_clauses: list[str] = []
    params: list[Any] = []

    if user_id is not None and user_id > 0:
        where_clauses.append("l.user_id = ?")
        params.append(int(user_id))
    if currency in ("gold", "gems", "food"):
        where_clauses.append("l.currency = ?")
        params.append(currency)
    if direction == "in":
        where_clauses.append("l.delta > 0")
    elif direction == "out":
        where_clauses.append("l.delta < 0")

    kw = (q or "").strip().lower()
    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    # Fetch slightly more rows when post-filtering by category/search on translated Vietnamese label
    fetch_limit = max(limit, 300) if (category and category != "all") or kw else limit

    cur = await db.execute(
        f"""
        SELECT l.*, p.username
        FROM currency_ledger l
        LEFT JOIN players p ON p.user_id = l.user_id
        {where_sql}
        ORDER BY l.tx_id DESC
        LIMIT ?
        """,
        (*params, int(fetch_limit)),
    )
    out: list[dict[str, Any]] = []
    for r in await cur.fetchall():
        item = format_ledger_entry(dict(r))
        if category and category != "all" and item["category"] != category:
            continue
        if kw:
            haystack = " ".join(
                [
                    str(item.get("reason") or ""),
                    str(item.get("reason_vi") or ""),
                    str(item.get("ref_id") or ""),
                    str(item.get("username") or ""),
                    str(item.get("user_id") or ""),
                ]
            ).lower()
            if kw not in haystack:
                continue
        out.append(item)
        if len(out) >= limit:
            break
    return out
