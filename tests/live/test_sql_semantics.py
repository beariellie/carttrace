"""The real templates over the synthetic events, against the hand calculations (spec §10).

Opt-in: needs BigQuery credentials, but the inline source scans 0 bytes.
"""

from datetime import date
from decimal import Decimal

import pytest
from fixtures.ga4_synthetic import EVENTS, EXPECTED
from fixtures.inline_events import inline_source
from google.cloud import bigquery

from investigator.analytics.bigquery import query_parameters
from investigator.analytics.registry import (
    RenderedQuery,
    events_source,
    render_breakdown,
    render_funnel,
    render_overview,
)
from investigator.analytics.rows import parse_breakdown, parse_funnel, parse_overview
from investigator.domain import Breakdown, ComparisonWindows, DateWindow

pytestmark = pytest.mark.live

FOCUS_DAY = date.fromisoformat(EXPECTED["focus_date"])
WINDOWS = ComparisonWindows.for_focus(DateWindow(FOCUS_DAY, FOCUS_DAY))


def run_inline(client: bigquery.Client, query: RenderedQuery) -> list[dict]:
    source = events_source(WINDOWS)
    assert query.sql.count(source) == 1
    sql = query.sql.replace(source, inline_source(EVENTS))
    config = bigquery.QueryJobConfig(query_parameters=query_parameters(query))
    job = client.query(sql, job_config=config)
    rows = [dict(row.items()) for row in job.result()]
    assert (job.total_bytes_processed or 0) == 0
    return rows


@pytest.mark.parametrize("period", ["baseline", "focus"])
def test_overview_matches_the_hand_calculation(bq_client: bigquery.Client, period: str) -> None:
    query = render_overview(WINDOWS)
    result = parse_overview(run_inline(bq_client, query), WINDOWS, query.template_version)
    totals = getattr(result, period)
    expected = EXPECTED["overview"][period]
    assert totals.purchase_events == expected["purchase_events"]
    assert totals.recorded_revenue_usd == Decimal(expected["recorded_revenue_usd"])
    assert totals.missing_revenue_rows == expected["missing_revenue_rows"]
    assert totals.duplicate_transaction_rows == expected["duplicate_transaction_rows"]
    assert totals.sessions == expected["sessions"]
    assert totals.invalid_key_starts == expected["invalid_key_starts"]


@pytest.mark.parametrize("period", ["baseline", "focus"])
def test_funnel_matches_the_hand_calculation(bq_client: bigquery.Client, period: str) -> None:
    query = render_funnel(WINDOWS)
    result = parse_funnel(run_inline(bq_client, query), WINDOWS, query.template_version)
    counts = getattr(result, period)
    expected = EXPECTED["funnel"][period]
    assert {name: getattr(counts, name) for name in expected} == expected


@pytest.mark.parametrize("dimension", list(Breakdown))
def test_breakdown_matches_the_hand_calculation(
    bq_client: bigquery.Client, dimension: Breakdown
) -> None:
    query = render_breakdown(WINDOWS, dimension)
    rows = run_inline(bq_client, query)
    result = parse_breakdown(rows, WINDOWS, dimension, query.template_version)
    for period in ("baseline", "focus"):
        actual = {
            bucket.bucket: (bucket.purchase_events, bucket.purchase_revenue_usd)
            for bucket in getattr(result, period)
        }
        expected = {
            label: (events, None if revenue is None else Decimal(revenue))
            for label, (events, revenue) in EXPECTED[dimension.value][period].items()
        }
        assert actual == expected, period
