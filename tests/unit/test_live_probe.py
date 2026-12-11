from uuid import uuid4

from investigator.config import DEFAULT_KB_DIR, Settings, build_investigator
from investigator.contracts import InvestigationRequest
from investigator.domain import Mode
from scripts.live_probe import EXPECT, WEEK, route_failures

FIXTURE = build_investigator(Settings(mode=Mode.FIXTURE, kb_dir=DEFAULT_KB_DIR))


def test_every_probe_request_has_an_expected_route() -> None:
    from investigator.catalog import EXAMPLES
    from scripts.live_probe import EXTRA

    assert {example.id for example in EXAMPLES} | {name for name, _ in EXTRA} == set(EXPECT)


def test_a_clarification_on_a_supported_question_fails_the_probe() -> None:
    # No jobs and no broken citations, but the wrong route: this must not pass.
    unanswered = InvestigationRequest(question="How did revenue change?")
    response = FIXTURE.investigate(unanswered, uuid4())
    assert response.execution.tool_calls == 0
    assert route_failures("device_breakdown", response) == [
        "intent clarify, expected compare",
        "status needs_clarification, expected one of ['complete', 'partial']",
    ]


def test_the_expected_route_passes() -> None:
    request = InvestigationRequest(question="How did revenue change by device?", focus=WEEK)
    assert route_failures("device_breakdown", FIXTURE.investigate(request, uuid4())) == []
