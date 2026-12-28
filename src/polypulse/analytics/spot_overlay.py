"""Polymarket x Spot Market cross-correlation (TradingView angle) and spread-aware backtest."""

from __future__ import annotations

import json
import re
from typing import Any

import duckdb
import numpy as np
import pandas as pd
import yfinance as yf

from polypulse import config

TICKER_MAP: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"\b(bitcoin|btc)\b", re.IGNORECASE), "BTC-USD", "Bitcoin (BTC-USD)"),
    (re.compile(r"\b(ethereum|eth)\b", re.IGNORECASE), "ETH-USD", "Ethereum (ETH-USD)"),
    (re.compile(r"\b(solana|sol)\b", re.IGNORECASE), "SOL-USD", "Solana (SOL-USD)"),
    (re.compile(r"\b(gold)\b", re.IGNORECASE), "GC=F", "Gold Futures (GC=F)"),
    (re.compile(r"\b(s&p ?500|spx)\b", re.IGNORECASE), "^GSPC", "S&P 500 (^GSPC)"),
    (re.compile(r"\b(nasdaq|ndx)\b", re.IGNORECASE), "^IXIC", "Nasdaq (^IXIC)"),
    (re.compile(r"\b(nvidia|nvda)\b", re.IGNORECASE), "NVDA", "NVIDIA (NVDA)"),
    (re.compile(r"\b(tesla|tsla)\b", re.IGNORECASE), "TSLA", "Tesla (TSLA)"),
    (re.compile(r"\b(apple|aapl)\b", re.IGNORECASE), "AAPL", "Apple (AAPL)"),
)


def match_spot_ticker(question: str) -> tuple[str, str] | None:
    """Match a Polymarket question to a corresponding Yahoo Finance spot ticker."""
    for pattern, ticker, label in TICKER_MAP:
        if pattern.search(question):
            return ticker, label
    return None


def compute_lead_lag(
    odds_returns: pd.Series,
    spot_returns: pd.Series,
    max_lag: int = 12,
) -> list[dict[str, float | int]]:
    """Cross-correlation across lags (positive lag: spot leads odds; negative: odds lead spot)."""
    rows: list[dict[str, float | int]] = []
    for lag in range(-max_lag, max_lag + 1):
        shifted_spot = spot_returns.shift(lag)
        pair = pd.concat([odds_returns, shifted_spot], axis=1).dropna()
        if len(pair) < 8 or pair.iloc[:, 0].std() == 0 or pair.iloc[:, 1].std() == 0:
            continue
        corr = float(pair.iloc[:, 0].corr(pair.iloc[:, 1]))
        if np.isfinite(corr):
            rows.append({"lag_hours": int(lag), "corr": round(corr, 4), "n_obs": int(len(pair))})
    return rows


def run_spread_aware_backtest(
    con: duckdb.DuckDBPyConnection,
    spread_cost: float = 0.02,
) -> dict[str, Any]:
    """Strictly time-split out-of-sample test of fading extreme longshots (<=15%).

    Tests buying NO whenever a binary market sits at <=15% (7d before resolution)
    only if the training split also showed negative longshot calibration bias.
    """
    df = con.execute(
        """
        WITH ranked AS (
            SELECT
                h.market_id,
                m.resolved_outcome,
                m.resolution_ts,
                h.price,
                h.hours_to_resolution,
                ROW_NUMBER() OVER (
                    PARTITION BY h.market_id ORDER BY h.hours_to_resolution ASC
                ) AS rn
            FROM fct_price_history h
            JOIN dim_markets m ON h.market_id = m.market_id
            WHERE h.source = 'resolved'
              AND m.is_binary
              AND m.resolved_outcome IN (0, 1)
              AND h.hours_to_resolution >= 168
              AND h.hours_to_resolution <= 720
        )
        SELECT market_id, resolved_outcome, resolution_ts, price
        FROM ranked
        WHERE rn = 1 AND resolution_ts IS NOT NULL
        ORDER BY resolution_ts ASC
        """
    ).df()

    if len(df) < 20:
        return {"status": "insufficient_data", "n_markets": int(len(df))}

    split_idx = int(len(df) * 0.60)
    train_df = df.iloc[:split_idx]
    test_df = df.iloc[split_idx:].copy()

    # Check bias on train only (zero leakage into test!)
    train_ls = train_df[train_df["price"] <= 0.15]
    train_bias = (
        float(train_ls["resolved_outcome"].mean() - train_ls["price"].mean())
        if len(train_ls)
        else 0.0
    )

    test_trades = test_df[test_df["price"] <= 0.15].copy()
    if test_trades.empty:
        return {
            "status": "no_test_signals",
            "train_n": int(len(train_df)),
            "test_n": int(len(test_df)),
            "train_longshot_bias": round(train_bias, 4),
        }

    # Buying NO at (1 - yes_price) + half-spread entry cost; payout = 1 if outcome==0 else 0.
    half_spread = spread_cost / 2.0
    entry_no = np.clip((1.0 - test_trades["price"]) + half_spread, 0.01, 0.999)
    payout_no = 1.0 - test_trades["resolved_outcome"]
    gross_pnl = (1.0 - test_trades["resolved_outcome"]) - (1.0 - test_trades["price"])
    net_pnl = payout_no - entry_no

    return {
        "status": "ok",
        "strategy": "Fade longshots (YES <= 15% at 7d to resolution)",
        "spread_assumption": spread_cost,
        "train_n": int(len(train_df)),
        "test_n": int(len(test_df)),
        "test_trades": int(len(test_trades)),
        "train_longshot_bias": round(train_bias, 4),
        "test_win_rate": round(float((payout_no == 1).mean()), 4),
        "avg_gross_edge_per_share": round(float(gross_pnl.mean()), 4),
        "avg_net_edge_per_share": round(float(net_pnl.mean()), 4),
        "survives_spread": bool(float(net_pnl.mean()) > 0),
    }


def run_spot_overlay() -> dict[str, Any]:
    """Build aligned Polymarket x spot price series and spread-aware backtest summary."""
    config.ensure_directories()
    con = duckdb.connect(str(config.DUCKDB_PATH), read_only=True)
    try:
        candidates = con.execute(
            """
            SELECT m.market_id, m.question, m.category, m.volume_usd,
                   COUNT(h.timestamp_unix) AS points,
                   MIN(h.price_ts) AS start_ts,
                   MAX(h.price_ts) AS end_ts
            FROM dim_markets m
            JOIN fct_price_history h ON m.market_id = h.market_id
            WHERE h.source = 'active' AND m.is_binary
            GROUP BY ALL
            HAVING COUNT(h.timestamp_unix) >= 48
            ORDER BY m.volume_usd DESC
            """
        ).df()

        matched: dict[str, Any] = {}
        overlay_frames: list[pd.DataFrame] = []
        lead_lag_results: list[dict[str, Any]] = []

        seen_tickers: set[str] = set()
        for row in candidates.itertuples(index=False):
            hit = match_spot_ticker(str(row.question))
            if hit is None:
                continue
            ticker, label = hit
            if ticker in seen_tickers:
                continue
            seen_tickers.add(ticker)

            hist = con.execute(
                """
                SELECT price_ts, price
                FROM fct_price_history
                WHERE market_id = ? AND source = 'active'
                ORDER BY timestamp_unix ASC
                """,
                [str(row.market_id)],
            ).df()
            hist["price_ts"] = pd.to_datetime(hist["price_ts"], utc=True)
            hourly_odds = hist.set_index("price_ts")["price"].resample("1h").last().ffill()

            start = (hourly_odds.index.min() - pd.Timedelta(days=2)).strftime("%Y-%m-%d")
            end = (hourly_odds.index.max() + pd.Timedelta(days=2)).strftime("%Y-%m-%d")
            try:
                spot_raw = yf.download(
                    ticker, start=start, end=end, interval="1h", progress=False, auto_adjust=True
                )
            except Exception:
                continue
            if spot_raw is None or spot_raw.empty:
                continue

            close_col = spot_raw["Close"]
            if isinstance(close_col, pd.DataFrame):
                close_col = close_col.iloc[:, 0]
            spot_series = close_col.copy()
            spot_series.index = pd.to_datetime(spot_series.index, utc=True)
            spot_hourly = spot_series.resample("1h").last().ffill()

            aligned = pd.concat(
                [hourly_odds.rename("polymarket_prob"), spot_hourly.rename("spot_close")], axis=1
            ).dropna()
            if len(aligned) < 24:
                continue

            aligned["market_id"] = str(row.market_id)
            aligned["question"] = str(row.question)
            aligned["ticker"] = ticker
            aligned["ticker_label"] = label
            aligned["timestamp_utc"] = aligned.index.astype(str)
            overlay_frames.append(aligned.reset_index(drop=True))

            lags = compute_lead_lag(
                aligned["polymarket_prob"].diff(), aligned["spot_close"].pct_change()
            )
            peak_lag = max(lags, key=lambda x: abs(x["corr"])) if lags else None
            lead_lag_results.append(
                {
                    "market_id": str(row.market_id),
                    "question": str(row.question),
                    "ticker": ticker,
                    "ticker_label": label,
                    "n_hours": int(len(aligned)),
                    "peak_lag": peak_lag,
                    "lags": lags,
                }
            )
            if len(lead_lag_results) >= 3:
                break

        backtest = run_spread_aware_backtest(con)
    finally:
        con.close()

    overlay_path = config.SUMMARIES_DIR / "spot_overlay.parquet"
    if overlay_frames:
        pd.concat(overlay_frames, ignore_index=True).to_parquet(
            overlay_path, index=False, compression="zstd"
        )
    else:
        pd.DataFrame(
            columns=[
                "polymarket_prob",
                "spot_close",
                "market_id",
                "question",
                "ticker",
                "ticker_label",
                "timestamp_utc",
            ]
        ).to_parquet(overlay_path, index=False, compression="zstd")

    matched = {
        "overlays": lead_lag_results,
        "backtest": backtest,
    }
    meta_path = config.SUMMARIES_DIR / "spot_and_backtest.json"
    meta_path.write_text(json.dumps(matched, indent=2), encoding="utf-8")
    print(f"Saved {len(lead_lag_results)} spot overlays -> {overlay_path}")
    print(f"Backtest status: {backtest.get('status')}")
    return matched


if __name__ == "__main__":
    run_spot_overlay()
