"""PF and ESI portal PDFs: what is read, and that a file which does not agree with its own totals is refused."""

from datetime import date
from decimal import Decimal

import pytest

from app.ingestion.source_common import AdapterValidationError
from app.payroll.parsers import parse_challans, parse_ecr_pdf, parse_esi_history_pdf, parse_esi_return, parse_register
from payroll_fixtures import ecr_statement_pdf, esi_challan_pdf, esi_history_pdf, esi_report_pdf, older_ecr_pdf, pf_provisional_pdf, pf_receipt_pdf, table_pdf

U1, U2, U3 = "100000000001", "100000000002", "100000000003"


def _refused(parse, content, *words):
    with pytest.raises(AdapterValidationError) as error:
        parse(content)
    assert all(word in str(error.value) for word in words), str(error.value)


def test_pf_payment_receipt():
    [row] = parse_challans(pf_receipt_pdf(accounts=(123456, 4321, 65432, 4321, 0)), "receipt.pdf", "pf")
    assert (row["trrn"], row["month"], row["paid_on"], row["total"], row["employee_share"]) == ("1000000000003", "2026-05", date(2026, 6, 15), Decimal("197530"), None)
    assert [row[a] for a in ("ac1", "ac2", "ac10", "ac21", "ac22")] == [Decimal(v) for v in (123456, 4321, 65432, 4321, 0)]
    [late] = parse_challans(pf_receipt_pdf(penal=(40, 10)), "receipt.pdf", "pf")
    assert (late["total"], late["penal"]) == (Decimal("4175"), Decimal("50"))  # interest and damages stay out of the contributions
    _refused(parse_challans, pf_receipt_pdf(total=5000), "add up to 4175", "5000")
    _refused(parse_challans, pf_receipt_pdf(status="Pending"), "'Pending'")
    _refused(lambda content: parse_challans(content, None, "esi"), pf_receipt_pdf(), "PF tab")


def test_pf_provisional_challan_is_not_a_payment():
    [row] = parse_challans(pf_provisional_pdf(), "challan.pdf", "pf")
    assert (row["trrn"], row["month"], row["paid_on"], row["employee_share"], row["total"]) == ("1000000000003", "2026-05", None, Decimal("1800"), Decimal("4175"))
    assert [row[a] for a in ("ac1", "ac2", "ac10", "ac21", "ac22")] == [Decimal(v) for v in (2350, 500, 1250, 75, 0)]
    _refused(parse_challans, pf_provisional_pdf(grand_total=9999), "9999")


def test_ecr_return_statement():
    members = [(U1, "ASHA", 30000, 12000, 1440), (U2, "RAVI KUMAR|SRINIVASAN", 20000, 15000, 1800), (U3, "MR. K.V", 17250, 15000, 1800, 0)]
    month, rows = parse_ecr_pdf(ecr_statement_pdf(members))
    assert month == "2026-05" and [(r["uan"], r["name"]) for r in rows] == [(U1, "ASHA"), (U2, "RAVI KUMAR SRINIVASAN"), (U3, "MR. K.V")]
    assert [rows[2][k] for k in ("gross_wages", "epf_wages", "eps_wages", "edli_wages", "ee_share", "eps_share", "er_share")] == [Decimal(v) for v in (17250, 15000, 0, 15000, 1800, 0, 1800)]
    _refused(parse_ecr_pdf, ecr_statement_pdf(members, count=4), "3 members were read")
    _refused(parse_ecr_pdf, ecr_statement_pdf(members, kind="Supplementary Return"), "Supplementary Return")
    _refused(parse_ecr_pdf, ecr_statement_pdf([members[0], members[0]]), "twice")
    _refused(parse_ecr_pdf, pf_receipt_pdf(), "not an EPFO ECR")


def test_older_electronic_challan_cum_return():
    members = [(U1, "ASHA", 30000, 12000, 1440), (U2, "RAVI|KUMAR|SRINIVASAN", 20000, 11000, 1320), (U3, "MOHAN B", 17250, 15000, 1800, 0)]
    month, rows = parse_ecr_pdf(older_ecr_pdf(members))
    assert [r["name"] for r in rows] == ["ASHA", "RAVI KUMAR SRINIVASAN", "MOHAN B"]
    keys = ("gross_wages", "epf_wages", "eps_wages", "edli_wages", "ee_share", "eps_share", "er_share", "ncp_days", "refund")
    assert month == "2025-05" and [(r["uan"], *(int(r[k]) for k in keys)) for r in rows] == [
        (U1, 30000, 12000, 12000, 12000, 1440, 1000, 440, 0, 0), (U2, 20000, 11000, 11000, 11000, 1320, 916, 404, 0, 0), (U3, 17250, 15000, 0, 15000, 1800, 0, 1800, 0, 0)]
    _refused(parse_ecr_pdf, older_ecr_pdf(members, ee_total=9999), "3 members were read", "do not agree")
    _refused(parse_ecr_pdf, older_ecr_pdf(members, kind="Arrear"), "'Arrear'")
    _refused(parse_ecr_pdf, older_ecr_pdf([members[0], members[0]]), "twice")


@pytest.mark.parametrize("pdf", [esi_history_pdf, esi_report_pdf])
def test_esi_contribution_pdfs(pdf):
    people = [("1100000001", "ASHA K", 31, 20924, 157, "-"), ("1100000002", "RAVI", 0, 0, 0, "Left Service"), ("1100000003", "MOHAN B", 30, 26495, 199, "-")]
    month, rows = parse_esi_history_pdf(pdf(people))
    assert month == "2026-05" and [(r["ip_number"], r["name"], r["days"], r["wages"], r["ip_contribution"], r["reason"]) for r in rows] == [
        ("1100000001", "ASHA K", 31, Decimal("20924"), Decimal("157"), None), ("1100000002", "RAVI", 0, Decimal("0"), Decimal("0"), "Left Service"),
        ("1100000003", "MOHAN B", 30, Decimal("26495"), Decimal("199"), None)]
    _refused(parse_esi_history_pdf, pdf(people, wages=99999), "do not agree")
    _refused(parse_esi_history_pdf, pdf([people[0], people[0]]), "twice")
    _refused(parse_esi_history_pdf, pf_receipt_pdf(), "not an ESIC contribution history")


def test_esi_challan():
    [challan] = parse_challans(esi_challan_pdf(), "esi.pdf", "esi")
    assert (challan["trrn"], challan["month"], challan["paid_on"], challan["total"], challan["ac1"]) == ("04226100000001", "2026-05", date(2026, 6, 10), Decimal("720"), None)
    _refused(parse_challans, esi_challan_pdf(status="Transaction Failed"), "Transaction Failed")


def test_plain_pdf_tables_and_blank_cells():
    head = ["Employee Code", "Employee Name", "UAN", "Month", "Gross", "Basic + DA", "Employee PF"]
    [row] = parse_register(table_pdf([["Pay register May 2026"], head, ["E1", "Asha", U1, "2026-05", "30,000", "12,000", "1,440"], ["Total", "30,000", "12,000", "1,440"]]), "r.pdf")
    assert (row["employee_id"], row["uan"], row["gross"], row["employee_pf"]) == ("E1", U1, Decimal("30000"), Decimal("1440"))
    no_month = [cell for cell in head if cell != "Month"]
    [titled] = parse_register(table_pdf([["Pay register May 2026"], no_month, ["E1", "Asha", U1, "30,000", "12,000", "1,440"]]), "r.pdf")
    assert titled["month"] == "2026-05"
    _refused(parse_register, table_pdf([head, ["E1", "Asha", "2026-05", "30,000", "12,000", "1,440"]]), "6 cells under 7 columns", "XLSX")
    _refused(parse_register, table_pdf([["Nothing here"]]), "No table")
    [listed] = parse_challans(table_pdf([["Wage Month", "TRRN", "Payment Date", "Total"], ["2026-05", "T1", "15/06/2026", "4,175"]]), "list.pdf", "pf")
    assert (listed["trrn"], listed["total"]) == ("T1", Decimal("4175"))


def test_unreadable_pdfs_say_why():
    _refused(parse_challans, b"%PDF-1.4 broken", "not a readable PDF")
    _refused(parse_challans, table_pdf([[]]), "no text")
    assert parse_esi_return(b"IP Number,IP Name,No of Days,Total Monthly Wages\n1100000001,Asha,26,18000\n", "mc.csv")[0]["days"] == 26
