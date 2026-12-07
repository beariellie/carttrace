# EDA results: GA4 obfuscated sample

Generated 2026-12-07 04:07 UTC by `scripts/eda.py`. Aggregate-only. Estimated bytes processed in total: 9.04 GiB.

## shard_coverage

**Question:** Do all 92 daily tables (2020-11-01..2021-01-31) exist, and are there any others?

Estimated bytes: 10.0 MiB

| shard_tables | first_suffix | last_suffix | missing_expected_days | unexpected_tables |
|---|---|---|---|---|
| 92 | 20201101 | 20210131 | 0 | 0 |

## schema_fields

**Question:** Which fields the spec relies on (or avoids) exist, with what type, in how many shards?

Estimated bytes: 10.0 MiB

| path | data_type | shards |
|---|---|---|
| batch_event_index | ABSENT | 0 |
| batch_ordering_id | ABSENT | 0 |
| batch_page_id | ABSENT | 0 |
| collected_traffic_source | ABSENT | 0 |
| device.category | STRING | 92 |
| ecommerce.purchase_revenue | FLOAT64 | 92 |
| ecommerce.purchase_revenue_in_usd | FLOAT64 | 92 |
| ecommerce.transaction_id | STRING | 92 |
| event_date | STRING | 92 |
| event_name | STRING | 92 |
| event_params.key | STRING | 92 |
| event_params.value.int_value | INT64 | 92 |
| event_params.value.string_value | STRING | 92 |
| event_timestamp | INT64 | 92 |
| event_value_in_usd | FLOAT64 | 92 |
| items | ARRAY<STRUCT<item_id STRING, item_name STRING, item_brand STRING, item_variant STRING, item_category STRING, item_category2 STRING, item_category3 STRING, item_category4 STRING, item_category5 STRING, price_in_usd FLOAT64, price FLOAT64, quantity INT64, item_revenue_in_usd FLOAT64, item_revenue FLOAT64, item_refund_in_usd FLOAT64, item_refund FLOAT64, coupon STRING, affiliation STRING, location_id STRING, item_list_id STRING, item_list_name STRING, item_list_index STRING, promotion_id STRING, promotion_name STRING, creative_name STRING, creative_slot STRING>> | 92 |
| items.item_id | STRING | 92 |
| items.item_params | ABSENT | 0 |
| items.item_revenue_in_usd | FLOAT64 | 92 |
| items.quantity | INT64 | 92 |
| session_traffic_source_last_click | ABSENT | 0 |
| traffic_source.medium | STRING | 92 |
| traffic_source.source | STRING | 92 |
| user_pseudo_id | STRING | 92 |

## monthly_volume

**Question:** How big is the data per month, and does each row's event_date match its shard?

Estimated bytes: 125.7 MiB

| month | days | events | users | rows_outside_own_shard |
|---|---|---|---|---|
| 202011 | 30 | 1,472,712 | 79,421 | 0 |
| 202012 | 31 | 1,612,725 | 104,315 | 0 |
| 202101 | 31 | 1,210,147 | 94,790 | 0 |

## daily_volume_spread

**Question:** How even is daily volume (any near-empty days that would distort a comparison)?

Estimated bytes: 41.0 MiB

| days | min_events | median_events | max_events | quietest_day | busiest_day |
|---|---|---|---|---|---|
| 92 | 21,355 | 44,756 | 92,199 | 20201225 | 20201208 |

## timezone_offset

**Question:** Is event_date the UTC date of event_timestamp, or a property-local date?

Estimated bytes: 73.7 MiB

| events | share_differs_from_utc_date | share_differs_from_pacific_date |
|---|---|---|
| 4,295,584 | 0.0 | 0.3335 |

## event_names

**Question:** Which events exist, how often, and which ones carry a session key?

Estimated bytes: 864.4 MiB

| event_name | events | share_with_session_id |
|---|---|---|
| page_view | 1,350,428 | 1.0 |
| user_engagement | 1,058,721 | 1.0 |
| scroll | 493,072 | 1.0 |
| view_item | 386,068 | 1.0 |
| session_start | 354,970 | 1.0 |
| first_visit | 257,462 | 1.0 |
| view_promotion | 190,104 | 1.0 |
| add_to_cart | 58,543 | 1.0 |
| begin_checkout | 38,757 | 1.0 |
| select_item | 31,007 | 1.0 |
| view_search_results | 26,172 | 1.0 |
| add_shipping_info | 19,722 | 1.0 |
| add_payment_info | 13,899 | 1.0 |
| select_promotion | 9,450 | 1.0 |
| purchase | 5,692 | 1.0 |
| click | 1,446 | 1.0 |
| view_item_list | 71 | 1.0 |

## session_id_quality

**Question:** On session_start rows: is ga_session_id present, unique, integer and positive?

Estimated bytes: 1,483.8 MiB

| session_start_events | missing_session_id | repeated_session_id_param | conflicting_session_ids | string_typed_session_id | nonpositive_session_id | placeholder_user_id | distinct_valid_session_keys |
|---|---|---|---|---|---|---|---|
| 354,970 | 0 | 0 | 0 | 0 | 0 | 0 | 354,857 |

## session_key_shape

**Question:** Do session keys start more than once, start on several dates, or span midnight?

Estimated bytes: 990.1 MiB

| session_keys_with_any_event | keys_without_session_start | keys_with_multiple_starts | keys_starting_on_multiple_dates | keys_spanning_multiple_dates |
|---|---|---|---|---|
| 360,129 | 5,272 | 105 | 0 | 845 |

## purchase_quality

**Question:** Per month: purchase rows, revenue coverage, and transaction-ID health.

Estimated bytes: 102.3 MiB

| month | purchase_events | null_revenue_usd | zero_revenue_usd | negative_revenue_usd | revenue_usd | null_local_revenue | null_event_value_usd | placeholder_transaction_id | distinct_valid_transactions | duplicate_rows_among_valid_ids |
|---|---|---|---|---|---|---|---|---|---|---|
| 202011 | 2,054 | 0 | 56 | 0 | 144,260.00 | 56 | 56 | 512 | 1,258 | 284 |
| 202012 | 2,434 | 0 | 94 | 0 | 160,555.00 | 94 | 94 | 94 | 2,310 | 30 |
| 202101 | 1,204 | 0 | 300 | 0 | 57,350.00 | 300 | 300 | 300 | 894 | 10 |

## transaction_id_labels

**Question:** What do placeholder transaction IDs look like (category counts only, no IDs)?

Estimated bytes: 61.2 MiB

| transaction_id_kind | purchase_events |
|---|---|
| looks valid | 4,786 |
| (not set) | 883 |
| NULL | 23 |

## device_on_purchases

**Question:** Raw device.category labels on purchase rows (before bucketing).

Estimated bytes: 88.6 MiB

| device_category | purchase_events | revenue_usd |
|---|---|---|
| desktop | 3,226 | 208,815.00 |
| mobile | 2,355 | 146,768.00 |
| tablet | 111 | 6,582.00 |

## medium_on_purchases

**Question:** Raw traffic_source.medium (first-user medium) labels on purchase rows.

Estimated bytes: 91.5 MiB

| first_user_medium | purchase_events | revenue_usd |
|---|---|---|
| organic | 1,572 | 104,007.00 |
| referral | 1,258 | 83,521.00 |
| (none) | 1,251 | 79,650.00 |
| (data deleted) | 839 | 50,461.00 |
| <other> | 606 | 35,470.00 |
| cpc | 166 | 9,056.00 |

## item_grain

**Question:** How many items does a purchase carry, and are quantities populated?

Estimated bytes: 999.9 MiB

| purchase_events | purchases_without_items | avg_items_per_purchase | max_items_per_purchase | items_null_quantity |
|---|---|---|---|---|
| 5,692 | 2 | 2.81 | 30 | 448 |

## funnel_timestamp_ties

**Question:** How often do two different funnel events share a session key and exact timestamp?

Estimated bytes: 981.9 MiB

| key_timestamp_groups | groups_mixing_stages |
|---|---|
| 817,775 | 26,255 |

## weekly_series

**Question:** Week-over-week totals (Monday weeks), to spot a good demo story.

Estimated bytes: 990.1 MiB

| week | sessions | purchase_events | revenue_usd |
|---|---|---|---|
| 2020-10-26 | 2,594 | 14 | 773.00 |
| 2020-11-02 | 24,672 | 291 | 21,820.00 |
| 2020-11-09 | 22,226 | 364 | 23,624.00 |
| 2020-11-16 | 25,632 | 565 | 38,156.00 |
| 2020-11-23 | 26,912 | 679 | 47,897.00 |
| 2020-11-30 | 30,764 | 645 | 42,948.00 |
| 2020-12-07 | 38,125 | 865 | 59,865.00 |
| 2020-12-14 | 33,080 | 686 | 47,302.00 |
| 2020-12-21 | 21,840 | 257 | 14,716.00 |
| 2020-12-28 | 20,245 | 164 | 10,267.00 |
| 2021-01-04 | 28,715 | 170 | 9,465.00 |
| 2021-01-11 | 27,389 | 254 | 13,188.00 |
| 2021-01-18 | 27,120 | 395 | 26,598.00 |
| 2021-01-25 | 25,543 | 343 | 5,546.00 |

## ordered_funnel_by_month

**Question:** Strictly ordered session funnel per month (start → view → cart → checkout → purchase).

Estimated bytes: 1,022.8 MiB

| month | started | viewed | carted | checked_out | purchased |
|---|---|---|---|---|---|
| 202011 | 106,550 | 25,196 | 2,044 | 818 | 414 |
| 202012 | 131,793 | 27,347 | 7,908 | 2,845 | 1,522 |
| 202101 | 116,514 | 22,428 | 4,090 | 1,416 | 798 |

## zero_revenue_rows

**Question:** Are $0 purchase rows real $0 orders or masked missing values?

Estimated bytes: 102.3 MiB

| month | revenue_is_zero | purchase_events | placeholder_transaction_id | null_local_revenue | avg_item_revenue_usd | avg_purchase_revenue_usd |
|---|---|---|---|---|---|---|
| 202011 | 0 | 1,998 | 456 | 0 | 72.23 | 72.20 |
| 202011 | 1 | 56 | 56 | 56 | null | 0.00 |
| 202012 | 0 | 2,340 | 0 | 0 | 68.59 | 68.61 |
| 202012 | 1 | 94 | 94 | 94 | null | 0.00 |
| 202101 | 0 | 904 | 0 | 0 | 63.38 | 63.44 |
| 202101 | 1 | 300 | 300 | 300 | null | 0.00 |

## duplicate_transactions

**Question:** For valid transaction IDs: how many rows each, and do duplicates repeat the amount?

Estimated bytes: 186.9 MiB

| month | rows_per_id | transaction_ids | same_amount_every_row | spread_over_users |
|---|---|---|---|---|
| 202011 | 1 | 971 | 971 | 0 |
| 202011 | 2 | 282 | 275 | 7 |
| 202011 | 3 | 4 | 2 | 2 |
| 202011 | 4 | 1 | 1 | 0 |
| 202012 | 1 | 2,275 | 2,275 | 0 |
| 202012 | 2 | 26 | 22 | 4 |
| 202012 | 3 | 3 | 2 | 1 |
| 202101 | 1 | 879 | 879 | 0 |
| 202101 | 2 | 10 | 9 | 1 |

## purchase_predecessors

**Question:** Why do so few purchases complete the strict funnel? Check each earlier stage.

Estimated bytes: 981.9 MiB

| stage_name | purchase_sessions | has_stage_in_session | has_stage_before_purchase | only_tied_with_purchase |
|---|---|---|---|---|
| add_to_cart | 4,848 | 2,848 | 2,817 | 0 |
| begin_checkout | 4,848 | 4,845 | 4,845 | 0 |
| session_start | 4,848 | 4,745 | 4,744 | 1 |
| view_item | 4,848 | 4,698 | 4,673 | 0 |

## revenue_vs_items

**Question:** Does purchase_revenue_in_usd agree with the sum of item revenue on the same row?

Estimated bytes: 53.5 MiB

| purchase_events | no_item_revenue | within_1_usd | differs_by_1_usd_or_more | non_whole_dollar_amounts |
|---|---|---|---|---|
| 5,692 | 450 | 4,241 | 1,001 | 0 |
