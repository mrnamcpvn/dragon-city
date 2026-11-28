"""Render real M1 visual evidence (Breeding/Hatchery & Evolution Splash) into .orca/evidence/m1/."""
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
    out_dir = ROOT / ".orca" / "evidence" / "m1"
    out_dir.mkdir(parents=True, exist_ok=True)
    catalog = load_catalog(ROOT / "data", active_phase=1)
    pool = RenderPool(max_pages=2)
    await pool.start()
    try:
        renderer = CardRenderer(pool, catalog, ROOT / "assets", ROOT / "cache" / "renders")
        # Warm up
        await renderer.render_dragon_card("001", level=1, use_cache=False)

        t0 = time.perf_counter()
        breed_png = await renderer.render_breeding_hatchery(
            username="AnhNam",
            state={
                "max_breed_slots": 1,
                "max_hatch_slots": 2,
                "pity_breed": 7,
                "breeding_slots": [
                    {
                        "slot_id": 1,
                        "slot_index": 1,
                        "parent1_species_id": "001",
                        "parent1_level": 30,
                        "parent2_species_id": "056",
                        "parent2_level": 40,
                        "egg_element": "TI",
                        "remaining_sec": 50400,
                        "total_sec": 50400,
                        "progress_pct": 15,
                        "ready": False,
                        "speedup_gems": 28,
                    }
                ],
                "hatchery_slots": [
                    {
                        "slot_id": 1,
                        "slot_index": 1,
                        "egg_element": "FL",
                        "source": "BREED",
                        "remaining_sec": 0,
                        "total_sec": 1800,
                        "progress_pct": 100,
                        "ready": True,
                        "speedup_gems": 0,
                    },
                    {
                        "slot_id": 2,
                        "slot_index": 2,
                        "egg_element": "DA",
                        "source": "WILD",
                        "remaining_sec": 7140,
                        "total_sec": 14400,
                        "progress_pct": 50,
                        "ready": False,
                        "speedup_gems": 5,
                    },
                ],
            },
        )
        (out_dir / "breeding_hatchery_sample.png").write_bytes(breed_png)
        print(f"Rendered breeding_hatchery_sample.png: {len(breed_png):,} bytes in {(time.perf_counter()-t0)*1000:.1f}ms")

        t1 = time.perf_counter()
        evo_png = await renderer.render_evolution_splash(
            username="AnhNam",
            species_id="056",
            old_level=24,
            new_level=25,
            stars=3,
        )
        (out_dir / "evolution_splash_056.png").write_bytes(evo_png)
        print(f"Rendered evolution_splash_056.png: {len(evo_png):,} bytes in {(time.perf_counter()-t1)*1000:.1f}ms")
    finally:
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
