"""PDF readers for PF and ESI: the EPFO payment receipt, provisional challan and ECR (return statement and the older Electronic Challan cum Return), the ESIC paid
challan, contribution history and monthly contribution report, and plain one-line-per-row tables. Each reader checks what it read against the totals
printed in the document, so a misread is rejected and never stored.

shortcut: every layout comes from real March 2026 downloads (the older ECR from April 2025) except the ESIC contribution history, which comes from published
copies, read as text only. Check it on the first real one and adjust the labels here.
"""

from __future__ import annotations

import io
import re
from decimal import Decimal
from typing import Any, Callable, Iterable

from pypdf import PdfReader

from app.ingestion.source_common import AdapterValidationError

ZERO = Decimal("0")
AMOUNT = r"\d[\d,]*(?:\.\d{1,2})?"
ACCOUNTS = ("ac1", "ac2", "ac10", "ac21", "ac22")
ECR_NUMBERS = ("gross_wages", "epf_wages", "eps_wages", "edli_wages", "ee_share", "eps_share", "er_share", "refund", "ncp_days")
OLDER_ECR_NUMBERS = (*ECR_NUMBERS[:7], "ncp_days", "refund")


def is_pdf(content: bytes) -> bool:
    return b"%PDF-" in bytes(content[:1024])


def _texts(content: bytes) -> tuple[str, str]:
    """The document's text in stream order, and laid out in columns (empty for fonts pypdf cannot lay out)."""
    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            raise AdapterValidationError("This PDF is password-protected. Save a copy without the password and upload that.")
        plain = "\n".join(page.extract_text() or "" for page in reader.pages)
        layout = "\n".join(page.extract_text(extraction_mode="layout") or "" for page in reader.pages)
    except AdapterValidationError:
        raise
    except Exception as exc:  # pypdf raises many types for damaged files
        raise AdapterValidationError("The file is not a readable PDF.") from exc
    if not plain.strip():
        raise AdapterValidationError("This PDF has no text. Upload the PDF downloaded from the portal; scanned copies are not read.")
    return plain, layout


def _number(text: str) -> Decimal:
    return ZERO if text == "NA" else Decimal(text.replace(",", ""))


def _field(text: str, label: str, value: str, what: str) -> str:
    """The value printed on the same line as its label."""
    found = re.search(rf"(?im)^[ \t]*{label}[ \t]*:?[ \t]*({value})", text)
    if found is None:
        raise AdapterValidationError(f"{what} was not found in this PDF.")
    return found[1].strip()


def _challan(trrn: str, month: str, paid_on: str | None, total: Decimal, *, accounts: Iterable[Decimal] | None = None, penal: Decimal = ZERO,
             employee_share: Decimal | None = None) -> dict[str, Any]:
    """One challan as raw cells. `total` leaves out section 7Q interest and 14B damages, which are kept in `penal`."""
    return {"trrn": trrn, "month": month, "paid_on": paid_on, "employee_share": employee_share, "total": total,
            **(dict(zip(ACCOUNTS, accounts)) if accounts else dict.fromkeys(ACCOUNTS)), "penal": penal}


def _pf_receipt(text: str) -> dict[str, Any]:
    status = _field(text, "Challan Status", r"\S[^\n]*", "The challan status")
    if "payment confirmed" not in status.casefold():
        raise AdapterValidationError(f"This challan's status is '{status}', not 'Payment Confirmed'.")
    lines = [re.search(rf"(?im)^[ \t]*Account-{name[2:]} Amount[^:\n]*:[ \t]*({AMOUNT})(?:[ \t]+({AMOUNT})[ \t]+({AMOUNT}))?", text) for name in ACCOUNTS]
    if None in lines:
        raise AdapterValidationError("The account amounts were not found in this payment receipt.")
    accounts = [_number(line[1]) for line in lines]
    penal = sum((_number(line[2] or "0") + _number(line[3] or "0") for line in lines), ZERO)
    total = _number(_field(text, r"Total Amount[^:\n]*", AMOUNT, "The total amount"))
    if total not in (sum(accounts), sum(accounts) + penal):
        raise AdapterValidationError(f"The accounts add up to {sum(accounts)} but the receipt total is {total}.")
    return _challan(_field(text, "TRRN", r"\d{10,20}", "The TRRN"), _field(text, "Wage Month", r"[A-Za-z]{3,9}[- ]\d{4}", "The wage month"),
                    _field(text, "Payment Confirmation Date", r"\d{1,2}-[A-Za-z]{3}-\d{4}", "The payment date"), sum(accounts, ZERO), accounts=accounts, penal=penal)


def _pf_provisional(text: str) -> dict[str, Any]:
    """A challan before payment: it has no payment date, so it proves no deposit, but it states the employee share."""
    rows = {}
    for key, label in {"employee": "Employee's Share", "employer": "Employer's Share", "admin": r"Admin/", "7q": "7Q", "14b": "14B"}.items():
        found = re.search(rf"(?im)^[ \t]*(?:\d[ \t]+)?{label}[^\n]*?((?:[ \t]+(?:NA|{AMOUNT})){{6}})[ \t]*$", text)
        if found is None:
            raise AdapterValidationError(f"The {key} row was not found in this provisional challan.")
        rows[key] = [_number(cell) for cell in found[1].split()]
    accounts = [sum(column, ZERO) for column in zip(*(rows[key][:5] for key in ("employee", "employer", "admin")))]
    penal = rows["7q"][5] + rows["14b"][5]
    total = _number(_field(text, "Grand Total", AMOUNT, "The grand total"))
    if sum(accounts) + penal != total:
        raise AdapterValidationError(f"The accounts add up to {sum(accounts) + penal} but the grand total is {total}.")
    trrn = re.search(r"TRRN[ \t]*:[ \t]*(\d{10,20})", text)
    month = re.search(r"(?i)FOR WAGE MONTH[ \t]*:[ \t]*([A-Z]{3,9}[- ]\d{4})", text)
    if trrn is None or month is None:
        raise AdapterValidationError("The TRRN or the wage month was not found in this provisional challan.")
    return _challan(trrn[1], month[1], None, sum(accounts, ZERO), accounts=accounts, penal=penal, employee_share=rows["employee"][5])


def _esi_challan(text: str) -> dict[str, Any]:
    status = _field(text, "Transaction status", r"\S[^\n]*", "The transaction status")
    if "completed successfully" not in status.casefold():
        raise AdapterValidationError(f"This challan's status is '{status}', not completed.")
    return _challan(_field(text, "Challan Number", r"\d{8,20}", "The challan number"), _field(text, "Challan Period", r"[A-Za-z]{3,9}[- ]\d{4}", "The challan period"),
                    _field(text, "Challan Submitted Date", r"\d{1,2}-\d{1,2}-\d{4}", "The challan submitted date"), _number(_field(text, "Amount Paid", AMOUNT, "The amount paid")))


def read_challan(content: bytes, scheme: str | None) -> dict[str, Any] | None:
    """The one challan in a portal PDF, or None when the PDF is something else (a listing, perhaps)."""
    plain, layout = _texts(content)
    # Provisional first: its note says it is not a "payment confirmation receipt".
    for marker, owner, reader in (("provisional challan", "pf", _pf_provisional), ("payment confirmation receipt", "pf", _pf_receipt), ("challan submitted date", "esi", _esi_challan)):
        if marker in " ".join(plain.casefold().split()):
            if scheme not in (None, owner):
                raise AdapterValidationError(f"This is {'a PF' if owner == 'pf' else 'an ESI'} challan; upload it on the {owner.upper()} tab.")
            return reader(layout)
    return None


def _month(text: str, pattern: str, what: str) -> str:
    found = re.search(pattern, text)
    if found is None:
        raise AdapterValidationError(f"This PDF is not {what}.")
    return found[1]


def _regular(kind: str) -> None:
    if kind.casefold() not in ("regular return", "ecr"):
        raise AdapterValidationError(f"This is a '{kind}'. Only the regular return can be loaded for a month.")


def _checked_ecr_rows(rows: list[dict[str, Any]], agree: Callable[[list[Decimal]], bool]) -> list[dict[str, Any]]:
    """`agree` gets the member count and the employee, pension, employer and refund sums."""
    count, *sums = [Decimal(len(rows)), *(sum((row[key] for row in rows), ZERO) for key in ("ee_share", "eps_share", "er_share", "refund"))]
    if not rows or not agree([count, *sums]):
        raise AdapterValidationError(f"{count} members were read with contributions of {sums[0]}, {sums[1]} and {sums[2]}, which do not agree with the totals in the statement. Upload the ECR text file instead.")
    return rows


def _older_ecr(plain: str, layout: str) -> tuple[str, list[dict[str, Any]]]:
    """The "Electronic Challan cum Return" the portal gave before the return statement."""
    month = _field(layout, "Wage Month", r"[A-Za-z]{3,9}[- ]\d{4}", "The wage month")
    _regular(_month(layout, r"ECR Type[ \t]+(\S[^\n]*?)[ \t]*\n", "an EPFO ECR"))
    # A name wrapped over three lines puts the UAN one line below its amounts. Every member has one of each, so pair them in order.
    uans = re.findall(r"(?<!\w)\d{12}(?!\d)", layout)
    amounts = re.findall(rf"(?:#?{AMOUNT}[ \t]+){{8}}{AMOUNT}", layout)
    names = {uan: " ".join(name.split()) for uan, name in re.findall(rf"(\d{{12}})\D+(?:{AMOUNT}\s+){{2}}{AMOUNT}(\D+?)\s-\s", plain)}
    rows = [{"uan": uan, "name": names.get(uan), **dict(zip(OLDER_ECR_NUMBERS, (_number(cell.lstrip("#")) for cell in cells.split()))), "source_row_number": number}
            for number, (uan, cells) in enumerate(zip(uans, amounts), 1)]
    printed = re.search(rf"Total Members\s+({AMOUNT}).*?Total EPF Contribution\s+({AMOUNT})\s*Total EPS Contribution\s+({AMOUNT})\s*"
                        rf"Total EPF-EPS Contribution\s+({AMOUNT})\s*Total Refund Advance\s+({AMOUNT})", layout, re.S)
    return month, _checked_ecr_rows(rows, lambda sums: len(uans) == len(amounts) and printed is not None and sums == [_number(total) for total in printed.groups()])


def read_ecr(content: bytes) -> tuple[str, list[dict[str, Any]]]:
    """The wage month and member rows of the EPFO return statement or the older Electronic Challan cum Return."""
    text, layout = _texts(content)
    if re.search(r"ELECTRONIC\s+CHALLAN\s+CUM\s+RETURN", text):
        return _older_ecr(text, layout)
    month = _month(text, r"RETURN STATEMENT\s*\([^)]*\)\s*:\s*([A-Za-z]{3,9} \d{4})", "an EPFO ECR return statement")
    _regular(re.search(r"RETURN STATEMENT\s*\(\s*([^)]*?)\s*\)", text)[1])
    # The name before the UAN can wrap over lines and run into the serial number, so take the UAN repository name after it.
    member = re.compile(rf"(\d{{12}})\s+(\S[^\n]*?)\s+((?:#?{AMOUNT}\s+){{8}}{AMOUNT})[ \t]*$", re.M)
    rows = []
    for number, found in enumerate(member.finditer(text), 1):
        values = dict(zip(ECR_NUMBERS, (_number(cell.lstrip("#")) for cell in found[3].split())))
        rows.append({"uan": found[1], "name": found[2], **values, "source_row_number": number})
    printed = {_number(line) for line in re.findall(rf"(?m)^[ \t]*({AMOUNT})[ \t]*$", member.sub(" ", text))}
    # The header's labels and values come apart in the text, so look for each figure and not for its label.
    return month, _checked_ecr_rows(rows, lambda sums: set(sums) <= printed)


def _checked_esi_rows(rows: list[dict[str, Any]], text: str, totals_agree: bool) -> list[dict[str, Any]]:
    if not rows or len(rows) != len(re.findall(r"(?<!\d)\d{10}(?!\d)", text)) or not totals_agree:
        raise AdapterValidationError(f"{len(rows)} insured persons were read, which do not agree with the totals in the PDF. Upload the ESIC contribution file (XLSX or CSV) instead.")
    return rows


def _esi_rows(text: str) -> list[dict[str, Any]]:
    member = re.compile(r"(?<!\d)(\d{10})\s+((?:(?!\d{10})[^\d])+?)\s+(\d{1,2})\s+([\d,]+\.\d{2})\s+([\d,]+\.\d{2})(?:\s*([A-Za-z][A-Za-z /]*))?")
    rows = [{"ip_number": found[1], "name": " ".join(found[2].split()), "days": found[3], "wages": _number(found[4]), "ip_contribution": _number(found[5]),
             "reason": (found[6] or "").strip() or None, "source_row_number": number} for number, found in enumerate(member.finditer(text), 1)]
    printed = {_number(value) for value in re.findall(r"(?<![\d.,])[\d,]*\d\.\d{2}(?!\d)", member.sub(" ", text))}
    sums = {sum((row[key] for row in rows), ZERO) for key in ("wages", "ip_contribution")}
    return _checked_esi_rows(rows, text, sums <= printed)


def _esi_report_rows(text: str) -> list[dict[str, Any]]:
    """The report stores each line's cells right to left, so its text runs: contribution, reason, is-disabled, wages, days, name, serial, IP number."""
    member = re.compile(r"(?m)^([\d,]+\.\d{2})(\D*?)([\d,]+\.\d{2})(\d{1,2})(\D+?)\d{1,5}\s+(\d{10})(?!\d)")
    rows = [{"ip_number": found[6], "name": " ".join(found[5].split()), "days": found[4], "wages": _number(found[3]), "ip_contribution": _number(found[1]),
             "reason": " ".join(found[2].split()).strip("- ") or None, "source_row_number": number} for number, found in enumerate(member.finditer(text), 1)]
    # Spaces are dropped because the text has stray ones inside some of the printed totals.
    totals = re.findall(r"TotalIPContribution:([\d,]+\.\d{2})([\d,]+\.\d{2})TotalMonthlyWages", "".join(text.split()))
    printed = [sum((_number(total[i]) for total in totals), ZERO) for i in (0, 1)]
    return _checked_esi_rows(rows, text, bool(totals) and printed == [sum((row[key] for row in rows), ZERO) for key in ("ip_contribution", "wages")])


def read_esi_history(content: bytes) -> tuple[str, list[dict[str, Any]]]:
    """The wage month and insured-person rows of the ESIC contribution history or monthly contribution report."""
    plain, layout = _texts(content)
    if report := re.search(r"Monthly\s+Contribution\s+Details\s*\([^)]*\)\s*for\s+the\s+month\s+of\s+([A-Za-z]{3,9}[- ]?\d{4})", plain):
        return report[1], _esi_report_rows(plain)
    month = _month(plain, r"Contribution\s+History\s+Of\s+\d+\s+for\s+([A-Za-z]{3,9}[- ]?\d{4})", "an ESIC contribution history or monthly contribution report")
    try:
        return month, _esi_rows(plain)
    except AdapterValidationError:
        return month, _esi_rows(layout)


TOTAL_LINE = re.compile(r"(?i)(grand |sub[ -]?|page )?total\b")


def read_table(content: bytes, is_header: Callable[[str], bool], titles: list[str] | None = None) -> list[tuple[int, dict[str, Any]]]:
    """A PDF table with one line per row, as (row number, {header: cell}).
    A blank cell leaves no trace in the text, so a line with a missing cell is refused and never guessed.
    titles collects the lines above the header."""
    _, layout = _texts(content)
    header: list[str] = []
    rows: list[tuple[int, dict[str, Any]]] = []
    for number, line in enumerate(filter(str.strip, layout.splitlines()), 1):
        cells = re.split(r"\s{2,}", line.strip())
        if sum(map(is_header, cells)) >= 3:
            header = cells
        elif not header and titles is not None:
            titles.append(line.strip())
        elif header and len(cells) == len(header):
            rows.append((number, dict(zip(header, cells))))
        elif header and len(cells) >= 3 and not TOTAL_LINE.match(cells[0]):
            raise AdapterValidationError(f"Line {number} of the PDF has {len(cells)} cells under {len(header)} columns: '{line.strip()[:80]}'. Upload this file as XLSX or CSV.", row_number=number)
    if not rows:
        raise AdapterValidationError("No table with recognised column headings was found in this PDF. Upload this file as XLSX or CSV.")
    return rows
