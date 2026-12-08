---
id: project-sessions
title: Sessions
kind: project_definition
topic: sessions
tags: sessions, session, visits, visit, session_start, ga_session_id, session key
source_url: TECH_SPEC.md#3-metric-and-date-contracts
reviewed: 2026-12-08
---
A session is a distinct pair of pseudonymous user ID and `ga_session_id` that has a `session_start` event in the period. The session ID is read from the event's parameters without multiplying event rows. It counts only when it is the single distinct positive integer among the event's `ga_session_id` values, so repeated copies of the same ID count once and contradictory values make the key invalid. Placeholder user IDs such as blanks or `(not set)` are rejected. Each period is counted as its own cohort of distinct sessions, so daily counts are never added together to get a weekly total. Session starts with an invalid key are reported as a quality counter instead of being guessed.
