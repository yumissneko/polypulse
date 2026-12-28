-- Star-schema marts for market structure, liquidity, calibration, and shock analytics.

CREATE OR REPLACE TABLE dim_categories AS
SELECT
    category,
    COUNT(*) AS market_count,
    SUM(CASE WHEN active AND NOT closed THEN 1 ELSE 0 END) AS active_count,
    SUM(CASE WHEN resolved_outcome IS NOT NULL THEN 1 ELSE 0 END) AS resolved_count,
    SUM(volume_usd) AS total_volume_usd,
    SUM(volume_24h_usd) AS total_volume_24h_usd
FROM stg_markets
GROUP BY category
ORDER BY total_volume_usd DESC;

CREATE OR REPLACE TABLE dim_events AS
SELECT
    event_id,
    ANY_VALUE(event_title) AS event_title,
    ANY_VALUE(category) AS category,
    COUNT(*) AS market_count,
    SUM(volume_usd) AS event_volume_usd,
    MIN(start_ts) AS first_market_start_ts,
    MAX(end_ts) AS last_market_end_ts
FROM stg_markets
WHERE event_id IS NOT NULL
GROUP BY event_id;

CREATE OR REPLACE TABLE dim_markets AS
SELECT
    market_id,
    condition_id,
    event_id,
    slug,
    question,
    category,
    active,
    closed,
    archived,
    is_binary,
    outcome_0,
    outcome_1,
    token_0,
    price_0,
    resolved_outcome,
    volume_usd,
    volume_24h_usd,
    liquidity_usd,
    best_bid,
    best_ask,
    spread,
    start_ts,
    end_ts,
    closed_ts,
    COALESCE(closed_ts, end_ts) AS resolution_ts,
    CASE
        WHEN volume_usd >= 1000000 THEN 'tier_1_mega'
        WHEN volume_usd >= 100000 THEN 'tier_2_high'
        WHEN volume_usd >= 25000 THEN 'tier_3_mid'
        ELSE 'tier_4_low'
    END AS volume_tier,
    snapshot_ts
FROM stg_markets;

CREATE OR REPLACE TABLE fct_quotes AS
SELECT
    market_id,
    token_id,
    outcome_label,
    snapshot_ts,
    snapshot_date,
    best_bid,
    best_ask,
    midpoint,
    spread,
    bid_depth_usd,
    ask_depth_usd,
    bid_depth_usd + ask_depth_usd AS total_depth_usd,
    bid_levels,
    ask_levels
FROM stg_quotes;

CREATE OR REPLACE TABLE fct_price_history AS
SELECT
    h.market_id,
    h.token_id,
    h.source,
    h.timestamp_unix,
    h.price_ts,
    h.price,
    h.resolution_seconds,
    m.category,
    m.volume_tier,
    m.resolved_outcome,
    m.resolution_ts,
    date_diff('second', h.price_ts, m.resolution_ts) / 3600.0 AS hours_to_resolution,
    LAG(h.price) OVER (PARTITION BY h.market_id ORDER BY h.timestamp_unix) AS prev_price,
    h.price - LAG(h.price) OVER (PARTITION BY h.market_id ORDER BY h.timestamp_unix) AS price_delta
FROM stg_price_history h
LEFT JOIN dim_markets m ON h.market_id = m.market_id;

CREATE OR REPLACE TABLE fct_resolved_outcomes AS
SELECT
    m.market_id,
    m.question,
    m.category,
    m.volume_usd,
    m.volume_tier,
    m.resolved_outcome,
    m.resolution_ts,
    COUNT(h.timestamp_unix) AS history_points,
    MIN(h.price_ts) AS first_price_ts,
    MAX(h.price_ts) AS last_price_ts
FROM dim_markets m
LEFT JOIN stg_price_history h ON m.market_id = h.market_id AND h.source = 'resolved'
WHERE m.is_binary AND m.resolved_outcome IN (0, 1)
GROUP BY ALL;
