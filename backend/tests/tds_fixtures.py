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
