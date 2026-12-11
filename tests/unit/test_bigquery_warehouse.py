"""The BigQuery adapter's cost and job-safety controls, against a fake client (spec §8, §10)."""

from concurrent.futures import TimeoutError as FutureTimeout
from decimal import Decimal
from typing import Any

import pytest
from google.api_core.exceptions import BadRequest, Forbidden, NotFound, ServiceUnavailable
from google.cloud import bigquery

from investigator.analytics.bigquery import MAX_BYTES_PER_JOB, BigQueryWarehouse
from investigator.analytics.contracts import (
    DataUnavailableError,
    QueryBudget,
    QueryBudgetError,
    QueryFailedError,
    QueryTimeoutError,
)
from investigator.analytics.registry import render_overview
from investigator.domain import Breakdown
from investigator.fixture import HOLIDAY_DROP

OVERVIEW_ROWS = [
    {
        "period": period,
        "purchase_events": 4,
        "recorded_revenue_usd": Decimal("120.00"),
        "missing_revenue_rows": 0,
        "duplicate_transaction_rows": 1,
        "sessions": 5,
        "invalid_key_starts": 0,
    }
    for period in ("focus", "baseline")
]


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class FakeJob:
    def __init__(self, job_id: str | None, rows: list[dict[str, Any]], processed: int) -> None:
        self.job_id = job_id
        self.rows = rows
        self.total_bytes_processed = processed
        self.total_bytes_billed = processed
        self.result_error: Exception | None = None
        self.result_kwargs: dict[str, Any] = {}

    def result(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.result_kwargs = kwargs
        if self.result_error is not None:
            raise self.result_error
        return self.rows


class FakeClient:
    """Records every call. Real BigQuery is never reached."""

    def __init__(self, estimate: int = 10_000_000, rows: list[dict[str, Any]] | None = None):
        self.estimate = estimate
        self.rows = OVERVIEW_ROWS if rows is None else rows
        self.dry_run_error: Exception | None = None
        self.submit_error: Exception | None = None
        self.submit_lands = True  # whether a failed submission still created the job
        self.result_error: Exception | None = None
        self.dry_runs: list[tuple[str, bigquery.QueryJobConfig, dict[str, Any]]] = []
        self.submissions: list[tuple[str, bigquery.QueryJobConfig, dict[str, Any]]] = []
        self.jobs: dict[str, FakeJob] = {}
        self.lookups: list[str] = []
        self.cancelled: list[str] = []

    def query(self, sql: str, job_config: bigquery.QueryJobConfig, **kwargs: Any) -> FakeJob:
        if job_config.dry_run:
            self.dry_runs.append((sql, job_config, kwargs))
            if self.dry_run_error is not None:
                raise self.dry_run_error
            return FakeJob(None, [], self.estimate)
        self.submissions.append((sql, job_config, kwargs))
        job = FakeJob(kwargs["job_id"], self.rows, self.estimate)
        job.result_error = self.result_error
        if self.submit_error is None or self.submit_lands:
            self.jobs[job.job_id] = job
        if self.submit_error is not None:
            raise self.submit_error
        return job

    def get_job(self, job_id: str, **kwargs: Any) -> FakeJob:
        self.lookups.append(job_id)
        if job_id not in self.jobs:
            raise NotFound("job not found")
        return self.jobs[job_id]

    def cancel_job(self, job_id: str, **kwargs: Any) -> None:
        self.cancelled.append(job_id)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def budget(clock: FakeClock) -> QueryBudget:
    return QueryBudget.starting_now(57.0, clock)


def warehouse(client: FakeClient) -> BigQueryWarehouse:
    return BigQueryWarehouse(client)  # type: ignore[arg-type]


def test_overview_is_parsed_from_the_submitted_job(budget: QueryBudget) -> None:
    result = warehouse(FakeClient()).get_overview(HOLIDAY_DROP, budget)
    assert result.focus.sessions == 5
    assert result.template_version == "overview@1"


def test_dry_run_and_submission_use_the_exact_same_sql_and_parameters(budget) -> None:
    client = FakeClient()
    warehouse(client).get_overview(HOLIDAY_DROP, budget)
    (dry_sql, dry_config, dry_kwargs), (sql, config, kwargs) = (
        client.dry_runs[0],
        client.submissions[0],
    )
    assert dry_sql == sql == render_overview(HOLIDAY_DROP).sql
    assert dry_config.query_parameters == config.query_parameters
    assert {p.name for p in config.query_parameters} == {
        "focus_start",
        "focus_end",
        "baseline_start",
        "baseline_end",
    }
    assert dry_config.use_query_cache is False
    assert dry_kwargs["location"] == kwargs["location"] == "US"


def test_submission_is_capped_and_never_re_executed_by_the_sdk(budget: QueryBudget) -> None:
    client = FakeClient()
    warehouse(client).get_overview(HOLIDAY_DROP, budget)
    _, config, kwargs = client.submissions[0]
    assert config.maximum_bytes_billed == MAX_BYTES_PER_JOB == 5 * 2**30
    assert kwargs["job_id"].startswith("carttrace_")
    assert kwargs["job_retry"] is None
    assert client.jobs[kwargs["job_id"]].result_kwargs["job_retry"] is None
    assert client.jobs[kwargs["job_id"]].result_kwargs["max_results"] == 100


def test_estimate_above_the_cap_is_refused_before_submission(budget: QueryBudget) -> None:
    client = FakeClient(estimate=MAX_BYTES_PER_JOB + 1)
    with pytest.raises(QueryBudgetError):
        warehouse(client).get_overview(HOLIDAY_DROP, budget)
    assert len(client.dry_runs) == 1 and client.submissions == []


def test_estimate_at_the_cap_is_allowed(budget: QueryBudget) -> None:
    client = FakeClient(estimate=MAX_BYTES_PER_JOB)
    warehouse(client).get_overview(HOLIDAY_DROP, budget)
    assert len(client.submissions) == 1


def test_a_request_runs_at_most_three_jobs(budget: QueryBudget) -> None:
    client = FakeClient()
    adapter = warehouse(client)
    for _ in range(3):
        adapter.get_overview(HOLIDAY_DROP, budget)
    with pytest.raises(QueryBudgetError):
        adapter.get_overview(HOLIDAY_DROP, budget)
    assert len(client.dry_runs) == len(client.submissions) == 3


def test_processed_bytes_are_booked_on_the_request_budget(budget: QueryBudget) -> None:
    adapter = warehouse(FakeClient(estimate=1_000))
    adapter.get_overview(HOLIDAY_DROP, budget)
    adapter.get_overview(HOLIDAY_DROP, budget)
    assert budget.processed_bytes == 2_000 and budget.jobs_used == 2


def test_a_query_past_its_timeout_is_cancelled_by_its_own_job_id(budget: QueryBudget) -> None:
    client = FakeClient()
    client.result_error = FutureTimeout()
    with pytest.raises(QueryTimeoutError):
        warehouse(client).get_overview(HOLIDAY_DROP, budget)
    assert client.cancelled == [client.submissions[0][2]["job_id"]]


def test_timeouts_never_exceed_the_remaining_request_time(clock, budget) -> None:
    clock.now = 50.0  # 7 s left: below the 18 s execution cap
    client = FakeClient()
    warehouse(client).get_overview(HOLIDAY_DROP, budget)
    assert client.dry_runs[0][2]["timeout"] == 5.0
    assert client.submissions[0][2]["timeout"] == pytest.approx(7.0)


def test_no_job_starts_after_the_deadline(clock, budget) -> None:
    clock.now = 57.0
    client = FakeClient()
    with pytest.raises(QueryTimeoutError):
        warehouse(client).get_overview(HOLIDAY_DROP, budget)
    assert client.dry_runs == [] and client.submissions == []


def test_ambiguous_submission_recovers_the_same_job_without_resubmitting(budget) -> None:
    client = FakeClient()
    client.submit_error = ServiceUnavailable("backend error")
    result = warehouse(client).get_overview(HOLIDAY_DROP, budget)
    assert result.baseline.sessions == 5
    assert len(client.submissions) == 1
    assert client.lookups == [client.submissions[0][2]["job_id"]]


@pytest.mark.parametrize("error", [ServiceUnavailable("backend"), ConnectionError("reset")])
def test_ambiguous_submission_that_did_not_land_is_never_resubmitted(budget, error) -> None:
    client = FakeClient()
    client.submit_error = error
    client.submit_lands = False
    with pytest.raises(QueryFailedError):
        warehouse(client).get_overview(HOLIDAY_DROP, budget)
    assert len(client.submissions) == 1 and len(client.lookups) == 1


def test_rejected_submission_is_a_typed_failure_without_lookup(budget: QueryBudget) -> None:
    client = FakeClient()
    client.submit_error = BadRequest("invalid query")
    client.submit_lands = False
    with pytest.raises(QueryFailedError):
        warehouse(client).get_overview(HOLIDAY_DROP, budget)
    assert client.lookups == []


def test_bigquery_byte_limit_is_a_budget_error(budget: QueryBudget) -> None:
    client = FakeClient()
    client.result_error = Forbidden(
        "limit", errors=[{"reason": "bytesBilledLimitExceeded", "message": "too many bytes"}]
    )
    with pytest.raises(QueryBudgetError):
        warehouse(client).get_overview(HOLIDAY_DROP, budget)


def test_missing_source_table_in_the_dry_run_is_data_unavailable(budget: QueryBudget) -> None:
    client = FakeClient()
    client.dry_run_error = NotFound("Table events_20201214 was not found")
    with pytest.raises(DataUnavailableError):
        warehouse(client).get_overview(HOLIDAY_DROP, budget)
    assert client.submissions == []


def test_breakdown_returns_the_full_bucket_domain(budget: QueryBudget) -> None:
    rows = [
        {
            "period": "focus",
            "bucket": "tablet",
            "purchase_events": 1,
            "recorded_revenue_usd": Decimal("40.00"),
            "missing_revenue_rows": 0,
        }
    ]
    client = FakeClient(rows=rows)
    result = warehouse(client).get_breakdown(HOLIDAY_DROP, Breakdown.DEVICE, budget)
    assert [bucket.purchase_events for bucket in result.focus] == [0, 0, 1, 0, 0]
    assert "device.category" in client.submissions[0][0]


def test_funnel_returns_typed_stage_counts(budget: QueryBudget) -> None:
    rows = [
        {
            "period": "baseline",
            "started": 5,
            "viewed": 4,
            "carted": 1,
            "checked_out": 1,
            "purchased": 1,
            "purchase_sessions_skipping_stage": 2,
            "invalid_key_events": 0,
        }
    ]
    result = warehouse(FakeClient(rows=rows)).get_funnel(HOLIDAY_DROP, budget)
    assert result.baseline.stages == (5, 4, 1, 1, 1)
    assert result.template_version == "funnel@1"


def test_a_refused_estimate_uses_a_slot_but_submits_nothing_and_is_logged(
    budget: QueryBudget, caplog: pytest.LogCaptureFixture
) -> None:
    client = FakeClient(estimate=MAX_BYTES_PER_JOB + 1)
    with caplog.at_level("WARNING"), pytest.raises(QueryBudgetError):
        warehouse(client).get_overview(HOLIDAY_DROP, budget)
    assert budget.jobs_used == 1 and client.submissions == []
    assert "refused before submission" in caplog.text


def test_a_byte_allowance_refuses_the_job_that_would_pass_it(budget: QueryBudget) -> None:
    client = FakeClient(estimate=1_000)
    budget.byte_allowance = 1_500
    adapter = warehouse(client)
    adapter.get_overview(HOLIDAY_DROP, budget)
    with pytest.raises(QueryBudgetError, match="allowance"):
        adapter.get_overview(HOLIDAY_DROP, budget)  # 1,000 + 1,000 > 1,500
    assert len(client.submissions) == 1 and budget.processed_bytes == 1_000


def test_a_job_that_did_not_finish_is_logged_by_id_for_follow_up(
    budget: QueryBudget, caplog: pytest.LogCaptureFixture
) -> None:
    client = FakeClient()
    client.result_error = FutureTimeout()
    with caplog.at_level("WARNING"), pytest.raises(QueryTimeoutError):
        warehouse(client).get_overview(HOLIDAY_DROP, budget)
    job_id = client.submissions[0][2]["job_id"]
    assert any(
        getattr(record, "job_id", None) == job_id and "final cost unknown" in record.message
        for record in caplog.records
    )
