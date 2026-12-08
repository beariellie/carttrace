-- Live gold reference: the ordered session funnel (spec §3), written independently of the
-- app's template as a chain of self-joins. Each stage takes the earliest qualifying event
-- strictly after the previous stage, inside the same window and session key.
WITH events AS (
  SELECT
    IF(PARSE_DATE('%Y%m%d', event_date) >= @focus_start, 'focus', 'baseline') AS period,
    event_name,
    event_timestamp AS ts,
    user_pseudo_id,
    ARRAY(
      SELECT DISTINCT p.value.int_value
      FROM UNNEST(event_params) AS p
      WHERE p.key = 'ga_session_id' AND p.value.int_value IS NOT NULL
    ) AS session_ids
  FROM `bigquery-public-data.ga4_obfuscated_sample_ecommerce.events_*`
  WHERE _TABLE_SUFFIX BETWEEN FORMAT_DATE('%Y%m%d', @baseline_start)
      AND FORMAT_DATE('%Y%m%d', @focus_end)
    AND PARSE_DATE('%Y%m%d', event_date) BETWEEN @baseline_start AND @focus_end
    AND event_name IN ('session_start', 'view_item', 'add_to_cart', 'begin_checkout', 'purchase')
),
keyed AS (
  SELECT
    period,
    event_name,
    ts,
    FORMAT('%T', (user_pseudo_id, session_ids[SAFE_OFFSET(0)])) AS session_key
  FROM events
  WHERE user_pseudo_id IS NOT NULL
    AND LOWER(TRIM(user_pseudo_id)) NOT IN ('', '<other>', '(not set)', '(data deleted)')
    AND ARRAY_LENGTH(session_ids) = 1
    AND session_ids[SAFE_OFFSET(0)] > 0
),
started AS (
  SELECT period, session_key, MIN(ts) AS reached_at
  FROM keyed
  WHERE event_name = 'session_start'
  GROUP BY period, session_key
),
viewed AS (
  SELECT s.period, s.session_key, MIN(e.ts) AS reached_at
  FROM started AS s
  JOIN keyed AS e
    ON e.period = s.period AND e.session_key = s.session_key
    AND e.event_name = 'view_item' AND e.ts > s.reached_at
  GROUP BY s.period, s.session_key
),
carted AS (
  SELECT s.period, s.session_key, MIN(e.ts) AS reached_at
  FROM viewed AS s
  JOIN keyed AS e
    ON e.period = s.period AND e.session_key = s.session_key
    AND e.event_name = 'add_to_cart' AND e.ts > s.reached_at
  GROUP BY s.period, s.session_key
),
checked_out AS (
  SELECT s.period, s.session_key, MIN(e.ts) AS reached_at
  FROM carted AS s
  JOIN keyed AS e
    ON e.period = s.period AND e.session_key = s.session_key
    AND e.event_name = 'begin_checkout' AND e.ts > s.reached_at
  GROUP BY s.period, s.session_key
),
purchased AS (
  SELECT s.period, s.session_key, MIN(e.ts) AS reached_at
  FROM checked_out AS s
  JOIN keyed AS e
    ON e.period = s.period AND e.session_key = s.session_key
    AND e.event_name = 'purchase' AND e.ts > s.reached_at
  GROUP BY s.period, s.session_key
),
purchasers AS (
  SELECT DISTINCT period, session_key FROM keyed WHERE event_name = 'purchase'
)
SELECT period, 'started' AS stage, COUNT(*) AS n FROM started GROUP BY period
UNION ALL SELECT period, 'viewed', COUNT(*) FROM viewed GROUP BY period
UNION ALL SELECT period, 'carted', COUNT(*) FROM carted GROUP BY period
UNION ALL SELECT period, 'checked_out', COUNT(*) FROM checked_out GROUP BY period
UNION ALL SELECT period, 'purchased', COUNT(*) FROM purchased GROUP BY period
UNION ALL
SELECT b.period, 'purchase_sessions_skipping_stage', COUNT(*)
FROM purchasers AS b
LEFT JOIN purchased AS f USING (period, session_key)
WHERE f.session_key IS NULL
GROUP BY b.period
