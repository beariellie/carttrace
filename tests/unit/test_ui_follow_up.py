"""Drive the real page: compare week A, funnel week B, then follow up. B must be sent."""

import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from investigator.catalog import build_catalog
from investigator.config import DEFAULT_KB_DIR, Settings, build_investigator
from investigator.contracts import InvestigationRequest, Scope, Window
from investigator.domain import Mode

PAGE = Path(__file__).resolve().parents[2] / "ui" / "app.py"
WEEK_A = {"start": "2020-12-14", "end": "2020-12-20"}
WEEK_B = {"start": "2020-12-21", "end": "2020-12-27"}


def answers() -> list[dict]:
    """A comparison scoped to week A, then a funnel scoped to week B (shapes from the app)."""
    fixture = build_investigator(Settings(mode=Mode.FIXTURE, kb_dir=DEFAULT_KB_DIR))
    week = Window.model_validate(WEEK_B)
    compare = fixture.investigate(InvestigationRequest(question="revenue", focus=week), uuid4())
    funnel = fixture.investigate(InvestigationRequest(question="funnel", focus=week), uuid4())
    scoped = [
        compare.model_copy(update={"scope": Scope(focus=Window.model_validate(WEEK_A))}),
        funnel.model_copy(update={"scope": Scope(focus=week)}),
        funnel,
    ]
    return [json.loads(item.model_dump_json()) for item in scoped]


@pytest.fixture
def posted(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    bodies: list[dict] = []
    replies = answers()
    catalog = json.loads(build_catalog(Mode.LIVE).model_dump_json())

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/catalog":
            return httpx.Response(200, json=catalog)
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=replies[len(bodies) - 1])

    real = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kwargs: real(**kwargs, transport=httpx.MockTransport(handler))
    )
    return bodies


def ask(page: AppTest, question: str, reuse: bool = False) -> AppTest:
    page.text_area(key="question").input(question)
    if reuse:
        page.checkbox(key="reuse").set_value(True)
    return next(b for b in page.button if b.label == "Investigate").click().run()


def test_a_follow_up_sends_the_latest_answers_period(posted: list[dict]) -> None:
    page = AppTest.from_file(str(PAGE), default_timeout=30).run()
    ask(page, "How did revenue change?")
    ask(page, "Where did sessions drop out?")
    reuse = page.checkbox(key="reuse")
    assert not reuse.disabled
    assert f"({WEEK_B['start']} to {WEEK_B['end']})" in reuse.label  # shown before sending
    ask(page, "And by device?", reuse=True)
    assert posted[-1]["previous_scope"] == {"focus": WEEK_B, "breakdown": None}
    assert "focus" not in posted[-1]  # the reused period replaces the form dates
