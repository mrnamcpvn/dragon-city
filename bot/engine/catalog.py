from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator

RarityCode = Literal["C", "R", "VR", "E", "L", "M", "H"]
ElementCode = Literal["FL", "SE", "NA", "TE", "EL", "IC", "LI", "DA", "CH", "TI", "PU", "PR"]

RARITY_META: dict[RarityCode, dict[str, Any]] = {
    "C": {"name_vi": "Thường", "name_en": "Common", "color": "#90A4AE", "border": "#CFD8DC", "order": 1},
    "R": {"name_vi": "Hiếm", "name_en": "Rare", "color": "#42A5F5", "border": "#90CAF9", "order": 2},
    "VR": {"name_vi": "Rất Hiếm", "name_en": "Very Rare", "color": "#26A69A", "border": "#80CBC4", "order": 3},
    "E": {"name_vi": "Tinh Anh", "name_en": "Epic", "color": "#AB47BC", "border": "#CE93D8", "order": 4},
    "L": {"name_vi": "Huyền Thoại", "name_en": "Legendary", "color": "#FFA726", "border": "#FFE082", "order": 5},
    "M": {"name_vi": "Thần Thoại", "name_en": "Mythic", "color": "#EC407A", "border": "#F48FB1", "order": 6},
    "H": {"name_vi": "Rồng Thần", "name_en": "Heroic", "color": "#FFD700", "border": "#FFF59D", "order": 7},
}

STAR_MULTIPLIER: dict[int, float] = {
    0: 1.00,
    1: 1.12,
    2: 1.25,
    3: 1.40,
    4: 1.58,
    5: 1.80,
}

EMPOWER_ORB_COSTS: dict[int, int] = {
    1: 80,
    2: 160,
    3: 260,
    4: 400,
    5: 600,
}

# Rarity-based Base Level Caps (+5 per rarity tier: C=20 -> H=50)
RARITY_BASE_LEVEL_CAP: dict[str, int] = {
    "C": 20,
    "R": 25,
    "VR": 30,
    "E": 35,
    "L": 40,
    "M": 45,
    "H": 50,
}

# Limit Break (Mở Trần Cực Hạn +5 / +10 cấp) ONLY applies to Legendary (L) and above!
LIMIT_BREAK_ELIGIBLE_RARITIES: frozenset[str] = frozenset({"L", "M", "H"})

MAX_BASE_LEVEL = 40
MAX_LEVEL = 60
MAX_STARS = 5

# Default (Legendary L) Limit Break milestones (kept for backward compatibility)
LEVEL_LIMIT_BREAK_STAGES: tuple[dict[str, Any], ...] = (
    {
        "from_cap": 40,
        "to_cap": 45,
        "min_level": 40,
        "min_stars": 2,
        "cost_gold": 500_000,
        "cost_food": 150_000,
        "title_vi": "Đột Phá Cực Hạn I (Lv.45)",
    },
    {
        "from_cap": 45,
        "to_cap": 50,
        "min_level": 45,
        "min_stars": 4,
        "cost_gold": 2_000_000,
        "cost_food": 500_000,
        "title_vi": "Đột Phá Cực Hạn II (Lv.50)",
    },
)

LIMIT_BREAK_STAGES_BY_RARITY: dict[str, tuple[dict[str, Any], ...]] = {
    "L": LEVEL_LIMIT_BREAK_STAGES,
    "M": (
        {
            "from_cap": 45,
            "to_cap": 50,
            "min_level": 45,
            "min_stars": 2,
            "cost_gold": 700_000,
            "cost_food": 220_000,
            "title_vi": "Đột Phá Cực Hạn I (Lv.50)",
        },
        {
            "from_cap": 50,
            "to_cap": 55,
            "min_level": 50,
            "min_stars": 4,
            "cost_gold": 2_500_000,
            "cost_food": 650_000,
            "title_vi": "Đột Phá Cực Hạn II (Lv.55)",
        },
    ),
    "H": (
        {
            "from_cap": 50,
            "to_cap": 55,
            "min_level": 50,
            "min_stars": 2,
            "cost_gold": 1_000_000,
            "cost_food": 300_000,
            "title_vi": "Đột Phá Cực Hạn I (Lv.55)",
        },
        {
            "from_cap": 55,
            "to_cap": 60,
            "min_level": 55,
            "min_stars": 4,
            "cost_gold": 3_200_000,
            "cost_food": 850_000,
            "title_vi": "Đột Phá Cực Hạn II (Lv.60)",
        },
    ),
}


def get_rarity_base_level_cap(rarity: str) -> int:
    return int(RARITY_BASE_LEVEL_CAP.get(str(rarity), 20))


def get_rarity_max_level_cap(rarity: str) -> int:
    r = str(rarity)
    base = get_rarity_base_level_cap(r)
    if r not in LIMIT_BREAK_ELIGIBLE_RARITIES:
        return base
    return min(MAX_LEVEL, base + 10)


def get_limit_break_stages_for_rarity(rarity: str) -> tuple[dict[str, Any], ...]:
    return LIMIT_BREAK_STAGES_BY_RARITY.get(str(rarity), ())


def get_effective_level_cap(rarity: str, db_level_cap: int | None = None) -> int:
    """
    Compute effective level cap for a dragon given its rarity and stored DB `level_cap`:
    - C/R/VR/E: strictly locked at 20/25/30/35 (cannot Limit Break even if legacy DB stored 40).
    - L/M/H: starts at 40/45/50 and scales up to 50/55/60 via Limit Break.
    """
    r = str(rarity)
    base = get_rarity_base_level_cap(r)
    if r not in LIMIT_BREAK_ELIGIBLE_RARITIES:
        return base
    hard_max = get_rarity_max_level_cap(r)
    stored = int(db_level_cap or base)
    return max(base, min(hard_max, stored))


class HabitatSpec(BaseModel):
    base_cost_gold: int
    base_capacity_gold: int
    max_dragons_lv1: int
    max_dragons_lv2: int
    max_dragons_lv3: int


class ElementSpec(BaseModel):
    code: ElementCode
    name_vi: str
    name_en: str
    emoji: str
    color: str
    accent: str
    tier: str
    unlock_phase: int
    strong_against: list[ElementCode]
    weak_against: list[ElementCode]
    habitat: HabitatSpec


class SkillSpec(BaseModel):
    id: str
    name_vi: str
    element: ElementCode
    power: int
    cooldown: int
    effects: list[dict[str, Any]] = Field(default_factory=list)
    description_vi: str


class PassiveSpec(BaseModel):
    id: str
    name_vi: str
    archetype: str
    hook: str
    params: dict[str, Any] = Field(default_factory=dict)
    description_vi: str


class BaseStats(BaseModel):
    hp: int
    atk: int
    spd: int


class DragonSpecies(BaseModel):
    id: str
    slug: str
    name_vi: str
    name_en: str
    phase: int
    rarity: RarityCode
    elements: list[ElementCode]
    stats_lv40: BaseStats
    hatch_seconds: int
    gold_per_min_lv40: int
    skills: list[str]
    passive_id: str | None = None
    obtain_methods: list[str]
    palette: list[str]
    visual_prompt: str

    @field_validator("elements")
    @classmethod
    def check_elements_len(cls, v: list[ElementCode]) -> list[ElementCode]:
        if not (1 <= len(v) <= 4):
            raise ValueError("Dragon must have 1 to 4 elements")
        if len(set(v)) != len(v):
            raise ValueError("Dragon elements must be unique")
        return v

    @field_validator("skills")
    @classmethod
    def check_skills_len(cls, v: list[str]) -> list[str]:
        if len(v) != 4:
            raise ValueError("Dragon must have exactly 4 active skills")
        return v

    @property
    def primary_element(self) -> ElementCode:
        return self.elements[0]


class RecipeOutcome(BaseModel):
    species_id: str
    weight: int


class BreedingRecipe(BaseModel):
    parents: tuple[str, str]
    outcomes: list[RecipeOutcome]


class GameCatalog(BaseModel):
    elements: dict[ElementCode, ElementSpec]
    skills: dict[str, SkillSpec]
    passives: dict[str, PassiveSpec]
    dragons: dict[str, DragonSpecies]
    recipes: list[BreedingRecipe]
    breeding_config: dict[str, Any]

    def get_element_multiplier(self, attack_el: ElementCode, defense_primary_el: ElementCode) -> float:
        atk = self.elements[attack_el]
        if defense_primary_el in atk.strong_against:
            return 2.0
        if attack_el == defense_primary_el:
            return 0.5
        return 1.0

    def validate_integrity(self) -> list[str]:
        errors: list[str] = []
        # 1. Verify symmetric 12-element graph: every element has exactly 2 strong and 2 weak
        if len(self.elements) != 12:
            errors.append(f"Expected 12 elements, got {len(self.elements)}")
        for code, el in self.elements.items():
            if len(el.strong_against) != 2 or len(el.weak_against) != 2:
                errors.append(f"Element {code} must have 2 strong and 2 weak")
            if code in el.strong_against or code in el.weak_against:
                errors.append(f"Element {code} cannot counter itself")
            for target in el.strong_against:
                if code not in self.elements[target].weak_against:
                    errors.append(f"Asymmetry: {code} strong vs {target}, but {target} not weak vs {code}")
            for source in el.weak_against:
                if code not in self.elements[source].strong_against:
                    errors.append(f"Asymmetry: {code} weak vs {source}, but {source} not strong vs {code}")

        # 2. Verify all dragon skills & passives exist
        for did, d in self.dragons.items():
            for sk_id in d.skills:
                if sk_id not in self.skills:
                    errors.append(f"Dragon {did} ({d.name_vi}) references unknown skill '{sk_id}'")
            if d.passive_id and d.passive_id not in self.passives:
                errors.append(f"Dragon {did} ({d.name_vi}) references unknown passive '{d.passive_id}'")
            if d.rarity in ("L", "M", "H") and not d.passive_id:
                errors.append(f"High-rarity dragon {did} ({d.rarity}) must have a passive_id")

        # 3. Verify breeding recipes point to valid dragon IDs
        for idx, rec in enumerate(self.recipes):
            for pid in rec.parents:
                if pid not in self.dragons:
                    errors.append(f"Recipe #{idx} references unknown parent '{pid}'")
            for out in rec.outcomes:
                if out.species_id not in self.dragons:
                    errors.append(f"Recipe #{idx} references unknown outcome '{out.species_id}'")
        return errors


def get_evolution_stage(level: int) -> Literal["baby", "warrior", "lord"]:
    if level < 10:
        return "baby"
    if level < 25:
        return "warrior"
    return "lord"


def calc_stats(species: DragonSpecies, level: int, stars: int = 0) -> dict[str, int]:
    lv = max(1, min(MAX_LEVEL, level))
    st = max(0, min(MAX_STARS, stars))
    if lv <= MAX_BASE_LEVEL:
        lv_factor = 0.18 + 0.82 * (((lv - 1) / (MAX_BASE_LEVEL - 1)) ** 1.15)
        extra_spd = 0
    else:
        # Smooth Limit Break extension beyond Lv.40 (+2.2% HP/ATK & +1 SPD per level -> +22% at Lv.50)
        lv_factor = 1.0 + 0.022 * (lv - MAX_BASE_LEVEL)
        extra_spd = lv - MAX_BASE_LEVEL
    star_mult = STAR_MULTIPLIER[st]
    return {
        "hp": int(round(species.stats_lv40.hp * lv_factor * star_mult)),
        "atk": int(round(species.stats_lv40.atk * lv_factor * star_mult)),
        "spd": int(round(species.stats_lv40.spd * (0.70 + 0.30 * min(1.0, lv_factor)))) + extra_spd,
    }


def calc_gold_per_min(species: DragonSpecies, level: int, stars: int = 0) -> int:
    lv = max(1, min(MAX_LEVEL, level))
    st = max(0, min(MAX_STARS, stars))
    if lv <= MAX_BASE_LEVEL:
        lv_factor = 0.25 + 0.75 * ((lv - 1) / (MAX_BASE_LEVEL - 1))
    else:
        lv_factor = 1.0 + 0.025 * (lv - MAX_BASE_LEVEL)
    return max(5, int(round(species.gold_per_min_lv40 * lv_factor * (1.0 + 0.10 * st))))


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


@lru_cache(maxsize=4)
def load_catalog(data_dir: Path | str, active_phase: int = 1) -> GameCatalog:
    base = Path(data_dir)
    el_raw = _load_yaml(base / "elements.yaml")["elements"]
    elements = {k: ElementSpec(**v) for k, v in el_raw.items()}

    sk_raw = _load_yaml(base / "skills.yaml")["skills"]
    skills = {k: SkillSpec(id=k, **v) for k, v in sk_raw.items()}

    pa_raw = _load_yaml(base / "passives.yaml")["passives"]
    passives = {k: PassiveSpec(id=k, **v) for k, v in pa_raw.items()}

    dragons: dict[str, DragonSpecies] = {}
    for phase in range(1, active_phase + 1):
        pfile = base / f"dragons_phase{phase}.yaml"
        if pfile.exists():
            d_raw = _load_yaml(pfile).get("dragons", [])
            for item in d_raw:
                sp = DragonSpecies(**item)
                dragons[sp.id] = sp

    rec_raw = _load_yaml(base / "breeding_recipes.yaml")
    recipes = [
        BreedingRecipe(
            parents=(r["parents"][0], r["parents"][1]),
            outcomes=[RecipeOutcome(**o) for o in r["outcomes"]],
        )
        for r in rec_raw.get("signature_recipes", [])
        if int(r.get("phase", 1)) <= active_phase
    ]

    catalog = GameCatalog(
        elements=elements,
        skills=skills,
        passives=passives,
        dragons=dragons,
        recipes=recipes,
        breeding_config=rec_raw.get("config", {}),
    )
    errs = catalog.validate_integrity()
    if errs:
        raise ValueError("Catalog integrity failed:\n" + "\n".join(errs))
    return catalog
