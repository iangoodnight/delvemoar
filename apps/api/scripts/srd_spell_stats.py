"""Build a spell's ``stats`` from the SRD data (ADR 0019).

The data keeps casting time, range, components, and duration as text. The
functions here read that text, in either edition's wording, into the values
``SpellStats`` holds. ``srd_spell_mechanics.py`` maps the rest, which the data
has as fields.

Text they cannot read raises a ``ValueError``, so new wording in a refreshed
snapshot fails the vendored-data tests instead of loading a wrong value. Every
function is pure.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from app.schemas.spell_stats import (
    SpellCastingTime,
    SpellComponents,
    SpellDuration,
    SpellMaterial,
    SpellRange,
    SpellStats,
)
from scripts.srd_spell_mechanics import mechanics

if TYPE_CHECKING:
    from app.editions import Edition
    from app.schemas.spell_stats import (
        CastingTimeUnit,
        DurationUnit,
        RangeUnit,
    )

# ---------------------------------------------------------------------------
# Casting time
# ---------------------------------------------------------------------------

_CASTING_TIME_RE = re.compile(
    r"(?:(\d+) )?(action|bonus action|reaction|minute|hour)s?"
    r"(?:, which you take (.+))?",
    re.IGNORECASE,
)
_CASTING_TIME_UNITS: dict[str, CastingTimeUnit] = {
    "action": "action",
    "bonus action": "bonusAction",
    "reaction": "reaction",
    "minute": "minute",
    "hour": "hour",
}
# casting times no single amount and unit can state
_SPECIAL_CASTING_TIMES = frozenset(
    {"Action (Overgrowth) or 8 hours (Enrichment)"}
)


def casting_time(text: str) -> SpellCastingTime:
    """Read a casting time, such as "1 bonus action" or "Action".

    Args:
        text: The SRD's casting time.

    Returns:
        The casting time as values. 2024's "Reaction, which you take when you
        fall" becomes a reaction with the trigger "when you fall".

    Raises:
        ValueError: If the text is in no known form.
    """
    if text in _SPECIAL_CASTING_TIMES:
        return SpellCastingTime(
            amount=None, unit="special", trigger=None, text=text
        )
    match = _CASTING_TIME_RE.fullmatch(text)
    if match is None:
        msg = f"cannot read the casting time {text!r}"
        raise ValueError(msg)
    amount, unit, trigger = match.groups()
    return SpellCastingTime(
        amount=int(amount or 1),
        unit=_CASTING_TIME_UNITS[unit.lower()],
        trigger=trigger,
        text=None,
    )


# ---------------------------------------------------------------------------
# Range
# ---------------------------------------------------------------------------

_DISTANCE_RE = re.compile(r"([\d,]+) (feet|miles?)", re.IGNORECASE)
_RANGES: dict[str, RangeUnit] = {
    "self": "self",
    "touch": "touch",
    "sight": "sight",
    "unlimited": "unlimited",
    "special": "special",
}


def spell_range(text: str) -> SpellRange:
    """Read a range, such as "150 feet" or "Self".

    Args:
        text: The SRD's range.

    Returns:
        The range as values.

    Raises:
        ValueError: If the text is in no known form.
    """
    if unit := _RANGES.get(text.lower()):
        return SpellRange(
            amount=None, unit=unit, text=text if unit == "special" else None
        )
    match = _DISTANCE_RE.fullmatch(text)
    if match is None:
        msg = f"cannot read the range {text!r}"
        raise ValueError(msg)
    amount, distance = match.groups()
    return SpellRange(
        amount=int(amount.replace(",", "")),
        unit="feet" if distance.lower() == "feet" else "miles",
        text=None,
    )


# ---------------------------------------------------------------------------
# Components
# ---------------------------------------------------------------------------

_PRICE_RE = re.compile(r"(\d[\d,]*)\+? ?(gp|sp|cp)\b", re.IGNORECASE)
_GP_PER_COIN = {"gp": 1.0, "sp": 0.1, "cp": 0.01}
# wording that makes a price more, or less, than the one number in it
_COUNTED_PRICE_RE = re.compile(
    r"\d\+? ?(?:gp|sp|cp)\b.*\b(?:each|per)\b"
    r"|\beach\b.*\d\+? ?(?:gp|sp|cp)\b"
    r"|\b(?:gold|silver|copper) pieces?\b",
    re.IGNORECASE,
)

# Costs read by hand: the text has several prices, counts one, or names coins.
# Each is the total for one target, the least the caster can spend.
MATERIAL_COSTS_GP: dict[Edition, dict[str, float]] = {
    "2014": {
        "astral-projection": 1100,
        "clone": 3000,
        "create-undead": 150,
        "gentle-repose": 0.02,
        "imprisonment": 500,
        "legend-lore": 450,
        "magnificent-mansion": 15,
        "secret-chest": 5050,
        "warding-bond": 100,
    },
    "2024": {
        "astral-projection": 1100,
        "clone": 3000,
        "create-undead": 150,
        "detect-thoughts": 0.01,
        "gentle-repose": 0.02,
        "legend-lore": 450,
        "secret-chest": 5050,
        "warding-bond": 100,
    },
}


def material_cost(text: str) -> float | None:
    """Read what a material costs, in gold pieces.

    Args:
        text: The SRD's material component.

    Returns:
        The one price in the text, or None when it gives none.

    Raises:
        ValueError: If the text has several prices, or counts one.
    """
    prices = _PRICE_RE.findall(text)
    if len(prices) > 1 or _COUNTED_PRICE_RE.search(text):
        msg = f"cannot read one price in the material {text!r}"
        raise ValueError(msg)
    if not prices:
        return None
    ((amount, coin),) = prices
    return int(amount.replace(",", "")) * _GP_PER_COIN[coin.lower()]


def components(content: dict[str, Any], edition: Edition) -> SpellComponents:
    """Read a spell's components and its material.

    Args:
        content: The converted spell content.
        edition: The SRD edition it belongs to.

    Returns:
        The components as values.

    Raises:
        ValueError: If a component is unknown, or a material has a component
            letter but no text, or text but no letter.
    """
    letters = set(content["components"])
    text = content.get("material")
    if not letters <= {"V", "S", "M"} or ("M" in letters) != bool(text):
        msg = f"cannot read the components {content['components']!r}"
        raise ValueError(msg)
    material = None
    if text:
        cost_gp = MATERIAL_COSTS_GP[edition].get(content["index"])
        material = SpellMaterial(
            text=text,
            cost_gp=material_cost(text) if cost_gp is None else cost_gp,
            consumed=re.search(r"\bconsume[ds]\b", text) is not None,
        )
    return SpellComponents(
        verbal="V" in letters, somatic="S" in letters, material=material
    )


# ---------------------------------------------------------------------------
# Duration
# ---------------------------------------------------------------------------

_TIMED_DURATION_RE = re.compile(
    r"(up to )?(\d+) (round|minute|hour|day)s?", re.IGNORECASE
)
_TIMED_DURATION_UNITS: dict[str, DurationUnit] = {
    "round": "round",
    "minute": "minute",
    "hour": "hour",
    "day": "day",
}
_DURATIONS: dict[str, DurationUnit] = {
    "instantaneous": "instantaneous",
    "until dispelled": "untilDispelled",
    "until dispelled or triggered": "untilDispelledOrTriggered",
    "special": "special",
}


def duration(text: str) -> SpellDuration:
    """Read a duration, such as "Up to 1 minute" or "Instantaneous".

    Args:
        text: The SRD's duration, which leaves concentration out.

    Returns:
        The duration as values.

    Raises:
        ValueError: If the text is in no known form.
    """
    if unit := _DURATIONS.get(text.lower()):
        return SpellDuration(
            amount=None,
            unit=unit,
            up_to=False,
            text=text if unit == "special" else None,
        )
    match = _TIMED_DURATION_RE.fullmatch(text)
    if match is None:
        msg = f"cannot read the duration {text!r}"
        raise ValueError(msg)
    up_to, amount, timed_unit = match.groups()
    return SpellDuration(
        amount=int(amount),
        unit=_TIMED_DURATION_UNITS[timed_unit.lower()],
        up_to=up_to is not None,
        text=None,
    )


# ---------------------------------------------------------------------------
# The whole block
# ---------------------------------------------------------------------------


def spell_stats(content: dict[str, Any], edition: Edition) -> SpellStats:
    """Build a spell's ``stats``.

    Args:
        content: The converted spell content.
        edition: The SRD edition it belongs to.

    Returns:
        The spell's rules as values.

    Raises:
        ValueError: If any of its text cannot be read. The message names the
            spell.
    """
    try:
        return SpellStats(
            casting_time=casting_time(content["casting_time"]),
            range=spell_range(content["range"]),
            components=components(content, edition),
            duration=duration(content["duration"]),
            **mechanics(content, edition),
        )
    except ValueError as error:
        msg = f"{edition} {content['index']}: {error}"
        raise ValueError(msg) from error
