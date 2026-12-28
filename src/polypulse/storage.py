"""Normalized, idempotent Parquet storage and manifest helpers."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from polypulse import config
from polypulse.fetch_quotes import parse_json_list

# Ordered keyword rules used as a clean fallback when Gamma omits an explicit category.
_CATEGORY_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "sports",
        re.compile(
            r"\b(nba|nfl|mlb|nhl|fifa|uefa|premier league|champions league|la liga|serie a|"
            r"world cup|super bowl|stanley cup|ipl|cricket|f1|formula 1|tennis|wimbledon|"
            r"ufc|boxing|mvp|playoffs?|finals|win the \d{4}.*(cup|league|title|bowl)|"
            r"fc\b|united\b|arsenal|liverpool|chelsea|barcelona|real madrid|lakers|celtics|"
            r"chiefs|eagles|yankees|dodgers|djokovic|alcaraz)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "crypto",
        re.compile(
            r"\b(bitcoin|btc|ethereum|eth|solana|sol|xrp|ripple|doge|dogecoin|cardano|"
            r"crypto|memecoin|binance|coinbase|stablecoin|usdc|usdt|defi|nft|halving|"
            r"altcoin|microstrategy|etf.*btc|satoshi|onchain|blockchain)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "tech",
        re.compile(
            r"\b(openai|chatgpt|gpt-?\d|anthropic|claude|gemini|deepseek|llama|mistral|"
            r"ai\b|agi\b|artificial intelligence|llm|best .*model|release.*model|spacex|"
            r"starship|mars|nasa|iphone|semiconductor|chip|quantum|robotics|autonomous|"
            r"waymo|tiktok|twitter|x\.com|youtube|netflix|software|app store)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "finance",
        re.compile(
            r"\b(fed|federal reserve|fomc|interest rate|rate cut|rate hike|bps|inflation|cpi|"
            r"gdp|recession|s&p ?500|nasdaq|dow jones|nvidia|nvda|apple|aapl|tesla|tsla|"
            r"microsoft|msft|amazon|amzn|google|googl|meta|earnings|ipo|stock|stocks|bond|"
            r"treasury|yield|gold|oil|wti|brent|eur/usd|usd/|tariff|market cap|bank)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "politics",
        re.compile(
            r"\b(trump|biden|harris|obama|election|president|presidential|senate|house|"
            r"congress|democrat|republican|gop|primary|nominee|governor|mayor|parliament|"
            r"prime minister|putin|zelensky|xi jinping|macron|starmer|modi|nato|iran|israel|"
            r"ukraine|russia|china|taiwan|ceasefire|invade|war|treaty|supreme court|bill|"
            r"shutdown|impeach|deport|border|sanctions|cabinet|epstein)\b",
            re.IGNORECASE,
        ),
    ),
)


def infer_category(market: dict[str, Any]) -> str:
    """Assign a normalized category using Gamma metadata first, then keyword fallback."""
    explicit = market.get("category")
    if isinstance(explicit, str) and explicit.strip():
        lowered = explicit.strip().lower()
        for target in config.TARGET_CATEGORIES:
            if target in lowered:
                return target
        if "sport" in lowered or "basketball" in lowered or "soccer" in lowered:
            return "sports"
        if "pop" in lowered or "culture" in lowered or "entertainment" in lowered:
            return "news"
        if "politic" in lowered or "geopolit" in lowered:
            return "politics"
        if "econ" in lowered or "business" in lowered or "market" in lowered:
            return "finance"

    events = market.get("events") or []
    event_title = events[0].get("title", "") if events and isinstance(events[0], dict) else ""
    text = f"{market.get('question', '')} {event_title} {market.get('slug', '')}"
    for category, pattern in _CATEGORY_RULES:
        if pattern.search(text):
            return category
    return "news"


def _safe_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_outcome_price(market: dict[str, Any], index: int) -> float | None:
    prices = parse_json_list(market.get("outcomePrices"))
    if len(prices) <= index:
        return None
    return _safe_float(prices[index])


def normalize_market_record(market: dict[str, Any], snapshot_ts: str) -> dict[str, Any]:
    """Flatten one raw Gamma market dict into a consistent warehouse row."""
    outcomes = parse_json_list(market.get("outcomes"))
    token_ids = parse_json_list(market.get("clobTokenIds"))
    events = market.get("events") or []
    event = events[0] if events and isinstance(events[0], dict) else {}

    yes_price = _parse_outcome_price(market, 0)
    no_price = _parse_outcome_price(market, 1)

    closed = bool(market.get("closed", False))
    active = bool(market.get("active", False))
    resolved_binary: int | None = None
    if closed and yes_price is not None and no_price is not None:
        if yes_price >= 0.99 and no_price <= 0.01:
            resolved_binary = 1
        elif yes_price <= 0.01 and no_price >= 0.99:
            resolved_binary = 0

    best_bid = _safe_float(market.get("bestBid"))
    best_ask = _safe_float(market.get("bestAsk"))
    spread = (
        round(best_ask - best_bid, 6)
        if (best_bid is not None and best_ask is not None and best_ask >= best_bid)
        else None
    )

    return {
        "market_id": str(market.get("id", "")),
        "condition_id": str(market.get("conditionId") or ""),
        "event_id": str(event.get("id") or ""),
        "event_title": str(event.get("title") or ""),
        "slug": str(market.get("slug") or ""),
        "question": str(market.get("question") or ""),
        "category": infer_category(market),
        "active": active,
        "closed": closed,
        "archived": bool(market.get("archived", False)),
        "is_binary": len(outcomes) == 2,
        "outcome_0": outcomes[0] if len(outcomes) > 0 else None,
        "outcome_1": outcomes[1] if len(outcomes) > 1 else None,
        "token_0": token_ids[0] if len(token_ids) > 0 else None,
        "token_1": token_ids[1] if len(token_ids) > 1 else None,
        "price_0": yes_price,
        "price_1": no_price,
        "resolved_outcome": resolved_binary,
        "volume_usd": _safe_float(market.get("volumeNum")) or 0.0,
        "volume_24h_usd": _safe_float(market.get("volume24hr")) or 0.0,
        "liquidity_usd": _safe_float(market.get("liquidityNum")) or 0.0,
        "best_bid": best_bid,
        "best_ask": best_ask,
        "spread": spread,
        "start_date": market.get("startDate") or market.get("createdAt"),
        "end_date": market.get("endDate"),
        "closed_time": market.get("closedTime"),
        "snapshot_ts": snapshot_ts,
    }


def upsert_parquet(
    new_df: pd.DataFrame,
    path: Path,
    subset_keys: list[str],
    sort_by: list[str] | None = None,
) -> pd.DataFrame:
    """Append new_df into an existing Parquet file idempotently (dedup on subset_keys)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if new_df.empty and path.exists():
        return pd.read_parquet(path)

    if path.exists():
        existing_df = pd.read_parquet(path)
        combined = pd.concat([existing_df, new_df], ignore_index=True)
    else:
        combined = new_df.copy()

    combined = combined.drop_duplicates(subset=subset_keys, keep="last")
    if sort_by:
        combined = combined.sort_values(sort_by).reset_index(drop=True)
    else:
        combined = combined.reset_index(drop=True)

    tmp_path = path.with_suffix(".parquet.tmp")
    combined.to_parquet(tmp_path, index=False, compression="zstd")
    tmp_path.replace(path)
    return combined


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_manifest(snapshot_dir: Path, files: list[Path], extra: dict[str, Any] | None = None) -> Path:
    """Record row counts, byte sizes, and SHA-256 digests for snapshot Parquet files."""
    entries = []
    for path in files:
        if not path.exists():
            continue
        df = pd.read_parquet(path)
        entries.append(
            {
                "filename": path.name,
                "rows": int(len(df)),
                "columns": list(df.columns),
                "bytes": int(path.stat().st_size),
                "sha256": file_sha256(path),
            }
        )
    payload = {
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "files": entries,
        **(extra or {}),
    }
    manifest_path = snapshot_dir / "manifest.json"
    manifest_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return manifest_path
