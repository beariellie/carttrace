"""Synthetic nested GA4 event records with hand-calculated expected aggregates.

Milestone 2 runs the real SQL templates over these rows (as an inline ARRAY<STRUCT>) and
compares the output with EXPECTED. The expectations are worked out by hand below, never by
calling application code, so a bug in the metric layer cannot agree with itself.

Windows: baseline = 2020-12-01, focus = 2020-12-02 (one day each, GA4 export dates, UTC).

Sessions and the edge case each one covers:
  S1 (u1, 1001) baseline  full funnel, one purchase with 2 item lines (no row multiplication)
  S2 (u2, 1002) baseline  skips add_to_cart; device "Mobile " (trim/case); medium (data deleted)
  S3 (u3, 1003) baseline  purchase logged twice with the same transaction ID (decision D1)
  S4 (u4, 1004) baseline  two session_start rows; view and cart share a timestamp (tie excluded)
  S5 (u5, 1005) crosses midnight: starts in baseline, carts and buys on the focus date
  S6 (u6, 1006) focus     full funnel; $0 amount with NULL local revenue = missing (F1);
                          placeholder transaction ID; ga_session_id parameter repeated
  S7 (u1, 1007) focus     same user as S1, new session; skips cart and checkout; device " Smart TV "
  S8 (u8, none) focus     session_start without ga_session_id: invalid key, never counted
  S9 (u9, 900)  2020-11-30, outside both windows: must not appear in any total
"""

from datetime import UTC, datetime, timedelta
from typing import Any

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _micros(at: str) -> int:
    return (datetime.fromisoformat(at).replace(tzinfo=UTC) - EPOCH) // timedelta(microseconds=1)


def _event(
    name: str,
    at: str,
    user: str,
    session_id: int | None,
    *,
    device: str = "desktop",
    medium: str = "organic",
    transaction_id: str | None = None,
    usd: float | None = None,
    local: float | None = None,
    items: tuple[tuple[str, int, float], ...] = (),
    repeat_session_param: bool = False,
) -> dict[str, Any]:
    params = [{"key": "page_title", "value": {"int_value": None, "string_value": "Store"}}]
    if session_id is not None:
        copies = 2 if repeat_session_param else 1
        params += [
            {"key": "ga_session_id", "value": {"int_value": session_id, "string_value": None}}
        ] * copies
    return {
        "event_date": at[:10].replace("-", ""),
        "event_timestamp": _micros(at),
        "event_name": name,
        "user_pseudo_id": user,
        "event_params": params,
        "ecommerce": {
            "purchase_revenue_in_usd": usd,
            "purchase_revenue": local,
            "transaction_id": transaction_id,
        },
        "device": {"category": device},
        "traffic_source": {"medium": medium},
        "items": [
            {"item_id": item_id, "quantity": quantity, "item_revenue_in_usd": revenue}
            for item_id, quantity, revenue in items
        ],
    }


EVENTS: list[dict[str, Any]] = [
    # S1: complete funnel in baseline
    _event("session_start", "2020-12-01T10:00:00", "u1", 1001),
    _event("view_item", "2020-12-01T10:01:00", "u1", 1001),
    _event("add_to_cart", "2020-12-01T10:02:00", "u1", 1001),
    _event("begin_checkout", "2020-12-01T10:03:00", "u1", 1001),
    _event(
        "purchase",
        "2020-12-01T10:04:00",
        "u1",
        1001,
        transaction_id="T1",
        usd=50.0,
        local=50.0,
        items=(("SKU1", 1, 30.0), ("SKU2", 1, 20.0)),
    ),
    # S2: no add_to_cart
    _event("session_start", "2020-12-01T11:00:00", "u2", 1002),
    _event("view_item", "2020-12-01T11:01:00", "u2", 1002),
    _event("begin_checkout", "2020-12-01T11:02:00", "u2", 1002),
    _event(
        "purchase",
        "2020-12-01T11:03:00",
        "u2",
        1002,
        device="Mobile ",
        medium="(data deleted)",
        transaction_id="T2",
        usd=30.0,
        local=30.0,
        items=(("SKU3", 1, 30.0),),
    ),
    # S3: the same purchase logged twice
    _event("session_start", "2020-12-01T12:00:00", "u3", 1003),
    _event(
        "purchase",
        "2020-12-01T12:05:00",
        "u3",
        1003,
        medium="<Other>",
        transaction_id="T3",
        usd=20.0,
        local=20.0,
        items=(("SKU4", 1, 20.0),),
    ),
    _event(
        "purchase",
        "2020-12-01T12:05:01",
        "u3",
        1003,
        medium="<Other>",
        transaction_id="T3",
        usd=20.0,
        local=20.0,
        items=(("SKU4", 1, 20.0),),
    ),
    # S4: duplicate session_start; view and cart tie
    _event("session_start", "2020-12-01T13:00:00", "u4", 1004),
    _event("session_start", "2020-12-01T13:00:30", "u4", 1004),
    _event("view_item", "2020-12-01T13:01:00", "u4", 1004),
    _event("add_to_cart", "2020-12-01T13:01:00", "u4", 1004),
    # S5: crosses midnight
    _event("session_start", "2020-12-01T23:59:00", "u5", 1005),
    _event("view_item", "2020-12-01T23:59:30", "u5", 1005),
    _event("add_to_cart", "2020-12-02T00:00:30", "u5", 1005),
    _event("begin_checkout", "2020-12-02T00:01:00", "u5", 1005),
    _event(
        "purchase",
        "2020-12-02T00:02:00",
        "u5",
        1005,
        device="tablet",
        medium=" CPC",
        transaction_id="T5",
        usd=40.0,
        local=40.0,
        items=(("SKU5", 1, 10.0), ("SKU6", 1, 10.0), ("SKU7", 2, 20.0)),
    ),
    # S6: complete funnel in focus; missing amount written as 0
    _event("session_start", "2020-12-02T09:00:00", "u6", 1006, repeat_session_param=True),
    _event("view_item", "2020-12-02T09:01:00", "u6", 1006),
    _event("add_to_cart", "2020-12-02T09:02:00", "u6", 1006),
    _event("begin_checkout", "2020-12-02T09:03:00", "u6", 1006),
    _event(
        "purchase",
        "2020-12-02T09:04:00",
        "u6",
        1006,
        device="mobile",
        medium="referral",
        transaction_id="(not set)",
        usd=0.0,
        local=None,
    ),
    # S7: returning user u1, new session, skips cart and checkout
    _event("session_start", "2020-12-02T10:00:00", "u1", 1007),
    _event("view_item", "2020-12-02T10:01:00", "u1", 1007),
    _event(
        "purchase",
        "2020-12-02T10:02:00",
        "u1",
        1007,
        device=" Smart TV ",
        medium="(none)",
        transaction_id="T7",
        usd=25.0,
        local=25.0,
        items=(("SKU8", 1, 25.0),),
    ),
    # S8: invalid session key
    _event("session_start", "2020-12-02T11:00:00", "u8", None),
    # S9: outside both windows
    _event("session_start", "2020-11-30T12:00:00", "u9", 900),
    _event("purchase", "2020-11-30T12:01:00", "u9", 900, transaction_id="T9", usd=99.0, local=99.0),
]

# Hand calculations. Revenue is a decimal string, matching the response contract.
EXPECTED: dict[str, Any] = {
    "baseline_date": "2020-12-01",
    "focus_date": "2020-12-02",
    "overview": {
        # purchases: T1, T2, T3, T3 -> 4 rows; 50 + 30 + 20 + 20 = 120.00
        # valid-ID rows 4, distinct valid IDs 3 -> 1 duplicate row
        # session_start keys: S1, S2, S3, S4 (once), S5 -> 5
        "baseline": {
            "purchase_events": 4,
            "recorded_revenue_usd": "120.00",
            "missing_revenue_rows": 0,
            "duplicate_transaction_rows": 1,
            "sessions": 5,
            "invalid_key_starts": 0,
        },
        # purchases: T5, T6 (missing: 0 with NULL local), T7 -> 3 rows; 40 + 25 = 65.00
        # valid IDs T5, T7 (T6 is a placeholder) -> no duplicates
        # session_start keys: S6, S7 (S8 invalid, S5 started the day before) -> 2
        "focus": {
            "purchase_events": 3,
            "recorded_revenue_usd": "65.00",
            "missing_revenue_rows": 1,
            "duplicate_transaction_rows": 0,
            "sessions": 2,
            "invalid_key_starts": 1,
        },
    },
    "funnel": {
        # started S1-S5; viewed S1 S2 S4 S5; carted S1 (S4 tie, S5 cart is next day);
        # checked out S1 (S2 never carted); purchased S1.
        # purchase sessions S1 S2 S3, of which S2 and S3 skipped a stage -> 2
        "baseline": {
            "started": 5,
            "viewed": 4,
            "carted": 1,
            "checked_out": 1,
            "purchased": 1,
            "purchase_sessions_skipping_stage": 2,
            "invalid_key_events": 0,
        },
        # started S6 S7; viewed S6 S7; carted, checked out and purchased S6.
        # purchase sessions S5 S6 S7, of which S5 (no start in window) and S7 skipped -> 2
        # tracked-stage events with an invalid key: the S8 session_start -> 1
        "focus": {
            "started": 2,
            "viewed": 2,
            "carted": 1,
            "checked_out": 1,
            "purchased": 1,
            "purchase_sessions_skipping_stage": 2,
            "invalid_key_events": 1,
        },
    },
    # (purchase_events, recorded_revenue_usd or None when every amount is missing)
    "device": {
        "baseline": {
            "desktop": (3, "90.00"),
            "mobile": (1, "30.00"),
            "tablet": (0, "0"),
            "unknown": (0, "0"),
            "other": (0, "0"),
        },
        "focus": {
            "desktop": (0, "0"),
            "mobile": (1, None),
            "tablet": (1, "40.00"),
            "unknown": (0, "0"),
            "other": (1, "25.00"),
        },
    },
    "first_user_medium": {
        "baseline": {
            "organic": (1, "50.00"),
            "cpc": (0, "0"),
            "referral": (0, "0"),
            "email": (0, "0"),
            "(none)": (0, "0"),
            "unknown": (3, "70.00"),
            "other": (0, "0"),
        },
        "focus": {
            "organic": (0, "0"),
            "cpc": (1, "40.00"),
            "referral": (1, None),
            "email": (0, "0"),
            "(none)": (1, "25.00"),
            "unknown": (0, "0"),
            "other": (0, "0"),
        },
    },
}
