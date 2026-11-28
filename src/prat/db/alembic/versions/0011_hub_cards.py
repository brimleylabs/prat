"""hub_cards: the mapping between a PRAT Hub's cards and local cards

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DATETIME = sa.DateTime(timezone=True).with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")


def upgrade() -> None:
    op.create_table(
        "hub_cards",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("card_id", sa.Integer(), nullable=False),
        sa.Column("hub_card_id", sa.String(length=100), nullable=False),
        sa.Column("workspace", sa.String(length=200), nullable=False),
        sa.Column("hub_project", sa.String(length=200), nullable=False),
        sa.Column("number", sa.Integer(), nullable=True),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("claimed", sa.Boolean(), nullable=False),
        sa.Column("reported", sa.String(length=32), nullable=True),
        sa.Column("packet_commit", sa.String(length=64), nullable=True),
        sa.Column("created_at", DATETIME, nullable=False),
        sa.ForeignKeyConstraint(
            ["card_id"], ["cards.id"], name=op.f("fk_hub_cards_card_id_cards"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_hub_cards")),
        sa.UniqueConstraint("hub_card_id", name=op.f("uq_hub_cards_hub_card_id")),
    )
    with op.batch_alter_table("hub_cards", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_hub_cards_card_id"), ["card_id"], unique=True)


def downgrade() -> None:
    op.drop_table("hub_cards")
