"""add stores, api keys, usage, visits and admin users

What exists before this migration goes to a first store, created here only when there is something.

Revision ID: a1c4e7b92d30
Revises: 70e876e34c65
Create Date: 2026-12-29 22:40:00

"""
import uuid

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a1c4e7b92d30'
down_revision = '70e876e34c65'
branch_labels = None
depends_on = None

NOW = sa.text('CURRENT_TIMESTAMP')
NOW_ON_UPDATE = sa.text('CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP')
TABLES_WITH_STORE = ('products', 'photo_submissions', 'object_replacements')


def upgrade():
    op.create_table('stores',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('slug', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('allowed_origins', sa.JSON(), nullable=False),
    sa.Column('requests_per_minute', sa.Integer(), nullable=False),
    sa.Column('requests_per_month', sa.Integer(), nullable=False),
    sa.Column('replacements_per_month', sa.Integer(), nullable=False),
    sa.Column('uuid', sa.CHAR(length=36), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=NOW, nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=NOW_ON_UPDATE, nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('slug'),
    sa.UniqueConstraint('uuid')
    )
    op.create_table('admin_users',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('email', sa.String(length=255), nullable=False),
    sa.Column('password_hash', sa.String(length=255), nullable=False),
    sa.Column('failed_logins', sa.Integer(), nullable=False),
    sa.Column('locked_until', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=NOW, nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=NOW_ON_UPDATE, nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('email')
    )
    op.create_table('api_keys',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=128), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('key_hash', sa.String(length=64), nullable=False),
    sa.Column('hint', sa.String(length=24), nullable=False),
    sa.Column('last_used_at', sa.DateTime(), nullable=True),
    sa.Column('revoked_at', sa.DateTime(), nullable=True),
    sa.Column('uuid', sa.CHAR(length=36), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=NOW, nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=NOW_ON_UPDATE, nullable=False),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_api_keys_store_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('key_hash'),
    sa.UniqueConstraint('uuid')
    )
    op.create_index('ix_api_keys_store_id', 'api_keys', ['store_id'])
    op.create_table('usage_counters',
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('metric', sa.String(length=16), nullable=False),
    sa.Column('period', sa.String(length=8), nullable=False),
    sa.Column('period_start', sa.DateTime(), nullable=False),
    sa.Column('total', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_usage_counters_store_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('store_id', 'metric', 'period', 'period_start')
    )
    op.create_table('visits',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=NOW, nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('uuid', sa.CHAR(length=36), nullable=False),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_visits_store_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('uuid')
    )
    op.create_index('ix_visits_store_id_created_at', 'visits', ['store_id', 'created_at'])
    op.create_table('product_searches',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=NOW, nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('visit_id', sa.Integer(), nullable=True),
    sa.Column('label', sa.String(length=128), nullable=False),
    sa.Column('results', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_product_searches_store_id', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['visit_id'], ['visits.id'], name='fk_product_searches_visit_id', ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_product_searches_store_id_created_at', 'product_searches', ['store_id', 'created_at'])
    op.create_index('ix_product_searches_visit_id', 'product_searches', ['visit_id'])

    bind = op.get_bind()
    if any(bind.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})")) for table in TABLES_WITH_STORE):
        bind.execute(
            sa.text(
                "INSERT INTO stores (name, slug, status, allowed_origins, requests_per_minute, "
                "requests_per_month, replacements_per_month, uuid) "
                "VALUES ('Primer cliente', 'primer-cliente', 'active', '[]', 120, 10000, 500, :uuid)"
            ),
            {'uuid': str(uuid.uuid4())},
        )
    for table in TABLES_WITH_STORE:
        op.add_column(table, sa.Column('store_id', sa.Integer(), nullable=True))
        bind.execute(sa.text(f"UPDATE {table} SET store_id = (SELECT id FROM stores WHERE slug = 'primer-cliente')"))
        op.alter_column(table, 'store_id', existing_type=sa.Integer(), nullable=False)
    for table in ('photo_submissions', 'object_replacements'):
        op.add_column(table, sa.Column('visit_id', sa.Integer(), nullable=True))
        op.create_index(f'ix_{table}_store_id_created_at', table, ['store_id', 'created_at'])
        op.create_index(f'ix_{table}_visit_id', table, ['visit_id'])
        op.create_foreign_key(f'fk_{table}_store_id', table, 'stores', ['store_id'], ['id'], ondelete='CASCADE')
        op.create_foreign_key(f'fk_{table}_visit_id', table, 'visits', ['visit_id'], ['id'], ondelete='SET NULL')
    op.add_column('object_replacements', sa.Column('image_model', sa.String(length=64), nullable=True))
    op.add_column('object_replacements', sa.Column('text_input_tokens', sa.Integer(), nullable=True))
    op.add_column('object_replacements', sa.Column('image_input_tokens', sa.Integer(), nullable=True))
    op.add_column('object_replacements', sa.Column('output_tokens', sa.Integer(), nullable=True))

    # The provider foreign key was using the old unique index, so it needs its own index first.
    op.create_index('ix_products_provider_id', 'products', ['provider_id'])
    op.drop_constraint('uq_products_provider_external_sku', 'products', type_='unique')
    op.create_unique_constraint('uq_products_store_external_sku', 'products', ['store_id', 'external_sku'])
    op.create_foreign_key('fk_products_store_id', 'products', 'stores', ['store_id'], ['id'], ondelete='RESTRICT')


def downgrade():
    # Goes back to a single store, so products of other stores with the same SKU would collide.
    op.create_unique_constraint('uq_products_provider_external_sku', 'products', ['provider_id', 'external_sku'])
    op.drop_index('ix_products_provider_id', table_name='products')
    op.drop_constraint('fk_products_store_id', 'products', type_='foreignkey')
    op.drop_constraint('uq_products_store_external_sku', 'products', type_='unique')
    op.drop_column('products', 'store_id')
    for column in ('image_model', 'text_input_tokens', 'image_input_tokens', 'output_tokens'):
        op.drop_column('object_replacements', column)
    for table in ('photo_submissions', 'object_replacements'):
        op.drop_constraint(f'fk_{table}_visit_id', table, type_='foreignkey')
        op.drop_constraint(f'fk_{table}_store_id', table, type_='foreignkey')
        op.drop_index(f'ix_{table}_visit_id', table_name=table)
        op.drop_index(f'ix_{table}_store_id_created_at', table_name=table)
        op.drop_column(table, 'visit_id')
        op.drop_column(table, 'store_id')
    op.drop_table('product_searches')
    op.drop_table('visits')
    op.drop_table('usage_counters')
    op.drop_table('api_keys')
    op.drop_table('admin_users')
    op.drop_table('stores')
