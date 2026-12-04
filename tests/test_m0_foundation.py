from __future__ import annotations

import time
from pathlib import Path

import pytest

from bot.db.schema import open_db
from bot.engine.catalog import (
    calc_gold_per_min,
    calc_stats,
    get_evolution_stage,
    load_catalog,
)
from bot.engine.economy import (
    DuplicateTransactionError,
    InsufficientFundsError,
    apply_currency_delta,
    ensure_player,
    get_balances,
)
from bot.renderer.card_renderer import CardRenderer
from bot.renderer.pool import RenderPool

ROOT = Path(__file__).resolve().parent.parent


def test_catalog_phase1_integrity_and_counts():
    catalog = load_catalog(ROOT / "data", active_phase=1)
    assert catalog.validate_integrity() == []
    assert len(catalog.elements) == 12
    assert len(catalog.dragons) == 62

    counts = {}
    for d in catalog.dragons.values():
        counts[d.rarity] = counts.get(d.rarity, 0) + 1
    assert counts == {"C": 8, "R": 16, "VR": 14, "E": 10, "L": 10, "M": 3, "H": 1}

    # Verify every element has exact 2x2 counter symmetry
    for code, el in catalog.elements.items():
        strong_hits = [t for t in catalog.elements if catalog.get_element_multiplier(code, t) == 2.0]
        resist_hits = [t for t in catalog.elements if catalog.get_element_multiplier(code, t) == 0.5]
        assert set(strong_hits) == set(el.strong_against)
        assert resist_hits == [code]


def test_stat_curve_and_anti_saturation_cap():
    catalog = load_catalog(ROOT / "data", active_phase=1)
    epic = catalog.dragons["039"]
    heroic = catalog.dragons["056"]

    assert get_evolution_stage(1) == "baby"
    assert get_evolution_stage(9) == "baby"
    assert get_evolution_stage(10) == "warrior"
    assert get_evolution_stage(24) == "warrior"
    assert get_evolution_stage(25) == "lord"
    assert get_evolution_stage(40) == "lord"

    # Level > 50 clamps strictly at 50 (Limit Break hard cap!)
    assert calc_stats(heroic, 50, 5) == calc_stats(heroic, 999, 99)

    epic_5s = calc_stats(epic, 40, 5)
    heroic_5s = calc_stats(heroic, 40, 5)
    # Anti-saturation: Heroic 5* should be ~33% stronger than Epic 5*, never 5x-10x
    assert 1.20 <= heroic_5s["hp"] / epic_5s["hp"] <= 1.45
    assert 1.20 <= heroic_5s["atk"] / epic_5s["atk"] <= 1.45
    assert calc_gold_per_min(heroic, 40, 5) > calc_gold_per_min(epic, 40, 0)


def test_all_56_phase1_assets_exist():
    catalog = load_catalog(ROOT / "data", active_phase=1)
    for d in catalog.dragons.values():
        ddir = ROOT / "assets" / "dragons" / f"{d.id}_{d.slug}"
        for fname in ("baby.webp", "warrior.webp", "lord.webp", "silhouette.webp"):
            fp = ddir / fname
            assert fp.exists() and fp.stat().st_size > 100, f"Missing sprite: {fp}"
    for code in catalog.elements:
        assert (ROOT / "assets" / "eggs" / f"{code.lower()}.webp").exists()
        assert (ROOT / "assets" / "habitats" / f"{code.lower()}.webp").exists()


@pytest.mark.asyncio
async def test_sqlite_schema_and_atomic_currency_ledger(tmp_path: Path):
    db = await open_db(tmp_path / "test.db")
    try:
        p = await ensure_player(db, user_id=1001, username="AnhNam", now=1700000000)
        assert p["gold"] == 1500
        assert p["food"] == 500
        assert p["gems"] == 30

        # Idempotent player bootstrap should not duplicate starter dragons
        await ensure_player(db, user_id=1001, username="AnhNam", now=1700000005)
        cur = await db.execute("SELECT COUNT(*) FROM player_dragons WHERE user_id = 1001")
        assert (await cur.fetchone())[0] == 2

        # Exact State Delta Assertion
        new_gold = await apply_currency_delta(db, 1001, "gold", -500, "buy_habitat", ref_id="hab:1")
        assert new_gold == 1000
        bal = await get_balances(db, 1001)
        assert bal["gold"] == 1000

        # Idempotency prevents double deduction
        with pytest.raises(DuplicateTransactionError):
            await apply_currency_delta(db, 1001, "gold", -500, "buy_habitat", ref_id="hab:1")
        assert (await get_balances(db, 1001))["gold"] == 1000

        # Negative balance strictly rejected
        with pytest.raises(InsufficientFundsError):
            await apply_currency_delta(db, 1001, "gems", -999, "invalid_spend", ref_id="gem:bad")
        assert (await get_balances(db, 1001))["gems"] == 30
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_playwright_render_and_cache_benchmark(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    pool = RenderPool(max_pages=1)
    await pool.start()
    try:
        renderer = CardRenderer(
            pool=pool,
            catalog=catalog,
            assets_dir=ROOT / "assets",
            cache_dir=tmp_path / "cache",
        )
        # Warm up Chromium page once, then measure cold render + cache hit
        _ = await renderer.render_dragon_card("001", level=1, stars=0, use_cache=False)

        t0 = time.perf_counter()
        card_png = await renderer.render_dragon_card("056", level=40, stars=5, is_shiny=True)
        cold_ms = (time.perf_counter() - t0) * 1000

        t1 = time.perf_counter()
        cached_png = await renderer.render_dragon_card("056", level=40, stars=5, is_shiny=True)
        hit_ms = (time.perf_counter() - t1) * 1000

        assert card_png[:8] == b"\x89PNG\r\n\x1a\n"
        assert cached_png == card_png
        assert len(card_png) > 20_000
        assert hit_ms < 25.0, f"Cache hit too slow: {hit_ms:.1f}ms"

        island_png = await renderer.render_island_view(
            username="AnhNam",
            island_slot=1,
            max_islands=5,
            gold=12450,
            food=8320,
            gems=250,
            arena_elo=1185,
            habitats=[
                {
                    "grid_slot": 1,
                    "element": "FL",
                    "level": 2,
                    "stored_gold": 5900,
                    "capacity_gold": 6000,
                    "dragons": [
                        {"species_id": "001", "level": 28, "stars": 3},
                        {"species_id": "054", "level": 35, "stars": 2},
                    ],
                },
                {
                    "grid_slot": 2,
                    "element": "TI",
                    "level": 3,
                    "stored_gold": 48200,
                    "capacity_gold": 75000,
                    "dragons": [
                        {"species_id": "056", "level": 40, "stars": 5, "is_shiny": True},
                    ],
                },
            ],
        )
        assert island_png[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(island_png) > 30_000
        print(f"[BENCHMARK] Dragon card cold={cold_ms:.1f}ms, cache_hit={hit_ms:.2f}ms")
    finally:
        await pool.close()
