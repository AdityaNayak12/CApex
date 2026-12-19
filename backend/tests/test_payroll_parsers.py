from datetime import date
from decimal import Decimal

import pytest

from app.ingestion.source_common import AdapterValidationError
from app.payroll.parsers import parse_challans, parse_ecr, parse_month, parse_register
from payroll_fixtures import challans_csv, ecr_text, register_csv


@pytest.mark.parametrize("value", ["2026-04", "04/2026", "Apr-2026", "April 2026", "apr-26", date(2026, 4, 30)])
def test_parse_month_formats(value):
    assert parse_month(value) == "2026-04"


def test_parse_month_rejects_garbage():
    with pytest.raises(AdapterValidationError, match="not recognised"):
        parse_month("Q1 2026")


def test_register_reads_basic_plus_da_and_validates():
    rows = parse_register(register_csv([("E1", "Asha", "100000000001", "Apr-2026", "\"30,000\"", "12000", "1800")]), "register.csv")
    assert rows == [{"employee_id": "E1", "name": "Asha", "uan": "100000000001", "month": "2026-04", "gross": Decimal("30000"), "basic_da": Decimal("12000"), "employee_pf": Decimal("1800"), "source_row_number": 2}]
    separate = b"Emp Code,Month,Gross,Basic,DA,PF\nE2,2026-04,20000,8000,2000,1200\n"
    assert parse_register(separate, "r.csv")[0]["basic_da"] == Decimal("10000")
    with pytest.raises(AdapterValidationError, match="appears twice"):
        parse_register(register_csv([("E1", "A", "", "2026-04", 1, 1, 0)] * 2), "r.csv")
    with pytest.raises(AdapterValidationError, match="12 digits"):
        parse_register(register_csv([("E1", "A", "123", "2026-04", 1, 1, 0)]), "r.csv")
    with pytest.raises(AdapterValidationError, match="more than gross"):
        parse_register(register_csv([("E1", "A", "", "2026-04", 1, 2, 0)]), "r.csv")


def test_ecr_parses_eleven_fields_and_rejects_other_layouts():
    rows = parse_ecr(ecr_text([("100000000001", "ASHA", 30000, 15000, 1800)]))
    assert rows[0]["uan"] == "100000000001" and rows[0]["ee_share"] == Decimal("1800") and rows[0]["eps_share"] == Decimal("1250")
    with pytest.raises(AdapterValidationError, match="arrear"):
        parse_ecr(b"#~#".join([b"1"] * 8))
    with pytest.raises(AdapterValidationError, match="11"):
        parse_ecr(b"#~#".join([b"1"] * 25))
    with pytest.raises(AdapterValidationError, match="whole rupees"):
        parse_ecr(b"100000000001#~#A#~#1.50#~#1#~#1#~#1#~#1#~#1#~#0#~#0#~#0")


def test_challans_listing():
    rows = parse_challans(challans_csv([("2026-04", "1234567890123", "14/05/2026", 1800, 3800)]), "c.csv")
    assert rows == [{"trrn": "1234567890123", "month": "2026-04", "paid_on": date(2026, 5, 14), "employee_share": Decimal("1800"), "total": Decimal("3800"), "source_row_number": 2}]
    with pytest.raises(AdapterValidationError, match="missing trrn"):
        parse_challans(b"Wage Month,Payment Date,Total\n2026-04,14/05/2026,10\n", "c.csv")
