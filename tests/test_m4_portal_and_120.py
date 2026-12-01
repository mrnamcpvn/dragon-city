from __future__ import annotations

import random
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import create_battle, execute_battle_turn
from bot.engine.catalog import load_catalog
from web.app import app

ROOT = Path(__file__).resolve().parent.parent


def test_full_120_dragons_across_all_4_phases():
    c1 = load_catalog(ROOT / "data", active_phase=1)
    c2 = load_catalog(ROOT / "data", active_phase=2)
    c3 = load_catalog(ROOT / "data", active_phase=3)
    c4 = load_catalog(ROOT / "data", active_phase=4)

    assert len(c1.dragons) == 62
    assert len(c2.dragons) == 84
    assert len(c3.dragons) == 106
    assert len(c4.dragons) == 126
    assert c4.validate_integrity() == []

    counts: dict[str, int] = {}
    for d in c4.dragons.values():
        counts[d.rarity] = counts.get(d.rarity, 0) + 1
    assert counts == {"C": 8, "R": 19, "VR": 21, "E": 26, "L": 27, "M": 16, "H": 9}


def test_all_120_dragon_assets_present():
    c4 = load_catalog(ROOT / "data", active_phase=4)
    for d in c4.dragons.values():
        ddir = ROOT / "assets" / "dragons" / f"{d.id}_{d.slug}"
        for f in ("baby.webp", "warrior.webp", "lord.webp", "silhouette.webp"):
            assert (ddir / f).exists(), f"Missing asset for #{d.id}: {f}"


def test_phase2_to_4_signature_archetype_passives_execute():
    """Verify Karma, Ascended, Corrupted, Redemption, High Elemental & High Master Karma execute live."""
    c4 = load_catalog(ROOT / "data", active_phase=4)
    rule = RULES_BY_ID["open_masters"]

    # 1. KARMA (#095): force dodge with deterministic seed search -> charges x2.0 counter!
    dodged = False
    for seed in range(50):
        st = create_battle(c4, rule, "P1", [{"species_id": "095", "level": 40}], "P2", [{"species_id": "001", "level": 40}])
        execute_battle_turn(c4, st, {"type": "skill", "skill_id": "CH1"}, {"type": "skill", "skill_id": "FL1"}, rng=random.Random(seed))
        if st.active_unit(1).karma_charged:
            dodged = True
            # Next hit must trigger Karma x2.0!
            execute_battle_turn(c4, st, {"type": "skill", "skill_id": "SIG_095_S4"}, {"type": "skill", "skill_id": "FL1"}, rng=random.Random(99))
            assert any("NGHIỆP x2" in l for l in st.logs)
            break
    assert dodged, "Karma passive never triggered dodge!"

    # 2. ASCENDED (#097): sacrifices 20% HP, splashes enemy bench, heals entire ally team!
    st_asc = create_battle(
        c4, rule,
        "P1", [{"species_id": "097", "level": 40}, {"species_id": "001", "level": 40}],
        "P2", [{"species_id": "004", "level": 40}, {"species_id": "002", "level": 40}],
    )
    st_asc.p1_team[1].hp = 2000
    bench_enemy_pre = st_asc.p2_team[1].hp
    execute_battle_turn(c4, st_asc, {"type": "skill", "skill_id": "SIG_097_S4"}, {"type": "skill", "skill_id": "TE1"}, rng=random.Random(1))
    assert st_asc.p1_team[1].hp > 2000  # healed ally!
    assert st_asc.p2_team[1].hp < bench_enemy_pre  # splashed enemy bench!

    # 3. CORRUPTED (#111): blocks 100% first hit + 12% lifesteal on attack!
    st_cor = create_battle(c4, rule, "P1", [{"species_id": "111", "level": 40}], "P2", [{"species_id": "004", "level": 40}])
    assert st_cor.active_unit(1).titan_shield_active is True
    st_cor.active_unit(1).hp = 6000
    execute_battle_turn(c4, st_cor, {"type": "skill", "skill_id": "CH1"}, {"type": "skill", "skill_id": "TE4"}, rng=random.Random(2))
    assert st_cor.active_unit(1).titan_shield_active is False
    assert st_cor.active_unit(1).hp > 6000  # 0 dmg from shield + healed by 12% lifesteal!

    # 4. REDEMPTION (#114): revives fallen ally at 45% Max HP upon own KO!
    st_red = create_battle(
        c4, rule,
        "P1", [{"species_id": "114", "level": 40}, {"species_id": "001", "level": 40}],
        "P2", [{"species_id": "056", "level": 40, "stars": 5}],
    )
    st_red.p1_team[1].hp = 0  # already fallen ally!
    st_red.p1_team[0].hp = 50  # about to be KO'd
    execute_battle_turn(c4, st_red, {"type": "skill", "skill_id": "TI1"}, {"type": "skill", "skill_id": "SIG_056_S4"}, rng=random.Random(3))
    assert st_red.p1_team[1].alive is True
    assert st_red.p1_team[1].hp >= int(st_red.p1_team[1].max_hp * 0.40)
    assert any("hồi sinh" in l for l in st_red.logs)

    # 5. HIGH MASTER KARMA VIP (#120): grants 20% Shield to next ally on KO!
    st_vip = create_battle(
        c4, rule,
        "P1", [{"species_id": "120", "level": 40}, {"species_id": "001", "level": 40}],
        "P2", [{"species_id": "119", "level": 40, "stars": 5}],  # High Sovereign ignores Karma dodge!
    )
    st_vip.p1_team[0].hp = 50
    execute_battle_turn(c4, st_vip, {"type": "skill", "skill_id": "CH1"}, {"type": "skill", "skill_id": "SIG_119_S4"}, rng=random.Random(4))
    assert st_vip.p1_team[1].shield > 0
    assert any("truyền Khiên" in l for l in st_vip.logs)

    # 6. HIGH ELEMENTAL (#117): best_element_auto crits Flame x2.0 via Sea element!
    st_el = create_battle(c4, rule, "P1", [{"species_id": "117", "level": 40}], "P2", [{"species_id": "001", "level": 40}])
    execute_battle_turn(c4, st_el, {"type": "skill", "skill_id": "SIG_117_S4"}, {"type": "skill", "skill_id": "FL1"}, rng=random.Random(5))
    assert any("CRIT x2.0" in l for l in st_el.logs)


def test_web_portal_endpoints_120_dragons(tmp_path: Path):
    app.state.db_path = tmp_path / "portal.db"
    with TestClient(app) as client:
        r_home = client.get("/")
        assert r_home.status_code == 200
        assert "DRAGON REALM — WEB PORTAL" in r_home.text

        r_dragons = client.get("/api/portal/dragons")
        assert r_dragons.status_code == 200
        payload = r_dragons.json()
        assert payload["count"] == 126
        assert len(payload["elements"]) == 12

        r_live = client.get("/api/portal/live")
        assert r_live.status_code == 200
        assert "players" in r_live.json()

        r_gacha = client.post("/api/portal/demo_gacha")
        assert r_gacha.status_code == 200
        assert r_gacha.json()["tier"] in ("HEROIC", "MYTHIC", "LEGENDARY")

        r_wiki = client.get("/wiki")
        assert r_wiki.status_code == 200
        assert "DRAGON REALM — WIKI" in r_wiki.text
        assert "Hỏa Diệm Hội" in r_wiki.text
        assert "Thuần Khiết Long" in r_wiki.text
        assert "Ngọc Phượng Hoàng" in r_wiki.text
        assert "Happy Hour" in r_wiki.text
