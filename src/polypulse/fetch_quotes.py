"""Fetch live order-book quotes (bid, ask, midpoint, spread, depth) from Polymarket CLOB API."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from polypulse import config, http_client

BOOK_URL = f"{config.CLOB_API_BASE}/book"


def parse_json_list(raw: Any) -> list[str]:
    """Decode Gamma fields like clobTokenIds that arrive as JSON-encoded strings."""
    if isinstance(raw, list):
        return [str(item) for item in raw]
    if isinstance(raw, str) and raw.strip():
        decoded = json.loads(raw)
        if isinstance(decoded, list):
            return [str(item) for item in decoded]
    return []


def fetch_orderbook(token_id: str, session=None) -> dict[str, Any]:
    """Fetch the live order book for one outcome token."""
    return http_client.get_json(BOOK_URL, params={"token_id": token_id}, session=session)


def summarize_quote(market_id: str, token_id: str, book: dict[str, Any]) -> dict[str, Any]:
    """Extract best bid/ask, midpoint, spread, and top-level USD depth."""
    bids = book.get("bids") or []
    asks = book.get("asks") or []

    best_bid = max((float(b["price"]) for b in bids), default=None)
    best_ask = min((float(a["price"]) for a in asks), default=None)

    bid_depth_usd = sum(float(b["price"]) * float(b["size"]) for b in bids)
    ask_depth_usd = sum(float(a["price"]) * float(a["size"]) for a in asks)

    midpoint = (best_bid + best_ask) / 2 if (best_bid is not None and best_ask is not None) else None
    spread = (best_ask - best_bid) if (best_bid is not None and best_ask is not None) else None

    return {
        "market_id": str(market_id),
        "token_id": token_id,
        "snapshot_ts": datetime.now(timezone.utc).isoformat(),
        "best_bid": best_bid,
        "best_ask": best_ask,
        "midpoint": round(midpoint, 6) if midpoint is not None else None,
        "spread": round(spread, 6) if spread is not None else None,
        "bid_depth_usd": round(bid_depth_usd, 2),
        "ask_depth_usd": round(ask_depth_usd, 2),
        "bid_levels": len(bids),
        "ask_levels": len(asks),
    }


def _latest_active_file() -> Path:
    files = sorted(config.RAW_DATA_DIR.glob("markets_active_*.json"))
    if not files:
        raise FileNotFoundError("No markets_active_*.json found. Run fetch_markets first.")
    return files[-1]


def main() -> None:
    markets = json.loads(_latest_active_file().read_text(encoding="utf-8"))
    quotes: list[dict[str, Any]] = []

    session = http_client.build_session()
    try:
        for market in markets[:10]:
            token_ids = parse_json_list(market.get("clobTokenIds"))
            if not token_ids:
                continue
            yes_token = token_ids[0]
            book = fetch_orderbook(yes_token, session=session)
            quotes.append(summarize_quote(market["id"], yes_token, book))
    finally:
        session.close()

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = config.RAW_DATA_DIR / f"quotes_{timestamp}.json"
    out_path.write_text(json.dumps(quotes, indent=2), encoding="utf-8")

    print(f"Saved {len(quotes)} quotes -> {out_path}")
    for q in quotes[:3]:
        print(
            f"  market={q['market_id']} | bid={q['best_bid']} ask={q['best_ask']} "
            f"| spread={q['spread']} | bid_depth=${q['bid_depth_usd']:,.0f}"
        )


if __name__ == "__main__":
    main()
