"""Show exact progress of real AI 1x3 sheets vs placeholders for any phase."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bot.engine.catalog import load_catalog


def main(phase: int = 1) -> None:
    catalog = load_catalog(ROOT / "data", active_phase=phase)
    raw_dir = ROOT / "assets" / "raw_sheets"
    done, missing = [], []
    for did in sorted(catalog.dragons.keys()):
        d = catalog.dragons[did]
        has_raw = any((raw_dir / f"{d.id}_{d.slug}{ext}").exists() for ext in (".png", ".jpg", ".jpeg", ".webp"))
        (done if has_raw else missing).append(f"#{d.id} {d.name_vi} ({d.rarity})")
    print(f"Phase {phase} AI Art Progress: {len(done)}/{len(catalog.dragons)} completed")
    print("Completed:", ", ".join(done))
    print(f"Remaining ({len(missing)}):", ", ".join(missing))


if __name__ == "__main__":
    p = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    main(p)
