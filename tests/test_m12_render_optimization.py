from __future__ import annotations

import io
import time
from pathlib import Path

import pytest
from PIL import Image

from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import create_battle
from bot.engine.catalog import load_catalog
from bot.renderer.card_renderer import CardRenderer
from bot.renderer.pool import RenderPool

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_render_pool_webp_alpha_size_and_speed(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=4)
    pool = RenderPool(max_pages=2, default_format="webp", quality=86, device_scale_factor=1.0)
    await pool.start()
    try:
        renderer = CardRenderer(
            pool=pool,
            catalog=catalog,
            assets_dir=ROOT / "assets",
            cache_dir=tmp_path / "renders",
        )
        assert renderer.image_ext == "webp"
        assert renderer.filename("island") == "island.webp"
        assert renderer.attachment_url("dragon_card") == "attachment://dragon_card.webp"

        # Warm up once
        await renderer.render_dragon_card("001", level=1, use_cache=False)

        # Render dragon card as WebP with transparent rounded corners
        t0 = time.perf_counter()
        card_bytes = await renderer.render_dragon_card("056", level=40, stars=5, is_shiny=True)
        cold_ms = (time.perf_counter() - t0) * 1000

        assert card_bytes[:4] == b"RIFF" and card_bytes[8:12] == b"WEBP"
        assert len(card_bytes) < 250_000, f"WebP dragon card unexpectedly large: {len(card_bytes)} bytes"

        with Image.open(io.BytesIO(card_bytes)) as im:
            assert im.size == (960, 560)
            rgba = im.convert("RGBA")
            # Corner pixel outside 22px border-radius must remain transparent
            assert rgba.getpixel((0, 0))[3] == 0
            # Center pixel must be opaque
            assert rgba.getpixel((480, 280))[3] == 255

        # Heavy 6-habitat x 4-dragon island view must be lightweight and fast
        sample_ids = list(catalog.dragons.keys())[:24]
        els = list(catalog.elements.keys())[:6]
        habitats = [
            {
                "grid_slot": i + 1,
                "element": els[i],
                "level": 3,
                "stored_gold": 12500,
                "capacity_gold": 20000,
                "dragons": [{"species_id": sample_ids[i * 4 + j], "level": 28, "stars": 2} for j in range(4)],
            }
            for i in range(6)
        ]
        t1 = time.perf_counter()
        island_bytes = await renderer.render_island_view(
            username="PerfTester",
            island_slot=1,
            max_islands=5,
            gold=50000,
            food=12000,
            gems=100,
            arena_elo=1450,
            habitats=habitats,
        )
        island_ms = (time.perf_counter() - t1) * 1000

        assert island_bytes[:4] == b"RIFF" and island_bytes[8:12] == b"WEBP"
        assert len(island_bytes) < 250_000, f"WebP island too large: {len(island_bytes)} bytes"
        with Image.open(io.BytesIO(island_bytes)) as im:
            assert im.size == (1200, 720)

        # Second identical island render must hit in-memory LRU cache (<10ms)
        t2 = time.perf_counter()
        island_cached = await renderer.render_island_view(
            username="PerfTester",
            island_slot=1,
            max_islands=5,
            gold=50000,
            food=12000,
            gems=100,
            arena_elo=1450,
            habitats=habitats,
        )
        hit_ms = (time.perf_counter() - t2) * 1000
        assert island_cached == island_bytes
        assert hit_ms < 10.0, f"Island cache hit too slow: {hit_ms:.2f}ms"
        print(f"[WEBP BENCH] card={cold_ms:.1f}ms ({len(card_bytes)//1024}KB) | island={island_ms:.1f}ms ({len(island_bytes)//1024}KB) | hit={hit_ms:.2f}ms")
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_all_seven_renderer_methods_cache_hits(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=4)
    pool = RenderPool(max_pages=1, default_format="webp")
    await pool.start()
    try:
        renderer = CardRenderer(
            pool=pool,
            catalog=catalog,
            assets_dir=ROOT / "assets",
            cache_dir=tmp_path / "renders",
        )
        calls = 0
        orig_render = pool.render_html

        async def counting_render(*args, **kwargs):
            nonlocal calls
            calls += 1
            return await orig_render(*args, **kwargs)

        pool.render_html = counting_render  # type: ignore[method-assign]

        # 1. dragon_card
        a = await renderer.render_dragon_card("001", level=12, stars=1)
        b = await renderer.render_dragon_card("001", level=12, stars=1)
        assert a == b and calls == 1

        # 2. wild_spawn
        a = await renderer.render_wild_spawn("056", is_shiny=False, party_buff_active=True)
        b = await renderer.render_wild_spawn("056", is_shiny=False, party_buff_active=True)
        assert a == b and calls == 2

        # 3. evolution_splash
        a = await renderer.render_evolution_splash("Tester", "001", 9, 10, stars=0, is_shiny=False)
        b = await renderer.render_evolution_splash("Tester", "001", 9, 10, stars=0, is_shiny=False)
        assert a == b and calls == 3

        # 4. breeding_hatchery
        breed_state = {
            "max_breed_slots": 1,
            "max_hatch_slots": 2,
            "pity_breed": 3,
            "breeding_slots": [],
            "hatchery_slots": [],
        }
        a = await renderer.render_breeding_hatchery("Tester", breed_state)
        b = await renderer.render_breeding_hatchery("Tester", breed_state)
        assert a == b and calls == 4

        # 5. heroic_race (shared cache across users viewing same leaderboard)
        lb = [
            {
                "rank": 1,
                "user_id": 1001,
                "username": "AnhNam",
                "lap": 3,
                "node": 2,
                "nodes_cleared": 9,
                "progress_count": 2,
                "target_count": 4,
                "task_label": "Thu Vàng",
                "finished_at": None,
            }
        ]
        a = await renderer.render_heroic_race(1, "056", 3600, lb)
        b = await renderer.render_heroic_race(1, "056", 3595, lb)  # still "01:00:00" bucket / TTL hit
        assert a == b and calls == 5

        # 6. battle_3v3
        st = create_battle(
            catalog,
            RULES_BY_ID["open_masters"],
            "P1",
            [{"dragon_uid": "u1", "species_id": "001", "level": 20, "stars": 0}],
            "P2",
            [{"dragon_uid": "u2", "species_id": "002", "level": 20, "stars": 0}],
        )
        a = await renderer.render_battle_3v3(st, "Open Masters")
        b = await renderer.render_battle_3v3(st, "Open Masters")
        assert a == b and calls == 6

        # 7. island_view
        a = await renderer.render_island_view("Tester", 1, 3, 1000, 500, 10, 1000, [])
        b = await renderer.render_island_view("Tester", 1, 3, 1000, 500, 10, 1000, [])
        assert a == b and calls == 7
    finally:
        await pool.close()


def test_fast_battle_embed_and_feed_milestone_helpers():
    from bot.views.dragon_views import next_feed_milestone_delta
    from bot.views.m2_views import build_fast_battle_embed

    assert next_feed_milestone_delta(1) == (9, 10)
    assert next_feed_milestone_delta(9) == (1, 10)
    assert next_feed_milestone_delta(10) == (15, 25)
    assert next_feed_milestone_delta(20) == (5, 25)
    assert next_feed_milestone_delta(25) == (10, 35)
    assert next_feed_milestone_delta(35) == (5, 40)
    assert next_feed_milestone_delta(40) == (0, 40)

    catalog = load_catalog(ROOT / "data", active_phase=4)
    st = create_battle(
        catalog,
        RULES_BY_ID["open_masters"],
        "AnhNam",
        [{"dragon_uid": "u1", "species_id": "001", "level": 25, "stars": 2}],
        "Đối Thủ",
        [{"dragon_uid": "u2", "species_id": "002", "level": 25, "stars": 1}],
    )
    emb = build_fast_battle_embed(catalog, st, RULES_BY_ID["open_masters"].name_vi)
    assert "AnhNam" in emb.fields[0].name
    assert "Đối Thủ" in emb.fields[1].name
    assert "HP:" in emb.fields[0].value
