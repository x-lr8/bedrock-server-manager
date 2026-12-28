"""Keep digest-only markers for deleted player identities.

Revision ID: h31bcb9a71f0
Revises: g83c712e49a0
"""

import sqlalchemy as sa
from alembic import op

revision = "h31bcb9a71f0"
down_revision = "g83c712e49a0"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "forgotten_players",
        sa.Column("xuid_digest", sa.String(64), primary_key=True),
    )


def downgrade():
    op.drop_table("forgotten_players")
