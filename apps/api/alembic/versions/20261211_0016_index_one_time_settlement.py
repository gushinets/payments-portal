"""Index the original one-time settlement and any confirmed refund."""

import sqlalchemy as sa
from alembic import op

revision = "20261211_0016"
down_revision = "20261207_0015"
branch_labels = None
depends_on = None

TABLE = "billing_state_observations"
INDEX = "ix_billing_observations_one_time_settlement"


def upgrade() -> None:
    op.create_index(
        INDEX,
        TABLE,
        [
            "subscription_id",
            sa.text(
                "(CAST((evidence_document -> 'one_time_settlement') ->> 'reversed' AS VARCHAR) = 'true') "
                "DESC NULLS LAST"
            ),
            "observed_at",
        ],
        postgresql_where=sa.text("CAST(evidence_document ->> 'one_time_settlement' AS VARCHAR) IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE)
