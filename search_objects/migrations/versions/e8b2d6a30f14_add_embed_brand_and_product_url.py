"""add the brand of the embedded try-on and the url of the products

Revision ID: e8b2d6a30f14
Revises: d5f1b9c27a80
Create Date: 2026-12-31 16:30:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e8b2d6a30f14'
down_revision = 'd5f1b9c27a80'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('products', sa.Column('url', sa.String(length=2048), nullable=True))
    op.add_column('stores', sa.Column('brand_color', sa.String(length=7), nullable=True))
    op.add_column('stores', sa.Column('brand_logo', sa.String(length=255), nullable=True))


def downgrade():
    op.drop_column('stores', 'brand_logo')
    op.drop_column('stores', 'brand_color')
    op.drop_column('products', 'url')
