from decimal import Decimal

import pytest

from agensh_factory.telemetry import record, usage_report

COUNTERS = {
    "input_tokens": 1000000,
    "cached_input_tokens": 300000,
    "cache_creation_input_tokens": 100000,
    "output_tokens": 100000,
    "reasoning_tokens": 70000,
}


def add(db, version="release-1", effective_at=100, currency="USD", **kwargs):
    from agensh_factory.pricing import publish

    return publish(
        db,
        provider="proxy",
        model="sample",
        version=version,
        effective_at=effective_at,
        currency=currency,
        **{**dict(input_rate="2", read_rate="0.5", write_rate="3", output_rate="6"), **kwargs},
    )


def test_rates_are_effective_dated_frozen_and_currency_specific(client, project):
    pid = project["id"]
    with client.app.state.sessions.begin() as db:

        def put(key, ts, model="sample"):
            record(db, pid, key, {"model": model, "ts": ts, "usage": COUNTERS})

        put("before", 120)
        assert usage_report(db, pid)["cost"] is None
        add(db)
        put("older-than-catalog", 90)
        put("priced", 120)
        report = usage_report(db, pid)
        assert report["cost"]["priced"] == 1
        [estimate] = report["cost"]["estimates"]
        # Uncached input 600k*2, read 300k*0.5, write 100k*3 and output 100k*6 per million.
        assert Decimal(estimate["amount"]) == Decimal("2.25") and estimate["version"] == "release-1"
        add(db, version="release-2", effective_at=110, currency="VND", input_rate="60000")
        put("other", 120)
        put("missing-model", 120, "unknown")
        put("one-more", 105)
        assert usage_report(db, pid)["budget_tokens"] == 6600000
    result = client.get("/api/projects/" + pid + "/usage").json()
    assert result["cost"]["priced"] == 3 and result["cost"]["unpriced"] == 3
    assert {row["currency"]: Decimal(row["amount"]) for row in result["cost"]["estimates"]} == {
        "USD": Decimal("4.50"),
        "VND": Decimal("36001.05"),
    }


def test_reject_conflicting_versions_negative_and_nonfinite_rates(client):
    with client.app.state.sessions.begin() as db:
        add(db)
        for params in (
            {"input_rate": "-1"},
            {"read_rate": "0.00000009"},
            {"output_rate": "NaN"},
            {"write_rate": "Infinity"},
            {"currency": "BAD!"},
            {"version": "release-2"},
            {"effective_at": 101},
        ):
            with pytest.raises(ValueError):
                add(db, **params)


def test_missing_cache_details_only_block_prices_that_depend_on_them(client, project):
    pid = project["id"]
    with client.app.state.sessions.begin() as db:
        add(db)
        totals = {"input_tokens": 1000000, "output_tokens": 100000}
        for key, detail in (
            ("unset", {}),
            ("read", {"cached_input_tokens": 0}),
            ("write", {"cache_creation_input_tokens": 0}),
        ):
            record(db, pid, key, {"model": "sample", "ts": 120, "usage": {**totals, **detail}})
        assert usage_report(db, pid)["cost"] is None
        record(
            db,
            pid,
            "explicit",
            {
                "model": "sample",
                "ts": 120,
                "usage": {
                    **totals,
                    "cached_input_tokens": 0,
                    "cache_creation_input_tokens": 0,
                },
            },
        )
        add(db, version="uniform", effective_at=150, read_rate="2", write_rate="2")
        record(db, pid, "same-rates", {"model": "sample", "ts": 200, "usage": totals})
        result = usage_report(db, pid)
        assert result["budget_tokens"] == 5500000
        assert result["cost"]["priced"] == 2 and result["cost"]["unpriced"] == 3
        assert [estimate["amount"] for estimate in result["cost"]["estimates"]] == ["2.6", "2.6"]
