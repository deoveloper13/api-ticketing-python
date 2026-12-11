"""Unit test perhitungan biaya (pricing_service) sesuai BUSINESS_FINANCE_SOP.md."""

import pytest

from app.core.exceptions import AppError
from app.models.enums import FeeModel, PaymentMethod
from app.services.pricing_service import (
    PricedLineItem,
    calculate_order_pricing,
    calculate_platform_fee_for_item,
)


def test_model_a_buyer_pays_with_qris(default_pg_fee_config: dict[str, int]) -> None:
    """Tiket Rp 100.000 (Model A Buyer-Pays, 5%) + QRIS 0,7%."""
    result = calculate_order_pricing(
        items=[PricedLineItem(unit_price=100_000, quantity=1)],
        fee_model=FeeModel.BUYER_PAYS,
        platform_fee_rate_bps=500,
        platform_fee_min_per_ticket=3_000,
        pg_fee_config=default_pg_fee_config,
        payment_method=PaymentMethod.QRIS,
    )

    assert result.subtotal_amount == 100_000
    assert result.platform_fee == 5_000
    assert result.base_charge == 105_000
    # 0,7% dari 105.000 = 735
    assert result.pg_fee == 735
    assert result.total_amount == 105_735


def test_model_b_eo_absorbs_with_va(default_pg_fee_config: dict[str, int]) -> None:
    """Tiket Rp 100.000 (Model B EO-Absorbs, 5%) + VA Rp 4.000 (pass-through ke pembeli)."""
    result = calculate_order_pricing(
        items=[PricedLineItem(unit_price=100_000, quantity=1)],
        fee_model=FeeModel.EO_ABSORBS,
        platform_fee_rate_bps=500,
        platform_fee_min_per_ticket=3_000,
        pg_fee_config=default_pg_fee_config,
        payment_method=PaymentMethod.VA_BCA,
    )

    assert result.subtotal_amount == 100_000
    assert result.platform_fee == 5_000
    # Pada Model B, platform_fee TIDAK ditambahkan ke tagihan pembeli
    assert result.base_charge == 100_000
    assert result.pg_fee == 4_000
    assert result.total_amount == 104_000


def test_minimum_platform_fee_per_ticket_whichever_is_higher() -> None:
    """Tiket berbayar nominal kecil (Rp 30.000): 5% = Rp 1.500 -> pakai minimal Rp 3.000/tiket."""
    fee = calculate_platform_fee_for_item(
        unit_price=30_000,
        quantity=3,
        rate_bps=500,
        min_per_ticket=3_000,
    )
    assert fee == 9_000


def test_free_event_bypasses_fees_and_only_allows_free_method(
    default_pg_fee_config: dict[str, int],
) -> None:
    """Event gratis (Rp 0) bebas komisi platform & PG, dan hanya mengizinkan metode 'free'."""
    result = calculate_order_pricing(
        items=[PricedLineItem(unit_price=0, quantity=2)],
        fee_model=FeeModel.BUYER_PAYS,
        platform_fee_rate_bps=500,
        platform_fee_min_per_ticket=3_000,
        pg_fee_config=default_pg_fee_config,
        payment_method=PaymentMethod.FREE,
    )

    assert result.subtotal_amount == 0
    assert result.platform_fee == 0
    assert result.pg_fee == 0
    assert result.total_amount == 0
    assert [m.code for m in result.available_payment_methods] == [PaymentMethod.FREE]

    with pytest.raises(AppError) as exc_info:
        calculate_order_pricing(
            items=[PricedLineItem(unit_price=0, quantity=1)],
            fee_model=FeeModel.BUYER_PAYS,
            platform_fee_rate_bps=500,
            platform_fee_min_per_ticket=3_000,
            pg_fee_config=default_pg_fee_config,
            payment_method=PaymentMethod.QRIS,
        )
    assert exc_info.value.code == "INVALID_PAYMENT_METHOD"


def test_va_hidden_and_rejected_below_25000(default_pg_fee_config: dict[str, int]) -> None:
    """Guardrail SOP: keranjang < Rp 25.000 otomatis menyembunyikan & menolak Virtual Account."""
    preview = calculate_order_pricing(
        items=[PricedLineItem(unit_price=15_000, quantity=1)],
        fee_model=FeeModel.EO_ABSORBS,
        platform_fee_rate_bps=500,
        platform_fee_min_per_ticket=3_000,
        pg_fee_config=default_pg_fee_config,
        payment_method=PaymentMethod.QRIS,
    )
    available_codes = {m.code for m in preview.available_payment_methods}
    assert PaymentMethod.QRIS in available_codes
    assert PaymentMethod.EWALLET in available_codes
    assert PaymentMethod.VA_BCA not in available_codes
    assert PaymentMethod.VA_MANDIRI not in available_codes

    with pytest.raises(AppError) as exc_info:
        calculate_order_pricing(
            items=[PricedLineItem(unit_price=15_000, quantity=1)],
            fee_model=FeeModel.EO_ABSORBS,
            platform_fee_rate_bps=500,
            platform_fee_min_per_ticket=3_000,
            pg_fee_config=default_pg_fee_config,
            payment_method=PaymentMethod.VA_BCA,
        )
    assert exc_info.value.status_code == 400
    assert exc_info.value.code == "VA_MIN_AMOUNT_NOT_MET"
