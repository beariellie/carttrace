---
id: project-item-grain
title: Event grain versus item grain
kind: project_definition
topic:
tags: items, item, products, quantity, grain, line items, item revenue, purchase events
source_url: docs/dataset-validation.md#f6-amounts-are-whole-dollars-and-dont-reconcile-with-items
reviewed: 2026-12-08
---
A purchase event can list several products in its repeated `items` record. Joining events to items would repeat the event once per item line and inflate purchase counts and revenue. The project's core metrics therefore stay at event grain for purchases and revenue, and at session grain for sessions and the funnel. Item lists are never unnested in the metric queries. In this sample purchase amounts are whole dollars and do not reliably match the sum of item revenues, so item totals are not used as a substitute for a missing purchase amount.
