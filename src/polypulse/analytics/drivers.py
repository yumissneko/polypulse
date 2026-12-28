"""Automated shock-driver attribution, news headline fetcher, and optional LLM narrator.

Architecture:
1. Deterministic rule-based classifier (always runs, $0, zero hallucination).
2. Free Google News RSS headline lookup using auto-extracted market keywords.
3. Optional grounded summary via GEMINI_API_KEY (falls back cleanly to rule template).
"""

from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote_plus

import pandas as pd
import requests

from polypulse import config

STOPWORDS = {
    "will", "the", "this", "that", "what", "when", "where", "before", "after",
    "above", "below", "between", "from", "with", "over", "under", "more", "than",
    "into", "during", "have", "been", "does", "win", "hit", "reach", "end",
    "yes", "no", "2024", "2025", "2026", "2027", "january", "february", "march",
    "april", "may", "june", "july", "august", "september", "october", "november",
    "december", "by", "in", "on", "of", "to", "for", "at", "and", "or", "a", "an",
}


def extract_search_query(question: str, max_terms: int = 5) -> str:
    """Turn a market question into a concise news search query."""
    cleaned = re.sub(r"[^A-Za-z0-9$\s\-]", " ", question)
    tokens = [t for t in cleaned.split() if len(t) > 2 and t.lower() not in STOPWORDS]
    return " ".join(tokens[:max_terms]) or question[:40]


def fetch_news_headlines(query: str, max_items: int = 3) -> list[dict[str, str]]:
    """Fetch matching headlines from free Google News RSS (returns [] on failure)."""
    url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": config.USER_AGENT},
            timeout=10,
        )
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
    except (requests.RequestException, ET.ParseError):
        return []

    headlines: list[dict[str, str]] = []
    for item in root.findall("./channel/item")[:max_items]:
        title = item.findtext("title") or ""
        link = item.findtext("link") or ""
        pub_date = item.findtext("pubDate") or ""
        if title:
            headlines.append({"title": title, "link": link, "published": pub_date})
    return headlines


def classify_driver(shock: dict[str, Any], headlines: list[dict[str, str]]) -> tuple[str, str]:
    """Deterministically tag the primary likely driver of a probability shock."""
    hours_left = shock.get("hours_to_resolution")
    liquidity = float(shock.get("liquidity_usd") or 0.0)
    spread = shock.get("spread")
    category = str(shock.get("category") or "news")
    delta_pp = float(shock.get("delta") or 0.0) * 100.0
    direction = "up" if delta_pp > 0 else "down"

    if hours_left is not None and pd.notna(hours_left) and 0 <= float(hours_left) <= 48:
        return (
            "EXPIRY_CONVERGENCE",
            f"Moved {delta_pp:+.1f} pp within 48h of resolution ({float(hours_left):.0f}h left), "
            "consistent with late-stage certainty pricing.",
        )

    if (spread is not None and pd.notna(spread) and float(spread) >= 0.05) or (
        0 < liquidity < 10_000
    ):
        spread_str = f"{float(spread):.3f}" if (spread is not None and pd.notna(spread)) else "n/a"
        return (
            "THIN_LIQUIDITY",
            f"Sharp {delta_pp:+.1f} pp move on thin liquidity (${liquidity:,.0f}, spread {spread_str}); "
            "moderate flow can move implied odds disproportionately.",
        )

    if category in {"crypto", "finance"} and abs(delta_pp) >= 8:
        return (
            "CROSS_MARKET_MOVE",
            f"Probability repriced {delta_pp:+.1f} pp in a {category} market; verify concurrent "
            "spot-price momentum in the overlay tab.",
        )

    if headlines:
        return (
            "NEWS_CATALYST",
            f"Repriced {direction} {abs(delta_pp):.1f} pp alongside active news coverage "
            f"({len(headlines)} recent headline(s) matched).",
        )

    return (
        "UNEXPLAINED_FLOW",
        f"Repriced {delta_pp:+.1f} pp without an obvious matched headline or thin-book trigger.",
    )


def maybe_llm_narrate(
    shock: dict[str, Any],
    driver_tag: str,
    rule_summary: str,
    headlines: list[dict[str, str]],
) -> tuple[str, str]:
    """Optionally polish explanation with Gemini free tier when GEMINI_API_KEY is set.

    Returns (text, source) where source is 'gemini' or 'rule_based'.
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return rule_summary, "rule_based"

    headline_block = "\n".join(f"- {h['title']}" for h in headlines) or "- None matched"
    prompt = (
        "Write a concise, neutral 2-sentence explanation of a Polymarket probability move "
        "using ONLY the facts below. Do not speculate or invent catalysts.\n"
        f"Market: {shock['question']}\n"
        f"Move: {float(shock['price_before']) * 100:.1f}% -> {float(shock['price']) * 100:.1f}% "
        f"({float(shock['delta']) * 100:+.1f} pp)\n"
        f"Driver tag: {driver_tag}\n"
        f"Rule assessment: {rule_summary}\n"
        f"Headlines:\n{headline_block}\n"
    )
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.0-flash:generateContent?key={api_key}"
    )
    try:
        resp = requests.post(
            url,
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        if text:
            return text, "gemini"
    except (requests.RequestException, KeyError, IndexError, TypeError):
        pass
    return rule_summary, "rule_based"


def run_driver_attribution(max_shocks: int = 12, fetch_rss: bool = True) -> dict[str, Any]:
    """Attribute top recent active shocks with cached explanations and news links."""
    config.ensure_directories()
    shocks_path = config.SUMMARIES_DIR / "shocks.parquet"
    if not shocks_path.exists():
        raise FileNotFoundError("shocks.parquet missing. Run shocks analysis first.")

    shocks_df = pd.read_parquet(shocks_path)
    cache_path = config.SUMMARIES_DIR / "driver_explanations.json"
    cache: dict[str, dict[str, Any]] = {}
    if cache_path.exists():
        existing = json.loads(cache_path.read_text(encoding="utf-8"))
        for item in existing.get("items", []):
            cache[item["shock_id"]] = item

    # Prefer recent active shocks (highest relevance to live users).
    active_shocks = shocks_df[shocks_df["source"] == "active"].copy()
    targets = active_shocks if not active_shocks.empty else shocks_df
    targets = targets.sort_values(["abs_delta", "timestamp_unix"], ascending=[False, False]).head(
        max_shocks
    )

    items: list[dict[str, Any]] = []
    for row in targets.to_dict(orient="records"):
        sid = str(row["shock_id"])
        if sid in cache:
            items.append(cache[sid])
            continue

        query = extract_search_query(str(row["question"]))
        headlines = fetch_news_headlines(query) if fetch_rss else []
        driver_tag, rule_summary = classify_driver(row, headlines)
        explanation, narrator = maybe_llm_narrate(row, driver_tag, rule_summary, headlines)

        items.append(
            {
                "shock_id": sid,
                "market_id": str(row["market_id"]),
                "question": str(row["question"]),
                "category": str(row["category"]),
                "source": str(row["source"]),
                "timestamp_utc": datetime.fromtimestamp(
                    int(row["timestamp_unix"]), tz=timezone.utc
                ).isoformat(),
                "price_before": round(float(row["price_before"]), 4),
                "price_after": round(float(row["price"]), 4),
                "delta_pp": round(float(row["delta"]) * 100.0, 2),
                "volume_usd": round(float(row.get("volume_usd") or 0.0), 2),
                "liquidity_usd": round(float(row.get("liquidity_usd") or 0.0), 2),
                "driver_tag": driver_tag,
                "explanation": explanation,
                "narrator": narrator,
                "search_query": query,
                "headlines": headlines,
            }
        )

    payload = {
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "items": items,
        "driver_counts": pd.Series([i["driver_tag"] for i in items]).value_counts().to_dict()
        if items
        else {},
    }
    cache_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Saved {len(items)} driver attributions -> {cache_path}")
    return payload


if __name__ == "__main__":
    run_driver_attribution()
