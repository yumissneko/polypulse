"""Run the full PolyPulse analytics rebuild from existing Parquet snapshots."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

from polypulse import config
from polypulse.analytics.calibration import run_calibration_analysis
from polypulse.analytics.drivers import run_driver_attribution
from polypulse.analytics.shocks import run_shock_analysis
from polypulse.analytics.spot_overlay import run_spot_overlay
from polypulse.warehouse import build_warehouse


def write_daily_brief(cal: dict, shocks: dict, drivers: dict, spot: dict) -> None:
    """Build a deterministic daily brief JSON for the dashboard and README."""
    horizon = cal.get("primary_horizon", "7d")
    h_data = cal.get("horizons", {}).get(horizon, {})
    top_shock = drivers.get("items", [{}])[0] if drivers.get("items") else {}
    bt = spot.get("backtest", {})

    bullets = []
    if h_data:
        bullets.append(
            f"Crowd calibration ({horizon} out, n={h_data['n_markets']}): "
            f"Brier {h_data['brier']:.4f} vs {h_data['baseline_brier']:.4f} base-rate baseline "
            f"(skill {h_data['brier_skill_score']:+.3f})."
        )
    if top_shock:
        bullets.append(
            f"Top recent shock: \"{top_shock['question']}\" moved {top_shock['delta_pp']:+.1f} pp "
            f"({top_shock['driver_tag']})."
        )
    bullets.append(
        f"Tracked {shocks['total_shocks']:,} abnormal probability shocks across active and resolved history."
    )
    if bt.get("status") == "ok":
        verdict = "survives" if bt["survives_spread"] else "does not survive"
        bullets.append(
            f"Spread-aware longshot fade ({bt['test_trades']} OOS trades, {bt['spread_assumption']*100:.1f}¢ spread) "
            f"{verdict} costs (net {bt['avg_net_edge_per_share']:+.4f}/share)."
        )

    brief = {
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "bullets": bullets,
    }
    out = config.SUMMARIES_DIR / "daily_brief.json"
    out.write_text(json.dumps(brief, indent=2), encoding="utf-8")
    print(f"Saved daily brief -> {out}")


def run_pipeline(fetch_rss: bool = True, run_spot: bool = True) -> None:
    build_warehouse(fail_on_check_error=True)
    cal = run_calibration_analysis()
    shocks = run_shock_analysis()
    drivers = run_driver_attribution(fetch_rss=fetch_rss)
    spot = run_spot_overlay() if run_spot else {"overlays": [], "backtest": {}}
    write_daily_brief(cal, shocks, drivers, spot)


def main() -> None:
    parser = argparse.ArgumentParser(description="Rebuild DuckDB warehouse and all analytics summaries.")
    parser.add_argument("--no-rss", action="store_true", help="Skip live Google News RSS lookups.")
    parser.add_argument("--no-spot", action="store_true", help="Skip Yahoo Finance spot overlay download.")
    args = parser.parse_args()
    run_pipeline(fetch_rss=not args.no_rss, run_spot=not args.no_spot)


if __name__ == "__main__":
    main()
