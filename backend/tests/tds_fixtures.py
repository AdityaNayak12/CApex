"""Builders for synthetic 26Q statement text files (fields at the spec's 1-based positions)."""


def _record(kind, values):
    fields = [""] * max(values)
    for position, value in values.items():
        fields[position - 1] = str(value)
    fields[1] = kind
    return "^".join(fields)


def statement_26q(quarter="Q1", tan="MUMA12345B", fy="202526", challans=(), deductees=()):
    """challans: (number, bsr, serial, ddmmyyyy, tax, fee); deductees: (challan_no, pan, name, section, tds, paid, paid_on, deducted_on)."""
    lines = [
        _record("FH", {1: 1, 3: "NS1", 4: "R", 8: tan}),
        _record("BH", {1: 2, 3: 1, 5: "26Q", 13: tan, 16: str(int(fy[:4]) + 1) + str(int(fy[4:]) + 1), 17: fy, 18: quarter}),
    ]
    for number, bsr, serial, deposited, tax, fee in challans:
        lines.append(_record("CD", {1: len(lines) + 1, 3: 1, 4: number, 6: "N", 12: serial, 16: bsr, 18: deposited, 29: tax, 34: "0.00", 39: fee, 40: "200"}))
    for challan_no, pan, name, section, tds, paid, paid_on, deducted_on in deductees:
        lines.append(_record("DD", {1: len(lines) + 1, 3: 1, 4: challan_no, 5: 1, 6: "O", 10: pan, 13: name, 17: tds, 19: tds, 22: paid, 23: paid_on, 24: deducted_on, 26: "2.0000", 33: section, 34: ""}))
    return ("\n".join(lines) + "\n").encode()


FORM26AS_TEXT = (
    "File Creation Date^01-11-2026^Permanent Account Number (PAN)^AAACZ1234Z\n"
    "^PART-I - Details of Tax Deducted at Source^\n"
    "Sr. No.^Name of Deductor^TAN of Deductor^^^^^Total Amount Paid / Credited^Total Tax Deducted^Total TDS Deposited\n"
    "1^ACME BUYERS PRIVATE LIMITED^MUMA11111A^^^^^500000.00^10000.00^10000.00\n"
    "^Sr. No.^Section^Transaction Date^Status of Booking^Date of Booking^Remarks^Amount Paid / Credited^Tax Deducted^TDS Deposited\n"
    "^1^194C^15-May-2025^F^10-Aug-2025^^500000.00^10000.00^10000.00\n"
    "2^GLOBEX LTD^DELG22222B^^^^^100000.00^2000.00^2000.00\n"
    "^1^194J^20-Jun-2025^U^10-Aug-2025^^100000.00^2000.00^2000.00\n"
    "^PART-II - Details of Tax Deducted at Source for 15G / 15H^\n"
    "1^SHOULD NOT PARSE^MUMA33333C^^^^^1.00^1.00^1.00\n"
    "^1^194A^01-Jun-2025^F^10-Aug-2025^^1.00^1.00^1.00\n"
).encode()


def challan_receipt_pdf(bsr="0510308", serial="00011", deposited="05-Jun-2025", section="94C", tax="1,000", minor_head="200"):
    """A one-page text PDF laid out like the e-Pay Tax challan receipt (label line, then value line)."""
    lines = [
        "INCOME TAX DEPARTMENT", "Challan Receipt", "ITNS No. : 281", "TAN:", "MUMA12345B", "Name:", "CLIENT PRIVATE LIMITED",
        "Assessment Year:", "2026-27", "Major Head:", "Income Tax (Other than Companies) (0020)",
        "Minor Head:", f"TDS/TCS Payable by Taxpayer ({minor_head})", "Nature of Payment:", section, "Amount (in Rs.):", f"Rs. {tax}",
        "CIN:", "25060500011SBIN", "Date of Deposit:", deposited, "BSR code:", bsr, "Challan No:", serial, "Tender Date:", "05/06/2025",
        "Tax Breakup Details (Amount In Rs.)", "A Tax", f"Rs. {tax}", "B Surcharge", "Rs. 0", "C Cess", "Rs. 0", "D Interest", "Rs. 0",
        "E Penalty", "Rs. 0", "F Fee under section 234E", "Rs. 0", f"Total (A+B+C+D+E+F) Rs. {tax}",
    ]
    return text_pdf(lines)


def form26as_pdf(password: str | None = None):
    """FORM26AS_TEXT as the TRACES PDF reads: space-separated table rows, optionally password-protected."""
    lines = [" ".join(f for f in line.split("^") if f) for line in FORM26AS_TEXT.decode().splitlines()]
    content = text_pdf(lines)
    if password is None:
        return content
    import io

    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(content)))
    writer.encrypt(password, algorithm="RC4-128")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def text_pdf(lines):
    """A one-page PDF with one text line per entry."""
    stream = "BT /F1 10 Tf 12 TL 50 800 Td " + " T* ".join(f"({line.replace('(', chr(92) + '(').replace(')', chr(92) + ')')}) Tj" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = "%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n" + "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return out.encode("latin-1")
