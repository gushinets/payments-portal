"""Allow audited resolution of an original terminal purchase."""

from alembic import op
import sqlalchemy as sa

revision = "20261130_0015"
down_revision = "20261123_0014"
branch_labels = None
depends_on = None

CONSTRAINT = "ck_purchase_intents_state"
TABLE = "purchase_intents"
OLD_STATES = (
    "'created', 'preparing', 'awaiting_external_result', 'linked', "
    "'resolved_no_external_effect', 'failed_before_external_effect', 'manual_review'"
)


def upgrade() -> None:
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(CONSTRAINT, TABLE, f"state IN ({OLD_STATES}, 'resolved_external_terminal')")


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("LOCK TABLE purchase_intents, manual_review_cases IN SHARE ROW EXCLUSIVE MODE"))
    if bind.scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM purchase_intents WHERE state = 'resolved_external_terminal') OR "
            "EXISTS (SELECT 1 FROM manual_review_cases WHERE evidence_schema_version LIKE 'any821-%' "
            "OR resolution_schema_version LIKE 'any821-%')"
        )
    ):
        raise RuntimeError("Audited original-object history requires the current purchase resolution schema.")
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(CONSTRAINT, TABLE, f"state IN ({OLD_STATES})")
