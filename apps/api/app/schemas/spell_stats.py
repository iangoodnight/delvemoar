"""A spell's rules as values, for SRD spells and homebrew alike (ADR 0019).

The SRD writes a spell's rules as text ("1 action", "150 feet").
``SpellStats`` holds the same rules as values a client can filter, compare,
or lay out without parsing. It sits in a spell's content as ``stats``, beside
the text. The SRD loader builds it for SRD spells.

Every member is always present, and null when it does not apply. A unit of
``special`` means the rule fits no value, and ``text`` has it in words.
"""

from typing import Literal

from pydantic import Field

from app.schemas.base import AppSchema

CastingTimeUnit = Literal[
    "action", "bonusAction", "reaction", "minute", "hour", "special"
]
RangeUnit = Literal[
    "self", "touch", "feet", "miles", "sight", "unlimited", "special"
]
DurationUnit = Literal[
    "instantaneous",
    "round",
    "minute",
    "hour",
    "day",
    "untilDispelled",
    "untilDispelledOrTriggered",
    "special",
]
AttackKind = Literal["melee", "ranged"]
Ability = Literal[
    "strength",
    "dexterity",
    "constitution",
    "intelligence",
    "wisdom",
    "charisma",
]
SaveSuccess = Literal["half", "negates", "special"]
DamageType = Literal[
    "acid",
    "bludgeoning",
    "cold",
    "fire",
    "force",
    "lightning",
    "necrotic",
    "piercing",
    "poison",
    "psychic",
    "radiant",
    "slashing",
    "thunder",
]
ScalingBasis = Literal["slotLevel", "characterLevel"]
AreaShape = Literal[
    "circle",
    "cone",
    "cube",
    "cylinder",
    "emanation",
    "line",
    "sphere",
    "square",
    "wall",
]


class SpellCastingTime(AppSchema):
    """How long a spell takes to cast, such as 1 action or 10 minutes."""

    amount: int | None = Field(
        description="How many of the unit; null when the unit is special.",
        examples=[1],
    )
    unit: CastingTimeUnit = Field(
        description="What the amount counts, or special for `text`.",
        examples=["action"],
    )
    trigger: str | None = Field(
        description=(
            "What lets you take the reaction, or a bonus action that follows "
            "something else. Null when there is no trigger, or when the "
            "source does not give it."
        ),
        examples=["when you or a creature within 60 feet of you falls"],
    )
    text: str | None = Field(
        description="A special casting time in words; null for any other.",
        examples=["Action (Overgrowth) or 8 hours (Enrichment)"],
    )


class SpellRange(AppSchema):
    """How far from the caster a spell can reach."""

    amount: int | None = Field(
        description="The distance; null when the unit is not feet or miles.",
        examples=[150],
    )
    unit: RangeUnit = Field(
        description=(
            "What the amount counts, a range that has no distance, or "
            "special for `text`."
        ),
        examples=["feet"],
    )
    text: str | None = Field(
        description="A special range in words; null for any other.",
        examples=["Special"],
    )


class SpellMaterial(AppSchema):
    """A spell's material component."""

    text: str = Field(
        description="The material, in the spell's own words.",
        examples=["a diamond worth 300+ GP, which the spell consumes"],
    )
    cost_gp: float | None = Field(
        description=(
            "The least the material can cost, in gold pieces: all of it "
            "together, for a single target. Null when no cost is given."
        ),
        examples=[300],
    )
    consumed: bool = Field(
        description="Whether the spell uses up any of the material.",
        examples=[True],
    )


class SpellComponents(AppSchema):
    """What casting a spell requires."""

    verbal: bool = Field(
        description="Whether the spell has a verbal component.",
        examples=[True],
    )
    somatic: bool = Field(
        description="Whether the spell has a somatic component.",
        examples=[True],
    )
    material: SpellMaterial | None = Field(
        description="The material component, or null when there is none."
    )


class SpellDuration(AppSchema):
    """How long a spell lasts."""

    amount: int | None = Field(
        description="How many of the unit; null when the unit has no number.",
        examples=[10],
    )
    unit: DurationUnit = Field(
        description=(
            "What the amount counts, a duration that has no number, or "
            "special for `text`."
        ),
        examples=["minute"],
    )
    up_to: bool = Field(
        description=(
            "Whether the amount is the longest the spell can last, as with "
            "'up to 10 minutes'."
        ),
        examples=[True],
    )
    text: str | None = Field(
        description="A special duration in words; null for any other.",
        examples=["Special"],
    )


class SpellSavingThrow(AppSchema):
    """The saving throw against a spell's main effect."""

    ability: Ability = Field(
        description="The ability the target saves with.",
        examples=["dexterity"],
    )
    on_success: SaveSuccess = Field(
        description=(
            "What a success does: halves the damage, negates the effect, or "
            "something only the description explains."
        ),
        examples=["half"],
    )


class SpellScalingStep(AppSchema):
    """What a roll becomes from one level on."""

    level: int = Field(
        description="The first slot level or character level it applies at.",
        examples=[4],
    )
    dice: str = Field(
        description="The whole roll from that level on, not what it adds.",
        examples=["9d6"],
    )


class SpellScaling(AppSchema):
    """How a roll grows."""

    by: ScalingBasis = Field(
        description=(
            "Whether it grows with the slot the spell is cast from or, for a "
            "cantrip, with the caster's level."
        ),
        examples=["slotLevel"],
    )
    steps: list[SpellScalingStep] = Field(
        description=(
            "Each level at which the roll changes, lowest first. A step holds "
            "until the next one."
        )
    )


class SpellDamage(AppSchema):
    """One roll, or flat amount, of damage that a spell deals or adds."""

    dice: str = Field(
        description=(
            "The roll at the spell's own level: dice such as `8d6`, a flat "
            "amount such as `70`, or either plus a number or `MOD`, the "
            "caster's spellcasting ability modifier. For a spell with several "
            "rays, beams, or darts, the roll of one of them."
        ),
        examples=["8d6"],
    )
    types: list[DamageType] = Field(
        description=(
            "The damage type, or every type it can be when the caster or a "
            "roll decides. Empty when the spell names none."
        ),
        examples=[["fire"]],
    )
    scaling: SpellScaling | None = Field(
        description="How the roll grows, or null when it does not."
    )


class SpellHealing(AppSchema):
    """The hit points a spell restores."""

    dice: str = Field(
        description=(
            "The roll at the spell's own level, written as damage dice are."
        ),
        examples=["2d8 + MOD"],
    )
    scaling: SpellScaling | None = Field(
        description="How the roll grows, or null when it does not."
    )


class SpellArea(AppSchema):
    """The area a spell affects."""

    shape: AreaShape = Field(
        description="The area's shape.", examples=["sphere"]
    )
    size_feet: int = Field(
        description=(
            "The area's size, in feet: the radius of a circle, cylinder, "
            "emanation, or sphere; the length of a cone, line, or wall; the "
            "side of a cube or square."
        ),
        examples=[20],
    )


class SpellStats(AppSchema):
    """A spell's rules as values."""

    casting_time: SpellCastingTime = Field(
        description="How long the spell takes to cast."
    )
    range: SpellRange = Field(description="How far the spell can reach.")
    components: SpellComponents = Field(
        description="What casting the spell requires."
    )
    duration: SpellDuration = Field(description="How long the spell lasts.")
    attack: AttackKind | None = Field(
        description=(
            "The kind of spell attack it makes, or null when it makes none."
        ),
        examples=["ranged"],
    )
    saving_throw: SpellSavingThrow | None = Field(
        description=(
            "The saving throw against the spell's main effect, or null when "
            "there is none. The description covers any others."
        )
    )
    damage: list[SpellDamage] = Field(
        description=(
            "Every roll or flat amount of damage the spell deals, or adds to "
            "another attack, in the order the description gives them. They "
            "are not always dealt together. Empty when there is none."
        )
    )
    healing: SpellHealing | None = Field(
        description=(
            "The hit points the spell restores, or null when it restores "
            "none, or gives no number. Temporary hit points are not included."
        )
    )
    area: SpellArea | None = Field(
        description=(
            "The area the spell affects, or null when it has none or one that "
            "no shape fits. Of several areas, the size of one; of several "
            "shapes to choose from, the first."
        )
    )
