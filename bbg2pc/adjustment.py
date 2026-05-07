from __future__ import annotations

from typing import Any


HISTORICAL_ADJUSTMENT_ALIASES: dict[str, str] = {
    "none": "raw",
    "raw": "raw",
    "unadjusted": "raw",
    "split": "split",
    "split_adjusted": "split",
    "split-adjusted": "split",
    "split_and_dividend": "split_and_dividend",
    "split+dividend": "split_and_dividend",
    "split_dividend": "split_and_dividend",
    "all": "split_and_dividend",
    "adjusted": "split_and_dividend",
    "terminal": "terminal_default",
    "terminal_default": "terminal_default",
    "dpdf": "terminal_default",
}


def normalize_historical_adjustment(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower().replace(" ", "_")
    if not text:
        return None
    normalized = HISTORICAL_ADJUSTMENT_ALIASES.get(text)
    if normalized is None:
        allowed = ", ".join(sorted(set(HISTORICAL_ADJUSTMENT_ALIASES.values())))
        raise ValueError(f"adjustment must be one of: {allowed}.")
    return normalized


def historical_adjustment_flags(value: Any) -> dict[str, bool]:
    normalized = normalize_historical_adjustment(value)
    if normalized is None:
        return {}
    if normalized == "raw":
        return {
            "adjustmentNormal": False,
            "adjustmentAbnormal": False,
            "adjustmentSplit": False,
            "adjustmentFollowDPDF": False,
        }
    if normalized == "split":
        return {
            "adjustmentNormal": False,
            "adjustmentAbnormal": False,
            "adjustmentSplit": True,
            "adjustmentFollowDPDF": False,
        }
    if normalized == "split_and_dividend":
        return {
            "adjustmentNormal": True,
            "adjustmentAbnormal": True,
            "adjustmentSplit": True,
            "adjustmentFollowDPDF": False,
        }
    if normalized == "terminal_default":
        return {"adjustmentFollowDPDF": True}
    raise AssertionError(f"unhandled adjustment policy: {normalized}")
