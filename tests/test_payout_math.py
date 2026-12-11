"""Unit test perhitungan termin payout (EO baru 80%/20% vs EO lama 100% tanpa selisih pembulatan)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from app.models.enums import EventStatus, PayoutStatus, PayoutTerm
from app.services.payout_service import _build_payout_terms


def test_new_eo_split_payout_80_20_zero_rounding_drift() -> None:
    """
    EO baru (completed_events_count == 0) wajib menerima termin 80% (H+1) & 20% (H+5).
    Dengan angka ganjil Rp 123.457 dan fee Rp 6.173, jumlah term_1 + term_2 harus presisi 100%.
    """
    end_time = datetime(2026, 12, 20, 15, 0, tzinfo=UTC)
    event = SimpleNamespace(
        id=uuid4(),
        status=EventStatus.PUBLISHED,
        end_time=end_time,
    )
    organizer = SimpleNamespace(completed_events_count=0)

    # Simulasikan waktu pada H+2 (term_1_80 sudah layak, term_2_20 belum layak)
    now_h_plus_2 = end_time + timedelta(days=2)

    terms = _build_payout_terms(
        event=event,  # type: ignore[arg-type]
        organizer=organizer,  # type: ignore[arg-type]
        gross_sales=123_457,
        eo_fee_total=6_173,
        existing_payouts=[],
        now=now_h_plus_2,
    )

    assert len(terms) == 2
    t1, t2 = terms
    assert t1.payout_term == PayoutTerm.TERM_1_80
    assert t2.payout_term == PayoutTerm.TERM_2_20

    assert t1.is_eligible_now is True
    assert t2.is_eligible_now is False
    assert t1.eligible_at == end_time + timedelta(days=1)
    assert t2.eligible_at == end_time + timedelta(days=5)

    # Pastikan tidak ada selisih pembulatan 1 Rupiah pun
    assert t1.gross_amount + t2.gross_amount == 123_457
    assert t1.platform_fee_total + t2.platform_fee_total == 6_173
    assert t1.net_amount == t1.gross_amount - t1.platform_fee_total
    assert t2.net_amount == t2.gross_amount - t2.platform_fee_total
    assert t1.net_amount + t2.net_amount == (123_457 - 6_173)


def test_experienced_eo_gets_full_payout_at_h_plus_1() -> None:
    """EO berpengalaman (completed_events_count >= 1) berhak 100% pencairan mulai H+1."""
    end_time = datetime(2026, 12, 20, 15, 0, tzinfo=UTC)
    event = SimpleNamespace(
        id=uuid4(),
        status=EventStatus.PUBLISHED,
        end_time=end_time,
    )
    organizer = SimpleNamespace(completed_events_count=2)

    # H+0 (6 jam setelah selesai) -> belum layak
    terms_too_early = _build_payout_terms(
        event=event,  # type: ignore[arg-type]
        organizer=organizer,  # type: ignore[arg-type]
        gross_sales=10_000_000,
        eo_fee_total=0,
        existing_payouts=[],
        now=end_time + timedelta(hours=6),
    )
    assert len(terms_too_early) == 1
    assert terms_too_early[0].payout_term == PayoutTerm.FULL
    assert terms_too_early[0].is_eligible_now is False

    # H+1 dan sudah ada payout berstatus 'requested' -> tidak boleh ajukan ganda
    existing_requested = [SimpleNamespace(payout_term=PayoutTerm.FULL, status=PayoutStatus.REQUESTED)]
    terms_duplicate = _build_payout_terms(
        event=event,  # type: ignore[arg-type]
        organizer=organizer,  # type: ignore[arg-type]
        gross_sales=10_000_000,
        eo_fee_total=0,
        existing_payouts=existing_requested,  # type: ignore[arg-type]
        now=end_time + timedelta(days=2),
    )
    assert terms_duplicate[0].existing_status == PayoutStatus.REQUESTED
    assert terms_duplicate[0].is_eligible_now is False
