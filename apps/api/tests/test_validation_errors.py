"""Tests for describing validation problems without their values."""

from typing import Any

import pytest
from fastapi import status
from httpx import AsyncClient
from pydantic import ValidationError

from app.schemas.account import AccountExportBook
from app.validation_errors import MAX_PROBLEMS, describe_problems

WRITTEN = "The lich is the queen's brother"


def test_names_where_each_problem_is_and_what_is_wrong() -> None:
    problems: list[dict[str, Any]] = [
        {
            "type": "less_than_equal",
            "loc": ("query", "limit"),
            "msg": "Input should be less than or equal to 100",
            "input": "1000",
        },
        {
            "type": "string_type",
            "loc": ("body", "books", 2, "description"),
            "msg": "Input should be a valid string",
            "input": [WRITTEN],
        },
    ]
    assert describe_problems(problems, by="msg") == (
        "query.limit: Input should be less than or equal to 100; "
        "body.books.2.description: Input should be a valid string"
    )
    assert describe_problems(problems, by="type") == (
        "query.limit: less_than_equal; body.books.2.description: string_type"
    )


def test_a_problem_with_the_whole_value_has_no_location() -> None:
    problem = {"type": "value_error", "loc": (), "msg": "Value error, no"}
    assert describe_problems([problem], by="type") == "value_error"


def test_lists_only_the_first_problems() -> None:
    problem = {"type": "missing", "loc": ("body", "name"), "msg": "Required"}
    text = describe_problems([problem] * (MAX_PROBLEMS + 5), by="type")
    assert text.count("missing") == MAX_PROBLEMS
    assert text.endswith("; and 5 more")


def test_a_schema_error_does_not_quote_the_value() -> None:
    # the message is what reaches the logs, which nothing filters
    with pytest.raises(ValidationError) as exc_info:
        AccountExportBook.model_validate({"description": [WRITTEN]})
    message = str(exc_info.value)
    assert "description" in message
    assert WRITTEN not in message


async def test_a_rejected_password_is_not_sent_back(
    db_client: AsyncClient,
) -> None:
    rejected = "hunter2"
    resp = await db_client.post(
        "/v1/auth/signup",
        json={
            "username": "careless",
            "email": "careless@example.com",
            "password": rejected,
        },
    )
    assert resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert resp.json()["developerMessage"] == (
        "body.password: String should have at least 8 characters"
    )
    assert rejected not in resp.text
