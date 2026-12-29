"""Tests for reading a spell's ``stats`` from the SRD's text."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from app.editions import ALL_EDITIONS
from scripts.srd_snapshot import read_snapshot, snapshot_dir
from scripts.srd_spell_stats import (
    MATERIAL_COSTS_GP,
    casting_time,
    components,
    duration,
    material_cost,
    spell_range,
    spell_stats,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic import BaseModel

    from app.editions import Edition


def _values(model: BaseModel) -> tuple[Any, ...]:
    return tuple(model.model_dump().values())


# ── Casting time, range, and duration ────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # 2014 counts the action, 2024 does not
        ("1 action", (1, "action", None, None)),
        ("Action", (1, "action", None, None)),
        ("1 bonus action", (1, "bonusAction", None, None)),
        ("10 minutes", (10, "minute", None, None)),
        ("1 hour", (1, "hour", None, None)),
        # the 2014 data has no triggers
        ("1 reaction", (1, "reaction", None, None)),
        (
            "Reaction, which you take when you fall",
            (1, "reaction", "when you fall", None),
        ),
        (
            "Bonus Action, which you take immediately after hitting a target",
            (1, "bonusAction", "immediately after hitting a target", None),
        ),
        (
            "Action (Overgrowth) or 8 hours (Enrichment)",
            (
                None,
                "special",
                None,
                "Action (Overgrowth) or 8 hours (Enrichment)",
            ),
        ),
    ],
)
def test_reads_a_casting_time(text: str, expected: tuple[Any, ...]) -> None:
    assert _values(casting_time(text)) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("150 feet", (150, "feet", None)),
        ("1 mile", (1, "miles", None)),
        ("1,000 miles", (1000, "miles", None)),
        ("Self", (None, "self", None)),
        ("Touch", (None, "touch", None)),
        ("Sight", (None, "sight", None)),
        ("Unlimited", (None, "unlimited", None)),
        ("Special", (None, "special", "Special")),
    ],
)
def test_reads_a_range(text: str, expected: tuple[Any, ...]) -> None:
    assert _values(spell_range(text)) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Instantaneous", (None, "instantaneous", False, None)),
        ("1 round", (1, "round", False, None)),
        ("8 hours", (8, "hour", False, None)),
        # 2014 capitalizes it, 2024 does not
        ("Up to 1 minute", (1, "minute", True, None)),
        ("up to 10 days", (10, "day", True, None)),
        ("Until dispelled", (None, "untilDispelled", False, None)),
        (
            "Until dispelled or triggered",
            (None, "untilDispelledOrTriggered", False, None),
        ),
        ("Special", (None, "special", False, "Special")),
    ],
)
def test_reads_a_duration(text: str, expected: tuple[Any, ...]) -> None:
    assert _values(duration(text)) == expected


@pytest.mark.parametrize(
    ("read", "text"),
    [
        (casting_time, "1 action or 1 hour"),
        (spell_range, "Self (30-foot cone)"),
        (duration, "Concentration, up to 1 minute"),
        (material_cost, "a ring worth 50 gp and a gem worth 100 gp"),
        (material_cost, "two rings worth at least 50gp each"),
        (material_cost, "a pair of rings worth 50+ GP each"),
        (material_cost, "a carving, a cup, and a spoon, each worth 5 gp"),
        (material_cost, "2 Copper Pieces"),
    ],
)
def test_refuses_text_it_cannot_read(
    read: Callable[[str], object], text: str
) -> None:
    with pytest.raises(ValueError, match="cannot read"):
        read(text)


# ── Components ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "cost_gp"),
    [
        ("a sprinkling of holy water", None),
        ("Ruby dust worth 1,500 gp.", 1500),
        ("a diamond worth 300+ GP, which the spell consumes", 300),
        ("a mirror worth at least 5 sp", 0.5),
        ("a weapon worth 1+ CP", 0.01),
        # not a price, though it looks like one
        ("a piece of golden wire bent into a cup shape", None),
    ],
)
def test_reads_what_a_material_costs(text: str, cost_gp: float | None) -> None:
    assert material_cost(text) == cost_gp


def _components(
    letters: str, material: str | None = None, index: str = "bless"
) -> dict[str, Any]:
    return {"index": index, "components": list(letters), "material": material}


def test_reads_components_without_a_material() -> None:
    assert components(_components("V"), "2014").model_dump() == {
        "verbal": True,
        "somatic": False,
        "material": None,
    }


@pytest.mark.parametrize(
    ("text", "consumed"),
    [
        ("Incense worth at least 250 gp, which the spell consumes.", True),
        ("Powdered ruby worth 1,500 gp, consumed by the spell.", True),
        ("A tiny bell and a piece of fine silver wire.", False),
    ],
)
def test_reads_whether_a_material_is_consumed(
    text: str, *, consumed: bool
) -> None:
    material = components(_components("SM", text), "2014").material
    assert material is not None
    assert (material.text, material.consumed) == (text, consumed)


@pytest.mark.parametrize("edition", ALL_EDITIONS)
def test_costs_read_by_hand_win_and_are_still_needed(edition: Edition) -> None:
    # once a refresh gives one plain price, its entry here should go
    spells = {
        record["index"]: record
        for record in read_snapshot("spells", snapshot_dir(edition))
    }
    for index, cost_gp in MATERIAL_COSTS_GP[edition].items():
        material = components(spells[index], edition).material
        assert material is not None
        assert material.cost_gp == cost_gp
        with pytest.raises(ValueError, match="cannot read one price"):
            material_cost(material.text)


@pytest.mark.parametrize(
    ("letters", "material"), [("VSM", None), ("VS", "a feather"), ("VX", None)]
)
def test_refuses_components_that_do_not_add_up(
    letters: str, material: str | None
) -> None:
    with pytest.raises(ValueError, match="cannot read the components"):
        components(_components(letters, material), "2014")


def test_an_error_names_the_spell() -> None:
    content = {**_components("V"), "casting_time": "a while", "range": "Self"}
    with pytest.raises(ValueError, match="2024 bless: cannot read the casting"):
        spell_stats(content, "2024")
