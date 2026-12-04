from __future__ import annotations

import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.catalog import load_catalog
from bot.engine.dragon_engine import list_player_dragons
from bot.engine.economy import ensure_player
from bot.engine.team_engine import (
    auto_fill_all_squads_for_rule,
    get_player_squads,
    resolve_arena_bo3_squads,
    save_player_squads_bulk,
    set_squad_slot,
    swap_player_squads,
)
from bot.engine.web_companion_engine import issue_web_login_code
from web.app import app

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_3_squads_engine_crud_swap_and_pvp_order(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=4)
    db = await open_db(tmp_path / "bo3_squads.db")
    uid = 930001
    ts = int(time.time())
    try:
        await ensure_player(db, uid, "Tactician", now=ts)
        for sid in ("001", "002", "004", "006", "009", "010", "016"):
            await db.execute(
                """
                INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
                VALUES (?, ?, ?, 20, 1, 0, NULL, 'IDLE', ?)
                """,
                (uuid.uuid4().hex, uid, sid, ts),
            )
        await db.commit()

        dragons = await list_player_dragons(db, catalog, uid)
        assert len(dragons) == 9

        # Auto-fill distributes all 9 distinct dragons across 3 squads
        sq_info = await auto_fill_all_squads_for_rule(db, catalog, uid, RULES_BY_ID["open_masters"], now=ts)
        assert len(sq_info["assigned_map"]) == 9
        for i in (1, 2, 3):
            assert len(sq_info["squads"][i]["dragons"]) == 3

        sq1_before = [d["dragon_uid"] for d in sq_info["squads"][1]["dragons"]]
        sq2_before = [d["dragon_uid"] for d in sq_info["squads"][2]["dragons"]]

        # Swap Squad 1 (Trước) <-> Squad 2 (Giữa)
        swapped = await swap_player_squads(db, catalog, uid, 1, 2, now=ts + 1)
        assert [d["dragon_uid"] for d in swapped["squads"][1]["dragons"]] == sq2_before
        assert [d["dragon_uid"] for d in swapped["squads"][2]["dragons"]] == sq1_before

        # Moving an already-assigned dragon swaps positions cleanly (no duplicates!)
        res_move = await set_squad_slot(db, catalog, uid, 3, 1, sq2_before[0], now=ts + 2)
        assert res_move["swapped_from"] == (1, 1)
        assert len(res_move["squads"]["assigned_map"]) == 9

        # Reject duplicate across squads in bulk save
        with pytest.raises(ValueError):
            await save_player_squads_bulk(
                db, catalog, uid, {1: {1: sq1_before[0]}, 2: {1: sq1_before[0]}, 3: {}}, now=ts + 3
            )

        # Temporary per-match squad_order permutes without overwriting DB
        permuted = await resolve_arena_bo3_squads(
            db, catalog, uid, RULES_BY_ID["open_masters"], squad_order=[3, 1, 2]
        )
        cur_db = await get_player_squads(db, catalog, uid)
        assert [d["dragon_uid"] for d in permuted["squads"][0]] == [d["dragon_uid"] for d in cur_db["squads"][3]["dragons"]]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_web_portal_bo3_squads_and_fight_endpoints(tmp_path: Path):
    db_path = tmp_path / "web_bo3.db"
    db = await open_db(db_path)
    uid = 930002
    ts = int(time.time())
    try:
        await ensure_player(db, uid, "WebBo3Master", now=ts)
        for sid in ("001", "002", "004", "006", "009", "010", "016"):
            await db.execute(
                """
                INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
                VALUES (?, ?, ?, 25, 1, 0, NULL, 'IDLE', ?)
                """,
                (uuid.uuid4().hex, uid, sid, ts),
            )
        await db.commit()
        otp = await issue_web_login_code(db, uid)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        assert client.post("/api/portal/auth/otp", json={"code": otp["code"]}).status_code == 200
        client.headers.update({"Origin": "http://testserver", "X-CSRF-Token": client.cookies.get("dr_csrf", "")})

        # Auto-fill 3 squads via Web API
        af = client.post("/api/portal/me/arena/squads", json={"action": "auto_fill"}).json()
        assert af["ok"] is True
        assert len(af["squads"]) == 3
        assert sum(s["count"] for s in af["squads"]) == 9

        # Swap Trước <-> Giữa via Web API
        first_uid = af["squads"][0]["slots"][0]["dragon_uid"]
        second_uid = af["squads"][1]["slots"][0]["dragon_uid"]
        sw = client.post("/api/portal/me/arena/squads", json={"action": "swap", "squad_a": 1, "squad_b": 2}).json()
        assert sw["ok"] is True
        assert sw["squads"][0]["slots"][0]["dragon_uid"] == second_uid
        assert sw["squads"][1]["slots"][0]["dragon_uid"] == first_uid

        # Fight Bo3 with custom match squad_order [2, 1, 3]
        ft = client.post("/api/portal/me/arena/fight", json={"target_user_id": None, "squad_order": [2, 1, 3]}).json()
        assert ft["ok"] is True
        assert ft["replay"]["bo3"] is True
        assert ft["replay"]["p1_wins"] == 2 or ft["replay"]["p2_wins"] == 2
        assert len(ft["replay"]["rounds"]) in (2, 3)
        # First round in order [2, 1, 3] fielded squad 2 (whose lead uid is first_uid after swap)!
        assert ft["replay"]["rounds"][0]["replay"]["p1_team"][0]["uid"] == first_uid
    finally:
        app.state.db_path = old_db


@pytest.mark.asyncio
async def test_team_builder_view_uses_valid_discord_emojis(tmp_path: Path):
    from types import SimpleNamespace
    import discord
    from bot.engine.arena_rules import RULES_BY_ID
    from bot.engine.dragon_engine import list_player_dragons
    from bot.engine.team_engine import get_player_squads, get_player_team
    from bot.views.team_training_views import TeamBuilderView

    catalog = load_catalog(ROOT / "data", active_phase=1)
    rule = RULES_BY_ID["open_masters"]
    db = await open_db(tmp_path / "team_view.db")
    try:
        uid = 99901
        await ensure_player(db, uid, "ViewTester")
        dragons = await list_player_dragons(db, catalog, uid)
        team_info = await get_player_team(db, catalog, uid)
        squads_info = await get_player_squads(db, catalog, uid)
        fake_bot = SimpleNamespace(db=db, catalog=catalog)
        view = TeamBuilderView(fake_bot, uid, "ViewTester", dragons, team_info, rule, squads_info=squads_info)
        for item in view.children:
            if isinstance(item, discord.ui.Button) and item.emoji is not None:
                # Reject non-emoji BMP arrows like '⇄' (U+21C4) that Discord rejects with 50035 Invalid emoji
                name = str(item.emoji.name or "")
                assert name != "⇄", f"Invalid Discord button emoji: {name!r}"
                assert ord(name[0]) >= 0x2600, f"Suspicious non-emoji symbol on button: {name!r}"
    finally:
        await db.close()
