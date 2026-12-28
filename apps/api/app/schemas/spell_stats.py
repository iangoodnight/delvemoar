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
