from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import Workbook

from app.ingestion.source_common import AdapterValidationError
from app.payroll.parsers import parse_challans, parse_ecr, parse_esi_return, parse_month, parse_register
from payroll_fixtures import challans_csv, ecr_text, esi_return_csv, register_csv


@pytest.mark.parametrize("value", ["2026-04", "04/2026", "Apr-2026", "April 2026", "apr-26", date(2026, 4, 30)])
def test_parse_month_formats(value):
    assert parse_month(value) == "2026-04"


def test_parse_month_rejects_garbage():
    with pytest.raises(AdapterValidationError, match="not recognised"):
        parse_month("Q1 2026")


def test_register_reads_basic_plus_da_and_validates():
    rows = parse_register(register_csv([("E1", "Asha", "100000000001", "Apr-2026", "\"30,000\"", "12000", "1800")]), "register.csv")
    assert rows == [{"employee_id": "E1", "name": "Asha", "uan": "100000000001", "month": "2026-04", "gross": Decimal("30000"), "basic_da": Decimal("12000"), "employee_pf": Decimal("1800"), "ip_number": None, "employee_esi": Decimal("0"), "source_row_number": 2}]
    separate = b"Emp Code,Month,Gross,Basic,DA,PF\nE2,2026-04,20000,8000,2000,1200\n"
    assert parse_register(separate, "r.csv")[0]["basic_da"] == Decimal("10000")
    with pytest.raises(AdapterValidationError, match="appears twice"):
        parse_register(register_csv([("E1", "A", "", "2026-04", 1, 1, 0)] * 2), "r.csv")
    with pytest.raises(AdapterValidationError, match="12 digits"):
        parse_register(register_csv([("E1", "A", "123", "2026-04", 1, 1, 0)]), "r.csv")
    with pytest.raises(AdapterValidationError, match="more than gross"):
        parse_register(register_csv([("E1", "A", "", "2026-04", 1, 2, 0)]), "r.csv")


HEAD = ["Sno.", "Employee Code", "Empname", "Monthly Gross", "Basic Salary", "Gross Salary", "Provident Fund", "ESIC", "TDS"]


def _xlsx(rows):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def _csv(rows):
    width = max(map(len, rows))
    return "\n".join(",".join("" if cell is None else str(cell) for cell in [*row, *[None] * (width - len(row))]) for row in rows).encode()


@pytest.mark.parametrize("make, filename", [(_xlsx, "April.xlsx"), (_csv, "April.csv")])
def test_register_as_payroll_software_exports_it(make, filename):
    """Title lines, the month only in the title, unheaded working columns, a total line and a stray figure below it."""
    rows = parse_register(make([
        ["ACME"], ["Salary Register For The Month Of APR-2025"], HEAD,
        [1, "a-01", "Asha", 40000, 19040, 31733, 1800, 0, None, 31733, None, 380796],
        [2, "a-02", "Ravi", 15500, 15500, 15500, 0, 117, None, 15383, None, 186000],
        ["Total", None, None, 55500, 34540, 47233, 1800, 117, 24400], [None], [None] * 8 + [2806588],
    ]), filename)
    assert [(r["employee_id"], r["name"], r["month"], r["gross"], r["basic_da"], r["employee_pf"], r["employee_esi"], r["source_row_number"]) for r in rows] == [
        ("a-01", "Asha", "2025-04", 31733, 19040, 1800, 0, 4), ("a-02", "Ravi", "2025-04", 15500, 15500, 0, 117, 5)]


@pytest.mark.parametrize("title", ["Salary Register", "Salary Register Apr 2025 to Jun 2025", "Printed on 05-May-2025"])
def test_register_without_one_clear_month_is_refused(title):
    with pytest.raises(AdapterValidationError, match="wage month was not found"):
        parse_register(_xlsx([[title], HEAD, [1, "a-01", "Asha", 1, 1, 1, 0, 0, None]]), "r.xlsx")


def test_register_line_with_pay_but_no_employee_code_is_refused():
    with pytest.raises(AdapterValidationError, match="Row 4: employee ID and month are required"):
        parse_register(_xlsx([["APR-2025"], HEAD, [1, "a-01", "Asha", 1, 1, 1, 0, 0, None], [2, None, "Ravi", 1, 1, 1, 0, 0, None]]), "r.xlsx")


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
    assert rows == [{"trrn": "1234567890123", "month": "2026-04", "paid_on": date(2026, 5, 14), "employee_share": Decimal("1800"), "total": Decimal("3800"),
                     "ac1": None, "ac2": None, "ac10": None, "ac21": None, "ac22": None, "source_row_number": 2}]
    with pytest.raises(AdapterValidationError, match="missing trrn"):
        parse_challans(b"Wage Month,Payment Date,Total\n2026-04,14/05/2026,10\n", "c.csv")


def test_register_reads_esi_columns():
    rows = parse_register(register_csv([("E1", "Asha", "", "2026-04", 18000, 9000, 1080, "1100000001", 135)]), "r.csv")
    assert (rows[0]["ip_number"], rows[0]["employee_esi"]) == ("1100000001", Decimal("135"))
    with pytest.raises(AdapterValidationError, match="10 digits"):
        parse_register(register_csv([("E1", "Asha", "", "2026-04", 18000, 9000, 1080, "11", 135)]), "r.csv")


def test_esi_return_reads_the_template_and_rejects_bad_rows():
    rows = parse_esi_return(esi_return_csv([("1100000001", "Asha", 26, 18000, 0), ("1100000002", "Ravi", 0, 0, 2)]), "mc.csv")
    assert rows[0] == {"ip_number": "1100000001", "name": "Asha", "days": 26, "wages": Decimal("18000"), "reason": "0", "source_row_number": 2}
    assert rows[1]["reason"] == "2" and rows[1]["wages"] == 0
    with pytest.raises(AdapterValidationError, match="appears twice"):
        parse_esi_return(esi_return_csv([("1100000001", "A", 26, 1, 0)] * 2), "mc.csv")
    with pytest.raises(AdapterValidationError, match="up to 31"):
        parse_esi_return(esi_return_csv([("1100000001", "A", 32, 1, 0)]), "mc.csv")
    with pytest.raises(AdapterValidationError, match="IP number is missing"):
        parse_esi_return(esi_return_csv([("", "A", 26, 1, 0)]), "mc.csv")
    with pytest.raises(AdapterValidationError, match="save it as .xlsx"):
        parse_esi_return(b"\xd0\xcf\x11\xe0" + b"\0" * 60, "mc.xls")


def test_esi_challan_number_header():
    rows = parse_challans(b"Month,Challan Number,Challan Date,Amount\n2026-04,ESIC123,12/05/2026,720\n", "esi.csv")
    assert (rows[0]["trrn"], rows[0]["total"]) == ("ESIC123", Decimal("720"))


def test_challan_accounts_are_read_and_must_add_up():
    rows = parse_challans(challans_csv([("2026-04", "T1", "14/05/2026", "", 4175, 2350, 500, 1250, 75, 0)]), "c.csv")
    assert [rows[0][name] for name in ("ac1", "ac2", "ac10", "ac21", "ac22")] == [Decimal(v) for v in (2350, 500, 1250, 75, 0)]
    receipt = b"Wage Month,TRRN,Payment Date,Total,Account-1 Amount (Rs),Account-2 Amount (Rs),A/c No 10,Account 21\n2026-04,T1,14/05/2026,4175,2350,500,1250,75\n"
    assert parse_challans(receipt, "c.csv")[0]["ac10"] == Decimal("1250") and parse_challans(receipt, "c.csv")[0]["ac22"] == Decimal("0")
    with pytest.raises(AdapterValidationError, match="add up to 4100 but the total is 4175"):
        parse_challans(challans_csv([("2026-04", "T1", "14/05/2026", "", 4175, 2350, 500, 1250, 0, 0)]), "c.csv")
