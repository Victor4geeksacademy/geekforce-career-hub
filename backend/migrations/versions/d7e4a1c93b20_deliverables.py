"""deliverables: CV, LinkedIn and GitHub submissions with versions and history

Revision ID: d7e4a1c93b20
Revises: c2a6bc7d7ee6
Create Date: 2026-12-29 11:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd7e4a1c93b20'
down_revision: Union[str, Sequence[str], None] = 'c2a6bc7d7ee6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Three new tables. Existing tables and data are not touched."""
    op.create_table('deliverables',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('student_id', sa.String(length=36), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('url', sa.String(length=500), nullable=True),
    sa.Column('filename', sa.String(length=255), nullable=True),
    sa.Column('size', sa.Integer(), nullable=True),
    sa.Column('sha256', sa.String(length=64), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('submitted_by', sa.String(length=36), nullable=True),
    sa.Column('student_ok_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('team_ok_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('team_ok_by', sa.String(length=36), nullable=True),
    sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('notion_status', sa.String(length=20), nullable=True),
    sa.Column('notion_detail', sa.Text(), nullable=True),
    sa.Column('notion_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['student_id'], ['students.id'], ),
    sa.ForeignKeyConstraint(['submitted_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['team_ok_by'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('student_id', 'kind', 'version', name='uq_deliverable_version')
    )
    op.create_index(op.f('ix_deliverables_student_id'), 'deliverables', ['student_id'], unique=False)
    op.create_table('deliverable_files',
    sa.Column('deliverable_id', sa.String(length=36), nullable=False),
    sa.Column('data', sa.LargeBinary(), nullable=False),
    sa.ForeignKeyConstraint(['deliverable_id'], ['deliverables.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('deliverable_id')
    )
    op.create_table('deliverable_events',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('deliverable_id', sa.String(length=36), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('actor_id', sa.String(length=36), nullable=True),
    sa.Column('detail', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['actor_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['deliverable_id'], ['deliverables.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_deliverable_events_deliverable_id'), 'deliverable_events', ['deliverable_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_deliverable_events_deliverable_id'), table_name='deliverable_events')
    op.drop_table('deliverable_events')
    op.drop_table('deliverable_files')
    op.drop_index(op.f('ix_deliverables_student_id'), table_name='deliverables')
    op.drop_table('deliverables')
