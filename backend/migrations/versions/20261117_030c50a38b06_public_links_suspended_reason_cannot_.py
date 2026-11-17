"""public links suspended reason cannot publish

The reason is decided when a link is read and not stored today; the constraint
lists it so that the column accepts every value of the enum.

Revision ID: 030c50a38b06
Revises: ebfdd8793ed8
Create Date: 2026-11-17 03:44:25.825951

"""

from collections.abc import Sequence

from alembic import op

revision: str = "030c50a38b06"
down_revision: str | Sequence[str] | None = "ebfdd8793ed8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BEFORE = ("level_raised", "trashed", "moved", "setting_off")
_AFTER = (*_BEFORE, "cannot_publish")


def _replace(values: tuple[str, ...]) -> None:
    op.drop_constraint(op.f("ck_public_links_suspended_reason"), "public_links", type_="check")
    listed = ", ".join(f"'{value}'" for value in values)
    op.create_check_constraint(
        op.f("ck_public_links_suspended_reason"),
        "public_links",
        f"suspended_reason IN ({listed})",
    )


def upgrade() -> None:
    _replace(_AFTER)


def downgrade() -> None:
    _replace(_BEFORE)
