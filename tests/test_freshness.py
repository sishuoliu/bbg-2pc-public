import json

from bbg2pc.freshness import freshness_policy, freshness_policy_for_request


def test_realtime_subscription_is_not_cacheable():
    policy = freshness_policy("subscribe", semantic_type="realtime_stream")

    assert policy["cacheable"] is False
    assert policy["max_age_seconds"] == 0
    assert policy["policy"] == "no_cache_realtime"
    assert policy["volatile_fields"] == []
    assert policy["caveats"]


def test_schema_requests_have_long_lived_cache_policy():
    policy = freshness_policy("bbg_capabilities", semantic_type="schema")

    assert policy["cacheable"] is True
    assert policy["max_age_seconds"] >= 7 * 24 * 60 * 60
    assert policy["policy"] == "long_lived_metadata"
    assert "schema" in policy["reason"].lower()


def test_bdp_price_fields_are_volatile_reference_data():
    policy = freshness_policy("bbg_bdp", fields=["PX_LAST", "NAME"])

    assert policy["cacheable"] is True
    assert policy["max_age_seconds"] <= 60
    assert policy["policy"] == "volatile_reference"
    assert policy["volatile_fields"] == ["PX_LAST"]
    assert "price" in policy["reason"].lower()


def test_bdp_static_fields_have_longer_reference_policy():
    policy = freshness_policy("bdp", fields=["NAME", "ID_ISIN"])

    assert policy["cacheable"] is True
    assert policy["max_age_seconds"] >= 24 * 60 * 60
    assert policy["policy"] == "static_reference"
    assert policy["volatile_fields"] == []


def test_bdh_recent_dates_are_shorter_lived_than_old_history():
    recent = freshness_policy_for_request(
        {
            "operation": "bbg_bdh",
            "fields": ["PX_LAST"],
            "start_date": "2026-04-20",
            "end_date": "2026-04-29",
        }
    )
    old = freshness_policy_for_request(
        {
            "operation": "bbg_bdh",
            "fields": ["PX_LAST"],
            "start_date": "2020-01-01",
            "end_date": "2020-12-31",
        }
    )

    assert recent["cacheable"] is True
    assert old["cacheable"] is True
    assert recent["max_age_seconds"] < old["max_age_seconds"]
    assert recent["policy"] == "recent_history"
    assert old["policy"] == "historical_archive"


def test_policy_is_json_serializable():
    policy = freshness_policy_for_request(
        {
            "operation": "bbg_bds",
            "semantic_type": "dividend_history",
            "fields": ("DVD_HIST_ALL",),
        }
    )

    json.dumps(policy)


def test_unknown_operation_uses_conservative_fallback():
    policy = freshness_policy("some_new_operation")

    assert policy["cacheable"] is True
    assert policy["max_age_seconds"] <= 5 * 60
    assert policy["policy"] == "conservative_default"
    assert "unknown" in policy["reason"].lower()
