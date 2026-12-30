"""add client users and primary/secondary keys

Revision ID: b7d2f0c5e841
Revises: a1c4e7b92d30
Create Date: 2026-12-30 03:50:00

"""
import uuid

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b7d2f0c5e841'
down_revision = 'a1c4e7b92d30'
branch_labels = None
depends_on = None

SLOTS = ('primary', 'secondary')


def upgrade():
    bind = op.get_bind()

    # Users without a store are Livit admins, so every existing admin stays one.
    op.rename_table('admin_users', 'users')
    op.add_column('users', sa.Column('store_id', sa.Integer(), nullable=True))
    op.add_column('users', sa.Column('uuid', sa.CHAR(length=36), nullable=True))
    for (user_id,) in bind.execute(sa.text('SELECT id FROM users')).all():
        bind.execute(sa.text('UPDATE users SET uuid = :uuid WHERE id = :id'), {'uuid': str(uuid.uuid4()), 'id': user_id})
    op.alter_column('users', 'uuid', existing_type=sa.CHAR(length=36), nullable=False)
    op.alter_column('users', 'password_hash', existing_type=sa.String(length=255), nullable=True)
    op.create_unique_constraint('uuid', 'users', ['uuid'])
    op.create_index('ix_users_store_id', 'users', ['store_id'])
    op.create_foreign_key('fk_users_store_id', 'users', 'stores', ['store_id'], ['id'], ondelete='CASCADE')

    # The two newest working keys of each kind take the slots. Any other key is removed.
    op.add_column('api_keys', sa.Column('slot', sa.String(length=16), nullable=True))
    op.add_column('api_keys', sa.Column('issued_at', sa.DateTime(), nullable=True))
    op.add_column('api_keys', sa.Column('issued_by', sa.String(length=255), nullable=True))
    taken = {}
    for key_id, store_id, kind in bind.execute(
        sa.text('SELECT id, store_id, kind FROM api_keys WHERE revoked_at IS NULL ORDER BY id DESC')
    ).all():
        position = taken.get((store_id, kind), 0)
        taken[(store_id, kind)] = position + 1
        if position < len(SLOTS):
            bind.execute(
                sa.text('UPDATE api_keys SET slot = :slot, issued_at = created_at WHERE id = :id'),
                {'slot': SLOTS[position], 'id': key_id},
            )
    bind.execute(sa.text('DELETE FROM api_keys WHERE slot IS NULL'))
    op.alter_column('api_keys', 'slot', existing_type=sa.String(length=16), nullable=False)
    op.alter_column('api_keys', 'issued_at', existing_type=sa.DateTime(), nullable=False)
    op.drop_column('api_keys', 'name')
    # The new constraint also serves the foreign key, so the old index is not needed.
    op.create_unique_constraint('uq_api_keys_store_kind_slot', 'api_keys', ['store_id', 'kind', 'slot'])
    op.drop_index('ix_api_keys_store_id', table_name='api_keys')


def downgrade():
    # Client users cannot exist without their role: they would become Livit admins.
    op.create_index('ix_api_keys_store_id', 'api_keys', ['store_id'])
    op.drop_constraint('uq_api_keys_store_kind_slot', 'api_keys', type_='unique')
    op.add_column('api_keys', sa.Column('name', sa.String(length=128), nullable=True))
    op.execute('UPDATE api_keys SET name = slot')
    op.alter_column('api_keys', 'name', existing_type=sa.String(length=128), nullable=False)
    for column in ('slot', 'issued_at', 'issued_by'):
        op.drop_column('api_keys', column)
    op.execute('DELETE FROM users WHERE store_id IS NOT NULL OR password_hash IS NULL')
    op.drop_constraint('fk_users_store_id', 'users', type_='foreignkey')
    op.drop_index('ix_users_store_id', table_name='users')
    op.drop_constraint('uuid', 'users', type_='unique')
    op.drop_column('users', 'store_id')
    op.drop_column('users', 'uuid')
    op.alter_column('users', 'password_hash', existing_type=sa.String(length=255), nullable=False)
    op.rename_table('users', 'admin_users')
