"""End-to-end idempotent Polymarket ingestion into compact Parquet snapshots.

Designed to run both locally (for a richer initial backfill) and on a scheduled
GitHub Actions cron job (via --quick or custom limits).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import requests

from polypulse import config, http_client
from polypulse.fetch_history import fetch_token_history
from polypulse.fetch_markets import fetch_markets
from polypulse.fetch_quotes import fetch_orderbook, summarize_quote
from polypulse.storage import normalize_market_record, upsert_parquet, write_manifest


def fetch_paginated_markets(
    *,
    active: bool,
    closed: bool,
    total_limit: int,
    page_size: int = config.DEFAULT_PAGE_SIZE,
    session=None,
) -> list[dict[str, Any]]:
    """Fetch multiple pages of Gamma markets ordered by volume descending."""
    collected: list[dict[str, Any]] = []
    offset = 0
    while len(collected) < total_limit:
        batch_limit = min(page_size, total_limit - len(collected))
        page = fetch_markets(
            active=active,
            closed=closed,
            limit=batch_limit,
            offset=offset,
            session=session,
        )
        if not page:
            break
        collected.extend(page)
        if len(page) < batch_limit:
            break
        offset += len(page)
    return collected


def _filter_target_markets(df: pd.DataFrame, max_markets: int, active_mode: bool) -> pd.DataFrame:
    """Select balanced, binary, high-volume markets across categories for quotes/history."""
    subset = df[df["is_binary"] & df["token_0"].notna()].copy()
    if active_mode:
        # Prefer competitive markets (away from 0%/100%) alongside high-volume anchors.
        subset = subset[subset["volume_usd"] >= config.MIN_VOLUME_USD].copy()
        subset["competitive"] = subset["price_0"].between(0.03, 0.97)
        subset = subset.sort_values(
            ["competitive", "volume_24h_usd", "volume_usd"], ascending=[False, False, False]
        )
    else:
        subset = subset[
            subset["resolved_outcome"].isin([0, 1]) & (subset["volume_usd"] >= config.MIN_VOLUME_USD)
        ].sort_values("volume_usd", ascending=False)

    # Round-robin across categories so Sports/Crypto/Finance/Tech/News are all represented.
    picked_parts: list[pd.DataFrame] = []
    per_cat = max(1, max_markets // max(1, subset["category"].nunique()))
    for _, grp in subset.groupby("category", sort=False):
        picked_parts.append(grp.head(per_cat))
    picked = pd.concat(picked_parts, ignore_index=True) if picked_parts else subset.head(0)

    if len(picked) < max_markets:
        remaining = subset[~subset["market_id"].isin(picked["market_id"])]
        picked = pd.concat([picked, remaining.head(max_markets - len(picked))], ignore_index=True)
    return picked.head(max_markets).reset_index(drop=True)


def run_ingestion(
    *,
    active_limit: int = 400,
    resolved_limit: int = 600,
    quote_limit: int = 120,
    active_history_limit: int = 60,
    resolved_history_limit: int = 180,
    active_interval: str = "1m",
    resolved_interval: str = "max",
) -> dict[str, Any]:
    """Fetch, normalize, deduplicate, and save markets, quotes, and price history."""
    config.ensure_directories()
    snapshot_ts = datetime.now(timezone.utc).isoformat()
    snapshot_date = snapshot_ts[:10]

    session = http_client.build_session()
    try:
        print(f"[1/4] Fetching active ({active_limit}) & resolved ({resolved_limit}) markets...")
        raw_active = fetch_paginated_markets(
            active=True, closed=False, total_limit=active_limit, session=session
        )
        raw_resolved = fetch_paginated_markets(
            active=False, closed=True, total_limit=resolved_limit, session=session
        )

        # Deduplicate raw records by market id before normalizing.
        raw_by_id: dict[str, dict[str, Any]] = {}
        for rec in raw_resolved + raw_active:
            mid = str(rec.get("id", ""))
            if mid:
                raw_by_id[mid] = rec

        market_rows = [normalize_market_record(m, snapshot_ts) for m in raw_by_id.values()]
        markets_df = pd.DataFrame(market_rows)

        markets_path = config.SNAPSHOTS_DIR / "markets.parquet"
        all_markets_df = upsert_parquet(
            markets_df,
            markets_path,
            subset_keys=["market_id"],
            sort_by=["market_id"],
        )
        open_count = int((all_markets_df["active"] & ~all_markets_df["closed"]).sum())
        print(
            f"      Saved {len(all_markets_df):,} unique markets "
            f"(open={open_count:,}, "
            f"resolved_binary={int(all_markets_df['resolved_outcome'].notna().sum()):,})"
        )

        active_df = markets_df[markets_df["active"] & ~markets_df["closed"]].copy()
        resolved_df = markets_df[markets_df["closed"] & markets_df["resolved_outcome"].notna()].copy()

        # [2/4] Live CLOB order-book quotes
        print(f"[2/4] Fetching live CLOB quotes for up to {quote_limit} active markets...")
        quote_targets = _filter_target_markets(active_df, quote_limit, active_mode=True)
        quote_rows: list[dict[str, Any]] = []
        quote_skipped = 0
        for row in quote_targets.itertuples(index=False):
            try:
                book = fetch_orderbook(str(row.token_0), session=session)
            except requests.RequestException:
                quote_skipped += 1
                continue
            q = summarize_quote(str(row.market_id), str(row.token_0), str(row.outcome_0 or "Yes"), book)
            q["snapshot_date"] = snapshot_date
            quote_rows.append(q)

        quotes_path = config.SNAPSHOTS_DIR / "quotes.parquet"
        quotes_df = pd.DataFrame(quote_rows)
        all_quotes_df = upsert_parquet(
            quotes_df,
            quotes_path,
            subset_keys=["market_id", "snapshot_date"],
            sort_by=["snapshot_date", "market_id"],
        )
        print(f"      Saved {len(all_quotes_df):,} quote rows (new={len(quote_rows)}, skipped={quote_skipped})")

        # [3/4] Active price history
        print(f"[3/4] Fetching active history ({active_interval}) for {active_history_limit} markets...")
        history_rows: list[dict[str, Any]] = []
        active_hist_targets = _filter_target_markets(active_df, active_history_limit, active_mode=True)
        active_hist_skipped = 0
        for row in active_hist_targets.itertuples(index=False):
            try:
                points = fetch_token_history(str(row.token_0), interval=active_interval, session=session)
            except (requests.RequestException, ValueError):
                active_hist_skipped += 1
                continue
            for pt in points:
                price = float(pt["price"])
                if not (0.0 <= price <= 1.0):
                    continue
                history_rows.append(
                    {
                        "market_id": str(row.market_id),
                        "token_id": str(row.token_0),
                        "source": "active",
                        "timestamp_unix": int(pt["timestamp"]),
                        "price": price,
                        "resolution_seconds": int(pt.get("resolution_seconds", 0)),
                    }
                )

        # [4/4] Resolved price history (skip markets we already backfilled completely)
        history_path = config.SNAPSHOTS_DIR / "price_history.parquet"
        already_resolved: set[str] = set()
        if history_path.exists():
            existing_hist = pd.read_parquet(history_path, columns=["market_id", "source"])
            already_resolved = set(
                existing_hist.loc[existing_hist["source"] == "resolved", "market_id"].astype(str)
            )

        res_candidates = resolved_df[~resolved_df["market_id"].isin(already_resolved)]
        resolved_hist_targets = _filter_target_markets(
            res_candidates, resolved_history_limit, active_mode=False
        )
        print(
            f"[4/4] Fetching resolved history ({resolved_interval}) for "
            f"{len(resolved_hist_targets)} new markets (already cached: {len(already_resolved)})..."
        )
        resolved_hist_skipped = 0
        for row in resolved_hist_targets.itertuples(index=False):
            try:
                points = fetch_token_history(str(row.token_0), interval=resolved_interval, session=session)
            except (requests.RequestException, ValueError):
                resolved_hist_skipped += 1
                continue
            for pt in points:
                price = float(pt["price"])
                if not (0.0 <= price <= 1.0):
                    continue
                history_rows.append(
                    {
                        "market_id": str(row.market_id),
                        "token_id": str(row.token_0),
                        "source": "resolved",
                        "timestamp_unix": int(pt["timestamp"]),
                        "price": price,
                        "resolution_seconds": int(pt.get("resolution_seconds", 0)),
                    }
                )

        all_history_df = upsert_parquet(
            pd.DataFrame(history_rows),
            history_path,
            subset_keys=["market_id", "timestamp_unix"],
            sort_by=["market_id", "timestamp_unix"],
        )
        print(
            f"      Saved {len(all_history_df):,} history rows "
            f"(new={len(history_rows):,}, skipped_active={active_hist_skipped}, "
            f"skipped_resolved={resolved_hist_skipped})"
        )
    finally:
        session.close()

    # Record snapshot integrity manifest
    manifest_path = write_manifest(
        config.SNAPSHOTS_DIR,
        [markets_path, quotes_path, history_path],
        extra={
            "last_run_utc": snapshot_ts,
            "categories": all_markets_df["category"].value_counts().to_dict(),
        },
    )
    print(f"\nManifest updated -> {manifest_path}")
    return {
        "markets": len(all_markets_df),
        "quotes": len(all_quotes_df),
        "history_rows": len(all_history_df),
        "manifest": str(manifest_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run idempotent Polymarket snapshot ingestion.")
    parser.add_argument("--active-limit", type=int, default=400)
    parser.add_argument("--resolved-limit", type=int, default=600)
    parser.add_argument("--quote-limit", type=int, default=120)
    parser.add_argument("--active-history-limit", type=int, default=60)
    parser.add_argument("--resolved-history-limit", type=int, default=180)
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Compact limits suited for frequent GitHub Actions cron runs.",
    )
    args = parser.parse_args()

    if args.quick:
        run_ingestion(
            active_limit=250,
            resolved_limit=250,
            quote_limit=80,
            active_history_limit=40,
            resolved_history_limit=40,
            active_interval="1w",
        )
    else:
        run_ingestion(
            active_limit=args.active_limit,
            resolved_limit=args.resolved_limit,
            quote_limit=args.quote_limit,
            active_history_limit=args.active_history_limit,
            resolved_history_limit=args.resolved_history_limit,
        )


if __name__ == "__main__":
    main()
