"""Build an offline HTML QA Gallery to visually inspect all 56+ dragons (Baby | Warrior | Lord | Silhouette)."""
from __future__ import annotations

import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bot.engine.catalog import RARITY_META, load_catalog


def build_gallery(active_phase: int = 1) -> Path:
    catalog = load_catalog(ROOT / "data", active_phase=active_phase)
    rows_html: list[str] = []
    for did in sorted(catalog.dragons.keys()):
        d = catalog.dragons[did]
        rel_dir = f"dragons/{d.id}_{d.slug}"
        raw_exists = any(
            (ROOT / "assets" / "raw_sheets" / f"{d.id}_{d.slug}{ext}").exists()
            for ext in (".png", ".jpg", ".jpeg", ".webp")
        )
        badge = '<span class="tag ai">AI SHEET</span>' if raw_exists else '<span class="tag ph">PLACEHOLDER</span>'
        el_badges = " ".join(catalog.elements[e].emoji for e in d.elements)
        rmeta = RARITY_META[d.rarity]
        rows_html.append(
            f"""
            <div class="card" style="border-color:{rmeta['border']}">
              <div class="hdr">
                <div><strong>#{d.id} {html.escape(d.name_vi)}</strong> <small>({html.escape(d.name_en)})</small></div>
                <div>{el_badges} <span class="rar" style="background:{rmeta['color']}">{d.rarity}</span> {badge}</div>
              </div>
              <div class="grid">
                <figure><img src="{rel_dir}/baby.webp" loading="lazy"><figcaption>Baby (Lv1-9)</figcaption></figure>
                <figure><img src="{rel_dir}/warrior.webp" loading="lazy"><figcaption>Warrior (Lv10-24)</figcaption></figure>
                <figure><img src="{rel_dir}/lord.webp" loading="lazy"><figcaption>Lord (Lv25-40)</figcaption></figure>
                <figure class="sil"><img src="{rel_dir}/silhouette.webp" loading="lazy"><figcaption>Wild Spawn</figcaption></figure>
              </div>
              <div class="prompt">{html.escape(d.visual_prompt)}</div>
            </div>
            """
        )

    doc = f"""<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><title>Dragon Realm — QA Asset Gallery (Phase {active_phase})</title>
<style>
body {{ font-family: 'Segoe UI', sans-serif; background:#0f1322; color:#eef2ff; margin:24px; }}
h1 {{ margin-bottom:4px; }} .sub {{ color:#94a3b8; margin-bottom:20px; }}
.card {{ background:#181e34; border:2px solid #334155; border-radius:14px; padding:14px; margin-bottom:16px; }}
.hdr {{ display:flex; justify-content:space-between; align-items:center; margin-bottom:10px; }}
.rar {{ padding:2px 8px; border-radius:6px; font-weight:700; color:#0b1020; font-size:12px; }}
.tag {{ padding:2px 8px; border-radius:6px; font-size:11px; font-weight:700; }}
.tag.ai {{ background:#22c55e; color:#052e16; }} .tag.ph {{ background:#475569; color:#e2e8f0; }}
.grid {{ display:grid; grid-template-columns:repeat(4, 1fr); gap:12px; }}
figure {{ margin:0; background:radial-gradient(circle at 50% 60%, #2a3354, #111629); border-radius:10px; padding:10px; text-align:center; }}
figure img {{ width:100%; max-width:210px; height:auto; display:block; margin:0 auto; }}
figcaption {{ font-size:12px; color:#cbd5e1; margin-top:6px; }}
.prompt {{ font-size:12px; color:#94a3b8; margin-top:10px; font-style:italic; }}
</style></head><body>
<h1>Dragon Realm — QA Asset Gallery (Phase {active_phase}: {len(catalog.dragons)} loài)</h1>
<p class="sub">Duyệt trực quan 3 giai đoạn tiến hóa + bóng đen săn rồng lạc. Thay ảnh bằng cách đặt sheet 1x3 vào <code>assets/raw_sheets/&lt;id&gt;_&lt;slug&gt;.png</code> và chạy lại <code>python scripts/process_assets.py</code>.</p>
{''.join(rows_html)}
</body></html>
"""
    out = ROOT / "assets" / "qa_gallery.html"
    out.write_text(doc, encoding="utf-8")
    return out


if __name__ == "__main__":
    p = build_gallery(1)
    print(f"QA Gallery generated at {p}")
