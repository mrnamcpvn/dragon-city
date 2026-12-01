from __future__ import annotations

import random
from pathlib import Path

import pytest

from bot.db.schema import open_db
from bot.engine.catalog import load_catalog
from bot.engine.economy import ensure_player, get_balances
from bot.engine.island_engine import harvest_ready_farms, plant_crop
from bot.engine.raid_engine import (
    CAUGHT_PENALTY_GOLD,
    FARM_STEAL_CAP,
    RAID_ATTACKER_COOLDOWN_SEC,
    RAID_DAILY_ATTACK_LIMIT,
    RAID_DAILY_VICTIM_LIMIT,
    RAID_VICTIM_RECOVERY_SEC,
    VAULT_STEAL_CAP,
    attempt_farm_raid,
    buy_farm_shield,
    get_raid_hub_state,
)
from bot.views.raid_views import build_raid_hub_embed, build_raid_outcome_embed

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"


class _FixedRng(random.Random):
    """Deterministic RNG returning a fixed probability for random() and midpoint for uniform()."""

    def __init__(self, fixed_prob: float) -> None:
        super().__init__(0)
        self._p = fixed_prob

    def random(self) -> float:
        return self._p

    def uniform(self, a: float, b: float) -> float:
        return (a + b) / 2.0


@pytest.mark.asyncio
async def test_farm_raid_ripe_crop_deduction_and_vault_protection(tmp_path: Path):
    catalog = load_catalog(DATA_DIR, active_phase=4)
    db = await open_db(tmp_path / "raid_farm.db")
    t0 = 1_796_000_000  # fixed timestamp
    try:
        await ensure_player(db, 5001, "ThiefA", now=t0)
        await ensure_player(db, 5002, "FarmerB", now=t0)
        await ensure_player(db, 5003, "NewbieC", now=t0)
        await db.execute("UPDATE players SET gold = 50000, food = 500 WHERE user_id = 5002")
        await db.execute("UPDATE players SET food = 400 WHERE user_id = 5003")

        # 1. Newbie protection: NewbieC has 400 food (< 1,000) and no ripe crops -> blocked!
        with pytest.raises(ValueError, match="Bảo Vệ Tân Thủ"):
            await attempt_farm_raid(db, catalog, 5001, 5003, now=t0, rng=_FixedRng(0.01))

        # 2. FarmerB plants starfruit (13,500 yield) -> ripens after 86,400s
        await plant_crop(db, 5002, "starfruit_24h", now=t0)
        t_ripe = t0 + 86_400 + 10

        att_food_before = (await get_balances(db, 5001))["food"]
        res = await attempt_farm_raid(db, catalog, 5001, 5002, now=t_ripe, rng=_FixedRng(0.10))
        assert res["outcome"] == "SUCCESS"
        assert res["source"] == "FARM"
        assert 1 <= res["food_stolen"] <= FARM_STEAL_CAP
        assert (await get_balances(db, 5001))["food"] == att_food_before + res["food_stolen"]

        # FarmerB harvests ripe crop -> exact stolen amount deducted, victim keeps >= 65% of crop!
        harv = await harvest_ready_farms(db, 5002, now=t_ripe + 5)
        assert harv["stolen_deducted"] == res["food_stolen"]
        assert harv["food_gained"] == 13_500 - res["food_stolen"]
        assert harv["food_gained"] >= int(13_500 * 0.65)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_raid_anti_griefing_shields_guard_penalty_and_revenge(tmp_path: Path):
    catalog = load_catalog(DATA_DIR, active_phase=4)
    db = await open_db(tmp_path / "raid_rules.db")
    t0 = 1_796_010_000  # ~morning VN time so +2h stays in the same VN day
    try:
        for uid, name in ((6001, "A1"), (6002, "A2"), (6003, "A3"), (6004, "Target"), (6005, "Rich2"), (6006, "Rich3"), (6007, "Rich4")):
            await ensure_player(db, uid, name, now=t0)
            await db.execute("UPDATE players SET gold = 20000, food = 50000, gems = 50 WHERE user_id = ?", (uid,))

        # 1. Caught by Guard Dragon -> 0 food stolen, 500 Gold fine transferred A1 -> Target!
        a1_gold_before = (await get_balances(db, 6001))["gold"]
        tgt_gold_before = (await get_balances(db, 6004))["gold"]
        caught = await attempt_farm_raid(db, catalog, 6001, 6004, now=t0, rng=_FixedRng(0.99))
        assert caught["outcome"] == "CAUGHT"
        assert caught["food_stolen"] == 0
        assert caught["penalty_gold"] == CAUGHT_PENALTY_GOLD
        assert (await get_balances(db, 6001))["gold"] == a1_gold_before - CAUGHT_PENALTY_GOLD
        assert (await get_balances(db, 6004))["gold"] == tgt_gold_before + CAUGHT_PENALTY_GOLD

        # 2. Attacker 30m cooldown blocks immediate retry
        with pytest.raises(ValueError, match="Chờ"):
            await attempt_farm_raid(db, catalog, 6001, 6005, now=t0 + 60, rng=_FixedRng(0.10))

        # 3. Same-target once-per-day blocks A1 hitting Target again even after 30m
        with pytest.raises(ValueError, match="Chống đè 1 người"):
            await attempt_farm_raid(db, catalog, 6001, 6004, now=t0 + RAID_ATTACKER_COOLDOWN_SEC + 10, rng=_FixedRng(0.10))

        # 4. A2 successfully raids Target's Vault (<= 2,000 cap) -> activates 2h recovery shield on Target
        r_ok1 = await attempt_farm_raid(db, catalog, 6002, 6004, now=t0 + 100, rng=_FixedRng(0.10))
        assert r_ok1["outcome"] == "SUCCESS" and r_ok1["source"] == "VAULT"
        assert 50 <= r_ok1["food_stolen"] <= VAULT_STEAL_CAP

        # A3 blocked by 2h recovery shield
        with pytest.raises(ValueError, match="Khiên Hồi Sức"):
            await attempt_farm_raid(db, catalog, 6003, 6004, now=t0 + 500, rng=_FixedRng(0.10))

        # After 2h recovery expires, A3 gets 2nd successful raid on Target (victim daily limit = 2)
        t_after_rec = t0 + 100 + RAID_VICTIM_RECOVERY_SEC + 5
        r_ok2 = await attempt_farm_raid(db, catalog, 6003, 6004, now=t_after_rec, rng=_FixedRng(0.10))
        assert r_ok2["outcome"] == "SUCCESS"

        # 5. Victim daily cap (2/2) blocks a 3rd attacker (Rich2) even after recovery expires!
        t_after_rec2 = t_after_rec + RAID_VICTIM_RECOVERY_SEC + 5
        with pytest.raises(ValueError, match=f"{RAID_DAILY_VICTIM_LIMIT}/{RAID_DAILY_VICTIM_LIMIT}"):
            await attempt_farm_raid(db, catalog, 6005, 6004, now=t_after_rec2, rng=_FixedRng(0.10))

        # 6. Target gets Revenge (+15% prob AND x1.5 loot = up to 3,000 Vault cap!) against A2!
        rev = await attempt_farm_raid(db, catalog, 6004, 6002, now=t0 + 200, rng=_FixedRng(0.10))
        assert rev["outcome"] == "SUCCESS" and rev["is_revenge"] is True
        assert rev["success_prob"] >= 75
        assert rev["food_stolen"] == 3_000  # 1.5x of VAULT_STEAL_CAP (2,000) on 50k vault!
        assert rev["revenge_bonus"] == 1_000

        # 7. Active Shield (8h Gem = 5 Gems, non-stackable) blocks raids 100%!
        gems_before_sh = (await get_balances(db, 6006))["gems"]
        gold_before_sh = (await get_balances(db, 6006))["gold"]
        sh = await buy_farm_shield(db, 6006, "shield_8h", now=t0)
        assert sh["currency"] == "gems" and sh["cost"] == 5
        assert sh["remaining_sec"] == 8 * 3600
        assert (await get_balances(db, 6006))["gems"] == gems_before_sh - 5
        assert (await get_balances(db, 6006))["gold"] == gold_before_sh  # Gold untouched

        # Non-stackable: buying another shield while active MUST fail without charging Gems!
        with pytest.raises(ValueError, match="không thể cộng dồn"):
            await buy_farm_shield(db, 6006, "shield_8h", now=t0 + 3600)
        assert (await get_balances(db, 6006))["gems"] == gems_before_sh - 5

        # Legacy Gold/24h packages are removed
        with pytest.raises(ValueError, match="không hợp lệ"):
            await buy_farm_shield(db, 6006, "shield_12h", now=t0 + 8 * 3600)

        with pytest.raises(ValueError, match="Khiên Bảo Vệ"):
            await attempt_farm_raid(db, catalog, 6001, 6006, now=t0 + RAID_ATTACKER_COOLDOWN_SEC + 50, rng=_FixedRng(0.01))

        # Buying again works cleanly once the 8h shield expires!
        sh2 = await buy_farm_shield(db, 6006, "shield_8h", now=t0 + 8 * 3600)
        assert sh2["remaining_sec"] == 8 * 3600
        assert (await get_balances(db, 6006))["gems"] == gems_before_sh - 10

        # 8. Attacker daily limit (3/3): A1 already used 1 (caught on 6004); use 2 more (6005, 6007) -> 4th blocked
        t_a1 = t0 + RAID_ATTACKER_COOLDOWN_SEC + 100
        await attempt_farm_raid(db, catalog, 6001, 6005, now=t_a1, rng=_FixedRng(0.10))
        t_a1 += RAID_ATTACKER_COOLDOWN_SEC + 100
        await attempt_farm_raid(db, catalog, 6001, 6007, now=t_a1, rng=_FixedRng(0.10))
        with pytest.raises(ValueError, match=f"{RAID_DAILY_ATTACK_LIMIT}/{RAID_DAILY_ATTACK_LIMIT}"):
            await attempt_farm_raid(db, catalog, 6001, 6002, now=t_a1 + RAID_ATTACKER_COOLDOWN_SEC + 100, rng=_FixedRng(0.10))

        # 9. Verify Hub state & Embed builders render cleanly
        hub = await get_raid_hub_state(db, catalog, 6004, now=t0 + 300)
        emb_hub = build_raid_hub_embed("Target", hub)
        emb_ok = build_raid_outcome_embed("Target", rev)
        emb_caught = build_raid_outcome_embed("A1", caught)
        assert "Radar" in emb_hub.fields[0].name
        assert "BÁO THÙ" in emb_ok.description
        assert "Báo Thù x1.5" in emb_ok.fields[0].value
        assert "BẮT QUẢ TANG" in emb_caught.title
    finally:
        await db.close()
