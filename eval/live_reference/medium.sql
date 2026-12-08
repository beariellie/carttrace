-- Live gold reference: purchases and recorded USD revenue by first-user acquisition medium (spec §3),
-- written independently of the app's templates. Missing buckets are filled with zeros in
-- Python, so only buckets with purchase rows appear here.
WITH purchases AS (
  SELECT
    IF(PARSE_DATE('%Y%m%d', event_date) >= @focus_start, 'focus', 'baseline') AS period,
    LOWER(TRIM(traffic_source.medium)) AS raw_value,
    SAFE_CAST(ecommerce.purchase_revenue_in_usd AS NUMERIC) AS usd,
    ecommerce.purchase_revenue AS local_revenue
  FROM `bigquery-public-data.ga4_obfuscated_sample_ecommerce.events_*`
  WHERE _TABLE_SUFFIX BETWEEN FORMAT_DATE('%Y%m%d', @baseline_start)
      AND FORMAT_DATE('%Y%m%d', @focus_end)
    AND PARSE_DATE('%Y%m%d', event_date) BETWEEN @baseline_start AND @focus_end
    AND event_name = 'purchase'
),
labelled AS (
  SELECT
    period,
    CASE
      WHEN raw_value IN ('organic', 'cpc', 'referral', 'email', '(none)') THEN raw_value
      WHEN raw_value IS NULL OR raw_value IN ('', '<other>', '(not set)', '(data deleted)')
        THEN 'unknown'
      ELSE 'other'
    END AS bucket,
    usd IS NULL OR (usd = 0 AND local_revenue IS NULL) AS amount_missing,
    usd
  FROM purchases
)
SELECT
  period,
  bucket,
  COUNT(*) AS purchase_events,
  SUM(IF(amount_missing, 0, usd)) AS recorded_revenue_usd,
  COUNTIF(amount_missing) AS missing_revenue_rows
FROM labelled
GROUP BY period, bucket
ORDER BY period, bucket
