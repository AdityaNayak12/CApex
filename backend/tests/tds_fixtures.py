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
