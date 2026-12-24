from pathlib import Path
from unittest.mock import MagicMock

import pytest

from dataguard.auth.service import AccessError
from dataguard.onboarding.invitations import activate, issue, provision_customer
from dataguard.onboarding.setup import inventory_contract
from dataguard.validation.contract import Contract

ROOT = Path(__file__).resolve().parents[2]


def test_inventory_template_parity():
    expected = Contract.model_validate_json(
        (ROOT / "examples/inventory-contract.json").read_bytes()
    )
    assert inventory_contract() == expected
    for name in ("inventory-contract.json", "inventory-baseline.csv", "inventory-mapping.json"):
        assert (ROOT / "examples" / name).read_bytes() == (
            ROOT / "frontend/public/starter" / name
        ).read_bytes()


@pytest.mark.parametrize("code", ["short", "a" * 42, "a" * 44, "é" * 43, "/" * 43])
def test_invalid_codes_never_query_db(code):
    conn = MagicMock()
    with pytest.raises(AccessError, match="Invitation unavailable"):
        activate(conn, code, "a password with enough characters")
    conn.scalar.assert_not_called()


def test_invalid_provisioning_slug():
    conn = MagicMock()
    with pytest.raises(AccessError, match="lowercase"):
        provision_customer(conn, "bad/slash", "Name", "user", "User", 48)
    conn.execute.assert_not_called()


@pytest.mark.parametrize("hours", [0, 169])
def test_invalid_expiry(hours):
    from uuid import uuid4

    conn = MagicMock()
    with pytest.raises(AccessError, match="expiry"):
        issue(conn, uuid4(), "user", "Name", "viewer", hours, issuer=uuid4())
    conn.execute.assert_not_called()
