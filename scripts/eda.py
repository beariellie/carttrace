"""Exploratory data analysis of the public GA4 sample (operator tool, aggregate-only).

Runs a fixed list of read-only probes against
`bigquery-public-data.ga4_obfuscated_sample_ecommerce`, dry-running each one first and
refusing any probe whose estimate exceeds the byte cap. Writes aggregate results to a
Markdown file. No raw events or identifiers are written: every probe returns counts,
sums, rates or controlled labels only.

Usage:
    uv run python -m scripts.eda --project YOUR_BILLING_PROJECT
"""

import argparse
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from google.api_core.exceptions import GoogleAPIError
from google.cloud import bigquery

DATASET = "bigquery-public-data.ga4_obfuscated_sample_ecommerce"
EVENTS = f"`{DATASET}.events_*`"
FULL_RANGE = "_TABLE_SUFFIX BETWEEN '20201101' AND '20210131'"
LOCATION = "US"
DEFAULT_MAX_GIB = 2.0
MAX_ROWS_SHOWN = 100

# Shared SQL fragments, kept as plain strings so every probe reads top to bottom.
SESSION_ID = (
    "(SELECT MIN(p.value.int_value) FROM UNNEST(event_params) p WHERE p.key = 'ga_session_id')"
)
REVENUE_USD = "SAFE_CAST(ecommerce.purchase_revenue_in_usd AS NUMERIC)"
PLACEHOLDERS = "('', '<other>', '(not set)')"


def _is_placeholder(expr: str) -> str:
    return f"({expr} IS NULL OR LOWER(TRIM({expr})) IN {PLACEHOLDERS})"


@dataclass(frozen=True)
class Probe:
    name: str
    question: str
    sql: str


PROBES: tuple[Probe, ...] = (
    Probe(
        "shard_coverage",
        "Do all 92 daily tables (2020-11-01..2021-01-31) exist, and are there any others?",
        f"""
        WITH tables AS (
          SELECT REPLACE(table_name, 'events_', '') AS suffix
          FROM `{DATASET}.INFORMATION_SCHEMA.TABLES`
          WHERE table_name LIKE 'events_%'
        ), expected AS (
          SELECT FORMAT_DATE('%Y%m%d', d) AS suffix
          FROM UNNEST(GENERATE_DATE_ARRAY('2020-11-01', '2021-01-31')) d
        )
        SELECT
          (SELECT COUNT(*) FROM tables) AS shard_tables,
          (SELECT MIN(suffix) FROM tables) AS first_suffix,
          (SELECT MAX(suffix) FROM tables) AS last_suffix,
          (SELECT COUNT(*) FROM expected WHERE suffix NOT IN (SELECT suffix FROM tables))
            AS missing_expected_days,
          (SELECT COUNT(*) FROM tables WHERE suffix NOT IN (SELECT suffix FROM expected))
            AS unexpected_tables
        """,
    ),
    Probe(
        "schema_fields",
        "Which fields the spec relies on (or avoids) exist, with what type, in how many shards?",
        f"""
        WITH wanted AS (
          SELECT path FROM UNNEST([
            'event_date', 'event_timestamp', 'event_name', 'user_pseudo_id',
            'event_params.key', 'event_params.value.int_value',
            'event_params.value.string_value', 'event_value_in_usd',
            'ecommerce.purchase_revenue_in_usd', 'ecommerce.purchase_revenue',
            'ecommerce.transaction_id', 'device.category', 'traffic_source.medium',
            'traffic_source.source', 'items', 'items.item_id', 'items.quantity',
            'items.item_revenue_in_usd', 'items.item_params',
            'session_traffic_source_last_click', 'collected_traffic_source',
            'batch_page_id', 'batch_ordering_id', 'batch_event_index'
          ]) AS path
        ), found AS (
          SELECT field_path, data_type, COUNT(DISTINCT table_name) AS shards
          FROM `{DATASET}.INFORMATION_SCHEMA.COLUMN_FIELD_PATHS`
          WHERE table_name LIKE 'events_%'
          GROUP BY field_path, data_type
        )
        SELECT w.path, IFNULL(f.data_type, 'ABSENT') AS data_type, IFNULL(f.shards, 0) AS shards
        FROM wanted w LEFT JOIN found f ON f.field_path = w.path
        ORDER BY w.path
        """,
    ),
    Probe(
        "monthly_volume",
        "How big is the data per month, and does each row's event_date match its shard?",
        f"""
        SELECT
          SUBSTR(event_date, 1, 6) AS month,
          COUNT(DISTINCT event_date) AS days,
          COUNT(*) AS events,
          COUNT(DISTINCT user_pseudo_id) AS users,
          COUNTIF(event_date != _TABLE_SUFFIX) AS rows_outside_own_shard
        FROM {EVENTS}
        WHERE {FULL_RANGE}
        GROUP BY month ORDER BY month
        """,
    ),
    Probe(
        "daily_volume_spread",
        "How even is daily volume (any near-empty days that would distort a comparison)?",
        f"""
        WITH d AS (
          SELECT event_date, COUNT(*) AS events FROM {EVENTS}
          WHERE {FULL_RANGE} GROUP BY event_date
        )
        SELECT COUNT(*) AS days, MIN(events) AS min_events, APPROX_QUANTILES(events, 2)[OFFSET(1)]
          AS median_events, MAX(events) AS max_events,
          (SELECT event_date FROM d ORDER BY events LIMIT 1) AS quietest_day,
          (SELECT event_date FROM d ORDER BY events DESC LIMIT 1) AS busiest_day
        FROM d
        """,
    ),
    Probe(
        "timezone_offset",
        "Is event_date the UTC date of event_timestamp, or a property-local date?",
        f"""
        SELECT
          COUNT(*) AS events,
          ROUND(COUNTIF(FORMAT_DATE('%Y%m%d', DATE(TIMESTAMP_MICROS(event_timestamp)))
            != event_date) / COUNT(*), 4) AS share_differs_from_utc_date,
          ROUND(COUNTIF(FORMAT_DATE('%Y%m%d',
            DATE(TIMESTAMP_MICROS(event_timestamp), 'America/Los_Angeles'))
            != event_date) / COUNT(*), 4) AS share_differs_from_pacific_date
        FROM {EVENTS}
        WHERE {FULL_RANGE}
        """,
    ),
    Probe(
        "event_names",
        "Which events exist, how often, and which ones carry a session key?",
        f"""
        SELECT
          event_name,
          COUNT(*) AS events,
          ROUND(COUNTIF({SESSION_ID} IS NOT NULL) / COUNT(*), 4) AS share_with_session_id
        FROM {EVENTS}
        WHERE {FULL_RANGE}
        GROUP BY event_name ORDER BY events DESC
        """,
    ),
    Probe(
        "session_id_quality",
        "On session_start rows: is ga_session_id present, unique, integer and positive?",
        f"""
        WITH s AS (
          SELECT
            user_pseudo_id,
            (SELECT COUNT(*) FROM UNNEST(event_params) WHERE key = 'ga_session_id')
              AS n_params,
            (SELECT COUNT(DISTINCT value.int_value) FROM UNNEST(event_params)
              WHERE key = 'ga_session_id' AND value.int_value IS NOT NULL) AS n_int_values,
            (SELECT COUNTIF(value.string_value IS NOT NULL) FROM UNNEST(event_params)
              WHERE key = 'ga_session_id') AS n_string_values,
            {SESSION_ID} AS sid
          FROM {EVENTS}
          WHERE {FULL_RANGE} AND event_name = 'session_start'
        )
        SELECT
          COUNT(*) AS session_start_events,
          COUNTIF(n_params = 0) AS missing_session_id,
          COUNTIF(n_params > 1) AS repeated_session_id_param,
          COUNTIF(n_int_values > 1) AS conflicting_session_ids,
          COUNTIF(n_string_values > 0) AS string_typed_session_id,
          COUNTIF(sid <= 0) AS nonpositive_session_id,
          COUNTIF({_is_placeholder("user_pseudo_id")}) AS placeholder_user_id,
          COUNT(DISTINCT IF(sid > 0, CONCAT(user_pseudo_id, '|', CAST(sid AS STRING)), NULL))
            AS distinct_valid_session_keys
        FROM s
        """,
    ),
    Probe(
        "session_key_shape",
        "Do session keys start more than once, start on several dates, or span midnight?",
        f"""
        WITH e AS (
          SELECT user_pseudo_id, {SESSION_ID} AS sid, event_name, event_date
          FROM {EVENTS}
          WHERE {FULL_RANGE}
        ), k AS (
          SELECT user_pseudo_id, sid,
            COUNTIF(event_name = 'session_start') AS starts,
            COUNT(DISTINCT IF(event_name = 'session_start', event_date, NULL)) AS start_dates,
            COUNT(DISTINCT event_date) AS event_dates
          FROM e WHERE sid > 0 GROUP BY user_pseudo_id, sid
        )
        SELECT
          COUNT(*) AS session_keys_with_any_event,
          COUNTIF(starts = 0) AS keys_without_session_start,
          COUNTIF(starts > 1) AS keys_with_multiple_starts,
          COUNTIF(start_dates > 1) AS keys_starting_on_multiple_dates,
          COUNTIF(event_dates > 1) AS keys_spanning_multiple_dates
        FROM k
        """,
    ),
    Probe(
        "purchase_quality",
        "Per month: purchase rows, revenue coverage, and transaction-ID health.",
        f"""
        WITH p AS (
          SELECT
            SUBSTR(event_date, 1, 6) AS month,
            {REVENUE_USD} AS rev,
            ecommerce.purchase_revenue AS rev_local,
            event_value_in_usd,
            ecommerce.transaction_id AS tid
          FROM {EVENTS}
          WHERE {FULL_RANGE} AND event_name = 'purchase'
        )
        SELECT
          month,
          COUNT(*) AS purchase_events,
          COUNTIF(rev IS NULL) AS null_revenue_usd,
          COUNTIF(rev = 0) AS zero_revenue_usd,
          COUNTIF(rev < 0) AS negative_revenue_usd,
          SUM(rev) AS revenue_usd,
          COUNTIF(rev_local IS NULL) AS null_local_revenue,
          COUNTIF(event_value_in_usd IS NULL) AS null_event_value_usd,
          COUNTIF({_is_placeholder("tid")}) AS placeholder_transaction_id,
          COUNT(DISTINCT IF({_is_placeholder("tid")}, NULL, tid)) AS distinct_valid_transactions,
          COUNTIF(NOT {_is_placeholder("tid")})
            - COUNT(DISTINCT IF({_is_placeholder("tid")}, NULL, tid))
            AS duplicate_rows_among_valid_ids
        FROM p GROUP BY month ORDER BY month
        """,
    ),
    Probe(
        "transaction_id_labels",
        "What do placeholder transaction IDs look like (category counts only, no IDs)?",
        f"""
        SELECT
          CASE
            WHEN ecommerce.transaction_id IS NULL THEN 'NULL'
            WHEN TRIM(ecommerce.transaction_id) = '' THEN 'blank'
            WHEN LOWER(TRIM(ecommerce.transaction_id)) = '(not set)' THEN '(not set)'
            WHEN LOWER(TRIM(ecommerce.transaction_id)) = '<other>' THEN '<Other>'
            ELSE 'looks valid'
          END AS transaction_id_kind,
          COUNT(*) AS purchase_events
        FROM {EVENTS}
        WHERE {FULL_RANGE} AND event_name = 'purchase'
        GROUP BY transaction_id_kind ORDER BY purchase_events DESC
        """,
    ),
    Probe(
        "device_on_purchases",
        "Raw device.category labels on purchase rows (before bucketing).",
        f"""
        SELECT LOWER(TRIM(IFNULL(device.category, 'NULL'))) AS device_category,
          COUNT(*) AS purchase_events, SUM({REVENUE_USD}) AS revenue_usd
        FROM {EVENTS}
        WHERE {FULL_RANGE} AND event_name = 'purchase'
        GROUP BY device_category ORDER BY purchase_events DESC
        """,
    ),
    Probe(
        "medium_on_purchases",
        "Raw traffic_source.medium (first-user medium) labels on purchase rows.",
        f"""
        SELECT LOWER(TRIM(IFNULL(traffic_source.medium, 'NULL'))) AS first_user_medium,
          COUNT(*) AS purchase_events, SUM({REVENUE_USD}) AS revenue_usd
        FROM {EVENTS}
        WHERE {FULL_RANGE} AND event_name = 'purchase'
        GROUP BY first_user_medium ORDER BY purchase_events DESC
        """,
    ),
    Probe(
        "item_grain",
        "How many items does a purchase carry, and are quantities populated?",
        f"""
        SELECT
          COUNT(*) AS purchase_events,
          COUNTIF(ARRAY_LENGTH(items) = 0) AS purchases_without_items,
          ROUND(AVG(ARRAY_LENGTH(items)), 2) AS avg_items_per_purchase,
          MAX(ARRAY_LENGTH(items)) AS max_items_per_purchase,
          SUM((SELECT COUNTIF(i.quantity IS NULL) FROM UNNEST(items) i)) AS items_null_quantity
        FROM {EVENTS}
        WHERE {FULL_RANGE} AND event_name = 'purchase'
        """,
    ),
    Probe(
        "funnel_timestamp_ties",
        "How often do two different funnel events share a session key and exact timestamp?",
        f"""
        WITH f AS (
          SELECT user_pseudo_id, {SESSION_ID} AS sid, event_name, event_timestamp
          FROM {EVENTS}
          WHERE {FULL_RANGE} AND event_name IN
            ('session_start', 'view_item', 'add_to_cart', 'begin_checkout', 'purchase')
        ), g AS (
          SELECT COUNT(DISTINCT event_name) AS names
          FROM f WHERE sid > 0
          GROUP BY user_pseudo_id, sid, event_timestamp
        )
        SELECT COUNT(*) AS key_timestamp_groups, COUNTIF(names > 1) AS groups_mixing_stages
        FROM g
        """,
    ),
    Probe(
        "weekly_series",
        "Week-over-week totals (Monday weeks), to spot a good demo story.",
        f"""
        WITH e AS (
          SELECT DATE_TRUNC(PARSE_DATE('%Y%m%d', event_date), WEEK(MONDAY)) AS week,
            event_name, user_pseudo_id, {SESSION_ID} AS sid, {REVENUE_USD} AS rev
          FROM {EVENTS}
          WHERE {FULL_RANGE}
        )
        SELECT
          week,
          COUNT(DISTINCT IF(event_name = 'session_start' AND sid > 0,
            CONCAT(user_pseudo_id, '|', CAST(sid AS STRING)), NULL)) AS sessions,
          COUNTIF(event_name = 'purchase') AS purchase_events,
          SUM(IF(event_name = 'purchase', rev, NULL)) AS revenue_usd
        FROM e GROUP BY week ORDER BY week
        """,
    ),
    Probe(
        "ordered_funnel_by_month",
        "Strictly ordered session funnel per month (start → view → cart → checkout → purchase).",
        f"""
        WITH e AS (
          SELECT SUBSTR(event_date, 1, 6) AS month, user_pseudo_id, {SESSION_ID} AS sid,
            event_name, event_timestamp AS ts
          FROM {EVENTS}
          WHERE {FULL_RANGE} AND event_name IN
            ('session_start', 'view_item', 'add_to_cart', 'begin_checkout', 'purchase')
        ), k AS (
          SELECT month, user_pseudo_id, sid,
            MIN(IF(event_name = 'session_start', ts, NULL)) AS t0,
            ARRAY_AGG(STRUCT(event_name, ts)) AS evs
          FROM e WHERE sid > 0
          GROUP BY month, user_pseudo_id, sid
        ), s1 AS (
          SELECT *, (SELECT MIN(x.ts) FROM UNNEST(evs) x
            WHERE x.event_name = 'view_item' AND x.ts > t0) AS t1
          FROM k WHERE t0 IS NOT NULL
        ), s2 AS (
          SELECT *, (SELECT MIN(x.ts) FROM UNNEST(evs) x
            WHERE x.event_name = 'add_to_cart' AND x.ts > t1) AS t2 FROM s1
        ), s3 AS (
          SELECT *, (SELECT MIN(x.ts) FROM UNNEST(evs) x
            WHERE x.event_name = 'begin_checkout' AND x.ts > t2) AS t3 FROM s2
        ), s4 AS (
          SELECT *, (SELECT MIN(x.ts) FROM UNNEST(evs) x
            WHERE x.event_name = 'purchase' AND x.ts > t3) AS t4 FROM s3
        )
        SELECT month, COUNT(*) AS started, COUNTIF(t1 IS NOT NULL) AS viewed,
          COUNTIF(t2 IS NOT NULL) AS carted, COUNTIF(t3 IS NOT NULL) AS checked_out,
          COUNTIF(t4 IS NOT NULL) AS purchased
        FROM s4 GROUP BY month ORDER BY month
        """,
    ),
    Probe(
        "zero_revenue_rows",
        "Are $0 purchase rows real $0 orders or masked missing values?",
        f"""
        SELECT
          SUBSTR(event_date, 1, 6) AS month,
          {REVENUE_USD} = 0 AS revenue_is_zero,
          COUNT(*) AS purchase_events,
          COUNTIF({_is_placeholder("ecommerce.transaction_id")}) AS placeholder_transaction_id,
          COUNTIF(ecommerce.purchase_revenue IS NULL) AS null_local_revenue,
          ROUND(AVG((SELECT SUM(i.item_revenue_in_usd) FROM UNNEST(items) i)), 2)
            AS avg_item_revenue_usd,
          ROUND(AVG({REVENUE_USD}), 2) AS avg_purchase_revenue_usd
        FROM {EVENTS}
        WHERE {FULL_RANGE} AND event_name = 'purchase'
        GROUP BY month, revenue_is_zero ORDER BY month, revenue_is_zero
        """,
    ),
    Probe(
        "duplicate_transactions",
        "For valid transaction IDs: how many rows each, and do duplicates repeat the amount?",
        f"""
        WITH t AS (
          SELECT ecommerce.transaction_id AS tid, COUNT(*) AS rows_per_id,
            COUNT(DISTINCT {REVENUE_USD}) AS distinct_amounts,
            COUNT(DISTINCT user_pseudo_id) AS distinct_users,
            MIN(SUBSTR(event_date, 1, 6)) AS month
          FROM {EVENTS}
          WHERE {FULL_RANGE} AND event_name = 'purchase'
            AND NOT {_is_placeholder("ecommerce.transaction_id")}
          GROUP BY tid
        )
        SELECT month, rows_per_id, COUNT(*) AS transaction_ids,
          COUNTIF(distinct_amounts = 1) AS same_amount_every_row,
          COUNTIF(distinct_users > 1) AS spread_over_users
        FROM t GROUP BY month, rows_per_id ORDER BY month, rows_per_id
        """,
    ),
    Probe(
        "purchase_predecessors",
        "Why do so few purchases complete the strict funnel? Check each earlier stage.",
        f"""
        WITH e AS (
          SELECT user_pseudo_id, {SESSION_ID} AS sid, event_name, event_timestamp AS ts
          FROM {EVENTS}
          WHERE {FULL_RANGE} AND event_name IN
            ('session_start', 'view_item', 'add_to_cart', 'begin_checkout', 'purchase')
        ), p AS (
          SELECT user_pseudo_id, sid, MIN(ts) AS purchase_ts
          FROM e WHERE event_name = 'purchase' GROUP BY user_pseudo_id, sid
        ), stage AS (
          SELECT p.user_pseudo_id, p.sid, e.event_name,
            COUNTIF(e.ts < p.purchase_ts) AS before_purchase,
            COUNTIF(e.ts = p.purchase_ts) AS tied_with_purchase,
            COUNT(*) AS anywhere_in_session
          FROM p JOIN e USING (user_pseudo_id, sid)
          WHERE e.event_name != 'purchase'
          GROUP BY p.user_pseudo_id, p.sid, e.event_name
        )
        SELECT stage_name,
          (SELECT COUNT(*) FROM p) AS purchase_sessions,
          COUNTIF(s.anywhere_in_session > 0) AS has_stage_in_session,
          COUNTIF(s.before_purchase > 0) AS has_stage_before_purchase,
          COUNTIF(s.before_purchase = 0 AND s.tied_with_purchase > 0) AS only_tied_with_purchase
        FROM UNNEST(['session_start', 'view_item', 'add_to_cart', 'begin_checkout']) stage_name
        LEFT JOIN stage s ON s.event_name = stage_name
        GROUP BY stage_name ORDER BY stage_name
        """,
    ),
    Probe(
        "revenue_vs_items",
        "Does purchase_revenue_in_usd agree with the sum of item revenue on the same row?",
        f"""
        WITH p AS (
          SELECT {REVENUE_USD} AS rev,
            SAFE_CAST((SELECT SUM(i.item_revenue_in_usd) FROM UNNEST(items) i) AS NUMERIC)
              AS item_rev
          FROM {EVENTS}
          WHERE {FULL_RANGE} AND event_name = 'purchase'
        )
        SELECT COUNT(*) AS purchase_events,
          COUNTIF(item_rev IS NULL) AS no_item_revenue,
          COUNTIF(ABS(rev - item_rev) < 1) AS within_1_usd,
          COUNTIF(ABS(rev - item_rev) >= 1) AS differs_by_1_usd_or_more,
          COUNTIF(MOD(CAST(rev * 100 AS INT64), 100) != 0) AS non_whole_dollar_amounts
        FROM p
        """,
    ),
)


@dataclass(frozen=True)
class ProbeResult:
    probe: Probe
    estimated_bytes: int
    rows: list[dict[str, object]]
    error: str | None = None


def run_probe(client: bigquery.Client, probe: Probe, max_bytes: int) -> ProbeResult:
    """Dry-run the probe, refuse it above the byte cap, otherwise run it capped."""
    try:
        dry = client.query(
            probe.sql,
            job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False),
        )
        estimate = dry.total_bytes_processed or 0
        if estimate > max_bytes:
            return ProbeResult(probe, estimate, [], f"skipped: estimate {estimate} > cap")
        job = client.query(
            probe.sql, job_config=bigquery.QueryJobConfig(maximum_bytes_billed=max_bytes)
        )
        rows = [dict(row.items()) for row in job.result(max_results=MAX_ROWS_SHOWN)]
        return ProbeResult(probe, estimate, rows)
    except GoogleAPIError as exc:
        return ProbeResult(probe, 0, [], f"error: {exc.__class__.__name__}: {exc}")


def _cell(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, Decimal):
        return f"{value:,.2f}"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def render_table(rows: list[dict[str, object]]) -> str:
    if not rows:
        return "_no rows_"
    headers = list(rows[0])
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(_cell(r[h]) for h in headers) + " |" for r in rows]
    return "\n".join(lines)


def render_report(results: list[ProbeResult]) -> str:
    total_gib = sum(r.estimated_bytes for r in results) / 2**30
    parts = [
        "# EDA results: GA4 obfuscated sample",
        "",
        f"Generated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC by `scripts/eda.py`. "
        f"Aggregate-only. Estimated bytes processed in total: {total_gib:.2f} GiB.",
    ]
    for r in results:
        parts += ["", f"## {r.probe.name}", "", f"**Question:** {r.probe.question}", ""]
        parts.append(f"Estimated bytes: {r.estimated_bytes / 2**20:,.1f} MiB")
        parts += ["", f"> {r.error}" if r.error else render_table(r.rows)]
    return "\n".join(parts) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", default=os.environ.get("BQ_PROJECT_ID"))
    parser.add_argument("--out", type=Path, default=Path("docs/eda-results.md"))
    parser.add_argument("--max-gib", type=float, default=DEFAULT_MAX_GIB)
    parser.add_argument("--only", nargs="*", help="run only these probe names")
    args = parser.parse_args()
    if not args.project:
        parser.error("pass --project or set BQ_PROJECT_ID")

    client = bigquery.Client(project=args.project, location=LOCATION)
    max_bytes = int(args.max_gib * 2**30)
    probes = [p for p in PROBES if not args.only or p.name in args.only]
    results = []
    for probe in probes:
        result = run_probe(client, probe, max_bytes)
        status = result.error or f"{len(result.rows)} rows"
        print(f"{probe.name}: {result.estimated_bytes / 2**20:,.1f} MiB, {status}")
        results.append(result)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render_report(results))
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
