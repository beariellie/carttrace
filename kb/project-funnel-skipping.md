---
id: project-funnel-skipping
title: Purchases that skip funnel steps
kind: project_definition
topic:
tags: funnel, purchases, add to cart, skipped steps, undercount, conversion, purchase_sessions_skipping_stage
source_url: docs/dataset-validation.md#f3-most-purchasing-sessions-skip-add_to_cart
reviewed: 2026-12-08
---
In this sample many sessions that purchase never log an `add_to_cart` before the purchase. The aggregate data check found this for about 42% of purchasing sessions. The strict funnel therefore undercounts purchasers: such a purchase still counts as a purchase event, but the session does not reach the funnel's purchase stage. The project keeps the strict definition so stage rates stay comparable, and reports `purchase_sessions_skipping_stage` for each period: valid sessions with a purchase in the period that did not complete every earlier step. Every funnel answer discloses this. The largest step-rate decline is only named where both periods have at least 20 sessions at the previous step.
