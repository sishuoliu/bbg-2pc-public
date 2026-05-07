from __future__ import annotations

from bbg2pc.corporate_actions import compare_bdh_adjustment_payloads


def _payload(*rows_by_security: tuple[str, list[dict]]) -> dict:
    return {
        "operation": "bdh",
        "results": [
            {
                "security": security,
                "rows": rows,
                "field_exceptions": [],
                "security_error": None,
            }
            for security, rows in rows_by_security
        ],
    }


def test_compare_bdh_adjustment_payloads_classifies_split_and_dividend_impacts() -> None:
    raw = _payload(
        (
            "ABC US Equity",
            [
                {"date": "2026-01-01", "PX_LAST": 100.0},
                {"date": "2026-01-02", "PX_LAST": 200.0},
                {"date": "2026-01-03", "PX_LAST": 100.0},
                {"date": "2026-01-04", "PX_LAST": 300.0},
            ],
        )
    )
    split = _payload(
        (
            "ABC US Equity",
            [
                {"date": "2026-01-01", "PX_LAST": 100.0},
                {"date": "2026-01-02", "PX_LAST": 100.0},
                {"date": "2026-01-03", "PX_LAST": 100.0},
                {"date": "2026-01-04", "PX_LAST": 150.0},
            ],
        )
    )
    split_and_dividend = _payload(
        (
            "ABC US Equity",
            [
                {"date": "2026-01-01", "PX_LAST": 100.0},
                {"date": "2026-01-02", "PX_LAST": 100.0},
                {"date": "2026-01-03", "PX_LAST": 99.0},
                {"date": "2026-01-04", "PX_LAST": 147.0},
            ],
        )
    )

    audit = compare_bdh_adjustment_payloads(
        raw_payload=raw,
        split_payload=split,
        split_and_dividend_payload=split_and_dividend,
    )

    assert audit["security_count"] == 1
    assert audit["divergence_count"] == 3

    security = audit["securities"][0]
    assert security["security"] == "ABC US Equity"

    field = security["fields"][0]
    assert field["field"] == "PX_LAST"
    assert field["divergence_dates"] == ["2026-01-02", "2026-01-03", "2026-01-04"]
    assert field["impact_counts"] == {
        "split": 1,
        "dividend": 1,
        "split_and_dividend": 1,
        "unclassified": 0,
    }

    divergences = {item["date"]: item for item in field["divergences"]}

    split_day = divergences["2026-01-02"]
    assert split_day["impact"] == "split"
    assert split_day["values"] == {"raw": 200.0, "split": 100.0, "split_and_dividend": 100.0}
    assert split_day["differences"]["raw_to_split"] == {"absolute": -100.0, "percent": -0.5}
    assert split_day["differences"]["split_to_split_and_dividend"] == {"absolute": 0.0, "percent": 0.0}

    dividend_day = divergences["2026-01-03"]
    assert dividend_day["impact"] == "dividend"
    assert dividend_day["differences"]["raw_to_split"] == {"absolute": 0.0, "percent": 0.0}
    assert dividend_day["differences"]["split_to_split_and_dividend"] == {"absolute": -1.0, "percent": -0.01}

    mixed_day = divergences["2026-01-04"]
    assert mixed_day["impact"] == "split_and_dividend"
    assert mixed_day["differences"]["raw_to_split"] == {"absolute": -150.0, "percent": -0.5}
    assert mixed_day["differences"]["split_to_split_and_dividend"] == {"absolute": -3.0, "percent": -0.02}
    assert mixed_day["differences"]["raw_to_split_and_dividend"] == {"absolute": -153.0, "percent": -0.51}


def test_compare_bdh_adjustment_payloads_reports_missing_and_null_issues() -> None:
    raw = _payload(
        (
            "ABC US Equity",
            [
                {"date": "2026-01-01", "PX_LAST": 100.0},
                {"date": "2026-01-02", "PX_LAST": 101.0},
                {"date": "2026-01-03", "PX_LAST": 102.0},
                {"date": "2026-01-04", "PX_LAST": "102.5"},
            ],
        )
    )
    split = _payload(
        (
            "ABC US Equity",
            [
                {"date": "2026-01-01", "PX_LAST": None},
                {"date": "2026-01-02", "PX_LAST": 101.0},
                {"date": "2026-01-04", "PX_LAST": "102.5"},
            ],
        )
    )
    split_and_dividend = _payload(
        (
            "ABC US Equity",
            [
                {"date": "2026-01-01", "PX_LAST": 100.0},
                {"date": "2026-01-03", "PX_LAST": 102.0},
                {"date": "2026-01-04", "PX_LAST": "102.0"},
            ],
        )
    )

    audit = compare_bdh_adjustment_payloads(
        raw_payload=raw,
        split_payload=split,
        split_and_dividend_payload=split_and_dividend,
    )

    field = audit["securities"][0]["fields"][0]
    issues = field["issues"]

    assert issues == [
        {
            "date": "2026-01-01",
            "issue": "null_value",
            "policies": ["split"],
        },
        {
            "date": "2026-01-02",
            "issue": "missing_row",
            "policies": ["split_and_dividend"],
        },
        {
            "date": "2026-01-03",
            "issue": "missing_row",
            "policies": ["split"],
        },
    ]
    assert field["divergence_dates"] == ["2026-01-04"]
    assert field["divergences"][0]["impact"] == "unclassified"
    assert field["divergences"][0]["differences"] == {}


def test_compare_bdh_adjustment_payloads_accepts_dotnet_message_shape() -> None:
    raw = {
        "messages": [
            {
                "payload": {
                    "securityData": {
                        "security": "ABC US Equity",
                        "fieldData": [{"date": "2026-01-02T00:00:00.0000000", "PX_LAST": 200.0}],
                        "fieldExceptions": [],
                    }
                }
            }
        ]
    }
    split = {
        "messages": [
            {
                "payload": {
                    "securityData": {
                        "security": "ABC US Equity",
                        "fieldData": [{"date": "2026-01-02T00:00:00.0000000", "PX_LAST": 100.0}],
                        "fieldExceptions": [],
                    }
                }
            }
        ]
    }
    split_and_dividend = {
        "messages": [
            {
                "payload": {
                    "securityData": {
                        "security": "ABC US Equity",
                        "fieldData": [{"date": "2026-01-02T00:00:00.0000000", "PX_LAST": 100.0}],
                        "fieldExceptions": [],
                    }
                }
            }
        ]
    }

    audit = compare_bdh_adjustment_payloads(
        raw_payload=raw,
        split_payload=split,
        split_and_dividend_payload=split_and_dividend,
        fields=["PX_LAST"],
    )

    field = audit["securities"][0]["fields"][0]
    assert field["divergence_dates"] == ["2026-01-02"]
    assert field["divergences"][0]["impact"] == "split"


def test_compare_bdh_adjustment_payloads_marks_float_noise_low_confidence() -> None:
    raw = _payload(("ABC US Equity", [{"date": "2026-01-01", "PX_LAST": 100.0}]))
    split = _payload(("ABC US Equity", [{"date": "2026-01-01", "PX_LAST": 100.0000000001}]))
    split_and_dividend = _payload(("ABC US Equity", [{"date": "2026-01-01", "PX_LAST": 100.0000000002}]))

    audit = compare_bdh_adjustment_payloads(
        raw_payload=raw,
        split_payload=split,
        split_and_dividend_payload=split_and_dividend,
    )

    divergence = audit["securities"][0]["fields"][0]["divergences"][0]
    assert divergence["impact"] == "unclassified"
    assert divergence["impact_confidence"] == "low"
    assert divergence["difference_tolerances"]["raw_to_split"]["within_tolerance"] is True
    assert divergence["difference_tolerances"]["split_to_split_and_dividend"]["within_tolerance"] is True
    assert divergence["difference_tolerances"]["raw_to_split_and_dividend"]["within_tolerance"] is True


def test_compare_bdh_adjustment_payloads_estimates_split_ratio() -> None:
    raw = _payload(("ABC US Equity", [{"date": "2026-01-02", "PX_LAST": 300.0}]))
    split = _payload(("ABC US Equity", [{"date": "2026-01-02", "PX_LAST": 100.0}]))
    split_and_dividend = _payload(("ABC US Equity", [{"date": "2026-01-02", "PX_LAST": 100.0}]))

    audit = compare_bdh_adjustment_payloads(
        raw_payload=raw,
        split_payload=split,
        split_and_dividend_payload=split_and_dividend,
    )

    divergence = audit["securities"][0]["fields"][0]["divergences"][0]
    assert divergence["impact"] == "split"
    assert divergence["impact_confidence"] == "high"
    assert divergence["split_ratio_estimate"] == 3.0
    assert divergence["cash_adjustment_delta"] == 0.0


def test_compare_bdh_adjustment_payloads_reports_dividend_delta() -> None:
    raw = _payload(("ABC US Equity", [{"date": "2026-01-03", "PX_LAST": 100.0}]))
    split = _payload(("ABC US Equity", [{"date": "2026-01-03", "PX_LAST": 100.0}]))
    split_and_dividend = _payload(("ABC US Equity", [{"date": "2026-01-03", "PX_LAST": 98.75}]))

    audit = compare_bdh_adjustment_payloads(
        raw_payload=raw,
        split_payload=split,
        split_and_dividend_payload=split_and_dividend,
    )

    divergence = audit["securities"][0]["fields"][0]["divergences"][0]
    assert divergence["impact"] == "dividend"
    assert divergence["impact_confidence"] == "high"
    assert divergence["split_ratio_estimate"] is None
    assert divergence["cash_adjustment_delta"] == -1.25


def test_compare_bdh_adjustment_payloads_reports_split_ratio_and_dividend_delta_together() -> None:
    raw = _payload(("ABC US Equity", [{"date": "2026-01-04", "PX_LAST": 300.0}]))
    split = _payload(("ABC US Equity", [{"date": "2026-01-04", "PX_LAST": 150.0}]))
    split_and_dividend = _payload(("ABC US Equity", [{"date": "2026-01-04", "PX_LAST": 147.5}]))

    audit = compare_bdh_adjustment_payloads(
        raw_payload=raw,
        split_payload=split,
        split_and_dividend_payload=split_and_dividend,
    )

    divergence = audit["securities"][0]["fields"][0]["divergences"][0]
    assert divergence["impact"] == "split_and_dividend"
    assert divergence["impact_confidence"] == "high"
    assert divergence["split_ratio_estimate"] == 2.0
    assert divergence["cash_adjustment_delta"] == -2.5
