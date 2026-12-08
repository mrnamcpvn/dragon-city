from __future__ import annotations

import random
import secrets
import time
from typing import Any

import aiosqlite

from bot.engine.catalog import ElementCode, GameCatalog
from bot.renderer.kinetic_captcha import (
    KINETIC_MODE_NOISE,
    KINETIC_MODE_SEQ_FLASH,
    get_kinetic_mode_prompt_vi,
)

WILD_RARITY_WEIGHTS: dict[str, float] = {
    "C": 35.0,
    "R": 32.0,
    "VR": 18.0,
    "E": 11.0,
    "L": 4.0,
}

NORMAL_NET_CATCH_RATE: dict[str, float] = {
    "C": 1.00,
    "R": 1.00,
    "VR": 0.75,
    "E": 0.45,
    "L": 0.20,
}

WILD_SPAWN_MSG_THRESHOLD = 100
WILD_SPAWN_MIN_INTERVAL_SEC = 1800  # 30 phút
WILD_SPAWN_MAX_INTERVAL_SEC = 3600  # 60 phút (1 tiếng)

# Anti-Bot Wild Spawn Defense constants
CAPTCHA_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # excludes confusing 0/O/1/I
CAPTCHA_LENGTH = 4
MIN_HUMAN_REACTION_MS = 1500  # < 1.5s total (spawn -> modal submit) = bot
MIN_HUMAN_CLICK_MS = 550      # < 550ms (spawn -> element button click) = bot
MIN_HUMAN_TYPING_MS = 450     # < 450ms (button click -> modal submit) = bot
RETRY_COOLDOWN_MS = 2000      # 2s cooldown between normal-net retries after passing CAPTCHA

CHALLENGE_MODES: tuple[str, ...] = ("COLOR_FILTER", "MATH", "REVERSE", "DIRECT")
CHALLENGE_MODE_WEIGHTS: tuple[float, ...] = (35.0, 25.0, 25.0, 15.0)

# Per-user Ephemeral Kinetic Animated GIF CAPTCHA modes
KINETIC_CHALLENGE_MODES: tuple[str, ...] = (KINETIC_MODE_NOISE, KINETIC_MODE_SEQ_FLASH)
KINETIC_CHALLENGE_WEIGHTS: tuple[float, ...] = (55.0, 45.0)


def generate_wild_challenge(
    rng: random.Random | None = None,
    mode: str | None = None,
) -> dict[str, Any]:
    """
    Generate a dynamic in-image anti-bot challenge (human-fast, OCR-breaking, Vision-slowing):
      - COLOR_FILTER: 3 bright YELLOW target chars + 2 RED decoy chars interleaved -> answer = 3 yellow chars.
      - MATH: clean mental arithmetic inside image (e.g. '17 + 8 = ?') -> answer = '25'.
      - REVERSE: 4 distorted chars with in-image rule 'GÕ NGƯỢC PHẢI → TRÁI' -> answer = reversed string.
      - DIRECT: 4 distorted chars with in-image rule 'GÕ ĐÚNG 4 KÝ TỰ' -> answer = string.
    """
    rand = rng or random.SystemRandom()
    picked = mode if mode in CHALLENGE_MODES else rand.choices(CHALLENGE_MODES, weights=CHALLENGE_MODE_WEIGHTS, k=1)[0]

    if picked == "COLOR_FILTER":
        targets = [rand.choice(CAPTCHA_ALPHABET) for _ in range(3)]
        decoys = [rand.choice(CAPTCHA_ALPHABET) for _ in range(2)]
        slots = [("target", ch) for ch in targets] + [("decoy", ch) for ch in decoys]
        rand.shuffle(slots)
        answer = "".join(ch for role, ch in slots if role == "target")
        return {
            "mode": "COLOR_FILTER",
            "answer": answer,
            "prompt_vi": "CHỈ GÕ 3 CHỮ MÀU VÀNG",
            "glyphs": [{"ch": ch, "role": role} for role, ch in slots],
            "display_text": "".join(ch for _, ch in slots),
        }

    if picked == "MATH":
        op = rand.choice(("+", "-"))
        a = rand.randint(11, 29)
        b = rand.randint(3, 9)
        ans = a + b if op == "+" else a - b
        expr = f"{a} {op} {b} = ?"
        return {
            "mode": "MATH",
            "answer": str(ans),
            "prompt_vi": "TÍNH NHẨM KẾT QUẢ",
            "glyphs": [{"ch": ch, "role": "math"} for ch in expr],
            "display_text": expr,
        }

    if picked == "REVERSE":
        code = "".join(rand.choice(CAPTCHA_ALPHABET) for _ in range(CAPTCHA_LENGTH))
        # Avoid palindromes so reverse strictly differs from forward OCR
        while code == code[::-1]:
            code = "".join(rand.choice(CAPTCHA_ALPHABET) for _ in range(CAPTCHA_LENGTH))
        return {
            "mode": "REVERSE",
            "answer": code[::-1],
            "prompt_vi": "GÕ NGƯỢC PHẢI -> TRÁI",
            "glyphs": [{"ch": ch, "role": "normal"} for ch in code],
            "display_text": code,
        }

    code = "".join(rand.choice(CAPTCHA_ALPHABET) for _ in range(CAPTCHA_LENGTH))
    return {
        "mode": "DIRECT",
        "answer": code,
        "prompt_vi": "GÕ ĐÚNG 4 KÝ TỰ",
        "glyphs": [{"ch": ch, "role": "normal"} for ch in code],
        "display_text": code,
    }


async def record_wild_spawn_activity(
    db: aiosqlite.Connection,
    channel_id: int,
    now: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """
    Atomically track channel activity (human chat + slash commands) in SQLite so counts survive bot restarts.
    Triggers auto-spawn only when BOTH:
      1) msg_count >= WILD_SPAWN_MSG_THRESHOLD (100 messages), AND
      2) (now - last_spawn_ts) >= next_interval_sec (rolled once per cycle in [30m..60m]).
    """
    ts = int(now if now is not None else time.time())
    rand = rng or random.Random()

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT msg_count, last_spawn_ts, next_interval_sec FROM wild_spawn_tracker WHERE channel_id = ?",
            (channel_id,),
        )
        row = await cur.fetchone()
        if row is None:
            prev_cur = await db.execute(
                "SELECT COALESCE(MAX(spawned_at), 0) FROM wild_spawns WHERE channel_id = ?",
                (channel_id,),
            )
            last_ts = int((await prev_cur.fetchone())[0])
            interval = rand.randint(WILD_SPAWN_MIN_INTERVAL_SEC, WILD_SPAWN_MAX_INTERVAL_SEC)
            msg_count = 1
            await db.execute(
                """
                INSERT INTO wild_spawn_tracker (channel_id, msg_count, last_spawn_ts, next_interval_sec, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (channel_id, msg_count, last_ts, interval, ts),
            )
        else:
            msg_count = int(row["msg_count"]) + 1
            last_ts = int(row["last_spawn_ts"])
            interval = int(row["next_interval_sec"])

        elapsed = ts - last_ts
        should_spawn = (msg_count >= WILD_SPAWN_MSG_THRESHOLD) and (elapsed >= interval)
        if should_spawn:
            next_interval = rand.randint(WILD_SPAWN_MIN_INTERVAL_SEC, WILD_SPAWN_MAX_INTERVAL_SEC)
            await db.execute(
                """
                UPDATE wild_spawn_tracker
                SET msg_count = 0, last_spawn_ts = ?, next_interval_sec = ?, updated_at = ?
                WHERE channel_id = ?
                """,
                (ts, next_interval, ts, channel_id),
            )
            await db.execute("COMMIT")
            return {
                "should_spawn": True,
                "msg_count": 0,
                "threshold": WILD_SPAWN_MSG_THRESHOLD,
                "next_interval_sec": next_interval,
                "cooldown_left_sec": 0,
            }

        await db.execute(
            "UPDATE wild_spawn_tracker SET msg_count = ?, updated_at = ? WHERE channel_id = ?",
            (msg_count, ts, channel_id),
        )
        await db.execute("COMMIT")
        return {
            "should_spawn": False,
            "msg_count": msg_count,
            "threshold": WILD_SPAWN_MSG_THRESHOLD,
            "next_interval_sec": interval,
            "cooldown_left_sec": max(0, interval - elapsed),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def spawn_wild_dragon(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    channel_id: int,
    party_buff_active: bool = False,
    ttl_seconds: int = 300,
    now: int | None = None,
    rng: random.Random | None = None,
    forced_rarity: str | None = None,
) -> dict[str, Any]:
    """Spawn a mysterious wild dragon silhouette with 4 shuffled element choices & 4-char anti-bot CAPTCHA."""
    ts = int(now if now is not None else time.time())
    ts_ms = int(ts * 1000) if now is not None else int(time.time() * 1000)
    rand = rng or random.Random()

    by_rarity: dict[str, list] = {}
    for d in catalog.dragons.values():
        if d.rarity in WILD_RARITY_WEIGHTS:
            by_rarity.setdefault(d.rarity, []).append(d)

    if forced_rarity is not None:
        fr = forced_rarity.strip().upper()
        if fr not in WILD_RARITY_WEIGHTS or not by_rarity.get(fr):
            raise ValueError(f"Độ hiếm không hợp lệ cho Rồng Lạc: {forced_rarity} (chỉ hỗ trợ C, R, VR, E, L).")
        picked_rarity = fr
    else:
        available_rarities = [r for r in WILD_RARITY_WEIGHTS if by_rarity.get(r)]
        tier_weights = [
            WILD_RARITY_WEIGHTS[r] * (2.0 if party_buff_active and r in ("VR", "E", "L") else 1.0)
            for r in available_rarities
        ]
        picked_rarity = rand.choices(available_rarities, weights=tier_weights, k=1)[0]
    chosen = rand.choice(by_rarity[picked_rarity])
    base_shiny = float(catalog.breeding_config.get("shiny_base_chance", 1 / 64))
    is_shiny = rand.random() < (base_shiny * (2.0 if party_buff_active else 1.0))

    answer_el: ElementCode = chosen.primary_element
    other_els = [e for e in catalog.elements.keys() if e != answer_el and catalog.elements[e].unlock_phase <= 1]
    distractors = rand.sample(other_els, k=3)
    choices = [answer_el, *distractors]
    rand.shuffle(choices)

    challenge = generate_wild_challenge(rng=rand if rng is not None else None)
    captcha_code = str(challenge["answer"])
    expires_at = ts + ttl_seconds
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            """
            INSERT INTO wild_spawns (
                channel_id, species_id, is_shiny, answer_element, claimed_by,
                spawned_at, expires_at, captcha_code, spawned_at_ms
            )
            VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?)
            """,
            (channel_id, chosen.id, int(is_shiny), answer_el, ts, expires_at, captcha_code, ts_ms),
        )
        spawn_id = cur.lastrowid
        await db.execute("COMMIT")
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise

    return {
        "spawn_id": spawn_id,
        "channel_id": channel_id,
        "species_id": chosen.id,
        "name_vi": chosen.name_vi,
        "rarity": chosen.rarity,
        "is_shiny": is_shiny,
        "answer_element": answer_el,
        "choices": choices,
        "captcha_code": captcha_code,
        "challenge": challenge,
        "spawned_at_ms": ts_ms,
        "party_buff_active": party_buff_active,
        "expires_at": expires_at,
    }


async def mark_wild_spawn_sent(
    db: aiosqlite.Connection,
    spawn_id: int,
    sent_ms: int | None = None,
) -> None:
    """Record exact millisecond timestamp when Discord finished delivering the wild spawn message."""
    ms = int(sent_ms if sent_ms is not None else time.time() * 1000)
    await db.execute("BEGIN IMMEDIATE")
    try:
        await db.execute("UPDATE wild_spawns SET spawned_at_ms = ? WHERE spawn_id = ?", (ms, spawn_id))
        await db.execute("COMMIT")
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_wild_user_attempt_state(
    db: aiosqlite.Connection,
    spawn_id: int,
    user_id: int,
) -> dict[str, Any]:
    cur = await db.execute(
        """
        SELECT locked, verified, last_attempt_ms, attempts_count,
               challenge_code, challenge_mode, challenge_issued_ms
        FROM wild_spawn_attempts
        WHERE spawn_id = ? AND user_id = ?
        """,
        (spawn_id, user_id),
    )
    row = await cur.fetchone()
    if row is None:
        return {
            "locked": False,
            "verified": False,
            "last_attempt_ms": 0,
            "attempts_count": 0,
            "challenge_code": "",
            "challenge_mode": "",
            "challenge_issued_ms": 0,
        }
    return {
        "locked": bool(row["locked"]),
        "verified": bool(row["verified"]),
        "last_attempt_ms": int(row["last_attempt_ms"]),
        "attempts_count": int(row["attempts_count"]),
        "challenge_code": str(row["challenge_code"] or ""),
        "challenge_mode": str(row["challenge_mode"] or ""),
        "challenge_issued_ms": int(row["challenge_issued_ms"] or 0),
    }


async def issue_wild_user_challenge(
    db: aiosqlite.Connection,
    spawn_id: int,
    user_id: int,
    *,
    now_ms: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """
    Atomically issue (or return existing) unique per-user Kinetic GIF challenge for a wild spawn.
    - Prevents public on_message pre-solving (spawn image has no CAPTCHA).
    - Prevents answer sharing across accounts (each user_id receives a distinct 4-char code).
    - Prevents reroll farming (re-clicking returns the same code & original challenge_issued_ms).
    """
    cur_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    ts = cur_ms // 1000
    rand = rng or random.SystemRandom()

    await db.execute("BEGIN IMMEDIATE")
    try:
        s_cur = await db.execute("SELECT claimed_by, expires_at FROM wild_spawns WHERE spawn_id = ?", (spawn_id,))
        sp_row = await s_cur.fetchone()
        if sp_row is None:
            await db.execute("ROLLBACK")
            return {"status": "NOT_FOUND", "message": "Không tìm thấy Rồng Lạc này."}
        if sp_row["claimed_by"] is not None:
            await db.execute("ROLLBACK")
            return {
                "status": "ALREADY_CLAIMED",
                "message": "Chậm tay mất rồi! Rồng Lạc này đã bị người khác bắt.",
            }
        if ts > int(sp_row["expires_at"]):
            await db.execute("ROLLBACK")
            return {"status": "EXPIRED", "message": "Rồng Lạc đã bay mất vào mây rồi!"}

        gcur = await db.execute(
            "SELECT locked_until FROM harvest_guard_state WHERE user_id = ?",
            (user_id,),
        )
        grow = await gcur.fetchone()
        if grow and int(grow["locked_until"]) > ts:
            rem_min = max(1, (int(grow["locked_until"]) - ts + 59) // 60)
            await db.execute("ROLLBACK")
            return {
                "status": "LOCKED_OUT",
                "message": f"🚫 Tài khoản đang bị tạm khóa chống auto (còn **{rem_min} phút**) nên tạm thời không thể săn Rồng Lạc!",
            }

        acur = await db.execute(
            """
            SELECT locked, verified, challenge_code, challenge_mode, challenge_issued_ms
            FROM wild_spawn_attempts
            WHERE spawn_id = ? AND user_id = ?
            """,
            (spawn_id, user_id),
        )
        arow = await acur.fetchone()
        if arow is not None:
            if bool(arow["locked"]):
                await db.execute("ROLLBACK")
                return {
                    "status": "LOCKED_OUT",
                    "message": "🚫 Bạn đã đoán sai ở con Rồng Lạc này nên mất lượt rồi — chờ con tiếp theo nhé!",
                }
            if bool(arow["verified"]):
                await db.execute("ROLLBACK")
                return {"status": "ALREADY_VERIFIED"}
            existing_code = str(arow["challenge_code"] or "").strip().upper()
            if existing_code:
                existing_mode = str(arow["challenge_mode"] or KINETIC_MODE_NOISE)
                existing_issued = int(arow["challenge_issued_ms"] or cur_ms)
                await db.execute("COMMIT")
                return {
                    "status": "ISSUED",
                    "reused": True,
                    "code": existing_code,
                    "mode": existing_mode,
                    "issued_ms": existing_issued,
                    "prompt_vi": get_kinetic_mode_prompt_vi(existing_mode),
                }

        code = (
            "".join(rand.choice(CAPTCHA_ALPHABET) for _ in range(CAPTCHA_LENGTH))
            if rng is not None
            else "".join(secrets.choice(CAPTCHA_ALPHABET) for _ in range(CAPTCHA_LENGTH))
        )
        mode = rand.choices(KINETIC_CHALLENGE_MODES, weights=KINETIC_CHALLENGE_WEIGHTS, k=1)[0]

        await db.execute(
            """
            INSERT INTO wild_spawn_attempts (
                spawn_id, user_id, locked, verified, last_attempt_ms, attempts_count,
                challenge_code, challenge_mode, challenge_issued_ms
            )
            VALUES (?, ?, 0, 0, 0, 0, ?, ?, ?)
            ON CONFLICT(spawn_id, user_id) DO UPDATE SET
                challenge_code = CASE WHEN challenge_code = '' THEN excluded.challenge_code ELSE challenge_code END,
                challenge_mode = CASE WHEN challenge_mode = '' THEN excluded.challenge_mode ELSE challenge_mode END,
                challenge_issued_ms = CASE WHEN challenge_issued_ms = 0 THEN excluded.challenge_issued_ms ELSE challenge_issued_ms END
            """,
            (spawn_id, user_id, code, mode, cur_ms),
        )
        await db.execute("COMMIT")
        return {
            "status": "ISSUED",
            "reused": False,
            "code": code,
            "mode": mode,
            "issued_ms": cur_ms,
            "prompt_vi": get_kinetic_mode_prompt_vi(mode),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_wild_audit_logs(db: aiosqlite.Connection, limit: int = 30) -> list[dict[str, Any]]:
    cur = await db.execute(
        """
        SELECT audit_id, spawn_id, user_id, username, species_id, rarity, outcome,
               button_click_ms, typing_ms, reaction_ms, flagged_bot, created_at
        FROM wild_catch_audit
        ORDER BY audit_id DESC
        LIMIT ?
        """,
        (limit,),
    )
    return [dict(r) for r in await cur.fetchall()]


async def _log_wild_audit_in_tx(
    db: aiosqlite.Connection,
    *,
    spawn_id: int,
    user_id: int,
    username: str,
    species_id: str,
    rarity: str,
    outcome: str,
    reaction_ms: int,
    flagged_bot: int,
    ts: int,
    button_click_ms: int = 0,
    typing_ms: int = 0,
) -> None:
    await db.execute(
        """
        INSERT INTO wild_catch_audit (
            spawn_id, user_id, username, species_id, rarity, outcome,
            button_click_ms, typing_ms, reaction_ms, flagged_bot, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            spawn_id,
            user_id,
            username,
            species_id,
            rarity,
            outcome,
            int(button_click_ms),
            int(typing_ms),
            int(reaction_ms),
            int(flagged_bot),
            ts,
        ),
    )


async def _upsert_attempt_in_tx(
    db: aiosqlite.Connection,
    *,
    spawn_id: int,
    user_id: int,
    locked: int,
    verified: int,
    attempt_ms: int,
) -> None:
    await db.execute(
        """
        INSERT INTO wild_spawn_attempts (spawn_id, user_id, locked, verified, last_attempt_ms, attempts_count)
        VALUES (?, ?, ?, ?, ?, 1)
        ON CONFLICT(spawn_id, user_id) DO UPDATE SET
            locked = MAX(locked, excluded.locked),
            verified = MAX(verified, excluded.verified),
            last_attempt_ms = excluded.last_attempt_ms,
            attempts_count = attempts_count + 1
        """,
        (spawn_id, user_id, int(locked), int(verified), int(attempt_ms)),
    )


async def attempt_catch_wild(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    spawn_id: int,
    guessed_element: ElementCode,
    use_golden_net: bool = False,
    now: int | None = None,
    rng: random.Random | None = None,
    *,
    captcha_input: str | None = None,
    enforce_antibot: bool = False,
    now_ms: int | None = None,
    clicked_at_ms: int | None = None,
    username: str = "",
) -> dict[str, Any]:
    """
    Atomic catch attempt protected by BEGIN IMMEDIATE so concurrent clicks can NEVER double-claim.
    When `enforce_antibot=True` (live Discord flow):
      - 1-strike lockout on wrong element or wrong dynamic challenge answer.
      - Split timing telemetry (`button_click_ms` + `typing_ms` + total `reaction_ms`) defeats sleep-delayed bots.
      - Verified users who missed a Normal Net roll can retry with a 2s cooldown without re-typing CAPTCHA.
    """
    cur_ms = int(now_ms if now_ms is not None else (now * 1000 if now is not None else time.time() * 1000))
    ts = int(now if now is not None else cur_ms // 1000)
    rand = rng or random.Random()

    await db.execute("BEGIN IMMEDIATE")
    try:
        s_cur = await db.execute("SELECT * FROM wild_spawns WHERE spawn_id = ?", (spawn_id,))
        sp_row = await s_cur.fetchone()
        if sp_row is None:
            await db.execute("ROLLBACK")
            return {"status": "NOT_FOUND", "message": "Không tìm thấy Rồng Lạc này."}

        if sp_row["claimed_by"] is not None:
            await db.execute("ROLLBACK")
            return {
                "status": "ALREADY_CLAIMED",
                "claimed_by": int(sp_row["claimed_by"]),
                "message": "Chậm tay mất rồi! Rồng Lạc này đã bị người khác bắt.",
            }

        if ts > int(sp_row["expires_at"]):
            await db.execute("ROLLBACK")
            return {"status": "EXPIRED", "message": "Rồng Lạc đã bay mất vào mây rồi!"}

        species = catalog.dragons[sp_row["species_id"]]
        spawned_ms = int(sp_row["spawned_at_ms"] or (int(sp_row["spawned_at"]) * 1000))
        reaction_ms = max(0, cur_ms - spawned_ms)
        button_click_ms = max(0, int(clicked_at_ms) - spawned_ms) if clicked_at_ms is not None else 0
        typing_ms = max(0, cur_ms - int(clicked_at_ms)) if clicked_at_ms is not None else 0
        expected_code = str(sp_row["captcha_code"] or "").strip().upper()

        if enforce_antibot:
            gcur = await db.execute(
                "SELECT locked_until FROM harvest_guard_state WHERE user_id = ?",
                (user_id,),
            )
            grow = await gcur.fetchone()
            if grow and int(grow["locked_until"]) > ts:
                rem_min = max(1, (int(grow["locked_until"]) - ts + 59) // 60)
                await db.execute("ROLLBACK")
                return {
                    "status": "LOCKED_OUT",
                    "message": f"🚫 Tài khoản đang bị tạm khóa chống auto (còn **{rem_min} phút**) nên tạm thời không thể săn Rồng Lạc!",
                }

            acur = await db.execute(
                """
                SELECT locked, verified, last_attempt_ms,
                       challenge_code, challenge_mode, challenge_issued_ms
                FROM wild_spawn_attempts
                WHERE spawn_id = ? AND user_id = ?
                """,
                (spawn_id, user_id),
            )
            arow = await acur.fetchone()
            already_locked = bool(arow and arow["locked"])
            already_verified = bool(arow and arow["verified"])
            last_att_ms = int(arow["last_attempt_ms"]) if arow else 0
            user_challenge_code = str(arow["challenge_code"] or "").strip().upper() if arow else ""
            user_issued_ms = int(arow["challenge_issued_ms"] or 0) if arow else 0
            if user_challenge_code:
                expected_code = user_challenge_code
            if user_issued_ms > 0:
                button_click_ms = max(0, user_issued_ms - spawned_ms)
                typing_ms = max(0, cur_ms - user_issued_ms)
                effective_click_ms: int | None = user_issued_ms
            else:
                effective_click_ms = clicked_at_ms

            if already_locked:
                await db.execute("ROLLBACK")
                return {
                    "status": "LOCKED_OUT",
                    "message": "🚫 Bạn đã đoán sai ở con Rồng Lạc này nên mất lượt rồi — chờ con tiếp theo nhé!",
                }

            if already_verified:
                if (cur_ms - last_att_ms) < RETRY_COOLDOWN_MS:
                    await db.execute("ROLLBACK")
                    return {
                        "status": "RETRY_COOLDOWN",
                        "message": "⏳ Chờ 2 giây giữa mỗi lần tung lưới lại nhé!",
                    }
            else:
                # First-time verification checks: Split Speed Traps (Total / Click / Submit) -> Challenge -> Element
                fast_outcome: str | None = None
                if effective_click_ms is not None and button_click_ms < MIN_HUMAN_CLICK_MS:
                    fast_outcome = "FAST_CLICK"
                elif effective_click_ms is not None and typing_ms < MIN_HUMAN_TYPING_MS:
                    fast_outcome = "FAST_SUBMIT"
                elif reaction_ms < MIN_HUMAN_REACTION_MS:
                    fast_outcome = "TOO_FAST"

                if fast_outcome is not None:
                    await _upsert_attempt_in_tx(db, spawn_id=spawn_id, user_id=user_id, locked=1, verified=0, attempt_ms=cur_ms)
                    await _log_wild_audit_in_tx(
                        db,
                        spawn_id=spawn_id,
                        user_id=user_id,
                        username=username,
                        species_id=species.id,
                        rarity=species.rarity,
                        outcome=fast_outcome,
                        button_click_ms=button_click_ms,
                        typing_ms=typing_ms,
                        reaction_ms=reaction_ms,
                        flagged_bot=1,
                        ts=ts,
                    )
                    await db.execute("COMMIT")
                    return {
                        "status": "TOO_FAST",
                        "reason_code": fast_outcome,
                        "button_click_ms": button_click_ms,
                        "typing_ms": typing_ms,
                        "reaction_ms": reaction_ms,
                        "message": "⚡ Bạn thao tác quá vội làm Rồng Lạc giật mình né mất! Hãy chờ con tiếp theo nhé.",
                    }

                norm_input = "".join((captcha_input or "").strip().upper().split())
                if expected_code and norm_input != expected_code:
                    await _upsert_attempt_in_tx(db, spawn_id=spawn_id, user_id=user_id, locked=1, verified=0, attempt_ms=cur_ms)
                    await _log_wild_audit_in_tx(
                        db,
                        spawn_id=spawn_id,
                        user_id=user_id,
                        username=username,
                        species_id=species.id,
                        rarity=species.rarity,
                        outcome="WRONG_CAPTCHA",
                        button_click_ms=button_click_ms,
                        typing_ms=typing_ms,
                        reaction_ms=reaction_ms,
                        flagged_bot=0,
                        ts=ts,
                    )
                    await db.execute("COMMIT")
                    return {
                        "status": "WRONG_CAPTCHA",
                        "reaction_ms": reaction_ms,
                        "message": "❌ Sai đáp án thử thách trên ảnh! Bạn đã mất lượt bắt con Rồng Lạc này.",
                    }

        if guessed_element != sp_row["answer_element"]:
            if enforce_antibot:
                await _upsert_attempt_in_tx(db, spawn_id=spawn_id, user_id=user_id, locked=1, verified=0, attempt_ms=cur_ms)
                await _log_wild_audit_in_tx(
                    db,
                    spawn_id=spawn_id,
                    user_id=user_id,
                    username=username,
                    species_id=species.id,
                    rarity=species.rarity,
                    outcome="WRONG_ELEMENT",
                    button_click_ms=button_click_ms,
                    typing_ms=typing_ms,
                    reaction_ms=reaction_ms,
                    flagged_bot=0,
                    ts=ts,
                )
                await db.execute("COMMIT")
                return {
                    "status": "WRONG_ELEMENT",
                    "reaction_ms": reaction_ms,
                    "message": "❌ Sai nguyên tố rồi! Bạn đã mất lượt bắt con Rồng Lạc này — chờ con sau nhé.",
                }
            await db.execute("ROLLBACK")
            return {
                "status": "WRONG_ELEMENT",
                "message": "Sai nguyên tố rồi! Hãy nhìn kỹ màu hào quang gợi ý và thử lại.",
            }

        p_cur = await db.execute(
            "SELECT golden_nets, max_hatch_slots FROM players WHERE user_id = ?",
            (user_id,),
        )
        prow = await p_cur.fetchone()
        if prow is None:
            await db.execute("ROLLBACK")
            return {"status": "NO_PLAYER", "message": "Hãy dùng `/dao` để khởi tạo hòn đảo trước khi bắt rồng!"}

        if use_golden_net:
            if int(prow["golden_nets"]) < 1:
                await db.execute("ROLLBACK")
                return {"status": "NO_GOLDEN_NET", "message": "Bạn không còn Lưới Hoàng Kim trong túi!"}
            await db.execute(
                "UPDATE players SET golden_nets = golden_nets - 1, updated_at = ? WHERE user_id = ?",
                (ts, user_id),
            )

        if enforce_antibot:
            await _upsert_attempt_in_tx(db, spawn_id=spawn_id, user_id=user_id, locked=0, verified=1, attempt_ms=cur_ms)

        catch_prob = 1.0 if use_golden_net else NORMAL_NET_CATCH_RATE.get(species.rarity, 0.20)
        if rand.random() > catch_prob:
            # Missed normal net roll — verified player may retry after 2s cooldown without re-typing CAPTCHA
            await db.execute("COMMIT")
            return {
                "status": "ESCAPED_NET",
                "species_rarity": species.rarity,
                "reaction_ms": reaction_ms,
                "message": "🕸️ Lưới Thường trượt mất con Rồng Lạc bí ẩn! Chờ 2s bấm thử lại (không cần nhập lại mã) hoặc tung **✨ Lưới Hoàng Kim (100%)**!",
            }

        # Atomic claim guard
        upd = await db.execute(
            "UPDATE wild_spawns SET claimed_by = ?, reaction_ms = ? WHERE spawn_id = ? AND claimed_by IS NULL",
            (user_id, reaction_ms, spawn_id),
        )
        if upd.rowcount != 1:
            await db.execute("ROLLBACK")
            return {"status": "ALREADY_CLAIMED", "message": "Chậm tay 1 nhịp! Người khác vừa bắt mất."}

        if enforce_antibot:
            suspicious = (
                reaction_ms < 2000
                or (button_click_ms > 0 and button_click_ms < 750)
                or (typing_ms > 0 and typing_ms < 650)
            )
            await _log_wild_audit_in_tx(
                db,
                spawn_id=spawn_id,
                user_id=user_id,
                username=username,
                species_id=species.id,
                rarity=species.rarity,
                outcome="CAUGHT",
                button_click_ms=button_click_ms,
                typing_ms=typing_ms,
                reaction_ms=reaction_ms,
                flagged_bot=1 if suspicious else 0,
                ts=ts,
            )

        # Place egg into free Hatchery slot; if full, fallback cleanly to +40 Orbs so catch is never wasted!
        max_hatch = int(prow["max_hatch_slots"])
        h_cur = await db.execute(
            "SELECT slot_index FROM hatchery_slots WHERE user_id = ? AND claimed = 0",
            (user_id,),
        )
        used = {int(r[0]) for r in await h_cur.fetchall()}
        free_slot = next((i for i in range(1, max_hatch + 1) if i not in used), None)

        delivered_as = "EGG"
        hatch_slot_index = None
        orbs_granted = 0
        if free_slot is not None:
            hatch_sec = max(300, species.hatch_seconds // 2)
            await db.execute(
                """
                INSERT INTO hatchery_slots (user_id, slot_index, species_id, is_shiny, source, started_at, finish_at, claimed)
                VALUES (?, ?, ?, ?, 'WILD', ?, ?, 0)
                """,
                (user_id, free_slot, species.id, int(sp_row["is_shiny"]), ts, ts + hatch_sec),
            )
            hatch_slot_index = free_slot
        else:
            delivered_as = "ORBS"
            orbs_granted = 40
            await db.execute(
                """
                INSERT INTO player_orbs (user_id, species_id, amount) VALUES (?, ?, ?)
                ON CONFLICT(user_id, species_id) DO UPDATE SET amount = amount + excluded.amount
                """,
                (user_id, species.id, orbs_granted),
            )

        await db.execute("COMMIT")
        return {
            "status": "CAUGHT",
            "spawn_id": spawn_id,
            "species_id": species.id,
            "name_vi": species.name_vi,
            "rarity": species.rarity,
            "is_shiny": bool(sp_row["is_shiny"]),
            "used_golden_net": use_golden_net,
            "delivered_as": delivered_as,
            "hatch_slot_index": hatch_slot_index,
            "orbs_granted": orbs_granted,
            "reaction_ms": reaction_ms,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
