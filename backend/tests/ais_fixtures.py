"""A synthetic AIS laid out like the real Compliance Portal PDF's extracted text, with made-up parties.

It mirrors what a real FY 2025-26 AIS showed: Part A printed after the first block, category
labels after a block's table, page headers inside a table, Inactive rows, GST rows rounded to the
rupee, an SFT header showing a processed value, and Parts B3/B4 as plain tables.
"""

from __future__ import annotations

import io

from pypdf import PdfReader, PdfWriter

PAN = "AAACZ1234Z"
HEADER = f"""PAN
{PAN}
Name
ZENITH TEST BROKERS LIMITED
Financial Year
2025-26
Download ID : {PAN}202606231222
Generation Date : 23/06/2026, 12:22:47
 : IP Address 10.0.0.1"""
BLOCK = "SR.NO. INFORMATION CODE INFORMATION DESCRIPTION INFORMATION SOURCE COUNT AMOUNT"
TDS = "SR.NO. QUARTER DATE OF PAYMENT/CREDIT AMOUNT PAID/CREDITED TDS DEDUCTED TDS DEPOSITED STATUS"

PAGES = [
    f"""Download ID : {PAN}202606231222
Generation Date : 23/06/2026, 12:22:47
 : IP Address 10.0.0.1
Page 1 of 3
Part B1-Information relating to tax deducted or collected at source
{BLOCK}
2 TDS-194 Dividend received (Section 194) ALPHA BANK (DELA12345B) 1 40
{TDS}
1 Q2(Jul-Sep) 14/08/2025 40 4 4 Active
2 Q2(Jul-Sep) 14/08/2025 40 4 4 Inactive
Dividend
{BLOCK}
1 TDS-194H Commission or brokerage received (Section 194H) BETA (OPC) FINCARE PRIVATE LIMITED (LKNB12345C) 2 13,34,567
{TDS}
1 Q4(Jan-Mar) 31/03/2026 1,00,000 2,000 2,000 Active
2 Q4(Jan-Mar) 30/03/2026 12,34,567 24,691 24,691 Active
Business receipts
Name of Assessee
ZENITH TEST BROKERS LIMITED
Permanent Account Number (PAN)
{PAN}
 Financial Year 2025-26Annual Information Statement (AIS)
Part A - General Information
(All amount values are in INR)""",
    f"""{HEADER}
Page 2 of 3
Part B2-Information relating to specified financial transaction (SFT)
{BLOCK}
2 SFT-015 Dividend income (SFT-015) ALPHA BANK (AAACA1111A.AB770) 1 40
SR.NO. REPORTED ON DIVIDEND AMOUNT STATUS
1 22/05/2026 40 Active
{BLOCK}
1 SFT-016(TD) Interest income (SFT-016) Term Deposit GAMMA BANK LIMITED (AAACG2222G.AB772) 3 1,000
SR.NO. REPORTED ON ACCOUNT NUMBER ACCOUNT TYPE INTEREST AMOUNT STATUS
1 06/05/2026 10000000000001 Time Deposit 500 Active
2 06/05/2026 10000000000002 Time Deposit 400 Active
{HEADER}
Page 2 of 3
3 06/05/2026 10000000000003 Time Deposit 300 Active
Interest from deposit""",
    f"""{HEADER}
Page 3 of 3
Part B7-Any other information in relation to sub-rule (2) of rule 114-I
{BLOCK}
2 EXC-GSTR3B Sales reported under GSTR-3B ZENITH TEST BROKERS LIMITED ({PAN}) 2 3,000
SR.NO. GSTIN RETURN PERIOD TOTAL TURNOVER TAXABLE TURNOVER STATUS
1 27{PAN}1ZI MAR-2026 1,499 1,499 Active
2 27{PAN}1ZI APR-2025 1,500 1,500 Active
{BLOCK}
1 EXC-GSTR1(P) Purchases reported under GSTR-1 of seller DELTA (INDIA) LIMITED (AABCD3333D) 1 369
SR.NO. GSTIN SUPPLIER NAME (GSTIN) RETURN PERIOD PURCHASE FROM SUPPLIER STATUS
1 09{PAN}1ZG DELTA (INDIA) LIMITED (19AABCD3333D1Z3) DEC-2025 369 Active
Part B4-Information relating to demand and refund
Refund
SR.NO. FINANCIAL YEAR MODE NATURE OF REFUND REFUND AMOUNT DATE OF PAYMENT
1 2024-25 ECS ECS (direct credit to bank account) 1,23,456 16/02/2026
Part B3-Information relating to payment of taxes
SR.NO. FINANCIAL YEAR MAJOR HEAD MINOR HEAD TAX (A) SURCHARGE (B) EDUCATION CESS (C) OTHERS (D) TOTAL (A+B+C+D) BSR CODE DATE OF DEPOSIT CHALLAN SERIAL NUMBER CHALLAN IDENTIFICATION NUMBER
1 2025-26 Corporation Tax Advance Tax 60,000 0 0 0 60,000 1234567 15/06/2025 1234 25061500099999TEST
Note - For financial year 2022-23 and earlier, details of tax payments are available in both Form 26AS""",
]


# The later (December 2026) extraction of the same report: labels share a line, "SR. NO." has a
# space, long lines wrap, and each page ends with a PAN / name / FY footer, here inside a table.
_FOOTER = f"""PAN Name Financial Year
{PAN} ZENITH TEST BROKERS PRIVATE
LIMITED
2025-26
Download ID : {PAN}202612082259 IP Address : 10.0.0.1
Generation Date : 08/12/2026, 22:59:02"""
_NEW_BLOCK = "SR. NO. INFORMATION CODE INFORMATION DESCRIPTION INFORMATION SOURCE COUNT AMOUNT"
NEW_PAGES = [
    f"""Part A - General Information
Permanent Account Number (PAN) Aadhaar Number Name of Assessee
{PAN} NA ZENITH TEST BROKERS PRIVATE
LIMITED
Date of Incorporation/Formation Mobile Number E-mail Address
01/04/2001 9000000000 accounts@example.com
Part B1-Information relating to tax deducted or collected at source
Business receipts
{_NEW_BLOCK}
1 TDS-194H Commission or brokerage received (Section 194H) EPSILON HOMES PRIVATE LIMITED
(DELE12345E)
3 3,000
SR. NO. QUARTER DATE OF PAYMENT/CREDIT AMOUNT PAID/CREDITED TDS DEDUCTED TDS DEPOSITED STATUS
1 Q4(Jan-Mar) 31/03/2026 1,000 20 20 Active
2 Q4(Jan-Mar) 28/02/2026 1,000 20 20 Active
Annual Information Statement (AIS) Financial Year 2025-26
Download ID : {PAN}202612082259 IP Address : 10.0.0.1
Generation Date : 08/12/2026, 22:59:02 Page 1 of 2""",
    f"""SR. NO. QUARTER DATE OF PAYMENT/CREDIT AMOUNT PAID/CREDITED TDS DEDUCTED TDS DEPOSITED STATUS
3 Q3(Oct-Dec) 31/12/2025 1,000 20 20 Active
Part B7-Any other information in relation to sub-rule (2) of rule 114-I
GST purchases
{_NEW_BLOCK}
1 EXC-GSTR1(P) Purchases reported under GSTR-1 of seller DELTA INDIA ONLINE SERVICES PRIVATE LIMITED
(AABCD3333D)
2 500
SR. NO. GSTIN SUPPLIER NAME (GSTIN) RETURN PERIOD PURCHASE FROM SUPPLIER STATUS
1 07{PAN}1Z5 DELTA INDIA ONLINE SERVICES PRIVATE
LIMITED (06AABCD3333D1ZZ)
DEC-2025 200 Active
2 07{PAN}1Z5 DELTA INDIA ONLINE SERVICES PRIVATE
LIMITED (06AABCD3333D1ZZ)
NOV-2025 300 Active
Part B3-Information relating to payment of taxes
SR. NO. FINANCIAL
YEAR
MAJOR HEAD MINOR HEAD TAX (A) SURCHARGE (B) EDUCATION
CESS (C)
OTHERS (D) TOTAL (A+B+C
+D)
BSR CODE DATE OF
DEPOSIT
CHALLAN
SERIAL
NUMBER
CHALLAN IDENTIFICATION NUMBER
1 2024-25 Corporation
Tax Payment
Self
Assessment
35,910 0 0 0 35,910 1234567 06/12/2025 35990 25120600099999TEST
Note - For financial year 2022-23 and earlier, details of tax payments are available in both Form 26AS
{_FOOTER} Page 2 of 2""",
]

def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(pages: list[str], password: str | None = None) -> bytes:
    """A text PDF, one line per Tj, optionally encrypted like the portal download."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    kids = []
    for text in pages:
        lines = " T* ".join(f"({_escape(line)}) Tj" for line in text.splitlines())
        stream = f"BT /F1 6 Tf 8 TL 20 820 Td {lines} ET".encode("latin-1")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode("latin-1") + stream + b"\nendstream")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents {len(objects)} 0 R >>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out = io.BytesIO(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + (body if isinstance(body, bytes) else body.encode("latin-1")) + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets))
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    if password is None:
        return out.getvalue()
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(out.getvalue())))
    writer.encrypt(password, algorithm="AES-256")
    encrypted = io.BytesIO()
    writer.write(encrypted)
    return encrypted.getvalue()
