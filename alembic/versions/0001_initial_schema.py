"""Initial schema Fase 1 MVP (11 tabel, ENUM, constraints, partial indexes, & default settings).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-10 23:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Definisi tipe ENUM PostgreSQL
user_role_enum = postgresql.ENUM("buyer", "eo", "admin", name="user_role_enum", create_type=False)
kyc_status_enum = postgresql.ENUM(
    "pending", "verified", "rejected", name="kyc_status_enum", create_type=False
)
event_status_enum = postgresql.ENUM(
    "draft", "pending_review", "published", "cancelled", name="event_status_enum", create_type=False
)
fee_model_enum = postgresql.ENUM(
    "buyer_pays", "eo_absorbs", name="fee_model_enum", create_type=False
)
payment_method_enum = postgresql.ENUM(
    "free",
    "qris",
    "va_bca",
    "va_bni",
    "va_bri",
    "va_mandiri",
    "ewallet",
    name="payment_method_enum",
    create_type=False,
)
payment_status_enum = postgresql.ENUM(
    "pending",
    "paid",
    "expired",
    "cancelled",
    "refunded",
    name="payment_status_enum",
    create_type=False,
)
ticket_status_enum = postgresql.ENUM(
    "valid", "checked_in", "cancelled", name="ticket_status_enum", create_type=False
)
payout_term_enum = postgresql.ENUM(
    "full", "term_1_80", "term_2_20", name="payout_term_enum", create_type=False
)
payout_status_enum = postgresql.ENUM(
    "requested",
    "approved",
    "transferred",
    "rejected",
    name="payout_status_enum",
    create_type=False,
)
late_payment_status_enum = postgresql.ENUM(
    "pending_review",
    "converted_to_ticket",
    "refund_in_progress",
    "refunded",
    name="late_payment_status_enum",
    create_type=False,
)

ALL_ENUMS = (
    user_role_enum,
    kyc_status_enum,
    event_status_enum,
    fee_model_enum,
    payment_method_enum,
    payment_status_enum,
    ticket_status_enum,
    payout_term_enum,
    payout_status_enum,
    late_payment_status_enum,
)


def upgrade() -> None:
    bind = op.get_bind()
    for enum_type in ALL_ENUMS:
        enum_type.create(bind, checkfirst=True)

    # 1. users
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("email", sa.String(150), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("role", user_role_enum, nullable=False, server_default="buyer"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    # 2. organizer_profiles
    op.create_table(
        "organizer_profiles",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("organization_name", sa.String(150), nullable=False),
        sa.Column("kyc_status", kyc_status_enum, nullable=False, server_default="pending"),
        sa.Column("kyc_note", sa.Text(), nullable=True),
        sa.Column("bank_name", sa.String(50), nullable=False),
        sa.Column("bank_account_number", sa.String(50), nullable=False),
        sa.Column("bank_account_holder", sa.String(150), nullable=False),
        sa.Column("completed_events_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "verified_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("user_id", name="uq_organizer_profiles_user_id"),
    )

    # 3. events
    op.create_table(
        "events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organizer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizer_profiles.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("slug", sa.String(220), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("category", sa.String(50), nullable=False),
        sa.Column("city", sa.String(100), nullable=False),
        sa.Column("venue_name", sa.String(200), nullable=False),
        sa.Column("banner_url", sa.Text(), nullable=True),
        sa.Column("start_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fee_model", fee_model_enum, nullable=False, server_default="buyer_pays"),
        sa.Column("platform_fee_rate_bps", sa.Integer(), nullable=False, server_default="500"),
        sa.Column(
            "platform_fee_min_per_ticket", sa.BigInteger(), nullable=False, server_default="3000"
        ),
        sa.Column("status", event_status_enum, nullable=False, server_default="draft"),
        sa.Column("moderation_note", sa.Text(), nullable=True),
        sa.Column(
            "approved_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("slug", name="uq_events_slug"),
        sa.CheckConstraint("end_time > start_time", name="ck_events_end_after_start"),
        sa.CheckConstraint("platform_fee_rate_bps >= 0", name="ck_events_fee_rate_non_negative"),
        sa.CheckConstraint(
            "platform_fee_min_per_ticket >= 0", name="ck_events_fee_min_non_negative"
        ),
    )
    op.create_index("ix_events_organizer_id", "events", ["organizer_id"])
    op.create_index("ix_events_slug", "events", ["slug"], unique=True)
    op.create_index("ix_events_status_start_time", "events", ["status", "start_time"])
    op.create_index("ix_events_status_category_city", "events", ["status", "category", "city"])

    # 4. ticket_tiers
    op.create_table(
        "ticket_tiers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "event_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("events.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("price", sa.BigInteger(), nullable=False),
        sa.Column("quota_total", sa.Integer(), nullable=False),
        sa.Column("quota_locked", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("quota_sold", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sales_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sales_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("price >= 0", name="ck_ticket_tiers_price_non_negative"),
        sa.CheckConstraint("quota_total >= 0", name="ck_ticket_tiers_quota_total_non_negative"),
        sa.CheckConstraint("quota_locked >= 0", name="ck_ticket_tiers_quota_locked_non_negative"),
        sa.CheckConstraint("quota_sold >= 0", name="ck_ticket_tiers_quota_sold_non_negative"),
        sa.CheckConstraint(
            "quota_sold + quota_locked <= quota_total", name="ck_ticket_tiers_anti_overselling"
        ),
        sa.CheckConstraint("sales_end > sales_start", name="ck_ticket_tiers_sales_end_after_start"),
    )
    op.create_index("ix_ticket_tiers_event_id", "ticket_tiers", ["event_id"])

    # 5. orders
    op.create_table(
        "orders",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "buyer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "event_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("events.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("order_code", sa.String(30), nullable=False),
        sa.Column("fee_model", fee_model_enum, nullable=False),
        sa.Column("subtotal_amount", sa.BigInteger(), nullable=False),
        sa.Column("platform_fee", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("pg_fee", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("total_amount", sa.BigInteger(), nullable=False),
        sa.Column("payment_method", payment_method_enum, nullable=False),
        sa.Column("payment_status", payment_status_enum, nullable=False, server_default="pending"),
        sa.Column("payment_gateway_ref", sa.String(150), nullable=True),
        sa.Column("payment_url", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(100), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("order_code", name="uq_orders_order_code"),
        sa.UniqueConstraint("payment_gateway_ref", name="uq_orders_payment_gateway_ref"),
        sa.UniqueConstraint("idempotency_key", name="uq_orders_idempotency_key"),
        sa.CheckConstraint("subtotal_amount >= 0", name="ck_orders_subtotal_non_negative"),
        sa.CheckConstraint("platform_fee >= 0", name="ck_orders_platform_fee_non_negative"),
        sa.CheckConstraint("pg_fee >= 0", name="ck_orders_pg_fee_non_negative"),
        sa.CheckConstraint("total_amount >= 0", name="ck_orders_total_amount_non_negative"),
        sa.CheckConstraint(
            "(fee_model = 'buyer_pays' AND total_amount = subtotal_amount + platform_fee + pg_fee) "
            "OR (fee_model = 'eo_absorbs' AND total_amount = subtotal_amount + pg_fee)",
            name="ck_orders_total_amount_consistency",
        ),
    )
    op.create_index("ix_orders_buyer_id", "orders", ["buyer_id"])
    op.create_index("ix_orders_event_id", "orders", ["event_id"])
    op.create_index("ix_orders_order_code", "orders", ["order_code"], unique=True)
    op.create_index(
        "ix_orders_pending_expires_at",
        "orders",
        ["expires_at"],
        postgresql_where=sa.text("payment_status = 'pending'"),
    )

    # 6. order_items
    op.create_table(
        "order_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "order_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("orders.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "ticket_tier_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ticket_tiers.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.BigInteger(), nullable=False),
        sa.Column("attendees_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("quantity > 0", name="ck_order_items_quantity_positive"),
        sa.CheckConstraint("unit_price >= 0", name="ck_order_items_unit_price_non_negative"),
    )
    op.create_index("ix_order_items_order_id", "order_items", ["order_id"])
    op.create_index("ix_order_items_ticket_tier_id", "order_items", ["ticket_tier_id"])

    # 7. tickets
    op.create_table(
        "tickets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "order_item_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("order_items.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "ticket_tier_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ticket_tiers.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("attendee_name", sa.String(150), nullable=False),
        sa.Column("attendee_email", sa.String(150), nullable=False),
        sa.Column("qr_token", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", ticket_status_enum, nullable=False, server_default="valid"),
        sa.Column("checked_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "checked_in_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("qr_token", name="uq_tickets_qr_token"),
    )
    op.create_index("ix_tickets_order_item_id", "tickets", ["order_item_id"])
    op.create_index("ix_tickets_tier_status", "tickets", ["ticket_tier_id", "status"])

    # 8. payouts
    op.create_table(
        "payouts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organizer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizer_profiles.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "event_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("events.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("payout_term", payout_term_enum, nullable=False, server_default="full"),
        sa.Column("eligible_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("gross_amount", sa.BigInteger(), nullable=False),
        sa.Column("platform_fee_total", sa.BigInteger(), nullable=False),
        sa.Column("net_amount", sa.BigInteger(), nullable=False),
        sa.Column("bank_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", payout_status_enum, nullable=False, server_default="requested"),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("transfer_reference", sa.String(150), nullable=True),
        sa.Column(
            "processed_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("transferred_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("gross_amount >= 0", name="ck_payouts_gross_non_negative"),
        sa.CheckConstraint("platform_fee_total >= 0", name="ck_payouts_fee_total_non_negative"),
        sa.CheckConstraint("net_amount >= 0", name="ck_payouts_net_non_negative"),
        sa.CheckConstraint(
            "net_amount = gross_amount - platform_fee_total", name="ck_payouts_net_consistency"
        ),
    )
    op.create_index("ix_payouts_event_id", "payouts", ["event_id"])
    op.create_index("ix_payouts_organizer_status", "payouts", ["organizer_id", "status"])
    op.create_index(
        "uq_payouts_active_event_term",
        "payouts",
        ["event_id", "payout_term"],
        unique=True,
        postgresql_where=sa.text("status IN ('requested', 'approved', 'transferred')"),
    )

    # 9. late_payments
    op.create_table(
        "late_payments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "order_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("orders.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("payment_gateway_ref", sa.String(150), nullable=False),
        sa.Column("paid_amount", sa.BigInteger(), nullable=False),
        sa.Column("pg_fee_deducted", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("refund_amount", sa.BigInteger(), nullable=True),
        sa.Column(
            "status", late_payment_status_enum, nullable=False, server_default="pending_review"
        ),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column(
            "resolved_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("payment_gateway_ref", name="uq_late_payments_pg_ref"),
        sa.CheckConstraint("paid_amount > 0", name="ck_late_payments_paid_amount_positive"),
        sa.CheckConstraint("pg_fee_deducted >= 0", name="ck_late_payments_pg_fee_non_negative"),
        sa.CheckConstraint(
            "refund_amount IS NULL OR refund_amount >= 0",
            name="ck_late_payments_refund_non_negative",
        ),
    )
    op.create_index("ix_late_payments_order_id", "late_payments", ["order_id"])

    # 10. audit_logs
    op.create_table(
        "audit_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "actor_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("actor_role", sa.String(20), nullable=False),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("entity_type", sa.String(50), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("before_data", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after_data", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("ip_address", sa.String(45), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_audit_logs_actor_id", "audit_logs", ["actor_id"])
    op.create_index("ix_audit_logs_action", "audit_logs", ["action"])
    op.create_index(
        "ix_audit_logs_entity_created",
        "audit_logs",
        ["entity_type", "entity_id", sa.text("created_at DESC")],
    )

    # 11. platform_settings
    op.create_table(
        "platform_settings",
        sa.Column("key", sa.String(50), primary_key=True),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "updated_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )

    # Seed pengaturan bawaan sesuai BUSINESS_FINANCE_SOP.md
    platform_settings_table = sa.table(
        "platform_settings",
        sa.column("key", sa.String(50)),
        sa.column("value", postgresql.JSONB(astext_type=sa.Text())),
    )
    op.bulk_insert(
        platform_settings_table,
        [
            {
                "key": "default_fee_config",
                "value": {"rate_bps": 500, "min_per_ticket": 3000},
            },
            {
                "key": "pg_fee_config",
                "value": {
                    "qris_rate_bps": 70,
                    "va_flat_fee": 4000,
                    "va_min_cart_amount": 25000,
                    "ewallet_rate_bps": 150,
                },
            },
        ],
    )


def downgrade() -> None:
    op.drop_table("platform_settings")
    op.drop_table("audit_logs")
    op.drop_table("late_payments")
    op.drop_table("payouts")
    op.drop_table("tickets")
    op.drop_table("order_items")
    op.drop_table("orders")
    op.drop_table("ticket_tiers")
    op.drop_table("events")
    op.drop_table("organizer_profiles")
    op.drop_table("users")

    bind = op.get_bind()
    for enum_type in reversed(ALL_ENUMS):
        enum_type.drop(bind, checkfirst=True)
