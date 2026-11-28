"""Render M2 visual evidence PNGs (Wild Chat Spawn & 3v3 Battle Colosseum) into .orca/evidence/m2/."""
from __future__ import annotations

import asyncio
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import create_battle, execute_battle_turn
from bot.engine.catalog import load_catalog
from bot.renderer.card_renderer import CardRenderer
from bot.renderer.pool import RenderPool


async def main() -> None:
    out_dir = ROOT / ".orca" / "evidence" / "m2"
    out_dir.mkdir(parents=True, exist_ok=True)
    catalog = load_catalog(ROOT / "data", active_phase=1)
    pool = RenderPool(max_pages=2)
    await pool.start()
    try:
        renderer = CardRenderer(pool, catalog, ROOT / "assets", ROOT / "cache" / "renders")
        await renderer.render_dragon_card("001", level=1, use_cache=False)

        t0 = time.perf_counter()
        wild_png = await renderer.render_wild_spawn("056", is_shiny=True, party_buff_active=True)
        (out_dir / "wild_spawn_sample.png").write_bytes(wild_png)
        print(f"Rendered wild_spawn_sample.png: {len(wild_png):,} bytes in {(time.perf_counter()-t0)*1000:.1f}ms")

        st = create_battle(
            catalog,
            RULES_BY_ID["open_masters"],
            "AnhNam",
            [
                {"species_id": "056", "level": 40, "stars": 5},
                {"species_id": "001", "level": 30, "stars": 3},
                {"species_id": "054", "level": 35, "stars": 2},
            ],
            "TeamRival",
            [
                {"species_id": "001", "level": 35, "stars": 4},
                {"species_id": "055", "level": 38, "stars": 3},
                {"species_id": "049", "level": 36, "stars": 2},
            ],
        )
        execute_battle_turn(
            catalog,
            st,
            {"type": "skill", "skill_id": "IC3"},  # Ice hits Flame -> Neutral, let's show LI/TI!
            {"type": "skill", "skill_id": "FL4"},
            rng=random.Random(42),
        )
        # Swap to show a dramatic CRIT x2.0 hit!
        st2 = create_battle(
            catalog,
            RULES_BY_ID["open_masters"],
            "AnhNam",
            [
                {"species_id": "056", "level": 40, "stars": 5},
                {"species_id": "001", "level": 30, "stars": 3},
                {"species_id": "054", "level": 35, "stars": 2},
            ],
            "TeamRival",
            [
                {"species_id": "001", "level": 35, "stars": 4},
                {"species_id": "055", "level": 38, "stars": 3},
                {"species_id": "049", "level": 36, "stars": 2},
            ],
        )
        execute_battle_turn(
            catalog,
            st2,
            {"type": "skill", "skill_id": "SIG_056_S4"},
            {"type": "skill", "skill_id": "FL3"},
            rng=random.Random(7),
        )

        t1 = time.perf_counter()
        battle_png = await renderer.render_battle_3v3(st2, RULES_BY_ID["open_masters"].name_vi)
        (out_dir / "battle_3v3_sample.png").write_bytes(battle_png)
        print(f"Rendered battle_3v3_sample.png: {len(battle_png):,} bytes in {(time.perf_counter()-t1)*1000:.1f}ms")
    finally:
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
