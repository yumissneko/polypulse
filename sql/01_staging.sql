-- Staging layer: typed, UTC-normalized views directly over Parquet snapshots.

CREATE OR REPLACE VIEW stg_markets AS
SELECT
    CAST(market_id AS VARCHAR) AS market_id,
    NULLIF(TRIM(CAST(condition_id AS VARCHAR)), '') AS condition_id,
    NULLIF(TRIM(CAST(event_id AS VARCHAR)), '') AS event_id,
    NULLIF(TRIM(CAST(event_title AS VARCHAR)), '') AS event_title,
    NULLIF(TRIM(CAST(slug AS VARCHAR)), '') AS slug,
    TRIM(CAST(question AS VARCHAR)) AS question,
    LOWER(COALESCE(NULLIF(TRIM(CAST(category AS VARCHAR)), ''), 'news')) AS category,
    CAST(active AS BOOLEAN) AS active,
    CAST(closed AS BOOLEAN) AS closed,
    CAST(archived AS BOOLEAN) AS archived,
    CAST(is_binary AS BOOLEAN) AS is_binary,
    CAST(outcome_0 AS VARCHAR) AS outcome_0,
    CAST(outcome_1 AS VARCHAR) AS outcome_1,
    CAST(token_0 AS VARCHAR) AS token_0,
    CAST(token_1 AS VARCHAR) AS token_1,
    TRY_CAST(price_0 AS DOUBLE) AS price_0,
    TRY_CAST(price_1 AS DOUBLE) AS price_1,
    TRY_CAST(resolved_outcome AS INTEGER) AS resolved_outcome,
    COALESCE(TRY_CAST(volume_usd AS DOUBLE), 0.0) AS volume_usd,
    COALESCE(TRY_CAST(volume_24h_usd AS DOUBLE), 0.0) AS volume_24h_usd,
    COALESCE(TRY_CAST(liquidity_usd AS DOUBLE), 0.0) AS liquidity_usd,
    TRY_CAST(best_bid AS DOUBLE) AS best_bid,
    TRY_CAST(best_ask AS DOUBLE) AS best_ask,
    TRY_CAST(spread AS DOUBLE) AS spread,
    TRY_CAST(start_date AS TIMESTAMPTZ) AS start_ts,
    TRY_CAST(end_date AS TIMESTAMPTZ) AS end_ts,
    TRY_CAST(closed_time AS TIMESTAMPTZ) AS closed_ts,
    TRY_CAST(snapshot_ts AS TIMESTAMPTZ) AS snapshot_ts
FROM read_parquet('__SNAPSHOTS_DIR__/markets.parquet');

CREATE OR REPLACE VIEW stg_quotes AS
SELECT
    CAST(market_id AS VARCHAR) AS market_id,
    CAST(token_id AS VARCHAR) AS token_id,
    COALESCE(NULLIF(TRIM(CAST(outcome_label AS VARCHAR)), ''), 'Yes') AS outcome_label,
    TRY_CAST(snapshot_ts AS TIMESTAMPTZ) AS snapshot_ts,
    TRY_CAST(snapshot_date AS DATE) AS snapshot_date,
    TRY_CAST(best_bid AS DOUBLE) AS best_bid,
    TRY_CAST(best_ask AS DOUBLE) AS best_ask,
    TRY_CAST(midpoint AS DOUBLE) AS midpoint,
    TRY_CAST(spread AS DOUBLE) AS spread,
    COALESCE(TRY_CAST(bid_depth_usd AS DOUBLE), 0.0) AS bid_depth_usd,
    COALESCE(TRY_CAST(ask_depth_usd AS DOUBLE), 0.0) AS ask_depth_usd,
    COALESCE(TRY_CAST(bid_levels AS INTEGER), 0) AS bid_levels,
    COALESCE(TRY_CAST(ask_levels AS INTEGER), 0) AS ask_levels
FROM read_parquet('__SNAPSHOTS_DIR__/quotes.parquet');

CREATE OR REPLACE VIEW stg_price_history AS
SELECT
    CAST(market_id AS VARCHAR) AS market_id,
    CAST(token_id AS VARCHAR) AS token_id,
    LOWER(CAST(source AS VARCHAR)) AS source,
    CAST(timestamp_unix AS BIGINT) AS timestamp_unix,
    to_timestamp(CAST(timestamp_unix AS DOUBLE)) AS price_ts,
    CAST(price AS DOUBLE) AS price,
    COALESCE(CAST(resolution_seconds AS INTEGER), 0) AS resolution_seconds
FROM read_parquet('__SNAPSHOTS_DIR__/price_history.parquet');
