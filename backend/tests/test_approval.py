"""Operator review parameters are bounded and deterministic."""

import pytest

from dataguard.approval.service import review_text
from dataguard.ingestion.types import IngestionError


@pytest.mark.parametrize("actor", ["", "   ", "x" * 161, "operator\nidentity", "\0"])
def test_invalid_actor(actor):
    with pytest.raises(IngestionError, match="printable operator"):
        review_text(actor, None)


@pytest.mark.parametrize("note", ["", "   ", "x" * 2001, "invalid\0note"])
def test_invalid_note(note):
    with pytest.raises(IngestionError, match="review note"):
        review_text("Operator", note)


def test_operator_text_is_trimmed_without_losing_internal_paragraphs():
    assert review_text("  Deepak ", "  Reviewed\n\tConfirmed  ") == (
        "Deepak",
        "Reviewed\n\tConfirmed",
    )
    assert review_text("Operator", None) == ("Operator", None)
