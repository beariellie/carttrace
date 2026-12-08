-- Live gold reference: overview (spec §3), written independently of the app's templates.
-- The baseline and focus windows are adjacent, so one date comparison splits them.
WITH events AS (
  SELECT
    IF(PARSE_DATE('%Y%m%d', event_date) >= @focus_start, 'focus', 'baseline') AS period,
    event_name,
    user_pseudo_id,
    ARRAY(
      SELECT DISTINCT p.value.int_value
      FROM UNNEST(event_params) AS p
      WHERE p.key = 'ga_session_id' AND p.value.int_value IS NOT NULL
    ) AS session_ids,
    SAFE_CAST(ecommerce.purchase_revenue_in_usd AS NUMERIC) AS usd,
    ecommerce.purchase_revenue AS local_revenue,
    ecommerce.transaction_id AS transaction_id
  FROM `bigquery-public-data.ga4_obfuscated_sample_ecommerce.events_*`
  WHERE _TABLE_SUFFIX BETWEEN FORMAT_DATE('%Y%m%d', @baseline_start)
      AND FORMAT_DATE('%Y%m%d', @focus_end)
    AND PARSE_DATE('%Y%m%d', event_date) BETWEEN @baseline_start AND @focus_end
    AND event_name IN ('purchase', 'session_start')
),
purchases AS (
  SELECT
    period,
    usd IS NULL OR (usd = 0 AND local_revenue IS NULL) AS amount_missing,
    usd,
    transaction_id,
    transaction_id IS NOT NULL
      AND LOWER(TRIM(transaction_id)) NOT IN ('', '<other>', '(not set)', '(data deleted)')
      AS has_valid_id
  FROM events
  WHERE event_name = 'purchase'
),
purchase_totals AS (
  SELECT
    period,
    COUNT(*) AS purchase_events,
    SUM(IF(amount_missing, 0, usd)) AS recorded_revenue_usd,
    COUNTIF(amount_missing) AS missing_revenue_rows,
    COUNTIF(has_valid_id) - COUNT(DISTINCT IF(has_valid_id, transaction_id, NULL))
      AS duplicate_transaction_rows
  FROM purchases
  GROUP BY period
),
starts AS (
  SELECT
    period,
    FORMAT('%T', (user_pseudo_id, session_ids[SAFE_OFFSET(0)])) AS session_key,
    user_pseudo_id IS NOT NULL
      AND LOWER(TRIM(user_pseudo_id)) NOT IN ('', '<other>', '(not set)', '(data deleted)')
      AND ARRAY_LENGTH(session_ids) = 1
      AND session_ids[SAFE_OFFSET(0)] > 0 AS key_valid
  FROM events
  WHERE event_name = 'session_start'
),
session_totals AS (
  SELECT
    period,
    COUNT(DISTINCT IF(key_valid, session_key, NULL)) AS sessions,
    COUNTIF(NOT key_valid) AS invalid_key_starts
  FROM starts
  GROUP BY period
)
SELECT
  period,
  COALESCE(p.purchase_events, 0) AS purchase_events,
  COALESCE(p.recorded_revenue_usd, 0) AS recorded_revenue_usd,
  COALESCE(p.missing_revenue_rows, 0) AS missing_revenue_rows,
  COALESCE(p.duplicate_transaction_rows, 0) AS duplicate_transaction_rows,
  COALESCE(s.sessions, 0) AS sessions,
  COALESCE(s.invalid_key_starts, 0) AS invalid_key_starts
FROM session_totals AS s
FULL OUTER JOIN purchase_totals AS p USING (period)
ORDER BY period
