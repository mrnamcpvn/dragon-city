from __future__ import annotations

import random
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import create_battle, execute_battle_turn
from bot.engine.catalog import load_catalog
from bot.engine.economy import ensure_player
from bot.engine.web_companion_engine import issue_web_login_code
from web.app import app

ROOT = Path(__file__).resolve().parent.parent


def test_battle_engine_emits_structured_turn_events():
    catalog = load_catalog(ROOT / "data", active_phase=4)
    rule = RULES_BY_ID["open_masters"]
    p1 = [
        {"species_id": "001", "level": 35, "stars": 2},
        {"species_id": "002", "level": 30, "stars": 1},
        {"species_id": "004", "level": 30, "stars": 1},
    ]
    p2 = [
        {"species_id": "006", "level": 30, "stars": 1},
        {"species_id": "009", "level": 30, "stars": 1},
        {"species_id": "010", "level": 30, "stars": 1},
    ]
    state = create_battle(catalog, rule, "DuelistA", p1, "DuelistB", p2)
    rng = random.Random(42)

    # Turn 1: explicit skill cast
    sk_id = state.active_unit(1).available_skills()[0]
    execute_battle_turn(catalog, state, {"type": "skill", "skill_id": sk_id}, rng=rng)
    assert len(state.turn_events) >= 1
    atk_events = [e for e in state.turn_events if e["kind"] == "attack"]
    assert len(atk_events) >= 1
    first_atk = atk_events[0]
    for req_key in ("atk_side", "def_side", "skill_id", "skill_name", "element", "element_color", "damage", "elem_mult", "def_hp_after"):
        assert req_key in first_atk

    # Turn 2: explicit swap
    execute_battle_turn(catalog, state, {"type": "swap", "slot_index": 1}, rng=rng)
    swap_events = [e for e in state.turn_events if e["kind"] == "swap" and e["side"] == 1]
    assert len(swap_events) == 1
    assert swap_events[0]["to_idx"] == 1


@pytest.mark.asyncio
async def test_interactive_card_battle_pvp_full_lifecycle_and_antihack(tmp_path: Path):
    db_path = tmp_path / "card_pvp.db"
    db = await open_db(db_path)
    p1, p2 = 950001, 950002
    ts = int(time.time())
    try:
        await ensure_player(db, p1, "CardMasterP1", now=ts)
        await ensure_player(db, p2, "RivalKnightP2", now=ts)
        for sid in ("001", "002", "004", "006", "009", "010", "016"):
            await db.execute(
                """
                INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
                VALUES (?, ?, ?, 35, 3, 0, NULL, 'IDLE', ?)
                """,
                (uuid.uuid4().hex, p1, sid, ts),
            )
            await db.execute(
                """
                INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
                VALUES (?, ?, ?, 20, 0, 0, NULL, 'IDLE', ?)
                """,
                (uuid.uuid4().hex, p2, sid, ts),
            )
        await db.commit()
        otp1 = await issue_web_login_code(db, p1)
        otp2 = await issue_web_login_code(db, p2)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        c1 = TestClient(app)
        c2 = TestClient(app)

        # Verify static card-battle assets & portal HTML integration
        assert c1.get("/static/css/card-battle.css").status_code == 200
        assert c1.get("/static/js/card_battle_vfx.js").status_code == 200
        assert c1.get("/static/js/card_battle_ui.js").status_code == 200
        portal_html = c1.get("/portal").text
        assert "card-battle.css" in portal_html
        assert "card_battle_vfx.js" in portal_html
        assert "card_battle_ui.js" in portal_html

        # Auth P1 & P2 and auto-fill squads
        assert c1.post("/api/portal/auth/otp", json={"code": otp1["code"]}).status_code == 200
        c1.headers.update({"Origin": "http://testserver", "X-CSRF-Token": c1.cookies.get("dr_csrf", "")})
        assert c2.post("/api/portal/auth/otp", json={"code": otp2["code"]}).status_code == 200
        c2.headers.update({"Origin": "http://testserver", "X-CSRF-Token": c2.cookies.get("dr_csrf", "")})
        assert c1.post("/api/portal/me/arena/squads", json={"action": "auto_fill"}).json()["ok"] is True
        assert c2.post("/api/portal/me/arena/squads", json={"action": "auto_fill"}).json()["ok"] is True

        # 1. Start Interactive PvP Card Battle against RivalKnightP2
        start = c1.post("/api/portal/me/arena/card_battle/start", json={"target_user_id": str(p2), "squad_order": [1, 2, 3]}).json()
        assert start["ok"] is True
        assert start["resumed"] is False
        board = start["board"]
        sid = board["session_id"]
        assert board["interactive"] is True
        assert board["p2_name"] == "RivalKnightP2"
        assert len(board["p1_team"]) == 3 and len(board["p2_team"]) == 3
        assert len(board["hand_skills"]) == 4
        assert board["enemy_intent"] is not None

        # 2. Active session query & double-start resume protection (no double energy charge!)
        act_chk = c1.get("/api/portal/me/arena/card_battle/active").json()
        assert act_chk["ok"] is True and act_chk["active"] is True and act_chk["board"]["session_id"] == sid
        hub = c1.get("/api/portal/me/combat").json()
        assert hub["arena"]["active_card_session"]["session_id"] == sid

        start_again = c1.post("/api/portal/me/arena/card_battle/start", json={"target_user_id": str(p2)}).json()
        assert start_again["ok"] is True and start_again["resumed"] is True
        assert start_again["board"]["session_id"] == sid

        # 3. Anti-cheat: P2 cannot hijack P1's card battle session!
        hijack = c2.post("/api/portal/me/arena/card_battle/act", json={"session_id": sid, "action": {"type": "auto_turn"}})
        assert hijack.status_code == 404

        # 4. Play a Skill Card
        avail_sk = next(s for s in board["hand_skills"] if s["unlocked"] and s["available"])
        turn1 = c1.post(
            "/api/portal/me/arena/card_battle/act",
            json={"session_id": sid, "action": {"type": "skill", "skill_id": avail_sk["id"]}},
        ).json()
        assert turn1["ok"] is True
        assert len(turn1["turn_events"]) >= 1
        assert any(e["kind"] == "attack" for e in turn1["turn_events"])

        # 5. Swap to an alive bench dragon (if match still ongoing and bench alive)
        cur_board = turn1["board"]
        if not turn1["finished"] and cur_board["swap_targets"]:
            target_slot = cur_board["swap_targets"][0]["slot_index"]
            turn2 = c1.post(
                "/api/portal/me/arena/card_battle/act",
                json={"session_id": sid, "action": {"type": "swap", "slot_index": target_slot}},
            ).json()
            assert turn2["ok"] is True
            assert any(e["kind"] == "swap" for e in turn2["turn_events"])
            cur_board = turn2["board"]

        # 6. Auto-finish remaining Bo3 match -> settles ELO & gold/food cleanly!
        if not cur_board["finished"]:
            fin = c1.post(
                "/api/portal/me/arena/card_battle/act",
                json={"session_id": sid, "action": {"type": "auto_match"}},
            ).json()
            assert fin["ok"] is True
            assert fin["finished"] is True
            assert fin["won"] is True
            assert fin["settled"]["is_pvp"] is True
            assert fin["settled"]["p1_elo_after"] > 1000
            assert fin["settled"]["gold_reward"] > 0

        # 7. Session cleared after settlement -> cannot act again
        after = c1.post(
            "/api/portal/me/arena/card_battle/act",
            json={"session_id": sid, "action": {"type": "auto_turn"}},
        )
        assert after.status_code == 404

        # 8. Quick auto Bo3 replay also carries rich structured events!
        db_rst = await open_db(db_path)
        try:
            await db_rst.execute("UPDATE arena_energy SET last_battle_at = 0 WHERE user_id = ?", (p1,))
            await db_rst.commit()
        finally:
            await db_rst.close()
        quick = c1.post("/api/portal/me/arena/fight", json={"target_user_id": None}).json()
        assert quick["ok"] is True
        first_frame = quick["replay"]["frames"][0]
        assert "events" in first_frame and len(first_frame["events"]) >= 1
        assert len(quick["replay"]["p1_team"][0]["skills"]) == 4

        # 9. Verify Phase 1/3/4/5 Pro UI assets, Match History & Public Player Profile API
        assert c1.get("/static/css/portal-pro-ui.css").status_code == 200
        assert c1.get("/static/js/portal_deck_builder.js").status_code == 200
        assert c1.get("/static/js/portal_live_pro.js").status_code == 200
        assert "portal-pro-ui.css" in portal_html
        assert "portal_deck_builder.js" in portal_html
        assert "portal_live_pro.js" in portal_html

        hub_after = c1.get("/api/portal/me/combat").json()
        assert len(hub_after["arena"]["match_history"]) >= 2
        assert "atk" in hub_after["arena"]["squad_dragons"][0]

        prof = c1.get(f"/api/portal/player/{p1}/profile").json()
        assert prof["ok"] is True
        assert prof["profile"]["username"] == "CardMasterP1"
        assert prof["profile"]["pvp_wins"] >= 1
        assert len(prof["profile"]["top_dragons"]) >= 3
        assert c1.get("/api/portal/player/999999999/profile").status_code == 404

        live = c1.get("/api/portal/live").json()
        assert any(pl.get("user_id_str") == str(p1) for pl in live["players"])
    finally:
        app.state.db_path = old_db
