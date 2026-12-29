"""Describe validation problems without the values that caused them.

Pydantic attaches the failing value to every problem it reports. Repeating it
in an error message sends back whatever was submitted, a rejected password
included, and puts what someone wrote in a book in an error report. So every
message built from validation problems goes through here.
"""

from collections.abc import Mapping, Sequence
from typing import Any, Literal

# enough to see what is wrong; a body can break a rule thousands of times
MAX_PROBLEMS = 20


def describe_problems(
    problems: Sequence[Mapping[str, Any]], *, by: Literal["msg", "type"]
) -> str:
    """Say where each validation problem is, and what is wrong there.

    Args:
        problems: The problems, as Pydantic's ``errors()`` lists them.
        by: What to say about each one. ``"msg"`` is Pydantic's sentence,
            for the client that sent the value: a schema's own validator may
            quote that value in it. ``"type"`` is the error's code, which
            never holds one.

    Returns:
        One entry per problem, up to ``MAX_PROBLEMS`` of them, such as
        ``query.offset: Input should be greater than or equal to 0``.
    """
    entries = []
    for problem in problems[:MAX_PROBLEMS]:
        where = ".".join(str(part) for part in problem["loc"])
        # a rule about the whole value has no location
        entries.append(f"{where}: {problem[by]}" if where else problem[by])
    if len(problems) > MAX_PROBLEMS:
        entries.append(f"and {len(problems) - MAX_PROBLEMS} more")
    return "; ".join(entries)
