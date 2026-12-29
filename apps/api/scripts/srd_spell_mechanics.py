"""Map the SRD data's mechanics fields into ``stats`` (ADR 0019).

The data carries an attack, a saving throw, damage, healing, and an area as
fields of their own on many spells. The functions here put them in the shape
``SpellStats`` holds. Where a field is missing or disagrees with the spell's
description, ``srd_spell_corrections.py`` has the value the description gives,
and it replaces the whole field.

A field in a form they do not know raises a ``ValueError``, as in
``srd_spell_stats.py``. Every function is pure.
"""

from __future__ import annotations

import itertools
import re
from typing import TYPE_CHECKING, Any, TypedDict

from app.schemas.spell_stats import (
    SpellArea,
    SpellDamage,
    SpellHealing,
    SpellSavingThrow,
    SpellScaling,
    SpellScalingStep,
)
from scripts.srd_spell_corrections import (
    AREAS,
    ATTACKS,
    DAMAGE,
    HEALING,
    SAVING_THROWS,
)

if TYPE_CHECKING:
    from app.editions import Edition
    from app.schemas.spell_stats import (
        Ability,
        AttackKind,
        SaveSuccess,
        ScalingBasis,
    )
    from scripts.srd_spell_corrections import Roll

HIGHEST_SLOT_LEVEL = 9
# the character levels at which a cantrip's dice grow
CANTRIP_LEVELS: tuple[int, ...] = (5, 11, 17)

_DICE_RE = re.compile(r"(\d+)(d\d+)?( \+ (?:\d+|MOD))?")
_ABILITIES: dict[str, Ability] = {
    "str": "strength",
    "dex": "dexterity",
    "con": "constitution",
    "int": "intelligence",
    "wis": "wisdom",
    "cha": "charisma",
}
_SAVE_SUCCESSES: dict[str, SaveSuccess] = {
    "half": "half",
    "none": "negates",
    "other": "special",
}
_DICE_TABLES: dict[str, ScalingBasis] = {
    "damage_at_slot_level": "slotLevel",
    "damage_at_character_level": "characterLevel",
    "heal_at_slot_level": "slotLevel",
}


class Mechanics(TypedDict):
    """The mechanics half of ``SpellStats``."""

    attack: AttackKind | None
    saving_throw: SpellSavingThrow | None
    damage: list[SpellDamage]
    healing: SpellHealing | None
    area: SpellArea | None


# ---------------------------------------------------------------------------
# Dice and how they grow
# ---------------------------------------------------------------------------


def _checked_dice(dice: str) -> str:
    if _DICE_RE.fullmatch(dice) is None:
        msg = f"cannot read the dice {dice!r}"
        raise ValueError(msg)
    return dice


def grown_dice(dice: str, growth: str, times: int) -> str:
    """Add to a roll the way "increases by 1d6 for each slot level" does.

    Args:
        dice: The roll to grow, such as "10d6 + 40".
        growth: What to add each time, such as "3d6": the same dice as the
            roll, or a flat amount if the roll is one.
        times: How many times to add it.

    Returns:
        The grown roll, such as "13d6 + 40" for one time.

    Raises:
        ValueError: If the growth is not of the same dice as the roll.
    """
    roll, step = _DICE_RE.fullmatch(dice), _DICE_RE.fullmatch(growth)
    if roll is None or step is None or roll[2] != step[2] or step[3]:
        msg = f"cannot grow {dice!r} by {growth!r}"
        raise ValueError(msg)
    count = int(roll[1]) + int(step[1]) * times
    return f"{count}{roll[2] or ''}{roll[3] or ''}"


def _scaling(
    by: ScalingBasis, base: str, dice_by_level: dict[int, str]
) -> SpellScaling | None:
    """Keep the levels at which a roll changes, or None if it never does."""
    rolls = [base, *dice_by_level.values()]
    steps = [
        SpellScalingStep(level=level, dice=dice)
        for level, (before, dice) in zip(
            dice_by_level, itertools.pairwise(rolls), strict=True
        )
        if dice != before
    ]
    return SpellScaling(by=by, steps=steps) if steps else None


def _table(
    entry: dict[str, Any], spell_level: int
) -> tuple[str, SpellScaling | None]:
    """Read a dice table, such as ``{"3": "8d6", "4": "9d6"}``.

    Args:
        entry: A field holding one table, keyed by slot or character level.
        spell_level: The spell's level, where a table by slot has to start.

    Returns:
        The roll at the spell's own level, and how it grows.

    Raises:
        ValueError: If the entry does not hold exactly one table, the table
            starts elsewhere, or its dice are in no known form.
    """
    tables = [
        (entry[key], by) for key, by in _DICE_TABLES.items() if key in entry
    ]
    if len(tables) != 1:
        msg = f"cannot read the dice table {entry!r}"
        raise ValueError(msg)
    ((table, by),) = tables
    dice = {int(level): _checked_dice(table[level]) for level in table}
    first, *rest = sorted(dice)
    if first != (spell_level if by == "slotLevel" else 1):
        msg = f"cannot read a dice table that starts at level {first}"
        raise ValueError(msg)
    return dice[first], _scaling(by, dice[first], {n: dice[n] for n in rest})


def _corrected_scaling(roll: Roll, spell_level: int) -> SpellScaling | None:
    """Build the table a correction describes by what each level adds."""
    if roll.growth is None:
        return None
    if spell_level == 0:
        by: ScalingBasis = "characterLevel"
        levels = CANTRIP_LEVELS
    else:
        by = "slotLevel"
        levels = tuple(range(spell_level + 1, HIGHEST_SLOT_LEVEL + 1))
    return _scaling(
        by,
        roll.dice,
        {
            level: grown_dice(roll.dice, roll.growth, times)
            for times, level in enumerate(levels, start=1)
        },
    )


# ---------------------------------------------------------------------------
# The fields
# ---------------------------------------------------------------------------


def _attack(content: dict[str, Any], edition: Edition) -> AttackKind | None:
    corrections = ATTACKS[edition]
    if content["index"] in corrections:
        return corrections[content["index"]]
    attack: AttackKind | None = content.get("attack_type")
    return attack


def _saving_throw(
    content: dict[str, Any], edition: Edition
) -> SpellSavingThrow | None:
    if save := SAVING_THROWS[edition].get(content["index"]):
        ability, on_success = save
        return SpellSavingThrow(ability=ability, on_success=on_success)
    dc = content.get("dc")
    if dc is None:
        return None
    try:
        return SpellSavingThrow(
            ability=_ABILITIES[dc["dc_type"]["index"]],
            on_success=_SAVE_SUCCESSES[dc["dc_success"]],
        )
    except KeyError as error:
        msg = f"cannot read the saving throw {dc!r}"
        raise ValueError(msg) from error


def _damage(content: dict[str, Any], edition: Edition) -> list[SpellDamage]:
    level = content["level"]
    rolls = DAMAGE[edition].get(content["index"])
    if rolls is not None:
        return [
            SpellDamage(
                dice=_checked_dice(roll.dice),
                types=list(roll.types),
                scaling=_corrected_scaling(roll, level),
            )
            for roll in rolls
        ]
    # a list in the 2014 data, one entry in the 2024 data
    entries = content.get("damage") or []
    damage = []
    for entry in entries if isinstance(entries, list) else [entries]:
        dice, scaling = _table(entry, level)
        damage_type = entry.get("damage_type")
        damage.append(
            SpellDamage(
                dice=dice,
                types=[damage_type["index"]] if damage_type else [],
                scaling=scaling,
            )
        )
    return damage


def _healing(content: dict[str, Any], edition: Edition) -> SpellHealing | None:
    corrections = HEALING[edition]
    if content["index"] in corrections:
        roll = corrections[content["index"]]
        if roll is None:
            return None
        dice = _checked_dice(roll.dice)
        scaling = _corrected_scaling(roll, content["level"])
    elif "heal_at_slot_level" in content:
        table = {"heal_at_slot_level": content["heal_at_slot_level"]}
        dice, scaling = _table(table, content["level"])
    else:
        return None
    return SpellHealing(dice=dice, scaling=scaling)


def _area(content: dict[str, Any], edition: Edition) -> SpellArea | None:
    corrections = AREAS[edition]
    if content["index"] in corrections:
        area = corrections[content["index"]]
        if area is None:
            return None
        shape, size_feet = area
    elif upstream := content.get("area_of_effect"):
        shape, size_feet = upstream["type"], upstream["size"]
    else:
        return None
    return SpellArea(shape=shape, size_feet=size_feet)


def mechanics(content: dict[str, Any], edition: Edition) -> Mechanics:
    """Build the mechanics half of a spell's ``stats``.

    Args:
        content: The converted spell content.
        edition: The SRD edition it belongs to.

    Returns:
        The attack, saving throw, damage, healing, and area, corrected where
        the data falls short of the description.

    Raises:
        ValueError: If a field is in a form it does not know.
    """
    return {
        "attack": _attack(content, edition),
        "saving_throw": _saving_throw(content, edition),
        "damage": _damage(content, edition),
        "healing": _healing(content, edition),
        "area": _area(content, edition),
    }
