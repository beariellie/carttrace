import pytest

from investigator.contracts import Claim, Ref, RowField
from investigator.evidence import CitationError, overview_evidence, verify_citations
from investigator.fixture import HOLIDAY_DROP, SYNTHETIC_OVERVIEWS


def evidence():
    return overview_evidence(SYNTHETIC_OVERVIEWS[HOLIDAY_DROP], evidence_id="E1")


def claim(**ref: object) -> Claim:
    return Claim(claim_id="C1", text="x", refs=[Ref(**ref)])  # type: ignore[arg-type]


def test_overview_rows_hold_exact_values_and_rounded_relative_change() -> None:
    revenue = evidence().rows[0]
    assert str(revenue.delta) == "-32739.50"
    # -32,739.50 / 48,120.00 = -68.0372...%, serialised to 0.01
    assert str(revenue.relative_change_pct) == "-68.04"


def test_valid_citation_passes() -> None:
    verify_citations(
        [claim(source_id="E1", row_key="sessions", field=RowField.DELTA)], [evidence()]
    )


@pytest.mark.parametrize(
    "ref",
    [
        {"source_id": "E9"},
        {"source_id": "E1", "row_key": "orders"},
    ],
)
def test_citation_to_missing_evidence_is_rejected(ref: dict[str, object]) -> None:
    with pytest.raises(CitationError):
        verify_citations([claim(**ref)], [evidence()])


def test_citation_to_an_empty_field_is_rejected() -> None:
    item = evidence()
    row = item.rows[0].model_copy(update={"delta": None})
    broken = item.model_copy(update={"rows": [row, *item.rows[1:]]})
    with pytest.raises(CitationError):
        verify_citations(
            [claim(source_id="E1", row_key="purchase_revenue_usd", field=RowField.DELTA)], [broken]
        )
