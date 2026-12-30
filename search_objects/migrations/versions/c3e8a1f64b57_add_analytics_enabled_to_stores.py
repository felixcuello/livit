"""add analytics_enabled to stores

Revision ID: c3e8a1f64b57
Revises: b7d2f0c5e841
Create Date: 2026-12-30 05:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c3e8a1f64b57'
down_revision = 'b7d2f0c5e841'
branch_labels = None
depends_on = None


def upgrade():
    # Existing stores start without the service.
    op.add_column('stores', sa.Column('analytics_enabled', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.alter_column('stores', 'analytics_enabled', existing_type=sa.Boolean(), existing_nullable=False, server_default=None)


def downgrade():
    op.drop_column('stores', 'analytics_enabled')
