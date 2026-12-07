from __future__ import annotations

from typing import Any

from bot.config import settings
from bot.engine.alliance_engine import (
    ALLIANCE_DEFS,
    CHEST_THEMES,
    CHEST_TIERS,
    MIN_PERSONAL_POINTS_FOR_CHEST,
    MVP_BONUS_FOOD,
    MVP_BONUS_GOLD,
    MVP_BONUS_JOKER,
    MVP_BONUS_PERKS,
    VICTORY_BONUS_FOOD,
    VICTORY_BONUS_GOLD,
    VICTORY_BONUS_JOKER,
    VICTORY_BONUS_PERKS,
)
from bot.engine.alliance_roles import ALLIANCE_LEVEL_XP, ROLE_SPECS
from bot.engine.catalog import (
    EMPOWER_ORB_COSTS,
    GameCatalog,
    RARITY_META,
    STAR_MULTIPLIER,
)
from bot.engine.collection_engine import COLLECTION_SETS, format_collection_rewards
from bot.engine.dungeon_engine import DUNGEON_WINGS, WING_ORDER
from bot.engine.empower_engine import (
    RECALL_GOLD_COSTS,
    SUMMON_GOLD_COSTS,
    SUMMON_ORB_COSTS,
    calc_empower_gold_cost,
)
from bot.engine.expedition_engine import EXPEDITION_ZONES, ZONE_ORDER
from bot.engine.joker_engine import JOKER_HAPPY_HOUR_MAX, JOKER_NORMAL_RATIO
from bot.engine.perk_rank_engine import (
    PERK_ORDER,
    PERK_SPECS,
    PERK_UPGRADE_COST,
    RANK_TIERS,
)
from bot.engine.shop_engine import SHOP_ITEMS
from bot.engine.vip_engine import VIP_TIERS
from bot.engine.world_boss_engine import (
    CLEAR_REWARD_FOOD,
    CLEAR_REWARD_GOLD,
    CLEAR_REWARD_ORBS,
    RANK_BONUSES,
)
from web.counter_guide import ELEMENT_ORDER

COMMAND_GROUPS: list[dict[str, Any]] = [
    {
        "group": "🏝️ Đảo Bay, Túi Đồ, Nông Trại & Lai Tạo",
        "commands": [
            ("/tui [nguoi_choi]", "Mở Túi Đồ & Hành Trang 4 tab: Vàng/Food/Gems, Lưới Vàng, Đá Lai, toàn bộ Kho Mảnh (có lọc & triệu hồi nhanh), Ngọc Rồng, Mảnh Vạn Năng & VIP!"),
            ("/dao [so_dao]", "Xem Đảo Bay 2.5D, thu Vàng, xây/nâng Chuồng, chuyển qua lại Đảo #1→#5 và xếp rồng từ Kho."),
            ("/nongtrai", "Trồng 4 loại hạt giống Trái Cây (15p/2h/8h/24h), thu hoạch, mở tối đa 6 ô trại & mua Khiên chống trộm."),
            ("/rong [rong]", "Mở Thẻ Rồng HD (Hạng Chiến Đấu, Ngọc Rồng, 4 kỹ năng), duyệt Bộ Sưu Tập lọc/sắp xếp, cho ăn tiến hóa."),
            ("/muarong <ma_rong>", "Mua 8 loài rồng đơn hệ cơ bản (`001`–`008`) trực tiếp bằng Vàng đưa vào Nhà Ấp."),
            ("/lai <rong_1> <rong_2>", "Ghép đôi 2 rồng ≥ Lv.4 tạo trứng bí ẩn (bảo hiểm Pity 10, cộng thêm tỉ lệ từ Ngọc Lai Tạo & Đá Bảo Toàn)."),
            ("/aptrung", "Theo dõi Hang Lai & Nhà Ấp Trứng, chuyển trứng sang ấp, nở trứng ra rồng hoặc tăng tốc bằng Gems."),
            ("/tracuu <rong>", "Tra cứu chi tiết mọi loài rồng: thẻ 3 dạng tiến hóa, hệ khắc chế x2.0, công thức lai & nơi săn Mảnh."),
        ],
    },
    {
        "group": "⚔️ Đấu Trường PvP, Phó Bản & Boss Thế Giới",
        "commands": [
            ("/doihinh [slot_1..3]", "Xếp đội hình 3v3 cố định (dùng cho cả Công & Thủ PvP, Phó Bản và Boss Thế Giới)."),
            ("/arena", "Xem Luật Đấu Trường Tuần, BXH ELO server, Thể Lực Đấu Trường (6/6, hồi 1/30p) và nút nạp nhanh."),
            ("/dau [doi_thu] [danh_nhanh]", "Chiến 3v3 với Bot hoặc đồng đội! Hỗ trợ đánh tay chọn chiêu hoặc bật Đánh Nhanh Auto."),
            ("/phoban", "Phó Bản Vượt Ải Tuần (3 nhánh × 6 ải — reset Thứ 2): săn Vàng, Trái Cây & Mảnh Rồng, thua không mất lượt."),
            ("/boss", "Boss Thế Giới Co-op 13 người mỗi ngày (HP/Lv tự scale theo server): đánh săn Mảnh Boss + thưởng Top 1–3 DPS."),
            ("/bxh [loai]", "Bảng Xếp Hạng Top Rồng mạnh nhất, Top Đội Hình 3v3 và Vua Sưu Tập toàn server."),
        ],
    },
    {
        "group": "💎 Sức Mạnh Rồng: Skill, Sao, Ngọc & Bộ Sưu Tập",
        "commands": [
            ("/renluyen [rong]", "Trung Tâm Rèn Luyện: nâng cấp kỹ năng Lv.1→Lv.5 (+25% lực chiêu) hoặc học chiêu mới khắc hệ."),
            ("/ngoc [rong]", "Khảm & nâng cấp Ngọc Rồng (Phượng Hoàng, Công Phá, Sinh Mệnh, Lai Tạo) & xem tiến độ Hạng Chiến Đấu."),
            ("/bosuutap", "Sổ Bộ Sưu Tập (9 bộ Loài + 4 bộ Shiny): đủ bộ bấm nhận ngay Ngọc Rồng, Mảnh Vạn Năng, Vàng & Food."),
            ("/manh", "Xem kho Mảnh Rồng theo loài, kho 🃏 Mảnh Vạn Năng và trạng thái Happy Hour Cuối Tuần."),
            ("/phanra <rong>", "Phân rã (Recall) rồng trùng lặp để lấy 40–100 Mảnh Rồng cùng loài."),
            ("/nangsao <rong>", "Nâng Sao 0★ → 5★ (+80% HP/ATK ở 5★), tự động bù bằng Mảnh Vạn Năng nếu thiếu."),
            ("/trieuhoi <ma_rong>", "Triệu hồi trứng rồng trực tiếp từ Mảnh Rồng (hỗ trợ bù Mảnh Vạn Năng)."),
        ],
    },
    {
        "group": "🔥 Đại Chiến 2 Bang Hội, Sự Kiện & Giao Dịch",
        "commands": [
            ("/banghoi [kick] [them_vao_bang]", "Đại Bản Doanh riêng (Bang Chủ/Phó/Trưởng Lão), Quản Lý, Kick thành viên (chặn vào lại 24h), Admin thêm thành viên & Đại Chiến 2 Bang."),
            ("/duarong [nhay_chang_gems]", "Bản đồ Heroic Race (số vòng tự động theo thời lượng: 1 ngày = 1 vòng • Top 1: Rồng Thần H • Top 2: Rồng L ngẫu nhiên • Top 3: Rồng E ngẫu nhiên)."),
            ("/trade [hanh_dong]", "Chợ Tổng Hợp 3 tab: Mua/Bán Rồng (Khóa sau 1 lần trade), Trái Cây & Đổi Mảnh (phí đăng 5,000 🪙 • thuế sàn 10%, VIP 3+: 5%)."),
            ("/thamhiem", "Cử rồng rảnh đi Thám Hiểm 4h / 8h / 12h (đúng hệ nhận +25%→+75% thưởng Vàng, Food & Mảnh)."),
            ("/trom [muc_tieu]", "Lẻn trộm tối đa 40% Trái Cây quả chín vườn đồng đội, xem Radar, Báo Thù x1.5 hoặc bật Khiên 8h (5💎, không cộng dồn)."),
        ],
    },
    {
        "group": "👑 Cửa Hàng Gems, VIP & Quản Trị",
        "commands": [
            ("/shop [mua_ma]", "Cửa hàng Gems: Mở ô Lai/Ấp, Lưới Hoàng Kim, Đá Bảo Toàn, Thẻ Tháng, Rương Mythic, Ngọc Rồng & Mảnh Vạn Năng."),
            ("/vip", "Xem cấp VIP tích lũy (VIP 1→6), bảng đặc quyền giảm thời gian chờ, tăng % Vàng/Food & thêm lượt Arena/Boss."),
            ("/ronglac [do_hiem]", "[Admin] Thả sự kiện Rồng Lạc ngay trên kênh, tùy chọn độ hiếm C / R / VR / E / L (bỏ trống để ngẫu nhiên)."),
        ],
    },
]


def build_wiki_context(catalog: GameCatalog) -> dict[str, Any]:
    """Assemble 100% live-synced Dragon Realm Wiki data directly from active engines & catalog."""
    # 1. Elements (12 symmetric elements)
    elements_out = []
    for code in ELEMENT_ORDER:
        if code not in catalog.elements:
            continue
        el = catalog.elements[code]
        elements_out.append(
            {
                "code": el.code,
                "name_vi": el.name_vi,
                "name_en": el.name_en,
                "emoji": el.emoji,
                "color": el.color,
                "tier": el.tier,
                "unlock_phase": el.unlock_phase,
                "hab_cost": el.habitat.base_cost_gold,
                "hab_cap": el.habitat.base_capacity_gold,
                "strong": [catalog.elements[c] for c in el.strong_against],
                "weak": [catalog.elements[c] for c in el.weak_against],
            }
        )

    # 2. Pure & Primal showcase (#121..#126) + exact recipes
    pure_primal_ids = ("121", "122", "123", "124", "125", "126")
    pure_primal_dragons = []
    for sid in pure_primal_ids:
        sp = catalog.dragons.get(sid)
        if sp is None:
            continue
        recipes_for_sp = []
        for rec in catalog.recipes:
            total_w = sum(o.weight for o in rec.outcomes)
            for o in rec.outcomes:
                if o.species_id == sid:
                    p1 = catalog.dragons[rec.parents[0]]
                    p2 = catalog.dragons[rec.parents[1]]
                    recipes_for_sp.append(
                        f"#{p1.id} {p1.name_vi} + #{p2.id} {p2.name_vi} ({round(o.weight / max(1, total_w) * 100)}%)"
                    )
        pure_primal_dragons.append(
            {
                "id": sp.id,
                "name_vi": sp.name_vi,
                "name_en": sp.name_en,
                "rarity": sp.rarity,
                "rarity_color": RARITY_META[sp.rarity]["color"],
                "elements": [catalog.elements[e] for e in sp.elements],
                "sprite": f"/assets/dragons/{sp.id}_{sp.slug}/lord.webp",
                "passive": catalog.passives[sp.passive_id].name_vi if sp.passive_id else "",
                "passive_desc": catalog.passives[sp.passive_id].description_vi if sp.passive_id else "",
                "recipes": recipes_for_sp,
            }
        )

    # 3. Combat Ranks & Dragon Perks
    ranks_out = [
        {
            "emoji": r.emoji or "▫️",
            "name_vi": r.name_vi,
            "min_kills": r.min_kills,
            "bonus_pct": int(round(r.stat_bonus_pct * 100)),
        }
        for r in RANK_TIERS
    ]
    perks_out = [
        {
            "type": pt,
            "emoji": PERK_SPECS[pt].emoji,
            "name_vi": PERK_SPECS[pt].name_vi,
            "desc": PERK_SPECS[pt].description_vi,
            "label": PERK_SPECS[pt].value_label,
            "lv1": int(round(PERK_SPECS[pt].values_by_level[0] * 100)),
            "lv2": int(round(PERK_SPECS[pt].values_by_level[1] * 100)),
            "lv3": int(round(PERK_SPECS[pt].values_by_level[2] * 100)),
        }
        for pt in PERK_ORDER
    ]

    # 4. Empower & Summon tables
    empower_rows = [
        {
            "star": st,
            "cost": EMPOWER_ORB_COSTS[st],
            "gold_min": calc_empower_gold_cost("C", st),
            "gold_max": calc_empower_gold_cost("H", st),
            "mult_pct": int(round((STAR_MULTIPLIER[st] - 1.0) * 100)),
            "weekday_joker": int(EMPOWER_ORB_COSTS[st] * JOKER_NORMAL_RATIO),
            "happy_joker": min(JOKER_HAPPY_HOUR_MAX, EMPOWER_ORB_COSTS[st] - 1),
        }
        for st in range(1, 6)
    ]
    summon_rows = [
        {
            "rarity": rar,
            "name_vi": RARITY_META[rar]["name_vi"],
            "color": RARITY_META[rar]["color"],
            "cost": SUMMON_ORB_COSTS[rar],
            "cost_gold": SUMMON_GOLD_COSTS[rar],
            "recall_gold": RECALL_GOLD_COSTS[rar],
            "weekday_joker": int(SUMMON_ORB_COSTS[rar] * JOKER_NORMAL_RATIO),
            "happy_joker": min(JOKER_HAPPY_HOUR_MAX, SUMMON_ORB_COSTS[rar] - 1),
        }
        for rar in ("C", "R", "VR", "E", "L", "M", "H")
    ]

    # 5. Collections (Species + Shiny)
    collections_out = []
    for c in COLLECTION_SETS:
        if c.required_shiny_count > 0:
            req_txt = f"Sở hữu {c.required_shiny_count} loài Rồng Shiny khác nhau"
            kind = "SHINY"
        else:
            req_txt = ", ".join(
                f"#{sid} {catalog.dragons[sid].name_vi}" if sid in catalog.dragons else f"#{sid}"
                for sid in c.required_species
            )
            kind = "SPECIES"
        collections_out.append(
            {
                "emoji": c.emoji,
                "name_vi": c.name_vi,
                "kind": kind,
                "req_txt": req_txt,
                "rewards": format_collection_rewards(c),
            }
        )

    # 6. Alliance Roles & Chest Tiers
    roles_out = [ROLE_SPECS[k] for k in ("leader", "co_leader", "elder", "member")]
    chest_rows = []
    for t in CHEST_TIERS:
        j_txt = ", ".join(f"+{a} 🃏({r})" for r, a in t.joker_orbs) or "—"
        p_txt = ", ".join(f"+{a} {PERK_SPECS[p].emoji} {PERK_SPECS[p].name_vi}" for p, a in t.perks) or "—"
        chest_rows.append(
            {
                "tier": t.tier,
                "points": t.points_needed,
                "gold": t.gold,
                "food": t.food,
                "jokers": j_txt,
                "perks": p_txt,
            }
        )

    # 7. PvE Dungeons & Expeditions
    dungeons_out = [
        {
            "emoji": DUNGEON_WINGS[wid].emoji,
            "name_vi": DUNGEON_WINGS[wid].name_vi,
            "desc": DUNGEON_WINGS[wid].description_vi,
            "stages_count": len(DUNGEON_WINGS[wid].stages),
            "boss_title": DUNGEON_WINGS[wid].stages[-1].title_vi,
            "boss_gold": DUNGEON_WINGS[wid].stages[-1].gold_reward,
            "boss_food": DUNGEON_WINGS[wid].stages[-1].food_reward,
        }
        for wid in WING_ORDER
    ]
    expeditions_out = [
        {
            "emoji": EXPEDITION_ZONES[zid].emoji,
            "name_vi": EXPEDITION_ZONES[zid].name_vi,
            "desc": EXPEDITION_ZONES[zid].description_vi,
            "bonus_elements": [catalog.elements[e] for e in EXPEDITION_ZONES[zid].favored_elements if e in catalog.elements],
        }
        for zid in ZONE_ORDER
    ]

    # 8. VIP Tiers & Gem Shop
    vip_rows = [
        {
            "level": v.level,
            "name_vi": v.title_vi,
            "emoji": v.emoji,
            "min_gems": v.min_donated_gems,
            "time_pct": int(round(v.time_reduction * 100)),
            "res_pct": int(round(v.resource_bonus * 100)),
            "perk_summary": v.perk_summary_vi,
        }
        for v in VIP_TIERS
        if v.level > 0
    ]
    shop_rows = [
        {"code": k, "name_vi": v["name_vi"], "cost_gems": v["cost_gems"], "desc": v["desc"]}
        for k, v in SHOP_ITEMS.items()
    ]

    total_commands = sum(len(g["commands"]) for g in COMMAND_GROUPS)
    active_phase_count = sum(1 for d in catalog.dragons.values() if d.phase <= settings.active_phase)

    return {
        "stats": {
            "active_dragons": active_phase_count,
            "total_dragons": len(catalog.dragons),
            "elements_count": len(elements_out),
            "commands_count": total_commands,
            "collections_count": len(collections_out),
            "active_phase": settings.active_phase,
        },
        "command_groups": COMMAND_GROUPS,
        "elements": elements_out,
        "pure_primal_dragons": pure_primal_dragons,
        "ranks": ranks_out,
        "perks": perks_out,
        "perk_upgrade_cost": PERK_UPGRADE_COST,
        "empower_rows": empower_rows,
        "summon_rows": summon_rows,
        "collections": collections_out,
        "alliances": ALLIANCE_DEFS,
        "alliance_roles": roles_out,
        "alliance_themes": CHEST_THEMES,
        "alliance_chests": chest_rows,
        "alliance_min_pts": MIN_PERSONAL_POINTS_FOR_CHEST,
        "alliance_victory_gold": VICTORY_BONUS_GOLD,
        "alliance_victory_food": VICTORY_BONUS_FOOD,
        "alliance_victory_jokers": ", ".join(f"+{a} 🃏({r})" for r, a in VICTORY_BONUS_JOKER) or "—",
        "alliance_victory_perks": ", ".join(f"+{a} {PERK_SPECS[p].emoji} {PERK_SPECS[p].name_vi}" for p, a in VICTORY_BONUS_PERKS) or "—",
        "alliance_mvp_gold": MVP_BONUS_GOLD,
        "alliance_mvp_food": MVP_BONUS_FOOD,
        "alliance_mvp_jokers": ", ".join(f"+{a} 🃏({r})" for r, a in MVP_BONUS_JOKER) or "—",
        "alliance_mvp_perks": ", ".join(f"+{a} {PERK_SPECS[p].emoji} {PERK_SPECS[p].name_vi}" for p, a in MVP_BONUS_PERKS) or "—",
        "alliance_max_level": len(ALLIANCE_LEVEL_XP),
        "dungeons": dungeons_out,
        "expeditions": expeditions_out,
        "boss_clear": {
            "gold": CLEAR_REWARD_GOLD,
            "food": CLEAR_REWARD_FOOD,
            "orbs": CLEAR_REWARD_ORBS,
            "ranks": RANK_BONUSES,
        },
        "vip_rows": vip_rows,
        "shop_rows": shop_rows,
    }
