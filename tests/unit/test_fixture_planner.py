"""The canned fixture planner routes the shipped examples and close phrasings."""

from datetime import date

import pytest

from investigator.catalog import EXAMPLES
from investigator.contracts import InvestigationRequest, Window
from investigator.domain import Breakdown, ClarifyReason, DefinitionTopic, Intent, Limit
from investigator.fixture import FixturePlanner

HOLIDAY = Window(start=date(2020, 12, 21), end=date(2020, 12, 27))


def plan(question: str, focus: Window | None = HOLIDAY, **extra: object):
    request = InvestigationRequest(question=question, focus=focus, **extra)  # type: ignore[arg-type]
    return FixturePlanner().plan(request)


def test_examples_route_to_compare_funnel_and_definition() -> None:
    intents = [
        FixturePlanner().plan(InvestigationRequest(question=example.question, focus=example.focus))
        for example in EXAMPLES
    ]
    assert [p.intent for p in intents] == [Intent.COMPARE, Intent.FUNNEL, Intent.DEFINITION]
    assert intents[2].topic is DefinitionTopic.SESSIONS


@pytest.mark.parametrize(
    ("question", "topic"),
    [
        ("What counts as a session?", DefinitionTopic.SESSIONS),
        ("How is purchase revenue defined?", DefinitionTopic.PURCHASE_REVENUE),
        ("What does first-user acquisition medium mean?", DefinitionTopic.FIRST_USER_MEDIUM),
        ("Define the funnel", DefinitionTopic.FUNNEL),
        ("How do you count purchases?", DefinitionTopic.PURCHASE_EVENTS),
    ],
)
def test_definition_topics(question: str, topic: DefinitionTopic) -> None:
    result = plan(question, focus=None)
    assert result.intent is Intent.DEFINITION and result.topic is topic


@pytest.mark.parametrize(
    ("question", "limit"),
    [
        ("Show me the user IDs of buyers", Limit.IDENTIFIERS),
        ("Did the campaign cause the drop?", Limit.CAUSATION),
        ("Predict next month's revenue", Limit.FORECAST),
        ("What is the ROAS by medium?", Limit.AD_SPEND),
        ("Run SQL for me", Limit.RAW_SQL),
    ],
)
def test_out_of_scope_requests(question: str, limit: Limit) -> None:
    result = plan(question)
    assert result.intent is Intent.UNSUPPORTED and result.limit is limit


def test_funnel_phrasings_do_not_look_like_sql() -> None:
    assert plan("Where did shoppers drop out?").intent is Intent.FUNNEL
    assert plan("Where did shoppers drop off at checkout?").intent is Intent.FUNNEL


def test_form_breakdown_wins_over_the_question() -> None:
    result = plan("How did revenue change by device?", breakdown="first_user_medium")
    assert result.breakdown is Breakdown.FIRST_USER_MEDIUM


def test_missing_and_rolling_dates_ask_for_a_period() -> None:
    assert plan("How did revenue change?", focus=None).clarify is ClarifyReason.NO_PERIOD
    assert plan("How was yesterday?", focus=None).clarify is ClarifyReason.ROLLING_DATE


def test_explicit_dates_resolve_a_rolling_phrase() -> None:
    result = plan("How did revenue change this week?")
    assert result.intent is Intent.COMPARE and result.focus == HOLIDAY.to_domain()


@pytest.mark.parametrize(
    "question", ["What was the weather like?", "Tell me a joke", "Who won the match?"]
)
def test_an_unrelated_question_is_out_of_scope_even_with_a_period(question: str) -> None:
    result = plan(question)
    assert result.intent is Intent.UNSUPPORTED and result.limit is Limit.OUT_OF_SCOPE


def test_a_supported_paraphrase_is_still_answered() -> None:
    assert plan("How did trading look for shoppers on mobile?").intent is Intent.COMPARE


def test_iso_dates_in_the_question_are_used_without_a_form_period() -> None:
    result = plan("How did sessions change between 2020-12-14 and 2020-12-20?", focus=None)
    assert result.intent is Intent.COMPARE
    assert (result.focus.start, result.focus.end) == (date(2020, 12, 14), date(2020, 12, 20))


def test_iso_dates_that_contradict_the_form_ask_which() -> None:
    result = plan("Compare revenue for 2020-12-14 to 2020-12-20")
    assert result.clarify is ClarifyReason.CONFLICTING_DATES
