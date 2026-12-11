"""Service perhitungan biaya transaksi berbasis integer Rupiah (bebas floating-point)."""

from dataclasses import dataclass
from typing import Any

from fastapi import status

from app.core.exceptions import AppError
from app.models.enums import FeeModel, PaymentMethod
from app.schemas.order import PaymentMethodOption

VA_METHODS = {
    PaymentMethod.VA_BCA,
    PaymentMethod.VA_BNI,
    PaymentMethod.VA_BRI,
    PaymentMethod.VA_MANDIRI,
}

PAYMENT_METHOD_LABELS: dict[PaymentMethod, str] = {
    PaymentMethod.FREE: "Gratis (Tanpa Pembayaran)",
    PaymentMethod.QRIS: "QRIS",
    PaymentMethod.VA_BCA: "Virtual Account BCA",
    PaymentMethod.VA_BNI: "Virtual Account BNI",
    PaymentMethod.VA_BRI: "Virtual Account BRI",
    PaymentMethod.VA_MANDIRI: "Virtual Account Mandiri",
    PaymentMethod.EWALLET: "E-Wallet (GoPay / OVO / Dana / ShopeePay)",
}


@dataclass(frozen=True)
class PricedLineItem:
    """Satu baris keranjang yang akan dihitung biayanya."""

    unit_price: int
    quantity: int


@dataclass(frozen=True)
class OrderPricingResult:
    """Hasil deterministik perhitungan komponen biaya sebuah pesanan."""

    fee_model: FeeModel
    subtotal_amount: int
    platform_fee: int
    base_charge: int
    pg_fee: int
    total_amount: int
    available_payment_methods: list[PaymentMethodOption]


def _round_bps(amount: int, rate_bps: int) -> int:
    """Menghitung persentase basis-point dengan pembulatan setengah ke atas (integer)."""
    return (amount * rate_bps + 5000) // 10000


def calculate_platform_fee_for_item(
    *,
    unit_price: int,
    quantity: int,
    rate_bps: int,
    min_per_ticket: int,
) -> int:
    """
    Menghitung komisi platform untuk satu item tier:
    - Tiket gratis (Rp 0): komisi Rp 0.
    - Tiket berbayar: max(price * rate_bps / 10000, min_per_ticket) * quantity.
    """
    if unit_price <= 0:
        return 0
    percent_fee = _round_bps(unit_price, rate_bps)
    fee_per_ticket = max(percent_fee, min_per_ticket)
    return fee_per_ticket * quantity


def calculate_pg_fee(
    *,
    base_charge: int,
    payment_method: PaymentMethod,
    pg_fee_config: dict[str, Any],
) -> int:
    """Menghitung biaya Payment Gateway (pass-through ke pembeli) dalam integer Rupiah."""
    if base_charge <= 0 or payment_method == PaymentMethod.FREE:
        return 0

    if payment_method == PaymentMethod.QRIS:
        qris_rate_bps = int(pg_fee_config.get("qris_rate_bps", 70))
        return _round_bps(base_charge, qris_rate_bps)

    if payment_method in VA_METHODS:
        return int(pg_fee_config.get("va_flat_fee", 4000))

    if payment_method == PaymentMethod.EWALLET:
        ewallet_rate_bps = int(pg_fee_config.get("ewallet_rate_bps", 150))
        return _round_bps(base_charge, ewallet_rate_bps)

    return 0


def build_available_payment_methods(
    *,
    subtotal_amount: int,
    base_charge: int,
    pg_fee_config: dict[str, Any],
) -> list[PaymentMethodOption]:
    """
    Menyusun daftar metode pembayaran yang diizinkan untuk keranjang:
    - Event gratis (Rp 0): hanya 'free'.
    - Keranjang < Rp 25.000: Virtual Account otomatis disembunyikan (SOP Finansial).
    """
    if subtotal_amount == 0:
        return [
            PaymentMethodOption(
                code=PaymentMethod.FREE,
                label=PAYMENT_METHOD_LABELS[PaymentMethod.FREE],
                estimated_pg_fee=0,
            )
        ]

    va_min_cart = int(pg_fee_config.get("va_min_cart_amount", 25000))
    candidate_methods: list[PaymentMethod] = [PaymentMethod.QRIS]

    if base_charge >= va_min_cart:
        candidate_methods.extend(
            [
                PaymentMethod.VA_BCA,
                PaymentMethod.VA_BNI,
                PaymentMethod.VA_BRI,
                PaymentMethod.VA_MANDIRI,
            ]
        )

    candidate_methods.append(PaymentMethod.EWALLET)

    return [
        PaymentMethodOption(
            code=method,
            label=PAYMENT_METHOD_LABELS[method],
            estimated_pg_fee=calculate_pg_fee(
                base_charge=base_charge,
                payment_method=method,
                pg_fee_config=pg_fee_config,
            ),
        )
        for method in candidate_methods
    ]


def validate_payment_method(
    *,
    subtotal_amount: int,
    base_charge: int,
    payment_method: PaymentMethod,
    pg_fee_config: dict[str, Any],
) -> None:
    """Memvalidasi aturan metode bayar (event gratis & batas minimal VA Rp 25.000)."""
    if subtotal_amount == 0 and payment_method != PaymentMethod.FREE:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Event gratis (Rp 0) hanya menggunakan metode pembayaran 'free'.",
            code="INVALID_PAYMENT_METHOD",
        )

    if subtotal_amount > 0 and payment_method == PaymentMethod.FREE:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Metode pembayaran 'free' hanya berlaku untuk tiket gratis (Rp 0).",
            code="INVALID_PAYMENT_METHOD",
        )

    va_min_cart = int(pg_fee_config.get("va_min_cart_amount", 25000))
    if payment_method in VA_METHODS and base_charge < va_min_cart:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Metode Virtual Account tidak tersedia untuk transaksi di bawah "
                f"Rp {va_min_cart:,}. Silakan gunakan QRIS atau E-Wallet."
            ),
            code="VA_MIN_AMOUNT_NOT_MET",
        )


def calculate_order_pricing(
    *,
    items: list[PricedLineItem],
    fee_model: FeeModel,
    platform_fee_rate_bps: int,
    platform_fee_min_per_ticket: int,
    pg_fee_config: dict[str, Any],
    payment_method: PaymentMethod | None,
    strict_payment_method: bool = True,
) -> OrderPricingResult:
    """Menghitung seluruh rincian biaya pesanan secara deterministik di sisi server."""
    subtotal_amount = sum(item.unit_price * item.quantity for item in items)
    platform_fee = sum(
        calculate_platform_fee_for_item(
            unit_price=item.unit_price,
            quantity=item.quantity,
            rate_bps=platform_fee_rate_bps,
            min_per_ticket=platform_fee_min_per_ticket,
        )
        for item in items
    )

    if fee_model == FeeModel.BUYER_PAYS:
        base_charge = subtotal_amount + platform_fee
    else:
        base_charge = subtotal_amount

    available_methods = build_available_payment_methods(
        subtotal_amount=subtotal_amount,
        base_charge=base_charge,
        pg_fee_config=pg_fee_config,
    )

    # Tentukan metode bayar efektif untuk preview atau validasi ketat saat checkout
    selected_method = payment_method
    if selected_method is None:
        selected_method = available_methods[0].code
    elif strict_payment_method:
        validate_payment_method(
            subtotal_amount=subtotal_amount,
            base_charge=base_charge,
            payment_method=selected_method,
            pg_fee_config=pg_fee_config,
        )
    else:
        # Di mode preview, jika user mengirim VA pada keranjang < Rp 25.000, tetap validasi agar UI tahu
        validate_payment_method(
            subtotal_amount=subtotal_amount,
            base_charge=base_charge,
            payment_method=selected_method,
            pg_fee_config=pg_fee_config,
        )

    pg_fee = calculate_pg_fee(
        base_charge=base_charge,
        payment_method=selected_method,
        pg_fee_config=pg_fee_config,
    )
    total_amount = base_charge + pg_fee

    return OrderPricingResult(
        fee_model=fee_model,
        subtotal_amount=subtotal_amount,
        platform_fee=platform_fee,
        base_charge=base_charge,
        pg_fee=pg_fee,
        total_amount=total_amount,
        available_payment_methods=available_methods,
    )
