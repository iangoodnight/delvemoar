"""Endpoint tests for account self-service: export and deletion (#280).

httpx persists the session and CSRF cookies set at signup, so later
requests on the same client are authenticated automatically. The test DB
is built from ORM metadata, so the SRD system book is seeded explicitly
rather than backfilled by a migration.
"""

import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, NoReturn

import pytest
from fastapi import status
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import Message, Receive, Scope, Send

from app.config import settings
from app.main import app
from app.models import (
    Book,
    BookMonster,
    CampaignInvite,
    EmailToken,
    Monster,
    Session,
    User,
)
from app.models.base import Base
from app.routers.account import _EXPORT_BATCH, _export_json
from app.schemas.account import AccountExport, AccountExportReceivedInvite
from app.schemas.auth import Author

ACCOUNT = "/v1/account"
CAMPAIGNS = "/v1/campaigns"
PASSWORD = "supersecret"
NEW_PASSWORD = "newsupersecret"


def _csrf_header(client: AsyncClient) -> dict[str, str]:
    """Echo the CSRF cookie back in the double-submit header."""
    return {"X-CSRF-Token": client.cookies[settings.csrf_cookie_name]}


async def _signup(client: AsyncClient, username: str) -> dict[str, Any]:
    """Register and authenticate a user; return the account payload."""
    resp = await client.post(
        "/v1/auth/signup",
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": PASSWORD,
        },
    )
    assert resp.status_code == status.HTTP_201_CREATED
    account: dict[str, Any] = resp.json()
    return account


async def _seed_monster(db_session: AsyncSession, slug: str) -> Monster:
    """Insert a minimal monster row and return it."""
    monster = Monster(
        slug=slug,
        source_namespace="srd-5.1",
        name=slug.replace("-", " ").title(),
        monster_type="beast",
        challenge_rating=None,
        content={},
        content_source={},
    )
    db_session.add(monster)
    await db_session.flush()
    return monster


async def _seed_system_book(db_session: AsyncSession) -> Book:
    """Insert a public, read-only system book (stands in for the SRD book)."""
    book = Book(
        owner_id=None,
        name="SRD 5.1",
        slug="srd-5.1",
        description=None,
        is_public=True,
        is_system=True,
    )
    db_session.add(book)
    await db_session.flush()
    return book


async def _count(
    db_session: AsyncSession, model: type[Base], **where: object
) -> int:
    """Count rows of ``model`` matching the given column equality filters."""
    stmt = select(func.count()).select_from(model)
    for column, value in where.items():
        stmt = stmt.where(getattr(model, column) == value)
    return await db_session.scalar(stmt) or 0


async def test_delete_account_cascades_and_signs_out(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    """Deleting an account removes the user and every dependent record."""
    account = await _signup(db_client, "deleter")
    user_id = uuid.UUID(account["id"])

    # Give the user a book with a piece of content in it.
    monster = await _seed_monster(db_session, "goblin")
    create = await db_client.post(
        "/v1/books",
        json={"name": "My Collection"},
        headers=_csrf_header(db_client),
    )
    assert create.status_code == status.HTTP_201_CREATED
    book_id = create.json()["id"]
    add = await db_client.put(
        f"/v1/books/{book_id}/monsters/{monster.id}",
        headers=_csrf_header(db_client),
    )
    assert add.status_code == status.HTTP_204_NO_CONTENT

    # A system book with no owner must survive the deletion.
    system_book = await _seed_system_book(db_session)

    resp = await db_client.request(
        "DELETE",
        ACCOUNT,
        json={"password": PASSWORD},
        headers=_csrf_header(db_client),
    )
    assert resp.status_code == status.HTTP_204_NO_CONTENT

    # User and everything owned by (or referencing) it are gone.
    assert await db_session.get(User, user_id) is None
    assert await _count(db_session, Session, user_id=user_id) == 0
    assert await _count(db_session, EmailToken, user_id=user_id) == 0
    assert await _count(db_session, Book, owner_id=user_id) == 0
    assert await _count(db_session, BookMonster, book_id=book_id) == 0

    # The SRD content row and the system book are untouched.
    assert await db_session.get(Monster, monster.id) is not None
    assert await db_session.get(Book, system_book.id) is not None

    # The browser is signed out: the session cookie no longer authenticates.
    me = await db_client.get("/v1/auth/me")
    assert me.status_code == status.HTTP_401_UNAUTHORIZED


async def test_delete_account_wrong_password_is_forbidden(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    """A wrong re-auth password returns 403 and leaves the account intact."""
    account = await _signup(db_client, "keeper")
    user_id = uuid.UUID(account["id"])

    resp = await db_client.request(
        "DELETE",
        ACCOUNT,
        json={"password": "wrong-password"},
        headers=_csrf_header(db_client),
    )
    assert resp.status_code == status.HTTP_403_FORBIDDEN
    assert resp.json()["errorCode"] == "INVALID_PASSWORD"
    assert await db_session.get(User, user_id) is not None


async def test_delete_account_requires_csrf(db_client: AsyncClient) -> None:
    """Deletion without the CSRF header is rejected before the password."""
    await _signup(db_client, "nocsrf")
    resp = await db_client.request(
        "DELETE", ACCOUNT, json={"password": PASSWORD}
    )
    assert resp.status_code == status.HTTP_403_FORBIDDEN
    assert resp.json()["errorCode"] == "CSRF_FAILED"


async def test_delete_account_requires_authentication(
    db_client: AsyncClient,
) -> None:
    """With CSRF satisfied but no session, deletion is unauthenticated (401)."""
    db_client.cookies.set(settings.csrf_cookie_name, "anon-token")
    resp = await db_client.request(
        "DELETE",
        ACCOUNT,
        json={"password": PASSWORD},
        headers={"X-CSRF-Token": "anon-token"},
    )
    assert resp.status_code == status.HTTP_401_UNAUTHORIZED


async def test_export_returns_account_and_owned_books(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    """The export carries the owner's account view and their books' ids."""
    await _signup(db_client, "exporter")
    monster = await _seed_monster(db_session, "kobold")
    create = await db_client.post(
        "/v1/books",
        json={"name": "Session Prep", "description": "Next week"},
        headers=_csrf_header(db_client),
    )
    book_id = create.json()["id"]
    await db_client.put(
        f"/v1/books/{book_id}/monsters/{monster.id}",
        headers=_csrf_header(db_client),
    )

    resp = await db_client.get(f"{ACCOUNT}/export")
    assert resp.status_code == status.HTTP_200_OK
    body = resp.json()

    assert body["account"]["username"] == "exporter"
    assert body["account"]["email"] == "exporter@example.com"
    assert "exportedAt" in body

    books = {book["id"]: book for book in body["books"]}
    assert book_id in books
    exported = books[book_id]
    assert exported["name"] == "Session Prep"
    assert exported["monsterIds"] == [str(monster.id)]
    assert exported["spellIds"] == []
    assert exported["itemIds"] == []

    assert body["campaigns"] == []
    assert body["campaignMemberships"] == []
    assert body["campaignInvites"] == []


async def _seed_books(
    db_session: AsyncSession, owner: str, count: int
) -> list[Book]:
    """Give a user books a day apart, stored newest first; return in order."""
    first = datetime(2026, 1, 1, tzinfo=UTC)
    books = [
        Book(
            owner_id=uuid.UUID(owner),
            name=f"Book {day}",
            created_at=first + timedelta(days=day),
        )
        for day in range(count)
    ]
    db_session.add_all(reversed(books))
    await db_session.flush()
    return books


async def test_export_reads_long_lists_in_batches(
    db_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Lists longer than a batch arrive whole, in order, as one export."""
    monkeypatch.setattr("app.routers.account._EXPORT_BATCH", 2)
    account = await _signup(db_client, "hoarder")
    books = await _seed_books(db_session, account["id"], 5)
    monster = await _seed_monster(db_session, "owlbear")
    db_session.add(BookMonster(book_id=books[-1].id, monster_id=monster.id))
    await db_session.flush()
    campaigns = {
        await _create_campaign(db_client, name) for name in ("A", "B", "C")
    }

    resp = await db_client.get(f"{ACCOUNT}/export")
    assert resp.status_code == status.HTTP_200_OK
    body = resp.json()
    assert [book["id"] for book in body["books"]] == [
        str(book.id) for book in books
    ]
    assert [book["monsterIds"] for book in body["books"]] == [
        *([[]] * 4),
        [str(monster.id)],
    ]
    assert {campaign["id"] for campaign in body["campaigns"]} == campaigns
    # the route joins the JSON from pieces, so hold it to the schema
    export = AccountExport.model_validate_json(resp.content)
    assert export.model_dump(mode="json", by_alias=True) == body


async def test_export_queries_do_not_grow_with_the_books(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    """A batch takes the same queries however many books it holds."""
    account = await _signup(db_client, "collector")
    connection = (await db_session.connection()).sync_connection
    statements: list[str] = []

    def _record(*args: object) -> None:
        statements.append(str(args[2]))

    event.listen(connection, "before_cursor_execute", _record)
    try:
        counts = []
        for more in (1, _EXPORT_BATCH - 1):
            await _seed_books(db_session, account["id"], more)
            statements.clear()
            await db_client.get(f"{ACCOUNT}/export")
            counts.append(len(statements))
    finally:
        event.remove(connection, "before_cursor_execute", _record)
    assert counts[0] == counts[1]


async def _watch_export(
    client: AsyncClient, watch: Callable[[Message], None]
) -> None:
    """Export through the whole app, showing ``watch`` each message first."""

    async def _watched(scope: Scope, receive: Receive, send: Send) -> None:
        async def _send(message: Message) -> None:
            watch(message)
            await send(message)

        await app(scope, receive, _send)

    async with AsyncClient(
        transport=ASGITransport(app=_watched),
        base_url="http://test",
        cookies=client.cookies,
    ) as watched:
        await watched.get(f"{ACCOUNT}/export")


async def test_export_holds_no_connection_while_it_sends(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    """A slow download leaves the pool to every other request."""
    account = await _signup(db_client, "slowreader")
    await _seed_books(db_session, account["id"], 1)
    held: list[bool] = []
    await _watch_export(
        db_client, lambda _: held.append(db_session.in_transaction())
    )
    assert held
    assert not any(held)


async def test_export_that_fails_part_way_is_cut_off(
    db_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing tells the client that half an export is a whole one."""
    account = await _signup(db_client, "unlucky")
    await _seed_books(db_session, account["id"], 1)

    async def _fail(*_args: object) -> NoReturn:
        msg = "the database went away"
        raise RuntimeError(msg)

    monkeypatch.setattr("app.routers.account._export_books", _fail)
    sent: list[Message] = []
    with pytest.raises(RuntimeError, match="went away"):
        await _watch_export(db_client, sent.append)
    assert sent[0]["status"] == status.HTTP_200_OK
    # the server cuts the connection unless the last piece says it is the last
    assert sent[-1]["more_body"] is True


async def test_export_skips_a_batch_deleted_before_it_was_read(
    db_client: AsyncClient,
) -> None:
    """An empty batch leaves no stray comma behind."""
    await _signup(db_client, "tidier")
    resp = await db_client.get(f"{ACCOUNT}/export")
    export = AccountExport.model_validate_json(resp.content)
    invite = AccountExportReceivedInvite(
        campaign_name="Curse",
        owner=Author(username="strahd"),
        created_at=export.exported_at,
        expires_at=export.exported_at,
    )

    async def _batches() -> AsyncIterator[list[AccountExportReceivedInvite]]:
        for batch in ([], [invite], [], [invite, invite], []):
            yield batch

    pieces = [
        piece
        async for piece in _export_json(
            export, {"campaign_invites": _batches()}
        )
    ]
    read = AccountExport.model_validate_json("".join(pieces))
    assert read.campaign_invites == [invite] * 3


async def test_head_on_the_export_sends_no_content(
    db_client: AsyncClient,
) -> None:
    """HEAD answers for a streamed route as it does for any other."""
    await _signup(db_client, "header")
    resp = await db_client.head(f"{ACCOUNT}/export")
    assert resp.status_code == status.HTTP_200_OK
    assert resp.headers["content-type"] == "application/json"
    assert resp.content == b""


async def test_export_requires_authentication(db_client: AsyncClient) -> None:
    """An anonymous caller cannot export an account."""
    resp = await db_client.get(f"{ACCOUNT}/export")
    assert resp.status_code == status.HTTP_401_UNAUTHORIZED


def _other_client() -> AsyncClient:
    """A second browser: its own cookies, the same app and test transaction."""
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _create_campaign(
    client: AsyncClient, name: str, description: str | None = None
) -> str:
    resp = await client.post(
        CAMPAIGNS,
        json={"name": name, "description": description},
        headers=_csrf_header(client),
    )
    assert resp.status_code == status.HTTP_201_CREATED
    campaign_id: str = resp.json()["id"]
    return campaign_id


async def _share_book(
    client: AsyncClient, campaign_id: str, book_name: str
) -> str:
    """Create a book and enable it on the campaign; return the book id."""
    create = await client.post(
        "/v1/books", json={"name": book_name}, headers=_csrf_header(client)
    )
    assert create.status_code == status.HTTP_201_CREATED
    book_id: str = create.json()["id"]
    enable = await client.put(
        f"{CAMPAIGNS}/{campaign_id}/books/{book_id}",
        headers=_csrf_header(client),
    )
    assert enable.status_code == status.HTTP_201_CREATED
    return book_id


async def _invite(client: AsyncClient, campaign_id: str, handle: str) -> str:
    resp = await client.post(
        f"{CAMPAIGNS}/{campaign_id}/invites",
        json={"handle": handle},
        headers=_csrf_header(client),
    )
    assert resp.status_code == status.HTTP_201_CREATED
    invite_id: str = resp.json()["id"]
    return invite_id


async def _join(client: AsyncClient, campaign_id: str, invite_id: str) -> None:
    resp = await client.post(
        f"{CAMPAIGNS}/{campaign_id}/members",
        json={"inviteId": invite_id},
        headers=_csrf_header(client),
    )
    assert resp.status_code == status.HTTP_201_CREATED


async def _lapse(db_session: AsyncSession, invite_id: str) -> None:
    """Move an invite's expiry into the past, as if nobody answered it."""
    invite = await db_session.get(CampaignInvite, uuid.UUID(invite_id))
    assert invite is not None
    invite.expires_at = datetime.now(UTC) - timedelta(days=1)
    await db_session.flush()


def _assert_no_private_details(resp: Response, *others: dict[str, Any]) -> None:
    """Other users may appear by handle, never by their email or id."""
    for other in others:
        assert other["email"] not in resp.text
        assert other["id"] not in resp.text


async def test_export_carries_the_campaigns_the_user_runs(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    """A DM's export has each campaign's books, players, and invites."""
    await _signup(db_client, "dungeonmaster")
    campaign_id = await _create_campaign(
        db_client, "The Sunken Keep", "A drowned fortress"
    )
    book_id = await _share_book(db_client, campaign_id, "Keep Notes")
    async with (
        _other_client() as fighter,
        _other_client() as rogue,
        _other_client() as bard,
    ):
        others = [
            await _signup(fighter, "fighter"),
            await _signup(rogue, "rogue"),
            await _signup(bard, "bard"),
        ]
        await _join(
            fighter,
            campaign_id,
            await _invite(db_client, campaign_id, "fighter"),
        )
        await _invite(db_client, campaign_id, "rogue")
        await _lapse(db_session, await _invite(db_client, campaign_id, "bard"))

    resp = await db_client.get(f"{ACCOUNT}/export")
    assert resp.status_code == status.HTTP_200_OK
    body = resp.json()

    [campaign] = body["campaigns"]
    assert campaign["id"] == campaign_id
    assert campaign["name"] == "The Sunken Keep"
    assert campaign["slug"] is None
    assert campaign["description"] == "A drowned fortress"
    assert {"createdAt", "updatedAt"} <= campaign.keys()
    assert campaign["bookIds"] == [book_id]

    [member] = campaign["members"]
    assert member.keys() == {"user", "joinedAt"}
    assert member["user"] == {"username": "fighter"}

    # an unanswered invite stays stored after it lapses, so it is exported
    lapsed, pending = campaign["invites"]
    assert pending.keys() == {"invitee", "createdAt", "expiresAt"}
    assert pending["invitee"] == {"username": "rogue"}
    assert datetime.fromisoformat(pending["expiresAt"]) > datetime.now(UTC)
    assert lapsed["invitee"] == {"username": "bard"}
    assert datetime.fromisoformat(lapsed["expiresAt"]) < datetime.now(UTC)

    assert body["campaignMemberships"] == []
    assert body["campaignInvites"] == []
    _assert_no_private_details(resp, *others)


async def test_export_carries_the_campaigns_the_user_plays_in(
    db_client: AsyncClient,
) -> None:
    """A player's export names each campaign and its DM, nothing more."""
    await _signup(db_client, "warlock")
    async with _other_client() as keeper, _other_client() as cleric:
        others = [
            await _signup(keeper, "keeper"),
            await _signup(cleric, "cleric"),
        ]
        campaign_id = await _create_campaign(
            keeper, "The Jade Jungle", "Jungle crawl"
        )
        book_id = await _share_book(keeper, campaign_id, "Jungle Notes")
        await _join(
            db_client,
            campaign_id,
            await _invite(keeper, campaign_id, "warlock"),
        )
        await _join(
            cleric, campaign_id, await _invite(keeper, campaign_id, "cleric")
        )

    resp = await db_client.get(f"{ACCOUNT}/export")
    assert resp.status_code == status.HTTP_200_OK
    body = resp.json()

    [membership] = body["campaignMemberships"]
    assert membership.keys() == {"id", "name", "owner", "joinedAt"}
    assert membership["id"] == campaign_id
    assert membership["name"] == "The Jade Jungle"
    assert membership["owner"] == {"username": "keeper"}

    # the DM's campaign is theirs to export: not its books or other players
    assert body["campaigns"] == []
    assert book_id not in resp.text
    assert "cleric" not in resp.text
    assert body["campaignInvites"] == []
    _assert_no_private_details(resp, *others)


async def test_export_carries_the_invites_waiting_for_the_user(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    """An invitee's export has their invites, lapsed ones included."""
    await _signup(db_client, "ranger")
    async with _other_client() as inviter:
        others = [await _signup(inviter, "inviter")]
        await _invite(
            inviter,
            await _create_campaign(inviter, "Below the Mountain"),
            "ranger",
        )
        await _lapse(
            db_session,
            await _invite(
                inviter,
                await _create_campaign(inviter, "The Frozen March"),
                "ranger",
            ),
        )

    resp = await db_client.get(f"{ACCOUNT}/export")
    assert resp.status_code == status.HTTP_200_OK
    body = resp.json()

    invites = {
        invite["campaignName"]: invite for invite in body["campaignInvites"]
    }
    assert invites.keys() == {"Below the Mountain", "The Frozen March"}
    pending = invites["Below the Mountain"]
    assert pending.keys() == {"campaignName", "owner", "createdAt", "expiresAt"}
    assert pending["owner"] == {"username": "inviter"}
    assert datetime.fromisoformat(pending["expiresAt"]) > datetime.now(UTC)
    lapsed = invites["The Frozen March"]
    assert datetime.fromisoformat(lapsed["expiresAt"]) < datetime.now(UTC)

    assert body["campaigns"] == []
    assert body["campaignMemberships"] == []
    _assert_no_private_details(resp, *others)


# ── change password ──────────────────────────────────────────────────────────


async def test_change_password_updates_credentials(
    db_client: AsyncClient,
) -> None:
    """The new password authenticates afterward and the old one does not."""
    await _signup(db_client, "rotator")

    resp = await db_client.put(
        f"{ACCOUNT}/password",
        json={"currentPassword": PASSWORD, "newPassword": NEW_PASSWORD},
        headers=_csrf_header(db_client),
    )
    assert resp.status_code == status.HTTP_204_NO_CONTENT

    db_client.cookies.clear()
    old = await db_client.post(
        "/v1/auth/login",
        json={"identifier": "rotator", "password": PASSWORD},
    )
    assert old.status_code == status.HTTP_401_UNAUTHORIZED
    new = await db_client.post(
        "/v1/auth/login",
        json={"identifier": "rotator", "password": NEW_PASSWORD},
    )
    assert new.status_code == status.HTTP_200_OK


async def test_change_password_keeps_current_revokes_other_sessions(
    db_client: AsyncClient,
) -> None:
    """This browser stays signed in; every prior session is revoked."""
    await _signup(db_client, "multi")
    session_a = db_client.cookies[settings.session_cookie_name]

    # A second sign-in stands in for another device; the jar now holds B.
    login = await db_client.post(
        "/v1/auth/login",
        json={"identifier": "multi", "password": PASSWORD},
    )
    assert login.status_code == status.HTTP_200_OK
    session_b = db_client.cookies[settings.session_cookie_name]
    assert session_b != session_a

    resp = await db_client.put(
        f"{ACCOUNT}/password",
        json={"currentPassword": PASSWORD, "newPassword": NEW_PASSWORD},
        headers=_csrf_header(db_client),
    )
    assert resp.status_code == status.HTTP_204_NO_CONTENT

    # The current browser was re-issued a fresh session and stays signed in.
    assert (
        await db_client.get("/v1/auth/me")
    ).status_code == status.HTTP_200_OK

    # Both sessions that existed before the change no longer authenticate.
    db_client.cookies.set(settings.session_cookie_name, session_a)
    assert (
        await db_client.get("/v1/auth/me")
    ).status_code == status.HTTP_401_UNAUTHORIZED
    db_client.cookies.set(settings.session_cookie_name, session_b)
    assert (
        await db_client.get("/v1/auth/me")
    ).status_code == status.HTTP_401_UNAUTHORIZED


async def test_change_password_wrong_current_is_forbidden(
    db_client: AsyncClient,
) -> None:
    """A wrong current password is rejected and leaves the password intact."""
    await _signup(db_client, "careful")

    resp = await db_client.put(
        f"{ACCOUNT}/password",
        json={
            "currentPassword": "not-my-password",
            "newPassword": NEW_PASSWORD,
        },
        headers=_csrf_header(db_client),
    )
    assert resp.status_code == status.HTTP_403_FORBIDDEN
    assert resp.json()["errorCode"] == "INVALID_PASSWORD"

    # The original password still works.
    db_client.cookies.clear()
    login = await db_client.post(
        "/v1/auth/login",
        json={"identifier": "careful", "password": PASSWORD},
    )
    assert login.status_code == status.HTTP_200_OK


async def test_change_password_requires_csrf(db_client: AsyncClient) -> None:
    """Without the CSRF header the change is rejected before the password."""
    await _signup(db_client, "nocsrfpw")
    resp = await db_client.put(
        f"{ACCOUNT}/password",
        json={"currentPassword": PASSWORD, "newPassword": NEW_PASSWORD},
    )
    assert resp.status_code == status.HTTP_403_FORBIDDEN
    assert resp.json()["errorCode"] == "CSRF_FAILED"


async def test_change_password_requires_authentication(
    db_client: AsyncClient,
) -> None:
    """With CSRF satisfied but no session, the change is unauthenticated."""
    db_client.cookies.set(settings.csrf_cookie_name, "anon-token")
    resp = await db_client.put(
        f"{ACCOUNT}/password",
        json={"currentPassword": PASSWORD, "newPassword": NEW_PASSWORD},
        headers={"X-CSRF-Token": "anon-token"},
    )
    assert resp.status_code == status.HTTP_401_UNAUTHORIZED


async def test_change_password_rejects_short_password(
    db_client: AsyncClient,
) -> None:
    """A too-short new password fails validation (422)."""
    await _signup(db_client, "shortpw")
    resp = await db_client.put(
        f"{ACCOUNT}/password",
        json={"currentPassword": PASSWORD, "newPassword": "short"},
        headers=_csrf_header(db_client),
    )
    assert resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


PREFERENCES = f"{ACCOUNT}/preferences"
MERGE_PATCH = {"Content-Type": "application/merge-patch+json"}


async def _patch_preferences(
    client: AsyncClient, body: dict[str, Any], **headers: str
) -> Response:
    return await client.patch(
        PREFERENCES,
        json=body,
        headers={**_csrf_header(client), **MERGE_PATCH, **headers},
    )


async def test_new_accounts_have_no_preferred_edition(
    db_client: AsyncClient,
) -> None:
    """Nothing is chosen at signup; null means clients use the 2014 default."""
    account = await _signup(db_client, "freshprefs")
    assert account["preferences"] == {"preferredEdition": None}
    resp = await db_client.get(PREFERENCES)
    assert resp.status_code == status.HTTP_200_OK
    assert resp.json() == {"preferredEdition": None}
    assert resp.headers["accept-patch"] == "application/merge-patch+json"


async def test_preferences_merge_patch_sets_and_clears(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    """A merge patch sets a member, null clears it, and {} changes nothing."""
    await _signup(db_client, "prefsetter")

    resp = await _patch_preferences(db_client, {"preferredEdition": "2024"})
    assert resp.status_code == status.HTTP_200_OK
    assert resp.json() == {"preferredEdition": "2024"}
    assert resp.headers["content-location"] == "/v1/account/preferences"
    stored = await db_session.scalar(
        select(User.preferred_edition).where(User.username == "prefsetter")
    )
    assert stored == "2024"
    me = await db_client.get("/v1/auth/me")
    assert me.json()["preferences"] == {"preferredEdition": "2024"}
    export = await db_client.get(f"{ACCOUNT}/export")
    assert export.json()["account"]["preferences"] == {
        "preferredEdition": "2024"
    }

    untouched = await _patch_preferences(db_client, {})
    assert untouched.status_code == status.HTTP_200_OK
    assert untouched.json() == {"preferredEdition": "2024"}

    cleared = await _patch_preferences(db_client, {"preferredEdition": None})
    assert cleared.status_code == status.HTTP_200_OK
    assert cleared.json() == {"preferredEdition": None}


async def test_preferences_update_is_committed(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    """The change outlives the request's transaction.

    The test session joins the outer transaction through savepoints, so a
    rollback here discards anything the endpoint did not commit.
    """
    await _signup(db_client, "prefcommit")
    resp = await _patch_preferences(db_client, {"preferredEdition": "2024"})
    assert resp.status_code == status.HTTP_200_OK
    await db_session.rollback()
    stored = await db_session.scalar(
        select(User.preferred_edition).where(User.username == "prefcommit")
    )
    assert stored == "2024"


async def test_preferences_patch_requires_a_merge_patch(
    db_client: AsyncClient,
) -> None:
    """Plain JSON is not a patch format: 415 with the one we accept."""
    await _signup(db_client, "prefjson")
    resp = await db_client.patch(
        PREFERENCES,
        json={"preferredEdition": "2024"},
        headers=_csrf_header(db_client),
    )
    assert resp.status_code == status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
    assert resp.headers["accept-patch"] == "application/merge-patch+json"
    assert resp.json()["errorCode"] == "UNSUPPORTED_MEDIA_TYPE"


async def test_preferences_reject_unknown_members(
    db_client: AsyncClient,
) -> None:
    """A typo is a 422, not a silent no-op."""
    await _signup(db_client, "preftypo")
    resp = await _patch_preferences(db_client, {"preferedEdition": "2024"})
    assert resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


async def test_preferences_reject_an_unknown_edition(
    db_client: AsyncClient,
) -> None:
    await _signup(db_client, "prefbogus")
    resp = await _patch_preferences(db_client, {"preferredEdition": "2030"})
    assert resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


async def test_preferences_cannot_be_replaced_with_put(
    db_client: AsyncClient,
) -> None:
    """The resource is read with GET and changed with PATCH only."""
    await _signup(db_client, "prefput")
    resp = await db_client.put(
        PREFERENCES,
        json={"preferredEdition": "2024"},
        headers=_csrf_header(db_client),
    )
    assert resp.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
    assert resp.headers["Allow"] == "GET, HEAD, OPTIONS, PATCH"


async def test_preferences_require_csrf(db_client: AsyncClient) -> None:
    await _signup(db_client, "prefcsrf")
    resp = await db_client.patch(
        PREFERENCES, json={"preferredEdition": "2024"}, headers=MERGE_PATCH
    )
    assert resp.status_code == status.HTTP_403_FORBIDDEN


async def test_preferences_require_authentication(
    db_client: AsyncClient,
) -> None:
    """With CSRF satisfied but no session, both methods are unauthenticated."""
    assert (
        await db_client.get(PREFERENCES)
    ).status_code == status.HTTP_401_UNAUTHORIZED
    db_client.cookies.set(settings.csrf_cookie_name, "anon-token")
    resp = await db_client.patch(
        PREFERENCES,
        json={"preferredEdition": "2024"},
        headers={"X-CSRF-Token": "anon-token", **MERGE_PATCH},
    )
    assert resp.status_code == status.HTTP_401_UNAUTHORIZED


def test_the_public_author_projection_never_carries_preferences() -> None:
    # other users only ever see the Author projection

    assert set(Author.model_fields) == {"username"}
