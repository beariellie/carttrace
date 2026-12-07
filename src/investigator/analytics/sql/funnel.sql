-- funnel: strictly ordered session funnel per window (spec §3). Each stage is the earliest
-- event strictly after the previous stage, for the same session key inside the same window,
-- so ties and events outside the window never advance a session.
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
    event_timestamp,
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
    ) AS session_id
  FROM ${events}
  WHERE event_name IN ('session_start', 'view_item', 'add_to_cart', 'begin_checkout', 'purchase')
    AND event_date BETWEEN FORMAT_DATE('%Y%m%d', @baseline_start)
      AND FORMAT_DATE('%Y%m%d', @focus_end)
),
tracked AS (
  SELECT
    period,
    event_name,
    event_timestamp,
    IF(user_id IS NULL OR session_id IS NULL, NULL,
      TO_JSON_STRING(STRUCT(user_id, session_id))) AS session_key
  FROM scoped
  WHERE period IS NOT NULL
),
keyed AS (
  SELECT * FROM tracked WHERE session_key IS NOT NULL
),
started AS (
  SELECT period, session_key, MIN(event_timestamp) AS started_at
  FROM keyed
  WHERE event_name = 'session_start'
  GROUP BY period, session_key
),
viewed AS (
  SELECT s.period, s.session_key, s.started_at, MIN(k.event_timestamp) AS viewed_at
  FROM started AS s
  LEFT JOIN keyed AS k
    ON k.period = s.period AND k.session_key = s.session_key
    AND k.event_name = 'view_item' AND k.event_timestamp > s.started_at
  GROUP BY s.period, s.session_key, s.started_at
),
carted AS (
  SELECT v.period, v.session_key, v.viewed_at, MIN(k.event_timestamp) AS carted_at
  FROM viewed AS v
  LEFT JOIN keyed AS k
    ON k.period = v.period AND k.session_key = v.session_key
    AND k.event_name = 'add_to_cart' AND k.event_timestamp > v.viewed_at
  GROUP BY v.period, v.session_key, v.viewed_at
),
checked_out AS (
  SELECT c.period, c.session_key, c.viewed_at, c.carted_at,
    MIN(k.event_timestamp) AS checked_out_at
  FROM carted AS c
  LEFT JOIN keyed AS k
    ON k.period = c.period AND k.session_key = c.session_key
    AND k.event_name = 'begin_checkout' AND k.event_timestamp > c.carted_at
  GROUP BY c.period, c.session_key, c.viewed_at, c.carted_at
),
journeys AS (
  SELECT o.period, o.session_key, o.viewed_at, o.carted_at, o.checked_out_at,
    MIN(k.event_timestamp) AS purchased_at
  FROM checked_out AS o
  LEFT JOIN keyed AS k
    ON k.period = o.period AND k.session_key = o.session_key
    AND k.event_name = 'purchase' AND k.event_timestamp > o.checked_out_at
  GROUP BY o.period, o.session_key, o.viewed_at, o.carted_at, o.checked_out_at
),
stage_counts AS (
  SELECT
    period,
    COUNT(*) AS started,
    COUNT(viewed_at) AS viewed,
    COUNT(carted_at) AS carted,
    COUNT(checked_out_at) AS checked_out,
    COUNT(purchased_at) AS purchased
  FROM journeys
  GROUP BY period
),
-- Sessions with a purchase in the window that did not complete the strict funnel (D2).
skipping AS (
  SELECT b.period, COUNTIF(j.purchased_at IS NULL) AS purchase_sessions_skipping_stage
  FROM (SELECT DISTINCT period, session_key FROM keyed WHERE event_name = 'purchase') AS b
  LEFT JOIN journeys AS j USING (period, session_key)
  GROUP BY b.period
),
coverage AS (
  SELECT period, COUNTIF(session_key IS NULL) AS invalid_key_events
  FROM tracked
  GROUP BY period
)
SELECT
  period,
  COALESCE(s.started, 0) AS started,
  COALESCE(s.viewed, 0) AS viewed,
  COALESCE(s.carted, 0) AS carted,
  COALESCE(s.checked_out, 0) AS checked_out,
  COALESCE(s.purchased, 0) AS purchased,
  COALESCE(k.purchase_sessions_skipping_stage, 0) AS purchase_sessions_skipping_stage,
  c.invalid_key_events
FROM coverage AS c
LEFT JOIN stage_counts AS s USING (period)
LEFT JOIN skipping AS k USING (period)
