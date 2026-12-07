"""Dry runs of every template on the real export, and one real overview (spec §8, §10).

The overview is checked against the aggregate EDA's weekly totals, computed by an
independent query in scripts/eda.py (docs/eda-results.md).
"""

from datetime import date
from decimal import Decimal

import pytest
from google.cloud import bigquery

from investigator.analytics.bigquery import MAX_BYTES_PER_JOB, BigQueryWarehouse, query_parameters
from investigator.analytics.contracts import QueryBudget
from investigator.analytics.registry import (
    RenderedQuery,
    render_breakdown,
    render_funnel,
    render_overview,
)
from investigator.domain import Breakdown, ComparisonWindows, DateWindow
from investigator.fixture import HOLIDAY_DROP

pytestmark = pytest.mark.live

ONE_DAY = ComparisonWindows.for_focus(DateWindow(date(2020, 12, 21), date(2020, 12, 21)))
WINDOWS = {"one-shard-per-window": ONE_DAY, "paired-weeks": HOLIDAY_DROP}
RENDERERS = {
    "overview": render_overview,
    "breakdown-device": lambda w: render_breakdown(w, Breakdown.DEVICE),
    "breakdown-medium": lambda w: render_breakdown(w, Breakdown.FIRST_USER_MEDIUM),
    "funnel": render_funnel,
}

# EDA weekly_series, Monday weeks: 2020-12-14 (baseline) and 2020-12-21 (focus).
EDA_WEEKS = {
    "baseline": {"purchase_events": 686, "revenue_usd": Decimal("47302.00"), "sessions": 33_080},
    "focus": {"purchase_events": 257, "revenue_usd": Decimal("14716.00"), "sessions": 21_840},
}
# The EDA counted every positive session ID; the template also rejects placeholder user IDs
# and contradictory session IDs, so it may count slightly fewer sessions.
SESSION_TOLERANCE = 0.01


def dry_run_bytes(client: bigquery.Client, query: RenderedQuery) -> int:
    config = bigquery.QueryJobConfig(
        dry_run=True, use_query_cache=False, query_parameters=query_parameters(query)
    )
    return client.query(query.sql, job_config=config).total_bytes_processed or 0


@pytest.mark.parametrize("windows", WINDOWS.values(), ids=WINDOWS.keys())
@pytest.mark.parametrize("render", RENDERERS.values(), ids=RENDERERS.keys())
def test_template_dry_run_fits_the_byte_cap(bq_client, render, windows) -> None:
    query = render(windows)
    estimate = dry_run_bytes(bq_client, query)
    print(f"{query.template_version} {windows.baseline.start}..{windows.focus.end}: {estimate} B")
    assert 0 < estimate <= MAX_BYTES_PER_JOB


def test_holiday_overview_matches_the_independent_eda_totals(bq_client) -> None:
    budget = QueryBudget.starting_now(57.0)
    result = BigQueryWarehouse(bq_client).get_overview(HOLIDAY_DROP, budget)
    print(f"overview: {result}, processed {budget.processed_bytes} B")
    for period, reference in EDA_WEEKS.items():
        totals = getattr(result, period)
        assert totals.purchase_events == reference["purchase_events"]
        assert totals.recorded_revenue_usd == reference["revenue_usd"]
        assert totals.sessions <= reference["sessions"]
        assert totals.sessions >= reference["sessions"] * (1 - SESSION_TOLERANCE)
    assert budget.jobs_used == 1 and budget.processed_bytes > 0
