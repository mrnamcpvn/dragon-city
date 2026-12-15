from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
import aiosqlite

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS players (
    user_id            INTEGER PRIMARY KEY,
    username           TEXT    NOT NULL DEFAULT '',
    gold               INTEGER NOT NULL DEFAULT 1500 CHECK (gold >= 0),
    food               INTEGER NOT NULL DEFAULT 500  CHECK (food >= 0),
    gems               INTEGER NOT NULL DEFAULT 30   CHECK (gems >= 0),
    vip_level          INTEGER NOT NULL DEFAULT 0,
    monthly_pass_until INTEGER NOT NULL DEFAULT 0,
    max_islands        INTEGER NOT NULL DEFAULT 1,
    vip_farm_unlocked  INTEGER NOT NULL DEFAULT 0,
    max_breed_slots    INTEGER NOT NULL DEFAULT 1,
    max_hatch_slots    INTEGER NOT NULL DEFAULT 2,
    max_storage_slots  INTEGER NOT NULL DEFAULT 50,
    extra_training_slots INTEGER NOT NULL DEFAULT 0,
    pity_breed         INTEGER NOT NULL DEFAULT 0,
    pity_gacha         INTEGER NOT NULL DEFAULT 0,
    golden_nets        INTEGER NOT NULL DEFAULT 0 CHECK (golden_nets >= 0),
    breed_stones       INTEGER NOT NULL DEFAULT 0 CHECK (breed_stones >= 0),
    arena_elo          INTEGER NOT NULL DEFAULT 1000,
    arena_coins        INTEGER NOT NULL DEFAULT 0 CHECK (arena_coins >= 0),
    guild_coins        INTEGER NOT NULL DEFAULT 0 CHECK (guild_coins >= 0),
    version            INTEGER NOT NULL DEFAULT 1,
    created_at         INTEGER NOT NULL,
    updated_at         INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS islands (
    island_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    slot_index  INTEGER NOT NULL CHECK (slot_index BETWEEN 1 AND 5),
    theme       TEXT    NOT NULL DEFAULT 'starter',
    unlocked_at INTEGER NOT NULL,
    UNIQUE(user_id, slot_index)
);

CREATE TABLE IF NOT EXISTS habitats (
    habitat_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id           INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    island_slot       INTEGER NOT NULL DEFAULT 1,
    grid_slot         INTEGER NOT NULL CHECK (grid_slot BETWEEN 1 AND 6),
    element           TEXT    NOT NULL,
    level             INTEGER NOT NULL DEFAULT 1 CHECK (level BETWEEN 1 AND 3),
    last_collected_at INTEGER NOT NULL,
    created_at        INTEGER NOT NULL,
    UNIQUE(user_id, island_slot, grid_slot)
);

CREATE TABLE IF NOT EXISTS farms (
    farm_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    slot_index INTEGER NOT NULL CHECK (slot_index BETWEEN 1 AND 12),
    crop_type  TEXT,
    started_at INTEGER NOT NULL DEFAULT 0,
    finish_at  INTEGER NOT NULL DEFAULT 0,
    claimed    INTEGER NOT NULL DEFAULT 1,
    UNIQUE(user_id, slot_index)
);

CREATE TABLE IF NOT EXISTS player_dragons (
    dragon_uid  TEXT    PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    species_id  TEXT    NOT NULL,
    nickname    TEXT,
    level       INTEGER NOT NULL DEFAULT 1 CHECK (level BETWEEN 1 AND 60),
    level_cap   INTEGER NOT NULL DEFAULT 40 CHECK (level_cap BETWEEN 20 AND 60),
    stars       INTEGER NOT NULL DEFAULT 0 CHECK (stars BETWEEN 0 AND 5),
    is_shiny      INTEGER NOT NULL DEFAULT 0,
    shiny_awakened INTEGER NOT NULL DEFAULT 0,
    habitat_id    INTEGER REFERENCES habitats(habitat_id) ON DELETE SET NULL,
    status      TEXT    NOT NULL DEFAULT 'IDLE' CHECK (status IN ('IDLE', 'BREEDING', 'EMPOWERING', 'ARENA')),
    trade_count INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_player_dragons_user ON player_dragons(user_id);
CREATE INDEX IF NOT EXISTS idx_player_dragons_habitat ON player_dragons(habitat_id);

CREATE TABLE IF NOT EXISTS breeding_slots (
    slot_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id           INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    slot_index        INTEGER NOT NULL CHECK (slot_index BETWEEN 1 AND 2),
    parent1_uid       TEXT    NOT NULL REFERENCES player_dragons(dragon_uid),
    parent2_uid       TEXT    NOT NULL REFERENCES player_dragons(dragon_uid),
    result_species_id TEXT    NOT NULL,
    result_shiny      INTEGER NOT NULL DEFAULT 0,
    started_at        INTEGER NOT NULL,
    finish_at         INTEGER NOT NULL,
    claimed           INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_breeding_active ON breeding_slots(user_id, claimed);

CREATE TABLE IF NOT EXISTS hatchery_slots (
    slot_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    slot_index INTEGER NOT NULL CHECK (slot_index BETWEEN 1 AND 4),
    species_id TEXT    NOT NULL,
    is_shiny   INTEGER NOT NULL DEFAULT 0,
    source     TEXT    NOT NULL DEFAULT 'BREED',
    started_at INTEGER NOT NULL,
    finish_at  INTEGER NOT NULL,
    claimed    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_hatchery_active ON hatchery_slots(user_id, claimed);

CREATE TABLE IF NOT EXISTS player_orbs (
    user_id    INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    species_id TEXT    NOT NULL,
    amount     INTEGER NOT NULL DEFAULT 0 CHECK (amount >= 0),
    PRIMARY KEY (user_id, species_id)
);

CREATE TABLE IF NOT EXISTS trade_offers (
    trade_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    proposer_id     INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    target_id       INTEGER REFERENCES players(user_id) ON DELETE SET NULL,
    acceptor_id     INTEGER REFERENCES players(user_id) ON DELETE SET NULL,
    give_species_id TEXT    NOT NULL,
    want_species_id TEXT    NOT NULL,
    amount          INTEGER NOT NULL CHECK (amount > 0),
    proposer_tax    INTEGER NOT NULL DEFAULT 0,
    acceptor_tax    INTEGER NOT NULL DEFAULT 0,
    status          TEXT    NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'COMPLETED', 'CANCELLED')),
    version         INTEGER NOT NULL DEFAULT 1,
    created_at      INTEGER NOT NULL,
    completed_at    INTEGER
);

CREATE TABLE IF NOT EXISTS wild_spawns (
    spawn_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id     INTEGER NOT NULL,
    species_id     TEXT    NOT NULL,
    is_shiny       INTEGER NOT NULL DEFAULT 0,
    answer_element TEXT    NOT NULL,
    claimed_by     INTEGER REFERENCES players(user_id),
    spawned_at     INTEGER NOT NULL,
    expires_at     INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wild_spawns_open ON wild_spawns(channel_id, claimed_by, expires_at);

CREATE TABLE IF NOT EXISTS wild_spawn_tracker (
    channel_id        INTEGER PRIMARY KEY,
    msg_count         INTEGER NOT NULL DEFAULT 0,
    last_spawn_ts     INTEGER NOT NULL DEFAULT 0,
    next_interval_sec INTEGER NOT NULL DEFAULT 2700,
    updated_at        INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS heroic_races (
    race_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    season_no        INTEGER NOT NULL UNIQUE,
    heroic_species_id TEXT   NOT NULL,
    starts_at        INTEGER NOT NULL,
    ends_at          INTEGER NOT NULL,
    max_lap          INTEGER NOT NULL DEFAULT 15,
    status           TEXT    NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('SCHEDULED', 'ACTIVE', 'SETTLED'))
);

CREATE TABLE IF NOT EXISTS race_progress (
    race_id            INTEGER NOT NULL REFERENCES heroic_races(race_id) ON DELETE CASCADE,
    user_id            INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    lap                INTEGER NOT NULL DEFAULT 1 CHECK (lap >= 1),
    node               INTEGER NOT NULL DEFAULT 1 CHECK (node BETWEEN 1 AND 4),
    task_progress_json TEXT    NOT NULL DEFAULT '{}',
    pool_json          TEXT    NOT NULL DEFAULT '{}',
    finished_at        INTEGER,
    rewarded           INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (race_id, user_id)
);

CREATE TABLE IF NOT EXISTS arena_matches (
    match_id   TEXT    PRIMARY KEY,
    week_id    TEXT    NOT NULL,
    rule_id    TEXT    NOT NULL,
    p1_id      INTEGER NOT NULL REFERENCES players(user_id),
    p2_id      INTEGER,
    state_json TEXT    NOT NULL,
    winner_id  INTEGER,
    version    INTEGER NOT NULL DEFAULT 1,
    rewarded   INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS arena_energy (
    user_id        INTEGER PRIMARY KEY REFERENCES players(user_id) ON DELETE CASCADE,
    energy         INTEGER NOT NULL DEFAULT 6 CHECK (energy >= 0),
    last_regen_at  INTEGER NOT NULL,
    last_battle_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS currency_ledger (
    tx_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    currency      TEXT    NOT NULL CHECK (currency IN ('gold', 'food', 'gems')),
    delta         INTEGER NOT NULL,
    balance_after INTEGER NOT NULL CHECK (balance_after >= 0),
    reason        TEXT    NOT NULL,
    ref_id        TEXT,
    created_at    INTEGER NOT NULL,
    UNIQUE(user_id, currency, ref_id)
);
CREATE INDEX IF NOT EXISTS idx_ledger_user ON currency_ledger(user_id, created_at);

CREATE TABLE IF NOT EXISTS player_arena_teams (
    user_id    INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    slot_index INTEGER NOT NULL CHECK (slot_index BETWEEN 1 AND 3),
    dragon_uid TEXT    NOT NULL REFERENCES player_dragons(dragon_uid) ON DELETE CASCADE,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, slot_index),
    UNIQUE (user_id, dragon_uid)
);
CREATE INDEX IF NOT EXISTS idx_arena_teams_user ON player_arena_teams(user_id, slot_index);

CREATE TABLE IF NOT EXISTS player_arena_squads (
    user_id     INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    squad_index INTEGER NOT NULL CHECK (squad_index BETWEEN 1 AND 3),
    slot_index  INTEGER NOT NULL CHECK (slot_index BETWEEN 1 AND 3),
    dragon_uid  TEXT    NOT NULL REFERENCES player_dragons(dragon_uid) ON DELETE CASCADE,
    updated_at  INTEGER NOT NULL,
    PRIMARY KEY (user_id, squad_index, slot_index),
    UNIQUE (user_id, dragon_uid)
);
CREATE INDEX IF NOT EXISTS idx_arena_squads_user ON player_arena_squads(user_id, squad_index, slot_index);

CREATE TABLE IF NOT EXISTS dragon_custom_skills (
    dragon_uid  TEXT    NOT NULL REFERENCES player_dragons(dragon_uid) ON DELETE CASCADE,
    slot_index  INTEGER NOT NULL CHECK (slot_index BETWEEN 0 AND 3),
    skill_id    TEXT    NOT NULL,
    skill_level INTEGER NOT NULL DEFAULT 1 CHECK (skill_level BETWEEN 1 AND 5),
    updated_at  INTEGER NOT NULL,
    PRIMARY KEY (dragon_uid, slot_index)
);
CREATE INDEX IF NOT EXISTS idx_dragon_custom_skills_uid ON dragon_custom_skills(dragon_uid);

CREATE TABLE IF NOT EXISTS skill_training_slots (
    training_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    dragon_uid      TEXT    NOT NULL REFERENCES player_dragons(dragon_uid) ON DELETE CASCADE,
    slot_index      INTEGER NOT NULL CHECK (slot_index BETWEEN 0 AND 3),
    action_type     TEXT    NOT NULL DEFAULT 'UPGRADE' CHECK (action_type IN ('UPGRADE', 'LEARN')),
    target_skill_id TEXT    NOT NULL,
    target_level    INTEGER NOT NULL CHECK (target_level BETWEEN 1 AND 5),
    started_at      INTEGER NOT NULL,
    finish_at       INTEGER NOT NULL,
    claimed         INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_skill_training_active ON skill_training_slots(user_id, claimed);
CREATE INDEX IF NOT EXISTS idx_skill_training_dragon ON skill_training_slots(dragon_uid, claimed);

CREATE TABLE IF NOT EXISTS farm_shields (
    user_id        INTEGER PRIMARY KEY REFERENCES players(user_id) ON DELETE CASCADE,
    shield_until   INTEGER NOT NULL DEFAULT 0,
    last_raided_at INTEGER NOT NULL DEFAULT 0,
    updated_at     INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS farm_stolen_pool (
    farm_id     INTEGER PRIMARY KEY REFERENCES farms(farm_id) ON DELETE CASCADE,
    stolen_food INTEGER NOT NULL DEFAULT 0 CHECK (stolen_food >= 0)
);

CREATE TABLE IF NOT EXISTS farm_raids (
    raid_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    day_key           TEXT    NOT NULL,
    attacker_id       INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    target_id         INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    source            TEXT    NOT NULL CHECK (source IN ('FARM', 'VAULT')),
    outcome           TEXT    NOT NULL CHECK (outcome IN ('SUCCESS', 'CAUGHT')),
    food_stolen       INTEGER NOT NULL DEFAULT 0,
    penalty_gold      INTEGER NOT NULL DEFAULT 0,
    guard_dragon_name TEXT    NOT NULL DEFAULT '',
    created_at        INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_farm_raids_attacker ON farm_raids(day_key, attacker_id);
CREATE INDEX IF NOT EXISTS idx_farm_raids_target ON farm_raids(day_key, target_id, outcome);

CREATE TABLE IF NOT EXISTS dungeon_progress (
    user_id       INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    week_id       TEXT    NOT NULL,
    dungeon_id    TEXT    NOT NULL,
    cleared_stage INTEGER NOT NULL DEFAULT 0 CHECK (cleared_stage BETWEEN 0 AND 10),
    updated_at    INTEGER NOT NULL,
    PRIMARY KEY (user_id, week_id, dungeon_id)
);

CREATE TABLE IF NOT EXISTS campaign_progress (
    user_id        INTEGER PRIMARY KEY REFERENCES players(user_id) ON DELETE CASCADE,
    highest_map    INTEGER NOT NULL DEFAULT 1,
    highest_node   INTEGER NOT NULL DEFAULT 0,
    total_clears   INTEGER NOT NULL DEFAULT 0,
    updated_at     INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS campaign_node_clears (
    user_id     INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    map_id      INTEGER NOT NULL,
    node_no     INTEGER NOT NULL CHECK (node_no BETWEEN 1 AND 40),
    squad_count INTEGER NOT NULL DEFAULT 1,
    cleared_at  INTEGER NOT NULL,
    PRIMARY KEY (user_id, map_id, node_no)
);

CREATE TABLE IF NOT EXISTS campaign_energy (
    user_id        INTEGER PRIMARY KEY REFERENCES players(user_id) ON DELETE CASCADE,
    energy         INTEGER NOT NULL DEFAULT 10 CHECK (energy >= 0),
    last_regen_at  INTEGER NOT NULL,
    last_battle_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS campaign_squads (
    user_id     INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    squad_index INTEGER NOT NULL CHECK (squad_index BETWEEN 1 AND 3),
    slot_index  INTEGER NOT NULL CHECK (slot_index BETWEEN 1 AND 3),
    dragon_uid  TEXT    NOT NULL REFERENCES player_dragons(dragon_uid) ON DELETE CASCADE,
    updated_at  INTEGER NOT NULL,
    PRIMARY KEY (user_id, squad_index, slot_index),
    UNIQUE (user_id, dragon_uid)
);
CREATE INDEX IF NOT EXISTS idx_campaign_squads_user ON campaign_squads(user_id, squad_index, slot_index);

CREATE TABLE IF NOT EXISTS world_bosses (
    boss_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    day_key      TEXT    NOT NULL UNIQUE,
    species_id   TEXT    NOT NULL,
    boss_name    TEXT    NOT NULL,
    max_hp       INTEGER NOT NULL,
    current_hp   INTEGER NOT NULL CHECK (current_hp >= 0),
    boss_level   INTEGER NOT NULL DEFAULT 30,
    status       TEXT    NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'DEFEATED')),
    killer_id    INTEGER REFERENCES players(user_id),
    spawned_at   INTEGER NOT NULL,
    defeated_at  INTEGER
);

CREATE TABLE IF NOT EXISTS world_boss_attacks (
    boss_id       INTEGER NOT NULL REFERENCES world_bosses(boss_id) ON DELETE CASCADE,
    user_id       INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    total_damage          INTEGER NOT NULL DEFAULT 0,
    attacks_used          INTEGER NOT NULL DEFAULT 0,
    extra_attempts_bought INTEGER NOT NULL DEFAULT 0,
    last_hit_at           INTEGER NOT NULL DEFAULT 0,
    claimed_clear INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (boss_id, user_id)
);

CREATE TABLE IF NOT EXISTS market_listings (
    listing_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    seller_id      INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    buyer_id       INTEGER REFERENCES players(user_id) ON DELETE SET NULL,
    item_type      TEXT    NOT NULL CHECK (item_type IN ('DRAGON', 'FOOD', 'EQUIPMENT')),
    dragon_uid     TEXT    REFERENCES player_dragons(dragon_uid) ON DELETE CASCADE,
    equipment_uid  TEXT    REFERENCES player_equipment(equip_uid) ON DELETE CASCADE,
    food_amount    INTEGER NOT NULL DEFAULT 0 CHECK (food_amount >= 0),
    price_currency TEXT    NOT NULL CHECK (price_currency IN ('gold', 'gems')),
    price_amount   INTEGER NOT NULL CHECK (price_amount > 0),
    status         TEXT    NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'COMPLETED', 'CANCELLED')),
    version        INTEGER NOT NULL DEFAULT 1,
    created_at     INTEGER NOT NULL,
    sold_at        INTEGER
);
CREATE INDEX IF NOT EXISTS idx_market_listings_open ON market_listings(status, item_type, created_at);
CREATE INDEX IF NOT EXISTS idx_market_listings_dragon ON market_listings(dragon_uid, status);

CREATE TABLE IF NOT EXISTS expedition_missions (
    mission_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    zone_id       TEXT    NOT NULL,
    duration_h    INTEGER NOT NULL CHECK (duration_h IN (4, 8, 12)),
    dragon1_uid   TEXT    NOT NULL REFERENCES player_dragons(dragon_uid) ON DELETE CASCADE,
    dragon2_uid   TEXT    REFERENCES player_dragons(dragon_uid) ON DELETE CASCADE,
    dragon3_uid   TEXT    REFERENCES player_dragons(dragon_uid) ON DELETE CASCADE,
    bonus_pct     INTEGER NOT NULL DEFAULT 0,
    started_at    INTEGER NOT NULL,
    finish_at     INTEGER NOT NULL,
    claimed       INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_expeditions_active ON expedition_missions(user_id, claimed);

CREATE TABLE IF NOT EXISTS player_vip_stats (
    user_id      INTEGER PRIMARY KEY REFERENCES players(user_id) ON DELETE CASCADE,
    donated_gems INTEGER NOT NULL DEFAULT 0 CHECK (donated_gems >= 0),
    updated_at   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS monthly_vip_donations (
    month_key    TEXT    NOT NULL,
    user_id      INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    donated_gems INTEGER NOT NULL DEFAULT 0 CHECK (donated_gems >= 0),
    updated_at   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (month_key, user_id)
);
CREATE INDEX IF NOT EXISTS idx_monthly_vip_donations_rank
    ON monthly_vip_donations(month_key, donated_gems DESC, updated_at ASC);

CREATE TABLE IF NOT EXISTS monthly_donate_payouts (
    month_key         TEXT    NOT NULL,
    rank              INTEGER NOT NULL CHECK (rank BETWEEN 1 AND 3),
    user_id           INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    dragon_species_id TEXT    NOT NULL,
    dragon_uid        TEXT    NOT NULL,
    summary_vi        TEXT    NOT NULL DEFAULT '',
    granted_at        INTEGER NOT NULL,
    PRIMARY KEY (month_key, rank)
);

CREATE TABLE IF NOT EXISTS server_runtime_flags (
    flag_key   TEXT    PRIMARY KEY,
    flag_int   INTEGER NOT NULL DEFAULT 0,
    note       TEXT    NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS dragon_ranks (
    dragon_uid    TEXT    PRIMARY KEY REFERENCES player_dragons(dragon_uid) ON DELETE CASCADE,
    kills         INTEGER NOT NULL DEFAULT 0 CHECK (kills >= 0),
    unlocked_tier INTEGER NOT NULL DEFAULT 1 CHECK (unlocked_tier BETWEEN 1 AND 11),
    updated_at    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS dragon_tempering (
    dragon_uid TEXT    PRIMARY KEY REFERENCES player_dragons(dragon_uid) ON DELETE CASCADE,
    hp_lv      INTEGER NOT NULL DEFAULT 0 CHECK (hp_lv BETWEEN 0 AND 30),
    atk_lv     INTEGER NOT NULL DEFAULT 0 CHECK (atk_lv BETWEEN 0 AND 30),
    spd_lv     INTEGER NOT NULL DEFAULT 0 CHECK (spd_lv BETWEEN 0 AND 20),
    crit_lv    INTEGER NOT NULL DEFAULT 0 CHECK (crit_lv BETWEEN 0 AND 20),
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS player_element_shrines (
    user_id    INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    element    TEXT    NOT NULL,
    level      INTEGER NOT NULL DEFAULT 0 CHECK (level BETWEEN 0 AND 25),
    updated_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, element)
);

CREATE TABLE IF NOT EXISTS player_gold_vault_daily (
    user_id      INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    day_key      TEXT    NOT NULL,
    item_id      TEXT    NOT NULL,
    bought_count INTEGER NOT NULL DEFAULT 0 CHECK (bought_count >= 0),
    updated_at   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day_key, item_id)
);

CREATE TABLE IF NOT EXISTS player_gold_buffs (
    user_id    INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    buff_id    TEXT    NOT NULL,
    expires_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, buff_id)
);

CREATE TABLE IF NOT EXISTS player_perks (
    user_id   INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    perk_type TEXT    NOT NULL CHECK (perk_type IN ('phoenix', 'damage', 'health', 'breeding')),
    amount    INTEGER NOT NULL DEFAULT 0 CHECK (amount >= 0),
    PRIMARY KEY (user_id, perk_type)
);

CREATE TABLE IF NOT EXISTS dragon_perks (
    dragon_uid TEXT    NOT NULL REFERENCES player_dragons(dragon_uid) ON DELETE CASCADE,
    slot_index INTEGER NOT NULL CHECK (slot_index IN (1, 2)),
    perk_type  TEXT    NOT NULL CHECK (perk_type IN ('phoenix', 'damage', 'health', 'breeding')),
    perk_level INTEGER NOT NULL DEFAULT 1 CHECK (perk_level BETWEEN 1 AND 3),
    updated_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (dragon_uid, slot_index),
    UNIQUE (dragon_uid, perk_type)
);
CREATE INDEX IF NOT EXISTS idx_dragon_perks_uid ON dragon_perks(dragon_uid);

CREATE TABLE IF NOT EXISTS collection_claims (
    user_id       INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    collection_id TEXT    NOT NULL,
    claimed_at    INTEGER NOT NULL,
    PRIMARY KEY (user_id, collection_id)
);

CREATE TABLE IF NOT EXISTS player_joker_orbs (
    user_id INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    rarity  TEXT    NOT NULL CHECK (rarity IN ('C', 'R', 'VR', 'E', 'L', 'M', 'H')),
    amount  INTEGER NOT NULL DEFAULT 0 CHECK (amount >= 0),
    PRIMARY KEY (user_id, rarity)
);

CREATE TABLE IF NOT EXISTS alliances (
    alliance_id TEXT    PRIMARY KEY,
    name_vi     TEXT    NOT NULL,
    emoji       TEXT    NOT NULL,
    motto_vi    TEXT    NOT NULL,
    wins        INTEGER NOT NULL DEFAULT 0 CHECK (wins >= 0)
);

CREATE TABLE IF NOT EXISTS alliance_members (
    user_id        INTEGER PRIMARY KEY REFERENCES players(user_id) ON DELETE CASCADE,
    alliance_id    TEXT    NOT NULL REFERENCES alliances(alliance_id),
    joined_at      INTEGER NOT NULL,
    last_switch_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_alliance_members_aid ON alliance_members(alliance_id);

CREATE TABLE IF NOT EXISTS alliance_cycles (
    cycle_id           TEXT    PRIMARY KEY,
    theme_id           TEXT    NOT NULL,
    starts_at          INTEGER NOT NULL,
    ends_at            INTEGER NOT NULL,
    winner_alliance_id TEXT,
    settled            INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS alliance_scores (
    cycle_id      TEXT    NOT NULL REFERENCES alliance_cycles(cycle_id) ON DELETE CASCADE,
    alliance_id   TEXT    NOT NULL REFERENCES alliances(alliance_id),
    user_id       INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    points        INTEGER NOT NULL DEFAULT 0 CHECK (points >= 0),
    claimed_chest INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (cycle_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_alliance_scores_cycle ON alliance_scores(cycle_id, alliance_id);

CREATE TABLE IF NOT EXISTS alliance_member_profiles (
    user_id              INTEGER PRIMARY KEY REFERENCES players(user_id) ON DELETE CASCADE,
    role                 TEXT    NOT NULL DEFAULT 'member' CHECK (role IN ('leader', 'co_leader', 'elder', 'member')),
    total_points         INTEGER NOT NULL DEFAULT 0 CHECK (total_points >= 0),
    kicked_from_alliance TEXT,
    kicked_until         INTEGER NOT NULL DEFAULT 0,
    updated_at           INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS alliance_meta (
    alliance_id     TEXT    PRIMARY KEY REFERENCES alliances(alliance_id) ON DELETE CASCADE,
    notice_vi       TEXT    NOT NULL DEFAULT '',
    total_xp        INTEGER NOT NULL DEFAULT 0 CHECK (total_xp >= 0),
    guild_fund      INTEGER NOT NULL DEFAULT 0 CHECK (guild_fund >= 0),
    boss_energy     INTEGER NOT NULL DEFAULT 0 CHECK (boss_energy >= 0),
    boss_aura_until INTEGER NOT NULL DEFAULT 0,
    xp_reset_v2     INTEGER NOT NULL DEFAULT 1,
    updated_by      INTEGER,
    updated_at      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS player_daily_streaks (
    user_id          INTEGER PRIMARY KEY REFERENCES players(user_id) ON DELETE CASCADE,
    streak_day       INTEGER NOT NULL DEFAULT 0 CHECK (streak_day BETWEEN 0 AND 7),
    total_checkins   INTEGER NOT NULL DEFAULT 0 CHECK (total_checkins >= 0),
    last_checkin_day TEXT,
    updated_at       INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS player_quest_progress (
    user_id     INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    period_key  TEXT    NOT NULL,
    quest_id    TEXT    NOT NULL,
    progress    INTEGER NOT NULL DEFAULT 0 CHECK (progress >= 0),
    claimed     INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, period_key, quest_id)
);

CREATE TABLE IF NOT EXISTS player_dragon_pass (
    user_id            INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    season_key         TEXT    NOT NULL,
    points             INTEGER NOT NULL DEFAULT 0 CHECK (points >= 0),
    claimed_tiers_json TEXT    NOT NULL DEFAULT '[]',
    updated_at         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, season_key)
);

CREATE TABLE IF NOT EXISTS live_duels (
    duel_id        TEXT    PRIMARY KEY,
    p1_id          INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    p1_name        TEXT    NOT NULL DEFAULT '',
    p2_id          INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    p2_name        TEXT    NOT NULL DEFAULT '',
    wager_gold     INTEGER NOT NULL DEFAULT 0 CHECK (wager_gold >= 0),
    status         TEXT    NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'ACTIVE', 'SETTLED', 'CANCELLED')),
    winner_side    INTEGER,
    created_at     INTEGER NOT NULL,
    settled_at     INTEGER
);

CREATE TABLE IF NOT EXISTS live_duel_bets (
    duel_id        TEXT    NOT NULL REFERENCES live_duels(duel_id) ON DELETE CASCADE,
    user_id        INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    username       TEXT    NOT NULL DEFAULT '',
    side           INTEGER NOT NULL CHECK (side IN (1, 2)),
    amount_gold    INTEGER NOT NULL CHECK (amount_gold > 0),
    created_at     INTEGER NOT NULL,
    PRIMARY KEY (duel_id, user_id)
);

CREATE TABLE IF NOT EXISTS server_auctions (
    auction_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created_by         INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    reward_type        TEXT    NOT NULL CHECK (reward_type IN ('dragon', 'dragon_shiny', 'joker', 'perk', 'golden_net', 'breed_stone')),
    reward_code        TEXT    NOT NULL DEFAULT '',
    reward_amount      INTEGER NOT NULL DEFAULT 1 CHECK (reward_amount >= 1),
    title_vi           TEXT    NOT NULL DEFAULT '',
    start_price        INTEGER NOT NULL CHECK (start_price > 0),
    min_increment      INTEGER NOT NULL DEFAULT 500 CHECK (min_increment > 0),
    current_bid        INTEGER NOT NULL DEFAULT 0,
    highest_bidder_id  INTEGER REFERENCES players(user_id) ON DELETE SET NULL,
    highest_bidder_name TEXT   NOT NULL DEFAULT '',
    bid_count          INTEGER NOT NULL DEFAULT 0,
    status             TEXT    NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'SETTLED', 'EXPIRED', 'CANCELLED')),
    ends_at            INTEGER NOT NULL,
    created_at         INTEGER NOT NULL,
    settled_at         INTEGER
);

CREATE TABLE IF NOT EXISTS roguelike_runs (
    user_id            INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    week_id            TEXT    NOT NULL,
    current_floor      INTEGER NOT NULL DEFAULT 1 CHECK (current_floor >= 1),
    status             TEXT    NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'PICK_RELIC', 'DEFEATED')),
    team_json          TEXT    NOT NULL DEFAULT '[]',
    team_hp_json       TEXT    NOT NULL DEFAULT '[]',
    relics_json        TEXT    NOT NULL DEFAULT '[]',
    pending_relics_json TEXT   NOT NULL DEFAULT '[]',
    total_gold_earned  INTEGER NOT NULL DEFAULT 0,
    total_food_earned  INTEGER NOT NULL DEFAULT 0,
    updated_at         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, week_id)
);

CREATE TABLE IF NOT EXISTS roguelike_weekly_records (
    week_id            TEXT    NOT NULL,
    user_id            INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    username           TEXT    NOT NULL DEFAULT '',
    best_floor         INTEGER NOT NULL DEFAULT 0,
    best_floor_rewarded INTEGER NOT NULL DEFAULT 0,
    updated_at         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (week_id, user_id)
);

CREATE TABLE IF NOT EXISTS web_login_codes (
    code        TEXT    PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    expires_at  INTEGER NOT NULL,
    used        INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS wild_spawn_attempts (
    spawn_id            INTEGER NOT NULL REFERENCES wild_spawns(spawn_id) ON DELETE CASCADE,
    user_id             INTEGER NOT NULL,
    locked              INTEGER NOT NULL DEFAULT 0,
    verified            INTEGER NOT NULL DEFAULT 0,
    last_attempt_ms     INTEGER NOT NULL DEFAULT 0,
    attempts_count      INTEGER NOT NULL DEFAULT 0,
    challenge_code      TEXT    NOT NULL DEFAULT '',
    challenge_mode      TEXT    NOT NULL DEFAULT '',
    challenge_issued_ms INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (spawn_id, user_id)
);

CREATE TABLE IF NOT EXISTS wild_catch_audit (
    audit_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    spawn_id        INTEGER NOT NULL,
    user_id         INTEGER NOT NULL,
    username        TEXT    NOT NULL DEFAULT '',
    species_id      TEXT    NOT NULL DEFAULT '',
    rarity          TEXT    NOT NULL DEFAULT '',
    outcome         TEXT    NOT NULL,
    button_click_ms INTEGER NOT NULL DEFAULT 0,
    typing_ms       INTEGER NOT NULL DEFAULT 0,
    reaction_ms     INTEGER NOT NULL DEFAULT 0,
    flagged_bot     INTEGER NOT NULL DEFAULT 0,
    created_at      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS harvest_guard_state (
    user_id               INTEGER PRIMARY KEY REFERENCES players(user_id) ON DELETE CASCADE,
    suspicion_score       INTEGER NOT NULL DEFAULT 0,
    clean_streak          INTEGER NOT NULL DEFAULT 0,
    actions_since_captcha INTEGER NOT NULL DEFAULT 0,
    challenge_required    INTEGER NOT NULL DEFAULT 0,
    pending_code          TEXT    NOT NULL DEFAULT '',
    pending_action        TEXT    NOT NULL DEFAULT '',
    pending_sent_ms       INTEGER NOT NULL DEFAULT 0,
    pending_expires_at    INTEGER NOT NULL DEFAULT 0,
    failed_streak         INTEGER NOT NULL DEFAULT 0,
    locked_until          INTEGER NOT NULL DEFAULT 0,
    last_verified_at      INTEGER NOT NULL DEFAULT 0,
    last_action_at        INTEGER NOT NULL DEFAULT 0,
    last_action_type      TEXT    NOT NULL DEFAULT '',
    updated_at            INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS harvest_audit (
    audit_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL,
    username        TEXT    NOT NULL DEFAULT '',
    action          TEXT    NOT NULL,
    source          TEXT    NOT NULL DEFAULT 'discord',
    outcome         TEXT    NOT NULL,
    reaction_ms     INTEGER NOT NULL DEFAULT 0,
    interval_sec    INTEGER NOT NULL DEFAULT 0,
    suspicion_score INTEGER NOT NULL DEFAULT 0,
    flagged_bot     INTEGER NOT NULL DEFAULT 0,
    reason          TEXT    NOT NULL DEFAULT '',
    created_at      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_harvest_audit_user ON harvest_audit(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_harvest_audit_flagged ON harvest_audit(flagged_bot, created_at);

-- ==================== BIG UPDATE: ELO WAR, RESONANCE CRYSTAL (9 ANCHORS), MULTI-BAR BOSS, TAVERN BOUNTY, ETERNAL ABYSS ====================

CREATE TABLE IF NOT EXISTS arena_tribute_claims (
    user_id        INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    day_key        TEXT    NOT NULL,
    elo_snapshot   INTEGER NOT NULL DEFAULT 1000,
    rank_snapshot  INTEGER NOT NULL DEFAULT 0,
    coins_granted  INTEGER NOT NULL DEFAULT 0,
    gold_granted   INTEGER NOT NULL DEFAULT 0,
    claimed_at     INTEGER NOT NULL,
    PRIMARY KEY (user_id, day_key)
);

CREATE TABLE IF NOT EXISTS arena_shop_purchases (
    user_id    INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    week_id    TEXT    NOT NULL,
    item_id    TEXT    NOT NULL,
    qty        INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, week_id, item_id)
);

CREATE TABLE IF NOT EXISTS resonance_crystal_state (
    user_id     INTEGER PRIMARY KEY REFERENCES players(user_id) ON DELETE CASCADE,
    extra_slots INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS resonance_crystal_slots (
    user_id        INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    slot_index     INTEGER NOT NULL CHECK (slot_index >= 1 AND slot_index <= 12),
    dragon_uid     TEXT    REFERENCES player_dragons(dragon_uid) ON DELETE SET NULL,
    cooldown_until INTEGER NOT NULL DEFAULT 0,
    assigned_at    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, slot_index)
);
CREATE INDEX IF NOT EXISTS idx_res_slots_dragon ON resonance_crystal_slots(dragon_uid);

CREATE TABLE IF NOT EXISTS world_boss_milestone_claims (
    boss_id       INTEGER NOT NULL REFERENCES world_bosses(boss_id) ON DELETE CASCADE,
    user_id       INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    milestone_key TEXT    NOT NULL,
    claimed_at    INTEGER NOT NULL,
    PRIMARY KEY (boss_id, user_id, milestone_key)
);

CREATE TABLE IF NOT EXISTS tavern_daily_meta (
    user_id        INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    day_key        TEXT    NOT NULL,
    refreshes_used INTEGER NOT NULL DEFAULT 0,
    updated_at     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day_key)
);

CREATE TABLE IF NOT EXISTS tavern_bounties (
    bounty_id        TEXT    PRIMARY KEY,
    user_id          INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    day_key          TEXT    NOT NULL,
    stars            INTEGER NOT NULL CHECK (stars BETWEEN 3 AND 7),
    title_vi         TEXT    NOT NULL,
    req_count        INTEGER NOT NULL DEFAULT 1,
    req_min_rarity   TEXT    NOT NULL DEFAULT 'C',
    req_element      TEXT,
    duration_sec     INTEGER NOT NULL DEFAULT 7200,
    reward_json      TEXT    NOT NULL DEFAULT '{}',
    status           TEXT    NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'RUNNING', 'CLAIMED')),
    dragon_uids_json TEXT    NOT NULL DEFAULT '[]',
    started_at       INTEGER NOT NULL DEFAULT 0,
    finish_at        INTEGER NOT NULL DEFAULT 0,
    claimed_at       INTEGER NOT NULL DEFAULT 0,
    created_at       INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_tavern_user_day ON tavern_bounties(user_id, day_key, status);

CREATE TABLE IF NOT EXISTS abyss_progress (
    user_id         INTEGER PRIMARY KEY REFERENCES players(user_id) ON DELETE CASCADE,
    highest_floor   INTEGER NOT NULL DEFAULT 0,
    attempts_today  INTEGER NOT NULL DEFAULT 0,
    attempt_day_key TEXT    NOT NULL DEFAULT '',
    updated_at      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS abyss_first_clears (
    user_id    INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    floor_no   INTEGER NOT NULL CHECK (floor_no >= 1),
    cleared_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, floor_no)
);

CREATE TABLE IF NOT EXISTS abyss_weekly_claims (
    user_id        INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    week_id        TEXT    NOT NULL,
    floor_snapshot INTEGER NOT NULL DEFAULT 0,
    claimed_at     INTEGER NOT NULL,
    PRIMARY KEY (user_id, week_id)
);

-- ==================== GUILD EXPANSION (TREASURY, SKILLS, MINES, GUARDIAN BOSS, SHOP, LOGS) ====================

CREATE TABLE IF NOT EXISTS guild_donations (
    donation_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    alliance_id  TEXT    NOT NULL REFERENCES alliances(alliance_id) ON DELETE CASCADE,
    day_key      TEXT    NOT NULL,
    currency     TEXT    NOT NULL CHECK (currency IN ('gold', 'food')),
    amount_spent INTEGER NOT NULL CHECK (amount_spent > 0),
    fund_added   INTEGER NOT NULL DEFAULT 0,
    coins_gained INTEGER NOT NULL DEFAULT 0,
    xp_added     INTEGER NOT NULL DEFAULT 0,
    created_at   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_guild_donations_user_day ON guild_donations(user_id, day_key);
CREATE INDEX IF NOT EXISTS idx_guild_donations_aid_day ON guild_donations(alliance_id, day_key);

CREATE TABLE IF NOT EXISTS guild_skills (
    alliance_id TEXT    NOT NULL REFERENCES alliances(alliance_id) ON DELETE CASCADE,
    skill_id    TEXT    NOT NULL,
    level       INTEGER NOT NULL DEFAULT 0 CHECK (level BETWEEN 0 AND 10),
    updated_by  INTEGER,
    updated_at  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (alliance_id, skill_id)
);

CREATE TABLE IF NOT EXISTS guild_shop_purchases (
    user_id    INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    week_id    TEXT    NOT NULL,
    item_id    TEXT    NOT NULL,
    qty        INTEGER NOT NULL DEFAULT 0 CHECK (qty >= 0),
    updated_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, week_id, item_id)
);

CREATE TABLE IF NOT EXISTS guild_mines (
    mine_id           TEXT    PRIMARY KEY,
    owner_alliance_id TEXT    REFERENCES alliances(alliance_id) ON DELETE SET NULL,
    captured_at       INTEGER NOT NULL DEFAULT 0,
    shield_until      INTEGER NOT NULL DEFAULT 0,
    total_captures    INTEGER NOT NULL DEFAULT 0,
    last_breaker_id   INTEGER
);

CREATE TABLE IF NOT EXISTS guild_mine_garrisons (
    mine_id     TEXT    NOT NULL REFERENCES guild_mines(mine_id) ON DELETE CASCADE,
    slot_index  INTEGER NOT NULL CHECK (slot_index BETWEEN 1 AND 2),
    user_id     INTEGER NOT NULL UNIQUE REFERENCES players(user_id) ON DELETE CASCADE,
    alliance_id TEXT    NOT NULL REFERENCES alliances(alliance_id) ON DELETE CASCADE,
    deployed_at INTEGER NOT NULL,
    PRIMARY KEY (mine_id, slot_index)
);
CREATE INDEX IF NOT EXISTS idx_guild_mine_garrisons_aid ON guild_mine_garrisons(alliance_id);

CREATE TABLE IF NOT EXISTS guild_mine_claims (
    user_id         INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    mine_id         TEXT    NOT NULL REFERENCES guild_mines(mine_id) ON DELETE CASCADE,
    last_claimed_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, mine_id)
);

CREATE TABLE IF NOT EXISTS guild_mine_attacks (
    user_id      INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    day_key      TEXT    NOT NULL,
    attacks_used INTEGER NOT NULL DEFAULT 0 CHECK (attacks_used >= 0),
    updated_at   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day_key)
);

CREATE TABLE IF NOT EXISTS guild_boss_state (
    alliance_id             TEXT    PRIMARY KEY REFERENCES alliances(alliance_id) ON DELETE CASCADE,
    tier                    INTEGER NOT NULL DEFAULT 1 CHECK (tier BETWEEN 1 AND 20),
    max_tier_cleared        INTEGER NOT NULL DEFAULT 0 CHECK (max_tier_cleared BETWEEN 0 AND 20),
    raid_epoch              INTEGER NOT NULL DEFAULT 0 CHECK (raid_epoch >= 0),
    status                  TEXT    NOT NULL DEFAULT 'IDLE' CHECK (status IN ('IDLE', 'ACTIVE', 'DEFEATED')),
    species_id              TEXT    NOT NULL DEFAULT '054',
    boss_name               TEXT    NOT NULL DEFAULT '',
    max_hp                  INTEGER NOT NULL DEFAULT 180000,
    current_hp              INTEGER NOT NULL DEFAULT 180000,
    boss_level              INTEGER NOT NULL DEFAULT 22,
    summoned_by             INTEGER,
    summoned_at             INTEGER NOT NULL DEFAULT 0,
    expires_at              INTEGER NOT NULL DEFAULT 0,
    defeated_at             INTEGER,
    clear_count             INTEGER NOT NULL DEFAULT 0,
    last_clear_duration_sec INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS guild_boss_attacks (
    alliance_id   TEXT    NOT NULL REFERENCES alliances(alliance_id) ON DELETE CASCADE,
    raid_epoch    INTEGER NOT NULL,
    user_id       INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    total_damage  INTEGER NOT NULL DEFAULT 0 CHECK (total_damage >= 0),
    attacks_used  INTEGER NOT NULL DEFAULT 0 CHECK (attacks_used >= 0),
    last_hit_at   INTEGER NOT NULL DEFAULT 0,
    claimed_clear INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (alliance_id, raid_epoch, user_id)
);
CREATE INDEX IF NOT EXISTS idx_guild_boss_attacks_epoch ON guild_boss_attacks(alliance_id, raid_epoch, total_damage DESC);

CREATE TABLE IF NOT EXISTS guild_logs (
    log_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    alliance_id TEXT    NOT NULL REFERENCES alliances(alliance_id) ON DELETE CASCADE,
    category    TEXT    NOT NULL DEFAULT 'general',
    actor_id    INTEGER,
    message_vi  TEXT    NOT NULL,
    created_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_guild_logs_aid_time ON guild_logs(alliance_id, created_at DESC);

-- ==================== WAVE 2: DRAGON EQUIPMENT SYSTEM ====================

CREATE TABLE IF NOT EXISTS player_equipment (
    equip_uid           TEXT    PRIMARY KEY,
    user_id             INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    slot_type           TEXT    NOT NULL CHECK (slot_type IN ('CLAW', 'ARMOR', 'WING', 'SEAL')),
    rarity              TEXT    NOT NULL CHECK (rarity IN ('GREEN', 'BLUE', 'PURPLE', 'ORANGE', 'GOLD', 'PRISMATIC')),
    enhance_level       INTEGER NOT NULL DEFAULT 0 CHECK (enhance_level BETWEEN 0 AND 15),
    substats_json       TEXT    NOT NULL DEFAULT '[]',
    equipped_dragon_uid TEXT    REFERENCES player_dragons(dragon_uid) ON DELETE SET NULL,
    trade_count         INTEGER NOT NULL DEFAULT 0,
    created_at          INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_player_equipment_user ON player_equipment(user_id);
CREATE INDEX IF NOT EXISTS idx_player_equipment_dragon ON player_equipment(equipped_dragon_uid);

CREATE TABLE IF NOT EXISTS player_equipment_materials (
    user_id         INTEGER PRIMARY KEY REFERENCES players(user_id) ON DELETE CASCADE,
    enhance_stones  INTEGER NOT NULL DEFAULT 0 CHECK (enhance_stones >= 0),
    protect_stones  INTEGER NOT NULL DEFAULT 0 CHECK (protect_stones >= 0),
    lock_stones     INTEGER NOT NULL DEFAULT 0 CHECK (lock_stones >= 0),
    prismatic_cores INTEGER NOT NULL DEFAULT 0 CHECK (prismatic_cores >= 0),
    pity_10         INTEGER NOT NULL DEFAULT 0,
    pity_40         INTEGER NOT NULL DEFAULT 0,
    free_forge_day  TEXT    NOT NULL DEFAULT '',
    updated_at      INTEGER NOT NULL DEFAULT 0
);
"""


class SerializedTxConnection:
    """
    Asyncio-safe wrapper around a shared aiosqlite.Connection.
    Serializes explicit BEGIN ... COMMIT/ROLLBACK transactions via an asyncio.Lock so concurrent
    Discord interactions NEVER collide with `sqlite3.OperationalError: cannot start a transaction within a transaction`
    or read uncommitted state from another coroutine.
    """

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._tx_lock = asyncio.Lock()
        self._tx_owner: asyncio.Task | None = None

    @property
    def in_transaction(self) -> bool:
        return bool(self._conn.in_transaction) and (self._tx_owner is asyncio.current_task())

    @property
    def row_factory(self) -> Any:
        return self._conn.row_factory

    @row_factory.setter
    def row_factory(self, val: Any) -> None:
        self._conn.row_factory = val

    async def execute(self, sql: str, parameters: Any = ()) -> aiosqlite.Cursor:
        head = sql.lstrip().split(None, 1)[0].upper() if sql.strip() else ""
        cur_task = asyncio.current_task()

        if head == "BEGIN":
            await self._tx_lock.acquire()
            self._tx_owner = cur_task
            try:
                return await self._conn.execute(sql, parameters)
            except Exception:
                self._tx_owner = None
                self._tx_lock.release()
                raise

        if head in ("COMMIT", "ROLLBACK"):
            try:
                return await self._conn.execute(sql, parameters)
            finally:
                if self._tx_owner is cur_task and self._tx_lock.locked():
                    self._tx_owner = None
                    self._tx_lock.release()

        # Inside the owning task's active transaction -> run directly without re-acquiring lock
        if self._tx_owner is cur_task:
            return await self._conn.execute(sql, parameters)

        # Standalone read/write outside a transaction -> wait briefly if another task holds an active tx
        async with self._tx_lock:
            return await self._conn.execute(sql, parameters)

    async def executescript(self, sql_script: str) -> aiosqlite.Cursor:
        async with self._tx_lock:
            return await self._conn.executescript(sql_script)

    async def commit(self) -> None:
        cur_task = asyncio.current_task()
        try:
            await self._conn.commit()
        finally:
            if self._tx_owner is cur_task and self._tx_lock.locked():
                self._tx_owner = None
                self._tx_lock.release()

    async def rollback(self) -> None:
        cur_task = asyncio.current_task()
        try:
            await self._conn.rollback()
        finally:
            if self._tx_owner is cur_task and self._tx_lock.locked():
                self._tx_owner = None
                self._tx_lock.release()

    async def close(self) -> None:
        await self._conn.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


async def open_db(db_path: Path | str) -> SerializedTxConnection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = await aiosqlite.connect(str(path), isolation_level=None)
    conn.row_factory = aiosqlite.Row
    await conn.executescript(SCHEMA_SQL)
    # Additive migrations for existing live SQLite databases
    cur = await conn.execute("PRAGMA table_info(alliance_member_profiles)")
    amp_cols = {str(r["name"]) for r in await cur.fetchall()}
    if "kicked_from_alliance" not in amp_cols:
        await conn.execute("ALTER TABLE alliance_member_profiles ADD COLUMN kicked_from_alliance TEXT")
    if "kicked_until" not in amp_cols:
        await conn.execute("ALTER TABLE alliance_member_profiles ADD COLUMN kicked_until INTEGER NOT NULL DEFAULT 0")

    ws_cur = await conn.execute("PRAGMA table_info(wild_spawns)")
    ws_cols = {str(r["name"]) for r in await ws_cur.fetchall()}
    if "captcha_code" not in ws_cols:
        await conn.execute("ALTER TABLE wild_spawns ADD COLUMN captcha_code TEXT NOT NULL DEFAULT ''")
    if "spawned_at_ms" not in ws_cols:
        await conn.execute("ALTER TABLE wild_spawns ADD COLUMN spawned_at_ms INTEGER NOT NULL DEFAULT 0")
    if "reaction_ms" not in ws_cols:
        await conn.execute("ALTER TABLE wild_spawns ADD COLUMN reaction_ms INTEGER")

    wa_cur = await conn.execute("PRAGMA table_info(wild_catch_audit)")
    wa_cols = {str(r["name"]) for r in await wa_cur.fetchall()}
    if "button_click_ms" not in wa_cols:
        await conn.execute("ALTER TABLE wild_catch_audit ADD COLUMN button_click_ms INTEGER NOT NULL DEFAULT 0")
    if "typing_ms" not in wa_cols:
        await conn.execute("ALTER TABLE wild_catch_audit ADD COLUMN typing_ms INTEGER NOT NULL DEFAULT 0")

    wsa_cur = await conn.execute("PRAGMA table_info(wild_spawn_attempts)")
    wsa_cols = {str(r["name"]) for r in await wsa_cur.fetchall()}
    if "challenge_code" not in wsa_cols:
        await conn.execute("ALTER TABLE wild_spawn_attempts ADD COLUMN challenge_code TEXT NOT NULL DEFAULT ''")
    if "challenge_mode" not in wsa_cols:
        await conn.execute("ALTER TABLE wild_spawn_attempts ADD COLUMN challenge_mode TEXT NOT NULL DEFAULT ''")
    if "challenge_issued_ms" not in wsa_cols:
        await conn.execute("ALTER TABLE wild_spawn_attempts ADD COLUMN challenge_issued_ms INTEGER NOT NULL DEFAULT 0")

    pd_cur = await conn.execute("PRAGMA table_info(player_dragons)")
    pd_cols = {str(r["name"]) for r in await pd_cur.fetchall()}
    if "trade_count" not in pd_cols:
        await conn.execute("ALTER TABLE player_dragons ADD COLUMN trade_count INTEGER NOT NULL DEFAULT 0")
        await conn.execute(
            """
            UPDATE player_dragons
            SET trade_count = (
                SELECT COUNT(*) FROM market_listings m
                WHERE m.dragon_uid = player_dragons.dragon_uid
                  AND m.item_type = 'DRAGON'
                  AND m.status = 'COMPLETED'
            )
            WHERE dragon_uid IN (
                SELECT DISTINCT dragon_uid FROM market_listings
                WHERE item_type = 'DRAGON' AND status = 'COMPLETED' AND dragon_uid IS NOT NULL
            )
            """
        )

    # Migrate legacy player_dragons CHECK (level BETWEEN 1 AND 40 / 50) -> (level BETWEEN 1 AND 60) + level_cap (20..60)
    pd_sql_cur = await conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='player_dragons'"
    )
    pd_sql_row = await pd_sql_cur.fetchone()
    if pd_sql_row is not None and (
        "BETWEEN 1 AND 40" in str(pd_sql_row["sql"]) or "BETWEEN 1 AND 50" in str(pd_sql_row["sql"])
    ):
        has_cap_col = "level_cap" in pd_cols
        await conn.execute("PRAGMA foreign_keys = OFF")
        try:
            await conn.execute("BEGIN IMMEDIATE")
            await conn.execute(
                """
                CREATE TABLE player_dragons_v60 (
                    dragon_uid  TEXT    PRIMARY KEY,
                    user_id     INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
                    species_id  TEXT    NOT NULL,
                    nickname    TEXT,
                    level       INTEGER NOT NULL DEFAULT 1 CHECK (level BETWEEN 1 AND 60),
                    level_cap   INTEGER NOT NULL DEFAULT 40 CHECK (level_cap BETWEEN 20 AND 60),
                    stars       INTEGER NOT NULL DEFAULT 0 CHECK (stars BETWEEN 0 AND 5),
                    is_shiny    INTEGER NOT NULL DEFAULT 0,
                    habitat_id  INTEGER REFERENCES habitats(habitat_id) ON DELETE SET NULL,
                    status      TEXT    NOT NULL DEFAULT 'IDLE' CHECK (status IN ('IDLE', 'BREEDING', 'EMPOWERING', 'ARENA')),
                    trade_count INTEGER NOT NULL DEFAULT 0,
                    created_at  INTEGER NOT NULL
                )
                """
            )
            cap_expr = "level_cap" if has_cap_col else "40"
            await conn.execute(
                f"""
                INSERT INTO player_dragons_v60
                    (dragon_uid, user_id, species_id, nickname, level, level_cap, stars, is_shiny, habitat_id, status, trade_count, created_at)
                SELECT dragon_uid, user_id, species_id, nickname, level, {cap_expr}, stars, is_shiny, habitat_id, status, trade_count, created_at
                FROM player_dragons
                """
            )
            await conn.execute("DROP TABLE player_dragons")
            await conn.execute("ALTER TABLE player_dragons_v60 RENAME TO player_dragons")
            await conn.execute("CREATE INDEX IF NOT EXISTS idx_player_dragons_user ON player_dragons(user_id)")
            await conn.execute("CREATE INDEX IF NOT EXISTS idx_player_dragons_habitat ON player_dragons(habitat_id)")
            await conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                await conn.execute("ROLLBACK")
            raise
        finally:
            await conn.execute("PRAGMA foreign_keys = ON")
    elif "level_cap" not in pd_cols:
        await conn.execute("ALTER TABLE player_dragons ADD COLUMN level_cap INTEGER NOT NULL DEFAULT 40")

    # Additive migration for players.vip_farm_unlocked & farms CHECK (slot_index BETWEEN 1 AND 12)
    pl_cur = await conn.execute("PRAGMA table_info(players)")
    pl_cols = {str(r["name"]) for r in await pl_cur.fetchall()}
    if "vip_farm_unlocked" not in pl_cols:
        await conn.execute("ALTER TABLE players ADD COLUMN vip_farm_unlocked INTEGER NOT NULL DEFAULT 0")

    fm_sql_cur = await conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='farms'")
    fm_sql_row = await fm_sql_cur.fetchone()
    if fm_sql_row is not None and "BETWEEN 1 AND 6" in str(fm_sql_row["sql"]):
        await conn.execute("PRAGMA foreign_keys = OFF")
        try:
            await conn.execute("BEGIN IMMEDIATE")
            await conn.execute(
                """
                CREATE TABLE farms_v12 (
                    farm_id    INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id    INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
                    slot_index INTEGER NOT NULL CHECK (slot_index BETWEEN 1 AND 12),
                    crop_type  TEXT,
                    started_at INTEGER NOT NULL DEFAULT 0,
                    finish_at  INTEGER NOT NULL DEFAULT 0,
                    claimed    INTEGER NOT NULL DEFAULT 1,
                    UNIQUE(user_id, slot_index)
                )
                """
            )
            await conn.execute(
                """
                INSERT INTO farms_v12 (farm_id, user_id, slot_index, crop_type, started_at, finish_at, claimed)
                SELECT farm_id, user_id, slot_index, crop_type, started_at, finish_at, claimed
                FROM farms
                """
            )
            await conn.execute("DROP TABLE farms")
            await conn.execute("ALTER TABLE farms_v12 RENAME TO farms")
            await conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                await conn.execute("ROLLBACK")
            raise
        finally:
            await conn.execute("PRAGMA foreign_keys = ON")

    # Additive migration for dragon_ranks.unlocked_tier (grandfather existing ranks cleanly!)
    dr_cur = await conn.execute("PRAGMA table_info(dragon_ranks)")
    dr_cols = {str(r["name"]) for r in await dr_cur.fetchall()}
    if "unlocked_tier" not in dr_cols:
        await conn.execute("ALTER TABLE dragon_ranks ADD COLUMN unlocked_tier INTEGER NOT NULL DEFAULT 1")
        await conn.execute(
            """
            UPDATE dragon_ranks
            SET unlocked_tier = CASE
                WHEN kills >= 230 THEN 4
                WHEN kills >= 105 THEN 3
                WHEN kills >= 35  THEN 2
                ELSE 1
            END
            WHERE kills >= 35
            """
        )

    # Additive migration for heroic_races.max_lap (dynamic lap count based on duration)
    hr_cur = await conn.execute("PRAGMA table_info(heroic_races)")
    hr_cols = {str(r["name"]) for r in await hr_cur.fetchall()}
    if "max_lap" not in hr_cols:
        await conn.execute("ALTER TABLE heroic_races ADD COLUMN max_lap INTEGER NOT NULL DEFAULT 15")
        await conn.execute(
            "UPDATE heroic_races SET max_lap = MAX(1, CAST(ROUND((ends_at - starts_at) / 86400.0) AS INTEGER))"
        )

    # Migrate legacy race_progress CHECK (lap BETWEEN 1 AND 5 / 15) -> (lap >= 1) without losing progress
    rp_cur = await conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='race_progress'"
    )
    rp_row = await rp_cur.fetchone()
    if rp_row is not None and ("BETWEEN 1 AND 5" in str(rp_row["sql"]) or "BETWEEN 1 AND 15" in str(rp_row["sql"])):
        await conn.execute("PRAGMA foreign_keys = OFF")
        try:
            await conn.execute("BEGIN IMMEDIATE")
            await conn.execute(
                """
                CREATE TABLE race_progress_v_dyn (
                    race_id            INTEGER NOT NULL REFERENCES heroic_races(race_id) ON DELETE CASCADE,
                    user_id            INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
                    lap                INTEGER NOT NULL DEFAULT 1 CHECK (lap >= 1),
                    node               INTEGER NOT NULL DEFAULT 1 CHECK (node BETWEEN 1 AND 4),
                    task_progress_json TEXT    NOT NULL DEFAULT '{}',
                    pool_json          TEXT    NOT NULL DEFAULT '{}',
                    finished_at        INTEGER,
                    rewarded           INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (race_id, user_id)
                )
                """
            )
            await conn.execute(
                """
                INSERT INTO race_progress_v_dyn
                    (race_id, user_id, lap, node, task_progress_json, pool_json, finished_at, rewarded)
                SELECT race_id, user_id, lap, node, task_progress_json, pool_json, finished_at, rewarded
                FROM race_progress
                """
            )
            await conn.execute("DROP TABLE race_progress")
            await conn.execute("ALTER TABLE race_progress_v_dyn RENAME TO race_progress")
            await conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                await conn.execute("ROLLBACK")
            raise
        finally:
            await conn.execute("PRAGMA foreign_keys = ON")

    # Additive migration for trade_offers (acceptor tracking & orb trade tax)
    to_cur = await conn.execute("PRAGMA table_info(trade_offers)")
    to_cols = {str(r["name"]) for r in await to_cur.fetchall()}
    if "acceptor_id" not in to_cols:
        await conn.execute("ALTER TABLE trade_offers ADD COLUMN acceptor_id INTEGER REFERENCES players(user_id) ON DELETE SET NULL")
    if "proposer_tax" not in to_cols:
        await conn.execute("ALTER TABLE trade_offers ADD COLUMN proposer_tax INTEGER NOT NULL DEFAULT 0")
    if "acceptor_tax" not in to_cols:
        await conn.execute("ALTER TABLE trade_offers ADD COLUMN acceptor_tax INTEGER NOT NULL DEFAULT 0")
    if "completed_at" not in to_cols:
        await conn.execute("ALTER TABLE trade_offers ADD COLUMN completed_at INTEGER")

    # Additive migration for players.max_storage_slots, extra_training_slots, arena_coins & guild_coins
    pl_cur = await conn.execute("PRAGMA table_info(players)")
    pl_cols = {str(r["name"]) for r in await pl_cur.fetchall()}
    if "max_storage_slots" not in pl_cols:
        await conn.execute("ALTER TABLE players ADD COLUMN max_storage_slots INTEGER NOT NULL DEFAULT 50")
    if "extra_training_slots" not in pl_cols:
        await conn.execute("ALTER TABLE players ADD COLUMN extra_training_slots INTEGER NOT NULL DEFAULT 0")
    if "arena_coins" not in pl_cols:
        await conn.execute("ALTER TABLE players ADD COLUMN arena_coins INTEGER NOT NULL DEFAULT 0")
    if "guild_coins" not in pl_cols:
        await conn.execute("ALTER TABLE players ADD COLUMN guild_coins INTEGER NOT NULL DEFAULT 0")

    # Additive migration for player_dragons.shiny_awakened
    pd_cur2 = await conn.execute("PRAGMA table_info(player_dragons)")
    pd_cols2 = {str(r["name"]) for r in await pd_cur2.fetchall()}
    if "shiny_awakened" not in pd_cols2:
        await conn.execute("ALTER TABLE player_dragons ADD COLUMN shiny_awakened INTEGER NOT NULL DEFAULT 0")

    # Additive migration for world_boss_attacks.extra_attempts_bought
    wba_cur = await conn.execute("PRAGMA table_info(world_boss_attacks)")
    wba_cols = {str(r["name"]) for r in await wba_cur.fetchall()}
    if "extra_attempts_bought" not in wba_cols:
        await conn.execute("ALTER TABLE world_boss_attacks ADD COLUMN extra_attempts_bought INTEGER NOT NULL DEFAULT 0")

    # Additive migration for alliance_meta (Guild Expansion + one-time reset of legacy Lv.10 XP to Lv.1)
    am_cur = await conn.execute("PRAGMA table_info(alliance_meta)")
    am_cols = {str(r["name"]) for r in await am_cur.fetchall()}
    if "guild_fund" not in am_cols:
        await conn.execute("ALTER TABLE alliance_meta ADD COLUMN guild_fund INTEGER NOT NULL DEFAULT 0")
    if "boss_energy" not in am_cols:
        await conn.execute("ALTER TABLE alliance_meta ADD COLUMN boss_energy INTEGER NOT NULL DEFAULT 0")
    if "boss_aura_until" not in am_cols:
        await conn.execute("ALTER TABLE alliance_meta ADD COLUMN boss_aura_until INTEGER NOT NULL DEFAULT 0")
    if "xp_reset_v2" not in am_cols:
        await conn.execute("ALTER TABLE alliance_meta ADD COLUMN xp_reset_v2 INTEGER NOT NULL DEFAULT 0")
    await conn.execute("UPDATE alliance_meta SET total_xp = 0, xp_reset_v2 = 1 WHERE xp_reset_v2 = 0")

    gm_cur = await conn.execute("PRAGMA table_info(guild_mines)")
    gm_cols = {str(r["name"]) for r in await gm_cur.fetchall()}
    if "last_breaker_id" not in gm_cols:
        await conn.execute("ALTER TABLE guild_mines ADD COLUMN last_breaker_id INTEGER")

    # Additive migration for world_bosses Multi-Bar Endless mode
    wb_cur = await conn.execute("PRAGMA table_info(world_bosses)")
    wb_cols = {str(r["name"]) for r in await wb_cur.fetchall()}
    if "bars_broken" not in wb_cols:
        await conn.execute("ALTER TABLE world_bosses ADD COLUMN bars_broken INTEGER NOT NULL DEFAULT 0")
    if "bar_max_hp" not in wb_cols:
        await conn.execute("ALTER TABLE world_bosses ADD COLUMN bar_max_hp INTEGER NOT NULL DEFAULT 0")
    if "total_damage_dealt" not in wb_cols:
        await conn.execute("ALTER TABLE world_bosses ADD COLUMN total_damage_dealt INTEGER NOT NULL DEFAULT 0")

    # Migrate legacy market_listings CHECK ('DRAGON', 'FOOD') -> ('DRAGON', 'FOOD', 'EQUIPMENT') + equipment_uid
    ml_sql_cur = await conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='market_listings'")
    ml_sql_row = await ml_sql_cur.fetchone()
    if ml_sql_row is not None and "'EQUIPMENT'" not in str(ml_sql_row["sql"]):
        await conn.execute("PRAGMA foreign_keys = OFF")
        try:
            await conn.execute("BEGIN IMMEDIATE")
            await conn.execute(
                """
                CREATE TABLE market_listings_v2 (
                    listing_id     INTEGER PRIMARY KEY AUTOINCREMENT,
                    seller_id      INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
                    buyer_id       INTEGER REFERENCES players(user_id) ON DELETE SET NULL,
                    item_type      TEXT    NOT NULL CHECK (item_type IN ('DRAGON', 'FOOD', 'EQUIPMENT')),
                    dragon_uid     TEXT    REFERENCES player_dragons(dragon_uid) ON DELETE CASCADE,
                    equipment_uid  TEXT    REFERENCES player_equipment(equip_uid) ON DELETE CASCADE,
                    food_amount    INTEGER NOT NULL DEFAULT 0 CHECK (food_amount >= 0),
                    price_currency TEXT    NOT NULL CHECK (price_currency IN ('gold', 'gems')),
                    price_amount   INTEGER NOT NULL CHECK (price_amount > 0),
                    status         TEXT    NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'COMPLETED', 'CANCELLED')),
                    version        INTEGER NOT NULL DEFAULT 1,
                    created_at     INTEGER NOT NULL,
                    sold_at        INTEGER
                )
                """
            )
            await conn.execute(
                """
                INSERT INTO market_listings_v2
                    (listing_id, seller_id, buyer_id, item_type, dragon_uid, equipment_uid, food_amount, price_currency, price_amount, status, version, created_at, sold_at)
                SELECT listing_id, seller_id, buyer_id, item_type, dragon_uid, NULL, food_amount, price_currency, price_amount, status, version, created_at, sold_at
                FROM market_listings
                """
            )
            await conn.execute("DROP TABLE market_listings")
            await conn.execute("ALTER TABLE market_listings_v2 RENAME TO market_listings")
            await conn.execute("CREATE INDEX IF NOT EXISTS idx_market_listings_open ON market_listings(status, item_type, created_at)")
            await conn.execute("CREATE INDEX IF NOT EXISTS idx_market_listings_dragon ON market_listings(dragon_uid, status)")
            await conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                await conn.execute("ROLLBACK")
            raise
        finally:
            await conn.execute("PRAGMA foreign_keys = ON")
    await conn.execute("CREATE INDEX IF NOT EXISTS idx_market_listings_equip ON market_listings(equipment_uid, status)")

    return SerializedTxConnection(conn)
