from __future__ import annotations

import random
import secrets
import time
from typing import Any

import aiosqlite

from bot.engine.catalog import ElementCode, GameCatalog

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
MIN_HUMAN_REACTION_MS = 1500  # < 1.5s for viewing image + clicking + typing 4-char modal = bot
RETRY_COOLDOWN_MS = 2000      # 2s cooldown between normal-net retries after passing CAPTCHA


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

    captcha_code = "".join(secrets.choice(CAPTCHA_ALPHABET) for _ in range(CAPTCHA_LENGTH))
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
        "SELECT locked, verified, last_attempt_ms, attempts_count FROM wild_spawn_attempts WHERE spawn_id = ? AND user_id = ?",
        (spawn_id, user_id),
    )
    row = await cur.fetchone()
    if row is None:
        return {"locked": False, "verified": False, "last_attempt_ms": 0, "attempts_count": 0}
    return {
        "locked": bool(row["locked"]),
        "verified": bool(row["verified"]),
        "last_attempt_ms": int(row["last_attempt_ms"]),
        "attempts_count": int(row["attempts_count"]),
    }


async def get_wild_audit_logs(db: aiosqlite.Connection, limit: int = 30) -> list[dict[str, Any]]:
    cur = await db.execute(
        """
        SELECT audit_id, spawn_id, user_id, username, species_id, rarity, outcome, reaction_ms, flagged_bot, created_at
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
) -> None:
    await db.execute(
        """
        INSERT INTO wild_catch_audit (spawn_id, user_id, username, species_id, rarity, outcome, reaction_ms, flagged_bot, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (spawn_id, user_id, username, species_id, rarity, outcome, int(reaction_ms), int(flagged_bot), ts),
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
    username: str = "",
) -> dict[str, Any]:
    """
    Atomic catch attempt protected by BEGIN IMMEDIATE so concurrent clicks can NEVER double-claim.
    When `enforce_antibot=True` (live Discord flow):
      - 1-strike lockout on wrong element or wrong 4-char CAPTCHA (defeats 4-button spam tools).
      - Speed floor (< 1500ms) silently fails, locks user, and flags in `wild_catch_audit`.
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
        expected_code = str(sp_row["captcha_code"] or "").strip().upper()

        if enforce_antibot:
            acur = await db.execute(
                "SELECT locked, verified, last_attempt_ms FROM wild_spawn_attempts WHERE spawn_id = ? AND user_id = ?",
                (spawn_id, user_id),
            )
            arow = await acur.fetchone()
            already_locked = bool(arow and arow["locked"])
            already_verified = bool(arow and arow["verified"])
            last_att_ms = int(arow["last_attempt_ms"]) if arow else 0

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
                # First-time verification checks: Speed Trap -> CAPTCHA -> Element
                if reaction_ms < MIN_HUMAN_REACTION_MS:
                    await _upsert_attempt_in_tx(db, spawn_id=spawn_id, user_id=user_id, locked=1, verified=0, attempt_ms=cur_ms)
                    await _log_wild_audit_in_tx(
                        db,
                        spawn_id=spawn_id,
                        user_id=user_id,
                        username=username,
                        species_id=species.id,
                        rarity=species.rarity,
                        outcome="TOO_FAST",
                        reaction_ms=reaction_ms,
                        flagged_bot=1,
                        ts=ts,
                    )
                    await db.execute("COMMIT")
                    return {
                        "status": "TOO_FAST",
                        "reaction_ms": reaction_ms,
                        "message": "⚡ Bạn ném lưới quá vội làm Rồng Lạc giật mình né mất! Hãy chờ con tiếp theo nhé.",
                    }

                norm_input = (captcha_input or "").strip().upper()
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
                        reaction_ms=reaction_ms,
                        flagged_bot=0,
                        ts=ts,
                    )
                    await db.execute("COMMIT")
                    return {
                        "status": "WRONG_CAPTCHA",
                        "reaction_ms": reaction_ms,
                        "message": "❌ Sai mã 4 ký tự trên ảnh! Bạn đã mất lượt bắt con Rồng Lạc này.",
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
                "message": f"🕸️ Lưới Thường trượt mất con Rồng bậc **{species.rarity}**! Chờ 2s bấm thử lại (không cần nhập lại mã) hoặc tung **✨ Lưới Hoàng Kim (100%)**!",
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
            await _log_wild_audit_in_tx(
                db,
                spawn_id=spawn_id,
                user_id=user_id,
                username=username,
                species_id=species.id,
                rarity=species.rarity,
                outcome="CAUGHT",
                reaction_ms=reaction_ms,
                flagged_bot=1 if reaction_ms < 2000 else 0,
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
