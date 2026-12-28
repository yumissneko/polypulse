"""Shock detection (rolling z-scores & jump triggers) and post-shock event study."""

from __future__ import annotations

import json
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from polypulse import config

EVENT_STUDY_OFFSETS_HOURS = (1, 6, 12, 24, 48, 72)


def detect_shocks(
    history_df: pd.DataFrame,
    min_jump: float = config.SHOCK_PROB_JUMP_THRESHOLD,
    min_zscore: float = config.SHOCK_ZSCORE_THRESHOLD,
    cooldown_hours: float = 12.0,
) -> pd.DataFrame:
    """Flag abnormal probability jumps with per-market cooldown deduplication."""
    if history_df.empty:
        return pd.DataFrame()

    df = history_df.sort_values(["market_id", "timestamp_unix"]).copy()
    df["delta"] = df.groupby("market_id")["price"].diff()

    # Rolling std of prior deltas (shifted by 1 to avoid look-ahead contamination).
    df["rolling_std"] = (
        df.groupby("market_id")["delta"]
        .transform(lambda s: s.shift(1).rolling(24, min_periods=6).std())
    )
    df["zscore"] = np.where(
        df["rolling_std"].notna() & (df["rolling_std"] > 1e-4),
        df["delta"] / df["rolling_std"],
        np.nan,
    )

    candidates = df[
        (df["delta"].abs() >= min_jump)
        | (df["zscore"].abs() >= min_zscore) & (df["delta"].abs() >= 0.03)
    ].copy()
    if candidates.empty:
        return candidates

    # Keep only the sharpest shock within each cooldown window per market.
    kept_idx: list[int] = []
    cooldown_sec = cooldown_hours * 3600
    for _, grp in candidates.groupby("market_id", sort=False):
        last_ts = -1e18
        for idx, row in grp.iterrows():
            ts = float(row["timestamp_unix"])
            if ts - last_ts >= cooldown_sec:
                kept_idx.append(idx)
                last_ts = ts

    shocks = candidates.loc[kept_idx].copy()
    shocks["direction"] = np.where(shocks["delta"] > 0, "UP", "DOWN")
    shocks["shock_id"] = shocks["market_id"].astype(str) + "_" + shocks["timestamp_unix"].astype(str)
    shocks["price_before"] = (shocks["price"] - shocks["delta"]).clip(0.0, 1.0)
    shocks["abs_delta"] = shocks["delta"].abs()
    return shocks.sort_values("timestamp_unix", ascending=False).reset_index(drop=True)


def run_event_study(
    history_df: pd.DataFrame,
    shocks_df: pd.DataFrame,
    offsets_hours: tuple[int, ...] = EVENT_STUDY_OFFSETS_HOURS,
) -> pd.DataFrame:
    """Measure signed post-shock drift (+continuation vs. -mean-reversion)."""
    if shocks_df.empty or history_df.empty:
        return pd.DataFrame()

    # Index prices per market for fast searchsorted lookups.
    market_series: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for mid, grp in history_df.sort_values("timestamp_unix").groupby("market_id", sort=False):
        market_series[str(mid)] = (
            grp["timestamp_unix"].to_numpy(dtype=np.int64),
            grp["price"].to_numpy(dtype=float),
        )

    records: list[dict[str, Any]] = []
    for row in shocks_df.itertuples(index=False):
        series = market_series.get(str(row.market_id))
        if series is None:
            continue
        ts_arr, px_arr = series
        t0 = int(row.timestamp_unix)
        p0 = float(row.price)
        sign = 1.0 if float(row.delta) > 0 else -1.0

        for h in offsets_hours:
            target = t0 + h * 3600
            pos = int(np.searchsorted(ts_arr, target, side="left"))
            if pos >= len(ts_arr):
                continue
            # Require observation within a reasonable tolerance window around target horizon.
            if abs(int(ts_arr[pos]) - target) > max(6 * 3600, h * 1800):
                continue
            signed_move = sign * (float(px_arr[pos]) - p0)
            records.append(
                {
                    "shock_id": str(row.shock_id),
                    "category": str(row.category),
                    "offset_hours": int(h),
                    "signed_post_move": signed_move,
                    "reverted": bool(signed_move < 0),
                }
            )

    if not records:
        return pd.DataFrame()

    raw_df = pd.DataFrame(records)
    summary = (
        raw_df.groupby("offset_hours", as_index=False)
        .agg(
            n_events=("signed_post_move", "count"),
            mean_signed_move=("signed_post_move", "mean"),
            std_signed_move=("signed_post_move", "std"),
            reversion_rate=("reverted", "mean"),
        )
        .sort_values("offset_hours")
    )
    se = summary["std_signed_move"].fillna(0.0) / np.sqrt(summary["n_events"].clip(lower=1))
    summary["ci_low"] = summary["mean_signed_move"] - 1.96 * se
    summary["ci_high"] = summary["mean_signed_move"] + 1.96 * se
    summary["interpretation"] = np.where(
        summary["mean_signed_move"] < -0.005,
        "mean_reversion",
        np.where(summary["mean_signed_move"] > 0.005, "continuation", "flat"),
    )
    return summary.round(
        {
            "mean_signed_move": 5,
            "std_signed_move": 5,
            "reversion_rate": 4,
            "ci_low": 5,
            "ci_high": 5,
        }
    )


def run_shock_analysis() -> dict[str, Any]:
    """Detect shocks across Polymarket history, save Parquet outputs, and summarize."""
    config.ensure_directories()
    con = duckdb.connect(str(config.DUCKDB_PATH), read_only=True)
    try:
        history_df = con.execute(
            """
            SELECT h.market_id, h.token_id, h.source, h.timestamp_unix, h.price_ts,
                   h.price, h.hours_to_resolution,
                   m.question, m.category, m.volume_usd, m.liquidity_usd, m.spread
            FROM fct_price_history h
            JOIN dim_markets m ON h.market_id = m.market_id
            WHERE m.is_binary
            """
        ).df()
    finally:
        con.close()

    shocks_df = detect_shocks(history_df)
    event_study_df = run_event_study(history_df, shocks_df)

    shocks_path = config.SUMMARIES_DIR / "shocks.parquet"
    study_path = config.SUMMARIES_DIR / "event_study.parquet"
    shocks_df.to_parquet(shocks_path, index=False, compression="zstd")
    event_study_df.to_parquet(study_path, index=False, compression="zstd")

    summary = {
        "total_shocks": int(len(shocks_df)),
        "active_shocks": int((shocks_df["source"] == "active").sum()) if not shocks_df.empty else 0,
        "resolved_shocks": int((shocks_df["source"] == "resolved").sum()) if not shocks_df.empty else 0,
        "shocks_by_category": (
            shocks_df["category"].value_counts().to_dict() if not shocks_df.empty else {}
        ),
        "event_study": event_study_df.to_dict(orient="records") if not event_study_df.empty else [],
    }
    meta_path = config.SUMMARIES_DIR / "shock_summary.json"
    meta_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print(
        f"Saved {len(shocks_df):,} shocks -> {shocks_path} "
        f"(active={summary['active_shocks']}, resolved={summary['resolved_shocks']})"
    )
    print(f"Saved event study ({len(event_study_df)} horizons) -> {study_path}")
    return summary


if __name__ == "__main__":
    run_shock_analysis()
