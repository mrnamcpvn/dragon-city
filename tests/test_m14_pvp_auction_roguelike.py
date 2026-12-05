from __future__ import annotations

from pathlib import Path

import pytest

from bot.db.schema import open_db
from bot.engine.catalog import load_catalog
from bot.engine.economy import apply_currency_delta, ensure_player, get_balances

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_live_duel_escrow_spectator_betting_zero_sum_and_cancel_refund(tmp_path: Path):
    from bot.engine.duel_engine import (
        accept_live_duel,
        cancel_live_duel,
        create_live_duel,
        place_spectator_bet,
        settle_live_duel,
    )

    db = await open_db(tmp_path / "m14_duel.db")
    try:
        p1, p2, spec1, spec2 = 101, 102, 103, 104
        for uid, name in ((p1, "Nam"), (p2, "Minh"), (spec1, "KhánGiả1"), (spec2, "KhánGiả2")):
            await ensure_player(db, uid, name)
            await apply_currency_delta(db, uid, "gold", 20_000, "test_seed")

        # Total gold across all 4 players BEFORE duel
        total_before = sum([(await get_balances(db, u))["gold"] for u in (p1, p2, spec1, spec2)])
        gems_before = {u: (await get_balances(db, u))["gems"] for u in (p1, p2, spec1, spec2)}

        # Create duel with 5,000 gold wager
        duel = await create_live_duel(db, p1, "Nam", p2, "Minh", wager_gold=5_000)
        duel_id = duel["duel_id"]

        # Spectators bet on opposite sides (3,000 on side 1, 7,000 on side 2 -> total pool 10,000)
        await place_spectator_bet(db, duel_id, spec1, "KhánGiả1", side=1, amount_gold=3_000)
        await place_spectator_bet(db, duel_id, spec2, "KhánGiả2", side=2, amount_gold=7_000)

        # Fighter cannot bet on own match
        with pytest.raises(ValueError, match="đấu thủ"):
            await place_spectator_bet(db, duel_id, p1, "Nam", side=1, amount_gold=1_000)

        # P2 accepts -> both wagers locked atomically
        await accept_live_duel(db, duel_id, p2)

        # Settle with Side 1 winning
        settled = await settle_live_duel(db, duel_id, winner_side=1)
        assert settled["winner_user_id"] == p1
        assert settled["wager_payout"] == 10_000
        assert settled["bet_payouts"][spec1] == 10_000

        # Idempotent settlement must not pay twice
        again = await settle_live_duel(db, duel_id, winner_side=1)
        assert again["already_settled"] is True

        # Strict Zero-Sum check: total gold across all 4 players MUST NOT increase (0 gold printed!)
        total_after = sum([(await get_balances(db, u))["gold"] for u in (p1, p2, spec1, spec2)])
        assert total_after == total_before
        for u in (p1, p2, spec1, spec2):
            assert (await get_balances(db, u))["gems"] == gems_before[u]

        # Test Cancel Refund: create a 2nd duel, place spectator bet, then cancel -> 100% refund
        spec1_gold_pre = (await get_balances(db, spec1))["gold"]
        d2 = await create_live_duel(db, p1, "Nam", p2, "Minh", wager_gold=2_000)
        await place_spectator_bet(db, d2["duel_id"], spec1, "KhánGiả1", side=2, amount_gold=2_000)
        assert (await get_balances(db, spec1))["gold"] == spec1_gold_pre - 2_000
        await cancel_live_duel(db, d2["duel_id"], reason="declined")
        assert (await get_balances(db, spec1))["gold"] == spec1_gold_pre
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_server_auction_bidding_outbid_refund_antisnipe_and_settle(tmp_path: Path):
    from bot.engine.auction_engine import (
        create_server_auction,
        get_active_auctions,
        place_auction_bid,
        settle_auction,
    )
    from bot.engine.perk_rank_engine import get_player_perks

    catalog = load_catalog(ROOT / "data", active_phase=4)
    db = await open_db(tmp_path / "m14_auction.db")
    try:
        admin_id, u1, u2 = 900, 201, 202
        for u, n in ((admin_id, "Admin"), (u1, "Bidder1"), (u2, "Bidder2")):
            await ensure_player(db, u, n)
            await apply_currency_delta(db, u, "gold", 50_000, "test_seed")

        u1_gold_0 = (await get_balances(db, u1))["gold"]
        u2_gold_0 = (await get_balances(db, u2))["gold"]

        t0 = 1_796_100_000
        auc = await create_server_auction(
            db,
            catalog,
            created_by=admin_id,
            reward_type="perk",
            reward_code="phoenix",
            reward_amount=1,
            start_price=5_000,
            min_increment=1_000,
            duration_sec=120,
            now=t0,
        )
        auc_id = auc["auction_id"]
        assert len(await get_active_auctions(db, now=t0)) == 1

        # Bidder 1 bids 5,000
        b1 = await place_auction_bid(db, auc_id, u1, "Bidder1", 5_000, now=t0 + 10)
        assert b1["current_bid"] == 5_000
        assert (await get_balances(db, u1))["gold"] == u1_gold_0 - 5_000

        # Bidder 2 snipes within last 10 seconds -> outbids at 6,500, Bidder 1 refunded 100%, anti-snipe extends +30s!
        b2 = await place_auction_bid(db, auc_id, u2, "Bidder2", 6_500, now=t0 + 112)
        assert b2["current_bid"] == 6_500
        assert b2["anti_snipe_extended"] is True
        assert b2["ends_at"] == t0 + 112 + 30
        assert (await get_balances(db, u1))["gold"] == u1_gold_0  # full instant refund!
        assert (await get_balances(db, u2))["gold"] == u2_gold_0 - 6_500

        # Bidder 2 raises own bid to 8,000 -> only delta 1,500 deducted
        await place_auction_bid(db, auc_id, u2, "Bidder2", 8_000, now=t0 + 120)
        assert (await get_balances(db, u2))["gold"] == u2_gold_0 - 8_000

        # Cannot settle before ends_at
        with pytest.raises(ValueError, match="chưa kết thúc"):
            await settle_auction(db, catalog, auc_id, now=t0 + 130)

        # Settle after ends_at -> Winner receives Phoenix Perk, Gold stays burned (sink), idempotent!
        res = await settle_auction(db, catalog, auc_id, now=t0 + 200)
        assert res["status"] == "SETTLED"
        assert res["winner_user_id"] == u2
        perks = await get_player_perks(db, u2)
        assert perks.get("phoenix", 0) == 1
        assert (await get_balances(db, u2))["gold"] == u2_gold_0 - 8_000

        again = await settle_auction(db, catalog, auc_id, now=t0 + 205)
        assert again["already_settled"] is True
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_roguelike_tower_persistent_hp_relics_rewards_and_zero_gems(tmp_path: Path):
    from bot.engine.roguelike_engine import (
        RELIC_SPECS,
        fight_roguelike_floor_auto,
        get_roguelike_leaderboard,
        get_roguelike_state,
        pick_roguelike_relic,
        start_roguelike_run,
    )

    catalog = load_catalog(ROOT / "data", active_phase=4)
    db = await open_db(tmp_path / "m14_rogue.db")
    try:
        uid = 301
        t0 = 1_796_100_000
        await ensure_player(db, uid, "TowerClimber", now=t0)
        # Boost starter dragons to Lv.30 so player clears early floors reliably
        await db.execute("UPDATE player_dragons SET level = 30, stars = 2 WHERE user_id = ?", (uid,))
        gems0 = (await get_balances(db, uid))["gems"]

        run = await start_roguelike_run(db, catalog, uid, now=t0)
        assert run["current_floor"] == 1
        assert run["status"] == "ACTIVE"
        assert len(run["team_hp"]) >= 2

        # Clear Floor 1 -> offers 3 Relic cards, grants Gold & Food (0 Gems!)
        f1 = await fight_roguelike_floor_auto(db, catalog, uid, now=t0 + 10)
        assert f1["won"] is True
        assert f1["floor_cleared"] == 1
        assert f1["gold_reward"] > 0 and f1["food_reward"] > 0
        assert len(f1["relic_choices"]) == 3
        assert all(rid in RELIC_SPECS for rid in f1["relic_choices"])

        # Cannot fight Floor 2 before picking a Relic
        with pytest.raises(ValueError, match="Thẻ Cổ Vật"):
            await fight_roguelike_floor_auto(db, catalog, uid, now=t0 + 15)

        # Pick first Relic -> advances to Floor 2 and persists relic
        picked = await pick_roguelike_relic(db, uid, f1["relic_choices"][0], now=t0 + 20)
        assert picked["current_floor"] == 2
        assert len(picked["relics"]) == 1

        # Fight Floor 2 -> climbs further & appears on weekly leaderboard
        f2 = await fight_roguelike_floor_auto(db, catalog, uid, now=t0 + 30)
        assert f2["won"] is True
        st = await get_roguelike_state(db, catalog, uid, now=t0 + 35)
        assert st["best_floor_this_week"] >= 2
        lb = await get_roguelike_leaderboard(db, now=t0 + 35)
        assert len(lb) == 1 and lb[0]["user_id"] == uid and lb[0]["best_floor"] >= 2

        # Strict Zero Free Gems guarantee
        assert (await get_balances(db, uid))["gems"] == gems0
    finally:
        await db.close()


def test_package_c_commands_registered_without_conflicts():
    from bot.cogs.combat_wild import CombatWildCog
    from bot.cogs.social_events import SocialEventsCog

    combat_cmds = {c.name for c in CombatWildCog.__cog_app_commands__}
    social_cmds = {c.name for c in SocialEventsCog.__cog_app_commands__}
    assert "thachdau" in combat_cmds
    assert "mecung" in combat_cmds
    assert "daugia" in social_cmds


@pytest.mark.asyncio
async def test_mecung_discord_command_and_view_locked(tmp_path: Path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from bot.cogs.combat_wild import CombatWildCog
    from bot.views.roguelike_views import RoguelikeTowerView

    fake_bot = SimpleNamespace(db=None, catalog=None)
    cog = CombatWildCog(fake_bot)
    inter = SimpleNamespace(
        user=SimpleNamespace(id=9991, display_name="Tester"),
        response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
    )
    await cog.cmd_roguelike.callback(cog, inter)
    inter.response.send_message.assert_awaited_once()
    msg_arg = inter.response.send_message.call_args.args[0]
    assert "tạm khóa" in msg_arg.lower()
    assert inter.response.send_message.call_args.kwargs.get("ephemeral") is True

    view = RoguelikeTowerView(
        fake_bot,
        9991,
        "Tester",
        {"status": "NONE", "pending_relics": [], "current_floor": 1},
        [],
    )
    inter_btn = SimpleNamespace(
        user=SimpleNamespace(id=9991),
        response=SimpleNamespace(send_message=AsyncMock()),
    )
    allowed = await view.interaction_check(inter_btn)
    assert allowed is False
    inter_btn.response.send_message.assert_awaited_once()
