---
id: google-session-id
title: How GA4 identifies a session in the BigQuery export
kind: google_reference
topic:
tags: sessions, session, visits, ga_session_id, session_start, event_params, user_pseudo_id
source_url: https://support.google.com/analytics/answer/7029846
reviewed: 2026-12-08
---
The GA4 BigQuery export stores one row per event. It has no session table. Session context travels on each event as an entry in the repeated `event_params` record, where the key `ga_session_id` holds an integer in `value.int_value`. A `session_start` event marks the beginning of a session. Google's sample queries identify a session by combining `user_pseudo_id`, the pseudonymous device or browser identifier, with `ga_session_id`, because the session ID alone is not unique across users. Because parameters are nested, reading `ga_session_id` needs a subquery over `event_params`. A plain join would repeat the event row once per parameter.
