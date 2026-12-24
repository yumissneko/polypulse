"""Fetch active and resolved market metadata from Polymarket's Gamma API."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from polypulse import config, http_client

MARKETS_URL = f"{config.GAMMA_API_BASE}/markets"


def fetch_markets(
    *,
    active: bool,
    closed: bool,
    limit: int = config.DEFAULT_PAGE_SIZE,
    offset: int = 0,
    session=None,
) -> list[dict[str, Any]]:
    """Request one page of markets sorted by highest volume first."""
    params = {
        "active": str(active).lower(),
        "closed": str(closed).lower(),
        "order": "volumeNum",
        "ascending": "false",
        "limit": limit,
        "offset": offset,
    }
    payload = http_client.get_json(MARKETS_URL, params=params, session=session)
    if not isinstance(payload, list):
        raise ValueError(f"Expected list response from Gamma API, got {type(payload).__name__}")
    return payload


def save_raw_json(records: list[dict[str, Any]], label: str) -> Path:
    """Save raw API records to data/raw/<label>_<timestamp>.json."""
    config.ensure_directories()
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = config.RAW_DATA_DIR / f"{label}_{timestamp}.json"
    out_path.write_text(json.dumps(records, indent=2), encoding="utf-8")
    return out_path


def _summarize(label: str, records: list[dict[str, Any]]) -> None:
    print(f"\n{label}: {len(records)} markets")
    if not records:
        return
    sample = records[0]
    print(f"  Sample keys ({len(sample)}): {sorted(sample.keys())[:12]} ...")
    print(f"  question      : {sample.get('question')}")
    print(f"  volumeNum     : {sample.get('volumeNum')}")
    print(f"  liquidityNum  : {sample.get('liquidityNum')}")
    print(f"  outcomes      : {sample.get('outcomes')}")
    print(f"  outcomePrices : {sample.get('outcomePrices')}")
    print(f"  clobTokenIds  : {sample.get('clobTokenIds')}")
    print(f"  endDate       : {sample.get('endDate')}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch active and resolved Polymarket markets.")
    parser.add_argument("--limit", type=int, default=25, help="Markets per bucket (default: 25).")
    args = parser.parse_args()

    session = http_client.build_session()
    try:
        active = fetch_markets(active=True, closed=False, limit=args.limit, session=session)
        resolved = fetch_markets(active=False, closed=True, limit=args.limit, session=session)
    finally:
        session.close()

    active_path = save_raw_json(active, "markets_active")
    resolved_path = save_raw_json(resolved, "markets_resolved")
    print(f"Saved active   -> {active_path}")
    print(f"Saved resolved -> {resolved_path}")
    _summarize("Active", active)
    _summarize("Resolved", resolved)


if __name__ == "__main__":
    main()
