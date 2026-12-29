"""Add the spell columns lists will filter on, and a content version (#178).

Revision ID: 013
Revises: 012
Create Date: 2026-12-26

``concentration``, ``ritual``, and ``classes`` repeat values in a spell's
content, as ``level`` and ``school`` already do, so a list can filter on them
(ADR 0019). ``content_version`` records which version of the content shape a
row holds, so a later change can find the rows that still have an old one.

The backfill reads the content every spell already has. Only SRD spells exist
at this point, and the SRD load that follows each deploy writes the same
values.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "013"
down_revision: str | None = "012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = ("concentration", "ritual", "classes", "content_version")


def upgrade() -> None:
    op.add_column("spells", sa.Column("concentration", sa.Boolean()))
    op.add_column("spells", sa.Column("ritual", sa.Boolean()))
    op.add_column("spells", sa.Column("classes", sa.ARRAY(sa.String(50))))
    op.add_column("spells", sa.Column("content_version", sa.SmallInteger()))
    op.execute(
        """
        UPDATE spells SET
            concentration =
                COALESCE((content->>'concentration')::boolean, false),
            ritual = COALESCE((content->>'ritual')::boolean, false),
            classes = ARRAY(
                SELECT entry.class->>'index'
                FROM jsonb_array_elements(
                    COALESCE(content->'classes', '[]'::jsonb)
                ) WITH ORDINALITY AS entry(class, position)
                ORDER BY entry.position
            ),
            content_version = 1
        """
    )
    for column in _COLUMNS:
        op.alter_column("spells", column, nullable=False)


def downgrade() -> None:
    for column in reversed(_COLUMNS):
        op.drop_column("spells", column)
