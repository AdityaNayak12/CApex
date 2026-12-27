"""Builders for synthetic PF and ESI inputs: a payroll register CSV, ECR 2.0 text, an ESIC contribution file, challan
listings, and PDFs laid out like the EPFO and ESIC portal downloads."""

import io
from decimal import ROUND_HALF_UP, Decimal

from reportlab.pdfgen import canvas


def rupee(value):
    return int(Decimal(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def register_csv(rows):
    """rows: (employee_id, name, uan, month, gross, basic_da, employee_pf[, ip_number, employee_esi])."""
    header = "Employee Code,Employee Name,UAN,Month,Gross,Basic + DA,Employee PF"
    lines = [header + (",IP Number,Employee ESI" if rows and len(rows[0]) == 9 else "")]
    lines += [",".join(str(value) for value in row) for row in rows]
    return ("\n".join(lines) + "\n").encode()


def ecr_text(members):
    """members: (uan, name, gross, epf_wages, ee_share); EPS on wages up to the ceiling, ER = ee - eps."""
    lines = []
    for uan, name, gross, epf_wages, ee, *rest in members:
        eps_wages = rest[0] if rest else epf_wages
        eps = rupee(Decimal(eps_wages) * Decimal("0.0833"))
        lines.append("#~#".join(str(v) for v in (uan, name, gross, epf_wages, eps_wages, epf_wages, ee, eps, ee - eps, 0, 0)))
    return ("\n".join(lines) + "\n").encode()


def challans_csv(rows):
    """rows: (wage_month, trrn, paid_on dd/mm/yyyy, employee_share, total[, ac1, ac2, ac10, ac21, ac22]); headers as on an EPFO challan."""
    accounts = ",A/C.01 (Rs.),A/C.02 (Rs.),A/C.10 (Rs.),A/C.21 (Rs.),A/C.22 (Rs.)" if rows and len(rows[0]) == 10 else ""
    lines = ["Wage Month,TRRN,Payment Date,Employee Share,Total" + accounts]
    lines += [",".join(str(value) for value in row) for row in rows]
    return ("\n".join(lines) + "\n").encode()


def esi_return_csv(rows):
    """rows: (ip_number, name, days, wages, reason); headers as in the ESIC upload template."""
    lines = ["IP Number (10 Digits),IP Name( Only alphabets and space ),No of Days for which wages paid/payable during the month,"
             "Total Monthly Wages,Reason Code for Zero workings days(numeric only),Last Working Day( Format DD/MM/YYYY )"]
    lines += [",".join(str(value) for value in row) + "," for row in rows]
    return ("\n".join(lines) + "\n").encode()


def cells_pdf(pages):
    """pages: lists of lines; a line is a list of (x, text) cells, drawn in the order given."""
    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=(1000, 800))
    for lines in pages:
        pdf.setFont("Helvetica", 8)
        for number, line in enumerate(lines):
            for x, text in line:
                pdf.drawString(x, 770 - 14 * number, str(text))
        pdf.showPage()
    pdf.save()
    return out.getvalue()


def table_pdf(rows):
    return cells_pdf([[[(30 + 120 * i, cell) for i, cell in enumerate(row)] for row in rows]])


def pf_receipt_pdf(accounts=(2350, 500, 1250, 75, 0), *, month="MAY-2026", trrn="1000000000003", paid_on="15-JUN-2026", total=None, status="Payment Confirmed", penal=(0, 0)):
    """The EPFO payment confirmation receipt; penal is the 7Q and 14B amount on A/c 1."""
    fields = [("TRRN :", trrn), ("Challan Status :", status), ("Challan Generated On :", "09-JUN-2026 18:50:44"), ("Establishment ID :", "XXTST0000001000"),
              ("Challan Type :", "Monthly Contribution"), ("Wage Month :", month), ("Total Amount (Rs) :", f"{total if total is not None else sum(accounts) + sum(penal):,}")]
    lines = [[(400, "Payment Confirmation Receipt")], *([(60, label), (300, value)] for label, value in fields), [(60, "Accounts"), (350, "Amount (Rs)"), (560, "7Q"), (760, "14B")]]
    for name, amount in zip((1, 2, 10, 21, 22), accounts):
        lines.append([(60, f"Account-{name} Amount (Rs) :"), (420, f"{amount:,}"), *zip((600, 800), penal if name == 1 else (0, 0))])
    lines += [[(60, "Payment Confirmation Bank"), (300, "TEST BANK")], [(60, ":")], [(60, "Payment Confirmation Date"), (300, paid_on)], [(60, ":")], [(60, "Payment type :"), (300, "Full")]]
    return cells_pdf([lines])


def pf_provisional_pdf(employee=1800, employer=(550, 1250, 75), admin=500, *, month="MAY 2026", trrn="1000000000003", grand_total=None):
    er, eps, edli = employer
    columns = (60, 90, 400, 500, 600, 700, 800, 900)
    rows = [("SL.", "PARTICULARS", "A/C.01 (Rs.)", "A/C.02 (Rs.)", "A/C.10 (Rs.)", "A/C.21 (Rs.)", "A/C.22 (Rs.)", "TOTAL"),
            (1, "Employee's Share Of Contribution", employee, "NA", "NA", "NA", "NA", employee), (2, "Employer's Share Of Contribution", er, "NA", eps, edli, "NA", sum(employer)),
            (3, "Admin/ Insp. Charges", "NA", admin, "NA", "NA", 0, admin), (4, "7Q", 0, 0, 0, 0, 0, 0), (5, "14B", 0, 0, 0, 0, 0, 0)]
    lines = [[(300, f"PROVISIONAL CHALLAN FOR WAGE MONTH : {month}")], [(300, "EMPLOYEES' PROVIDENT FUND ORGANISATION"), (700, "TRRN :"), (760, trrn)]]
    lines += [list(zip(columns, row)) for row in rows]
    lines += [[(60, "Grand Total :"), (900, grand_total or employee + sum(employer) + admin)], [(60, "2) This should not be considered as payment confirmation receipt.")]]
    return cells_pdf([lines])


def ecr_statement_pdf(members, *, month="May 2026", kind="Regular Return", count=None):
    """The EPFO return statement; members as in ecr_text. Header values are drawn away from their labels and the name
    comes before its serial number, as in the text of the real file; '|' in a name wraps it."""
    rows = [line.split("#~#") for line in ecr_text(members).decode().splitlines()]
    ee, eps, er = (sum(int(row[i]) for row in rows) for i in (6, 7, 8))
    lines = [[(300, "EMPLOYEE'S PROVIDENT FUND ORGANISATION")], [(300, f"RETURN STATEMENT ( {kind} ) : {month}")], [(30, "Total Members")], [(30, 0)], [(30, "Total EPF Contribution Total EPS Contribution")]]
    for serial, (uan, name, gross, epf, eps_wages, edli, *shares, ncp, refund) in enumerate(rows, 1):
        first, *rest = name.split("|")
        lines += [[(180, first)]] if rest else []
        lines.append([(60, f"{rest[0] if rest else first}{serial} {uan} {' '.join([first, *rest])} {gross} {epf} {eps_wages} {edli} {' '.join(shares)} {refund} {ncp}")])
    lines += [[(900, count or len(rows))], [(900, eps)], [(900, er)], [(900, ee)], [(30, f"XXTST0000001000 / {month} / 09-JUN-2026 18:37 Page 1 of 1")]]
    return cells_pdf([lines])


def older_ecr_pdf(members, *, month="MAY-2025", kind="ECR", ee_total=None):
    """The "Electronic Challan cum Return" the portal gave before the return statement; members as in ecr_text. Cells are drawn in the
    real file's order, and a name wrapped over three lines ('|') has its amounts one line above its UAN, as there."""
    rows = [line.split("#~#") for line in ecr_text(members).decode().splitlines()]
    ee, eps, er = (sum(int(row[i]) for row in rows) for i in (6, 7, 8))
    head = [[(300, "ELECTRONIC CHALLAN CUM RETURN (ECR)")], [(30, "Wage Month"), (250, month), (500, "Return Month"), (700, "JUN-2025")], [(500, "ECR Type"), (700, kind)],
            [(30, "Total Members"), (250, len(rows))], [(30, "Total EPF Contribution"), (250, f"{ee_total or ee:,}"), (500, "Total EPS Contribution"), (700, f"{eps:,}")],
            [(30, "Total EPF-EPS Contribution"), (250, f"{er:,}"), (500, "Total Refund Advance"), (700, 0)]]
    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=(1000, 800))
    pdf.setFont("Helvetica", 8)
    cells = [(x, 14 * number, text) for number, line in enumerate(head) for x, text in line]
    top = 14 * len(head)
    for serial, (uan, name, *values) in enumerate(rows, 1):
        gross, epf, eps_wages, edli, ee, eps, er, ncp, refund = (f"{int(value):,}" for value in values)
        parts = name.split("|")
        middle = top + 14 * (len(parts) // 2 if len(parts) > 2 else 0)
        cells += [(330, top, gross), *((150, top + 14 * i, part) for i, part in enumerate(parts)), (520, top, eps), (480, top, ee), (30, middle, serial), (60, middle, uan), (900, middle, "N.A."),
                  (370, top, epf), (600, top, ncp), (450, top, edli), *((240, top + 14 * i, part) for i, part in enumerate(parts)), (700, middle, "-"),
                  (410, top, eps_wages), (640, top, refund), (560, top, er), (760, middle, "-"), (820, middle, "-")]
        top += 14 * len(parts)
    for x, down, text in cells:
        pdf.drawString(x, 770 - down, str(text))
    pdf.save()
    return out.getvalue()


def esi_history_pdf(rows, *, month="May2026", wages=None):
    """rows: (ip_number, name, days, wages, ip_contribution, reason); columns as in the ESIC contribution history."""
    totals = [f"{value:,.2f}" for value in (sum(row[4] for row in rows), 0, 0, 0, wages if wages is not None else sum(row[3] for row in rows))]
    columns = (30, 80, 150, 260, 450, 550, 650, 750)
    lines = [[(300, "Employees' State Insurance Corporation")], [(300, f"Contribution History Of 10000000000000001 for {month}")],
             list(zip((30, 200, 400, 600, 800), ("Total IP Contribution", "Total Employer Contribution", "Total Contribution", "Total Government Contribution", "Total Monthly Wages"))),
             list(zip((30, 200, 400, 600, 800), totals)), list(zip(columns, ("SNo.", "Is Disable", "IP Number", "IP Name", "No. Of Days", "Total Wages", "IP Contribution", "Reason")))]
    lines += [list(zip(columns, (serial, "-", ip, name, days, f"{amount:.2f}", f"{share:.2f}", reason))) for serial, (ip, name, days, amount, share, reason) in enumerate(rows, 1)]
    return cells_pdf([[*lines, [(30, "Printed On: 6/17/2026")]]])


def esi_report_pdf(rows, *, month="May-2026", wages=None):
    """rows as in esi_history_pdf; ESIC's "Monthly Contribution Details (Contractor-wise)" report. Each line is drawn as the text pypdf gives for a real one: cells right to left, run together."""
    shares, total = (f"{value:,.2f}" for value in (sum(row[4] for row in rows), wages if wages is not None else sum(row[3] for row in rows)))
    lines = [f"Monthly Contribution Details (Contractor-wise) for the month of {month}", "Employer Code :10000000000000001 Employer Name :TEST COMPANY", "Name : TEST COMPANY-"]
    lines += [f"{share:.2f}{reason}-{amount:.2f}{days}{name}{serial} {ip}" for serial, (ip, name, days, amount, share, reason) in enumerate(rows, 1)]
    lines += [f"Total IP Contribution : {shares}{total}Total MonthlyWages :", "Page 1 of 1"]
    return cells_pdf([[[(30, line)] for line in lines]])


def esi_challan_pdf(amount="720.00", *, month="May-2026", number="04226100000001", submitted="10-06-2026 14:24:34", status="Transaction Completed Successfully"):
    fields = [("Transaction status:", status), ("Employer's Code No:", "10000000000000001"), ("Challan Period:", month), ("Challan Number :", number),
              ("Challan Created Date", "10-06-2026 13:11:27"), ("Challan Submitted Date", submitted), ("Amount Paid:", amount), ("Transaction Number:", "TESTTXN01")]
    return cells_pdf([[[(300, "Transaction Details")], *([(60, label), (300, value)] for label, value in fields)]])
