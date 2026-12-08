from __future__ import annotations

import io
import random
import time
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from bot.db.schema import open_db
from bot.engine.catalog import load_catalog
from bot.engine.economy import ensure_player
from bot.engine.wild_spawn import (
    attempt_catch_wild,
    get_wild_user_attempt_state,
    issue_wild_user_challenge,
    mark_wild_spawn_sent,
    spawn_wild_dragon,
)
from bot.renderer.kinetic_captcha import (
    CANVAS_H,
    CANVAS_W,
    HEADER_H,
    KINETIC_MODE_NOISE,
    KINETIC_MODE_SEQ_FLASH,
    generate_kinetic_captcha_gif,
    render_kinetic_noise_frames,
    render_seq_flash_frames,
)


def test_kinetic_noise_gif_valid_and_camouflaged_on_static_and_xor() -> None:
    t0 = time.perf_counter()
    gif_bytes = generate_kinetic_captcha_gif("B8R4", KINETIC_MODE_NOISE, rng=random.Random(101))
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert gif_bytes[:6] in (b"GIF89a", b"GIF87a")
    assert len(gif_bytes) < 130_000, f"GIF too large for fast Discord delivery: {len(gif_bytes)} bytes"
    assert elapsed_ms < 500.0, f"GIF render too slow: {elapsed_ms:.1f}ms"

    with Image.open(io.BytesIO(gif_bytes)) as im:
        assert im.format == "GIF"
        assert im.size == (CANVAS_W, CANVAS_H)
        assert getattr(im, "is_animated", False) is True
        assert getattr(im, "n_frames", 1) == 20
        assert im.info.get("loop", -1) == 0

    # Verify static frame & naive frame-to-frame diff both hide glyphs statistically
    frames, durations, mask = render_kinetic_noise_frames("B8R4", rng=random.Random(101))
    assert len(frames) == len(durations) == 20
    field0 = frames[0].crop((0, HEADER_H, CANVAS_W, CANVAS_H)).convert("L")
    field1 = frames[1].crop((0, HEADER_H, CANVAS_W, CANVAS_H)).convert("L")
    xor_diff = ImageChops.difference(field0, field1)

    m_bytes = mask.tobytes()
    f0_bytes = field0.tobytes()
    dx_bytes = xor_diff.tobytes()

    fg_f0 = [f0_bytes[i] for i in range(len(m_bytes)) if m_bytes[i] > 128]
    bg_f0 = [f0_bytes[i] for i in range(len(m_bytes)) if m_bytes[i] <= 128]
    assert len(fg_f0) > 1500 and len(bg_f0) > 5000
    assert abs((sum(fg_f0) / len(fg_f0)) - (sum(bg_f0) / len(bg_f0))) < 25.0

    # Naive frame[0] ^ frame[1] must ALSO have matching change density inside & outside text
    fg_dx = [1 if dx_bytes[i] > 20 else 0 for i in range(len(m_bytes)) if m_bytes[i] > 128]
    bg_dx = [1 if dx_bytes[i] > 20 else 0 for i in range(len(m_bytes)) if m_bytes[i] <= 128]
    fg_chg = sum(fg_dx) / len(fg_dx)
    bg_chg = sum(bg_dx) / len(bg_dx)
    assert 0.15 < fg_chg < 0.85
    assert 0.15 < bg_chg < 0.85
    assert abs(fg_chg - bg_chg) < 0.25


def test_seq_flash_gif_valid_and_multi_frame() -> None:
    t0 = time.perf_counter()
    gif_bytes = generate_kinetic_captcha_gif("K7M4", KINETIC_MODE_SEQ_FLASH, rng=random.Random(202))
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert gif_bytes[:6] in (b"GIF89a", b"GIF87a")
    assert len(gif_bytes) < 130_000
    assert elapsed_ms < 500.0

    with Image.open(io.BytesIO(gif_bytes)) as im:
        assert im.format == "GIF"
        assert im.size == (CANVAS_W, CANVAS_H)
        assert getattr(im, "is_animated", False) is True
        # 4 chars * 3 frames + 3 transitions + 1 loop pause = 16 frames
        assert getattr(im, "n_frames", 1) == 16
        assert im.info.get("loop", -1) == 0

    frames, durations = render_seq_flash_frames("K7M4", rng=random.Random(202))
    assert len(frames) == len(durations) == 16


@pytest.mark.asyncio
async def test_per_user_ephemeral_challenge_isolation_antireroll_and_timing(tmp_path: Path) -> None:
    catalog = load_catalog(Path(__file__).resolve().parent.parent / "data")
    db = await open_db(tmp_path / "kinetic_test.db")
    try:
        for uid, name in ((1001, "Alice"), (1002, "Bob"), (1003, "FastClickBot"), (1004, "FastSubmitBot")):
            await ensure_player(db, uid, name)

        t0_ms = 1_700_000_000_000
        sp = await spawn_wild_dragon(db, catalog, channel_id=999, forced_rarity="C", now=t0_ms // 1000, rng=random.Random(5))
        await mark_wild_spawn_sent(db, sp["spawn_id"], sent_ms=t0_ms)

        # 1. Per-user challenge isolation + anti-reroll
        ch_a1 = await issue_wild_user_challenge(db, sp["spawn_id"], 1001, now_ms=t0_ms + 1200, rng=random.Random(11))
        ch_a2 = await issue_wild_user_challenge(db, sp["spawn_id"], 1001, now_ms=t0_ms + 2500, rng=random.Random(99))
        ch_b = await issue_wild_user_challenge(db, sp["spawn_id"], 1002, now_ms=t0_ms + 1300, rng=random.Random(22))

        assert ch_a1["status"] == "ISSUED" and ch_a1["reused"] is False
        assert ch_a2["status"] == "ISSUED" and ch_a2["reused"] is True
        assert ch_a2["code"] == ch_a1["code"]
        assert ch_a2["mode"] == ch_a1["mode"]
        assert ch_a2["issued_ms"] == t0_ms + 1200  # Original issue time preserved!
        assert ch_b["status"] == "ISSUED"
        assert ch_b["code"] != ch_a1["code"]

        # 2. Bob tries to steal Alice's code -> WRONG_CAPTCHA + locked out!
        res_b = await attempt_catch_wild(
            db, catalog, 1002, sp["spawn_id"], sp["answer_element"],
            captcha_input=ch_a1["code"], enforce_antibot=True,
            now_ms=t0_ms + 4000, clicked_at_ms=t0_ms + 1300, username="Bob",
        )
        assert res_b["status"] == "WRONG_CAPTCHA"
        att_b = await get_wild_user_attempt_state(db, sp["spawn_id"], 1002)
        assert att_b["locked"] is True

        # Re-requesting challenge after lockout is blocked
        ch_b_retry = await issue_wild_user_challenge(db, sp["spawn_id"], 1002, now_ms=t0_ms + 5000)
        assert ch_b_retry["status"] == "LOCKED_OUT"

        # 3. FastClickBot clicks element 200ms after spawn, then sleeps 4s before submitting -> still caught as FAST_CLICK!
        ch_c = await issue_wild_user_challenge(db, sp["spawn_id"], 1003, now_ms=t0_ms + 200, rng=random.Random(33))
        assert ch_c["status"] == "ISSUED"
        res_c = await attempt_catch_wild(
            db, catalog, 1003, sp["spawn_id"], sp["answer_element"],
            captcha_input=ch_c["code"], enforce_antibot=True,
            now_ms=t0_ms + 4200, clicked_at_ms=t0_ms + 3000, username="FastClickBot",
        )
        assert res_c["status"] == "TOO_FAST"
        assert res_c["reason_code"] == "FAST_CLICK"

        # 4. FastSubmitBot waits 1.2s to click element, then submits modal 150ms after GIF issued -> FAST_SUBMIT!
        ch_d = await issue_wild_user_challenge(db, sp["spawn_id"], 1004, now_ms=t0_ms + 1200, rng=random.Random(44))
        res_d = await attempt_catch_wild(
            db, catalog, 1004, sp["spawn_id"], sp["answer_element"],
            captcha_input=ch_d["code"], enforce_antibot=True,
            now_ms=t0_ms + 1350, clicked_at_ms=t0_ms + 1200, username="FastSubmitBot",
        )
        assert res_d["status"] == "TOO_FAST"
        assert res_d["reason_code"] == "FAST_SUBMIT"

        # 5. Alice submits her OWN code with natural human timing -> CAUGHT!
        res_a = await attempt_catch_wild(
            db, catalog, 1001, sp["spawn_id"], sp["answer_element"],
            captcha_input=ch_a1["code"].lower(), enforce_antibot=True,
            now_ms=t0_ms + 4500, clicked_at_ms=t0_ms + 1200, username="Alice",
        )
        assert res_a["status"] == "CAUGHT"
    finally:
        await db.close()
