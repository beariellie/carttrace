"""Opt-in BigQuery checks. They need ADC and BQ_PROJECT_ID, and run only with `-m live`."""

import os

import pytest
from google.cloud import bigquery

from investigator.analytics.registry import LOCATION


@pytest.fixture(scope="session")
def bq_client() -> bigquery.Client:
    project = os.environ.get("BQ_PROJECT_ID")
    if not project:
        pytest.skip("BQ_PROJECT_ID is not set: live BigQuery checks skipped")
    return bigquery.Client(project=project, location=LOCATION)
