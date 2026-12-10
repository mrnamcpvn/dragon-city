from __future__ import annotations

import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import discord
import pytest
from fastapi.testclient import TestClient

from bot.cogs.combat_wild import CombatWildCog
from bot.config import settings
from bot.db.schema import open_db
from bot.engine.arena_rules import CAMPAIGN_RESONANCE_RULE, RULES_BY_ID
from bot.engine.campaign_engine import (
    fight_campaign_node,
    get_campaign_config,
    get_campaign_energy,
    get_campaign_maps,
    get_campaign_overview,
    refill_campaign_energy_with_gems,
)
from bot.engine.catalog import load_catalog
from bot.engine.economy import ensure_player
from bot.engine.market_engine import list_dragon_for_sale
from bot.engine.team_engine import copy_arena_squads_to_campaign, get_player_squads, save_player_squads_bulk
from bot.engine.web_companion_engine import issue_web_login_code
from bot.views.campaign_views import CampaignContinueView, CampaignHubView
from web.app import app


async def _add_dragon(
    db,
    user_id: int,
    species_id: str,
    level: int = 35,
    stars: int = 2,
    trade_count: int = 0,
) -> str:
    duid = uuid.uuid4().hex
    ts = int(time.time())
    await db.execute(
        """
        INSERT INTO player_dragons
            (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, trade_count, created_at)
        VALUES (?, ?, ?, ?, ?, 0, NULL, 'IDLE', ?, ?)
        """,
        (duid, user_id, species_id, level, stars, trade_count, ts),
    )
    await db.commit()
    return duid


def test_campaign_yaml_and_resonance_spec():
    cfg = get_campaign_config()
    maps = get_campaign_maps()
    assert len(maps) == 12
    assert cfg["nodes_per_map"] == 40
    assert cfg["max_energy"] == 10
    assert cfg["regen_seconds"] == 1800  # 30 minutes per +1 stamina
    assert cfg["refill_gems"] == 25
    assert cfg["quick_clear_min_vip"] == 3
    assert "campaign_resonance" in RULES_BY_ID
    assert CAMPAIGN_RESONANCE_RULE.counter_damage_mult > 1.0
    assert CAMPAIGN_RESONANCE_RULE.non_counter_damage_mult < 1.0
    # Verify squad progression curve: 1-3 -> 1, 4-7 -> 2, 8-12 -> 3
    assert [int(m["squad_count"]) for m in maps] == [1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 3]


@pytest.mark.asyncio
async def test_campaign_stamina_regen_refill_and_zero_loss_cost(tmp_path):
    db_file = str(tmp_path / "camp_stamina.db")
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(db_file)
    try:
        uid = 70001
        await ensure_player(db, uid, "Tester")
        t0 = 1_700_000_000

        # Initial stamina is 10/10
        en0 = await get_campaign_energy(db, uid, now=t0)
        assert en0["energy"] == 10
        assert en0["max_energy"] == 10
        assert en0["regen_seconds"] == 1800

        # Weak starter team fails Map 1 Node 1 -> 0 stamina lost!
        d_weak = await _add_dragon(db, uid, "001", level=1, stars=0)
        await save_player_squads_bulk(db, catalog, uid, {1: {1: d_weak}}, now=t0, table_name="campaign_squads")

        loss_res = await fight_campaign_node(db, catalog, uid, 1, 1, now=t0)
        assert loss_res["ok"] is True
        assert loss_res["won"] is False
        assert loss_res["energy_spent"] == 0
        en_after_loss = await get_campaign_energy(db, uid, now=t0)
        assert en_after_loss["energy"] == 10

        # Strong team wins Node 1 -> stamina becomes 9/10
        d_str1 = await _add_dragon(db, uid, "056", level=50, stars=5)
        d_str2 = await _add_dragon(db, uid, "057", level=50, stars=5)
        d_str3 = await _add_dragon(db, uid, "058", level=50, stars=5)
        await save_player_squads_bulk(
            db, catalog, uid, {1: {1: d_str1, 2: d_str2, 3: d_str3}}, now=t0, table_name="campaign_squads"
        )
        win_res = await fight_campaign_node(db, catalog, uid, 1, 1, now=t0)
        assert win_res["ok"] is True
        assert win_res["won"] is True
        assert win_res["energy_spent"] == 1

        # +1799s: still 9/10 (needs 1800s = 30m)
        en_mid = await get_campaign_energy(db, uid, now=t0 + 1799)
        assert en_mid["energy"] == 9
        assert en_mid["next_regen_in_sec"] == 1

        # +1800s: regenerates +1 back to 10/10
        en_full = await get_campaign_energy(db, uid, now=t0 + 1800)
        assert en_full["energy"] == 10

        # Win Node 2 at t0+30 -> drops to 9/10 again, refill costs 25 Gems -> back to 10/10
        await fight_campaign_node(db, catalog, uid, 1, 2, now=t0 + 30)
        ref_full_err = await refill_campaign_energy_with_gems(db, uid, now=t0 + 1850)
        assert ref_full_err["ok"] is True
        assert ref_full_err["gems_spent"] == 25
        assert ref_full_err["energy"] == 10

        # Refilling when already full fails cleanly
        ref_already = await refill_campaign_energy_with_gems(db, uid, now=t0 + 1851)
        assert ref_already["ok"] is False
        assert ref_already["reason"] == "FULL"
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_campaign_all_win_multisquad_and_vip3_quick_clear_gate(tmp_path):
    db_file = str(tmp_path / "camp_rules.db")
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(db_file)
    try:
        uid = 70002
        await ensure_player(db, uid, "Tactician")
        t0 = 1_700_010_000

        # VIP 0 blocked from quick_clear=True
        strong1 = [await _add_dragon(db, uid, sid, level=50, stars=5) for sid in ("056", "057", "058")]
        await save_player_squads_bulk(
            db, catalog, uid, {1: {1: strong1[0], 2: strong1[1], 3: strong1[2]}}, now=t0, table_name="campaign_squads"
        )
        blocked = await fight_campaign_node(db, catalog, uid, 1, 1, quick_clear=True, now=t0)
        assert blocked["ok"] is False
        assert blocked["reason"] == "VIP_REQUIRED"
        assert blocked["required_vip"] == 3

        # Grant VIP 3 -> quick_clear succeeds
        await db.execute("UPDATE players SET vip_level = 3 WHERE user_id = ?", (uid,))
        await db.commit()
        allowed = await fight_campaign_node(db, catalog, uid, 1, 1, quick_clear=True, now=t0)
        assert allowed["ok"] is True
        assert allowed["won"] is True

        # Jump progress to Map 4 (2-squad map) Node 1 unlocked
        await db.execute(
            """
            INSERT INTO campaign_progress (user_id, highest_map, highest_node, total_clears, updated_at)
            VALUES (?, 4, 0, 120, ?)
            ON CONFLICT(user_id) DO UPDATE SET highest_map = 4, highest_node = 0
            """,
            (uid, t0),
        )
        await db.commit()

        # Squad 2 empty -> blocked cleanly
        miss_sq = await fight_campaign_node(db, catalog, uid, 4, 1, quick_clear=True, now=t0 + 20)
        assert miss_sq["ok"] is False
        assert miss_sq["reason"] == "INCOMPLETE_SQUADS"

        # Squad 1 strong, Squad 2 Lv.1 weak -> Squad 1 wins, Squad 2 loses -> ALL-WIN fails!
        weak_d = await _add_dragon(db, uid, "001", level=1, stars=0)
        await save_player_squads_bulk(
            db,
            catalog,
            uid,
            {
                1: {1: strong1[0], 2: strong1[1], 3: strong1[2]},
                2: {1: weak_d},
            },
            now=t0 + 20,
            table_name="campaign_squads",
        )
        half_win = await fight_campaign_node(db, catalog, uid, 4, 1, quick_clear=True, now=t0 + 30)
        assert half_win["ok"] is True
        assert half_win["won"] is False
        assert half_win["lane_wins"] == [1, 0]
        assert half_win["energy_spent"] == 0

        # Squad 2 upgraded to strong -> 2/2 wins -> node clears!
        strong2 = [await _add_dragon(db, uid, sid, level=50, stars=5) for sid in ("059", "060", "055")]
        await save_player_squads_bulk(
            db,
            catalog,
            uid,
            {
                1: {1: strong1[0], 2: strong1[1], 3: strong1[2]},
                2: {1: strong2[0], 2: strong2[1], 3: strong2[2]},
            },
            now=t0 + 40,
            table_name="campaign_squads",
        )
        both_win = await fight_campaign_node(db, catalog, uid, 4, 1, quick_clear=True, now=t0 + 50)
        assert both_win["ok"] is True
        assert both_win["won"] is True
        assert both_win["lane_wins"] == [1, 1]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_campaign_rewards_node20_node40_tradelocked_and_separate_squads(tmp_path):
    db_file = str(tmp_path / "camp_rewards.db")
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(db_file)
    try:
        uid = 70003
        await ensure_player(db, uid, "Collector")
        t0 = 1_700_020_000

        # Populate Arena squads separately and verify copy_arena keeps tables isolated
        arena_ids = [await _add_dragon(db, uid, sid, level=50, stars=5) for sid in ("056", "057", "058")]
        await save_player_squads_bulk(
            db, catalog, uid, {1: {1: arena_ids[0], 2: arena_ids[1], 3: arena_ids[2]}}, now=t0, table_name="player_arena_squads"
        )
        camp_before = await get_player_squads(db, catalog, uid, table_name="campaign_squads")
        assert len(camp_before["squads"][1]["dragons"]) == 0

        await copy_arena_squads_to_campaign(db, catalog, uid, now=t0)
        camp_after = await get_player_squads(db, catalog, uid, table_name="campaign_squads")
        assert [d["dragon_uid"] for d in camp_after["squads"][1]["dragons"]] == arena_ids

        # Trying Node 20 while still at frontier (1, 0) fails with LOCKED
        locked = await fight_campaign_node(db, catalog, uid, 1, 20, now=t0)
        assert locked["ok"] is False
        assert locked["reason"] == "LOCKED"

        # Advance frontier to (1, 19) -> fight Node 20 -> grants 25 Orbs of #049
        await db.execute(
            "INSERT INTO campaign_progress (user_id, highest_map, highest_node, total_clears, updated_at) VALUES (?, 1, 19, 19, ?)",
            (uid, t0),
        )
        await db.commit()
        n20 = await fight_campaign_node(db, catalog, uid, 1, 20, now=t0 + 20)
        assert n20["won"] is True
        assert n20["first_clear"] is True
        assert n20["rewards_granted"]["orb_species"] == "049"
        assert n20["rewards_granted"]["orb_amount"] == 25

        # Advance frontier to (1, 39) -> fight Node 40 -> grants #049 L dragon with trade_count == 1 + unlocks Map 2
        await db.execute("UPDATE campaign_progress SET highest_map = 1, highest_node = 39 WHERE user_id = ?", (uid,))
        await db.commit()
        n40 = await fight_campaign_node(db, catalog, uid, 1, 40, now=t0 + 40)
        assert n40["won"] is True
        assert n40["first_clear"] is True
        assert n40["map_completed"] is True
        granted_uid = n40["rewards_granted"]["dragon_uid"]
        assert n40["rewards_granted"]["dragon_species"] == "049"
        assert n40["rewards_granted"]["dragon_trade_locked"] is True

        cur = await db.execute("SELECT trade_count, species_id FROM player_dragons WHERE dragon_uid = ?", (granted_uid,))
        drow = await cur.fetchone()
        assert drow["species_id"] == "049"
        assert int(drow["trade_count"]) == 1

        # Verify trade-locked dragon cannot be listed on Market!
        with pytest.raises(ValueError):
            await list_dragon_for_sale(db, catalog, uid, granted_uid, "gold", 10000, now=t0 + 50)

        # Verify Map 2 Node 1 is now unlocked, while Map 2 Node 2 is locked
        ov2 = await get_campaign_overview(db, catalog, uid, map_id=2, now=t0 + 50)
        assert ov2["progress"]["highest_map"] == 2
        assert ov2["nodes"][0]["unlocked"] is True
        assert ov2["nodes"][1]["unlocked"] is False

        # Replaying Node 40 grants 0 rewards & 0 stamina cost
        replay40 = await fight_campaign_node(db, catalog, uid, 1, 40, now=t0 + 60)
        assert replay40["won"] is True
        assert replay40["first_clear"] is False
        assert replay40["energy_spent"] == 0
        assert replay40["rewards_granted"] is None
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_campaign_web_routes_and_vip_http_gate(tmp_path):
    db_file = str(tmp_path / "camp_web.db")
    catalog = load_catalog(settings.data_dir, active_phase=4)
    uid = 70004
    ts = int(time.time())
    db = await open_db(db_file)
    try:
        await ensure_player(db, uid, "WebPlayer", now=ts)
        d1 = await _add_dragon(db, uid, "056", level=50, stars=5)
        d2 = await _add_dragon(db, uid, "057", level=50, stars=5)
        d3 = await _add_dragon(db, uid, "058", level=50, stars=5)
        await save_player_squads_bulk(db, catalog, uid, {1: {1: d1, 2: d2, 3: d3}}, table_name="campaign_squads")
        otp = await issue_web_login_code(db, uid, now=ts)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_file
    try:
        client = TestClient(app)
        assert client.post("/api/portal/auth/otp", json={"code": otp["code"]}).status_code == 200
        client.headers.update({"Origin": "http://testserver", "X-CSRF-Token": client.cookies.get("dr_csrf", "")})

        res_get = client.get("/api/portal/me/campaign")
        assert res_get.status_code == 200
        j = res_get.json()
        assert j["ok"] is True
        assert len(j["maps"]) == 12
        assert len(j["nodes"]) == 40
        assert j["quick_clear_unlocked"] is False

        # VIP 0 trying quick_clear=True gets HTTP 403!
        res_qc = client.post("/api/portal/me/campaign/fight", json={"map_id": 1, "node_no": 1, "quick_clear": True})
        assert res_qc.status_code == 403
        assert res_qc.json()["reason"] == "VIP_REQUIRED"

        # VIP 0 manual battle gets full turn-by-turn replay with lock_skip=True
        res_fight = client.post("/api/portal/me/campaign/fight", json={"map_id": 1, "node_no": 1, "quick_clear": False})
        assert res_fight.status_code == 200
        fj = res_fight.json()
        assert fj["ok"] is True
        assert fj["won"] is True
        assert fj["next_map_id"] == 1
        assert fj["next_node_no"] == 2
        assert fj["has_next_node"] is True
        assert fj["replay"]["campaign"] is True
        assert fj["replay"]["lock_skip"] is True
        assert len(fj["replay"]["frames"]) >= 1

        # Auto fill squads on campaign doesn't error
        res_sq = client.post("/api/portal/me/campaign/squads", json={"action": "auto_fill"})
        assert res_sq.status_code == 200
        assert res_sq.json()["ok"] is True
    finally:
        app.state.db_path = old_db


@pytest.mark.asyncio
async def test_campaign_discord_view_emojis_and_command_limits(tmp_path):
    catalog = load_catalog(settings.data_dir, active_phase=1)
    db = await open_db(str(tmp_path / "camp_discord.db"))
    try:
        uid = 70005
        await ensure_player(db, uid, "DiscordUser")
        ov = await get_campaign_overview(db, catalog, uid, map_id=1)
        fake_bot = SimpleNamespace(db=db, catalog=catalog)
        view = CampaignHubView(fake_bot, uid, ov, node_no=1)
        cont_view = CampaignContinueView(fake_bot, uid, 1, 2, allow_quick=True)
        for v in (view, cont_view):
            for item in v.children:
                if isinstance(item, discord.ui.Button) and item.emoji is not None:
                    name = str(item.emoji.name or "")
                    assert name != "⇄", f"Invalid Discord emoji: {name!r}"
                    assert ord(name[0]) >= 0x25B0, f"Invalid button emoji: {name!r}"

        cog = CombatWildCog(fake_bot)
        cmd = cog.cmd_campaign
        assert cmd.name == "chiendich"
        assert len(cmd.description) <= 100
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_campaign_fight_all_cooldown_swapped_skills_no_indexerror(tmp_path):
    """Dragons swapping all unlocked slots to high-cooldown skills (*4/*3) must not crash with IndexError."""
    catalog = load_catalog(settings.data_dir, active_phase=2)
    db = await open_db(str(tmp_path / "camp_all_cd.db"))
    try:
        uid = 70006
        await ensure_player(db, uid, "SkillSwapper")
        t0 = 1_700_030_000
        # Give player a Lv.12 dragon whose unlocked slots (0, 1, 2) ALL have cooldown > 0
        duid = await _add_dragon(db, uid, "054", level=12, stars=1)
        await db.execute(
            """
            INSERT INTO dragon_custom_skills (dragon_uid, slot_index, skill_id, skill_level, updated_at)
            VALUES (?, 0, 'FL4', 1, ?), (?, 1, 'TE4', 1, ?), (?, 2, 'LI4', 1, ?)
            ON CONFLICT(dragon_uid, slot_index) DO UPDATE SET skill_id = excluded.skill_id
            """,
            (duid, t0, duid, t0, duid, t0),
        )
        await save_player_squads_bulk(
            db, catalog, uid, {1: {1: duid}}, now=t0, table_name="campaign_squads"
        )
        res = await fight_campaign_node(db, catalog, uid, 1, 1, now=t0 + 10)
        assert res["ok"] is True
        assert res["lane_states"][0].winner_side in (1, 2)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_discord_campaign_and_arena_bot_match_web_phase4_enemies(tmp_path):
    """Discord Campaign & Arena Bot must use active_phase=4 PvE catalog (matching Web) while bot.catalog stays at settings.active_phase."""
    from bot.engine.campaign_engine import get_node_spec
    from bot.views.campaign_views import _pve_catalog as camp_pve_catalog

    cat_active = load_catalog(settings.data_dir, active_phase=2)
    cat_p4 = load_catalog(settings.data_dir, active_phase=4)
    assert len(cat_p4.dragons) > len(cat_active.dragons)

    fake_bot = SimpleNamespace(db=None, catalog=cat_active)
    # 1. Campaign PvE catalog resolves to full Phase 4 (same as Web!)
    resolved_cat = camp_pve_catalog(fake_bot)
    assert len(resolved_cat.dragons) == len(cat_p4.dragons)

    # Exact regression from live screenshot: Node 2-33 on Web & Discord must match 100%!
    spec_web = get_node_spec(cat_p4, 2, 33)
    spec_discord = get_node_spec(resolved_cat, 2, 33)
    web_ids = [d["species_id"] for d in spec_web["lanes"][0]["dragons"]]
    disc_ids = [d["species_id"] for d in spec_discord["lanes"][0]["dragons"]]
    assert disc_ids == web_ids == ["126", "013", "026"]

    # 2. Discord Arena Bot opponent pool uses Phase 4 dragons (includes Phase 3/4 species!)
    cog = CombatWildCog(fake_bot)
    rule = RULES_BY_ID["open_masters"]
    seen_phases: set[int] = set()
    for _ in range(40):
        opp = cog._generate_bot_opponent(20, rule, count=3)
        for d in opp:
            seen_phases.add(cat_p4.dragons[d["species_id"]].phase)
    assert 3 in seen_phases or 4 in seen_phases, "Arena Bot pool did not include Phase 3/4 dragons!"

