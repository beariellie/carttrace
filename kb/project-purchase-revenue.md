---
id: project-purchase-revenue
title: Purchase revenue
kind: project_definition
topic: purchase_revenue
tags: purchase revenue, revenue, sales, usd, dollars, missing amounts, partial coverage
source_url: TECH_SPEC.md#3-metric-and-date-contracts
reviewed: 2026-12-08
---
Purchase revenue sums `ecommerce.purchase_revenue_in_usd` over purchase event rows, converted to an exact decimal before summing. An amount that is missing or cannot be read counts as missing. So does an amount of exactly 0 when the local-currency revenue is empty, because this sample writes 0 where the amount is absent. With no purchases revenue is 0. With purchases whose amounts are all missing, revenue is reported as unavailable instead of $0. With some amounts missing, the answer gives the recorded subtotal, the number of missing rows, and marks the comparison as partial. The project never substitutes item totals, local currency or other value fields, and rounds only for display.
