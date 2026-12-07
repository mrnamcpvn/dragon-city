from __future__ import annotations

import random
from pathlib import Path

import pytest

from bot.db.schema import open_db
from bot.engine.breeding_engine import (
    MAX_BREEDING_PERK_BONUS,
    _build_breeding_candidates,
    _is_pity_eligible_breed,
    _resolve_breeding_outcome,
    start_breeding,
)
from bot.engine.catalog import DragonSpecies, load_catalog
from bot.engine.economy import apply_currency_delta, ensure_player

ROOT = Path(__file__).resolve().parent.parent


def _rarity_pct(candidates: list[tuple[DragonSpecies, float]], rarity: str) -> float:
    total = sum(w for _, w in candidates)
    if total <= 0:
        return 0.0
    return sum(w for sp, w in candidates if sp.rarity == rarity) / total * 100.0


def test_signature_recipes_legendary_caps_base_and_max_buff():
    catalog = load_catalog(ROOT / "data", active_phase=1)

    for rec in catalog.recipes:
        p1 = catalog.dragons[rec.parents[0]]
        p2 = catalog.dragons[rec.parents[1]]

        base_cands, is_sig = _build_breeding_candidates(catalog, p1, p2, 4, 4, use_breed_stone=False, breeding_perk_bonus=0.0)
        assert is_sig is True
        base_l = _rarity_pct(base_cands, "L")
        assert base_l <= 30.0 + 1e-6, f"Recipe {rec.parents} base L% too high: {base_l:.1f}%"
        assert _rarity_pct(base_cands, "M") == 0.0
        assert _rarity_pct(base_cands, "H") == 0.0

        # Max buff: Lv.30 (+0.30) + Breed Stone (+0.20) + dual Lv.3 Breeding Perk (0.70 -> capped at 0.50)
        buff_cands, _ = _build_breeding_candidates(catalog, p1, p2, 30, 30, use_breed_stone=True, breeding_perk_bonus=0.70)
        buff_l = _rarity_pct(buff_cands, "L")
        assert buff_l <= 50.0, f"Recipe {rec.parents} max-buff L% too high: {buff_l:.1f}%"

        # Pure + Basic Common recipes must be strictly 20% base L and never duplicate #121
        if "121" in rec.parents and (p1.rarity == "C" or p2.rarity == "C"):
            assert base_l == pytest.approx(20.0, abs=0.01)
            assert all(sp.id != "121" for sp, _ in base_cands)


def test_all_free_breeding_pairs_never_exceed_caps_or_clone_mh():
    catalog = load_catalog(ROOT / "data", active_phase=1)
    dragons = list(catalog.dragons.values())
    sig_pairs = {frozenset(r.parents) for r in catalog.recipes}

    for i in range(len(dragons)):
        for j in range(i, len(dragons)):
            p1, p2 = dragons[i], dragons[j]
            if frozenset((p1.id, p2.id)) in sig_pairs:
                continue

            base_cands, is_sig = _build_breeding_candidates(catalog, p1, p2, 4, 4, False, 0.0)
            assert is_sig is False
            assert _rarity_pct(base_cands, "M") == 0.0
            assert _rarity_pct(base_cands, "H") == 0.0
            assert _rarity_pct(base_cands, "L") <= 5.0, f"Free pair {p1.id}+{p2.id} base L% too high"

            buff_cands, _ = _build_breeding_candidates(catalog, p1, p2, 30, 30, True, 0.70)
            assert _rarity_pct(buff_cands, "M") == 0.0
            assert _rarity_pct(buff_cands, "H") == 0.0
            assert _rarity_pct(buff_cands, "L") <= 15.0, (
                f"Free pair {p1.id}+{p2.id} max-buff L% too high: {_rarity_pct(buff_cands, 'L'):.1f}%"
            )

    # Guard empty-candidate fallback: synthetic Mythic+Heroic with exotic elements must NEVER clone M/H!
    fake_m = catalog.dragons["126"].model_copy(update={"id": "998", "elements": ["PU"]})
    fake_h = catalog.dragons["056"].model_copy(update={"id": "999", "elements": ["PR"]})
    fb_cands, _ = _build_breeding_candidates(catalog, fake_m, fake_h, 40, 40, False, 0.0)
    assert all(sp.rarity not in ("M", "H") for sp, _ in fb_cands)


@pytest.mark.asyncio
async def test_pity_cannot_be_farmed_by_common_epic_or_mixed_free_breeds(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "pity_guard.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 9001, "AntiExploit", now=t0)
        await apply_currency_delta(db, 9001, "gold", 600_000, "test_breed_gold", now=t0)
        # Seed dragons covering C+C, R+R (Epic recipe), L+C (free breed), and E+E (L recipe)
        seed = [
            ("u001", "001", 10),
            ("u002", "002", 10),
            ("u004", "004", 10),
            ("u009", "009", 10),
            ("u017", "017", 10),
            ("u121", "121", 20),
            ("u039", "039", 20),
            ("u044", "044", 20),
        ]
        for uid, sid, lv in seed:
            await db.execute(
                "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, status, created_at) "
                "VALUES (?, 9001, ?, ?, 0, 0, 'IDLE', ?)",
                (uid, sid, lv, t0),
            )
        await db.execute("UPDATE players SET max_breed_slots = 2, pity_breed = 0 WHERE user_id = 9001")
        await db.commit()

        async def _reset_slots() -> None:
            await db.execute("UPDATE breeding_slots SET claimed = 1 WHERE user_id = 9001")
            await db.execute("UPDATE player_dragons SET status = 'IDLE' WHERE user_id = 9001")
            await db.commit()

        # 1) C+C (001 + 004 -> R recipe): MUST NOT increment pity!
        r1 = await start_breeding(db, catalog, 9001, "u001", "u004", now=t0, rng=random.Random(1))
        assert r1["pity_after"] == 0
        assert r1["triggered_pity"] is False

        # 2) R+R (009 + 017 -> Epic recipe): MUST NOT increment pity!
        r2 = await start_breeding(db, catalog, 9001, "u009", "u017", now=t0 + 1, rng=random.Random(1))
        assert r2["pity_after"] == 0
        assert r2["triggered_pity"] is False
        await _reset_slots()

        # 3) L+C free breed (121 + 002): MUST NOT increment pity!
        r3 = await start_breeding(db, catalog, 9001, "u121", "u002", now=t0 + 2, rng=random.Random(1))
        assert r3["pity_after"] == 0
        assert r3["triggered_pity"] is False

        # 4) Genuine L recipe miss (039 + 044 -> 049 L): MUST increment pity to 1!
        # Find deterministic RNG seed that misses 049
        miss_seed = next(
            s for s in range(100)
            if _resolve_breeding_outcome(catalog, catalog.dragons["039"], catalog.dragons["044"], 20, 20, 0, False, random.Random(s))[0].rarity != "L"
        )
        r4 = await start_breeding(db, catalog, 9001, "u039", "u044", now=t0 + 3, rng=random.Random(miss_seed))
        assert r4["pity_after"] == 1

        # 5) Saved Pity 10/10 MUST NOT be wasted by R+R Epic recipe, and MUST fire on L signature recipe!
        await _reset_slots()
        await db.execute("UPDATE players SET pity_breed = 10 WHERE user_id = 9001")
        await db.commit()

        r5 = await start_breeding(db, catalog, 9001, "u009", "u017", now=t0 + 10, rng=random.Random(1))
        assert r5["triggered_pity"] is False
        assert r5["pity_after"] == 10  # Preserved!

        r6 = await start_breeding(db, catalog, 9001, "u039", "u044", now=t0 + 11, rng=random.Random(miss_seed))
        assert r6["triggered_pity"] is True
        assert r6["_hidden_species_id"] == "049"
        assert r6["pity_after"] == 0
    finally:
        await db.close()
