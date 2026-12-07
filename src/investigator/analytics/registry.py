"""The only place that renders executable GoogleSQL (spec §8).

Templates are checked-in files. Rendering fills exactly two kinds of slot: the event source,
whose shard-suffix bounds are digits formatted from validated `date` objects, and, for the
breakdown, one of two reviewed static bucket expressions. Window dates travel as bound
query parameters. Nothing from a request or a model ever reaches the SQL text.
"""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from importlib.resources import files
from string import Template

from investigator.domain import Breakdown, ComparisonWindows

SOURCE_TABLE = "bigquery-public-data.ga4_obfuscated_sample_ecommerce.events_*"
LOCATION = "US"


class TemplateId(StrEnum):
    OVERVIEW = "overview"
    BREAKDOWN = "breakdown"
    FUNNEL = "funnel"


# Bump a version whenever its SQL changes, so evidence names the logic that produced it.
TEMPLATE_VERSIONS = {
    TemplateId.OVERVIEW: 1,
    TemplateId.BREAKDOWN: 1,
    TemplateId.FUNNEL: 1,
}

PLACEHOLDERS = "('', '<other>', '(not set)', '(data deleted)')"


def _bucket(field: str, kept: tuple[str, ...]) -> str:
    normalised = f"LOWER(TRIM({field}))"
    kept_list = ", ".join(f"'{label}'" for label in kept)
    return (
        f"CASE WHEN {normalised} IN ({kept_list}) THEN {normalised} "
        f"WHEN {field} IS NULL OR {normalised} IN {PLACEHOLDERS} THEN 'unknown' "
        "ELSE 'other' END"
    )


BUCKET_EXPRESSIONS = {
    Breakdown.DEVICE: _bucket("device.category", ("desktop", "mobile", "tablet")),
    Breakdown.FIRST_USER_MEDIUM: _bucket(
        "traffic_source.medium", ("organic", "cpc", "referral", "email", "(none)")
    ),
}


@dataclass(frozen=True)
class RenderedQuery:
    template_version: str
    sql: str
    parameters: dict[str, date]


def template_version(template: TemplateId) -> str:
    return f"{template}@{TEMPLATE_VERSIONS[template]}"


def events_source(windows: ComparisonWindows) -> str:
    """The daily-export scan, pruned by constant suffix bounds covering both windows."""
    return (
        f"(SELECT * FROM `{SOURCE_TABLE}` WHERE _TABLE_SUFFIX BETWEEN "
        f"'{_suffix(windows.baseline.start)}' AND '{_suffix(windows.focus.end)}')"
    )


def render_overview(windows: ComparisonWindows) -> RenderedQuery:
    return _render(TemplateId.OVERVIEW, windows)


def render_breakdown(windows: ComparisonWindows, dimension: Breakdown) -> RenderedQuery:
    return _render(TemplateId.BREAKDOWN, windows, bucket=BUCKET_EXPRESSIONS[dimension])


def render_funnel(windows: ComparisonWindows) -> RenderedQuery:
    return _render(TemplateId.FUNNEL, windows)


def _render(template: TemplateId, windows: ComparisonWindows, **fragments: str) -> RenderedQuery:
    body = Template(files(__package__).joinpath("sql", f"{template}.sql").read_text())
    sql = body.substitute(events=events_source(windows), **fragments)
    return RenderedQuery(template_version(template), sql, _window_parameters(windows))


def _suffix(day: date) -> str:
    return day.strftime("%Y%m%d")


def _window_parameters(windows: ComparisonWindows) -> dict[str, date]:
    return {
        "focus_start": windows.focus.start,
        "focus_end": windows.focus.end,
        "baseline_start": windows.baseline.start,
        "baseline_end": windows.baseline.end,
    }
