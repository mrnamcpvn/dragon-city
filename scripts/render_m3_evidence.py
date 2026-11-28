"""Render M3 visual evidence PNG (13-Player Heroic Race Track) into .orca/evidence/m3/."""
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
    out_dir = ROOT / ".orca" / "evidence" / "m3"
    out_dir.mkdir(parents=True, exist_ok=True)
    catalog = load_catalog(ROOT / "data", active_phase=1)
    pool = RenderPool(max_pages=1)
    await pool.start()
    try:
        renderer = CardRenderer(pool, catalog, ROOT / "assets", ROOT / "cache" / "renders")
        await renderer.render_dragon_card("001", level=1, use_cache=False)

        names = [
            "AnhNam", "MinhPro", "LinhKute", "DucDev", "HuyBoss", "TrangQA", "TuanBA",
            "PhongOps", "VyUI", "KhoaBE", "NganPM", "BaoTest", "SonLead",
        ]
        tasks = ["Thu Vàng Chuồng", "Thắng Đấu Trường 3v3", "Lai Tạo / Ấp Nở Rồng", "Bắt Rồng Lạc", "Cho Rồng Ăn"]
        lb = [
            {
                "rank": i + 1,
                "user_id": 9000 + i,
                "username": names[i],
                "lap": 5 if i == 0 else max(1, 5 - (i + 1) // 3),
                "node": 4 if i == 0 else max(1, 4 - (i % 4)),
                "nodes_cleared": 20 if i == 0 else max(1, 18 - i),
                "progress_count": 4 if i == 0 else (i % 3) + 1,
                "target_count": 4,
                "task_label": tasks[i % len(tasks)],
                "finished_at": 1700005000 if i == 0 else None,
            }
            for i in range(13)
        ]

        t0 = time.perf_counter()
        png = await renderer.render_heroic_race(1, "056", 1 * 86400 + 14 * 3600, lb)
        (out_dir / "heroic_race_13p_sample.png").write_bytes(png)
        print(f"Rendered heroic_race_13p_sample.png: {len(png):,} bytes in {(time.perf_counter()-t0)*1000:.1f}ms")
    finally:
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
