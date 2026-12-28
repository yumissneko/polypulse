"""Build the DuckDB star schema from Parquet snapshots and run SQL quality checks."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import duckdb

from polypulse import config


def _load_sql(filename: str) -> str:
    text = (config.SQL_DIR / filename).read_text(encoding="utf-8")
    snapshots_posix = config.SNAPSHOTS_DIR.resolve().as_posix()
    return text.replace("__SNAPSHOTS_DIR__", snapshots_posix)


def build_warehouse(fail_on_check_error: bool = True) -> dict[str, Any]:
    """Rebuild DuckDB views/marts, execute quality checks, and save audit summary."""
    config.ensure_directories()
    con = duckdb.connect(str(config.DUCKDB_PATH))
    try:
        con.execute(_load_sql("01_staging.sql"))
        con.execute(_load_sql("02_marts.sql"))

        checks_df = con.execute(_load_sql("03_checks.sql")).df()
        checks = checks_df.to_dict(orient="records")
        failed_checks = [c for c in checks if int(c["failing_rows"]) > 0]

        table_counts = {}
        for tbl in (
            "dim_categories",
            "dim_events",
            "dim_markets",
            "fct_quotes",
            "fct_price_history",
            "fct_resolved_outcomes",
        ):
            table_counts[tbl] = int(con.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])

        cat_summary = (
            con.execute(
                """
                SELECT category, market_count, active_count, resolved_count,
                       ROUND(total_volume_usd, 2) AS total_volume_usd
                FROM dim_categories
                ORDER BY total_volume_usd DESC
                """
            )
            .df()
            .to_dict(orient="records")
        )

        audit = {
            "built_at_utc": datetime.now(timezone.utc).isoformat(),
            "duckdb_path": str(config.DUCKDB_PATH.name),
            "table_counts": table_counts,
            "category_summary": cat_summary,
            "null_profile": {
                "markets_missing_price_0": int(
                    con.execute("SELECT COUNT(*) FROM dim_markets WHERE price_0 IS NULL").fetchone()[0]
                ),
                "markets_missing_end_ts": int(
                    con.execute("SELECT COUNT(*) FROM dim_markets WHERE end_ts IS NULL").fetchone()[0]
                ),
                "markets_non_binary": int(
                    con.execute("SELECT COUNT(*) FROM dim_markets WHERE NOT is_binary").fetchone()[0]
                ),
                "quotes_one_sided": int(
                    con.execute("SELECT COUNT(*) FROM fct_quotes WHERE spread IS NULL").fetchone()[0]
                ),
            },
            "quality_checks": checks,
            "all_checks_passed": len(failed_checks) == 0,
        }
    finally:
        con.close()

    audit_path = config.SUMMARIES_DIR / "data_audit.json"
    audit_path.write_text(json.dumps(audit, indent=2), encoding="utf-8")

    print("DuckDB Warehouse built ->", config.DUCKDB_PATH)
    for tbl, cnt in table_counts.items():
        print(f"  {tbl:24s}: {cnt:,}")
    print(f"Quality checks: {len(checks) - len(failed_checks)}/{len(checks)} passed")
    if failed_checks:
        print("FAILED CHECKS:", failed_checks)
        if fail_on_check_error:
            raise RuntimeError(f"Data quality checks failed: {failed_checks}")

    return audit


def main() -> None:
    build_warehouse()


if __name__ == "__main__":
    main()
