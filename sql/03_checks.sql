-- Data-quality checks: every check returns failing_rows (expected: 0).

SELECT 'duplicate_market_ids' AS check_name, COUNT(*) AS failing_rows
FROM (
    SELECT market_id FROM dim_markets GROUP BY market_id HAVING COUNT(*) > 1
)
UNION ALL
SELECT 'negative_volumes' AS check_name, COUNT(*) AS failing_rows
FROM dim_markets
WHERE volume_usd < 0 OR liquidity_usd < 0 OR volume_24h_usd < 0
UNION ALL
SELECT 'market_prices_out_of_bounds' AS check_name, COUNT(*) AS failing_rows
FROM dim_markets
WHERE price_0 IS NOT NULL AND (price_0 < 0 OR price_0 > 1)
UNION ALL
SELECT 'history_prices_out_of_bounds' AS check_name, COUNT(*) AS failing_rows
FROM fct_price_history
WHERE price < 0 OR price > 1
UNION ALL
SELECT 'duplicate_history_keys' AS check_name, COUNT(*) AS failing_rows
FROM (
    SELECT market_id, timestamp_unix
    FROM fct_price_history
    GROUP BY market_id, timestamp_unix
    HAVING COUNT(*) > 1
)
UNION ALL
SELECT 'negative_quote_spreads' AS check_name, COUNT(*) AS failing_rows
FROM fct_quotes
WHERE spread IS NOT NULL AND spread < 0
UNION ALL
SELECT 'invalid_resolved_outcomes' AS check_name, COUNT(*) AS failing_rows
FROM dim_markets
WHERE resolved_outcome IS NOT NULL AND resolved_outcome NOT IN (0, 1)
UNION ALL
SELECT 'missing_market_questions' AS check_name, COUNT(*) AS failing_rows
FROM dim_markets
WHERE question IS NULL OR LENGTH(TRIM(question)) = 0;
