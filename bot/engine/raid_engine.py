from __future__ import annotations

import datetime
import random
import time
from typing import Any

import aiosqlite

from bot.engine.catalog import GameCatalog
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.island_engine import FARM_CROPS

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

# ==================== ANTI-GRIEFING & BALANCE CONSTANTS ====================
RAID_DAILY_ATTACK_LIMIT = 3          # Tối đa 3 lượt đi trộm mỗi ngày (00:00 UTC+7)
RAID_DAILY_VICTIM_LIMIT = 2          # Mỗi người chỉ bị trộm thành công tối đa 2 lần/ngày
RAID_ATTACKER_COOLDOWN_SEC = 1800    # 30 phút giữa 2 lượt đi trộm
RAID_VICTIM_RECOVERY_SEC = 7200      # Tự bật Khiên hồi sức 2 giờ sau khi bị trộm thành công

FARM_STEAL_MIN_PCT = 0.15            # Trộm 15%..25% sản lượng quả chín chờ thu hoạch
FARM_STEAL_MAX_PCT = 0.25
FARM_SLOT_MAX_STOLEN_PCT = 0.35      # Mỗi ô quả chín không bao giờ mất quá 35% (luôn giữ >= 65%!)
FARM_STEAL_CAP = 2_500               # Trần tối đa 2,500 Food / 1 lần vặt quả chín

VAULT_MIN_FOOD_PROTECTED = 1_000     # Bảo vệ tân thủ: kho < 1,000 Food không thể bị trộm kho
VAULT_FLOOR_FOOD = 500               # Luôn để lại ít nhất 500 Food trong kho nạn nhân
VAULT_STEAL_MIN_PCT = 0.05           # Trộm 5%..10% kho Food
VAULT_STEAL_MAX_PCT = 0.10
VAULT_STEAL_CAP = 2_000              # Trần tối đa 2,000 Food / 1 lần lẻn kho

BASE_SUCCESS_RATE = 0.65             # 65% cơ bản, điều chỉnh theo Rồng Gác Vườn (kẹp [45%..80%])
REVENGE_SUCCESS_BONUS = 0.15         # +15% tỷ lệ thành công khi Báo Thù kẻ vừa trộm mình
REVENGE_LOOT_MULTIPLIER = 1.5        # x1.5 chiến lợi phẩm (+50% thưởng) khi Báo Thù thành công
REVENGE_FARM_SLOT_MAX_PCT = 0.50     # Báo Thù có thể vặt tối đa 50% ô quả chín (vẫn giữ >= 50% cho nạn nhân)
CAUGHT_PENALTY_GOLD = 500            # Bị Rồng Gác Vườn bắt quả tang -> phạt 500 Vàng trả cho chủ vườn

SHIELD_PACKAGES: dict[str, dict[str, Any]] = {
    "shield_8h": {
        "name_vi": "Khiên Bảo Vệ 8 Giờ",
        "currency": "gems",
        "cost": 5,
        "duration_sec": 8 * 3600,
    },
}


def get_vn_day_key(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts, tz=VN_TZ).strftime("%Y-%m-%d")


async def _get_guard_dragon(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
) -> dict[str, Any]:
    """Pick the player's Arena Slot 1 dragon (if set) or highest-level dragon as their Farm Guard Dragon."""
    t_cur = await db.execute(
        """
        SELECT d.species_id, d.nickname, d.level, d.stars
        FROM player_arena_teams t
        JOIN player_dragons d ON d.dragon_uid = t.dragon_uid
        WHERE t.user_id = ?
        ORDER BY t.slot_index ASC LIMIT 1
        """,
        (user_id,),
    )
    row = await t_cur.fetchone()
    if row is None:
        d_cur = await db.execute(
            """
            SELECT species_id, nickname, level, stars
            FROM player_dragons
            WHERE user_id = ?
            ORDER BY level DESC, stars DESC LIMIT 1
            """,
            (user_id,),
        )
        row = await d_cur.fetchone()
    if row is None:
        return {"name_vi": "Chó Săn Đảo", "level": 1, "stars": 0, "species_id": "001"}
    sp = catalog.dragons[str(row["species_id"])]
    return {
        "name_vi": row["nickname"] or sp.name_vi,
        "level": int(row["level"]),
        "stars": int(row["stars"]),
        "species_id": sp.id,
    }


async def buy_farm_shield(
    db: aiosqlite.Connection,
    user_id: int,
    package_id: str = "shield_8h",
    now: int | None = None,
) -> dict[str, Any]:
    """Purchase a non-stackable 8h Gem shield (5 Gems) protecting the player's farm & food vault from raids."""
    if package_id not in SHIELD_PACKAGES:
        raise ValueError(f"Gói Khiên không hợp lệ: {package_id}")
    spec = SHIELD_PACKAGES[package_id]
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT shield_until FROM farm_shields WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        cur_until = int(row["shield_until"]) if row is not None else 0
        # Strictly non-stackable: player must wait until current shield expires before buying a new one
        if cur_until > ts:
            rem_sec = cur_until - ts
            hrs, rem = divmod(rem_sec, 3600)
            mins = max(1, rem // 60)
            t_str = f"{hrs}g {mins:02d}p" if hrs > 0 else f"{mins} phút"
            raise ValueError(
                f"🛡️ Khiên Bảo Vệ của bạn vẫn đang hoạt động (còn ~{t_str}) — "
                "Khiên không thể cộng dồn, hãy đợi hết khiên rồi mới mua tiếp!"
            )

        new_until = ts + int(spec["duration_sec"])
        new_bal = await mutate_currency_in_tx(
            db, user_id, spec["currency"], -int(spec["cost"]), reason=f"farm_shield:{package_id}", ts=ts
        )
        await db.execute(
            """
            INSERT INTO farm_shields (user_id, shield_until, last_raided_at, updated_at)
            VALUES (?, ?, 0, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                shield_until = excluded.shield_until,
                updated_at = excluded.updated_at
            """,
            (user_id, new_until, ts),
        )
        await db.execute("COMMIT")
        return {
            "package_id": package_id,
            "name_vi": spec["name_vi"],
            "currency": spec["currency"],
            "cost": int(spec["cost"]),
            "new_balance": new_bal,
            "shield_until": new_until,
            "remaining_sec": max(0, new_until - ts),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_raid_hub_state(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Build the complete /trom Raid Radar snapshot for `user_id` without mutating DB:
    - Player's own daily attacks left, daily times raided, shield status, guard dragon
    - All other players ranked by raid desirability (Ready Farms first, then rich Vaults)
    - Recent raid log & Revenge targets (people who raided `user_id` in last 48h)
    """
    ts = int(now if now is not None else time.time())
    day = get_vn_day_key(ts)

    # Own stats
    att_cur = await db.execute(
        "SELECT COUNT(*), COALESCE(MAX(created_at), 0) FROM farm_raids WHERE day_key = ? AND attacker_id = ?",
        (day, user_id),
    )
    att_row = await att_cur.fetchone()
    attacks_used = int(att_row[0])
    last_attack_ts = int(att_row[1])
    attack_cd_left = max(0, RAID_ATTACKER_COOLDOWN_SEC - (ts - last_attack_ts)) if last_attack_ts > 0 else 0

    vic_cur = await db.execute(
        "SELECT COUNT(*) FROM farm_raids WHERE day_key = ? AND target_id = ? AND outcome = 'SUCCESS'",
        (day, user_id),
    )
    times_raided_today = int((await vic_cur.fetchone())[0])

    # Targets already raided by me today
    done_cur = await db.execute(
        "SELECT DISTINCT target_id FROM farm_raids WHERE day_key = ? AND attacker_id = ?",
        (day, user_id),
    )
    already_hit_today = {int(r[0]) for r in await done_cur.fetchall()}

    # Revenge candidates (who successfully raided me in the last 48 hours)
    rev_cur = await db.execute(
        """
        SELECT DISTINCT attacker_id FROM farm_raids
        WHERE target_id = ? AND outcome = 'SUCCESS' AND created_at >= ?
        """,
        (user_id, ts - 48 * 3600),
    )
    revenge_ids = {int(r[0]) for r in await rev_cur.fetchall()}

    # Load all shields, victim counts today, ready farm food, and players in batch queries (Zero N+1!)
    sh_cur = await db.execute("SELECT user_id, shield_until, last_raided_at FROM farm_shields")
    shields_map = {int(r["user_id"]): (int(r["shield_until"]), int(r["last_raided_at"])) for r in await sh_cur.fetchall()}

    vc_cur = await db.execute(
        "SELECT target_id, COUNT(*) AS cnt FROM farm_raids WHERE day_key = ? AND outcome = 'SUCCESS' GROUP BY target_id",
        (day,),
    )
    victim_cnt_map = {int(r["target_id"]): int(r["cnt"]) for r in await vc_cur.fetchall()}

    fm_cur = await db.execute(
        """
        SELECT f.farm_id, f.user_id, f.crop_type, COALESCE(s.stolen_food, 0) AS stolen_food
        FROM farms f
        LEFT JOIN farm_stolen_pool s ON s.farm_id = f.farm_id
        WHERE f.claimed = 0 AND f.finish_at <= ?
        """,
        (ts,),
    )
    ready_farm_map: dict[int, int] = {}
    for fr in await fm_cur.fetchall():
        uid = int(fr["user_id"])
        gross = FARM_CROPS.get(str(fr["crop_type"]), {}).get("yield_food", 0)
        max_stealable = max(0, int(gross * FARM_SLOT_MAX_STOLEN_PCT) - int(fr["stolen_food"]))
        if max_stealable > 0:
            ready_farm_map[uid] = ready_farm_map.get(uid, 0) + (gross - int(fr["stolen_food"]))

    p_cur = await db.execute("SELECT user_id, username, food, gold, gems FROM players ORDER BY food DESC LIMIT 25")
    players = [dict(r) for r in await p_cur.fetchall()]
    me_row = next((p for p in players if int(p["user_id"]) == user_id), None)

    my_shield_until, my_last_raided = shields_map.get(user_id, (0, 0))
    my_effective_shield = max(my_shield_until, (my_last_raided + RAID_VICTIM_RECOVERY_SEC) if my_last_raided > 0 else 0)
    my_guard = await _get_guard_dragon(db, catalog, user_id)

    targets: list[dict[str, Any]] = []
    for p in players:
        tid = int(p["user_id"])
        if tid == user_id:
            continue
        sh_until, last_r = shields_map.get(tid, (0, 0))
        rec_until = (last_r + RAID_VICTIM_RECOVERY_SEC) if last_r > 0 else 0
        v_cnt = victim_cnt_map.get(tid, 0)
        ready_food = ready_farm_map.get(tid, 0)
        vault_food = int(p["food"])

        status = "OPEN"
        status_note = ""
        if sh_until > ts:
            status = "SHIELDED"
            hrs = max(1, (sh_until - ts + 3599) // 3600)
            status_note = f"🛡️ Khiên ({hrs}g)"
        elif rec_until > ts:
            status = "RECOVERY"
            mins = max(1, (rec_until - ts + 59) // 60)
            status_note = f"🩹 Hồi sức ({mins}p)"
        elif v_cnt >= RAID_DAILY_VICTIM_LIMIT:
            status = "DAILY_CAP"
            status_note = f"🚫 Đã bị trộm {v_cnt}/{RAID_DAILY_VICTIM_LIMIT} hôm nay"
        elif tid in already_hit_today:
            status = "ALREADY_HIT"
            status_note = "⏳ Bạn đã trộm hôm nay"
        elif ready_food <= 0 and vault_food < VAULT_MIN_FOOD_PROTECTED:
            status = "NEWBIE_PROTECTED"
            status_note = "🌱 Bảo vệ kho nhỏ"
        else:
            status_note = f"🌾 Quả chín ~{ready_food:,}🍖" if ready_food > 0 else f"🍖 Kho {vault_food:,}🍖"

        targets.append(
            {
                "user_id": tid,
                "user_id_str": str(tid),
                "username": p["username"] or f"Player {tid}",
                "ready_farm_food": ready_food,
                "vault_food": vault_food,
                "status": status,
                "status_note": status_note,
                "is_revenge": tid in revenge_ids,
                "can_raid": status == "OPEN",
            }
        )

    targets.sort(
        key=lambda t: (
            1 if t["can_raid"] else 0,
            1 if t["is_revenge"] else 0,
            1 if t["ready_farm_food"] > 0 else 0,
            t["ready_farm_food"] + t["vault_food"],
        ),
        reverse=True,
    )

    # Recent logs involving me
    log_cur = await db.execute(
        """
        SELECT r.*, pa.username AS attacker_name, pt.username AS target_name
        FROM farm_raids r
        JOIN players pa ON pa.user_id = r.attacker_id
        JOIN players pt ON pt.user_id = r.target_id
        WHERE r.attacker_id = ? OR r.target_id = ?
        ORDER BY r.raid_id DESC LIMIT 5
        """,
        (user_id, user_id),
    )
    recent_logs = [dict(r) for r in await log_cur.fetchall()]

    return {
        "attacks_used": attacks_used,
        "attacks_max": RAID_DAILY_ATTACK_LIMIT,
        "attacks_left": max(0, RAID_DAILY_ATTACK_LIMIT - attacks_used),
        "attack_cooldown_left_sec": attack_cd_left,
        "times_raided_today": times_raided_today,
        "victim_daily_max": RAID_DAILY_VICTIM_LIMIT,
        "shield_until": my_effective_shield,
        "shield_remaining_sec": max(0, my_effective_shield - ts),
        "purchased_shield_remaining_sec": max(0, my_shield_until - ts),
        "guard_dragon": my_guard,
        "gold": int(me_row["gold"]) if me_row else 0,
        "gems": int(me_row["gems"]) if me_row else 0,
        "food": int(me_row["food"]) if me_row else 0,
        "targets": targets,
        "recent_logs": recent_logs,
    }


async def attempt_farm_raid(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    attacker_id: int,
    target_id: int,
    now: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """
    Execute an atomic Farm / Food Vault Raid with full 5-layer anti-griefing protection:
    1. Attacker caps: 3/day (UTC+7), 30m cooldown, max 1 hit per same target/day.
    2. Victim caps: max 2 successful hits/day, auto 2h recovery shield, active 8h Gem Shield (5 Gems, non-stackable) blocks 100%.
    3. Newbie protection: cannot raid vault < 1,000 Food (always leaves >= 500 Food).
    4. Guard Dragon duel roll (45%..80%, +15% Revenge bonus): caught thief pays 500 Gold fine to victim!
    5. Loot priority: steals 15%..25% of ripe unharvested crops (max 2,500, capped at 35% of crop) else 5%..10% vault (max 2,000).
    """
    if attacker_id == target_id:
        raise ValueError("Bạn không thể tự trộm vườn của chính mình!")
    ts = int(now if now is not None else time.time())
    day = get_vn_day_key(ts)
    rand = rng or random.Random()

    await db.execute("BEGIN IMMEDIATE")
    try:
        p_cur = await db.execute(
            "SELECT user_id, username, gold, food FROM players WHERE user_id IN (?, ?)",
            (attacker_id, target_id),
        )
        pmap = {int(r["user_id"]): dict(r) for r in await p_cur.fetchall()}
        if attacker_id not in pmap:
            raise ValueError("Hãy dùng `/dao` để khởi tạo hòn đảo trước khi đi trộm!")
        if target_id not in pmap:
            raise ValueError("Người chơi mục tiêu chưa khởi tạo hòn đảo trong Dragon Realm.")

        attacker = pmap[attacker_id]
        target = pmap[target_id]
        target_name = target["username"] or f"Player {target_id}"

        # 1. Attacker daily limit & 30m cooldown
        att_cur = await db.execute(
            "SELECT COUNT(*), COALESCE(MAX(created_at), 0) FROM farm_raids WHERE day_key = ? AND attacker_id = ?",
            (day, attacker_id),
        )
        att_cnt, last_att = (await att_cur.fetchone())
        if int(att_cnt) >= RAID_DAILY_ATTACK_LIMIT:
            raise ValueError(
                f"🥷 Bạn đã dùng hết **{RAID_DAILY_ATTACK_LIMIT}/{RAID_DAILY_ATTACK_LIMIT} lượt trộm hôm nay**! "
                "Quay lại sau 00:00 (giờ VN) nhé."
            )
        if int(last_att) > 0:
            cd_left = RAID_ATTACKER_COOLDOWN_SEC - (ts - int(last_att))
            if cd_left > 0:
                mins = max(1, (cd_left + 59) // 60)
                raise ValueError(f"⏳ Vừa hành sự xong còn nóng! Chờ **{mins} phút** nữa mới được đi trộm tiếp.")

        # 2. Same-target once-per-day anti-focus guard
        same_cur = await db.execute(
            "SELECT 1 FROM farm_raids WHERE day_key = ? AND attacker_id = ? AND target_id = ? LIMIT 1",
            (day, attacker_id, target_id),
        )
        if await same_cur.fetchone() is not None:
            raise ValueError(f"🛡️ Chống đè 1 người: Hôm nay bạn đã ghé thăm vườn **{target_name}** rồi! Hãy chọn mục tiêu khác.")

        # 3. Target active shield & 2h post-raid recovery shield
        sh_cur = await db.execute("SELECT shield_until, last_raided_at FROM farm_shields WHERE user_id = ?", (target_id,))
        sh_row = await sh_cur.fetchone()
        if sh_row is not None:
            sh_until = int(sh_row["shield_until"])
            rec_until = int(sh_row["last_raided_at"]) + RAID_VICTIM_RECOVERY_SEC if int(sh_row["last_raided_at"]) > 0 else 0
            if sh_until > ts:
                hrs, rem = divmod(sh_until - ts, 3600)
                mins = max(1, rem // 60)
                t_str = f"{hrs}g {mins:02d}p" if hrs > 0 else f"{mins} phút"
                raise ValueError(f"🛡️ Vườn của **{target_name}** đang bật **Khiên Bảo Vệ** (còn ~{t_str}) — không thể xâm nhập!")
            if rec_until > ts:
                mins = max(1, (rec_until - ts + 59) // 60)
                raise ValueError(f"🩹 **{target_name}** vừa bị trộm gần đây nên đang có **Khiên Hồi Sức** (còn ~{mins} phút)!")

        # 4. Victim daily cap (max 2 successful raids/day)
        vc_cur = await db.execute(
            "SELECT COUNT(*) FROM farm_raids WHERE day_key = ? AND target_id = ? AND outcome = 'SUCCESS'",
            (day, target_id),
        )
        if int((await vc_cur.fetchone())[0]) >= RAID_DAILY_VICTIM_LIMIT:
            raise ValueError(
                f"🛡️ **{target_name}** hôm nay đã bị trộm đủ **{RAID_DAILY_VICTIM_LIMIT}/{RAID_DAILY_VICTIM_LIMIT} lần** rồi — "
                "hãy tha cho bạn ấy đến ngày mai nhé!"
            )

        # 5. Determine raid target source (Priority 1: Ripe unharvested farms; Priority 2: Food Vault >= 1,000)
        fm_cur = await db.execute(
            """
            SELECT f.farm_id, f.slot_index, f.crop_type, COALESCE(s.stolen_food, 0) AS stolen_food
            FROM farms f
            LEFT JOIN farm_stolen_pool s ON s.farm_id = f.farm_id
            WHERE f.user_id = ? AND f.claimed = 0 AND f.finish_at <= ?
            ORDER BY f.slot_index ASC
            """,
            (target_id, ts),
        )
        ripe_rows = []
        for fr in await fm_cur.fetchall():
            gross = FARM_CROPS[str(fr["crop_type"])]["yield_food"]
            already_stolen = int(fr["stolen_food"])
            room = max(0, int(gross * FARM_SLOT_MAX_STOLEN_PCT) - already_stolen)
            rev_room = max(0, int(gross * REVENGE_FARM_SLOT_MAX_PCT) - already_stolen)
            if room > 0:
                ripe_rows.append(
                    {
                        "farm_id": int(fr["farm_id"]),
                        "gross": gross,
                        "room": room,
                        "rev_room": rev_room,
                        "crop": str(fr["crop_type"]),
                    }
                )

        vault_food = int(target["food"])
        if ripe_rows:
            source = "FARM"
        elif vault_food >= VAULT_MIN_FOOD_PROTECTED:
            source = "VAULT"
        else:
            raise ValueError(
                f"🌱 Vườn **{target_name}** chưa có quả chín và kho đang ít hơn `{VAULT_MIN_FOOD_PROTECTED:,} 🍖` "
                "(được Bảo Vệ Tân Thủ)!"
            )

        # 6. Guard Dragon check & Revenge bonus
        att_guard = await _get_guard_dragon(db, catalog, attacker_id)
        tgt_guard = await _get_guard_dragon(db, catalog, target_id)

        rev_cur = await db.execute(
            "SELECT 1 FROM farm_raids WHERE attacker_id = ? AND target_id = ? AND outcome = 'SUCCESS' AND created_at >= ? LIMIT 1",
            (target_id, attacker_id, ts - 48 * 3600),
        )
        is_revenge = (await rev_cur.fetchone()) is not None

        lv_diff = att_guard["level"] - tgt_guard["level"]
        success_prob = BASE_SUCCESS_RATE + (lv_diff * 0.005) + (REVENGE_SUCCESS_BONUS if is_revenge else 0.0)
        success_prob = max(0.45, min(0.85 if is_revenge else 0.80, success_prob))
        succeeded = rand.random() < success_prob

        if succeeded:
            loot_mult = REVENGE_LOOT_MULTIPLIER if is_revenge else 1.0
            revenge_bonus = 0
            if source == "FARM":
                total_gross = sum(r["gross"] for r in ripe_rows)
                total_room_base = sum(r["room"] for r in ripe_rows)
                total_room = sum(r["rev_room"] if is_revenge else r["room"] for r in ripe_rows)
                pct = rand.uniform(FARM_STEAL_MIN_PCT, FARM_STEAL_MAX_PCT)
                base_want = max(25, min(FARM_STEAL_CAP, int(round(total_gross * pct)), total_room_base))
                eff_cap = int(round(FARM_STEAL_CAP * loot_mult))
                want = max(25, min(eff_cap, int(round(total_gross * pct * loot_mult)), total_room))
                # Distribute deduction proportionally across ripe farm slots
                left = want
                for r in ripe_rows:
                    if left <= 0:
                        break
                    slot_room = r["rev_room"] if is_revenge else r["room"]
                    take = min(slot_room, left)
                    await db.execute(
                        """
                        INSERT INTO farm_stolen_pool (farm_id, stolen_food) VALUES (?, ?)
                        ON CONFLICT(farm_id) DO UPDATE SET stolen_food = stolen_food + excluded.stolen_food
                        """,
                        (r["farm_id"], take),
                    )
                    left -= take
                stolen_amt = want - left
                revenge_bonus = max(0, stolen_amt - base_want) if is_revenge else 0
                new_att_food = await mutate_currency_in_tx(
                    db, attacker_id, "food", stolen_amt, reason=f"raid_farm_gain:from_{target_id}", ts=ts
                )
            else:
                pct = rand.uniform(VAULT_STEAL_MIN_PCT, VAULT_STEAL_MAX_PCT)
                max_safe = max(0, vault_food - VAULT_FLOOR_FOOD)
                base_amt = max(50, min(VAULT_STEAL_CAP, max_safe, int(round(vault_food * pct))))
                eff_cap = int(round(VAULT_STEAL_CAP * loot_mult))
                stolen_amt = max(50, min(eff_cap, max_safe, int(round(vault_food * pct * loot_mult))))
                revenge_bonus = max(0, stolen_amt - base_amt) if is_revenge else 0
                await mutate_currency_in_tx(
                    db, target_id, "food", -stolen_amt, reason=f"raid_vault_loss:by_{attacker_id}", ts=ts
                )
                new_att_food = await mutate_currency_in_tx(
                    db, attacker_id, "food", stolen_amt, reason=f"raid_vault_gain:from_{target_id}", ts=ts
                )

            # Activate 2-hour post-raid recovery shield for victim
            await db.execute(
                """
                INSERT INTO farm_shields (user_id, shield_until, last_raided_at, updated_at)
                VALUES (?, 0, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    last_raided_at = excluded.last_raided_at,
                    updated_at = excluded.updated_at
                """,
                (target_id, ts, ts),
            )
            await db.execute(
                """
                INSERT INTO farm_raids (
                    day_key, attacker_id, target_id, source, outcome,
                    food_stolen, penalty_gold, guard_dragon_name, created_at
                ) VALUES (?, ?, ?, ?, 'SUCCESS', ?, 0, ?, ?)
                """,
                (day, attacker_id, target_id, source, stolen_amt, tgt_guard["name_vi"], ts),
            )
            await db.execute("COMMIT")
            return {
                "outcome": "SUCCESS",
                "source": source,
                "is_revenge": is_revenge,
                "revenge_bonus": revenge_bonus,
                "success_prob": round(success_prob * 100),
                "food_stolen": stolen_amt,
                "penalty_gold": 0,
                "guard_dragon_name": tgt_guard["name_vi"],
                "target_name": target_name,
                "attacker_food_after": new_att_food,
                "attacks_left_today": max(0, RAID_DAILY_ATTACK_LIMIT - int(att_cnt) - 1),
            }

        # CAUGHT BY GUARD DRAGON! Fine up to 500 Gold (capped by attacker's actual gold balance)
        fine = min(int(attacker["gold"]), CAUGHT_PENALTY_GOLD)
        if fine > 0:
            await mutate_currency_in_tx(
                db, attacker_id, "gold", -fine, reason=f"raid_caught_fine:to_{target_id}", ts=ts
            )
            await mutate_currency_in_tx(
                db, target_id, "gold", fine, reason=f"raid_guard_reward:from_{attacker_id}", ts=ts
            )
        await db.execute(
            """
            INSERT INTO farm_raids (
                day_key, attacker_id, target_id, source, outcome,
                food_stolen, penalty_gold, guard_dragon_name, created_at
            ) VALUES (?, ?, ?, ?, 'CAUGHT', 0, ?, ?, ?)
            """,
            (day, attacker_id, target_id, source, fine, tgt_guard["name_vi"], ts),
        )
        await db.execute("COMMIT")
        return {
            "outcome": "CAUGHT",
            "source": source,
            "is_revenge": is_revenge,
            "success_prob": round(success_prob * 100),
            "food_stolen": 0,
            "penalty_gold": fine,
            "guard_dragon_name": tgt_guard["name_vi"],
            "target_name": target_name,
            "attacks_left_today": max(0, RAID_DAILY_ATTACK_LIMIT - int(att_cnt) - 1),
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
