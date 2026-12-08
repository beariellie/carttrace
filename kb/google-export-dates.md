---
id: google-export-dates
title: Dates and timestamps in the GA4 export
kind: google_reference
topic:
tags: dates, date, time zone, timezone, utc, event_date, event_timestamp, daily tables, periods
source_url: https://support.google.com/analytics/answer/7029846
reviewed: 2026-12-08
---
The GA4 export writes one table per day, named `events_YYYYMMDD`, and a wildcard such as `events_*` with a `_TABLE_SUFFIX` filter reads a range of days. Each row has `event_date`, a `YYYYMMDD` string for the day the event was logged, and `event_timestamp`, the event time in microseconds in UTC. Google documents `event_date` as following the property's reporting time zone. Ordering events within a session should use the timestamp, and identical timestamps can occur. Filtering on the table suffix limits how much data a query scans.
