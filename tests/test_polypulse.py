"""Unit and invariant tests for PolyPulse ingestion, analytics, and driver attribution."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from polypulse.analytics.calibration import (
    brier_score,
    build_reliability_table,
    gini_coefficient,
    log_loss,
)
from polypulse.analytics.drivers import classify_driver, extract_search_query
from polypulse.analytics.shocks import detect_shocks
from polypulse.fetch_quotes import parse_json_list
from polypulse.storage import infer_category, normalize_market_record


def test_parse_json_list_handles_string_and_list() -> None:
    assert parse_json_list('["Yes", "No"]') == ["Yes", "No"]
    assert parse_json_list(["123", "456"]) == ["123", "456"]
    assert parse_json_list(None) == []
    assert parse_json_list("") == []


def test_infer_category_classification() -> None:
    assert infer_category({"question": "Will Bitcoin hit $150k?"}) == "crypto"
    assert infer_category({"question": "Will Arsenal win the Premier League?"}) == "sports"
    assert infer_category({"question": "Will the Federal Reserve cut rates?"}) == "finance"
    assert infer_category({"question": "Will OpenAI release GPT-5?"}) == "tech"
    assert infer_category({"question": "Will Google have the best AI model?"}) == "tech"
    assert infer_category({"question": "Will Donald Trump win the election?"}) == "politics"


def test_normalize_market_record_resolves_binary() -> None:
    raw = {
        "id": "42",
        "question": "Will BTC hit $100k?",
        "outcomes": '["Yes", "No"]',
        "outcomePrices": '["1", "0"]',
        "clobTokenIds": '["tok_a", "tok_b"]',
        "closed": True,
        "active": False,
        "volumeNum": 12345.6,
    }
    row = normalize_market_record(raw, "2026-12-28T00:00:00+00:00")
    assert row["market_id"] == "42"
    assert row["is_binary"] is True
    assert row["resolved_outcome"] == 1
    assert row["category"] == "crypto"


def test_gini_and_brier_known_values() -> None:
    assert gini_coefficient(np.array([10.0, 10.0, 10.0, 10.0])) == pytest.approx(0.0, abs=1e-6)
    assert gini_coefficient(np.array([0.0, 0.0, 0.0, 100.0])) == pytest.approx(0.75, abs=1e-6)
    # Perfect forecast => Brier 0.0; coin flip on deterministic => 0.25
    assert brier_score([1.0, 0.0, 1.0], [1, 0, 1]) == pytest.approx(0.0)
    assert brier_score([0.5, 0.5], [1, 0]) == pytest.approx(0.25)
    assert log_loss([0.9, 0.1], [1, 0]) < log_loss([0.5, 0.5], [1, 0])


def test_reliability_table_bins_sum_to_n() -> None:
    probs = np.array([0.05, 0.15, 0.52, 0.55, 0.88, 0.95])
    outcomes = np.array([0, 0, 1, 0, 1, 1])
    table = build_reliability_table(probs, outcomes, n_bins=10)
    assert sum(row["count"] for row in table) == len(probs)
    assert all(0.0 <= row["actual_rate"] <= 1.0 for row in table)


def test_detect_shocks_flags_jump_and_applies_cooldown() -> None:
    ts = [1_700_000_000 + i * 3600 for i in range(40)]
    prices = [0.50] * 20 + [0.65, 0.78] + [0.78] * 18
    df = pd.DataFrame(
        {
            "market_id": ["m1"] * 40,
            "timestamp_unix": ts,
            "price": prices,
            "category": ["crypto"] * 40,
            "question": ["Test?"] * 40,
        }
    )
    shocks = detect_shocks(df, min_jump=0.08, cooldown_hours=12.0)
    # Two consecutive 1h jumps should collapse into 1 shock due to 12h cooldown.
    assert len(shocks) == 1
    assert shocks.iloc[0]["direction"] == "UP"


def test_driver_classifier_and_query_extraction() -> None:
    q = extract_search_query("Will the Federal Reserve cut interest rates in 2026?")
    assert "Federal" in q and "Reserve" in q and "Will" not in q

    tag_thin, _ = classify_driver(
        {"delta": 0.12, "liquidity_usd": 2000, "spread": 0.08, "category": "news"},
        [],
    )
    assert tag_thin == "THIN_LIQUIDITY"

    tag_exp, _ = classify_driver(
        {"delta": 0.15, "hours_to_resolution": 10, "liquidity_usd": 50000, "category": "politics"},
        [],
    )
    assert tag_exp == "EXPIRY_CONVERGENCE"

    tag_news, _ = classify_driver(
        {"delta": 0.10, "liquidity_usd": 100000, "spread": 0.01, "category": "politics"},
        [{"title": "Breaking update", "link": "https://example.com", "published": ""}],
    )
    assert tag_news == "NEWS_CATALYST"
