"""Account self-service endpoints: export, deletion, credentials, preferences.

The signed-in user is the only actor here: every endpoint operates on their
own account, resolved through the ``get_current_user`` identity seam.
Deletion and credential changes additionally re-authenticate with the
current password, so a stolen session cannot by itself destroy or capture
the account. Preferences are low-stakes and need only the session and CSRF;
they are a resource of their own, read with GET and changed with a JSON
Merge Patch.
"""

import uuid
from collections import defaultdict
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Mapping,
    Sequence,
)
from datetime import UTC, datetime
from itertools import batched
from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    Response,
    status,
)
from fastapi.responses import StreamingResponse
from pydantic.alias_generators import to_camel
from sqlalchemy import select
from sqlalchemy.orm import InstrumentedAttribute

from app import mailer
from app.auth.cookies import clear_auth_cookies, set_auth_cookies
from app.auth.dependencies import CurrentUser, require_csrf
from app.auth.email_tokens import invalidate_tokens, issue_token
from app.auth.hashing import hash_password, verify_password
from app.auth.sessions import create_session, revoke_all_for_user
from app.config import settings
from app.db import DbSession
from app.exceptions import AppError
from app.merge_patch import (
    MERGE_PATCH,
    UNSUPPORTED_PATCH_RESPONSE,
    require_merge_patch,
)
from app.models import (
    Book,
    BookItem,
    BookMonster,
    BookSpell,
    Campaign,
    CampaignBook,
    CampaignInvite,
    CampaignMember,
    EmailTokenPurpose,
    User,
)
from app.preconditions import (
    PATCHED_RESPONSE,
    PRECONDITION_FAILED_RESPONSE,
    ConditionalWrite,
)
from app.rate_limit import (
    enforce_account_export_rate_limit,
    enforce_email_change_rate_limit,
)
from app.schemas.account import (
    AccountDeleteRequest,
    AccountExport,
    AccountExportBook,
    AccountExportCampaign,
    AccountExportMembership,
    AccountExportReceivedInvite,
    AccountExportSentInvite,
    ChangeEmailRequest,
    ChangePasswordRequest,
)
from app.schemas.auth import Author, UserResponse
from app.schemas.base import AppSchema
from app.schemas.campaigns import CampaignMemberSummary
from app.schemas.errors import ErrorResponse
from app.schemas.preferences import AccountPreferences, AccountPreferencesPatch

router = APIRouter(prefix="/account", tags=["Account"])

# how many books or campaigns an export reads, and holds, at a time
_EXPORT_BATCH = 20


def _incorrect_password() -> AppError:
    """Build the 403 returned when the deletion re-auth password is wrong.

    A 403 (not 401) because the caller is authenticated; they simply failed
    the extra confirmation this destructive action requires.
    """
    return AppError(
        status=status.HTTP_403_FORBIDDEN,
        developer_message="Re-authentication password is incorrect.",
        user_message="That password is incorrect.",
        error_code="INVALID_PASSWORD",
    )


def _email_taken(email: str) -> AppError:
    """Build the 409 when the requested email belongs to another account.

    Signup already discloses that an email is registered, so change-email
    matches that behavior rather than staying silent.
    """
    return AppError(
        status=status.HTTP_409_CONFLICT,
        developer_message=f"Email '{email}' is already registered.",
        user_message="That email is already registered.",
        error_code="EMAIL_TAKEN",
    )


def _email_unchanged() -> AppError:
    """Build the 409 when the requested email equals the current one."""
    return AppError(
        status=status.HTTP_409_CONFLICT,
        developer_message="Requested email matches the current address.",
        user_message="That is already your email address.",
        error_code="EMAIL_UNCHANGED",
    )


async def _content_ids(
    db: DbSession,
    book_ids: Sequence[uuid.UUID],
    *,
    book_id: InstrumentedAttribute[uuid.UUID],
    content_id: InstrumentedAttribute[uuid.UUID],
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Map each book to the ids of one kind of content in it.

    Args:
        db: Active database session.
        book_ids: The books to look in.
        book_id: The link table's book column.
        content_id: The link table's content column.

    Returns:
        The content ids by book; a book with none has no entry.
    """
    rows = await db.execute(
        select(book_id, content_id).where(book_id.in_(book_ids))
    )
    content_ids: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for book, content in rows:
        content_ids[book].append(content)
    return content_ids


async def _export_books(
    db: DbSession, ids: Sequence[uuid.UUID]
) -> list[AccountExportBook]:
    """Return some of the user's books, each with its content's ids."""
    books = await db.scalars(
        select(Book).where(Book.id.in_(ids)).order_by(Book.created_at, Book.id)
    )
    monster_ids = await _content_ids(
        db,
        ids,
        book_id=BookMonster.book_id,
        content_id=BookMonster.monster_id,
    )
    spell_ids = await _content_ids(
        db, ids, book_id=BookSpell.book_id, content_id=BookSpell.spell_id
    )
    item_ids = await _content_ids(
        db, ids, book_id=BookItem.book_id, content_id=BookItem.item_id
    )
    return [
        AccountExportBook(
            id=book.id,
            name=book.name,
            slug=book.slug,
            description=book.description,
            is_public=book.is_public,
            is_system=book.is_system,
            created_at=book.created_at,
            updated_at=book.updated_at,
            monster_ids=monster_ids.get(book.id, []),
            spell_ids=spell_ids.get(book.id, []),
            item_ids=item_ids.get(book.id, []),
        )
        for book in books
    ]


async def _campaign_book_ids(
    db: DbSession, campaign_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Map each campaign to the ids of the books enabled on it."""
    rows = await db.execute(
        select(CampaignBook.campaign_id, CampaignBook.book_id)
        .where(CampaignBook.campaign_id.in_(campaign_ids))
        .order_by(CampaignBook.created_at, CampaignBook.book_id)
    )
    book_ids: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for campaign_id, book_id in rows:
        book_ids[campaign_id].append(book_id)
    return book_ids


async def _campaign_members(
    db: DbSession, campaign_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[CampaignMemberSummary]]:
    """Map each campaign to its roster: public handles only, by handle."""
    rows = await db.execute(
        select(
            CampaignMember.campaign_id,
            User.username,
            CampaignMember.created_at,
        )
        .join(User, User.id == CampaignMember.user_id)
        .where(CampaignMember.campaign_id.in_(campaign_ids))
        .order_by(User.username)
    )
    members: dict[uuid.UUID, list[CampaignMemberSummary]] = defaultdict(list)
    for campaign_id, handle, joined_at in rows:
        members[campaign_id].append(
            CampaignMemberSummary(
                user=Author(username=handle), joined_at=joined_at
            )
        )
    return members


async def _campaign_invites(
    db: DbSession, campaign_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[AccountExportSentInvite]]:
    """Map each campaign to its stored invites, by the invitee's handle.

    Lapsed invites are included: they stay stored until the invitee is
    invited again or the campaign is deleted (#381 will prune them).
    """
    rows = await db.execute(
        select(
            CampaignInvite.campaign_id,
            User.username,
            CampaignInvite.created_at,
            CampaignInvite.expires_at,
        )
        .join(User, User.id == CampaignInvite.invitee_user_id)
        .where(CampaignInvite.campaign_id.in_(campaign_ids))
        .order_by(User.username)
    )
    invites: dict[uuid.UUID, list[AccountExportSentInvite]] = defaultdict(list)
    for campaign_id, handle, created_at, expires_at in rows:
        invites[campaign_id].append(
            AccountExportSentInvite(
                invitee=Author(username=handle),
                created_at=created_at,
                expires_at=expires_at,
            )
        )
    return invites


async def _export_campaigns(
    db: DbSession, ids: Sequence[uuid.UUID]
) -> list[AccountExportCampaign]:
    """Return some of the user's campaigns: books, members, and invites too.

    Each child table is read once for all of them, not per campaign.
    """
    campaigns = await db.scalars(
        select(Campaign)
        .where(Campaign.id.in_(ids))
        .order_by(Campaign.created_at, Campaign.id)
    )
    book_ids = await _campaign_book_ids(db, ids)
    members = await _campaign_members(db, ids)
    invites = await _campaign_invites(db, ids)
    return [
        AccountExportCampaign(
            id=campaign.id,
            name=campaign.name,
            slug=campaign.slug,
            description=campaign.description,
            created_at=campaign.created_at,
            updated_at=campaign.updated_at,
            book_ids=book_ids.get(campaign.id, []),
            members=members.get(campaign.id, []),
            invites=invites.get(campaign.id, []),
        )
        for campaign in campaigns
    ]


async def _campaign_memberships(
    db: DbSession, user: User
) -> list[AccountExportMembership]:
    """Return the campaigns the user plays in, with each owner's handle."""
    rows = await db.execute(
        select(
            Campaign.id,
            Campaign.name,
            User.username,
            CampaignMember.created_at,
        )
        .select_from(CampaignMember)
        .join(Campaign, Campaign.id == CampaignMember.campaign_id)
        .join(User, User.id == Campaign.owner_id)
        .where(CampaignMember.user_id == user.id)
        .order_by(CampaignMember.created_at, Campaign.id)
    )
    return [
        AccountExportMembership(
            id=campaign_id,
            name=name,
            owner=Author(username=owner_handle),
            joined_at=joined_at,
        )
        for campaign_id, name, owner_handle, joined_at in rows
    ]


async def _received_invites(
    db: DbSession, user: User
) -> list[AccountExportReceivedInvite]:
    """Return the invites stored for the user, lapsed ones included."""
    rows = await db.execute(
        select(
            Campaign.name,
            User.username,
            CampaignInvite.created_at,
            CampaignInvite.expires_at,
        )
        .select_from(CampaignInvite)
        .join(Campaign, Campaign.id == CampaignInvite.campaign_id)
        .join(User, User.id == Campaign.owner_id)
        .where(CampaignInvite.invitee_user_id == user.id)
        .order_by(CampaignInvite.created_at, CampaignInvite.id)
    )
    return [
        AccountExportReceivedInvite(
            campaign_name=campaign_name,
            owner=Author(username=owner_handle),
            created_at=created_at,
            expires_at=expires_at,
        )
        for campaign_name, owner_handle, created_at, expires_at in rows
    ]


async def _owned_ids(
    db: DbSession, model: type[Book | Campaign], user: User
) -> Sequence[uuid.UUID]:
    """Return the ids of what the user owns of one kind, oldest first."""
    ids = await db.scalars(
        select(model.id)
        .where(model.owner_id == user.id)
        .order_by(model.created_at, model.id)
    )
    return ids.all()


async def _release(db: DbSession) -> None:
    """Give the connection back before sending.

    The client sets the pace of a send, so a slow one would keep the
    connection from every other request.
    """
    await db.commit()


async def _in_batches[T: AppSchema](
    db: DbSession,
    ids: Sequence[uuid.UUID],
    read: Callable[[DbSession, Sequence[uuid.UUID]], Awaitable[list[T]]],
) -> AsyncIterator[list[T]]:
    """Yield entries a batch at a time, so they are never all in memory.

    Args:
        db: Active database session.
        ids: The entries to read, in order.
        read: Reads the entries with the ids it is given, in that order.

    Yields:
        Up to ``_EXPORT_BATCH`` entries.
    """
    for batch in batched(ids, _EXPORT_BATCH):
        entries = await read(db, batch)
        await _release(db)
        yield entries


async def _export_json(
    export: AccountExport,
    lists: Mapping[str, AsyncIterator[Sequence[AppSchema]]],
) -> AsyncIterator[str]:
    """Yield an export as JSON, reading its longest lists as it goes.

    Args:
        export: The export, with those lists left empty.
        lists: The batches that make up each of them, by field name.

    Yields:
        Pieces that join into the JSON of one ``AccountExport``.
    """
    head = export.model_dump_json(by_alias=True, exclude=set(lists))
    yield head.removesuffix("}")
    for name, batches in lists.items():
        yield f',"{to_camel(name)}":['
        separator = ""
        async for batch in batches:
            # what a batch names can be deleted before it is read
            if batch:
                yield separator + ",".join(
                    entry.model_dump_json(by_alias=True) for entry in batch
                )
                separator = ","
        yield "]"
    yield "}"


@router.get(
    "/export",
    summary="Export the current account's data",
    response_model=AccountExport,
    dependencies=[Depends(enforce_account_export_rate_limit)],
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Not authenticated",
        },
        status.HTTP_429_TOO_MANY_REQUESTS: {
            "model": ErrorResponse,
            "description": "Too many exports of this account",
        },
    },
)
async def export_account(db: DbSession, user: CurrentUser) -> StreamingResponse:
    """Return a portable copy of the account and the data it holds.

    That is the account record, the books it owns, the campaigns it runs
    (with their shared books, members, and invites), the campaigns it plays
    in, and the invites waiting for it, lapsed ones included. Books list
    their content by id, not inlined, so the export stays a record of what
    the user collected rather than a copy of the catalog. Other users appear
    only by their public handle, never by email or id. The response is sent
    as it is read, so it has no `ETag` or `Content-Length`.
    """
    export = AccountExport(
        exported_at=datetime.now(UTC),
        account=UserResponse.from_user(user),
        books=[],
        campaigns=[],
        campaign_memberships=await _campaign_memberships(db, user),
        campaign_invites=await _received_invites(db, user),
    )
    book_ids = await _owned_ids(db, Book, user)
    campaign_ids = await _owned_ids(db, Campaign, user)
    await _release(db)
    return StreamingResponse(
        _export_json(
            export,
            {
                "books": _in_batches(db, book_ids, _export_books),
                "campaigns": _in_batches(db, campaign_ids, _export_campaigns),
            },
        ),
        media_type="application/json",
    )


@router.delete(
    "",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete the current account",
    dependencies=[Depends(require_csrf)],
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Not authenticated",
        },
        status.HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "CSRF token or re-auth password invalid",
        },
    },
)
async def delete_account(
    payload: AccountDeleteRequest,
    *,
    response: Response,
    db: DbSession,
    user: CurrentUser,
) -> None:
    """Permanently delete the current account after a password re-check.

    On success the user row is removed and the database cascades every
    dependent record: sessions, email tokens, the books and campaigns the
    user owns (with everything in them), and their memberships and invites
    in other campaigns. The public SRD system book has no owner, so it is
    untouched. The session and CSRF cookies are cleared, signing the
    browser out. This is irreversible.
    """
    if not await verify_password(user.password_hash, payload.password):
        raise _incorrect_password()
    await db.delete(user)
    await db.commit()
    clear_auth_cookies(response)


@router.put(
    "/password",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Change the current account's password",
    dependencies=[Depends(require_csrf)],
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Not authenticated",
        },
        status.HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "CSRF token or current password invalid",
        },
    },
)
async def change_password(
    payload: ChangePasswordRequest,
    *,
    response: Response,
    db: DbSession,
    user: CurrentUser,
) -> None:
    """Change the password after re-authenticating with the current one.

    On success every other session is revoked, so a password that leaked
    cannot keep riding an old session on another device, while this browser
    stays signed in on a fresh session. Any outstanding password-reset
    tokens are retired too.
    """
    if not await verify_password(user.password_hash, payload.current_password):
        raise _incorrect_password()
    user.password_hash = await hash_password(payload.new_password)
    await invalidate_tokens(db, user.id, EmailTokenPurpose.PASSWORD_RESET)
    await revoke_all_for_user(db, user.id)
    token = await create_session(db, user.id)
    set_auth_cookies(response, token)


@router.put(
    "/email",
    summary="Request a change to the current account's email",
    dependencies=[
        Depends(require_csrf),
        Depends(enforce_email_change_rate_limit),
    ],
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Not authenticated",
        },
        status.HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "CSRF token or current password invalid",
        },
        status.HTTP_409_CONFLICT: {
            "model": ErrorResponse,
            "description": "Email already registered or unchanged",
        },
        status.HTTP_429_TOO_MANY_REQUESTS: {
            "model": ErrorResponse,
            "description": "Too many change-email requests",
        },
    },
)
async def change_email(
    payload: ChangeEmailRequest,
    *,
    db: DbSession,
    user: CurrentUser,
    background_tasks: BackgroundTasks,
) -> UserResponse:
    """Stage a new email address and email it a confirmation link.

    The live email does not change yet: the address is stored as pending
    and a confirmation link is sent to it. It becomes the account's email
    only once that link is confirmed (POST /auth/email-change/confirm), so
    a mistyped address cannot capture the account. Requires the current
    password.
    """
    if not await verify_password(user.password_hash, payload.current_password):
        raise _incorrect_password()
    new_email = payload.new_email.lower()
    if new_email == user.email:
        raise _email_unchanged()
    taken = await db.scalar(select(User.id).where(User.email == new_email))
    if taken is not None:
        raise _email_taken(new_email)
    user.pending_email = new_email
    await invalidate_tokens(db, user.id, EmailTokenPurpose.EMAIL_CHANGE)
    token = await issue_token(
        db,
        user.id,
        purpose=EmailTokenPurpose.EMAIL_CHANGE,
        ttl_seconds=settings.email_change_ttl_seconds,
    )
    background_tasks.add_task(mailer.send_email_change_email, new_email, token)
    await db.refresh(user)
    return UserResponse.from_user(user)


def _preferences(user: User) -> AccountPreferences:
    return UserResponse.from_user(user).preferences


async def _load_preferences(user: User) -> AccountPreferences:
    return _preferences(user)


@router.get(
    "/preferences",
    summary="Get the current account's preferences",
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Not authenticated",
        },
    },
)
async def get_preferences(
    user: CurrentUser, response: Response
) -> AccountPreferences:
    """Return the account's preferences.

    The response advertises the patch format PATCH accepts in
    ``Accept-Patch``.
    """
    response.headers["Accept-Patch"] = MERGE_PATCH
    return _preferences(user)


@router.patch(
    "/preferences",
    summary="Update the current account's preferences",
    dependencies=[Depends(require_csrf), Depends(require_merge_patch())],
    responses={
        **PATCHED_RESPONSE,
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Not authenticated",
        },
        status.HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "CSRF token invalid",
        },
        **PRECONDITION_FAILED_RESPONSE,
        **UNSUPPORTED_PATCH_RESPONSE,
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ErrorResponse,
            "description": "Validation error",
        },
    },
)
async def update_preferences(
    payload: Annotated[AccountPreferencesPatch, Body(media_type=MERGE_PATCH)],
    *,
    write: Annotated[ConditionalWrite, Depends()],
    db: DbSession,
    user: CurrentUser,
) -> AccountPreferences:
    """Apply a JSON Merge Patch (RFC 7396) and return the updated preferences.

    Send only the preferences to change: members left out stay as they are,
    and null clears one. The preferred edition is the one clients show by
    default; it does not change what the API serves to a request that names
    no edition. Send the preferences' `ETag` in `If-Match` to update only
    the version you loaded; the response carries the new one.
    """
    await write.preconditions.check(db, user, lambda: _load_preferences(user))
    for field in payload.model_fields_set:
        setattr(user, field, getattr(payload, field))
    await db.commit()
    await db.refresh(user)
    preferences = _preferences(user)
    write.send_validators(preferences)
    return preferences
