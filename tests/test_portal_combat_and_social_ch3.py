from __future__ import annotations

import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.dungeon_engine import WING_ORDER
from bot.engine.economy import apply_currency_delta, ensure_player
from bot.engine.race_engine import start_heroic_race
from bot.engine.web_companion_engine import issue_web_login_code
from web.app import app


@pytest.mark.asyncio
async def test_portal_combat_arena_dungeon_roguelike_boss_replay(tmp_path: Path):
    db_path = tmp_path / "ch3_combat.db"
    db = await open_db(db_path)
    uid = 820001
    ts = int(time.time())
    try:
        await ensure_player(db, uid, "ArenaChamp")
        await apply_currency_delta(db, uid, "gold", 100_000, "seed_gold")
        await apply_currency_delta(db, uid, "gems", 200, "seed_gems")
        # Boost starter dragons to Lv.25 so Dungeon & Roguelike Floor 1 win reliably
        await db.execute("UPDATE player_dragons SET level = 25 WHERE user_id = ?", (uid,))
        await db.execute(
            """
            INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
            VALUES (?, ?, '016', 25, 0, 0, NULL, 'IDLE', ?)
            """,
            (uuid.uuid4().hex, uid, ts),
        )
        await db.commit()
        otp = await issue_web_login_code(db, uid)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        assert client.get("/static/js/portal_combat.js").status_code == 200
        assert client.get("/static/js/portal_social.js").status_code == 200
        assert client.get("/api/portal/me/combat").status_code == 401

        assert client.post("/api/portal/auth/otp", json={"code": otp["code"]}).status_code == 200
        client.headers.update({"Origin": "http://testserver", "X-CSRF-Token": client.cookies.get("dr_csrf", "")})

        hub = client.get("/api/portal/me/combat").json()
        assert hub["ok"] is True
        assert len(hub["dungeons"]["wings"]) == len(WING_ORDER)

        # Arena auto-fix team, fight Bot with Battle Replay, and refill energy
        af = client.post("/api/portal/me/arena/auto_fix_team").json()
        assert af["ok"] is True

        f_res = client.post("/api/portal/me/arena/fight", json={"target_user_id": None}).json()
        assert f_res["ok"] is True
        assert f_res["replay"]["turns"] >= 1
        assert len(f_res["replay"]["frames"]) >= 1
        assert len(f_res["replay"]["p1_team"]) >= 1

        rf = client.post("/api/portal/me/arena/refill").json()
        assert rf["ok"] is True and rf["energy"] == rf["max_energy"]

        # Dungeon Stage 1 fight with Battle Replay
        wing_id = WING_ORDER[0]
        dg = client.post("/api/portal/me/dungeon/fight", json={"dungeon_id": wing_id}).json()
        assert dg["ok"] is True and dg["won"] is True
        assert dg["replay"]["turns"] >= 1

        # Roguelike Maze is temporarily locked (HTTP 423 + hub flag enabled=False)
        assert hub["roguelike"]["enabled"] is False
        for endpoint, payload in (
            ("/api/portal/me/roguelike/start", None),
            ("/api/portal/me/roguelike/fight", None),
            ("/api/portal/me/roguelike/pick_relic", {"relic_id": "fury_atk"}),
        ):
            r_locked = client.post(endpoint, json=payload) if payload is not None else client.post(endpoint)
            assert r_locked.status_code == 423
            rj = r_locked.json()
            assert rj["ok"] is False and rj["locked"] is True

        # World Boss attack with replay + claim clear reward when defeated
        wb = client.post("/api/portal/me/boss/attack").json()
        assert wb["ok"] is True and wb["damage_dealt"] > 0
        assert wb["replay"]["turns"] >= 1

        db_wb = await open_db(db_path)
        try:
            await db_wb.execute("UPDATE world_bosses SET status = 'DEFEATED', current_hp = 0")
            await db_wb.commit()
        finally:
            await db_wb.close()
        wb_cl = client.post("/api/portal/me/boss/claim_clear")
        assert wb_cl.status_code == 200
        wb_cl_j = wb_cl.json()
        assert wb_cl_j["ok"] is True and wb_cl_j["gold_reward"] > 0 and "Nhận quà hạ Boss" in wb_cl_j["message"]
    finally:
        app.state.db_path = old_db


@pytest.mark.asyncio
async def test_portal_social_alliance_race_quests_expedition_raid(tmp_path: Path):
    db_path = tmp_path / "ch3_social.db"
    db = await open_db(db_path)
    u1, u2 = 820002, 820003
    ts = int(time.time())
    try:
        await ensure_player(db, u1, "SocialLead")
        await ensure_player(db, u2, "NeighborRich")
        await apply_currency_delta(db, u1, "gems", 200, "seed_gems")
        await apply_currency_delta(db, u2, "food", 20_000, "seed_food_neighbor")
        await start_heroic_race(db, season_no=1, heroic_species_id="056", duration_days=10, now=ts)
        otp = await issue_web_login_code(db, u1)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        assert client.get("/api/portal/me/social").status_code == 401
        assert client.post("/api/portal/auth/otp", json={"code": otp["code"]}).status_code == 200
        client.headers.update({"Origin": "http://testserver", "X-CSRF-Token": client.cookies.get("dr_csrf", "")})

        soc = client.get("/api/portal/me/social").json()
        assert soc["ok"] is True
        assert soc["race"] is not None
        assert soc["race"]["max_lap"] == 10
        assert soc["race"]["qualify_lap"] == 4
        assert len(soc["alliance"]["factions"]) == 2
        assert len(soc["expeditions"]["zones"]) == 4

        # Join Alliance & Daily Check-in
        al = client.post("/api/portal/me/alliance/join", json={"alliance_id": "solar_vanguard"}).json()
        assert al["ok"] is True

        ck = client.post("/api/portal/me/quests/checkin").json()
        assert ck["ok"] is True and ck["streak_day"] == 1

        # Race Skip Node
        sk = client.post("/api/portal/me/race/skip").json()
        assert sk["ok"] is True and sk["gems_spent"] >= 1

        # Start Expedition -> fast-forward -> Claim
        ex_st = client.post("/api/portal/me/expeditions/start", json={"zone_id": "ember_ruins", "duration_h": 4}).json()
        assert ex_st["ok"] is True
        mid = ex_st["mission_id"]

        db_ff = await open_db(db_path)
        try:
            await db_ff.execute("UPDATE expedition_missions SET finish_at = ? WHERE mission_id = ?", (int(time.time()) - 5, mid))
            await db_ff.commit()
        finally:
            await db_ff.close()

        ex_cl = client.post("/api/portal/me/expeditions/claim", json={"mission_id": mid}).json()
        assert ex_cl["ok"] is True and len(ex_cl["results"]) == 1

        # Raid Shield & Attempt Farm Raid on NeighborRich
        sh = client.post("/api/portal/me/raid/shield").json()
        assert sh["ok"] is True

        rd = client.post("/api/portal/me/raid/attack", json={"target_id": u2}).json()
        assert rd["ok"] is True and rd["outcome"] in ("SUCCESS", "CAUGHT")
    finally:
        app.state.db_path = old_db


@pytest.mark.asyncio
async def test_portal_arena_bot_no_elo_or_race_but_pvp_counts(tmp_path: Path):
    """Bot Arena never awards ELO or Heroic Race win_arena progress; real PvP counts for both."""
    from bot.engine.race_engine import get_race_leaderboard

    db_path = tmp_path / "arena_bot_vs_pvp.db"
    db = await open_db(db_path)
    p1, p2 = 820101, 820102
    ts = int(time.time())
    try:
        await ensure_player(db, p1, "HeroP1", now=ts)
        await ensure_player(db, p2, "RivalP2", now=ts)
        # Boost P1 starter dragons ('001'/'004', legal in ALL weekly rules!) to Lv.40 5★ + Max Tempering (without seeding dragon_ranks!) so P1 beats both Bot Arena and RivalP2 deterministically
        await db.execute("UPDATE player_dragons SET level = 40, stars = 5, shiny_awakened = 1 WHERE user_id = ?", (p1,))
        p1_uids = [r["dragon_uid"] for r in await (await db.execute("SELECT dragon_uid FROM player_dragons WHERE user_id = ?", (p1,))).fetchall()]
        for duid in p1_uids:
            await db.execute(
                "INSERT INTO dragon_tempering (dragon_uid, hp_lv, atk_lv, spd_lv, crit_lv, updated_at) VALUES (?, 20, 20, 20, 20, ?)",
                (duid, ts),
            )
        race = await start_heroic_race(db, season_no=1, heroic_species_id="056", duration_days=7, now=ts)
        # Advance P1 to Lap 1 Node 4 (win_arena task)
        await db.execute(
            "UPDATE race_progress SET lap = 1, node = 4, task_progress_json = '{\"count\":0}' WHERE race_id = ? AND user_id = ?",
            (race["race_id"], p1),
        )
        await db.commit()
        otp = await issue_web_login_code(db, p1)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        assert client.post("/api/portal/auth/otp", json={"code": otp["code"]}).status_code == 200
        client.headers.update({"Origin": "http://testserver", "X-CSRF-Token": client.cookies.get("dr_csrf", "")})
        assert client.post("/api/portal/me/arena/auto_fix_team").json()["ok"] is True

        # 1) Fight Bot Arena -> win -> NO ELO gain & NO Heroic Race progress!
        bot_res = client.post("/api/portal/me/arena/fight", json={"target_user_id": None}).json()
        assert bot_res["ok"] is True and bot_res["won"] is True
        assert bot_res["settled"]["is_pvp"] is False
        assert bot_res["settled"]["p1_elo_after"] == 1000
        assert "không tính ELO/Đua Rồng" in bot_res["message"]

        db_chk1 = await open_db(db_path)
        try:
            lb1 = await get_race_leaderboard(db_chk1, race["race_id"])
            me1 = next(r for r in lb1 if r["user_id"] == p1)
            assert me1["lap"] == 1 and me1["node"] == 4 and me1["progress_count"] == 0
            # Bot Arena must NOT credit Dragon Combat Rank kills!
            rk1 = await (
                await db_chk1.execute(
                    "SELECT COALESCE(SUM(r.kills), 0) FROM dragon_ranks r JOIN player_dragons d ON d.dragon_uid = r.dragon_uid WHERE d.user_id = ?",
                    (p1,),
                )
            ).fetchone()
            assert int(rk1[0]) == 0
            # Reset inter-match cooldown before running the PvP match
            await db_chk1.execute("UPDATE arena_energy SET last_battle_at = 0 WHERE user_id = ?", (p1,))
            await db_chk1.commit()
        finally:
            await db_chk1.close()

        # 2) Fight real PvP RivalP2 -> win -> ELO gains, Dragon Rank kills credit, AND Heroic Race credits +1 win_arena!
        pvp_res = client.post("/api/portal/me/arena/fight", json={"target_user_id": str(p2)}).json()
        assert pvp_res["ok"] is True and pvp_res["won"] is True
        assert pvp_res["settled"]["is_pvp"] is True
        assert pvp_res["settled"]["p1_elo_after"] > 1000

        db_chk2 = await open_db(db_path)
        try:
            lb2 = await get_race_leaderboard(db_chk2, race["race_id"])
            me2 = next(r for r in lb2 if r["user_id"] == p1)
            assert me2["progress_count"] == 1
            rk2 = await (
                await db_chk2.execute(
                    "SELECT COALESCE(SUM(r.kills), 0) FROM dragon_ranks r JOIN player_dragons d ON d.dragon_uid = r.dragon_uid WHERE d.user_id = ?",
                    (p1,),
                )
            ).fetchone()
            assert int(rk2[0]) >= 1
        finally:
            await db_chk2.close()
    finally:
        app.state.db_path = old_db
