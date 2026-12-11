"""Daftar ENUM terpusat untuk model database dan skema API."""

from enum import StrEnum


class UserRole(StrEnum):
    BUYER = "buyer"
    EO = "eo"
    ADMIN = "admin"


class KycStatus(StrEnum):
    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"


class EventStatus(StrEnum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    PUBLISHED = "published"
    CANCELLED = "cancelled"


class FeeModel(StrEnum):
    BUYER_PAYS = "buyer_pays"
    EO_ABSORBS = "eo_absorbs"


class PaymentMethod(StrEnum):
    FREE = "free"
    QRIS = "qris"
    VA_BCA = "va_bca"
    VA_BNI = "va_bni"
    VA_BRI = "va_bri"
    VA_MANDIRI = "va_mandiri"
    EWALLET = "ewallet"


class PaymentStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


class TicketStatus(StrEnum):
    VALID = "valid"
    CHECKED_IN = "checked_in"
    CANCELLED = "cancelled"


class PayoutTerm(StrEnum):
    FULL = "full"
    TERM_1_80 = "term_1_80"
    TERM_2_20 = "term_2_20"


class PayoutStatus(StrEnum):
    REQUESTED = "requested"
    APPROVED = "approved"
    TRANSFERRED = "transferred"
    REJECTED = "rejected"


class LatePaymentStatus(StrEnum):
    PENDING_REVIEW = "pending_review"
    CONVERTED_TO_TICKET = "converted_to_ticket"
    REFUND_IN_PROGRESS = "refund_in_progress"
    REFUNDED = "refunded"
