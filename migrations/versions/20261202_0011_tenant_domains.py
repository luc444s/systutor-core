"""add tenant domain and site suffix

Revision ID: 20261202_0011
Revises: 20260715_0010
"""

import sqlalchemy as sa
from alembic import op

revision = "20261202_0011"
down_revision = "20260715_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tenants", sa.Column("domain", sa.String(255), nullable=True))
    op.add_column("tenants", sa.Column("site_suffix", sa.String(100), nullable=True))
    op.create_index("uq_tenants_domain", "tenants", ["domain"], unique=True)
    op.create_index("uq_tenants_site_suffix", "tenants", ["site_suffix"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_tenants_site_suffix", table_name="tenants")
    op.drop_index("uq_tenants_domain", table_name="tenants")
    op.drop_column("tenants", "site_suffix")
    op.drop_column("tenants", "domain")
