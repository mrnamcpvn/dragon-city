from __future__ import annotations

import io
import random
from pathlib import Path

import pytest
from PIL import Image

from bot.db.schema import open_db
from bot.engine.catalog import load_catalog
from bot.engine.economy import ensure_player
from bot.engine.wild_spawn import (
    CAPTCHA_ALPHABET,
    MIN_HUMAN_REACTION_MS,
    attempt_catch_wild,
    get_wild_audit_logs,
    mark_wild_spawn_sent,
    spawn_wild_dragon,
)
from bot.renderer.card_renderer import CardRenderer
from bot.renderer.pool import RenderPool

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_wild_antibot_one_strike_lockout_captcha_and_speed_trap(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "m16_antibot.db")
    try:
        t0 = 1_796_300_000
        for uid, name in ((101, "SpamBot"), (102, "SpeedBot"), (103, "WrongCap"), (104, "HumanPlayer")):
            await ensure_player(db, uid, name, now=t0)
            await db.execute("UPDATE players SET golden_nets = 1 WHERE user_id = ?", (uid,))

        sp = await spawn_wild_dragon(db, catalog, channel_id=999, now=t0, rng=random.Random(11))
        code = sp["captcha_code"]
        assert 1 <= len(code) <= 4
        assert sp["challenge"]["answer"] == code
        sent_ms = t0 * 1000 + 200
        await mark_wild_spawn_sent(db, sp["spawn_id"], sent_ms=sent_ms)

        wrong_el = next(e for e in sp["choices"] if e != sp["answer_element"])

        # 1. SpamBot guesses wrong element -> LOCKED_OUT on second try even with right element & code!
        r1 = await attempt_catch_wild(
            db, catalog, 101, sp["spawn_id"], wrong_el,
            captcha_input=code, enforce_antibot=True, now_ms=sent_ms + 3000, username="SpamBot",
        )
        assert r1["status"] == "WRONG_ELEMENT"
        r1_retry = await attempt_catch_wild(
            db, catalog, 101, sp["spawn_id"], sp["answer_element"],
            captcha_input=code, enforce_antibot=True, now_ms=sent_ms + 4000, username="SpamBot",
        )
        assert r1_retry["status"] == "LOCKED_OUT"

        # 2. SpeedBot answers in 600ms (< MIN_HUMAN_REACTION_MS) -> TOO_FAST, locked & flagged_bot=1!
        r2 = await attempt_catch_wild(
            db, catalog, 102, sp["spawn_id"], sp["answer_element"],
            captcha_input=code, enforce_antibot=True, now_ms=sent_ms + 600, username="SpeedBot",
        )
        assert r2["status"] == "TOO_FAST"
        assert r2["reaction_ms"] == 600

        # 3. WrongCap submits wrong 4-char CAPTCHA -> WRONG_CAPTCHA & locked out!
        r3 = await attempt_catch_wild(
            db, catalog, 103, sp["spawn_id"], sp["answer_element"],
            captcha_input="ZZZZ" if code != "ZZZZ" else "AAAA",
            enforce_antibot=True, now_ms=sent_ms + 3500, username="WrongCap",
        )
        assert r3["status"] == "WRONG_CAPTCHA"
        r3_retry = await attempt_catch_wild(
            db, catalog, 103, sp["spawn_id"], sp["answer_element"],
            captcha_input=code, enforce_antibot=True, now_ms=sent_ms + 5000, username="WrongCap",
        )
        assert r3_retry["status"] == "LOCKED_OUT"

        # 4. HumanPlayer submits right element + right code (case-insensitive) at 4.2s -> CAUGHT!
        r4 = await attempt_catch_wild(
            db, catalog, 104, sp["spawn_id"], sp["answer_element"],
            use_golden_net=True, captcha_input=code.lower(),
            enforce_antibot=True, now_ms=sent_ms + 4200, username="HumanPlayer",
        )
        assert r4["status"] == "CAUGHT"
        assert r4["reaction_ms"] == 4200

        # Verify Admin Audit logs captured SpeedBot flagged_bot=1 and HumanPlayer CAUGHT!
        logs = await get_wild_audit_logs(db, limit=10)
        assert any(l["username"] == "SpeedBot" and l["flagged_bot"] == 1 and l["outcome"] == "TOO_FAST" for l in logs)
        assert any(l["username"] == "HumanPlayer" and l["flagged_bot"] == 0 and l["outcome"] == "CAUGHT" and l["reaction_ms"] == 4200 for l in logs)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_wild_verified_normal_net_miss_allows_cooldown_retry_without_lockout(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "m16_retry.db")
    try:
        t0 = 1_796_300_000
        await ensure_player(db, 201, "LuckyHuman", now=t0)
        sp = await spawn_wild_dragon(db, catalog, channel_id=999, forced_rarity="L", now=t0, rng=random.Random(3))
        sent_ms = t0 * 1000
        await mark_wild_spawn_sent(db, sp["spawn_id"], sent_ms=sent_ms)

        # Force normal net miss (rng returning 0.99 > 0.20)
        class AlwaysMiss(random.Random):
            def random(self):
                return 0.99

        class AlwaysHit(random.Random):
            def random(self):
                return 0.01

        miss = await attempt_catch_wild(
            db, catalog, 201, sp["spawn_id"], sp["answer_element"],
            use_golden_net=False, captcha_input=sp["captcha_code"],
            enforce_antibot=True, now_ms=sent_ms + 3000, rng=AlwaysMiss(), username="LuckyHuman",
        )
        assert miss["status"] == "ESCAPED_NET"

        # Immediate retry within 500ms hits 2s retry cooldown
        too_soon = await attempt_catch_wild(
            db, catalog, 201, sp["spawn_id"], sp["answer_element"],
            use_golden_net=False, captcha_input=None,
            enforce_antibot=True, now_ms=sent_ms + 3500, rng=AlwaysHit(), username="LuckyHuman",
        )
        assert too_soon["status"] == "RETRY_COOLDOWN"

        # Retry after 2.5s succeeds without needing to re-enter CAPTCHA!
        ok = await attempt_catch_wild(
            db, catalog, 201, sp["spawn_id"], sp["answer_element"],
            use_golden_net=False, captcha_input=None,
            enforce_antibot=True, now_ms=sent_ms + 5600, rng=AlwaysHit(), username="LuckyHuman",
        )
        assert ok["status"] == "CAUGHT"
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_wild_spawn_render_has_neutral_border_and_captcha_image(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    pool = RenderPool(max_pages=1, default_format="webp")
    await pool.start()
    try:
        renderer = CardRenderer(pool, catalog, ROOT / "assets", tmp_path / "cache")
        img1 = await renderer.render_wild_spawn("001", captcha_code="K7M4")
        img2 = await renderer.render_wild_spawn("001", captcha_code="P9W2")
        assert img1 != img2
        with Image.open(io.BytesIO(img1)) as im:
            assert im.size == (880, 480)
            # Top border pixel must be neutral steel (not Flame orange #FF5722 / #FFAB91!)
            r, g, b = im.convert("RGB").getpixel((440, 1))
            assert r < 120, f"Expected neutral border color to defeat pixel bots, got RGB=({r},{g},{b})"

        # Wild spawn template must hide rarity text & color for suspense (never leak Legendary/Epic/Common!)
        tpl_html = renderer.env.get_template("wild_spawn.html").render(
            hint_el=catalog.elements["FL"].model_dump(),
            is_shiny=False,
            party_buff_active=False,
            silhouette_uri="",
            captcha_uri="",
            ring_dx=0,
            ring_dy=0,
            bg_x=50,
            bg_y=48,
        )
        assert "Bí Ẩn" in tpl_html
        assert "Huyền Thoại" not in tpl_html
        assert "(L)" not in tpl_html

        # Render all 4 dynamic challenge modes (COLOR_FILTER, MATH, REVERSE, DIRECT) cleanly!
        from bot.engine.wild_spawn import CHALLENGE_MODES, generate_wild_challenge

        for mode in CHALLENGE_MODES:
            ch = generate_wild_challenge(rng=random.Random(17), mode=mode)
            assert ch["mode"] == mode
            assert len(ch["answer"]) >= 1
            if mode == "COLOR_FILTER":
                assert len(ch["glyphs"]) == 5
                assert len(ch["answer"]) == 3
            elif mode == "REVERSE":
                assert ch["answer"] == ch["display_text"][::-1]
                assert ch["answer"] != ch["display_text"]
            elif mode == "MATH":
                assert ch["answer"].isdigit()
            img_mode = await renderer.render_wild_spawn("001", captcha_code=ch["answer"], challenge=ch)
            with Image.open(io.BytesIO(img_mode)) as im_m:
                assert im_m.size == (880, 480)
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_wild_split_timing_catches_sleep_bots_fast_click_and_fast_submit(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "m16_split_timing.db")
    t0 = 1_796_500_000
    sent_ms = t0 * 1000
    try:
        for uid, name in ((911, "FastClickBot"), (912, "FastSubmitBot"), (913, "RealHuman")):
            await ensure_player(db, uid, name, now=t0)

        sp = await spawn_wild_dragon(db, catalog, channel_id=777, forced_rarity="C", now=t0, rng=random.Random(11))
        await mark_wild_spawn_sent(db, sp["spawn_id"], sent_ms=sent_ms)
        ans_el = sp["answer_element"]
        code = sp["captcha_code"]

        # 1. Sleep-bot clicks element button in 250ms (< 550ms!), then sleeps 2250ms before submit (total 2500ms > 1500ms) -> CAUGHT AS FAST_CLICK!
        r_fc = await attempt_catch_wild(
            db, catalog, 911, sp["spawn_id"], ans_el,
            captcha_input=code, enforce_antibot=True,
            clicked_at_ms=sent_ms + 250, now_ms=sent_ms + 2500, username="FastClickBot",
        )
        assert r_fc["status"] == "TOO_FAST"
        assert r_fc["reason_code"] == "FAST_CLICK"
        assert r_fc["button_click_ms"] == 250
        assert r_fc["typing_ms"] == 2250

        # 2. Bot waits 1800ms to click button, then submits modal in 200ms (< 450ms!) -> CAUGHT AS FAST_SUBMIT!
        r_fs = await attempt_catch_wild(
            db, catalog, 912, sp["spawn_id"], ans_el,
            captcha_input=code, enforce_antibot=True,
            clicked_at_ms=sent_ms + 1800, now_ms=sent_ms + 2000, username="FastSubmitBot",
        )
        assert r_fs["status"] == "TOO_FAST"
        assert r_fs["reason_code"] == "FAST_SUBMIT"

        # 3. Real human clicks at 1100ms, solves & submits at 3200ms (typing 2100ms) -> CAUGHT cleanly with flagged_bot=0!
        r_ok = await attempt_catch_wild(
            db, catalog, 913, sp["spawn_id"], ans_el,
            captcha_input=code, enforce_antibot=True,
            clicked_at_ms=sent_ms + 1100, now_ms=sent_ms + 3200, username="RealHuman",
        )
        assert r_ok["status"] == "CAUGHT"

        logs = await get_wild_audit_logs(db, limit=10)
        by_user = {row["username"]: row for row in logs}
        assert by_user["FastClickBot"]["outcome"] == "FAST_CLICK"
        assert by_user["FastClickBot"]["flagged_bot"] == 1
        assert by_user["FastClickBot"]["button_click_ms"] == 250
        assert by_user["FastSubmitBot"]["outcome"] == "FAST_SUBMIT"
        assert by_user["FastSubmitBot"]["typing_ms"] == 200
        assert by_user["RealHuman"]["outcome"] == "CAUGHT"
        assert by_user["RealHuman"]["flagged_bot"] == 0
        assert by_user["RealHuman"]["button_click_ms"] == 1100
        assert by_user["RealHuman"]["typing_ms"] == 2100
    finally:
        await db.close()


def test_wild_captcha_modal_discord_field_length_limits():
    from bot.views.m2_views import _WildCatchCaptchaModal

    # Discord API strictly rejects Modal title > 45, TextInput label > 45, placeholder > 100
    assert 1 <= len(_WildCatchCaptchaModal.title) <= 45
    assert 1 <= len(_WildCatchCaptchaModal.code_input.label) <= 45
    assert len(_WildCatchCaptchaModal.code_input.placeholder or "") <= 100
