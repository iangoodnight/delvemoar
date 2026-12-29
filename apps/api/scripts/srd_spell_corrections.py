"""Spell mechanics the SRD data lacks or gets wrong, read by hand (ADR 0019).

Each table replaces one field of the data, for the spells it names, with the
value the spell's description gives. ``None``, or an empty list, says the
spell has none, where the data has one.

These rules decide the value when a description allows several:

- **Saving throw:** the one against the spell's main effect.
- **Damage:** every roll and flat amount the spell deals or adds to another
  attack, one entry each, in the description's order. That includes damage to
  the caster, but not a changed weapon die, a summoned creature's attacks, or
  the damage it takes to break something the spell made.
- **Healing:** hit points restored. Temporary hit points are not healing.
- **Area:** the space the spell affects. Of several areas, the size of one; of
  several shapes to choose from, the first. A light's radius, a sensor's
  range, a portal, or an object's size is not an area, but the largest size of
  an illusion is.

``tests/test_srd_spell_mechanics.py`` checks every value here against the
spell's description. It also checks that each entry still changes something,
so it fails when a refreshed snapshot no longer needs one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.editions import Edition
    from app.schemas.spell_stats import (
        Ability,
        AreaShape,
        AttackKind,
        DamageType,
        SaveSuccess,
    )


@dataclass(frozen=True)
class Roll:
    """A roll or flat amount, and what it gains.

    Attributes:
        dice: The roll at the spell's own level, such as ``"10d6 + 40"``.
        types: The damage type, or each type it can be. Empty for healing, and
            when the spell names no type.
        growth: What each slot level above the spell's own adds or, for a
            cantrip, what character levels 5, 11, and 17 add. None when the
            roll does not grow.
    """

    dice: str
    types: tuple[DamageType, ...] = ()
    growth: str | None = None


# ---------------------------------------------------------------------------
# Attacks
# ---------------------------------------------------------------------------

ATTACKS: dict[Edition, dict[str, AttackKind | None]] = {
    "2014": {
        "arcane-hand": "melee",
        "dispel-evil-and-good": "melee",
        "flame-blade": "melee",
        "scorching-ray": "ranged",
    },
    "2024": {},
}

# ---------------------------------------------------------------------------
# Saving throws
# ---------------------------------------------------------------------------

SAVING_THROWS: dict[Edition, dict[str, tuple[Ability, SaveSuccess]]] = {
    "2014": {
        "antipathy-sympathy": ("wisdom", "negates"),
        "call-lightning": ("dexterity", "half"),
        "detect-thoughts": ("wisdom", "special"),
        "dispel-evil-and-good": ("charisma", "negates"),
        "dominate-person": ("wisdom", "negates"),
        "earthquake": ("dexterity", "negates"),
        "flaming-sphere": ("dexterity", "half"),
        "forcecage": ("charisma", "special"),
        "glyph-of-warding": ("dexterity", "half"),
        "holy-aura": ("constitution", "negates"),
        "irresistible-dance": ("wisdom", "negates"),
        "levitate": ("constitution", "negates"),
        "power-word-stun": ("constitution", "negates"),
        "prismatic-wall": ("dexterity", "special"),
        "sanctuary": ("wisdom", "negates"),
        "seeming": ("charisma", "negates"),
        "sleet-storm": ("dexterity", "negates"),
        "spirit-guardians": ("wisdom", "half"),
        "symbol": ("constitution", "half"),
        "true-polymorph": ("wisdom", "negates"),
        "wall-of-stone": ("dexterity", "special"),
        "web": ("dexterity", "negates"),
        "zone-of-truth": ("charisma", "negates"),
    },
    "2024": {
        "arcane-hand": ("strength", "negates"),
        "heat-metal": ("constitution", "special"),
        "magic-circle": ("charisma", "special"),
        "prismatic-wall": ("dexterity", "special"),
        "symbol": ("constitution", "half"),
    },
}

# ---------------------------------------------------------------------------
# Damage
# ---------------------------------------------------------------------------

_DRAGON: tuple[DamageType, ...] = (
    "acid",
    "cold",
    "fire",
    "lightning",
    "poison",
)
_GLYPH: tuple[DamageType, ...] = (
    "acid",
    "cold",
    "fire",
    "lightning",
    "thunder",
)
# the prismatic layers that deal damage, red to blue
_PRISMATIC: tuple[DamageType, ...] = (
    "fire",
    "acid",
    "lightning",
    "poison",
    "cold",
)
_CONJURED_SPIRIT: tuple[DamageType, ...] = (
    "lightning",
    "thunder",
    "fire",
    "cold",
)

DAMAGE: dict[Edition, dict[str, list[Roll]]] = {
    "2014": {
        "acid-arrow": [
            Roll("4d4", ("acid",), "1d4"),
            Roll("2d4", ("acid",), "1d4"),
        ],
        "arcane-hand": [
            Roll("4d8", ("force",), "2d8"),
            Roll("2d6 + MOD", ("bludgeoning",), "2d6"),
        ],
        "bestow-curse": [Roll("1d8", ("necrotic",))],
        "contact-other-plane": [Roll("6d6", ("psychic",))],
        "disintegrate": [Roll("10d6 + 40", ("force",), "3d6")],
        "earthquake": [
            Roll("50", ("bludgeoning",)),
            Roll("5d6", ("bludgeoning",)),
        ],
        "enlarge-reduce": [Roll("1d4")],
        "fire-shield": [Roll("2d8", ("fire", "cold"))],
        # a higher slot adds to one of the two, whichever the caster picks
        "flame-strike": [Roll("4d6", ("fire",)), Roll("4d6", ("radiant",))],
        "forbiddance": [Roll("5d10", ("radiant", "necrotic"))],
        "freezing-sphere": [Roll("10d6", ("cold",), "1d6")],
        "geas": [Roll("5d10", ("psychic",))],
        "glyph-of-warding": [Roll("5d8", _GLYPH, "1d8")],
        "hunters-mark": [Roll("1d6")],
        "magic-missile": [Roll("1d4 + 1", ("force",))],
        "meld-into-stone": [
            Roll("6d6", ("bludgeoning",)),
            Roll("50", ("bludgeoning",)),
        ],
        "phantasmal-killer": [Roll("4d10", ("psychic",), "1d10")],
        "prismatic-spray": [Roll("10d6", _PRISMATIC)],
        "prismatic-wall": [Roll("10d6", (layer,)) for layer in _PRISMATIC],
        # its dice count the hit points that fall asleep
        "sleep": [],
        "spike-growth": [Roll("2d4", ("piercing",))],
        "spirit-guardians": [Roll("3d8", ("radiant", "necrotic"), "1d8")],
        "storm-of-vengeance": [
            Roll("2d6", ("thunder",)),
            Roll("1d6", ("acid",)),
            Roll("10d6", ("lightning",)),
            Roll("2d6", ("bludgeoning",)),
            Roll("1d6", ("cold",)),
        ],
        "symbol": [Roll("10d10", ("necrotic",))],
        "teleport": [Roll("3d10", ("force",))],
        "wall-of-fire": [Roll("5d8", ("fire",), "1d8")],
        "wall-of-ice": [
            Roll("10d6", ("cold",), "2d6"),
            Roll("5d6", ("cold",), "1d6"),
        ],
        "wall-of-thorns": [
            Roll("7d8", ("piercing",), "1d8"),
            Roll("7d8", ("slashing",), "1d8"),
        ],
        "web": [Roll("2d4", ("fire",))],
        "weird": [Roll("4d10", ("psychic",))],
        "wish": [Roll("1d10", ("necrotic",))],
    },
    "2024": {
        "acid-arrow": [
            Roll("4d4", ("acid",), "1d4"),
            Roll("2d4", ("acid",), "1d4"),
        ],
        "arcane-hand": [
            Roll("5d8", ("force",), "2d8"),
            Roll("4d6 + MOD", ("bludgeoning",), "2d6"),
        ],
        "arcane-sword": [Roll("4d12 + MOD", ("force",))],
        "chromatic-orb": [
            Roll(
                "3d8",
                ("acid", "cold", "fire", "lightning", "poison", "thunder"),
                "1d8",
            )
        ],
        "conjure-elemental": [
            Roll("8d8", _CONJURED_SPIRIT, "1d8"),
            Roll("4d8", _CONJURED_SPIRIT, "1d8"),
        ],
        "conjure-fey": [Roll("3d12 + MOD", ("psychic",), "1d12")],
        "conjure-minor-elementals": [
            Roll("2d8", ("acid", "cold", "fire", "lightning"), "1d8")
        ],
        "delayed-blast-fireball": [Roll("12d6", ("fire",), "1d6")],
        "disintegrate": [Roll("10d6 + 40", ("force",), "3d6")],
        "dragons-breath": [Roll("3d6", _DRAGON, "1d6")],
        "earthquake": [
            Roll("50", ("bludgeoning",)),
            Roll("12d6", ("bludgeoning",)),
        ],
        "enlarge-reduce": [Roll("1d4")],
        "finger-of-death": [Roll("7d8 + 30", ("necrotic",))],
        "fire-shield": [Roll("2d8", ("fire", "cold"))],
        "flame-blade": [Roll("3d6 + MOD", ("fire",), "1d6")],
        "flame-strike": [
            Roll("5d6", ("fire",), "1d6"),
            Roll("5d6", ("radiant",), "1d6"),
        ],
        "forbiddance": [Roll("5d10", ("radiant", "necrotic"))],
        "glyph-of-warding": [Roll("5d8", _GLYPH, "1d8")],
        "guardian-of-faith": [Roll("20", ("radiant",))],
        "ice-knife": [
            Roll("1d10", ("piercing",)),
            Roll("2d6", ("cold",), "1d6"),
        ],
        "ice-storm": [
            Roll("2d10", ("bludgeoning",), "1d10"),
            Roll("4d6", ("cold",)),
        ],
        "magic-missile": [Roll("1d4 + 1", ("force",))],
        "meld-into-stone": [
            Roll("6d6", ("force",)),
            Roll("50", ("force",)),
        ],
        "meteor-swarm": [
            Roll("20d6", ("fire",)),
            Roll("20d6", ("bludgeoning",)),
        ],
        "prismatic-spray": [Roll("12d6", _PRISMATIC)],
        "prismatic-wall": [Roll("12d6", (layer,)) for layer in _PRISMATIC],
        "sorcerous-burst": [
            Roll(
                "1d8",
                (
                    "acid",
                    "cold",
                    "fire",
                    "lightning",
                    "poison",
                    "psychic",
                    "thunder",
                ),
                "1d8",
            )
        ],
        "spirit-guardians": [Roll("3d8", ("radiant", "necrotic"), "1d8")],
        "spiritual-weapon": [Roll("1d8 + MOD", ("force",), "1d8")],
        "storm-of-vengeance": [
            Roll("2d6", ("thunder",)),
            Roll("4d6", ("acid",)),
            Roll("10d6", ("lightning",)),
            Roll("2d6", ("bludgeoning",)),
            Roll("1d6", ("cold",)),
        ],
        # the wave as it appears, then as it moves
        "tsunami": [
            Roll("6d10", ("bludgeoning",)),
            Roll("5d10", ("bludgeoning",)),
        ],
        "vitriolic-sphere": [
            Roll("10d4", ("acid",), "2d4"),
            Roll("5d4", ("acid",)),
        ],
        "wall-of-ice": [
            Roll("10d6", ("cold",), "2d6"),
            Roll("5d6", ("cold",), "1d6"),
        ],
        "wall-of-thorns": [
            Roll("7d8", ("piercing",), "1d8"),
            Roll("7d8", ("slashing",), "1d8"),
        ],
        "weird": [Roll("10d10", ("psychic",)), Roll("5d10", ("psychic",))],
    },
}

# ---------------------------------------------------------------------------
# Healing
# ---------------------------------------------------------------------------

HEALING: dict[Edition, dict[str, Roll | None]] = {
    "2014": {
        # temporary hit points
        "false-life": None,
        "goodberry": Roll("1"),
        "heroes-feast": Roll("2d10"),
    },
    "2024": {
        "aid": Roll("5", growth="5"),
        "aura-of-life": Roll("1"),
        "goodberry": Roll("1"),
        "heal": Roll("70", growth="10"),
        "heroes-feast": Roll("2d10"),
        "mass-heal": Roll("700"),
        "prayer-of-healing": Roll("2d8", growth="1d8"),
        "regenerate": Roll("4d8 + 15"),
    },
}

# ---------------------------------------------------------------------------
# Areas
# ---------------------------------------------------------------------------

AREAS: dict[Edition, dict[str, tuple[AreaShape, int] | None]] = {
    "2014": {
        "arcane-eye": None,
        "black-tentacles": ("square", 20),
        "blade-barrier": ("wall", 100),
        "creation": None,
        "earthquake": ("circle", 100),
        "entangle": ("square", 20),
        "fire-shield": None,
        "fire-storm": ("cube", 10),
        "flame-strike": ("cylinder", 10),
        "forbiddance": None,
        "glyph-of-warding": ("sphere", 20),
        "grease": ("square", 10),
        "guardian-of-faith": ("sphere", 10),
        "guards-and-wards": ("square", 50),
        "hypnotic-pattern": ("cube", 30),
        "magnificent-mansion": None,
        "major-image": ("cube", 20),
        "minor-illusion": ("cube", 5),
        "mirage-arcane": ("square", 5280),
        "move-earth": ("square", 40),
        "plant-growth": ("sphere", 100),
        "prismatic-wall": ("wall", 90),
        "purify-food-and-drink": ("sphere", 5),
        "spike-growth": ("sphere", 20),
        "sunburst": ("sphere", 60),
        "symbol": ("sphere", 60),
        "telekinesis": None,
        "teleportation-circle": None,
        "wall-of-fire": ("wall", 60),
        "wall-of-force": ("sphere", 10),
        "wall-of-thorns": ("wall", 60),
        "wind-wall": ("wall", 50),
        "word-of-recall": None,
    },
    "2024": {
        "black-tentacles": ("square", 20),
        "blade-barrier": ("wall", 100),
        "earthquake": ("circle", 100),
        "entangle": ("square", 20),
        "fire-storm": ("cube", 10),
        "grease": ("square", 10),
        "guardian-of-faith": ("sphere", 10),
        "guards-and-wards": ("square", 50),
        "major-image": ("cube", 20),
        "minor-illusion": ("cube", 5),
        "mirage-arcane": ("square", 5280),
        "move-earth": ("square", 40),
        "phantasmal-force": ("cube", 10),
        "prismatic-wall": ("wall", 90),
        "storm-of-vengeance": ("sphere", 300),
        "tsunami": ("wall", 300),
        "wall-of-fire": ("wall", 60),
        "wall-of-force": ("sphere", 10),
        "wall-of-ice": ("sphere", 10),
        "wall-of-thorns": ("wall", 60),
        "wind-wall": ("wall", 50),
    },
}
