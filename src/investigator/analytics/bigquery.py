"""Live warehouse adapter: runs registry templates on BigQuery under the spec §8 controls.

Every query is dry-run with the exact SQL and parameters first and refused above the per-job
byte cap, which is also passed to BigQuery as `maximum_bytes_billed`. The job ID is chosen
before submission, so an ambiguous submit error is resolved by looking that same ID up,
never by submitting again. Timeouts come from the request budget, and a query that runs
past it is cancelled on a best-effort basis.
"""

import logging
from typing import Any
from uuid import uuid4

from google.api_core.exceptions import (
    Conflict,
    GoogleAPIError,
    NotFound,
    RetryError,
    ServerError,
)
from google.cloud import bigquery
from google.cloud.bigquery.retry import DEFAULT_RETRY

from investigator.analytics.contracts import (
    BreakdownResult,
    DataUnavailableError,
    FunnelResult,
    OverviewResult,
    QueryBudget,
    QueryBudgetError,
    QueryFailedError,
    QueryTimeoutError,
    WarehouseError,
)
from investigator.analytics.registry import (
    LOCATION,
    RenderedQuery,
    render_breakdown,
    render_funnel,
    render_overview,
)
from investigator.analytics.rows import parse_breakdown, parse_funnel, parse_overview
from investigator.domain import Breakdown, ComparisonWindows

MAX_BYTES_PER_JOB = 5 * 2**30
DRY_RUN_TIMEOUT_S = 5.0
EXECUTION_TIMEOUT_S = 18.0
CANCEL_TIMEOUT_S = 2.0
MAX_RESULT_ROWS = 100
JOB_ID_PREFIX = "carttrace_"
BYTES_LIMIT_REASON = "bytesBilledLimitExceeded"

# Errors after which a submitted job may or may not exist.
AMBIGUOUS_SUBMIT_ERRORS = (Conflict, ServerError, RetryError, OSError)

logger = logging.getLogger(__name__)

type ResultRow = dict[str, Any]


class BigQueryWarehouse:
    """Runs the three analytics templates against the public GA4 sample."""

    def __init__(self, client: bigquery.Client, max_bytes_per_job: int = MAX_BYTES_PER_JOB) -> None:
        self._client = client
        self._max_bytes = max_bytes_per_job

    def get_overview(self, windows: ComparisonWindows, budget: QueryBudget) -> OverviewResult:
        query = render_overview(windows)
        return parse_overview(self._run(query, budget), windows, query.template_version)

    def get_breakdown(
        self, windows: ComparisonWindows, dimension: Breakdown, budget: QueryBudget
    ) -> BreakdownResult:
        query = render_breakdown(windows, dimension)
        rows = self._run(query, budget)
        return parse_breakdown(rows, windows, dimension, query.template_version)

    def get_funnel(self, windows: ComparisonWindows, budget: QueryBudget) -> FunnelResult:
        query = render_funnel(windows)
        return parse_funnel(self._run(query, budget), windows, query.template_version)

    def _run(self, query: RenderedQuery, budget: QueryBudget) -> list[ResultRow]:
        budget.reserve_job()
        parameters = query_parameters(query)
        estimate = self._dry_run(query, parameters, budget)
        try:
            if estimate > self._max_bytes:
                raise QueryBudgetError(
                    f"{query.template_version} would scan {estimate} bytes, "
                    f"above the {self._max_bytes}-byte cap"
                )
            budget.check_estimate(estimate)
        except QueryBudgetError:
            # The slot was reserved, but no execution job was submitted.
            logger.warning(
                "bigquery job refused before submission",
                extra={"template_version": query.template_version, "estimated_bytes": estimate},
            )
            raise
        job = self._submit(query, parameters, budget)
        try:
            rows = self._collect(job, budget)
        except WarehouseError:
            # The job was submitted, so it may have cost bytes nobody saw: name it for follow-up.
            logger.warning(
                "bigquery job did not complete; final cost unknown",
                extra={"template_version": query.template_version, "job_id": job.job_id},
            )
            raise
        budget.processed_bytes += job.total_bytes_processed or 0
        logger.info(
            "bigquery job finished",
            extra={
                "template_version": query.template_version,
                "job_id": job.job_id,
                "estimated_bytes": estimate,
                "processed_bytes": job.total_bytes_processed,
                "billed_bytes": job.total_bytes_billed,
                "rows": len(rows),
            },
        )
        return rows

    def _dry_run(
        self,
        query: RenderedQuery,
        parameters: list[bigquery.ScalarQueryParameter],
        budget: QueryBudget,
    ) -> int:
        config = bigquery.QueryJobConfig(
            dry_run=True, use_query_cache=False, query_parameters=parameters
        )
        timeout = _timeout(DRY_RUN_TIMEOUT_S, budget)
        try:
            job = self._client.query(
                query.sql,
                job_config=config,
                location=LOCATION,
                retry=DEFAULT_RETRY.with_timeout(timeout),
                timeout=timeout,
                job_retry=None,
            )
        except NotFound as error:
            raise DataUnavailableError("A source table for this period is missing.") from error
        except TimeoutError as error:
            raise QueryTimeoutError("The cost estimate did not finish in time.") from error
        except (GoogleAPIError, OSError) as error:
            raise QueryFailedError(f"{query.template_version} failed its dry run") from error
        return job.total_bytes_processed or 0

    def _submit(
        self,
        query: RenderedQuery,
        parameters: list[bigquery.ScalarQueryParameter],
        budget: QueryBudget,
    ) -> bigquery.QueryJob:
        job_id = f"{JOB_ID_PREFIX}{uuid4().hex}"
        config = bigquery.QueryJobConfig(
            maximum_bytes_billed=self._max_bytes, query_parameters=parameters
        )
        timeout = _timeout(EXECUTION_TIMEOUT_S, budget)
        try:
            return self._client.query(
                query.sql,
                job_config=config,
                job_id=job_id,
                location=LOCATION,
                retry=None,
                timeout=timeout,
                job_retry=None,
            )
        except AMBIGUOUS_SUBMIT_ERRORS:
            logger.warning("bigquery submission ambiguous", extra={"job_id": job_id})
            return self._find_submitted(job_id, budget)
        except GoogleAPIError as error:
            raise QueryFailedError(f"BigQuery rejected {query.template_version}") from error

    def _find_submitted(self, job_id: str, budget: QueryBudget) -> bigquery.QueryJob:
        """Resolve an ambiguous submission by its own job ID. Never submits a second job."""
        timeout = _timeout(EXECUTION_TIMEOUT_S, budget)
        try:
            return self._client.get_job(
                job_id,
                location=LOCATION,
                retry=DEFAULT_RETRY.with_timeout(timeout),
                timeout=timeout,
            )
        except (GoogleAPIError, OSError) as error:
            raise QueryFailedError(
                "The query submission could not be confirmed, so it was not retried."
            ) from error

    def _collect(self, job: bigquery.QueryJob, budget: QueryBudget) -> list[ResultRow]:
        try:
            timeout = _timeout(EXECUTION_TIMEOUT_S, budget)
            result = job.result(
                max_results=MAX_RESULT_ROWS,
                retry=DEFAULT_RETRY.with_timeout(timeout),
                timeout=timeout,
                job_retry=None,
            )
            return [dict(row.items()) for row in result]
        except (TimeoutError, RetryError, QueryTimeoutError) as error:
            self._cancel(job.job_id)
            raise QueryTimeoutError(
                "The query did not finish in time and was cancelled."
            ) from error
        except OSError as error:
            self._cancel(job.job_id)
            raise QueryFailedError(
                "Lost contact with BigQuery while waiting for results."
            ) from error
        except GoogleAPIError as error:
            if _has_reason(error, BYTES_LIMIT_REASON):
                raise QueryBudgetError("The query hit the per-job byte cap.") from error
            raise QueryFailedError("The query failed in BigQuery.") from error

    def _cancel(self, job_id: str) -> None:
        try:
            self._client.cancel_job(job_id, location=LOCATION, timeout=CANCEL_TIMEOUT_S)
        except (GoogleAPIError, OSError):
            logger.warning("bigquery cancel failed", extra={"job_id": job_id})


def query_parameters(query: RenderedQuery) -> list[bigquery.ScalarQueryParameter]:
    """The rendered query's bound parameters, all DATE values."""
    return [
        bigquery.ScalarQueryParameter(name, "DATE", value)
        for name, value in query.parameters.items()
    ]


def _timeout(cap_s: float, budget: QueryBudget) -> float:
    remaining = budget.remaining_s()
    if remaining <= 0:
        raise QueryTimeoutError("The request deadline passed.")
    return min(cap_s, remaining)


def _has_reason(error: GoogleAPIError, reason: str) -> bool:
    return any(detail.get("reason") == reason for detail in getattr(error, "errors", None) or [])
