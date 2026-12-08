---
id: project-first-user-medium
title: First-user acquisition medium breakdown
kind: project_definition
topic: first_user_medium
tags: first user medium, acquisition, medium, channel, organic, cpc, referral, email, breakdown, attribution
source_url: TECH_SPEC.md#overview-and-breakdown
reviewed: 2026-12-08
---
The acquisition breakdown groups purchase rows by `traffic_source.medium`, labelled "First-user acquisition medium" because it describes how each purchaser was first acquired. Values are trimmed and lowercased. The buckets `organic`, `cpc`, `referral`, `email` and `(none)` are kept. Placeholders, namely blanks, `<Other>`, `(not set)` and `(data deleted)`, become `unknown`, and any other value becomes `other`. Every bucket appears in both periods, with zero when it has no purchases. Unknown is a real reporting bucket. Buckets add up exactly to the overview totals. Highlighting the bucket that moved most does not show that the medium caused the change.
