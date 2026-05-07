from __future__ import annotations

import json

import pytest

from bbg2pc.semantics import (
    asset_class_caveats,
    history_semantics_metadata,
    intraday_semantics_metadata,
    reference_semantics_metadata,
    timezone_semantics,
)


@pytest.mark.parametrize(
    ("asset_hint", "expected_class", "expected_text"),
    [
        ("AAPL US Equity", "equity", "splits"),
        ("SPY US ETF", "etf", "NAV"),
        ("VFINX US Fund", "fund", "distribution"),
        ("SPX Index", "index", "total return"),
        ("ES1 Comdty futures", "futures", "roll"),
        ("IBM 3.3 05/15/26 Corp", "bond", "clean"),
        ("EURUSD Curncy", "fx", "fixing"),
        ("AAPL US 01/16/27 C200 Equity Option", "option", "strike"),
        ("XBTUSD Crypto", "crypto", "24/7"),
        ("mystery instrument", "unknown", "verify asset class"),
    ],
)
def test_asset_class_caveats_cover_public_asset_hints(asset_hint: str, expected_class: str, expected_text: str) -> None:
    metadata = asset_class_caveats(asset_hint=asset_hint)

    assert metadata["asset_class"] == expected_class
    assert any(expected_text.lower() in caveat.lower() for caveat in metadata["caveats"])
    json.dumps(metadata)


def test_asset_class_caveats_prefer_explicit_asset_class_over_security_suffix() -> None:
    metadata = asset_class_caveats(asset_hint="SPY US Equity", asset_class="ETF")

    assert metadata["asset_class"] == "etf"
    assert any("NAV" in caveat for caveat in metadata["caveats"])


def test_timezone_semantics_for_daily_data_preserves_date_only_rows() -> None:
    metadata = timezone_semantics(
        granularity="daily",
        requested_timezone="exchange",
        exchange_timezone="America/New_York",
        calendar="XNYS",
        session_date="2026-04-27",
    )

    assert metadata["granularity"] == "daily"
    assert metadata["session_date"] == "2026-04-27"
    assert metadata["exchange_timezone"] == "America/New_York"
    assert metadata["raw_timestamps_mutated"] is False
    assert metadata["timezone_conversion_applied"] is False
    assert metadata["time_contract"]["date_fields_are_session_dates"] is True
    assert metadata["time_contract"]["raw_timestamps_mutated"] is False
    assert metadata["date_fields_are_session_dates"] is True
    assert "UTC midnight" in " ".join(metadata["notes"])
    json.dumps(metadata)


def test_timezone_semantics_for_intraday_data_labels_request_without_rewriting_raw_timestamps() -> None:
    metadata = timezone_semantics(
        granularity="intraday",
        requested_timezone="UTC",
        user_timezone="Asia/Hong_Kong",
        exchange_timezone="Asia/Hong_Kong",
        calendar="XHKG",
        session_date="2026-04-27",
        raw_timestamp_fields=["time", "timestamp"],
    )

    assert metadata["granularity"] == "intraday"
    assert metadata["requested_timezone"] == "UTC"
    assert metadata["user_timezone"] == "Asia/Hong_Kong"
    assert metadata["raw_timestamp_fields"] == ["time", "timestamp"]
    assert metadata["raw_timestamps_mutated"] is False
    assert metadata["timezone_conversion_applied"] is False
    assert metadata["time_contract"]["granularity"] == "intraday"
    assert metadata["time_contract"]["requested_timezone"] == "UTC"
    assert metadata["time_contract"]["user_timezone"] == "Asia/Hong_Kong"
    assert "preserved" in " ".join(metadata["notes"]).lower()
    json.dumps(metadata)


def test_timezone_semantics_rejects_unknown_granularity() -> None:
    with pytest.raises(ValueError, match="granularity"):
        timezone_semantics(granularity="weekly")


def test_history_semantics_metadata_labels_adjustment_and_asset_caveats() -> None:
    metadata = history_semantics_metadata(
        semantic_type="price_history",
        securities=["AAPL US Equity"],
        fields=["PX_LAST"],
        adjustment="split and dividend",
        asset_hint="AAPL US Equity",
        currency="USD",
        calendar="XNYS",
        requested_timezone="exchange",
        exchange_timezone="America/New_York",
        source_fields=["PX_LAST"],
        overrides={"periodicitySelection": "DAILY"},
    )

    assert metadata["semantic_type"] == "price_history"
    assert metadata["is_total_return"] is False
    assert metadata["adjustment"]["policy"] == "split_and_dividend"
    assert metadata["adjustment"]["applicability"]["asset_class"] == "equity"
    assert metadata["adjustment"]["applicability"]["corporate_action_price_adjustment"]["allowed"] is True
    assert metadata["adjustment"]["applicability"]["warning_required"] is False
    assert metadata["currency"] == "USD"
    assert metadata["time"]["granularity"] == "daily"
    assert metadata["asset"]["asset_class"] == "equity"
    assert metadata["raw_timestamps_mutated"] is False
    assert any("total return" in caveat.lower() for caveat in metadata["caveats"])
    json.dumps(metadata)


@pytest.mark.parametrize("asset_class", ["bond", "futures", "fx", "option"])
def test_history_semantics_metadata_warns_when_price_adjustment_does_not_fit_asset_class(asset_class: str) -> None:
    metadata = history_semantics_metadata(
        semantic_type="price_history",
        securities=[f"TEST {asset_class}"],
        fields=["PX_LAST"],
        adjustment="split and dividend",
        asset_class=asset_class,
    )

    applicability = metadata["adjustment"]["applicability"]
    assert applicability["asset_class"] == asset_class
    assert applicability["corporate_action_price_adjustment"]["allowed"] is False
    assert applicability["split_price_adjustment"]["applicable"] is False
    assert applicability["dividend_price_adjustment"]["applicable"] is False
    assert applicability["warning_required"] is True
    assert any("not generally applicable" in warning.lower() for warning in applicability["warnings"])
    assert any("not generally applicable" in note.lower() for note in metadata["adjustment"]["notes"])
    json.dumps(metadata)


@pytest.mark.parametrize(
    ("adjustment", "required_for_price_history"),
    [
        (None, True),
        ("raw", True),
        ("split", False),
    ],
)
def test_history_semantics_metadata_does_not_warn_for_non_adjusted_non_equity_workflows(
    adjustment: str | None,
    required_for_price_history: bool,
) -> None:
    metadata = history_semantics_metadata(
        semantic_type="fx_history",
        securities=["EURUSD Curncy"],
        fields=["PX_LAST"],
        adjustment=adjustment,
        asset_class="fx",
        adjustment_required_for_price_history=required_for_price_history,
    )

    applicability = metadata["adjustment"]["applicability"]
    assert applicability["asset_class"] == "fx"
    assert applicability["corporate_action_price_adjustment"]["allowed"] is False
    assert applicability["warning_required"] is False
    assert applicability["warnings"] == []
    assert not any("not generally applicable" in note.lower() for note in metadata["adjustment"]["notes"])
    json.dumps(metadata)


def test_history_semantics_metadata_marks_total_return_without_adjustment_requirement() -> None:
    metadata = history_semantics_metadata(
        semantic_type="total_return_history",
        securities=["SPX Index"],
        fields=["TOT_RETURN_INDEX_GROSS_DVDS"],
        asset_hint="SPX Index",
        is_total_return=True,
        source_fields=["TOT_RETURN_INDEX_GROSS_DVDS"],
    )

    assert metadata["is_total_return"] is True
    assert metadata["return_policy"] == "total_return"
    assert metadata["adjustment"]["required_for_price_history"] is False
    assert metadata["adjustment"]["policy"] is None
    assert metadata["asset"]["asset_class"] == "index"
    json.dumps(metadata)


def test_history_semantics_metadata_explains_non_price_adjustment_boundary() -> None:
    metadata = history_semantics_metadata(
        semantic_type="dividend_history",
        securities=["AAPL US Equity"],
        fields=["DVD_Hist_All"],
        adjustment_required_for_price_history=False,
    )

    assert metadata["adjustment"]["required_for_price_history"] is False
    assert "non-price" in " ".join(metadata["adjustment"]["notes"])
    assert "total-return" not in " ".join(metadata["adjustment"]["notes"])
    json.dumps(metadata)


def test_history_semantics_metadata_rejects_invalid_adjustment() -> None:
    with pytest.raises(ValueError, match="adjustment"):
        history_semantics_metadata(
            semantic_type="price_history",
            securities=["AAPL US Equity"],
            fields=["PX_LAST"],
            adjustment="made-up",
        )


def test_intraday_semantics_metadata_preserves_raw_timestamp_policy_and_session_label() -> None:
    metadata = intraday_semantics_metadata(
        semantic_type="intraday_ticks",
        securities=["EURUSD Curncy"],
        fields=["BID", "ASK"],
        asset_hint="EURUSD Curncy",
        requested_timezone="UTC",
        exchange_timezone="Europe/London",
        calendar="FX",
        session_date="2026-04-27",
        source_fields=["BID", "ASK"],
        raw_timestamp_fields=["time"],
    )

    assert metadata["semantic_type"] == "intraday_ticks"
    assert metadata["is_intraday"] is True
    assert metadata["time"]["session_date"] == "2026-04-27"
    assert metadata["time"]["raw_timestamps_mutated"] is False
    assert metadata["asset"]["asset_class"] == "fx"
    assert any("fixing" in caveat.lower() for caveat in metadata["caveats"])
    json.dumps(metadata)


def test_reference_semantics_metadata_labels_bulk_without_normalizing_fields() -> None:
    metadata = reference_semantics_metadata(
        semantic_type="etf_holdings",
        securities=["SPY US Equity"],
        fields=["ETF_UNDL_HOLDINGS"],
        data_shape="bulk_table",
        asset_class="etf",
        currency="USD",
        calendar="XNYS",
        requested_timezone="exchange",
        exchange_timezone="America/New_York",
        overrides={"END_DATE_OVERRIDE": "20260428"},
        notes=["Holdings may be stale or reported with fund-specific disclosure timing."],
    )

    assert metadata["semantic_type"] == "etf_holdings"
    assert metadata["granularity"] == "point_in_time"
    assert metadata["data_shape"] == "bulk_table"
    assert metadata["normalization"]["applied"] is False
    assert metadata["normalization"]["scope"] == "metadata_only"
    assert metadata["asset"]["asset_class"] == "etf"
    assert metadata["currency"] == "USD"
    assert metadata["time"]["timezone_conversion_applied"] is False
    assert metadata["time"]["requested_timezone"] == "exchange"
    assert metadata["overrides"] == {"END_DATE_OVERRIDE": "20260428"}
    assert any("not normalize arbitrary Bloomberg fields" in note for note in metadata["time"]["notes"])
    assert any("stale" in caveat.lower() for caveat in metadata["caveats"])
    json.dumps(metadata)
