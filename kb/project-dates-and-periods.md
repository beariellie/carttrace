---
id: project-dates-and-periods
title: Dates and comparison periods
kind: project_definition
topic: export_dates
tags: dates, date, periods, period, week, baseline, focus, utc, time zone, coverage, comparison
source_url: TECH_SPEC.md#dates-and-windows
reviewed: 2026-12-08
---
Dates are GA4 export dates. In this sample `event_date` equals the UTC date of the event timestamp for every row, so dates are labelled "GA4 export date (UTC)". The sample covers 2020-11-01 to 2021-01-31. A question compares a focus period of 1 to 31 days with the baseline, the equal-length period that ends the day before the focus starts. The server derives the baseline, and both periods must fall inside the coverage. Relative phrases such as "yesterday" or "last week" have no meaning for this historical sample, so the agent asks for explicit dates.
