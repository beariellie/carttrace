# Dataset validation: GA4 obfuscated sample

**Checked:** 2026-12-07, with `scripts/eda.py` against `bigquery-public-data.ga4_obfuscated_sample_ecommerce` in `US`.
**Raw aggregate output:** [eda-results.md](eda-results.md). This is 20 probes and about 9.0 GiB processed in total, inside the BigQuery sandbox free tier.
**Scope:** aggregate counts only. No events, user IDs, session IDs or transaction IDs were stored.

## 1. Coverage and schema

| Check | Result | Consequence |
|---|---|---|
| Daily shards | 92 tables, `events_20201101` to `events_20210131`. None missing, none extra. | Every window inside the documented range has full coverage. Missing-shard handling stays as a defensive path. |
| Shard vs `event_date` | 0 rows have an `event_date` different from their table suffix. | Pruning on `_TABLE_SUFFIX` and filtering on `event_date` select the same rows. |
| Calendar | `event_date` equals the **UTC** date of `event_timestamp` for 100% of rows. It differs from the US-Pacific date for 33%. | Label dates "GA4 export date (UTC in this sample)". No timezone conversion is needed. |
| Required fields | All present in all 92 shards with the expected types. `purchase_revenue_in_usd` is FLOAT64, `ga_session_id` is in `event_params.value.int_value`, and `items` is a repeated record. | Templates can rely on them. |
| Fields to avoid | `batch_*`, `session_traffic_source_last_click`, `collected_traffic_source` and `items.item_params` are absent everywhere. | Confirms spec §2. |
| Volume | 4.30 M events and 5,692 purchase events. Daily events range from 21,355 (2020-12-25) to 92,199 (2020-12-08), with a median of 44,756. | Small dataset. A full-range scan of the widest columns is about 1 GiB. |

## 2. Findings that change the spec

### F1. A "$0 purchase" is a missing amount, not a free order

All 450 purchase rows with `purchase_revenue_in_usd = 0` also have:
- a placeholder transaction ID,
- `ecommerce.purchase_revenue` NULL,
- `event_value_in_usd` NULL,
- no item revenue.

Rows with a real amount average $63–72. `purchase_revenue_in_usd` is **never NULL**: the obfuscation writes 0 where the value is missing.

| Month | Purchase events | Missing amount (shown as $0) | Share missing |
|---|---|---|---|
| 2020-11 | 2,054 | 56 | 2.7% |
| 2020-12 | 2,434 | 94 | 3.9% |
| 2021-01 | 1,204 | 300 | **24.9%** |

**Change:** an amount counts as **missing** when it is NULL, cannot be cast, *or* when `purchase_revenue_in_usd = 0 AND ecommerce.purchase_revenue IS NULL`. The spec's partial-coverage rules (recorded subtotal, missing count, `partial` status) then apply as written. Without this rule, 300 of January's 1,204 purchase events (24.9%) would count as $0 sales. January's recorded revenue is $57,350; what those 300 purchases were worth is unknown, so no dollar shortfall can be stated. Reading them as real $0 sales would present a tracking gap as a business finding.

### F2. Transaction IDs repeat, mostly in November

- Placeholder IDs: 883 `(not set)` and 23 NULL, out of 5,692 purchase rows.
- Valid IDs that appear on more than one purchase row: 2020-11 has 287 IDs (282 twice, 4 three times, 1 four times), 2020-12 has 29, and 2021-01 has 10.
- In 94% of these, every row repeats the same amount, which looks like a double-logged purchase.
- 2020-11 also has 456 rows with a placeholder ID but a real amount. December and January have none.

**Decision D1 (adopted, see below):** the spec counts purchases and revenue at **event grain**, which matches GA4 reports. In November 284 of 2,054 purchase rows (13.8%) repeat a valid transaction ID already counted, and 456 more carry a placeholder ID that cannot be checked; event grain counts every such row. The effect in dollars was not measured: it would need a stated deduplication rule and a separate calculation. See the decision list below.

### F3. 42% of purchasing sessions have no recorded `add_to_cart` before the purchase

There are 4,848 sessions with a purchase. This is how many contain each earlier stage *before* the purchase:

| Stage | Present before purchase | Share |
|---|---|---|
| `session_start` | 4,744 | 97.9% |
| `view_item` | 4,673 | 96.4% |
| `add_to_cart` | 2,817 | **58.1%** |
| `begin_checkout` | 4,845 | 99.9% |

So 2,031 of 4,848 purchasing sessions (41.9%) have no recorded `add_to_cart` before their first purchase; most (58.1%) do. Exact timestamp ties with the purchase are negligible (1 session), so the gap is a missing event, not a tie. The data cannot say whether the event was never logged or the shopper bought without the cart.

As a result, the strict ordered funnel in spec §3 keeps only part of the purchasers:

| Month | Started | Viewed | Carted | Checked out | Purchased (strict) | Purchase events |
|---|---|---|---|---|---|---|
| 2020-11 | 106,550 | 25,196 | 2,044 | 818 | 414 | 2,054 |
| 2020-12 | 131,793 | 27,347 | 7,908 | 2,845 | 1,522 | 2,434 |
| 2021-01 | 116,514 | 22,428 | 4,090 | 1,416 | 798 | 1,204 |

November's cart rate (8% of viewers) against December's (29%) suggests `add_to_cart` tracking changed during the sample.

**Decision D2 (adopted):** see below.

### F4. Acquisition medium has two more placeholders

On purchase rows the labels are `organic` 1,572, `referral` 1,258, `(none)` 1,251, **`(data deleted)` 839**, **`<other>` 606** and `cpc` 166. There is no `email`, which stays as an empty bucket.

**Change:** add `(data deleted)` to the placeholder list so it maps to `unknown`. Together with `<Other>`, about 24% of purchase revenue falls in `unknown`. The breakdown should say so clearly.

Device labels are clean: `desktop` 3,226, `mobile` 2,355, `tablet` 111, with no placeholders.

### F5. Session keys are clean but have edge cases

- **Session IDs:** all 354,970 `session_start` rows have exactly one positive integer `ga_session_id`, with no placeholder user IDs. This gives 354,857 distinct keys.
- **Repeated starts:** 105 keys have more than one `session_start`. The spec's deduplication handles this.
- **Midnight spans:** 845 keys have events on more than one date. No key *starts* on two dates.
- **No start in the data:** 5,272 keys have events but no `session_start`. These are sessions that begin before 2020-11-01 or whose start was not captured. The spec counts them in no session total, which is correct.
- **All events carry the key:** every event type has `ga_session_id` on 100% of rows.
- **Timestamp ties:** 3.2% of (session, timestamp) groups mix two funnel stages. The strict `>` rule excludes these, and the UI must disclose it (spec already requires this).

### F6. Amounts are whole dollars and don't reconcile with items

Every purchase amount is a whole number of dollars. 1,001 rows differ from the sum of their item revenue by $1 or more. This confirms the spec's choice to use `purchase_revenue_in_usd` and never item totals.

## 3. Weekly series and demo-story candidates

Monday-start weeks. These revenue figures include F1's missing amounts as $0, so the live implementation must recompute them with coverage counts.

| Week of | Sessions | Purchase events | Revenue (USD, raw) |
|---|---|---|---|
| 2020-11-30 | 30,764 | 645 | 42,948 |
| 2020-12-07 | 38,125 | 865 | 59,865 |
| 2020-12-14 | 33,080 | 686 | 47,302 |
| 2020-12-21 | 21,840 | 257 | 14,716 |
| 2020-12-28 | 20,245 | 164 | 10,267 |
| 2021-01-25 | 25,543 | 343 | 5,546 (mostly missing amounts, F1) |

- **Candidate A (recommended): holiday drop.** Focus 2020-12-21..27 against baseline 2020-12-14..20. Revenue is about −69%, sessions −34% and purchases −63%. December has low missing-amount rates and the drop has an obvious real-world explanation, which suits a descriptive (non-causal) investigation.
- **Candidate B: early-December surge.** Focus 2020-12-07..13 against 2020-11-30..12-06. Revenue is about +39% and sessions +24%.
- **Avoid late January for revenue stories.** Its apparent collapse is mostly missing amounts.

Pick the final story only after the live gold cases confirm it with full coverage counts (spec §1).

## 4. Decisions

| # | Decision | Status |
|---|---|---|
| — | Treat `$0 + NULL local revenue` as a missing amount (F1) | Adopted. It fixes a correctness bug. |
| — | Add `(data deleted)` to placeholders (F4) | Adopted |
| — | Label the calendar as UTC (§1) | Adopted |
| — | Steer the demo story away from late January (F1) | Adopted |
| D1 | Purchase grain when transaction IDs repeat (F2) | **Adopted 2026-12-07:** keep event grain to match GA4, and add a `duplicate_transaction_rows` quality counter with a warning when it is above zero. |
| D2 | Funnel with sparse `add_to_cart` (F3) | **Adopted 2026-12-07:** keep the strict funnel as specified, and add a `purchase_sessions_skipping_stage` counter plus a disclosure on the funnel view. |

## 5. Template verification (milestone 2)

Run on 2026-12-07 with `uv run pytest -m live` (operator credentials, BigQuery sandbox). Aggregates only.

**Semantic checks.** The three templates (`overview@1`, `breakdown@1` for both dimensions, `funnel@1`) were run over the synthetic events in `tests/fixtures/ga4_synthetic.py`, inlined as a typed `ARRAY<STRUCT>` in place of the export scan. Every hand-calculated value matched: purchase rows at event grain, F1 missing amounts, duplicate transaction rows, the repeated `ga_session_id`, the invalid key, the strict-tie and midnight-crossing funnel cases, and the device and medium buckets. These runs scan 0 bytes.

**Dry-run estimates** with the exact rendered SQL and parameters:

| Template | One day per window (2020-12-20..21) | Paired weeks (2020-12-14..27) |
|---|---|---|
| `overview@1` | 17.3 MiB | 147.0 MiB |
| `breakdown@1` device | 2.2 MiB | 18.5 MiB |
| `breakdown@1` medium | 2.3 MiB | 19.0 MiB |
| `funnel@1` | 17.7 MiB | 150.4 MiB |

Suffix pruning works: the scan grows with the number of daily shards in the comparison. The largest allowed comparison (two 31-day windows) should stay under about 0.7 GiB, well inside the 5 GiB per-job cap. The cap can be tightened once that range has been dry-run too.

**Real overview, holiday drop.** Focus 2020-12-21..27 against baseline 2020-12-14..20. Purchase events, recorded revenue and sessions match the independent EDA weekly series exactly. 154,132,646 bytes were processed.

| Period | Purchase events | Recorded revenue (USD) | Missing amounts | Duplicate transaction rows | Sessions | Invalid-key starts |
|---|---|---|---|---|---|---|
| Baseline | 686 | 47,302 | 15 | 8 | 33,080 | 0 |
| Focus | 257 | 14,716 | 8 | 3 | 21,840 | 0 |

Both windows have some missing amounts, so a live revenue comparison for this case is reported as partial, with recorded subtotals.
