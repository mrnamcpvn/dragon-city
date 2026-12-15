from __future__ import annotations

import random
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from bot.engine.arena_rules import ArenaRule
from bot.engine.battle_engine import (
    BO3_SQUAD_LABELS,
    BattleState,
    CombatUnit,
    choose_ai_action,
    create_battle,
    execute_battle_turn,
)
from bot.engine.catalog import RARITY_META, GameCatalog

SESSION_TTL_SEC = 1800  # 30 minutes max lifetime for an interactive PvP card duel

EFFECT_LABEL_VI: dict[str, str] = {
    "burn": "🔥 Thiêu đốt",
    "poison": "☠️ Trúng độc",
    "stun": "💫 Choáng",
    "freeze": "❄️ Đóng băng",
    "stasis": "⏳ Đình trệ",
    "paralyze": "⚡ Tê liệt",
    "blind": "☀️ Chói lòa",
    "vulnerable": "💔 Dễ tổn thương",
    "debuff_atk": "⬇️ Giảm ATK",
    "debuff_spd": "🐌 Giảm SPD",
    "anti_heal": "🚫 Giảm hồi máu",
    "buff_atk": "⚔️ Tăng ATK",
    "buff_spd": "⚡ Tăng SPD",
    "buff_dr": "🛡️ Giảm sát thương",
    "shield_self": "🛡️ Tạo Khiên",
    "heal_self": "💚 Hồi HP",
    "heal_team": "💚 Hồi cả đội",
    "lifesteal": "🩸 Hút máu",
    "splash_bench": "💥 Lan dự bị",
    "cleanse_self": "✨ Thanh tẩy",
    "dispel_enemy": "🌀 Xóa buff địch",
    "steal_buff": "🎭 Cướp buff",
    "pierce_shield": "🗡️ Xuyên khiên",
    "ignore_dr": "💥 Xuyên giáp",
    "ignore_karma": "👁️ Bỏ qua né",
    "multi_hit": "⚡ Đa kích",
    "karma_burst": "☯️ Bộc phá Nghiệp",
    "execute_below": "💀 Hành quyết",
    "priority_next_turn": "⏩ Ưu tiên lượt sau",
    "reduce_cd_self": "⏱️ Giảm hồi chiêu",
    "best_element_auto": "🌈 Tự chọn hệ khắc",
    "random_debuff": "🎲 Debuff ngẫu nhiên",
}


def sprite_url(species_id: str, slug: str, stage: str = "lord") -> str:
    return f"/assets/dragons/{species_id}_{slug}/{stage}.webp"


def _summarize_skill_effects(effects: list[dict[str, Any]]) -> list[str]:
    tags: list[str] = []
    for eff in effects:
        et = str(eff.get("type") or "")
        lbl = EFFECT_LABEL_VI.get(et)
        if lbl and lbl not in tags:
            tags.append(lbl)
    return tags[:3]


def serialize_statuses(statuses: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for k, val in statuses.items():
        out.append(
            {
                "key": k,
                "label": EFFECT_LABEL_VI.get(k, k),
                "turns": int(val.get("turns", 1)),
                "is_buff": k.startswith("buff_"),
            }
        )
    return out


def serialize_unit_skills(catalog: GameCatalog, u: CombatUnit, defender: CombatUnit | None = None) -> list[dict[str, Any]]:
    unlock_lvs = (1, 1, 10, 25)
    avail_set = set(u.available_skills())
    out: list[dict[str, Any]] = []
    for idx, sk_id in enumerate(u.skills):
        sk = catalog.skills[sk_id]
        el = catalog.elements[sk.element]
        req_lv = unlock_lvs[idx] if idx < len(unlock_lvs) else 1
        unlocked = u.level >= req_lv
        cd_left = max(0, int(u.cooldowns.get(sk_id, 0)))
        eff_power = int(u.effective_skill_power(catalog, sk_id))

        elem_mult = 1.0
        if defender is not None and defender.alive:
            if any(e.get("type") == "best_element_auto" for e in sk.effects):
                elem_mult = max(catalog.get_element_multiplier(e, defender.primary_element) for e in u.elements)
            else:
                elem_mult = catalog.get_element_multiplier(sk.element, defender.primary_element)

        out.append(
            {
                "id": sk.id,
                "name_vi": sk.name_vi,
                "element": sk.element,
                "element_name": el.name_vi,
                "element_emoji": el.emoji,
                "element_color": el.color,
                "power": eff_power,
                "base_power": int(sk.power),
                "skill_level": int(u.skill_level(sk_id)),
                "cooldown": int(sk.cooldown),
                "cd_left": cd_left,
                "unlocked": unlocked,
                "unlock_lv": req_lv,
                "available": unlocked and (sk_id in avail_set or not avail_set),
                "elem_mult": round(float(elem_mult), 2),
                "description_vi": sk.description_vi,
                "effect_tags": _summarize_skill_effects(sk.effects),
                "karma_boost": bool(u.karma_charged and any(e.get("type") == "karma_burst" for e in sk.effects)),
            }
        )
    return out


def serialize_unit_meta_rich(
    catalog: GameCatalog,
    u: CombatUnit,
    defender: CombatUnit | None = None,
    *,
    include_build: bool = True,
) -> dict[str, Any]:
    sp = catalog.dragons[u.species_id]
    pa = catalog.passives.get(u.passive_id) if (include_build and u.passive_id) else None
    return {
        "uid": u.uid,
        "species_id": u.species_id,
        "name_vi": u.name_vi,
        "rarity": u.rarity,
        "rarity_name": RARITY_META[u.rarity]["name_vi"],
        "rarity_color": RARITY_META[u.rarity]["color"],
        "rarity_border": RARITY_META[u.rarity]["border"],
        "level": int(u.level),
        "stars": int(u.stars),
        "is_shiny": bool(u.is_shiny),
        "rank_label": u.rank_label,
        "max_hp": int(u.max_hp),
        "hp": max(0, int(u.hp)),
        "alive": u.alive,
        "atk": int(u.atk) if include_build else 0,
        "spd": int(u.spd) if include_build else 0,
        "shield": int(u.shield),
        "titan_shield": bool(u.titan_shield_active),
        "karma_charged": bool(u.karma_charged),
        "crit_chance": round(float(u.crit_chance) * 100.0, 1) if include_build else 0.0,
        "sprite": sprite_url(sp.id, sp.slug, "lord"),
        "passive_name": pa.name_vi if pa else "",
        "passive_desc": pa.description_vi if pa else "",
        "elements": [
            {
                "code": e,
                "emoji": catalog.elements[e].emoji,
                "name_vi": catalog.elements[e].name_vi,
                "color": catalog.elements[e].color,
            }
            for e in u.elements
        ],
        "statuses": serialize_statuses(u.statuses),
        "skills": serialize_unit_skills(catalog, u, defender=defender) if include_build else [],
    }


def snapshot_side_rich(team: list[CombatUnit]) -> list[dict[str, Any]]:
    return [
        {
            "hp": max(0, int(u.hp)),
            "max_hp": int(u.max_hp),
            "alive": u.alive,
            "shield": int(u.shield),
            "titan_shield": bool(u.titan_shield_active),
            "karma_charged": bool(u.karma_charged),
            "statuses": serialize_statuses(u.statuses),
        }
        for u in team
    ]


def build_enemy_intent(catalog: GameCatalog, state: BattleState) -> dict[str, Any] | None:
    """Slay-the-Spire style intent preview: shows opponent's upcoming skill threat & element."""
    if state.winner_side is not None:
        return None
    u2 = state.active_unit(2)
    u1 = state.active_unit(1)
    if not u2.alive or not u1.alive:
        return None
    for cc_key, cc_lbl in (("stun", "💫 Choáng"), ("freeze", "❄️ Đóng Băng"), ("stasis", "⏳ Đình Trệ")):
        if cc_key in u2.statuses:
            return {"type": "cc", "label": f"Bị {cc_lbl}", "skill_name": "Mất lượt", "element_emoji": "💫", "element_color": "#94a3b8", "elem_mult": 1.0, "power": 0}
    ai_act = choose_ai_action(catalog, state, side=2)
    sk_id = ai_act.get("skill_id")
    if not sk_id or sk_id not in catalog.skills:
        return None
    sk = catalog.skills[sk_id]
    el = catalog.elements[sk.element]
    elem_mult = catalog.get_element_multiplier(sk.element, u1.primary_element)
    return {
        "type": "attack",
        "skill_id": sk.id,
        "skill_name": sk.name_vi,
        "element": sk.element,
        "element_name": el.name_vi,
        "element_emoji": el.emoji,
        "element_color": el.color,
        "power": int(u2.effective_skill_power(catalog, sk.id)),
        "elem_mult": round(float(elem_mult), 2),
        "karma_charged": bool(u2.karma_charged),
        "effect_tags": _summarize_skill_effects(sk.effects),
    }


def run_battle_with_rich_replay(catalog: GameCatalog, state: BattleState, rng: random.Random | None = None) -> dict[str, Any]:
    """Run turn-by-turn auto battle while recording per-turn HP/shield/statuses/structured events for Web Card Tabletop."""
    rand = rng or random.Random()
    initial_p1 = [serialize_unit_meta_rich(catalog, u, state.p2_team[0] if state.p2_team else None) for u in state.p1_team]
    initial_p2 = [
        serialize_unit_meta_rich(catalog, u, state.p1_team[0] if state.p1_team else None, include_build=False)
        for u in state.p2_team
    ]
    frames: list[dict[str, Any]] = []
    prev_log_len = len(state.logs)

    while state.winner_side is None:
        execute_battle_turn(
            catalog, state, choose_ai_action(catalog, state, 1), choose_ai_action(catalog, state, 2), rng=rand
        )
        new_logs = [ln.replace("**", "") for ln in state.logs[prev_log_len:]]
        prev_log_len = len(state.logs)
        frames.append(
            {
                "turn": len(frames) + 1,
                "p1_active": int(state.p1_active),
                "p2_active": int(state.p2_active),
                "p1": snapshot_side_rich(state.p1_team),
                "p2": snapshot_side_rich(state.p2_team),
                "events": list(state.turn_events),
                "logs": new_logs,
            }
        )

    return {
        "match_id": state.match_id,
        "p1_name": state.p1_name,
        "p2_name": state.p2_name,
        "winner_side": state.winner_side,
        "turns": len(frames),
        "p1_team": initial_p1,
        "p2_team": initial_p2,
        "p1_synergies": list(state.p1_synergies),
        "p2_synergies": list(state.p2_synergies),
        "frames": frames,
        "logs": [ln.replace("**", "") for ln in state.logs],
    }


@dataclass
class InteractiveCardSession:
    session_id: str
    match_id: str
    user_id: int
    p2_id: int | None
    p1_name: str
    p2_name: str
    week_id: str
    rule: ArenaRule
    p1_squads: list[list[dict[str, Any]]]
    p2_squads: list[list[dict[str, Any]]]
    rng: random.Random
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    round_idx: int = 0  # 0..2
    p1_wins: int = 0
    p2_wins: int = 0
    current_state: BattleState | None = None
    rounds_summary: list[dict[str, Any]] = field(default_factory=list)
    played_uids: list[str] = field(default_factory=list)
    finished: bool = False
    winner_side: int | None = None
    is_sweep: bool = False
    settled_payload: dict[str, Any] | None = None
    settlement_message: str = ""


_ACTIVE_SESSIONS: dict[str, InteractiveCardSession] = {}
_USER_ACTIVE_SESSION_ID: dict[int, str] = {}


def _prune_expired_sessions() -> None:
    now = time.time()
    dead = [sid for sid, s in _ACTIVE_SESSIONS.items() if (now - s.updated_at) > SESSION_TTL_SEC]
    for sid in dead:
        sess = _ACTIVE_SESSIONS.pop(sid, None)
        if sess and _USER_ACTIVE_SESSION_ID.get(sess.user_id) == sid:
            _USER_ACTIVE_SESSION_ID.pop(sess.user_id, None)


def get_active_session_for_user(user_id: int) -> InteractiveCardSession | None:
    _prune_expired_sessions()
    sid = _USER_ACTIVE_SESSION_ID.get(user_id)
    if not sid:
        return None
    sess = _ACTIVE_SESSIONS.get(sid)
    if sess is None or sess.finished:
        _USER_ACTIVE_SESSION_ID.pop(user_id, None)
        return None
    return sess


def get_session_by_id(session_id: str, user_id: int) -> InteractiveCardSession | None:
    _prune_expired_sessions()
    sess = _ACTIVE_SESSIONS.get(session_id)
    if sess is None or sess.user_id != user_id:
        return None
    return sess


def _advance_to_playable_round(catalog: GameCatalog, sess: InteractiveCardSession) -> list[dict[str, Any]]:
    """Skip/forfeit empty squads until either a playable BattleState starts or the Bo3 finishes."""
    forfeit_notes: list[dict[str, Any]] = []
    while sess.round_idx < 3 and sess.p1_wins < 2 and sess.p2_wins < 2:
        sq1 = (sess.p1_squads[sess.round_idx] if sess.round_idx < len(sess.p1_squads) else [])[:3]
        sq2 = (sess.p2_squads[sess.round_idx] if sess.round_idx < len(sess.p2_squads) else [])[:3]
        label = BO3_SQUAD_LABELS[sess.round_idx]
        rno = sess.round_idx + 1

        if not sq1 and not sq2:
            rec = {
                "round_no": rno,
                "label": label,
                "winner_side": None,
                "forfeit": True,
                "turns": 0,
                "note": f"Ván {rno} ({label}): Cả hai đội trống — bỏ qua.",
            }
            sess.rounds_summary.append(rec)
            forfeit_notes.append(rec)
            sess.round_idx += 1
            continue
        if not sq1:
            sess.p2_wins += 1
            rec = {
                "round_no": rno,
                "label": label,
                "winner_side": 2,
                "forfeit": True,
                "turns": 0,
                "note": f"🏳️ Ván {rno} ({label}): {sess.p1_name} không có rồng — {sess.p2_name} thắng ván!",
            }
            sess.rounds_summary.append(rec)
            forfeit_notes.append(rec)
            sess.round_idx += 1
            continue
        if not sq2:
            sess.p1_wins += 1
            rec = {
                "round_no": rno,
                "label": label,
                "winner_side": 1,
                "forfeit": True,
                "turns": 0,
                "note": f"🏳️ Ván {rno} ({label}): {sess.p2_name} không có rồng — {sess.p1_name} thắng ván!",
            }
            sess.rounds_summary.append(rec)
            forfeit_notes.append(rec)
            sess.round_idx += 1
            continue

        st = create_battle(
            catalog,
            sess.rule,
            sess.p1_name,
            sq1,
            sess.p2_name,
            sq2,
            match_id=f"{sess.match_id}_r{rno}",
        )
        sess.current_state = st
        sess.played_uids.extend(u.uid for u in st.p1_team)
        return forfeit_notes

    # No more playable rounds -> conclude Bo3
    sess.current_state = None
    sess.finished = True
    if sess.p1_wins > sess.p2_wins:
        sess.winner_side = 1
    elif sess.p2_wins > sess.p1_wins:
        sess.winner_side = 2
    else:
        sess.winner_side = 1 if any(sess.p1_squads) else 2
    sess.is_sweep = (sess.p1_wins == 2 and sess.p2_wins == 0) or (sess.p2_wins == 2 and sess.p1_wins == 0)
    return forfeit_notes


def create_interactive_session(
    catalog: GameCatalog,
    *,
    user_id: int,
    p2_id: int | None,
    p1_name: str,
    p2_name: str,
    week_id: str,
    rule: ArenaRule,
    p1_squads: list[list[dict[str, Any]]],
    p2_squads: list[list[dict[str, Any]]],
    rng: random.Random | None = None,
) -> tuple[InteractiveCardSession, list[dict[str, Any]]]:
    _prune_expired_sessions()
    sid = uuid.uuid4().hex
    mid = uuid.uuid4().hex
    sess = InteractiveCardSession(
        session_id=sid,
        match_id=mid,
        user_id=user_id,
        p2_id=p2_id,
        p1_name=p1_name,
        p2_name=p2_name,
        week_id=week_id,
        rule=rule,
        p1_squads=p1_squads,
        p2_squads=p2_squads,
        rng=rng or random.Random(),
    )
    forfeits = _advance_to_playable_round(catalog, sess)
    if not sess.finished:
        _ACTIVE_SESSIONS[sid] = sess
        _USER_ACTIVE_SESSION_ID[user_id] = sid
    return sess, forfeits


def serialize_interactive_board(catalog: GameCatalog, sess: InteractiveCardSession) -> dict[str, Any]:
    st = sess.current_state
    round_no = min(3, sess.round_idx + 1)
    round_label = BO3_SQUAD_LABELS[min(2, sess.round_idx)]

    if st is None:
        return {
            "session_id": sess.session_id,
            "match_id": sess.match_id,
            "interactive": True,
            "finished": sess.finished,
            "winner_side": sess.winner_side,
            "is_sweep": sess.is_sweep,
            "p1_name": sess.p1_name,
            "p2_name": sess.p2_name,
            "p1_wins": sess.p1_wins,
            "p2_wins": sess.p2_wins,
            "round_no": round_no,
            "round_label": round_label,
            "rule_name": sess.rule.name_vi,
            "rule_desc": sess.rule.description_vi,
            "rounds_summary": list(sess.rounds_summary),
            "p1_team": [],
            "p2_team": [],
            "hand_skills": [],
            "swap_targets": [],
            "enemy_intent": None,
            "logs": [],
        }

    p1_act = st.active_unit(1)
    p2_act = st.active_unit(2)
    p1_team = [serialize_unit_meta_rich(catalog, u, defender=p2_act) for u in st.p1_team]
    p2_team = [serialize_unit_meta_rich(catalog, u, defender=p1_act, include_build=False) for u in st.p2_team]
    hand_skills = serialize_unit_skills(catalog, p1_act, defender=p2_act) if p1_act.alive else []
    swap_targets = [
        {"slot_index": i, "name_vi": u.name_vi, "hp": int(u.hp), "max_hp": int(u.max_hp)}
        for i, u in enumerate(st.p1_team)
        if i != st.p1_active and u.alive
    ]
    return {
        "session_id": sess.session_id,
        "match_id": sess.match_id,
        "interactive": True,
        "finished": sess.finished,
        "winner_side": sess.winner_side,
        "is_sweep": sess.is_sweep,
        "p1_name": sess.p1_name,
        "p2_name": sess.p2_name,
        "p1_wins": sess.p1_wins,
        "p2_wins": sess.p2_wins,
        "round_no": round_no,
        "round_label": round_label,
        "rule_name": sess.rule.name_vi,
        "rule_desc": sess.rule.description_vi,
        "rounds_summary": list(sess.rounds_summary),
        "turn": int(st.turn),
        "p1_active": int(st.p1_active),
        "p2_active": int(st.p2_active),
        "p1_team": p1_team,
        "p2_team": p2_team,
        "p1_synergies": list(st.p1_synergies),
        "p2_synergies": list(st.p2_synergies),
        "hand_skills": hand_skills,
        "swap_targets": swap_targets,
        "enemy_intent": build_enemy_intent(catalog, st),
        "logs": [ln.replace("**", "") for ln in st.logs[-12:]],
    }


def step_interactive_turn(
    catalog: GameCatalog,
    sess: InteractiveCardSession,
    action: dict[str, Any],
) -> dict[str, Any]:
    """Execute 1 tactical card turn (skill, swap, or auto_turn) on the server."""
    if sess.finished or sess.current_state is None:
        return {"turn_events": [], "turn_logs": [], "round_ended": None, "forfeits": [], "board": serialize_interactive_board(catalog, sess)}

    st = sess.current_state
    sess.updated_at = time.time()
    prev_log_len = len(st.logs)

    act_type = str(action.get("type") or "skill").strip().lower()
    if act_type == "auto_turn":
        p1_act = choose_ai_action(catalog, st, side=1)
    elif act_type == "swap":
        slot_idx = int(action.get("slot_index", -1))
        if not (0 <= slot_idx < len(st.p1_team)) or slot_idx == st.p1_active or not st.p1_team[slot_idx].alive:
            raise ValueError("Không thể đổi sang ô rồng này (rồng đã ngã hoặc đang xuất trận)!")
        p1_act = {"type": "swap", "slot_index": slot_idx}
    else:
        sk_id = str(action.get("skill_id") or "").strip()
        u1 = st.active_unit(1)
        unlocked = u1.unlocked_skills()
        if sk_id not in unlocked:
            raise ValueError("Kỹ năng này chưa được mở khóa hoặc không thuộc rồng đang xuất trận!")
        avail = u1.available_skills()
        if avail and sk_id not in avail:
            raise ValueError("Thẻ kỹ năng đang trong thời gian hồi chiêu!")
        p1_act = {"type": "skill", "skill_id": sk_id}

    p2_act = choose_ai_action(catalog, st, side=2)
    execute_battle_turn(catalog, st, p1_act, p2_act, rng=sess.rng)

    turn_events = list(st.turn_events)
    turn_logs = [ln.replace("**", "") for ln in st.logs[prev_log_len:]]
    post_turn_p1 = snapshot_side_rich(st.p1_team)
    post_turn_p2 = snapshot_side_rich(st.p2_team)
    post_turn_p1_active = int(st.p1_active)
    post_turn_p2_active = int(st.p2_active)

    round_ended: dict[str, Any] | None = None
    forfeits: list[dict[str, Any]] = []

    if st.winner_side is not None:
        rw = int(st.winner_side)
        if rw == 1:
            sess.p1_wins += 1
        else:
            sess.p2_wins += 1
        rno = sess.round_idx + 1
        label = BO3_SQUAD_LABELS[min(2, sess.round_idx)]
        round_ended = {
            "round_no": rno,
            "label": label,
            "winner_side": rw,
            "forfeit": False,
            "turns": int(st.turn),
            "note": f"Ván {rno} ({label}): {(sess.p1_name if rw == 1 else sess.p2_name)} thắng sau {st.turn} lượt!",
        }
        sess.rounds_summary.append(round_ended)
        sess.round_idx += 1
        forfeits = _advance_to_playable_round(catalog, sess)
        if sess.finished:
            _ACTIVE_SESSIONS.pop(sess.session_id, None)
            if _USER_ACTIVE_SESSION_ID.get(sess.user_id) == sess.session_id:
                _USER_ACTIVE_SESSION_ID.pop(sess.user_id, None)

    return {
        "turn_events": turn_events,
        "turn_logs": turn_logs,
        "post_turn": {
            "p1_active": post_turn_p1_active,
            "p2_active": post_turn_p2_active,
            "p1": post_turn_p1,
            "p2": post_turn_p2,
        },
        "round_ended": round_ended,
        "forfeits": forfeits,
        "board": serialize_interactive_board(catalog, sess),
    }


def auto_finish_interactive_session(catalog: GameCatalog, sess: InteractiveCardSession) -> dict[str, Any]:
    """Auto-play all remaining turns/rounds of an interactive session to completion."""
    rounds_ended: list[dict[str, Any]] = []
    all_logs: list[str] = []
    guard = 0
    while not sess.finished and guard < 200:
        guard += 1
        res = step_interactive_turn(catalog, sess, {"type": "auto_turn"})
        all_logs.extend(res["turn_logs"])
        if res["round_ended"]:
            rounds_ended.append(res["round_ended"])
        for f in res["forfeits"]:
            rounds_ended.append(f)
    return {
        "rounds_ended": rounds_ended,
        "logs": all_logs[-20:],
        "board": serialize_interactive_board(catalog, sess),
    }
