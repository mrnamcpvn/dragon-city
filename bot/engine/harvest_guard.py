from __future__ import annotations

import random
import time
from typing import Any

import aiosqlite

from bot.engine.wild_spawn import (
    CAPTCHA_ALPHABET,
    CAPTCHA_LENGTH,
    KINETIC_CHALLENGE_MODES,
    KINETIC_CHALLENGE_WEIGHTS,
)
from bot.renderer.kinetic_captcha import get_kinetic_mode_prompt_vi

# Anti-bot thresholds for gold/food harvesting & crop planting
MIN_VIEW_CLICK_MS = 500        # Clicking harvest/plant < 500ms after view render = Electron/DOM script
MIN_CAPTCHA_SUBMIT_MS = 900    # Submitting CAPTCHA modal < 900ms after challenge prompt = bot
CHALLENGE_TTL_SEC = 180        # 3 minutes to solve pending challenge
MAX_FAILED_STREAK = 3          # 3 failed/too-fast CAPTCHAs -> temporary lockout
LOCKOUT_DURATION_SEC = 1800    # 30 minutes lockout
SUSPICION_CAPTCHA_THRESHOLD = 40
PERIODIC_CAPTCHA_ACTIONS = 20  # Soft periodic verification after N harvests/plants
ROBOTIC_MIN_INTERVAL_SEC = 60  # Inspect intervals >= 1m for timer-loop regularity
ROBOTIC_INTERVAL_SPREAD_SEC = 12
NO_SLEEP_DISTINCT_HOURS_24H = 18
HIGH_FREQ_24H_ACTIONS = 48
HUMAN_BREAK_DECAY_SEC = 6 * 3600
CAPTCHA_PASS_DECAY = 35
GRACE_ACTIONS_AFTER_CAPTCHA = 4


async def _ensure_guard_row(db: aiosqlite.Connection, user_id: int, ts: int) -> dict[str, Any]:
    cur = await db.execute("SELECT * FROM harvest_guard_state WHERE user_id = ?", (user_id,))
    row = await cur.fetchone()
    if row is not None:
        return dict(row)
    await db.execute(
        """
        INSERT INTO harvest_guard_state (user_id, updated_at)
        VALUES (?, ?)
        """,
        (user_id, ts),
    )
    cur2 = await db.execute("SELECT * FROM harvest_guard_state WHERE user_id = ?", (user_id,))
    return dict(await cur2.fetchone())


async def _log_harvest_audit_in_tx(
    db: aiosqlite.Connection,
    *,
    user_id: int,
    username: str,
    action: str,
    source: str,
    outcome: str,
    reaction_ms: int,
    interval_sec: int,
    suspicion_score: int,
    flagged_bot: int,
    reason: str,
    ts: int,
) -> None:
    await db.execute(
        """
        INSERT INTO harvest_audit (
            user_id, username, action, source, outcome, reaction_ms,
            interval_sec, suspicion_score, flagged_bot, reason, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            username,
            action,
            source,
            outcome,
            int(reaction_ms),
            int(interval_sec),
            int(suspicion_score),
            int(flagged_bot),
            reason,
            ts,
        ),
    )


async def _detect_behavioral_signals(
    db: aiosqlite.Connection,
    *,
    user_id: int,
    action: str,
    ts: int,
    last_verified_at: int,
) -> tuple[int, list[str], int]:
    """Inspect 24h activity density and same-action timer regularity."""
    delta_score = 0
    reasons: list[str] = []
    flagged = 0

    window_start = max(ts - 86400, last_verified_at + 1)
    h_cur = await db.execute(
        """
        SELECT created_at FROM harvest_audit
        WHERE user_id = ? AND outcome = 'OK' AND created_at >= ?
        ORDER BY audit_id DESC
        """,
        (user_id, window_start),
    )
    rows_24h = await h_cur.fetchall()
    distinct_hours = {int(r["created_at"]) // 3600 for r in rows_24h}
    distinct_hours.add(ts // 3600)
    if len(distinct_hours) >= NO_SLEEP_DISTINCT_HOURS_24H:
        delta_score += 30
        reasons.append("NO_SLEEP_24H")
        flagged = 1
    if len(rows_24h) + 1 >= HIGH_FREQ_24H_ACTIONS:
        delta_score += 20
        reasons.append("HIGH_FREQ_24H")

    s_cur = await db.execute(
        """
        SELECT created_at FROM harvest_audit
        WHERE user_id = ? AND action = ? AND outcome = 'OK' AND created_at > ?
        ORDER BY audit_id DESC
        LIMIT 5
        """,
        (user_id, action, last_verified_at),
    )
    same_ts = [ts] + [int(r["created_at"]) for r in await s_cur.fetchall()]
    intervals = [
        same_ts[i] - same_ts[i + 1]
        for i in range(len(same_ts) - 1)
        if (same_ts[i] - same_ts[i + 1]) >= ROBOTIC_MIN_INTERVAL_SEC
    ]
    if len(intervals) >= 4:
        recent4 = intervals[:4]
        if (max(recent4) - min(recent4)) <= ROBOTIC_INTERVAL_SPREAD_SEC:
            delta_score += 40
            reasons.append("ROBOTIC_INTERVAL")
            flagged = 1

    # Rapid sub-second cross-action sequence (e.g., harvest_food -> plant_crop -> collect_gold in <=1s)
    r_cur = await db.execute(
        """
        SELECT action, created_at FROM harvest_audit
        WHERE user_id = ? AND outcome = 'OK' AND created_at >= ?
        ORDER BY audit_id DESC
        LIMIT 8
        """,
        (user_id, max(ts - 600, last_verified_at + 1)),
    )
    seq_rows = [(action, ts)] + [(str(r["action"]), int(r["created_at"])) for r in await r_cur.fetchall()]
    rapid_transitions = sum(
        1
        for i in range(len(seq_rows) - 1)
        if seq_rows[i][0] != seq_rows[i + 1][0] and (seq_rows[i][1] - seq_rows[i + 1][1]) <= 1
    )
    if rapid_transitions >= 2:
        delta_score += 25
        reasons.append("BOT_RAPID_SEQUENCE")
        flagged = 1

    return delta_score, reasons, flagged


async def check_and_record_harvest_action(
    db: aiosqlite.Connection,
    user_id: int,
    *,
    action: str,
    username: str = "",
    source: str = "discord",
    view_created_ms: int | None = None,
    now_ms: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """
    Evaluate behavioral anti-bot signals before executing gold/food harvest or crop planting.
    Returns:
      - {"status": "ALLOW", ...}
      - {"status": "NEED_CAPTCHA", "challenge": ..., "reasons": [...], ...}
      - {"status": "LOCKED_OUT", "locked_until": ..., "remaining_sec": ...}
    """
    cur_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    ts = cur_ms // 1000

    await db.execute("BEGIN IMMEDIATE")
    try:
        st = await _ensure_guard_row(db, user_id, ts)
        suspicion = int(st["suspicion_score"])
        actions_since = int(st["actions_since_captcha"])
        challenge_required = int(st["challenge_required"])
        last_action_at = int(st["last_action_at"])
        last_verified_at = int(st["last_verified_at"])
        locked_until = int(st["locked_until"])

        if locked_until > ts:
            rem = locked_until - ts
            await _log_harvest_audit_in_tx(
                db,
                user_id=user_id,
                username=username,
                action=action,
                source=source,
                outcome="LOCKED_OUT",
                reaction_ms=0,
                interval_sec=0,
                suspicion_score=suspicion,
                flagged_bot=1,
                reason="ACTIVE_LOCKOUT",
                ts=ts,
            )
            await db.execute("COMMIT")
            mins = max(1, (rem + 59) // 60)
            return {
                "status": "LOCKED_OUT",
                "locked_until": locked_until,
                "remaining_sec": rem,
                "message": f"🚫 Tài khoản đang tạm khóa thu hoạch **{mins} phút** do xác minh chống auto thất bại nhiều lần.",
            }

        if last_action_at > 0 and (ts - last_action_at) >= HUMAN_BREAK_DECAY_SEC:
            suspicion = max(0, suspicion - 15)

        interval_sec = max(0, ts - last_action_at) if last_action_at > 0 else 0
        reaction_ms = max(0, cur_ms - int(view_created_ms)) if view_created_ms is not None else 0

        reasons: list[str] = []
        flagged = 0

        if view_created_ms is not None and reaction_ms < MIN_VIEW_CLICK_MS:
            suspicion = min(100, suspicion + 35)
            challenge_required = 1
            flagged = 1
            reasons.append("FAST_CLICK")

        if actions_since >= GRACE_ACTIONS_AFTER_CAPTCHA:
            delta_s, sig_reasons, sig_flag = await _detect_behavioral_signals(
                db,
                user_id=user_id,
                action=action,
                ts=ts,
                last_verified_at=last_verified_at,
            )
            if delta_s > 0:
                suspicion = min(100, suspicion + delta_s)
                reasons.extend(sig_reasons)
                flagged = max(flagged, sig_flag)

        periodic_due = (actions_since + 1) >= PERIODIC_CAPTCHA_ACTIONS
        if periodic_due and not reasons:
            reasons.append("PERIODIC_CHECK")

        need_captcha = bool(challenge_required) or (suspicion >= SUSPICION_CAPTCHA_THRESHOLD) or periodic_due
        if need_captcha:
            if not reasons and st["pending_action"]:
                reasons.append("PENDING_CAPTCHA")
            rand = rng or random.SystemRandom()
            mode = rand.choices(KINETIC_CHALLENGE_MODES, weights=KINETIC_CHALLENGE_WEIGHTS, k=1)[0]
            code = "".join(rand.choice(CAPTCHA_ALPHABET) for _ in range(CAPTCHA_LENGTH))
            prompt_vi = get_kinetic_mode_prompt_vi(mode)
            challenge = {
                "kind": "KINETIC_GIF",
                "mode": mode,
                "answer": code,
                "prompt": prompt_vi,
                "prompt_vi": prompt_vi,
            }
            await db.execute(
                """
                UPDATE harvest_guard_state
                SET suspicion_score = ?,
                    challenge_required = 1,
                    pending_code = ?,
                    pending_action = ?,
                    pending_sent_ms = ?,
                    pending_expires_at = ?,
                    updated_at = ?
                WHERE user_id = ?
                """,
                (suspicion, code, action, cur_ms, ts + CHALLENGE_TTL_SEC, ts, user_id),
            )
            await _log_harvest_audit_in_tx(
                db,
                user_id=user_id,
                username=username,
                action=action,
                source=source,
                outcome="CAPTCHA_PROMPT",
                reaction_ms=reaction_ms,
                interval_sec=interval_sec,
                suspicion_score=suspicion,
                flagged_bot=flagged,
                reason=",".join(reasons),
                ts=ts,
            )
            await db.execute("COMMIT")
            return {
                "status": "NEED_CAPTCHA",
                "challenge": challenge,
                "suspicion_score": suspicion,
                "reasons": reasons,
                "reaction_ms": reaction_ms,
            }

        await db.execute(
            """
            UPDATE harvest_guard_state
            SET suspicion_score = ?,
                actions_since_captcha = ?,
                last_action_at = ?,
                last_action_type = ?,
                updated_at = ?
            WHERE user_id = ?
            """,
            (suspicion, actions_since + 1, ts, action, ts, user_id),
        )
        await _log_harvest_audit_in_tx(
            db,
            user_id=user_id,
            username=username,
            action=action,
            source=source,
            outcome="OK",
            reaction_ms=reaction_ms,
            interval_sec=interval_sec,
            suspicion_score=suspicion,
            flagged_bot=flagged,
            reason=",".join(reasons),
            ts=ts,
        )
        await db.execute("COMMIT")
        return {
            "status": "ALLOW",
            "suspicion_score": suspicion,
            "interval_sec": interval_sec,
            "reaction_ms": reaction_ms,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def verify_harvest_captcha(
    db: aiosqlite.Connection,
    user_id: int,
    answer_input: str | None,
    *,
    username: str = "",
    source: str = "discord",
    now_ms: int | None = None,
) -> dict[str, Any]:
    """Verify user's answer to a pending harvest anti-bot challenge."""
    cur_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    ts = cur_ms // 1000

    await db.execute("BEGIN IMMEDIATE")
    try:
        st = await _ensure_guard_row(db, user_id, ts)
        suspicion = int(st["suspicion_score"])
        failed_streak = int(st["failed_streak"])
        locked_until = int(st["locked_until"])
        pending_code = str(st["pending_code"] or "").strip().upper()
        pending_action = str(st["pending_action"] or "")
        pending_sent_ms = int(st["pending_sent_ms"])
        pending_expires_at = int(st["pending_expires_at"])

        if locked_until > ts:
            await db.execute("ROLLBACK")
            mins = max(1, (locked_until - ts + 59) // 60)
            return {
                "status": "LOCKED_OUT",
                "locked_until": locked_until,
                "message": f"🚫 Tài khoản đang tạm khóa thu hoạch **{mins} phút**.",
            }

        if not pending_code or ts > pending_expires_at:
            await db.execute("ROLLBACK")
            return {
                "status": "EXPIRED",
                "message": "⏳ Mã xác minh đã hết hạn — hãy bấm lại nút thu hoạch để nhận mã mới!",
            }

        typing_ms = max(0, cur_ms - pending_sent_ms)
        if typing_ms < MIN_CAPTCHA_SUBMIT_MS:
            failed_streak += 1
            suspicion = min(100, suspicion + 40)
            locked_now = failed_streak >= MAX_FAILED_STREAK
            new_locked_until = ts + LOCKOUT_DURATION_SEC if locked_now else 0
            await db.execute(
                """
                UPDATE harvest_guard_state
                SET suspicion_score = ?,
                    failed_streak = ?,
                    locked_until = ?,
                    pending_code = '',
                    updated_at = ?
                WHERE user_id = ?
                """,
                (suspicion, 0 if locked_now else failed_streak, new_locked_until, ts, user_id),
            )
            await _log_harvest_audit_in_tx(
                db,
                user_id=user_id,
                username=username,
                action="captcha_verify",
                source=source,
                outcome="LOCKED_OUT" if locked_now else "FAST_SUBMIT",
                reaction_ms=typing_ms,
                interval_sec=0,
                suspicion_score=suspicion,
                flagged_bot=1,
                reason="FAST_CAPTCHA_SUBMIT",
                ts=ts,
            )
            await db.execute("COMMIT")
            if locked_now:
                return {
                    "status": "LOCKED_OUT",
                    "locked_until": new_locked_until,
                    "message": "🚫 Xác minh bất thường quá nhiều lần! Tạm khóa thu hoạch **30 phút**.",
                }
            return {
                "status": "FAST_SUBMIT",
                "typing_ms": typing_ms,
                "remaining_tries": MAX_FAILED_STREAK - failed_streak,
                "message": "⚡ Bạn gửi mã quá nhanh! Hãy bấm thu hoạch lại và đọc kỹ ảnh xác minh.",
            }

        norm_input = "".join((answer_input or "").strip().upper().split())
        if norm_input != pending_code:
            failed_streak += 1
            suspicion = min(100, suspicion + 15)
            locked_now = failed_streak >= MAX_FAILED_STREAK
            new_locked_until = ts + LOCKOUT_DURATION_SEC if locked_now else 0
            await db.execute(
                """
                UPDATE harvest_guard_state
                SET suspicion_score = ?,
                    failed_streak = ?,
                    locked_until = ?,
                    pending_code = '',
                    updated_at = ?
                WHERE user_id = ?
                """,
                (suspicion, 0 if locked_now else failed_streak, new_locked_until, ts, user_id),
            )
            await _log_harvest_audit_in_tx(
                db,
                user_id=user_id,
                username=username,
                action="captcha_verify",
                source=source,
                outcome="LOCKED_OUT" if locked_now else "WRONG_CAPTCHA",
                reaction_ms=typing_ms,
                interval_sec=0,
                suspicion_score=suspicion,
                flagged_bot=1 if locked_now else 0,
                reason="WRONG_ANSWER",
                ts=ts,
            )
            await db.execute("COMMIT")
            if locked_now:
                return {
                    "status": "LOCKED_OUT",
                    "locked_until": new_locked_until,
                    "message": "🚫 Nhập sai mã xác minh 3 lần liên tiếp! Tạm khóa thu hoạch **30 phút**.",
                }
            return {
                "status": "WRONG_CAPTCHA",
                "remaining_tries": MAX_FAILED_STREAK - failed_streak,
                "message": f"❌ Sai đáp án xác minh! Còn **{MAX_FAILED_STREAK - failed_streak}** lần thử trước khi bị khóa tạm 30 phút.",
            }

        new_suspicion = min(SUSPICION_CAPTCHA_THRESHOLD // 2, max(0, suspicion - CAPTCHA_PASS_DECAY))
        await db.execute(
            """
            UPDATE harvest_guard_state
            SET suspicion_score = ?,
                clean_streak = clean_streak + 1,
                actions_since_captcha = 0,
                challenge_required = 0,
                failed_streak = 0,
                pending_code = '',
                pending_action = '',
                last_verified_at = ?,
                last_action_at = ?,
                updated_at = ?
            WHERE user_id = ?
            """,
            (new_suspicion, ts, ts, ts, user_id),
        )
        await _log_harvest_audit_in_tx(
            db,
            user_id=user_id,
            username=username,
            action="captcha_verify",
            source=source,
            outcome="CAPTCHA_PASS",
            reaction_ms=typing_ms,
            interval_sec=0,
            suspicion_score=new_suspicion,
            flagged_bot=0,
            reason=pending_action,
            ts=ts,
        )
        await db.execute("COMMIT")
        return {
            "status": "PASS",
            "suspicion_score": new_suspicion,
            "pending_action": pending_action,
            "typing_ms": typing_ms,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_harvest_audit_logs(db: aiosqlite.Connection, limit: int = 40) -> list[dict[str, Any]]:
    cur = await db.execute(
        """
        SELECT a.audit_id, a.user_id, COALESCE(NULLIF(a.username, ''), p.username, '') AS username,
               a.action, a.source, a.outcome, a.reaction_ms, a.interval_sec,
               a.suspicion_score, a.flagged_bot, a.reason, a.created_at
        FROM harvest_audit a
        LEFT JOIN players p ON p.user_id = a.user_id
        ORDER BY a.audit_id DESC
        LIMIT ?
        """,
        (limit,),
    )
    return [dict(r) for r in await cur.fetchall()]


LOCK_MODE_MINUTES: dict[str, int] = {
    "lock_30m": 30,
    "lock_1h": 60,
    "lock_2h": 120,
    "lock_6h": 360,
    "lock_12h": 720,
    "lock_24h": 1440,
}


def format_lock_duration_vi(minutes: int) -> str:
    mins = max(1, int(minutes))
    if mins < 60:
        return f"{mins} phút"
    hrs, rem = divmod(mins, 60)
    if rem == 0:
        return f"{hrs} giờ"
    return f"{hrs} giờ {rem} phút"


async def get_harvest_suspects(db: aiosqlite.Connection, limit: int = 25, now: int | None = None) -> list[dict[str, Any]]:
    """
    Build ranked Top Suspicious Players list combining:
      - harvest_guard_state (suspicion_score, failed_streak, challenge_required, locked_until)
      - harvest_audit (flagged_bot count, latest source/reason, Electron telemetry)
      - wild_catch_audit (flagged_bot count from Wild Spawn speed/captcha traps)
    """
    ts = int(now if now is not None else time.time())
    cur = await db.execute(
        """
        WITH ha_agg AS (
            SELECT ha.user_id,
                   SUM(CASE WHEN ha.flagged_bot = 1 AND ha.source != 'admin' AND ha.created_at > COALESCE(g.last_verified_at, 0) THEN 1 ELSE 0 END) AS harvest_flags,
                   MAX(CASE WHEN ha.source != 'admin' THEN ha.audit_id ELSE NULL END) AS last_ha_id
            FROM harvest_audit ha
            LEFT JOIN harvest_guard_state g ON g.user_id = ha.user_id
            GROUP BY ha.user_id
        ),
        wa_agg AS (
            SELECT wa.user_id,
                   SUM(CASE WHEN wa.flagged_bot = 1 AND wa.created_at > COALESCE(g.last_verified_at, 0) THEN 1 ELSE 0 END) AS wild_flags
            FROM wild_catch_audit wa
            LEFT JOIN harvest_guard_state g ON g.user_id = wa.user_id
            GROUP BY wa.user_id
        ),
        all_uids AS (
            SELECT user_id FROM harvest_guard_state
            WHERE suspicion_score > 0
               OR challenge_required = 1
               OR locked_until > ?
               OR failed_streak > 0
            UNION
            SELECT user_id FROM ha_agg WHERE harvest_flags > 0
            UNION
            SELECT user_id FROM wa_agg WHERE wild_flags > 0
        )
        SELECT u.user_id,
               COALESCE(p.username, '') AS username,
               COALESCE(g.suspicion_score, 0) AS suspicion_score,
               COALESCE(g.actions_since_captcha, 0) AS actions_since_captcha,
               COALESCE(g.challenge_required, 0) AS challenge_required,
               COALESCE(g.failed_streak, 0) AS failed_streak,
               COALESCE(g.locked_until, 0) AS locked_until,
               COALESCE(g.updated_at, 0) AS updated_at,
               COALESCE(ha.harvest_flags, 0) AS harvest_flags,
               COALESCE(wa.wild_flags, 0) AS wild_flags,
               COALESCE(last_ha.source, '') AS last_source,
               COALESCE(last_ha.reason, '') AS last_reason
        FROM all_uids u
        LEFT JOIN players p ON p.user_id = u.user_id
        LEFT JOIN harvest_guard_state g ON g.user_id = u.user_id
        LEFT JOIN ha_agg ha ON ha.user_id = u.user_id
        LEFT JOIN harvest_audit last_ha ON last_ha.audit_id = ha.last_ha_id
        LEFT JOIN wa_agg wa ON wa.user_id = u.user_id
        """,
        (ts,),
    )
    rows = []
    for r in await cur.fetchall():
        d = dict(r)
        locked_until = int(d["locked_until"])
        is_locked = locked_until > ts
        rem_min = max(0, (locked_until - ts + 59) // 60) if is_locked else 0
        h_flags = int(d["harvest_flags"])
        w_flags = int(d["wild_flags"])
        total_flags = h_flags + w_flags
        susp = int(d["suspicion_score"])
        risk_score = susp + h_flags * 10 + w_flags * 15
        last_reason = str(d["last_reason"] or "")
        if not last_reason and w_flags > 0:
            last_reason = "WILD_BOT_FLAG"
        d["is_locked"] = is_locked
        d["lock_remaining_min"] = rem_min
        d["lock_remaining_text"] = format_lock_duration_vi(rem_min) if is_locked else ""
        d["total_flags"] = total_flags
        d["risk_score"] = risk_score
        d["last_reason"] = last_reason
        rows.append(d)

    rows.sort(
        key=lambda x: (
            1 if x["is_locked"] else 0,
            x["risk_score"],
            x["total_flags"],
            x["suspicion_score"],
            x["updated_at"],
        ),
        reverse=True,
    )
    return rows[:limit]


async def admin_update_harvest_guard(
    db: aiosqlite.Connection,
    user_id: int,
    mode: str,
    *,
    duration_minutes: int | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        await _ensure_guard_row(db, user_id, ts)
        pcur = await db.execute("SELECT username FROM players WHERE user_id = ?", (user_id,))
        prow = await pcur.fetchone()
        uname = str(prow["username"] or "") if prow else ""
        resolved_minutes = 0
        new_locked_until = 0

        if mode == "reset":
            # Ensure reset clears all historical audit flags even under clock skew / simulated timestamps
            m_ha = await (await db.execute("SELECT COALESCE(MAX(created_at), 0) FROM harvest_audit WHERE user_id = ?", (user_id,))).fetchone()
            m_wa = await (await db.execute("SELECT COALESCE(MAX(created_at), 0) FROM wild_catch_audit WHERE user_id = ?", (user_id,))).fetchone()
            reset_ts = max(ts, int(m_ha[0]), int(m_wa[0]))
            await db.execute(
                """
                UPDATE harvest_guard_state
                SET suspicion_score = 0,
                    actions_since_captcha = 0,
                    challenge_required = 0,
                    failed_streak = 0,
                    locked_until = 0,
                    pending_code = '',
                    pending_action = '',
                    last_verified_at = ?,
                    updated_at = ?
                WHERE user_id = ?
                """,
                (reset_ts, ts, user_id),
            )
            await _log_harvest_audit_in_tx(
                db,
                user_id=user_id,
                username=uname,
                action="admin_reset",
                source="admin",
                outcome="ADMIN_RESET",
                reaction_ms=0,
                interval_sec=0,
                suspicion_score=0,
                flagged_bot=0,
                reason="ADMIN_UNLOCK",
                ts=ts,
            )
        elif mode == "force_captcha":
            await db.execute(
                """
                UPDATE harvest_guard_state
                SET challenge_required = 1,
                    suspicion_score = MAX(suspicion_score, ?),
                    updated_at = ?
                WHERE user_id = ?
                """,
                (SUSPICION_CAPTCHA_THRESHOLD, ts, user_id),
            )
            await _log_harvest_audit_in_tx(
                db,
                user_id=user_id,
                username=uname,
                action="admin_force_captcha",
                source="admin",
                outcome="CAPTCHA_PROMPT",
                reaction_ms=0,
                interval_sec=0,
                suspicion_score=SUSPICION_CAPTCHA_THRESHOLD,
                flagged_bot=0,
                reason="ADMIN_FORCE_CAPTCHA",
                ts=ts,
            )
        elif mode in LOCK_MODE_MINUTES or mode == "lock_custom":
            if mode == "lock_custom":
                if duration_minutes is None:
                    raise ValueError("Vui lòng nhập thời lượng khóa (số phút).")
                resolved_minutes = int(duration_minutes)
            else:
                resolved_minutes = int(duration_minutes) if duration_minutes is not None else LOCK_MODE_MINUTES[mode]
            if resolved_minutes < 5 or resolved_minutes > 10080:
                raise ValueError("Thời gian khóa phải từ 5 phút đến 7 ngày (10,080 phút).")
            new_locked_until = ts + resolved_minutes * 60
            await db.execute(
                """
                UPDATE harvest_guard_state
                SET locked_until = ?,
                    challenge_required = 1,
                    suspicion_score = MAX(suspicion_score, ?),
                    updated_at = ?
                WHERE user_id = ?
                """,
                (new_locked_until, SUSPICION_CAPTCHA_THRESHOLD, ts, user_id),
            )
            await _log_harvest_audit_in_tx(
                db,
                user_id=user_id,
                username=uname,
                action="admin_ban",
                source="admin",
                outcome="LOCKED_OUT",
                reaction_ms=0,
                interval_sec=0,
                suspicion_score=SUSPICION_CAPTCHA_THRESHOLD,
                flagged_bot=1,
                reason=f"ADMIN_BAN_{resolved_minutes}M",
                ts=ts,
            )
        else:
            raise ValueError(f"Unsupported harvest guard admin mode: {mode}")
        await db.execute("COMMIT")
        return {
            "user_id": user_id,
            "mode": mode,
            "duration_minutes": resolved_minutes,
            "duration_label": format_lock_duration_vi(resolved_minutes) if resolved_minutes > 0 else "",
            "locked_until": new_locked_until,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
