"""Render sample PNG screens into .orca/evidence/m0/ to visually verify the Playwright pipeline."""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bot.engine.catalog import load_catalog
from bot.renderer.card_renderer import CardRenderer
from bot.renderer.pool import RenderPool


async def main() -> None:
    out_dir = ROOT / ".orca" / "evidence" / "m0"
    out_dir.mkdir(parents=True, exist_ok=True)
    catalog = load_catalog(ROOT / "data", active_phase=1)
    pool = RenderPool(max_pages=2)
    await pool.start()
    try:
        renderer = CardRenderer(
            pool=pool,
            catalog=catalog,
            assets_dir=ROOT / "assets",
            cache_dir=ROOT / "cache" / "renders",
        )
        # Warm up browser
        await renderer.render_dragon_card("001", level=4, stars=0, use_cache=False)

        samples = [
            ("card_001_flame_lord.png", ("001", 30, 3, False)),
            ("card_056_chronos_heroic.png", ("056", 40, 5, False)),
            ("card_056_chronos_shiny.png", ("056", 40, 5, True)),
        ]
        for fname, (sid, lv, stars, shiny) in samples:
            t0 = time.perf_counter()
            data = await renderer.render_dragon_card(sid, level=lv, stars=stars, is_shiny=shiny, use_cache=False)
            ms = (time.perf_counter() - t0) * 1000
            (out_dir / fname).write_bytes(data)
            print(f"Rendered {fname}: {len(data):,} bytes in {ms:.1f}ms")

        t0 = time.perf_counter()
        island_png = await renderer.render_island_view(
            username="AnhNam",
            island_slot=1,
            max_islands=5,
            gold=24850,
            food=14200,
            gems=320,
            arena_elo=1240,
            habitats=[
                {
                    "grid_slot": 1,
                    "element": "FL",
                    "level": 2,
                    "stored_gold": 5950,
                    "capacity_gold": 6000,
                    "dragons": [
                        {"species_id": "001", "level": 30, "stars": 3},
                        {"species_id": "001", "level": 5, "stars": 0},
                    ],
                },
                {
                    "grid_slot": 2,
                    "element": "TI",
                    "level": 3,
                    "stored_gold": 54000,
                    "capacity_gold": 75000,
                    "dragons": [
                        {"species_id": "056", "level": 40, "stars": 5},
                    ],
                },
                {
                    "grid_slot": 3,
                    "element": "DA",
                    "level": 2,
                    "stored_gold": 18200,
                    "capacity_gold": 35000,
                    "dragons": [
                        {"species_id": "055", "level": 26, "stars": 1},
                    ],
                },
            ],
        )
        ms = (time.perf_counter() - t0) * 1000
        (out_dir / "island_view_sample.png").write_bytes(island_png)
        print(f"Rendered island_view_sample.png: {len(island_png):,} bytes in {ms:.1f}ms")
    finally:
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
