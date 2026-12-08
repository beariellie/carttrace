---
id: google-ecommerce-fields
title: Ecommerce fields on GA4 purchase events
kind: google_reference
topic:
tags: purchase events, purchases, revenue, purchase_revenue_in_usd, transaction_id, ecommerce, orders
source_url: https://support.google.com/analytics/answer/7029846
reviewed: 2026-12-08
---
In the GA4 BigQuery export, ecommerce events carry an `ecommerce` record. For purchases, `ecommerce.transaction_id` holds the transaction identifier and `ecommerce.purchase_revenue_in_usd` holds the purchase revenue converted to US dollars. `ecommerce.purchase_revenue` holds the same value in the property's local currency. Product details sit in the separate repeated `items` record, one entry per item line, with fields such as `item_id`, `quantity` and `item_revenue_in_usd`. The export is event-level data. Totals such as purchases or revenue are not stored and must be calculated by aggregating event rows.
