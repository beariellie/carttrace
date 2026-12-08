from datetime import date

import httpx

from ui.app import (
    build_request,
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


def test_only_comparisons_offer_a_follow_up_scope() -> None:
    compare = {
        "intent": "compare",
        "focus": WEEK,
        "evidence": [{"kind": "overview"}, {"kind": "breakdown", "dimension": "device"}],
    }
    assert scope_of(compare, {}) == {"focus": WEEK, "breakdown": "device"}
    drilled = compare | {
        "evidence": [
            {"kind": "breakdown", "dimension": "device"},
            {"kind": "breakdown", "dimension": "first_user_medium"},
        ]
    }
    assert scope_of(drilled, {}) == {"focus": WEEK}
    assert scope_of({"intent": "definition", "focus": None, "evidence": []}, {}) is None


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
