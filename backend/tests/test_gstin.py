import pytest

from app.gstin import GstinError, check_char, parse_gstin


@pytest.mark.parametrize("gstin", ["27AAPFU0939F1ZV", "29AAGCB7383J1Z4", "33AAACH7409R1Z8"])
def test_check_char_matches_real_gstins(gstin):
    assert check_char(gstin[:14]) == gstin[14]


def test_parse_reads_state_and_pan_holder():
    assert parse_gstin(" 29aagcb7383j1z4 ") == {
        "gstin": "29AAGCB7383J1Z4", "state_code": "29", "state": "Karnataka",
        "pan_holder": "Company", "constitution_hint": "company",
    }
    # F covers partnership firms and LLPs, so no single constitution is implied.
    firm = parse_gstin("27AAPFU0939F1ZV")
    assert (firm["state"], firm["pan_holder"], firm["constitution_hint"]) == ("Maharashtra", "Firm or LLP", None)


@pytest.mark.parametrize("gstin, error", [
    ("27AAPFU0939F1ZW", "check character"),
    ("27AAPFU0939F1Z", "15 characters"),
    ("27AAPFU0939F0ZV", "15 characters"),
    ("45AAPFU0939F1ZV", "state code"),
    ("27AAPXU0939F1ZV", "PAN holder type"),
])
def test_parse_rejects(gstin, error):
    with pytest.raises(GstinError, match=error):
        parse_gstin(gstin)
