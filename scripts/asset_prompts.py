"""Export Semi-3D Stylized Fantasy 1x3 Evolution Sheet prompts for all active-phase dragons."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bot.engine.catalog import load_catalog

STYLE_BIBLE = (
    "Semi-3D stylized fantasy creature game illustration, vibrant hand-painted textures with crisp cel-shaded rim lighting, "
    "heroic collectible card game aesthetic like Hearthstone and modern Dragon City, full body visible, 3/4 view facing right, "
    "clean silhouettes, isolated on flat pure solid white #FFFFFF background, no text, no letters, no labels, no frames, no ground shadow."
)

EVOLUTION_LAYOUT = (
    "A wide horizontal 3-stage dragon evolution reference sheet arranged cleanly in 3 equal side-by-side vertical columns "
    "with generous white space between them on a flat pure white #FFFFFF background: "
    "[Left column] adorable small baby hatchling dragon with big expressive eyes and tiny stubby wings; "
    "[Center column] agile adolescent warrior dragon with sharper horns, bigger wings, and glowing elemental accents; "
    "[Right column] majestic armored adult lord dragon with grand wingspan, ornate elemental crest, and radiant aura. "
    "Strict character consistency: identical color palette, horn motif, and elemental markings across all 3 stages."
)


def build_dragon_prompt(visual_prompt: str, elements_names: list[str], rarity: str) -> str:
    el_str = ", ".join(elements_names)
    return (
        f"{EVOLUTION_LAYOUT} "
        f"Subject: {visual_prompt}. Elemental theme: {el_str}. Rarity tier: {rarity}. "
        f"Style: {STYLE_BIBLE}"
    )


def export_prompts(active_phase: int = 1) -> Path:
    catalog = load_catalog(ROOT / "data", active_phase=active_phase)
    out_dir = ROOT / "assets" / "manifests"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"phase{active_phase}_prompts.json"

    dragon_items = []
    for did in sorted(catalog.dragons.keys()):
        d = catalog.dragons[did]
        el_names = [catalog.elements[e].name_en for e in d.elements]
        dragon_items.append(
            {
                "id": d.id,
                "slug": d.slug,
                "name_vi": d.name_vi,
                "name_en": d.name_en,
                "rarity": d.rarity,
                "elements": d.elements,
                "raw_sheet_path": f"assets/raw_sheets/{d.id}_{d.slug}.png",
                "output_dir": f"assets/dragons/{d.id}_{d.slug}",
                "aspect_ratio": "16:9",
                "prompt": build_dragon_prompt(d.visual_prompt, el_names, d.rarity),
            }
        )

    egg_items = []
    for code, el in catalog.elements.items():
        egg_items.append(
            {
                "element": code,
                "output_path": f"assets/eggs/{code.lower()}.webp",
                "prompt": (
                    f"Single stylized fantasy dragon egg representing the {el.name_en} element, "
                    f"ornate carved shell in colors {el.color} and {el.accent}, glowing elemental energy fissures, "
                    f"centered full object, {STYLE_BIBLE}"
                ),
            }
        )

    payload = {
        "style_bible": STYLE_BIBLE,
        "active_phase": active_phase,
        "dragon_count": len(dragon_items),
        "dragons": dragon_items,
        "eggs": egg_items,
    }
    out_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_file


if __name__ == "__main__":
    p = export_prompts(active_phase=1)
    print(f"Exported prompts manifest to {p}")
