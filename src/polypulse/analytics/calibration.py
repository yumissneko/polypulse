"""Market structure, liquidity efficiency, calibration, and longshot-bias analytics."""

from __future__ import annotations

import json
from typing import Any

import duckdb
import numpy as np
import pandas as pd
from scipy import stats

from polypulse import config

HORIZONS_HOURS: tuple[tuple[str, int], ...] = (
    ("30d", 30 * 24),
    ("7d", 7 * 24),
    ("24h", 24),
    ("6h", 6),
)


def gini_coefficient(values: np.ndarray) -> float:
    """Compute Gini coefficient in [0, 1] for non-negative values."""
    arr = np.asarray(values, dtype=float)
    arr = arr[np.isfinite(arr) & (arr >= 0)]
    if arr.size == 0 or arr.sum() == 0:
        return 0.0
    sorted_arr = np.sort(arr)
    n = sorted_arr.size
    index = np.arange(1, n + 1)
    return float((2 * np.sum(index * sorted_arr) / (n * np.sum(sorted_arr))) - (n + 1) / n)


def brier_score(probs: np.ndarray, outcomes: np.ndarray) -> float:
    p = np.asarray(probs, dtype=float)
    y = np.asarray(outcomes, dtype=float)
    return float(np.mean((p - y) ** 2))


def log_loss(probs: np.ndarray, outcomes: np.ndarray, eps: float = 1e-6) -> float:
    p = np.clip(np.asarray(probs, dtype=float), eps, 1.0 - eps)
    y = np.asarray(outcomes, dtype=float)
    return float(-np.mean(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))


def _bootstrap_mean_ci(
    values: np.ndarray,
    n_boot: int = config.BOOTSTRAP_SAMPLES,
    seed: int = 42,
) -> tuple[float, float]:
    arr = np.asarray(values, dtype=float)
    if arr.size < 2:
        val = float(arr[0]) if arr.size == 1 else float("nan")
        return val, val
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, arr.size, size=(n_boot, arr.size))
    means = arr[idx].mean(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def build_reliability_table(
    probs: np.ndarray,
    outcomes: np.ndarray,
    n_bins: int = config.CALIBRATION_BINS,
) -> list[dict[str, Any]]:
    """Bin probabilities and compute observed frequency with bootstrap 95% CIs."""
    p = np.asarray(probs, dtype=float)
    y = np.asarray(outcomes, dtype=float)
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    rows: list[dict[str, Any]] = []

    for i in range(n_bins):
        lo, hi = edges[i], edges[i + 1]
        mask = (p >= lo) & (p <= hi if i == n_bins - 1 else p < hi)
        if not mask.any():
            continue
        p_bin = p[mask]
        y_bin = y[mask]
        ci_lo, ci_hi = _bootstrap_mean_ci(y_bin, n_boot=min(500, config.BOOTSTRAP_SAMPLES), seed=42 + i)
        rows.append(
            {
                "bin_label": f"{int(lo * 100)}–{int(hi * 100)}%",
                "bin_mid": round(float((lo + hi) / 2), 3),
                "mean_pred": round(float(p_bin.mean()), 4),
                "actual_rate": round(float(y_bin.mean()), 4),
                "ci_low": round(ci_lo, 4),
                "ci_high": round(ci_hi, 4),
                "bias": round(float(y_bin.mean() - p_bin.mean()), 4),
                "count": int(mask.sum()),
            }
        )
    return rows


def _extract_horizon_forecasts(con: duckdb.DuckDBPyConnection, target_hours: int) -> pd.DataFrame:
    """Pick each resolved market's last price observed at or before target_hours to resolution."""
    query = """
        WITH candidates AS (
            SELECT
                h.market_id,
                m.question,
                m.category,
                m.volume_usd,
                m.volume_tier,
                m.resolved_outcome,
                h.price,
                h.hours_to_resolution,
                ROW_NUMBER() OVER (
                    PARTITION BY h.market_id
                    ORDER BY h.hours_to_resolution ASC
                ) AS rn
            FROM fct_price_history h
            JOIN dim_markets m ON h.market_id = m.market_id
            WHERE h.source = 'resolved'
              AND m.is_binary
              AND m.resolved_outcome IN (0, 1)
              AND h.hours_to_resolution >= ?
              AND h.hours_to_resolution <= ?
        )
        SELECT market_id, question, category, volume_usd, volume_tier,
               resolved_outcome, price, hours_to_resolution
        FROM candidates
        WHERE rn = 1
    """
    # Allow reasonable lookback window so markets with coarse resolution aren't dropped.
    max_lookback = max(target_hours * 4, target_hours + 72)
    return con.execute(query, [float(target_hours), float(max_lookback)]).df()


def analyze_structure_and_liquidity(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """Compute Pareto/Gini volume concentration and spread-vs-volume efficiency."""
    markets = con.execute(
        """
        SELECT market_id, category, active, closed, volume_usd, volume_24h_usd,
               liquidity_usd, price_0, spread
        FROM dim_markets
        """
    ).df()
    quotes = con.execute(
        """
        SELECT q.market_id, q.spread, q.midpoint, q.total_depth_usd,
               m.category, m.volume_usd, m.volume_24h_usd
        FROM fct_quotes q
        JOIN dim_markets m ON q.market_id = m.market_id
        WHERE q.spread IS NOT NULL AND q.spread >= 0
        """
    ).df()

    vols = np.sort(markets["volume_usd"].to_numpy(dtype=float))[::-1]
    total_vol = float(vols.sum()) or 1.0
    top_10pct_n = max(1, int(np.ceil(len(vols) * 0.10)))
    top_10pct_share = float(vols[:top_10pct_n].sum() / total_vol)

    markets["is_open"] = markets["active"].astype(bool) & ~markets["closed"].astype(bool)
    cat_rows = (
        markets.groupby("category", as_index=False)
        .agg(
            markets=("market_id", "count"),
            active=("is_open", "sum"),
            total_volume_usd=("volume_usd", "sum"),
            median_volume_usd=("volume_usd", "median"),
        )
        .sort_values("total_volume_usd", ascending=False)
    )
    cat_rows["volume_share"] = (cat_rows["total_volume_usd"] / total_vol).round(4)

    # Spread vs. log10(volume_usd) efficiency correlation
    spread_corr: dict[str, Any] = {"n_quotes": int(len(quotes))}
    if len(quotes) >= 5:
        log_vol = np.log10(np.clip(quotes["volume_usd"].to_numpy(dtype=float), 1.0, None))
        spreads = quotes["spread"].to_numpy(dtype=float)
        r, pval = stats.spearmanr(log_vol, spreads)
        spread_corr.update(
            {
                "median_spread": round(float(np.median(spreads)), 5),
                "mean_spread": round(float(np.mean(spreads)), 5),
                "median_depth_usd": round(float(quotes["total_depth_usd"].median()), 2),
                "spearman_r_logvol_vs_spread": round(float(r), 4) if np.isfinite(r) else None,
                "p_value": round(float(pval), 6) if np.isfinite(pval) else None,
            }
        )

    return {
        "total_markets": int(len(markets)),
        "total_volume_usd": round(total_vol, 2),
        "volume_gini": round(gini_coefficient(vols), 4),
        "top_10pct_volume_share": round(top_10pct_share, 4),
        "category_breakdown": cat_rows.to_dict(orient="records"),
        "liquidity_efficiency": spread_corr,
    }


def _summarize_slice(df: pd.DataFrame) -> dict[str, Any]:
    probs = df["price"].to_numpy(dtype=float)
    outcomes = df["resolved_outcome"].to_numpy(dtype=float)
    bs = brier_score(probs, outcomes)
    ll = log_loss(probs, outcomes)
    base_rate = float(outcomes.mean())
    base_bs = brier_score(np.full_like(outcomes, base_rate), outcomes)
    bs_ci_lo, bs_ci_hi = _bootstrap_mean_ci((probs - outcomes) ** 2, n_boot=500, seed=101)
    return {
        "n_markets": int(len(df)),
        "brier": round(bs, 4),
        "brier_ci_low": round(bs_ci_lo, 4),
        "brier_ci_high": round(bs_ci_hi, 4),
        "baseline_brier": round(base_bs, 4),
        "brier_skill_score": round(1.0 - bs / base_bs, 4) if base_bs > 0 else 0.0,
        "log_loss": round(ll, 4),
        "mean_pred": round(float(probs.mean()), 4),
        "base_rate": round(base_rate, 4),
    }


def run_calibration_analysis() -> dict[str, Any]:
    """Compute structure, liquidity, horizon calibration, and favorite-longshot bias."""
    config.ensure_directories()
    con = duckdb.connect(str(config.DUCKDB_PATH), read_only=True)
    try:
        structure = analyze_structure_and_liquidity(con)

        horizon_results: dict[str, Any] = {}
        primary_df = pd.DataFrame()
        for label, hours in HORIZONS_HOURS:
            hdf = _extract_horizon_forecasts(con, hours)
            if hdf.empty:
                continue
            horizon_results[label] = {
                **_summarize_slice(hdf),
                "reliability": build_reliability_table(
                    hdf["price"].to_numpy(), hdf["resolved_outcome"].to_numpy()
                ),
            }
            if label == "7d":
                primary_df = hdf

        # Fallback if 7d slice is smaller than another horizon
        if primary_df.empty and horizon_results:
            best_label = max(horizon_results, key=lambda k: horizon_results[k]["n_markets"])
            target_h = dict(HORIZONS_HOURS)[best_label]
            primary_df = _extract_horizon_forecasts(con, target_h)
            primary_horizon = best_label
        else:
            primary_horizon = "7d"

        by_category: list[dict[str, Any]] = []
        by_volume_tier: list[dict[str, Any]] = []
        longshot_bias: dict[str, Any] = {}
        resolved_samples: list[dict[str, Any]] = []

        if not primary_df.empty:
            for cat, grp in primary_df.groupby("category"):
                if len(grp) >= 3:
                    by_category.append({"category": str(cat), **_summarize_slice(grp)})
            by_category.sort(key=lambda r: r["brier"])

            for tier, grp in primary_df.groupby("volume_tier"):
                if len(grp) >= 3:
                    by_volume_tier.append({"volume_tier": str(tier), **_summarize_slice(grp)})
            by_volume_tier.sort(key=lambda r: r["volume_tier"])

            # Favorite-longshot bias check: compare low (<0.20) vs high (>0.80) implied odds
            longshots = primary_df[primary_df["price"] <= 0.20]
            favorites = primary_df[primary_df["price"] >= 0.80]
            longshot_bias = {
                "horizon": primary_horizon,
                "longshots_n": int(len(longshots)),
                "longshots_mean_pred": (
                    round(float(longshots["price"].mean()), 4) if len(longshots) else None
                ),
                "longshots_actual_rate": (
                    round(float(longshots["resolved_outcome"].mean()), 4)
                    if len(longshots)
                    else None
                ),
                "favorites_n": int(len(favorites)),
                "favorites_mean_pred": (
                    round(float(favorites["price"].mean()), 4) if len(favorites) else None
                ),
                "favorites_actual_rate": (
                    round(float(favorites["resolved_outcome"].mean()), 4)
                    if len(favorites)
                    else None
                ),
            }

            primary_df = primary_df.copy()
            primary_df["sq_error"] = (primary_df["price"] - primary_df["resolved_outcome"]) ** 2
            resolved_samples = (
                primary_df.sort_values("sq_error", ascending=False)
                .head(20)[
                    ["market_id", "question", "category", "price", "resolved_outcome", "sq_error", "volume_usd"]
                ]
                .round({"price": 4, "sq_error": 4, "volume_usd": 2})
                .to_dict(orient="records")
            )
    finally:
        con.close()

    summary = {
        "structure": structure,
        "primary_horizon": primary_horizon,
        "horizons": horizon_results,
        "by_category": by_category,
        "by_volume_tier": by_volume_tier,
        "favorite_longshot_bias": longshot_bias,
        "biggest_misses": resolved_samples,
    }
    out_path = config.SUMMARIES_DIR / "calibration_summary.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"Saved calibration summary -> {out_path}")
    if primary_horizon in horizon_results:
        h = horizon_results[primary_horizon]
        print(
            f"  [{primary_horizon}] n={h['n_markets']} | Brier={h['brier']:.4f} "
            f"(baseline={h['baseline_brier']:.4f}, skill={h['brier_skill_score']:+.3f}) | "
            f"LogLoss={h['log_loss']:.4f}"
        )
    print(
        f"  Structure: {structure['total_markets']} markets | "
        f"Gini={structure['volume_gini']:.3f} | "
        f"Top10% share={structure['top_10pct_volume_share']:.1%}"
    )
    return summary


if __name__ == "__main__":
    run_calibration_analysis()
