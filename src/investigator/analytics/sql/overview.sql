-- overview: purchase events, recorded USD revenue and sessions per window, with the
-- quality counters from spec §3. One row per period that has any in-scope event.
-- The registry fills the events slot with a suffix-pruned scan of the daily export.
WITH scoped AS (
  SELECT
    CASE
      WHEN SAFE.PARSE_DATE('%Y%m%d', event_date) BETWEEN @focus_start AND @focus_end
        THEN 'focus'
      WHEN SAFE.PARSE_DATE('%Y%m%d', event_date) BETWEEN @baseline_start AND @baseline_end
        THEN 'baseline'
    END AS period,
    event_name,
    IF(
      user_pseudo_id IS NULL
        OR LOWER(TRIM(user_pseudo_id)) IN ('', '<other>', '(not set)', '(data deleted)'),
      NULL,
      user_pseudo_id
    ) AS user_id,
    -- The sole distinct positive integer among the ga_session_id copies, else NULL.
    -- A scalar subquery keeps one row per event.
    (
      SELECT IF(COUNT(DISTINCT p.value.int_value) = 1 AND MIN(p.value.int_value) > 0,
        MIN(p.value.int_value), NULL)
      FROM UNNEST(event_params) AS p
      WHERE p.key = 'ga_session_id'
    ) AS session_id,
    IF(
      ecommerce.transaction_id IS NULL
        OR LOWER(TRIM(ecommerce.transaction_id)) IN ('', '<other>', '(not set)', '(data deleted)'),
      NULL,
      ecommerce.transaction_id
    ) AS transaction_id,
    -- The sample writes 0 where the amount is absent, with NULL local revenue (F1).
    IF(
      SAFE_CAST(ecommerce.purchase_revenue_in_usd AS NUMERIC) = 0
        AND ecommerce.purchase_revenue IS NULL,
      NULL,
      SAFE_CAST(ecommerce.purchase_revenue_in_usd AS NUMERIC)
    ) AS amount_usd
  FROM ${events}
  WHERE event_name IN ('session_start', 'purchase')
    AND event_date BETWEEN FORMAT_DATE('%Y%m%d', @baseline_start)
      AND FORMAT_DATE('%Y%m%d', @focus_end)
),
keyed AS (
  SELECT
    *,
    IF(user_id IS NULL OR session_id IS NULL, NULL,
      TO_JSON_STRING(STRUCT(user_id, session_id))) AS session_key
  FROM scoped
  WHERE period IS NOT NULL
)
SELECT
  period,
  COUNTIF(event_name = 'purchase') AS purchase_events,
  COALESCE(SUM(IF(event_name = 'purchase', amount_usd, NULL)), 0) AS recorded_revenue_usd,
  COUNTIF(event_name = 'purchase' AND amount_usd IS NULL) AS missing_revenue_rows,
  COUNTIF(event_name = 'purchase' AND transaction_id IS NOT NULL)
    - COUNT(DISTINCT IF(event_name = 'purchase', transaction_id, NULL))
    AS duplicate_transaction_rows,
  COUNT(DISTINCT IF(event_name = 'session_start', session_key, NULL)) AS sessions,
  COUNTIF(event_name = 'session_start' AND session_key IS NULL) AS invalid_key_starts
FROM keyed
GROUP BY period
