"""Persist a one-time allowance by purchase and scoped provider payment."""

from alembic import op
import sqlalchemy as sa

revision = "20261207_0015"
down_revision = "20261123_0014"
branch_labels = None
depends_on = None

TABLE = "purchased_allowances"
SHAPE = "ck_purchased_allowances_cycle_shape"
IDENTITY = "ck_purchased_allowances_one_time_identity"
BUYER_PURCHASE = "fk_purchased_allowances_one_time_purchase"
ONE_TIME = "cycle_schema_version = 'one-time:v1'"
UNIQUE_KEYS = {
    "uq_purchased_allowances_one_time_item": ["purchase_intent_id", "source_component_id", "metric_key"],
    "uq_purchased_allowances_one_time_payment": ["source_billing_account_id", "source_payment_id"],
}
PREVIOUS_SHAPE = """
(cycle_schema_version = 'legacy-utc:v1' AND period_start IS NOT NULL AND period_end IS NOT NULL
 AND cycle_date_start IS NULL AND cycle_date_end IS NULL AND calendar_document IS NULL AND unit IS NULL AND terms_document IS NULL) OR
(cycle_schema_version = 'calendar:v1' AND period_start IS NULL AND period_end IS NULL
 AND cycle_date_start IS NOT NULL AND cycle_date_end IS NOT NULL AND cycle_date_start <= cycle_date_end
 AND provider_cycle_start IS NULL AND provider_cycle_end IS NULL
 AND calendar_document IS NOT NULL AND unit IS NOT NULL AND terms_document IS NOT NULL AND provider_cycle_key IS NOT NULL) OR
(cycle_schema_version = 'timestamp:v1' AND period_start IS NOT NULL AND period_end IS NOT NULL
 AND provider_cycle_start IS NOT NULL AND provider_cycle_end IS NOT NULL
 AND cycle_date_start IS NULL AND cycle_date_end IS NULL
 AND calendar_document IS NOT NULL AND unit IS NOT NULL AND terms_document IS NOT NULL AND provider_cycle_key IS NOT NULL)
"""


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("purchase_intent_id", sa.Uuid(), nullable=True))
    op.add_column(TABLE, sa.Column("source_billing_account_id", sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column("source_payment_id", sa.Text(), nullable=True))
    op.create_foreign_key(
        BUYER_PURCHASE, TABLE, "purchase_intents", ["purchase_intent_id"], ["purchase_intent_id"], ondelete="RESTRICT"
    )
    op.drop_constraint(SHAPE, TABLE, type_="check")
    op.create_check_constraint(
        SHAPE,
        TABLE,
        PREVIOUS_SHAPE
        + f""" OR
({ONE_TIME} AND period_start IS NULL AND period_end IS NULL
 AND cycle_date_start IS NULL AND cycle_date_end IS NULL AND provider_cycle_start IS NULL AND provider_cycle_end IS NULL
 AND calendar_document IS NULL AND unit IS NOT NULL AND terms_document IS NOT NULL AND provider_cycle_key IS NULL)
""",
    )
    op.create_check_constraint(
        IDENTITY,
        TABLE,
        f"""({ONE_TIME} AND purchase_intent_id IS NOT NULL
 AND source_billing_account_id IS NOT NULL AND source_payment_id IS NOT NULL AND quantity > 0) OR
(cycle_schema_version <> 'one-time:v1' AND purchase_intent_id IS NULL
 AND source_billing_account_id IS NULL AND source_payment_id IS NULL)""",
    )
    for name, columns in UNIQUE_KEYS.items():
        op.create_index(name, TABLE, columns, unique=True, postgresql_where=sa.text(ONE_TIME))


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(f"""SELECT EXISTS (SELECT 1 FROM {TABLE} WHERE {ONE_TIME})
        OR EXISTS (SELECT 1 FROM billing_work_items WHERE work_kind = 'one_time_purchase')
        OR EXISTS (
            SELECT 1 FROM commercial_mapping_revisions
            WHERE mapping_document -> 'selection' ->> 'offer_kind' = 'one_time'
        )
        OR EXISTS (
            SELECT 1 FROM purchase_intents
            WHERE accepted_snapshot -> 'selection' ->> 'offer_kind' = 'one_time'
        )""")
    ):
        raise RuntimeError("Retain the one-time purchase schema while one-time purchase evidence exists.")
    for name in UNIQUE_KEYS:
        op.drop_index(name, table_name=TABLE)
    op.drop_constraint(IDENTITY, TABLE, type_="check")
    op.drop_constraint(SHAPE, TABLE, type_="check")
    op.create_check_constraint(SHAPE, TABLE, PREVIOUS_SHAPE)
    op.drop_constraint(BUYER_PURCHASE, TABLE, type_="foreignkey")
    op.drop_column(TABLE, "source_payment_id")
    op.drop_column(TABLE, "source_billing_account_id")
    op.drop_column(TABLE, "purchase_intent_id")
