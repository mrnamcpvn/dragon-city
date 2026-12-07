from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.catalog import load_catalog
from bot.engine.economy import apply_currency_delta, ensure_player, get_balances
from web.app import app

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_web_otp_single_use_and_smart_breeding_planner(tmp_path: Path):
    from bot.engine.web_companion_engine import (
        compute_smart_breeding_plan,
        consume_web_login_code,
        issue_web_login_code,
    )

    catalog = load_catalog(ROOT / "data", active_phase=4)
    db = await open_db(tmp_path / "m15_companion.db")
    try:
        uid = 501
        t0 = 1_796_200_000
        await ensure_player(db, uid, "WebPlayer", now=t0)

        # Issue 6-char OTP code -> valid once, fails on replay or expiry
        otp = await issue_web_login_code(db, uid, now=t0)
        assert len(otp["code"]) == 6

        expired_uid = await consume_web_login_code(db, otp["code"], now=t0 + 9999)
        assert expired_uid is None

        otp2 = await issue_web_login_code(db, uid, now=t0)
        ok_uid = await consume_web_login_code(db, otp2["code"], now=t0 + 60)
        assert ok_uid == uid
        replay_uid = await consume_web_login_code(db, otp2["code"], now=t0 + 65)
        assert replay_uid is None

        # Starter player owns #001 (FL, Lv4) and #004 (TE, Lv4) -> planner must recommend missing FL+TE hybrids!
        plan = await compute_smart_breeding_plan(db, catalog, uid)
        assert plan["owned_unique_count"] == 2
        assert plan["eligible_parents_count"] == 2
        assert len(plan["recommendations"]) >= 1
        rec0 = plan["recommendations"][0]
        assert rec0["target_id"] not in ("001", "004")
        assert {rec0["parent1_id"], rec0["parent2_id"]} == {"001", "004"}
        assert rec0["chance_pct"] > 0
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_web_portal_player_session_team_and_real_gacha_endpoints(tmp_path: Path):
    from bot.engine.web_companion_engine import issue_web_login_code

    db_path = tmp_path / "m15_web.db"
    db = await open_db(db_path)
    uid = 602
    try:
        await ensure_player(db, uid, "PortalTester")
        await apply_currency_delta(db, uid, "gems", 100, "test_seed")
        otp = await issue_web_login_code(db, uid)
        cur = await db.execute("SELECT dragon_uid FROM player_dragons WHERE user_id = ? ORDER BY species_id", (uid,))
        duids = [str(r["dragon_uid"]) for r in await cur.fetchall()]
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)

        # Unauthenticated /api/portal/me returns logged_in=False
        r0 = client.get("/api/portal/me")
        assert r0.status_code == 200
        assert r0.json()["logged_in"] is False

        # Login with OTP code -> sets dr_player_session cookie
        r_login = client.post("/api/portal/auth/otp", json={"code": otp["code"]})
        assert r_login.status_code == 200
        assert r_login.json()["ok"] is True
        client.headers.update({"Origin": "http://testserver", "X-CSRF-Token": client.cookies.get("dr_csrf", "")})

        # Authenticated /api/portal/me returns profile, dragons, breeding plan & team
        r_me = client.get("/api/portal/me")
        assert r_me.status_code == 200
        me = r_me.json()
        assert me["logged_in"] is True
        assert me["player"]["user_id"] == uid
        assert len(me["owned_species_ids"]) == 2
        assert len(me["breeding_plan"]["recommendations"]) >= 1

        # Update 3v3 team Slot 1 directly from Web
        r_team = client.post("/api/portal/me/team", json={"slot_1": duids[0], "slot_2": duids[1], "slot_3": ""})
        assert r_team.status_code == 200
        assert r_team.json()["ok"] is True

        # Real Mythic Chest Gacha deducts 80 Gems atomically & persists in DB
        r_gacha = client.post("/api/portal/me/real_gacha")
        assert r_gacha.status_code == 200
        gdata = r_gacha.json()
        assert gdata["ok"] is True
        assert gdata["gems_after"] == 50  # 30 starter + 100 seed - 80 cost

        # Verify DB balance matches
        db2 = await open_db(db_path)
        try:
            bal = await get_balances(db2, uid)
            assert bal["gems"] == 50
        finally:
            await db2.close()

        # Logout clears player cookie
        r_out = client.post("/api/portal/auth/logout")
        assert r_out.status_code == 200
        assert client.get("/api/portal/me").json()["logged_in"] is False
    finally:
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db


@pytest.mark.asyncio
async def test_web_smart_breeding_includes_under_lv4_and_direct_web_breed_syncs_with_discord(tmp_path: Path):
    import uuid
    from bot.engine.breeding_engine import get_breeding_and_hatchery_state
    from bot.engine.dragon_engine import list_player_dragons
    from bot.engine.web_companion_engine import compute_smart_breeding_plan, issue_web_login_code

    catalog = load_catalog(ROOT / "data", active_phase=1)
    db_path = tmp_path / "m19_web_breed.db"
    db = await open_db(db_path)
    uid = 709
    t0 = int(time.time())
    try:
        await ensure_player(db, uid, "WebBreeder", now=t0)
        await apply_currency_delta(db, uid, "gold", 100_000, "test_breed_gold", now=t0)
        # Seed a Lv.1 Sea Dragon (#002) and Lv.10 Ice Dragon (#006):
        # (#002 + #006 -> #020 Băng Hải Long, or #001 Lv4 + #002 Lv1 -> #016)
        u_sea = uuid.uuid4().hex
        await db.execute(
            "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, status, created_at) "
            "VALUES (?, ?, '002', 1, 0, 0, 'IDLE', ?)",
            (u_sea, uid, t0 + 1),
        )
        await db.commit()

        plan = await compute_smart_breeding_plan(db, catalog, uid, limit=30)
        # Must include Lv.1 #002 recommendations with can_breed=False & clear Lv.4 reason!
        under_lv4_recs = [
            r for r in plan["recommendations"]
            if "002" in (r["parent1_id"], r["parent2_id"])
        ]
        assert len(under_lv4_recs) >= 1
        assert all(r["can_breed"] is False for r in under_lv4_recs)
        assert any("Lv.4" in r["block_reason"] for r in under_lv4_recs)

        # Starter #001 (Lv.4) + #004 (Lv.4) recommendation MUST have can_breed=True!
        ready_rec = next(
            r for r in plan["recommendations"]
            if {r["parent1_id"], r["parent2_id"]} == {"001", "004"}
        )
        assert ready_rec["can_breed"] is True
        assert ready_rec["block_reason"] == ""
        otp = await issue_web_login_code(db, uid, now=t0 + 2)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        assert client.post("/api/portal/auth/otp", json={"code": otp["code"]}).status_code == 200
        client.headers.update({"Origin": "http://testserver", "X-CSRF-Token": client.cookies.get("dr_csrf", "")})

        # Portal HTML must NEVER use raw JSON.stringify(...) inside double-quoted onclick="..." attributes!
        html_portal = client.get("/portal").text
        assert "startWebBreedByIdx(" in html_portal
        assert 'onclick="startWebBreed(' not in html_portal

        # Trying to breed using Lv.1 #002 via API fails cleanly with 400
        bad = client.post(
            "/api/portal/me/breed",
            json={"parent1_uid": ready_rec["parent1_uid"], "parent2_uid": u_sea},
        )
        assert bad.status_code == 400
        assert "Lv.4" in bad.json()["error"]

        # Breeding ready #001 (Lv.4) + #004 (Lv.4) succeeds & locks Hang Lai
        ok = client.post(
            "/api/portal/me/breed",
            json={"parent1_uid": ready_rec["parent1_uid"], "parent2_uid": ready_rec["parent2_uid"]},
        )
        assert ok.status_code == 200
        bdata = ok.json()
        assert bdata["ok"] is True
        assert bdata["slot_index"] == 1
        assert "_hidden_species_id" not in bdata  # Mystery egg never leaked!

        # Verify Discord breeding state & Web /api/portal/me both show the running breeding slot & disabled recommendations
        me_after = client.get("/api/portal/me").json()
        assert len(me_after["breeding_state"]["breeding_slots"]) == 1
        assert me_after["breeding_state"]["breeding_slots"][0]["egg_sprite"].startswith("/assets/eggs/")
        assert me_after["breeding_state"]["breeding_slots"][0]["parent1_sprite"].startswith("/assets/dragons/")
        assert me_after["breeding_plan"]["free_breed_slots"] == 0
        assert all(r["can_breed"] is False for r in me_after["breeding_plan"]["recommendations"])

        # Complete full Web Sanctuary lifecycle: Speedup Breed -> Claim to Hatchery -> Speedup Hatch -> Hatch Dragon!
        bslot_id = me_after["breeding_state"]["breeding_slots"][0]["slot_id"]
        r_spb = client.post(f"/api/portal/me/breeding/{bslot_id}/speedup")
        assert r_spb.status_code == 200 and r_spb.json()["ok"] is True

        r_clm = client.post(f"/api/portal/me/breeding/{bslot_id}/claim")
        assert r_clm.status_code == 200 and r_clm.json()["ok"] is True
        hslot_id = r_clm.json()["hatch_slot_id"]

        me_mid = client.get("/api/portal/me").json()
        assert len(me_mid["breeding_state"]["breeding_slots"]) == 0
        assert len(me_mid["breeding_state"]["hatchery_slots"]) == 1
        assert me_mid["breeding_state"]["hatchery_slots"][0]["egg_sprite"].startswith("/assets/eggs/")

        r_sph = client.post(f"/api/portal/me/hatchery/{hslot_id}/speedup")
        assert r_sph.status_code == 200 and r_sph.json()["ok"] is True

        r_ht = client.post(f"/api/portal/me/hatchery/{hslot_id}/hatch")
        assert r_ht.status_code == 200
        hdata = r_ht.json()
        assert hdata["ok"] is True
        assert hdata["species_id"] in catalog.dragons
        assert hdata["sprite_lord"].endswith("/lord.webp")

        db2 = await open_db(db_path)
        try:
            d_state = await get_breeding_and_hatchery_state(db2, catalog, uid)
            assert len(d_state["breeding_slots"]) == 0
            assert len(d_state["hatchery_slots"]) == 0
            p_dragons = await list_player_dragons(db2, catalog, uid)
            assert len(p_dragons) == 4  # 2 starters + 1 seeded #002 + 1 freshly hatched!
            assert all(d["status"] == "IDLE" for d in p_dragons)
        finally:
            await db2.close()
    finally:
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db


def test_discord_dragon_element_filter():
    from bot.views.dragon_views import build_dragon_roster_embed, sort_and_filter_dragons

    catalog = load_catalog(ROOT / "data", active_phase=1)
    sample = [
        {
            "stable_id": 1, "dragon_uid": "d1", "species_id": "001", "name_vi": "Hỏa Long",
            "nickname": None, "rarity": "C", "elements": ["FL"], "level": 10, "stars": 0,
            "stage": "warrior", "is_shiny": False, "habitat_id": 1, "stats": {"hp": 500, "atk": 120, "spd": 50},
            "skill_levels": [1, 1, 1, 1],
        },
        {
            "stable_id": 2, "dragon_uid": "d2", "species_id": "002", "name_vi": "Thủy Long",
            "nickname": None, "rarity": "C", "elements": ["SE"], "level": 12, "stars": 0,
            "stage": "warrior", "is_shiny": False, "habitat_id": None, "stats": {"hp": 550, "atk": 110, "spd": 55},
            "skill_levels": [1, 1, 1, 1],
        },
        {
            "stable_id": 3, "dragon_uid": "d3", "species_id": "009", "name_vi": "Hỏa Thạch Long",
            "nickname": None, "rarity": "R", "elements": ["FL", "TE"], "level": 15, "stars": 1,
            "stage": "warrior", "is_shiny": False, "habitat_id": 1, "stats": {"hp": 800, "atk": 190, "spd": 60},
            "skill_levels": [1, 1, 1, 1],
        },
    ]

    fl_only = sort_and_filter_dragons(sample, sort_mode="id", filter_mode="all", element_filter="FL")
    assert [d["dragon_uid"] for d in fl_only] == ["d1", "d3"]

    se_storage = sort_and_filter_dragons(sample, sort_mode="id", filter_mode="storage", element_filter="SE")
    assert [d["dragon_uid"] for d in se_storage] == ["d2"]

    emb, items, _, _ = build_dragon_roster_embed(catalog, "Tester", fl_only, sample, {}, element_filter="FL")
    assert "Lửa" in emb.description
    assert len(items) == 2


def test_progression_cog_registers_web_command():
    from bot.cogs.combat_wild import CombatWildCog
    from bot.cogs.core_loop import CoreLoopCog
    from bot.cogs.exploration import ExplorationCog
    from bot.cogs.progression import ProgressionCog
    from bot.cogs.social_events import SocialEventsCog

    cmds = {c.name for c in ProgressionCog.__cog_app_commands__}
    assert "web" in cmds

    # Discord slash sync strictly rejects any command or parameter description > 100 chars
    for cog_cls in (CoreLoopCog, CombatWildCog, SocialEventsCog, ExplorationCog, ProgressionCog):
        for cmd in cog_cls.__cog_app_commands__:
            assert len(cmd.description) <= 100, f"/{cmd.name} description too long ({len(cmd.description)})"
            for param in cmd.parameters:
                assert len(param.description) <= 100, f"/{cmd.name}({param.name}) param description too long ({len(param.description)})"


@pytest.mark.asyncio
async def test_api_portal_me_handles_higher_phase_dragons_without_500(tmp_path: Path):
    import uuid
    from bot.engine.web_companion_engine import issue_web_login_code

    db_path = tmp_path / "m15_phase4_owned.db"
    db = await open_db(db_path)
    uid = 808
    t0 = int(time.time())
    try:
        await ensure_player(db, uid, "Phase4Owner", now=t0)
        # Seed Phase 4 dragon (#095) even when settings.active_phase defaults to 1
        await db.execute(
            "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, status, created_at) "
            "VALUES (?, ?, '095', 30, 2, 0, 'IDLE', ?)",
            (uuid.uuid4().hex, uid, t0 + 1),
        )
        await db.commit()
        otp = await issue_web_login_code(db, uid, now=t0 + 2)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        assert client.post("/api/portal/auth/otp", json={"code": otp["code"]}).status_code == 200
        r_me = client.get("/api/portal/me")
        assert r_me.status_code == 200
        me = r_me.json()
        assert me["logged_in"] is True
        assert "095" in me["owned_species_ids"]
        assert me["breeding_plan"]["owned_unique_count"] <= me["breeding_plan"]["total_catalog_count"]
    finally:
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db
