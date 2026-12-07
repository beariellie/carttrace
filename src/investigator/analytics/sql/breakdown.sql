-- breakdown: purchase events and recorded USD revenue per window and controlled bucket.
-- The registry fills the events slot with a suffix-pruned scan of the daily export and
-- the bucket slot with one of two reviewed static expressions (device or first-user medium).
-- Buckets with no purchase rows are absent here, and the result parser fills them with zeros.
WITH scoped AS (
  SELECT
    CASE
      WHEN SAFE.PARSE_DATE('%Y%m%d', event_date) BETWEEN @focus_start AND @focus_end
        THEN 'focus'
      WHEN SAFE.PARSE_DATE('%Y%m%d', event_date) BETWEEN @baseline_start AND @baseline_end
        THEN 'baseline'
    END AS period,
    ${bucket} AS bucket,
    -- The sample writes 0 where the amount is absent, with NULL local revenue (F1).
    IF(
      SAFE_CAST(ecommerce.purchase_revenue_in_usd AS NUMERIC) = 0
        AND ecommerce.purchase_revenue IS NULL,
      NULL,
      SAFE_CAST(ecommerce.purchase_revenue_in_usd AS NUMERIC)
    ) AS amount_usd
  FROM ${events}
  WHERE event_name = 'purchase'
    AND event_date BETWEEN FORMAT_DATE('%Y%m%d', @baseline_start)
      AND FORMAT_DATE('%Y%m%d', @focus_end)
)
SELECT
  period,
  bucket,
  COUNT(*) AS purchase_events,
  COALESCE(SUM(amount_usd), 0) AS recorded_revenue_usd,
  COUNTIF(amount_usd IS NULL) AS missing_revenue_rows
FROM scoped
WHERE period IS NOT NULL
GROUP BY period, bucket
