---
id: google-traffic-source
title: The traffic_source fields describe first-user acquisition
kind: google_reference
topic:
tags: first user medium, acquisition, medium, channel, traffic_source, marketing, attribution, source
source_url: https://support.google.com/analytics/answer/7029846
reviewed: 2026-12-08
---
In the GA4 BigQuery export, the `traffic_source` record (`name`, `medium` and `source`) holds the campaign details that first acquired the user. Google documents these as user-level, first-touch fields. They do not change for later sessions and do not describe the session or the last click before a purchase. This project does not rely on the newer session-level or last-click traffic fields. Any analysis that groups by `traffic_source.medium` therefore answers how purchasers were originally acquired, not which channel brought a particular visit.
