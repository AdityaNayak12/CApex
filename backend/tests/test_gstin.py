import pytest

from app.gstin import GstinError, check_char, parse_gstin, suggest_constitution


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


@pytest.mark.parametrize("name, gstin, expected", [
    ("Acme Pvt Ltd", "29AAGCB7383J1Z4", "company"),                 # PAN C
    ("Acme Pvt Ltd", None, "company"),                              # name only
    ("Acme Foods Limited", None, "company"),
    ("Cognisense Trade Labs LLP", None, "llp"),
    ("Cognisense Trade Labs LLP", "27AAPFU0939F1ZV", "llp"),        # PAN F and LLP in name
    ("Shah & Sons", "27AAPFU0939F1ZV", "partnership"),              # PAN F, no LLP in name
    ("Acme Pvt Ltd", "27AAPFU0939F1ZV", None),                      # PAN F contradicts a company name
    ("Shah & Sons", None, None),                                    # nothing settles it
    ("Acme Pvt Ltd", "27AAPFU0939F1ZW", "company"),                 # bad GSTIN is ignored, name still counts
])
def test_suggest_constitution(name, gstin, expected):
    result = suggest_constitution(name, gstin)
    assert (result["constitution"] if result else None) == expected
    if result:
        assert result["reason"]
