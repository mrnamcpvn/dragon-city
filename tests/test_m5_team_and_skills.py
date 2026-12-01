from __future__ import annotations

import random
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import create_battle, execute_battle_turn
from bot.engine.breeding_engine import start_breeding
from bot.engine.catalog import load_catalog
from bot.engine.dragon_engine import list_player_dragons
from bot.engine.economy import ensure_player
from bot.engine.empower_engine import recall_dragon
from bot.engine.skill_engine import (
    MAX_SKILL_LEVEL,
    SKILL_SWAP_COST_GOLD,
    SKILL_TRAINING_TABLE,
    calc_effective_skill_power,
    claim_skill_training,
    get_active_training,
    get_dragon_effective_skills,
    list_available_swap_skills,
    speedup_skill_training,
    start_skill_training,
    swap_dragon_skill,
)
from bot.engine.team_engine import (
    auto_fill_team_for_rule,
    clear_player_team,
    get_player_team,
    resolve_battle_team,
    set_team_slot,
)
from bot.renderer.card_renderer import CardRenderer
from bot.renderer.pool import RenderPool
from web.app import app as web_app

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
ASSETS_DIR = ROOT / "assets"
EVIDENCE_DIR = ROOT / ".orca" / "evidence" / "m5"


async def _grant_dragon(db, user_id: int, species_id: str, level: int = 25, stars: int = 0) -> str:
    duid = uuid.uuid4().hex
    await db.execute(
        """
        INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
        VALUES (?, ?, ?, ?, ?, 0, NULL, 'IDLE', 1000)
        """,
        (duid, user_id, species_id, level, stars),
    )
    return duid


@pytest.mark.asyncio
async def test_custom_team_builder_slots_swap_and_rules(tmp_path: Path):
    catalog = load_catalog(DATA_DIR, active_phase=4)
    db = await open_db(tmp_path / "team.db")
    try:
        await ensure_player(db, 1001, "Alice", now=1000)
        # Starter gives #001 (FL, C) and #004 (TE, C) at Lv1. Add stronger dragons:
        d_sea = await _grant_dragon(db, 1001, "002", level=20)      # SE (C)
        d_hero = await _grant_dragon(db, 1001, "056", level=40)     # TI/LI/CH/DA (H)
        d_flame = await _grant_dragon(db, 1001, "049", level=35)    # FL/LI/EL (L)

        # 1. Before setting custom team -> falls back to AUTO top 3
        open_rule = RULES_BY_ID["open_masters"]
        res_auto = await resolve_battle_team(db, catalog, 1001, open_rule, for_defense=False)
        assert res_auto["ok"] and res_auto["source"] == "AUTO"
        assert res_auto["team"][0]["dragon_uid"] == d_hero  # strongest first

        # 2. Manually build custom team: Slot 1 = Sea (Lv20), Slot 2 = Flame (Lv35), Slot 3 = Hero (Lv40)
        await set_team_slot(db, catalog, 1001, 1, d_sea, now=1001)
        await set_team_slot(db, catalog, 1001, 2, d_flame, now=1002)
        await set_team_slot(db, catalog, 1001, 3, d_hero, now=1003)

        res_custom = await resolve_battle_team(db, catalog, 1001, open_rule, for_defense=False)
        assert res_custom["ok"] and res_custom["source"] == "CUSTOM"
        assert [d["dragon_uid"] for d in res_custom["team"]] == [d_sea, d_flame, d_hero]

        # 3. Auto-swap slots: placing d_hero (currently Slot 3) into Slot 1 swaps Slot 1 <-> Slot 3
        sw = await set_team_slot(db, catalog, 1001, 1, d_hero, now=1004)
        assert sw["swapped_with_slot"] == 3
        team_now = await get_player_team(db, catalog, 1001)
        assert [d["dragon_uid"] for d in team_now["dragons"]] == [d_hero, d_flame, d_sea]

        # 4. Weekly rule enforcement: fire_ice_fury bans SE (d_sea is in Slot 3!)
        fury_rule = RULES_BY_ID["fire_ice_fury"]
        off_res = await resolve_battle_team(db, catalog, 1001, fury_rule, for_defense=False)
        assert not off_res["ok"] and off_res["source"] == "CUSTOM"
        assert "cấm hệ" in off_res["error"]

        # Defense gracefully falls back to valid auto team so challengers aren't blocked
        def_res = await resolve_battle_team(db, catalog, 1001, fury_rule, for_defense=True)
        assert def_res["ok"] and def_res["source"] == "AUTO"
        assert all("SE" not in catalog.dragons[d["species_id"]].elements for d in def_res["team"])

        # 5. Auto-fill for Pure Academy (requires >= 1 Common/Rare in 3-dragon team!)
        pure_rule = RULES_BY_ID["pure_academy"]
        filled = await auto_fill_team_for_rule(db, catalog, 1001, pure_rule, now=1005)
        assert len(filled["dragons"]) == 3
        assert any(catalog.dragons[d["species_id"]].rarity in ("C", "R") for d in filled["dragons"])
        ok_pure = await resolve_battle_team(db, catalog, 1001, pure_rule, for_defense=False)
        assert ok_pure["ok"] and ok_pure["source"] == "CUSTOM"

        # 6. Clear team reverts to AUTO
        cleared = await clear_player_team(db, catalog, 1001)
        assert not cleared["has_custom_team"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_skill_swap_and_training_center_lifecycle(tmp_path: Path):
    catalog = load_catalog(DATA_DIR, active_phase=4)
    db = await open_db(tmp_path / "skills.db")
    try:
        await ensure_player(db, 2001, "Bob", now=1000)
        await db.execute("UPDATE players SET gold = 300000, gems = 80 WHERE user_id = 2001")
        # #049 Phoenix Emperor: elements [FL, LI, EL], default skills [FL2, LI2, EL3, SIG_049_S4]
        duid = await _grant_dragon(db, 2001, "049", level=25)
        mate = await _grant_dragon(db, 2001, "001", level=10)

        # 1. Check eligible swap candidates for Slot 0 (FL2): must only be FL/LI/EL standard skills, no duplicates, no foreign SIG
        cur_skills = list(catalog.dragons["049"].skills)
        cands = list_available_swap_skills(catalog, "049", cur_skills, slot_index=0)
        cand_ids = {c["skill_id"] for c in cands}
        assert "FL4" in cand_ids and "LI4" in cand_ids and "EL4" in cand_ids
        assert "SE4" not in cand_ids  # wrong element
        assert "LI2" not in cand_ids  # already in slot 1
        assert "SIG_050_S4" not in cand_ids  # another dragon's signature

        # 2. Reject out-of-element swap
        with pytest.raises(ValueError, match="Nguyên Tố"):
            await swap_dragon_skill(db, catalog, 2001, duid, 0, "SE4", now=1010)

        # 3. Valid swap: replace Slot 0 (FL2) -> EL4 (Cửu Thiên Thần Lôi, P155)
        sw = await swap_dragon_skill(db, catalog, 2001, duid, 0, "EL4", now=1010)
        assert sw["cost_gold"] == SKILL_SWAP_COST_GOLD
        assert sw["new_skill_id"] == "EL4"
        assert sw["new_skill_level"] == 1

        # 4. Also verify swapping Signature Slot 3 away and restoring SIG_049_S4 back works!
        await swap_dragon_skill(db, catalog, 2001, duid, 3, "FL4", now=1011)
        sw_back = await swap_dragon_skill(db, catalog, 2001, duid, 3, "SIG_049_S4", now=1012)
        assert sw_back["new_skill_id"] == "SIG_049_S4"

        # 5. Locked slot check on Lv.5 dragon (Slot 2 needs Lv.10, Slot 3 needs Lv.25)
        low_uid = await _grant_dragon(db, 2001, "009", level=5)
        with pytest.raises(ValueError, match="Lv.10"):
            await swap_dragon_skill(db, catalog, 2001, low_uid, 2, "FL4", now=1013)
        with pytest.raises(ValueError, match="Lv.25"):
            await start_skill_training(db, catalog, 2001, low_uid, 3, now=1013)

        # 6. Start Training Center: train Slot 0 (EL4) Lv.1 -> Lv.2 (6h = 21600s, 5000g)
        tr = await start_skill_training(db, catalog, 2001, duid, 0, now=2000)
        assert tr["from_level"] == 1 and tr["target_level"] == 2
        assert tr["cost_gold"] == SKILL_TRAINING_TABLE[2]["cost_gold"] == 5_000
        assert tr["duration_sec"] == SKILL_TRAINING_TABLE[2]["duration_sec"] == 21_600
        assert tr["target_power"] == calc_effective_skill_power(155, 2)

        # Only 1 active training slot allowed
        with pytest.raises(ValueError, match="đang bận"):
            await start_skill_training(db, catalog, 2001, duid, 1, now=2005)

        # Training dragon cannot be recalled or bred while training
        with pytest.raises(ValueError, match="rèn luyện"):
            await recall_dragon(db, catalog, 2001, duid)
        with pytest.raises(ValueError, match="rèn luyện"):
            await start_breeding(db, catalog, 2001, duid, mate, now=2005)

        # Claiming early fails
        with pytest.raises(ValueError, match="đang rèn luyện"):
            await claim_skill_training(db, catalog, 2001, now=2100)

        # Speed up with Gems (1 Gem / hour -> ceil(21500/3600) = 6 Gems) & claim!
        sp_res = await speedup_skill_training(db, 2001, now=2100)
        assert sp_res["gems_spent"] == 6
        active_now = await get_active_training(db, catalog, 2001, now=2100)
        assert active_now is not None and active_now["ready"] is True

        cl = await claim_skill_training(db, catalog, 2001, now=2100)
        assert cl["old_level"] == 1 and cl["new_level"] == 2
        assert cl["new_power"] == calc_effective_skill_power(155, 2)

        # Train all the way to Lv.5 (12h -> 24h -> 48h) and verify max cap
        t = 3000
        for expected_lv, exp_dur in ((3, 43_200), (4, 86_400), (5, 172_800)):
            r = await start_skill_training(db, catalog, 2001, duid, 0, now=t)
            assert r["duration_sec"] == exp_dur
            t = r["finish_at"]
            c = await claim_skill_training(db, catalog, 2001, now=t)
            assert c["new_level"] == expected_lv

        with pytest.raises(ValueError, match="tối đa"):
            await start_skill_training(db, catalog, 2001, duid, 0, now=t + 10)

        # Verify list_player_dragons returns the customized skills & Lv.5 cleanly
        roster = await list_player_dragons(db, catalog, 2001)
        phx = next(x for x in roster if x["dragon_uid"] == duid)
        assert phx["skills"][0] == "EL4"
        assert phx["skill_levels"][0] == MAX_SKILL_LEVEL
        eff = await get_dragon_effective_skills(db, catalog, duid, "049", 25)
        assert eff[0]["effective_power"] == calc_effective_skill_power(155, 5)
    finally:
        await db.close()


def test_battle_engine_applies_custom_skill_and_level_power():
    catalog = load_catalog(DATA_DIR, active_phase=4)
    rule = RULES_BY_ID["open_masters"]

    # Compare identical battle turn: Slot 0 FL1 at Lv.1 (P90) vs Lv.5 (P126 = +40%)
    d_lv1 = {"species_id": "001", "level": 30, "stars": 0, "skills": ["FL1", "FL2", "FL3", "FL4"], "skill_levels": [1, 1, 1, 1]}
    d_lv5 = {"species_id": "001", "level": 30, "stars": 0, "skills": ["FL1", "FL2", "FL3", "FL4"], "skill_levels": [5, 1, 1, 1]}
    target = {"species_id": "004", "level": 30, "stars": 0}

    st1 = create_battle(catalog, rule, "P1", [d_lv1], "P2", [target])
    execute_battle_turn(catalog, st1, {"type": "skill", "skill_id": "FL1"}, {"type": "skill", "skill_id": "TE1"}, rng=random.Random(42))
    dmg_lv1 = st1.p2_team[0].max_hp - st1.p2_team[0].hp

    st5 = create_battle(catalog, rule, "P1", [d_lv5], "P2", [target])
    execute_battle_turn(catalog, st5, {"type": "skill", "skill_id": "FL1"}, {"type": "skill", "skill_id": "TE1"}, rng=random.Random(42))
    dmg_lv5 = st5.p2_team[0].max_hp - st5.p2_team[0].hp

    ratio = dmg_lv5 / max(1, dmg_lv1)
    assert 1.38 <= ratio <= 1.42, f"Expected ~1.40x damage from Lv.5 skill, got {ratio:.3f}x ({dmg_lv1} -> {dmg_lv5})"


@pytest.mark.asyncio
async def test_dragon_card_renders_trained_custom_skills_and_portal_team(tmp_path: Path):
    catalog = load_catalog(DATA_DIR, active_phase=4)
    pool = RenderPool(max_pages=1)
    await pool.start()
    try:
        renderer = CardRenderer(pool, catalog, ASSETS_DIR, tmp_path / "cache")
        png_default = await renderer.render_dragon_card("049", level=30, stars=2)
        png_trained = await renderer.render_dragon_card(
            "049",
            level=30,
            stars=2,
            custom_skills=["EL4", "LI4", "EL3", "SIG_049_S4"],
            skill_levels=[5, 3, 2, 5],
        )
        assert png_default[:8] == b"\x89PNG\r\n\x1a\n"
        assert png_trained[:8] == b"\x89PNG\r\n\x1a\n"
        assert png_default != png_trained
        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        (EVIDENCE_DIR / "dragon_card_trained_skills.png").write_bytes(png_trained)
    finally:
        await pool.close()

    # Verify Web Portal /api/portal/live exposes custom_team cleanly
    db_path = tmp_path / "portal_team.db"
    db = await open_db(db_path)
    try:
        await ensure_player(db, 3001, "TeamTester", now=1000)
        d1 = await _grant_dragon(db, 3001, "049", level=30)
        await set_team_slot(db, catalog, 3001, 1, d1, now=1001)
    finally:
        await db.close()

    prev_db_path = getattr(web_app.state, "db_path", None)
    web_app.state.db_path = db_path
    try:
        with TestClient(web_app) as client:
            r = client.get("/api/portal/live")
            assert r.status_code == 200
            payload = r.json()
            me = next(p for p in payload["players"] if p["user_id"] == 3001)
            assert len(me["custom_team"]) == 1
            assert me["custom_team"][0]["species_id"] == "049"
            assert me["custom_team"][0]["slot"] == 1
    finally:
        if prev_db_path is None:
            delattr(web_app.state, "db_path")
        else:
            web_app.state.db_path = prev_db_path


@pytest.mark.asyncio
async def test_dragon_collection_card_and_paginated_roster_ui(tmp_path: Path):
    """Verify redesigned /rong embeds stay compact, paginate cleanly for 35+ dragons, and filter/sort accurately."""
    from bot.views.dragon_views import (
        LIST_PAGE_SIZE,
        build_dragon_card_embed,
        build_dragon_roster_embed,
        sort_and_filter_dragons,
    )

    catalog = load_catalog(DATA_DIR, active_phase=4)
    db = await open_db(tmp_path / "roster_ui.db")
    try:
        await ensure_player(db, 4001, "Collector", now=1000)
        # Starter gives #001 and #004 on island (2). Grant 33 more in storage (total 35, with duplicates of #005 & #009)
        for sid, lv in [("005", 10), ("005", 1), ("009", 15), ("009", 2), ("056", 40)] + [
            (f"{i:03d}", (i % 30) + 1) for i in range(10, 38)
        ]:
            await _grant_dragon(db, 4001, sid, level=lv)

        dragons = await list_player_dragons(db, catalog, 4001)
        assert len(dragons) == 35
        hero = next(d for d in dragons if d["species_id"] == "056")
        team_slots = {hero["dragon_uid"]: 1}

        # 1. Card mode Embed: clean 3-field HUD, attachment image, Rarity color, zero wall-of-text description
        card_emb = build_dragon_card_embed(
            catalog,
            "Collector",
            hero,
            dragons,
            food_balance=12_500,
            team_slot=1,
            sort_mode="id",
            cur_position=35,
            total_shown=35,
            dropdown_page=2,
            dropdown_pages=2,
        )
        assert card_emb.image.url == "attachment://dragon_card.png"
        assert len(card_emb.fields) == 3
        assert "Slot 1" in card_emb.fields[0].value
        assert "35/35" in card_emb.fields[2].value
        assert card_emb.description is None

        # 2. Roster list mode: paginates 35 dragons cleanly into 4 pages (10/10/10/5)
        by_power = sort_and_filter_dragons(dragons, sort_mode="power", filter_mode="all")
        assert by_power[0]["species_id"] == "056"
        emb_p1, items_p1, p1, total_p = build_dragon_roster_embed(
            catalog, "Collector", by_power, dragons, team_slots, sort_mode="power", filter_mode="all", page=1
        )
        assert total_p == 4 and p1 == 1 and len(items_p1) == LIST_PAGE_SIZE
        assert len(emb_p1.description) < 2000  # well within Discord's 4096 embed description cap
        assert "🛡️S1" in emb_p1.description

        emb_p4, items_p4, p4, _ = build_dragon_roster_embed(
            catalog, "Collector", by_power, dragons, team_slots, sort_mode="power", filter_mode="all", page=4
        )
        assert p4 == 4 and len(items_p4) == 5

        # 3. Filters: island vs storage vs dupes
        assert len(sort_and_filter_dragons(dragons, filter_mode="island")) == 2
        assert len(sort_and_filter_dragons(dragons, filter_mode="storage")) == 33
        dupes = sort_and_filter_dragons(dragons, filter_mode="dupes")
        assert {d["species_id"] for d in dupes} == {"005", "009"}
        assert len(dupes) == 4
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_team_builder_view_payload_stays_compact_for_50_dragons(tmp_path: Path):
    """Regression: 3x25 selects exceeded Discord's 16KB component ceiling (HTTP 500) once players hit >=25 dragons."""
    import discord
    from bot.views.team_training_views import TeamBuilderView, build_team_embed

    catalog = load_catalog(DATA_DIR, active_phase=1)
    db = await open_db(tmp_path / "team_view_50.db")
    try:
        await ensure_player(db, 9001, "Kien", now=1000)
        species_ids = list(catalog.dragons.keys())[:48]
        for idx, sid in enumerate(species_ids):
            await _grant_dragon(db, 9001, sid, level=5 + (idx % 20), stars=idx % 3)

        dragons = await list_player_dragons(db, catalog, 9001)
        assert len(dragons) == 50  # 2 starters + 48 granted

        await set_team_slot(db, catalog, 9001, 1, dragons[0]["dragon_uid"], now=1001)
        team_info = await get_player_team(db, catalog, 9001)
        rule = RULES_BY_ID["pure_academy"]

        class _FakeBot:
            def __init__(self, db_ref, cat_ref):
                self.db = db_ref
                self.catalog = cat_ref

        view = TeamBuilderView(_FakeBot(db, catalog), 9001, "Kien", dragons, team_info, rule)
        # Slot 1 is filled, Slot 2 is empty -> auto-selects Slot 2!
        assert view.active_slot == 2

        comps = view.to_components()
        raw_bytes = len(discord.utils._to_json(comps).encode("utf-8"))
        # Must stay well below Discord's 16KB internal component threshold
        assert raw_bytes < 6_000, f"TeamBuilderView components too large: {raw_bytes} bytes"
        assert len(comps) == 4  # Row 0 slots+filter, Row 1 select, Row 2 pagination, Row 3 actions

        selects = [c for row in comps for c in row["components"] if c["type"] == 3]
        assert len(selects) == 1
        assert len(selects[0]["options"]) == 15

        emb = build_team_embed(catalog, "Kien", team_info, "2026-W49", rule, active_slot=view.active_slot)
        assert "Đang chọn" in emb.fields[1].name
    finally:
        await db.close()
