"""bloqueio temporario de provedor por 403 ou 429

Revision ID: 9075c14fa18c
Revises: 4c7e6bfe4a28
Create Date: 2026-08-17 02:43:35.723615

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9075c14fa18c'
down_revision: Union[str, Sequence[str], None] = '4c7e6bfe4a28'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # O autogenerate tambem propos derrubar e recriar
    # ix_price_quote_print_market_collected. Foi removido a mao: o SQLite nao
    # reflete indices por expressao, entao o Alembic o ve como "mudado" em toda
    # revisao. O upgrade proposto era churn inofensivo, mas o downgrade recriava
    # o indice SEM o DESC. O env.py agora exclui esse indice da comparacao.
    with op.batch_alter_table('provider', schema=None) as batch_op:
        batch_op.add_column(sa.Column('disabled_until', sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('provider', schema=None) as batch_op:
        batch_op.drop_column('disabled_until')
