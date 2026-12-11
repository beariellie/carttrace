from datetime import date

import httpx

from ui.app import (
    build_request,
    describe_scope,
    error_message,
    escape_markdown,
    evidence_table,
    format_value,
    investigate,
    scope_of,
    source_line,
)

WEEK = {"start": "2020-12-21", "end": "2020-12-27"}


def test_markdown_from_the_api_is_rendered_literally() -> None:
    assert escape_markdown("**bold** [link](http://x) `code` $5 <b>") == (
        r"\*\*bold\*\* \[link\]\(http://x\) \`code\` \$5 \<b\>"
    )


def test_the_request_has_only_what_the_user_chose() -> None:
    focus = (date(2020, 12, 21), date(2020, 12, 27))
    assert build_request(" Why? ", focus, "device", None) == {
        "question": "Why?",
        "focus": WEEK,
        "breakdown": "device",
    }
    assert build_request("And by device?", None, "none", {"focus": WEEK}) == {
        "question": "And by device?",
        "previous_scope": {"focus": WEEK},
    }


def test_the_follow_up_scope_is_the_one_the_api_returned() -> None:
    assert scope_of({"scope": {"focus": WEEK, "breakdown": None}}) == {
        "focus": WEEK,
        "breakdown": None,
    }
    # An answer with no reusable scope clears the previous one instead of keeping it.
    assert scope_of({"intent": "definition", "scope": None}) is None


def test_the_follow_up_control_shows_the_dates_it_will_send() -> None:
    labels = {"device": "Device category"}
    scope = {"focus": {"start": "2020-12-14", "end": "2020-12-20"}, "breakdown": "device"}
    assert describe_scope(scope, labels) == "2020-12-14 to 2020-12-20, device category"
    assert describe_scope(None, labels) == "no reusable period yet"


def test_numbers_are_grouped_and_missing_values_marked() -> None:
    assert format_value(22100) == "22,100"
    assert format_value("-32739.50") == "-32,739.50"
    assert format_value("850") == "850"
    assert format_value(None) == "—"
    assert format_value("desktop") == "desktop"


def test_evidence_tables_use_readable_headers() -> None:
    evidence = {"rows": [{"bucket": "desktop", "revenue_usd_delta": "-20459.75"}]}
    assert evidence_table(evidence) == [{"Bucket": "desktop", "Revenue USD change": "-20,459.75"}]


def test_only_https_sources_become_links() -> None:
    google = {"id": "D2", "title": "Ref", "url": "https://support.google.com/a", "reviewed": None}
    assert "[https://support\\.google\\.com/a](https://support.google.com/a)" in source_line(google)
    local = {"id": "D1", "title": "Card", "url": "javascript:alert(1)", "reviewed": "2026-12-08"}
    line = source_line(local)
    assert "](" not in line and "repository file" in line and "reviewed 2026-12-08" in line


def client(handler) -> httpx.Client:
    return httpx.Client(base_url="http://api.test", transport=httpx.MockTransport(handler))


def test_api_errors_show_the_service_message() -> None:
    body = {"error": {"code": "busy", "message": "Too many requests.", "request_id": "r1"}}
    response, error = investigate(
        client(lambda request: httpx.Response(429, json=body)), {"question": "q"}
    )
    assert response is None and error == "Too many requests. (code busy, request r1)"
    assert error_message(httpx.Response(502, text="bad gateway")) == (
        "The API answered with HTTP 502."
    )


def test_an_unreachable_api_is_reported() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    response, error = investigate(client(refuse), {"question": "q"})
    assert response is None and "not reachable" in error
