"""Tests that a spell's ``stats`` say what its description says.

The SRD data leaves out some of its spells' mechanics and gets others wrong,
and ``srd_spell_corrections.py`` fills those in by hand. So the tests here read
both vendored snapshots and compare every attack, saving throw, roll, and area
with the description, in both directions: a value in ``stats`` has to be in the
text, and a value in the text has to be in ``stats``.

What the text states but ``stats`` leaves out on purpose is listed beside each
test. The lists are exact, so an entry that a refresh makes stale fails too.
The mapper's own tests come first.
"""

from __future__ import annotations

import re
import string
from functools import cache
from typing import TYPE_CHECKING, Any, get_args

import pytest
from pydantic_core import to_jsonable_python

from app.editions import ALL_EDITIONS
from app.schemas.spell_stats import Ability, DamageType
from scripts import srd_spell_mechanics
from scripts.seed_srd import build_rows
from scripts.srd_snapshot import read_snapshot, snapshot_dir
from scripts.srd_spell_mechanics import (
    CANTRIP_LEVELS,
    HIGHEST_SLOT_LEVEL,
    grown_dice,
    mechanics,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from app.editions import Edition

# the correction table behind each field
TABLES = {
    "attack": "ATTACKS",
    "saving_throw": "SAVING_THROWS",
    "damage": "DAMAGE",
    "healing": "HEALING",
    "area": "AREAS",
}

# ── The mapper ───────────────────────────────────────────────────────────────


def _spell(level: int = 3, **fields: object) -> dict[str, Any]:
    return {"index": "a-spell", "level": level, **fields}


def test_maps_the_fields_the_data_has() -> None:
    fireball = _spell(
        attack_type="ranged",
        dc={"dc_type": {"index": "dex"}, "dc_success": "half"},
        damage=[
            {
                "damage_type": {"index": "fire"},
                "damage_at_slot_level": {"3": "8d6", "4": "9d6", "5": "10d6"},
            }
        ],
        heal_at_slot_level={"3": "1d4 + MOD"},
        area_of_effect={"type": "sphere", "size": 20},
    )
    built = mechanics(fireball, "2014")
    assert built["attack"] == "ranged"
    assert built["saving_throw"] is not None
    assert built["saving_throw"].model_dump() == {
        "ability": "dexterity",
        "on_success": "half",
    }
    assert [roll.model_dump() for roll in built["damage"]] == [
        {
            "dice": "8d6",
            "types": ["fire"],
            "scaling": {
                "by": "slotLevel",
                "steps": [
                    {"level": 4, "dice": "9d6"},
                    {"level": 5, "dice": "10d6"},
                ],
            },
        }
    ]
    assert built["healing"] is not None
    assert built["healing"].model_dump() == {
        "dice": "1d4 + MOD",
        "scaling": None,
    }
    assert built["area"] is not None
    assert built["area"].model_dump() == {"shape": "sphere", "size_feet": 20}


def test_a_spell_without_mechanics_has_none() -> None:
    assert mechanics(_spell(), "2024") == {
        "attack": None,
        "saving_throw": None,
        "damage": [],
        "healing": None,
        "area": None,
    }


def test_reads_one_damage_entry_as_the_2024_data_gives_it() -> None:
    cantrip = _spell(
        level=0,
        damage={
            "damage_type": {"index": "cold"},
            "damage_at_character_level": {"1": "1d8", "5": "2d8", "11": "3d8"},
        },
    )
    (roll,) = mechanics(cantrip, "2024")["damage"]
    assert roll.scaling is not None
    assert roll.scaling.model_dump() == {
        "by": "characterLevel",
        "steps": [{"level": 5, "dice": "2d8"}, {"level": 11, "dice": "3d8"}],
    }


def test_scaling_lists_only_the_levels_that_change_the_roll() -> None:
    table = {"3": "4d6", "4": "4d6", "5": "5d6", "6": "5d6"}
    (roll,) = mechanics(
        _spell(damage=[{"damage_at_slot_level": table}]), "2014"
    )["damage"]
    assert roll.types == []
    assert roll.scaling is not None
    assert [step.level for step in roll.scaling.steps] == [5]


@pytest.mark.parametrize(
    "fields",
    [
        {"damage": [{"damage_at_slot_level": {"3": "8d6 OR 9d6"}}]},
        # the table has to start at the spell's own level
        {"damage": [{"damage_at_slot_level": {"4": "8d6"}}]},
        {"damage": [{"damage_type": {"index": "fire"}}]},
        {"dc": {"dc_type": {"index": "luck"}, "dc_success": "none"}},
    ],
)
def test_refuses_a_field_it_cannot_read(fields: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="cannot read"):
        mechanics(_spell(**fields), "2014")


@pytest.mark.parametrize(
    ("dice", "growth", "grown_twice"),
    [
        ("8d6", "1d6", "10d6"),
        ("10d6 + 40", "3d6", "16d6 + 40"),
        ("2d6 + MOD", "2d6", "6d6 + MOD"),
        ("70", "10", "90"),
    ],
)
def test_grows_a_roll(dice: str, growth: str, grown_twice: str) -> None:
    assert grown_dice(dice, growth, 2) == grown_twice


def test_refuses_to_grow_a_roll_by_other_dice() -> None:
    with pytest.raises(ValueError, match="cannot grow"):
        grown_dice("8d6", "1d8", 1)


# ── The SRD's spells ─────────────────────────────────────────────────────────


@cache
def _spells(edition: Edition) -> dict[str, dict[str, Any]]:
    records = read_snapshot("spells", snapshot_dir(edition))
    rows = build_rows(edition, "spells", records)
    return {row["slug"]: row["content"] for row in rows}


@cache
def _text(edition: Edition, slug: str) -> str:
    """Return a spell's rules as one line, dice written as ``stats`` has them.

    Two misprints in the 2014 text are fixed on the way.
    """
    content = _spells(edition)[slug]
    paragraphs = [*content["desc"], *(content.get("higher_level") or [])]
    text = re.sub(r"\s+", " ", " ".join(paragraphs))
    text = text.replace("1dl0", "1d10").replace("10d 10", "10d10")
    return re.sub(
        r"(\+|plus) your spellcasting ability modifier", "+ MOD", text
    )


def _each(edition: Edition) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """Yield every spell's slug, text, and stats."""
    for slug, content in _spells(edition).items():
        yield slug, _text(edition, slug), content["stats"]


def _rolls(stats: dict[str, Any]) -> list[dict[str, Any]]:
    """Return a spell's rolls, of damage and of healing."""
    return [*stats["damage"], *filter(None, [stats["healing"]])]


def _found(pattern: str, text: str) -> set[str]:
    return {match.lower() for match in re.findall(pattern, text, re.IGNORECASE)}


def _sentences(text: str) -> list[str]:
    return re.split(r"(?<=[.!?])\s", text)


@pytest.mark.parametrize("edition", ALL_EDITIONS)
@pytest.mark.parametrize("field", TABLES)
def test_every_correction_is_still_needed(
    monkeypatch: pytest.MonkeyPatch, edition: Edition, field: str
) -> None:
    spells = _spells(edition)  # built, and cached, with the corrections
    corrected = getattr(srd_spell_mechanics, TABLES[field])[edition]
    monkeypatch.setattr(srd_spell_mechanics, TABLES[field], {edition: {}})
    for slug in corrected:
        spell = spells[slug]
        try:
            uncorrected = dict(mechanics(spell, edition))[field]
        except ValueError:
            continue  # the data cannot be read without it
        dumped = to_jsonable_python(uncorrected, by_alias=False)
        assert dumped != spell["stats"][field], slug


# ── Attacks and saving throws ────────────────────────────────────────────────

NOT_CALLED_A_SPELL_ATTACK = {
    # the hound attacks, with the caster's own bonus
    "2014": {"faithful-hound"},
    "2024": set(),
}


@pytest.mark.parametrize("edition", ALL_EDITIONS)
def test_attacks_match_the_text(edition: Edition) -> None:
    differ = {
        slug
        for slug, text, stats in _each(edition)
        if _found(r"\b(melee|ranged) spell attack", text)
        != {kind for kind in [stats["attack"]] if kind}
    }
    assert differ == NOT_CALLED_A_SPELL_ATTACK[edition]


# a summoned creature's own actions call for these
SAVES_AGAINST_A_CREATURE = {
    "2014": set(),
    "2024": {"find-steed", "giant-insect", "summon-dragon"},
}


@pytest.mark.parametrize("edition", ALL_EDITIONS)
def test_saving_throws_match_the_text(edition: Edition) -> None:
    abilities = "|".join(get_args(Ability))
    differ = set()
    for slug, text, stats in _each(edition):
        # "make" keeps out "advantage on Wisdom saving throws"
        named = {
            *_found(rf"\b({abilities}) sav(?:e|ing throw)\b", text),
            *_found(rf"make ({abilities}) saving throws", text),
            *_found(rf"saving throw of ({abilities})", text),
        }
        save = stats["saving_throw"]
        if save["ability"] not in named if save else named:
            differ.add(slug)
    assert differ == SAVES_AGAINST_A_CREATURE[edition]


# half damage from something other than the save against the main effect
HALF_FROM_ANOTHER_SAVE = {
    "2014": {
        "earthquake",
        "prismatic-spray",
        "prismatic-wall",
        "storm-of-vengeance",
    },
    "2024": {
        "earthquake",
        "prismatic-spray",
        "prismatic-wall",
        "storm-of-vengeance",
        "summon-dragon",
    },
}


@pytest.mark.parametrize("edition", ALL_EDITIONS)
def test_a_save_halves_damage_when_the_text_says_so(edition: Edition) -> None:
    differ = set()
    for slug, text, stats in _each(edition):
        halves = _found(
            "half as much damage|half the initial damage"
            "|(?:takes|success:) half damage",
            text,
        )
        save = stats["saving_throw"]
        if bool(halves) != bool(save and save["on_success"] == "half"):
            differ.add(slug)
    assert differ == HALF_FROM_ANOTHER_SAVE[edition]


# ── Damage and healing ───────────────────────────────────────────────────────

DICE = r"\b\d+d\d+(?: \+ (?:\d+|MOD)\b)?"
INCREASE = r"increases? by (?:an additional )?(\d+d\d+|\d+)\b(?! feet)"

# dice that are not damage the spell deals, or hit points it restores
OTHER_DICE = {
    "2014": {
        # an unarmed strike it changes, and attacks by what it animates
        "alter-self": {"1d6"},
        "animate-objects": {
            "1d4 + 4",
            "1d8 + 2",
            "2d6 + 1",
            "2d10 + 2",
            "2d12 + 4",
        },
        # hit points it affects, or temporary ones
        "color-spray": {"2d10", "6d10"},
        "enhance-ability": {"2d6"},
        "false-life": {"1d4 + 4"},
        "sleep": {"2d8", "5d8"},
        # counts, distances, and times
        "control-weather": {"1d4"},
        "earthquake": {"1d6", "1d10"},
        "teleport": {"1d10"},
        "time-stop": {"1d4 + 1"},
        "wish": {"2d4"},
    },
    "2024": {
        # attacks it changes, and attacks by what it animates or summons
        "alter-self": {"1d6"},
        "animate-objects": {"1d4 + 3", "1d6", "1d12", "2d6 + 3", "2d12 + 3"},
        "find-steed": {"1d8", "2d8"},
        "giant-insect": {"1d4", "1d6 + 3", "1d10 + 3"},
        "shillelagh": {"2d6"},
        "summon-dragon": {"1d6 + 4", "2d6"},
        # damage it adds only from character level 5
        "true-strike": {"1d6", "2d6", "3d6"},
        # temporary hit points
        "false-life": {"2d4 + 4"},
        # added to, or taken from, other rolls
        "bane": {"1d4"},
        "bless": {"1d4"},
        "guidance": {"1d4"},
        "ray-of-enfeeblement": {"1d8"},
        "resistance": {"1d4"},
        "tsunami": {"1d10"},
        # rolled for a table, a count, a distance, or a time
        "blink": {"1d6"},
        "confusion": {"1d4", "1d10"},
        "control-weather": {"1d4"},
        "earthquake": {"1d6", "1d10"},
        "prismatic-spray": {"1d8"},
        "reincarnate": {"1d10"},
        "teleport": {"1d8", "1d100", "2d12"},
        "time-stop": {"1d4 + 1"},
        "wish": {"2d4"},
    },
}


@pytest.mark.parametrize("edition", ALL_EDITIONS)
def test_every_roll_in_stats_is_in_the_text(edition: Edition) -> None:
    for slug, text, stats in _each(edition):
        amounts = re.findall(rf"{DICE}|\b\d+\b", text)
        assert {roll["dice"] for roll in _rolls(stats)} <= set(amounts), slug
        # the damage follows the text's order: each roll comes after the last
        rest = iter(amounts)
        assert all(roll["dice"] in rest for roll in stats["damage"]), slug


@pytest.mark.parametrize("edition", ALL_EDITIONS)
def test_every_die_in_the_text_is_accounted_for(edition: Edition) -> None:
    left_out = {}
    for slug, text, stats in _each(edition):
        known = set(re.findall(INCREASE, text))
        for roll in _rolls(stats):
            known.add(roll["dice"])
            # a cantrip's text gives its larger rolls too
            if roll["scaling"] and roll["scaling"]["by"] == "characterLevel":
                known |= {step["dice"] for step in roll["scaling"]["steps"]}
        if other := set(re.findall(DICE, text)) - known:
            left_out[slug] = other
    assert left_out == OTHER_DICE[edition]


def _growth(roll: dict[str, Any]) -> str | None:
    """Return what a roll's first step adds: "1d6" if 8d6 becomes 9d6."""
    if roll["scaling"] is None:
        return None
    rolls = roll["dice"], roll["scaling"]["steps"][0]["dice"]
    base, grown = (dice.split(" ")[0] for dice in rolls)
    die = base.lstrip(string.digits)  # empty for a flat amount
    added = int(grown.removesuffix(die)) - int(base.removesuffix(die))
    return f"{added}{die}"


# increases of something other than one of the spell's own rolls
OTHER_INCREASES = {
    "2014": {
        # of whichever of its two rolls the caster picks
        "flame-strike": {"1d6"},
        # of a hit point maximum, by the roll itself
        "heroes-feast": {"2d10"},
    },
    "2024": {
        # of the attacks of what it animates
        "animate-objects": {"1d4"},
        "heroes-feast": {"2d10"},
    },
}


@pytest.mark.parametrize("edition", ALL_EDITIONS)
def test_rolls_grow_by_what_the_text_says(edition: Edition) -> None:
    left_out = {}
    for slug, text, stats in _each(edition):
        in_text = {
            increase
            for sentence in _sentences(text)
            if _found("damage|heal|hit point", sentence)
            for increase in re.findall(INCREASE, sentence)
        }
        in_stats = {_growth(roll) for roll in _rolls(stats)} - {None}
        assert in_stats <= in_text, slug
        if other := in_text - in_stats:
            left_out[slug] = other
    assert left_out == OTHER_INCREASES[edition]


@pytest.mark.parametrize("edition", ALL_EDITIONS)
def test_rolls_grow_at_every_level_they_should(edition: Edition) -> None:
    for slug, text, stats in _each(edition):
        level = _spells(edition)[slug]["level"]
        every = 2 if "for every two slot levels" in text else 1
        slots = range(level + every, HIGHEST_SLOT_LEVEL + 1, every)
        for roll in _rolls(stats):
            if growth := _growth(roll):
                steps = [
                    {"level": at, "dice": grown_dice(roll["dice"], growth, n)}
                    for n, at in enumerate(
                        slots if level else CANTRIP_LEVELS, 1
                    )
                ]
                by = "slotLevel" if level else "characterLevel"
                assert roll["scaling"] == {"by": by, "steps": steps}, slug
                if level == 0:  # "levels 5 (2d8), 11 (3d8), and 17 (4d8)"
                    larger = re.findall(r"\((\d+d\d+)\)", text)
                    assert [step["dice"] for step in steps] == larger, slug


# when one of a spell's rolls grows, the others do too, but for these
PARTLY_GROWS = {
    "2014": {"ice-storm"},
    "2024": {"ice-knife", "ice-storm", "vitriolic-sphere"},
}


@pytest.mark.parametrize("edition", ALL_EDITIONS)
def test_few_spells_grow_in_part(edition: Edition) -> None:
    partly = {
        slug
        for slug, _, stats in _each(edition)
        if len({roll["scaling"] is None for roll in _rolls(stats)}) > 1
    }
    assert partly == PARTLY_GROWS[edition]


TYPES = "|".join(get_args(DamageType))

OTHER_TYPED_DAMAGE = {
    "2014": {
        # an unarmed strike it changes
        "alter-self": {
            ("1d6", "bludgeoning"),
            ("1d6", "piercing"),
            ("1d6", "slashing"),
        },
        # what it takes to break a layer of the wall
        "prismatic-wall": {("25", "cold"), ("25", "fire"), ("60", "force")},
    },
    "2024": {
        # attacks by what it animates or summons
        "animate-objects": {("1d4 + 3", "force")},
        "giant-insect": {("1d4", "poison")},
        "prismatic-wall": {("25", "cold"), ("25", "fire"), ("60", "force")},
    },
}


def _typed_damage(text: str) -> set[tuple[str, str]]:
    """Return every amount the text puts beside a type: "8d6 fire damage"."""
    types = rf"(?P<types>(?:(?:{TYPES})(?:, or |, | or )?)+)"
    amount = rf"(?P<amount>{DICE}|\b\d+)"
    patterns = (
        rf"{amount} (?:extra |points of )?{types} damage",
        rf"{types} damage (?:to the target )?equal to {amount}",
    )
    return {
        (match["amount"], damage_type)
        for pattern in patterns
        for match in re.finditer(pattern, text, re.IGNORECASE)
        for damage_type in _found(TYPES, match["types"])
    }


@pytest.mark.parametrize("edition", ALL_EDITIONS)
def test_damage_types_match_the_text(edition: Edition) -> None:
    left_out = {}
    for slug, text, stats in _each(edition):
        in_text = _typed_damage(text)
        in_stats = {
            (roll["dice"], damage_type)
            for roll in stats["damage"]
            for damage_type in roll["types"]
        }
        if other := in_text - in_stats:
            left_out[slug] = other
        # all but the verb, in "force that creature"
        named = _found(rf"\b({TYPES})\b(?! that)", text)
        for roll in stats["damage"]:
            types = {kind for dice, kind in in_stats if dice == roll["dice"]}
            beside = {kind for dice, kind in in_text if dice == roll["dice"]}
            # the types beside the roll or, for a choice, all the text names
            assert types in (beside, named), slug
    assert left_out == OTHER_TYPED_DAMAGE[edition]


HEALS = (
    r"(?:regains?|gains?|restor(?:es?|ing)|increases? by)"
    r"(?: up to| a number of hit points equal to| hit points equal to)?"
    rf" ({DICE}|\d+\b)"
)
# the steed heals
OTHER_HEALING = {"2014": set(), "2024": {"find-steed"}}


@pytest.mark.parametrize("edition", ALL_EDITIONS)
def test_healing_matches_the_text(edition: Edition) -> None:
    differ = set()
    for slug, text, stats in _each(edition):
        in_text = {
            amount
            for sentence in _sentences(text)
            if "hit point" in sentence.lower()
            and "temporary" not in sentence.lower()
            for amount in re.findall(HEALS, sentence, re.IGNORECASE)
        }
        healing = stats["healing"]
        if healing["dice"] not in in_text if healing else in_text:
            differ.add(slug)
    assert differ == OTHER_HEALING[edition]


# ── Areas ────────────────────────────────────────────────────────────────────

SIZE = r"([\d,]+)[- ](foot|feet|mile)"
# how the text says each shape
SHAPES = {
    "circle": "circle",
    "cone": "cone",
    "cube": "cube|on a side",
    "cylinder": "cylinder|radius",
    "emanation": "emanation",
    "line": "line",
    "sphere": "sphere|radius|dome|within",
    "square": "square",
    "wall": "wall",
}
# the size of an object, a portal, a dwelling, a creature's breath, or one
# effect of several
OTHER_AREAS = {
    "2014": {"creation", "druidcraft", "fabricate"},
    "2024": {
        "creation",
        "druidcraft",
        "elementalism",
        "fabricate",
        "heroes-feast",
        "magnificent-mansion",
        "summon-dragon",
        "teleportation-circle",
    },
}


def _feet(size: str, unit: str) -> int:
    return int(size.replace(",", "")) * (5280 if unit.lower() == "mile" else 1)


@pytest.mark.parametrize("edition", ALL_EDITIONS)
def test_every_area_in_stats_is_in_the_text(edition: Edition) -> None:
    for slug, text, stats in _each(edition):
        if area := stats["area"]:
            sizes = {
                _feet(size, unit)
                for sentence in _sentences(text)
                if _found(SHAPES[area["shape"]], sentence)
                for size, unit in re.findall(SIZE, sentence, re.IGNORECASE)
            }
            assert area["size_feet"] in sizes, slug


@pytest.mark.parametrize("edition", ALL_EDITIONS)
def test_every_area_in_the_text_is_in_stats(edition: Edition) -> None:
    shapes = "circle|cone|cube|cylinder|emanation|sphere|square"
    stated = (
        rf"{SIZE}(?:[- ]radius)?,? (?:[\w-]+ )?(?:{shapes})s?\b"
        rf"|\b(?:line|wall)\b[^.]* {SIZE} long"
    )
    differ = {
        slug
        for slug, text, stats in _each(edition)
        if stats["area"] is None and re.search(stated, text, re.IGNORECASE)
    }
    assert differ == OTHER_AREAS[edition]
