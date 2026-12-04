from __future__ import annotations

import random
import uuid
from pathlib import Path

import pytest

from bot.db.schema import open_db
from bot.engine.breeding_engine import start_breeding
from bot.engine.catalog import load_catalog
from bot.engine.dragon_engine import list_player_dragons
from bot.engine.economy import InsufficientFundsError, ensure_player, get_balances
from bot.engine.empower_engine import recall_dragon
from bot.engine.expedition_engine import (
    EXPEDITION_ZONES,
    MAX_ACTIVE_EXPEDITIONS,
    claim_expedition,
    get_expedition_hub,
    pick_best_expedition_dragons,
    start_expedition,
)
from bot.engine.lookup_engine import find_dragon_species, get_dragon_lookup_info
from bot.engine.market_engine import (
    MARKET_GOLD_TAX_RATE,
    buy_market_listing,
    cancel_market_listing,
    list_dragon_for_sale,
    list_food_for_sale,
    list_open_market_listings,
)
from bot.engine.team_engine import set_team_slot
from bot.views.expedition_views import build_expedition_embed, build_lookup_embed
from bot.views.market_views import build_market_embed

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"


async def grant_dragon(
    db,
    user_id: int,
    species_id: str,
    level: int = 1,
    stars: int = 0,
    is_shiny: bool = False,
    now: int = 1_796_050_000,
) -> str:
    uid = uuid.uuid4().hex[:16]
    await db.execute(
        """
        INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, NULL, 'IDLE', ?)
        """,
        (uid, user_id, species_id, level, stars, int(is_shiny), now),
    )
    return uid


@pytest.mark.asyncio
async def test_market_dragon_and_food_trading_with_gold_and_gems(tmp_path: Path):
    catalog = load_catalog(DATA_DIR, active_phase=1)
    db = await open_db(tmp_path / "market.db")
    t0 = 1_796_050_000
    try:
        await ensure_player(db, 9001, "SellerA", now=t0)
        await ensure_player(db, 9002, "BuyerB", now=t0)
        await db.execute("UPDATE players SET gold = 80000, food = 20000, gems = 100 WHERE user_id = 9001")
        await db.execute("UPDATE players SET gold = 80000, food = 1000, gems = 100 WHERE user_id = 9002")

        # Grant 2 extra dragons to SellerA (in addition to starter) so they can trade freely
        d_rare = await grant_dragon(db, 9001, "049", level=25, stars=2, is_shiny=True, now=t0)
        d_extra = await grant_dragon(db, 9001, "009", level=12, stars=1, is_shiny=False, now=t0)
        # Put d_rare into SellerA's Arena Team slot 1 to verify team cleanup on sale!
        await set_team_slot(db, catalog, 9001, 1, d_rare, now=t0)

        # 1. List d_rare for 20,000 Gold (deducts 10,000 Gold non-refundable listing fee!)
        s_gold_pre_list = (await get_balances(db, 9001))["gold"]
        listed = await list_dragon_for_sale(db, catalog, 9001, d_rare, "coin", 20_000, now=t0)
        assert listed["price_currency"] == "gold"
        assert listed["price_amount"] == 20_000
        assert listed["listing_fee_gold"] == 10_000
        assert (await get_balances(db, 9001))["gold"] == s_gold_pre_list - 10_000

        # Listed dragon is locked from recall, breeding, and duplicate listing
        with pytest.raises(ValueError, match="đăng bán"):
            await recall_dragon(db, catalog, 9001, d_rare)
        with pytest.raises(ValueError, match="đăng bán"):
            await start_breeding(db, catalog, 9001, d_rare, d_extra, now=t0)
        with pytest.raises(ValueError, match="đã được đăng bán"):
            await list_dragon_for_sale(db, catalog, 9001, d_rare, "gold", 15_000, now=t0)

        # Market embed renders cleanly
        d_open = await list_open_market_listings(db, catalog, "DRAGON")
        assert len(d_open) == 1
        emb_d = build_market_embed(catalog, "dragons", d_open, [], [])
        assert "Phượng Hoàng" in emb_d.description or "#049" in emb_d.description

        # BuyerB buys d_rare with Gold -> 5% gold tax applied, ownership transferred, arena team cleaned
        s_gold_0 = (await get_balances(db, 9001))["gold"]
        b_gold_0 = (await get_balances(db, 9002))["gold"]
        bought = await buy_market_listing(db, catalog, listed["listing_id"], 9002, now=t0 + 10)
        expected_tax = int(20_000 * MARKET_GOLD_TAX_RATE)
        assert bought["tax_amount"] == expected_tax
        assert bought["seller_net"] == 20_000 - expected_tax
        assert (await get_balances(db, 9002))["gold"] == b_gold_0 - 20_000
        assert (await get_balances(db, 9001))["gold"] == s_gold_0 + (20_000 - expected_tax)

        buyer_dragons = await list_player_dragons(db, catalog, 9002)
        transferred = next(x for x in buyer_dragons if x["dragon_uid"] == d_rare)
        assert transferred["level"] == 25
        assert transferred["stars"] == 2
        assert transferred["is_shiny"] is True
        assert transferred["habitat_id"] is None  # Arrives cleanly in Kho Rồng

        t_cur = await db.execute("SELECT COUNT(*) FROM player_arena_teams WHERE dragon_uid = ?", (d_rare,))
        assert int((await t_cur.fetchone())[0]) == 0

        # 2. List d_extra for 15 Gems -> 10% Gem tax (ceil(1.5) = 2 Gems -> seller nets 13 Gems!)
        listed_gem = await list_dragon_for_sale(db, catalog, 9001, d_extra, "gem", 15, now=t0 + 20)
        s_gem_0 = (await get_balances(db, 9001))["gems"]
        b_gem_0 = (await get_balances(db, 9002))["gems"]
        bought_gem = await buy_market_listing(db, catalog, listed_gem["listing_id"], 9002, now=t0 + 25)
        assert bought_gem["tax_amount"] == 2
        assert bought_gem["seller_net"] == 13
        assert (await get_balances(db, 9001))["gems"] == s_gem_0 + 13
        assert (await get_balances(db, 9002))["gems"] == b_gem_0 - 15

        # SellerA started with 2 starter dragons (#001, #004); sell 1 more -> down to 1 -> cannot list last dragon!
        rem_dragons = await list_player_dragons(db, catalog, 9001)
        assert len(rem_dragons) == 2
        listed_last_extra = await list_dragon_for_sale(db, catalog, 9001, rem_dragons[1]["dragon_uid"], "gold", 500, now=t0 + 28)
        await buy_market_listing(db, catalog, listed_last_extra["listing_id"], 9002, now=t0 + 29)
        rem_final = await list_player_dragons(db, catalog, 9001)
        assert len(rem_final) == 1
        with pytest.raises(ValueError, match="cuối cùng"):
            await list_dragon_for_sale(db, catalog, 9001, rem_final[0]["dragon_uid"], "gold", 5000, now=t0 + 30)

        # 3. Food listing: escrow + cancel refund + purchase with Gems
        s_food_0 = (await get_balances(db, 9001))["food"]
        f_list1 = await list_food_for_sale(db, 9001, 5_000, "gold", 10_000, now=t0 + 40)
        assert (await get_balances(db, 9001))["food"] == s_food_0 - 5_000
        # Cancel refunds 100% escrowed Food!
        canc = await cancel_market_listing(db, f_list1["listing_id"], 9001, now=t0 + 45)
        assert canc["refunded_food"] == 5_000
        assert (await get_balances(db, 9001))["food"] == s_food_0

        # List 4,000 Food for 10 Gems -> BuyerB purchases cleanly
        f_list2 = await list_food_for_sale(db, 9001, 4_000, "gems", 10, now=t0 + 50)
        b_food_0 = (await get_balances(db, 9002))["food"]
        s_gem_1 = (await get_balances(db, 9001))["gems"]
        b_gem_1 = (await get_balances(db, 9002))["gems"]
        fbuy = await buy_market_listing(db, catalog, f_list2["listing_id"], 9002, now=t0 + 55)
        assert fbuy["food_amount"] == 4_000
        assert fbuy["tax_amount"] == 1
        assert fbuy["seller_net"] == 9
        assert (await get_balances(db, 9002))["food"] == b_food_0 + 4_000
        assert (await get_balances(db, 9001))["gems"] == s_gem_1 + 9
        assert (await get_balances(db, 9002))["gems"] == b_gem_1 - 10

        # Insufficient funds guard
        f_list3 = await list_food_for_sale(db, 9001, 1_000, "gems", 500, now=t0 + 60)
        with pytest.raises(InsufficientFundsError):
            await buy_market_listing(db, catalog, f_list3["listing_id"], 9002, now=t0 + 65)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_expedition_lifecycle_locks_and_zero_gems(tmp_path: Path):
    catalog = load_catalog(DATA_DIR, active_phase=1)
    for z in EXPEDITION_ZONES.values():
        for sid in z.orb_pool:
            assert sid in catalog.dragons, f"Expedition orb {sid} missing from phase 1"

    db = await open_db(tmp_path / "exp.db")
    t0 = 1_796_060_000
    try:
        await ensure_player(db, 9101, "Explorer", now=t0)
        # Grant 4 dragons in Kho Rồng (habitat_id=None) matching ember_ruins / astral_rift
        u1 = await grant_dragon(db, 9101, "001", level=15, now=t0)
        u2 = await grant_dragon(db, 9101, "004", level=18, now=t0)
        u3 = await grant_dragon(db, 9101, "008", level=20, now=t0)
        u4 = await grant_dragon(db, 9101, "049", level=30, now=t0)

        picks = await pick_best_expedition_dragons(db, catalog, 9101, "ember_ruins", limit=3)
        assert len(picks) == 3
        # Storage dragons (habitat_id is None) are prioritized over island starter!
        assert all(p["habitat_id"] is None for p in picks)

        m1 = await start_expedition(db, catalog, 9101, "ember_ruins", 12, [u1, u2, u3], now=t0)
        assert m1["bonus_pct"] > 0

        # Dragons on expedition cannot be bred, recalled, or listed on market!
        with pytest.raises(ValueError, match="Thám Hiểm"):
            await recall_dragon(db, catalog, 9101, u1)
        with pytest.raises(ValueError, match="Thám Hiểm"):
            await list_dragon_for_sale(db, catalog, 9101, u1, "gold", 1000, now=t0 + 5)
        with pytest.raises(ValueError, match="Thám Hiểm"):
            await start_breeding(db, catalog, 9101, u1, u4, now=t0 + 5)

        # Launch second mission up to MAX_ACTIVE_EXPEDITIONS = 2
        m2 = await start_expedition(db, catalog, 9101, "astral_rift", 4, [u4], now=t0 + 10)
        assert m2["mission_id"] != m1["mission_id"]
        # 3rd mission rejected
        u5 = await grant_dragon(db, 9101, "002", level=5, now=t0 + 10)
        with pytest.raises(ValueError, match=f"{MAX_ACTIVE_EXPEDITIONS}/{MAX_ACTIVE_EXPEDITIONS}"):
            await start_expedition(db, catalog, 9101, "coral_abyss", 4, [u5], now=t0 + 15)

        # Claiming too early fails
        with pytest.raises(ValueError, match="chưa có chuyến"):
            await claim_expedition(db, catalog, 9101, now=t0 + 3600)

        # Hub embed renders cleanly
        hub_mid = await get_expedition_hub(db, catalog, 9101, now=t0 + 3600)
        emb = build_expedition_embed(catalog, "Explorer", hub_mid, "ember_ruins", 12)
        assert "Tàn Tích Hỏa Ngục" in emb.fields[0].value

        # Advance 12h+ -> both missions ready; 12h mission GUARANTEES Orbs and grants ZERO Gems!
        bal0 = await get_balances(db, 9101)
        claimed = await claim_expedition(db, catalog, 9101, now=t0 + 12 * 3600 + 60, rng=random.Random(99))
        assert len(claimed) == 2
        c12 = next(c for c in claimed if c["duration_h"] == 12)
        assert c12["gold_gained"] > 0 and c12["food_gained"] > 0
        assert 8 <= c12["orb_amount"] <= 15 and c12["orb_species_id"] is not None
        assert all(c["golden_nets_gained"] == 0 and c["breed_stones_gained"] == 0 for c in claimed)

        bal1 = await get_balances(db, 9101)
        assert bal1["gems"] == bal0["gems"]  # Strict zero-Gem rule!
        assert bal1["gold"] == bal0["gold"] + sum(c["gold_gained"] for c in claimed)
        assert bal1["food"] == bal0["food"] + sum(c["food_gained"] for c in claimed)
    finally:
        await db.close()


def test_dragon_lookup_and_breeding_guide():
    catalog = load_catalog(DATA_DIR, active_phase=1)

    # Lookup by ID, unpadded ID, Vietnamese name, English name
    sp49 = find_dragon_species(catalog, "049")
    assert sp49 is not None and sp49.id == "049"
    assert find_dragon_species(catalog, "#49").id == "049"
    assert find_dragon_species(catalog, sp49.name_vi).id == "049"
    assert find_dragon_species(catalog, sp49.name_en.lower()).id == "049"

    # Lookup info for Legendary #049 (breedable + Dungeon/Boss/Expedition drop sources!)
    info49 = get_dragon_lookup_info(catalog, "049")
    assert len(info49["strong_against"]) == 2
    assert len(info49["weak_against"]) == 2
    assert info49["free_breed_pairs"]  # suggests parent pairs
    assert any("Boss" in s or "Phó Bản" in s or "Thám Hiểm" in s for s in info49["drop_sources"])
    emb49 = build_lookup_embed(catalog, "049", preview_level=40, preview_shiny=True)
    assert "SHINY" in emb49.description

    # Lookup info for Heroic #056 (non-breedable!)
    info56 = get_dragon_lookup_info(catalog, "056")
    assert info56["free_breed_pairs"] == []
    emb56 = build_lookup_embed(catalog, "056", preview_level=1, preview_shiny=False)
    assert "Không thể lai trực tiếp" in emb56.fields[1].value or "Không thể lai trực tiếp" in emb56.fields[0].value


def test_web_counter_guide_matrix_and_boss_counters():
    from web.counter_guide import build_counter_guide_context

    catalog = load_catalog(DATA_DIR, active_phase=1)
    fake_boss = {
        "day_key": "2026-11-30",
        "species_id": "052",
        "boss_name": "Thiên Lôi Chiến Thần (Boss Thế Giới)",
        "max_hp": 220_000,
        "current_hp": 102_694,
        "status": "ACTIVE",
    }
    ctx = build_counter_guide_context(catalog, today_boss=fake_boss)
    assert len(ctx["elements_list"]) == 12
    assert len(ctx["matrix_rows"]) == 12
    assert len(ctx["boss_guides"]) == 8
    tb = ctx["today_boss_guide"]
    assert tb is not None
    assert tb["primary_element"]["code"] == "EL"
    counter_codes = {c["code"] for c in tb["counter_elements"]}
    assert counter_codes == set(catalog.elements["EL"].weak_against)
    assert tb["avoid_element"]["code"] == "EL"
    assert len(tb["recommended_dragons"]) >= 3

