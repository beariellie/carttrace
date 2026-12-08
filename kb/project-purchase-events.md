---
id: project-purchase-events
title: Purchase events
kind: project_definition
topic: purchase_events
tags: purchase events, purchases, orders, order count, transactions, transaction_id, duplicates
source_url: TECH_SPEC.md#3-metric-and-date-contracts
reviewed: 2026-12-08
---
Purchase events count every row whose event name is `purchase` in the period, matching how GA4 reports count purchases. In this sample some transactions are logged more than once with the same transaction ID, mostly in November 2020. The project keeps the count at event grain and reports a separate quality counter, `duplicate_transaction_rows`: purchase rows with a valid transaction ID minus the number of distinct valid IDs. When that counter is above zero, the answer warns that some purchases appear to be logged more than once. Transaction IDs are used only inside the aggregate query and never appear in results. Placeholder IDs, such as blanks or `(not set)`, are not treated as valid IDs.
