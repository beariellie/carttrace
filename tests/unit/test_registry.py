import re
from datetime import date

import pytest

from investigator.analytics.contracts import BUCKETS
from investigator.analytics.registry import (
    BUCKET_EXPRESSIONS,
    events_source,
    render_breakdown,
    render_funnel,
    render_overview,
)
from investigator.domain import Breakdown, ComparisonWindows, DateWindow
from investigator.fixture import HOLIDAY_DROP

NEW_YEAR = ComparisonWindows.for_focus(DateWindow(date(2021, 1, 1), date(2021, 1, 7)))

RENDERED = [
    render_overview(HOLIDAY_DROP),
    render_breakdown(HOLIDAY_DROP, Breakdown.DEVICE),
    render_breakdown(HOLIDAY_DROP, Breakdown.FIRST_USER_MEDIUM),
    render_funnel(HOLIDAY_DROP),
]


def test_source_is_pruned_by_constant_suffix_bounds_spanning_both_windows() -> None:
    assert events_source(HOLIDAY_DROP) == (
        "(SELECT * FROM `bigquery-public-data.ga4_obfuscated_sample_ecommerce.events_*` "
        "WHERE _TABLE_SUFFIX BETWEEN '20201214' AND '20201227')"
    )


def test_suffix_bounds_cross_the_year_boundary() -> None:
    assert "BETWEEN '20201225' AND '20210107'" in events_source(NEW_YEAR)


@pytest.mark.parametrize("query", RENDERED, ids=lambda query: query.template_version)
def test_rendered_sql_scans_the_pruned_source_exactly_once(query) -> None:
    assert query.sql.count(events_source(HOLIDAY_DROP)) == 1
    assert query.sql.count("`") == 2  # the fixed table path is the only quoted identifier


@pytest.mark.parametrize("query", RENDERED, ids=lambda query: query.template_version)
def test_rendered_sql_is_one_read_only_statement_with_every_slot_filled(query) -> None:
    assert "$" not in query.sql
    assert ";" not in query.sql
    forbidden = r"\b(INSERT|UPDATE|DELETE|MERGE|CREATE|DROP|ALTER|TRUNCATE|GRANT|EXECUTE)\b"
    assert re.search(forbidden, query.sql, flags=re.IGNORECASE) is None


@pytest.mark.parametrize("query", RENDERED, ids=lambda query: query.template_version)
def test_window_dates_are_bound_parameters(query) -> None:
    assert query.parameters == {
        "focus_start": date(2020, 12, 21),
        "focus_end": date(2020, 12, 27),
        "baseline_start": date(2020, 12, 14),
        "baseline_end": date(2020, 12, 20),
    }
    for name in query.parameters:
        assert f"@{name}" in query.sql


def test_template_versions_name_the_template() -> None:
    assert [query.template_version for query in RENDERED] == [
        "overview@1",
        "breakdown@1",
        "breakdown@1",
        "funnel@1",
    ]


def test_each_breakdown_uses_only_its_reviewed_field() -> None:
    device = render_breakdown(HOLIDAY_DROP, Breakdown.DEVICE).sql
    medium = render_breakdown(HOLIDAY_DROP, Breakdown.FIRST_USER_MEDIUM).sql
    assert "device.category" in device and "traffic_source" not in device
    assert "traffic_source.medium" in medium and "device.category" not in medium


@pytest.mark.parametrize("dimension", list(Breakdown))
def test_bucket_expressions_emit_only_controlled_labels(dimension: Breakdown) -> None:
    quoted = set(re.findall(r"'([^']*)'", BUCKET_EXPRESSIONS[dimension]))
    placeholder_inputs = {"", "<other>", "(not set)", "(data deleted)"}
    assert quoted - placeholder_inputs == set(BUCKETS[dimension])
