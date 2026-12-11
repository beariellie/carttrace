"""One-page Streamlit UI for the investigation API (spec §7).

Run with `uv run streamlit run ui/app.py` while the API is up. The page talks to the API
over HTTP only, so it works the same against fixture and live mode. Every string that came
from the API or the user is escaped before it reaches Markdown.

The helpers above `main()` are plain functions so they can be unit-tested without
Streamlit; `main()` runs only when Streamlit executes this file.
"""

import os
import re
from datetime import date, timedelta
from typing import Any

import httpx

API_URL = os.environ.get("API_URL", "http://127.0.0.1:8000")
# Above the server's 60-second deadline, so the page can show the service's final status.
API_TIMEOUT_S = 75.0
CATALOG_TIMEOUT_S = 5.0
MARKDOWN_SPECIALS = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>$~])")
NO_BREAKDOWN = "none"

STATUS_LABELS = {
    "complete": ("success", "Complete"),
    "partial": ("warning", "Partial: some evidence is missing; see the warnings."),
    "insufficient_data": ("warning", "Not enough data to compare these periods."),
    "needs_clarification": ("info", "Needs clarification."),
    "unsupported": ("info", "Outside what this tool does."),
}
COLUMN_LABELS = {
    "metric": "Metric",
    "unit": "Unit",
    "focus": "Focus",
    "baseline": "Baseline",
    "delta": "Change",
    "relative_change_pct": "Change %",
    "bucket": "Bucket",
    "purchase_events_focus": "Purchases (focus)",
    "purchase_events_baseline": "Purchases (baseline)",
    "purchase_events_delta": "Purchases change",
    "revenue_usd_focus": "Revenue USD (focus)",
    "revenue_usd_baseline": "Revenue USD (baseline)",
    "revenue_usd_delta": "Revenue USD change",
    "stage": "Stage",
    "focus_step_rate_pct": "Step rate % (focus)",
    "baseline_step_rate_pct": "Step rate % (baseline)",
    "step_rate_change_pp": "Step rate change (pp)",
    "focus_cumulative_rate_pct": "Cumulative % (focus)",
    "baseline_cumulative_rate_pct": "Cumulative % (baseline)",
    "cumulative_rate_change_pp": "Cumulative change (pp)",
}
EVIDENCE_TITLES = {
    "overview": "Overview",
    "breakdown": "Breakdown",
    "funnel": "Ordered funnel",
}


def escape_markdown(text: str) -> str:
    """Render untrusted text literally inside Streamlit Markdown."""
    return MARKDOWN_SPECIALS.sub(r"\\\1", text)


def build_request(
    question: str,
    focus: tuple[date, date] | None,
    breakdown: str,
    previous_scope: dict[str, Any] | None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"question": question.strip()}
    if focus is not None:
        body["focus"] = {"start": focus[0].isoformat(), "end": focus[1].isoformat()}
    if breakdown != NO_BREAKDOWN:
        body["breakdown"] = breakdown
    if previous_scope is not None:
        body["previous_scope"] = previous_scope
    return body


def scope_of(response: dict[str, Any]) -> dict[str, Any] | None:
    """The API's reusable scope for a follow-up, or None, which clears the last one."""
    return response.get("scope")


def describe_scope(scope: dict[str, Any] | None, labels: dict[str, str]) -> str:
    if scope is None:
        return "no reusable period yet"
    text = f"{scope['focus']['start']} to {scope['focus']['end']}"
    if scope.get("breakdown"):
        text += f", {labels[scope['breakdown']].lower()}"
    return text


def format_value(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{value:,}"
    if isinstance(value, str) and re.fullmatch(r"-?\d+(\.\d+)?", value):
        whole, _, fraction = value.partition(".")
        sign = "-" if whole.startswith("-") else ""
        grouped = f"{int(whole.lstrip('-')):,}"
        return f"{sign}{grouped}.{fraction}" if fraction else f"{sign}{grouped}"
    return str(value)


def evidence_table(evidence: dict[str, Any]) -> list[dict[str, str]]:
    """Rows with readable headers and grouped numbers, in the API's column order."""
    return [
        {COLUMN_LABELS.get(key, key): format_value(value) for key, value in row.items()}
        for row in evidence["rows"]
    ]


def evidence_caption(evidence: dict[str, Any], response: dict[str, Any]) -> str:
    title = EVIDENCE_TITLES.get(evidence["kind"], evidence["kind"])
    if evidence["kind"] == "breakdown":
        title = f"{title}: {evidence['label']}"
    periods = describe_periods(response)
    return f"{evidence['id']} · {title} · template {evidence['template_version']} · {periods}"


def describe_periods(response: dict[str, Any]) -> str:
    focus, baseline = response.get("focus"), response.get("baseline")
    if not focus:
        return "no period"
    text = f"focus {focus['start']} to {focus['end']}"
    if baseline:
        text += f", baseline {baseline['start']} to {baseline['end']}"
    return text + " (UTC export dates)"


def ref_label(ref: dict[str, Any]) -> str:
    parts = [ref["source_id"]]
    if ref.get("row_key"):
        parts.append(ref["row_key"])
    if ref.get("field"):
        parts.append(ref["field"])
    return " / ".join(parts)


def source_line(source: dict[str, Any]) -> str:
    """Markdown for one source. Only https URLs become links; repository paths stay text."""
    title = escape_markdown(source["title"])
    url = source["url"]
    if url.startswith("https://"):
        target = f"[{escape_markdown(url)}]({url.replace(')', '%29')})"
    else:
        target = f"repository file `{url.replace('`', '')}`"
    reviewed = f", reviewed {source['reviewed']}" if source.get("reviewed") else ""
    return f"**{escape_markdown(source['id'])}** {title}: {target}{reviewed}"


def stage_rows(response: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {"Stage": stage["name"], "Status": stage["status"], "Detail": stage.get("detail") or ""}
        for stage in response["execution"]["stages"]
    ]


def error_message(response: httpx.Response) -> str:
    try:
        error = response.json()["error"]
        return f"{error['message']} (code {error['code']}, request {error['request_id']})"
    except (ValueError, KeyError, TypeError):
        return f"The API answered with HTTP {response.status_code}."


def fetch_catalog(client: httpx.Client) -> dict[str, Any]:
    response = client.get("/v1/catalog", timeout=CATALOG_TIMEOUT_S)
    response.raise_for_status()
    return response.json()


def investigate(client: httpx.Client, body: dict[str, Any]) -> tuple[dict | None, str | None]:
    try:
        response = client.post("/v1/investigations", json=body, timeout=API_TIMEOUT_S)
    except httpx.TimeoutException:
        return None, "The API did not answer in time."
    except httpx.HTTPError:
        return None, f"The API at {API_URL} is not reachable."
    if response.status_code != 200:
        return None, error_message(response)
    return response.json(), None


# Page ----------------------------------------------------------------------------------


def main() -> None:
    import streamlit as st

    st.set_page_config(page_title="carttrace", layout="wide")
    client = httpx.Client(base_url=API_URL)
    try:
        catalog = fetch_catalog(client)
    except httpx.HTTPError:
        st.error(f"The API at {API_URL} is not reachable. Start it, then reload this page.")
        st.stop()

    fixture = catalog["mode"] == "fixture"
    coverage_start = date.fromisoformat(catalog["coverage"]["start"])
    coverage_end = date.fromisoformat(catalog["coverage"]["end"])
    # Fixture mode only has synthetic data for one focus week: offer just that week.
    fixture_focus = catalog.get("fixture_focus")
    pick_start, pick_end = (
        (date.fromisoformat(fixture_focus["start"]), date.fromisoformat(fixture_focus["end"]))
        if fixture_focus
        else (coverage_start, coverage_end)
    )
    default_focus = next((e["focus"] for e in catalog["examples"] if e.get("focus")), None)
    _init_state(st, default_focus, coverage_start)

    st.title("carttrace")
    st.caption(
        "Ask how revenue, purchases or sessions changed in the GA4 public ecommerce sample, "
        "and see the evidence behind every number."
    )
    if fixture:
        st.info("**Synthetic demo.** Fixture mode: every figure below is made up for the demo.")
    else:
        st.caption("Live mode: figures come from Google's obfuscated public GA4 sample.")

    st.markdown("**Try a preset**")
    columns = st.columns(len(catalog["examples"]))
    for column, example in zip(columns, catalog["examples"], strict=True):
        column.button(
            example["question"],
            key=f"preset_{example['id']}",
            on_click=_apply_preset,
            args=(st, example),
            width="stretch",
        )

    with st.form("ask"):
        st.text_area("Question", key="question", max_chars=600, height=80)
        use_focus = st.checkbox("Set a focus period", key="use_focus")
        left, right, breakdown_column = st.columns(3)
        left.date_input("Focus start", key="start", min_value=pick_start, max_value=pick_end)
        right.date_input("Focus end", key="end", min_value=pick_start, max_value=pick_end)
        breakdown_options = [NO_BREAKDOWN] + [d["id"] for d in catalog["dimensions"]]
        # With no breakdown chosen the server may run up to two on its own, so say so.
        labels = {NO_BREAKDOWN: "Automatic"} | {d["id"]: d["label"] for d in catalog["dimensions"]}
        breakdown_column.selectbox(
            "Breakdown", breakdown_options, key="breakdown", format_func=labels.__getitem__
        )
        reuse = st.checkbox(
            "Follow up on the last answer's period "
            f"({describe_scope(st.session_state.last_scope, labels)})",
            key="reuse",
            disabled=st.session_state.last_scope is None,
            help=(
                "Sends the last answer's validated period instead of the dates above, so a "
                "question like 'and by device?' works."
            ),
        )
        st.caption(
            f"The sample covers {coverage_start} to {coverage_end}. The focus period can be up to "
            f"{catalog['max_focus_days']} days; it is compared with the same number of days "
            "just before it."
            + (
                f" This synthetic demo only has data for {pick_start} to {pick_end}."
                if fixture_focus
                else ""
            )
        )
        submitted = st.form_submit_button("Investigate", type="primary")

    if not (submitted or st.session_state.pop("run_preset", False)):
        _show(st, st.session_state.get("last_response"))
        return
    question = st.session_state.question
    if not question.strip():
        st.warning("Enter a question first.")
        return
    previous = st.session_state.last_scope if reuse else None
    focus = (st.session_state.start, st.session_state.end) if use_focus and not reuse else None
    body = build_request(question, focus, st.session_state.breakdown, previous)
    with st.spinner("Investigating…"):
        response, error = investigate(client, body)
    if error:
        st.error(error)
        return
    st.session_state.last_response = response
    st.session_state.last_scope = scope_of(response)
    # The form above was drawn before this answer existed; draw the page again so the
    # follow-up control names this answer's period, not the previous one.
    st.rerun()


def _init_state(st: Any, default_focus: dict | None, coverage_start: date) -> None:
    start = date.fromisoformat(default_focus["start"]) if default_focus else coverage_start
    end = date.fromisoformat(default_focus["end"]) if default_focus else start + timedelta(6)
    defaults = {
        "question": "",
        "use_focus": True,
        "start": start,
        "end": end,
        "breakdown": NO_BREAKDOWN,
        "reuse": False,
        "last_scope": None,
        "last_response": None,
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def _apply_preset(st: Any, example: dict[str, Any]) -> None:
    st.session_state.question = example["question"]
    st.session_state.use_focus = example.get("focus") is not None
    if example.get("focus"):
        st.session_state.start = date.fromisoformat(example["focus"]["start"])
        st.session_state.end = date.fromisoformat(example["focus"]["end"])
    st.session_state.breakdown = example.get("breakdown") or NO_BREAKDOWN
    st.session_state.reuse = False
    st.session_state.run_preset = True


def _show(st: Any, response: dict[str, Any] | None) -> None:
    if response is None:
        st.caption("No question asked yet. Pick a preset or type a question above.")
        return
    kind, label = STATUS_LABELS.get(response["status"], ("info", response["status"]))
    getattr(st, kind)(f"**{label}** Intent: {response.get('intent') or 'none'}.")
    st.markdown(
        f"**Mode:** {escape_markdown(response['mode'])} · **Periods:** "
        f"{escape_markdown(describe_periods(response))}"
    )

    st.subheader("Answer")
    st.markdown(escape_markdown(response["answer"]))

    if response["claims"]:
        st.subheader("Findings")
        for claim in response["claims"]:
            refs = ", ".join(ref_label(ref) for ref in claim["refs"])
            st.markdown(
                f"- **{escape_markdown(claim['claim_id'])}** {escape_markdown(claim['text'])} "
                f"_(cites {escape_markdown(refs)})_"
            )

    for warning in response["warnings"]:
        st.warning(escape_markdown(warning["message"]))

    if response["evidence"]:
        st.subheader("Results")
        for evidence in response["evidence"]:
            st.caption(escape_markdown(evidence_caption(evidence, response)))
            st.table(evidence_table(evidence))

    with st.expander("Evidence: sources, methodology and stages"):
        if response["sources"]:
            st.markdown("**Sources**")
            for source in response["sources"]:
                st.markdown("- " + source_line(source))
        st.markdown("**Stages**")
        st.table(stage_rows(response))
        execution = response["execution"]
        processed = execution.get("processed_bytes")
        st.caption(
            f"Query slots used: {execution['tool_calls']} (a slot counts even if the cost "
            "check refuses the query)"
            + (f" · processed bytes: {processed:,}" if processed is not None else "")
            + f" · request {response['request_id']}"
        )


if __name__ == "__main__":
    main()
