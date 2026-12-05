"""audit chain: forbid two entries extending the same link (prevents forks under concurrent writers)

Revision ID: 0002_audit_chain_link
Revises: 9fa22e38b16c
Create Date: 2026-12-06

Fails if an existing chain is already forked; that database's audit history must be investigated first
(GET /api/v1/audit/verify reports chain_valid=false for it).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_audit_chain_link"
down_revision: str | Sequence[str] | None = "9fa22e38b16c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "uq_audit_chain_link", "audit_logs", [sa.text("coalesce(tenant_id, '')"), "prev_hash"], unique=True
    )


def downgrade() -> None:
    op.drop_index("uq_audit_chain_link", table_name="audit_logs")
