---
id: project-device
title: Device category breakdown
kind: project_definition
topic: device
tags: device, devices, device category, desktop, mobile, tablet, breakdown, platform
source_url: TECH_SPEC.md#overview-and-breakdown
reviewed: 2026-12-08
---
The device breakdown groups purchase rows by `device.category`, the device type GA4 records on each event. Values are trimmed and lowercased. The buckets `desktop`, `mobile` and `tablet` are kept. Placeholders, namely blanks, `<Other>`, `(not set)` and `(data deleted)`, become `unknown`, and any other value becomes `other`. Raw device strings never leave the query. Every bucket appears in both periods, with zero purchases when it has none, and a bucket whose purchases all lack an amount shows unavailable revenue. The buckets add up exactly to the overview's purchase events and recorded revenue, which the server checks before answering.
