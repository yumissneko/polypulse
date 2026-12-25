"""Fetch historical probability time series from Polymarket Data API v2."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from polypulse import config, http_client
from polypulse.fetch_quotes import parse_json_list

HISTORY_URL = f"{config.DATA_API_BASE}/v2/prices-history"


def fetch_token_history(
    token_id: str,
    interval: str = "max",
    session=None,
) -> list[dict[str, Any]]:
    """Request historical price points for one outcome token.

    Returns rows like {"timestamp": 1704412800, "price": 0.5, "resolution_seconds": 43200}.
    """
    payload = http_client.get_json(
        HISTORY_URL,
        params={"token_id": token_id, "interval": interval},
        session=session,
    )
    points = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(points, list):
        raise ValueError(f"Unexpected prices-history response shape for token {token_id}")
    return points


def _latest_file(prefix: str) -> Path:
    files = sorted(config.RAW_DATA_DIR.glob(f"{prefix}_*.json"))
    if not files:
        raise FileNotFoundError(f"No {prefix}_*.json found. Run fetch_markets first.")
    return files[-1]


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch Polymarket price history into data/raw/.")
    parser.add_argument(
        "--source",
        choices=("active", "resolved"),
        default="resolved",
        help="Which market snapshot to fetch history for (default: resolved).",
    )
    parser.add_argument("--limit", type=int, default=10, help="Number of markets (default: 10).")
    parser.add_argument("--interval", default="max", help="API interval: e.g. 1d, 1w, 1m, max.")
    args = parser.parse_args()

    markets = json.loads(_latest_file(f"markets_{args.source}").read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    skipped = 0

    session = http_client.build_session()
    try:
        for market in markets[: args.limit]:
            token_ids = parse_json_list(market.get("clobTokenIds"))
            outcomes = parse_json_list(market.get("outcomes"))
            if not token_ids:
                continue
            token_id = token_ids[0]
            outcome_label = outcomes[0] if outcomes else "unknown"
            try:
                points = fetch_token_history(token_id, interval=args.interval, session=session)
            except (requests.RequestException, ValueError) as exc:
                print(f"  [skip] market={market.get('id')} ({exc})")
                skipped += 1
                continue

            for pt in points:
                rows.append(
                    {
                        "market_id": str(market["id"]),
                        "token_id": token_id,
                        "outcome_label": outcome_label,
                        "source": args.source,
                        "timestamp_unix": int(pt["timestamp"]),
                        "price": float(pt["price"]),
                        "resolution_seconds": int(pt.get("resolution_seconds", 0)),
                    }
                )
    finally:
        session.close()

    config.ensure_directories()
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = config.RAW_DATA_DIR / f"history_{args.source}_{timestamp}.json"
    out_path.write_text(json.dumps(rows), encoding="utf-8")

    print(f"Saved {len(rows):,} history points (skipped {skipped} markets) -> {out_path}")
    if rows:
        first_ts = datetime.fromtimestamp(min(r["timestamp_unix"] for r in rows), tz=timezone.utc)
        last_ts = datetime.fromtimestamp(max(r["timestamp_unix"] for r in rows), tz=timezone.utc)
        print(f"  time span: {first_ts.isoformat()} -> {last_ts.isoformat()}")


if __name__ == "__main__":
    main()
