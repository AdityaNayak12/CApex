"""What to do after a finding, and which documents to ask the client for.

Static on purpose: the same finding always gets the same advice, and a reviewer can read every word of it here.
A finding that stores its own suggested_action (forensic and analytics rules) keeps it; the catalogue fills the rest.
A rule with documents raises one draft evidence request per open finding; the client sees it once the firm sends it.
"""

from __future__ import annotations

from typing import Any, NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.activity import append_activity
from app.audit.evidence import EvidenceRequest
from app.db.models import AuditException, User


# Findings the client still has to act on; resolved, accepted-risk and false-positive ones are not asked for.
OPEN_STATES = ("open", "assigned", "investigating", "client_query", "PENDING", "REVIEWED")


class NextStep(NamedTuple):
    title: str
    action: str
    documents: tuple[str, ...] = ()


CATALOGUE: dict[str, NextStep] = {
    # Core trial balance rules (keyed by rule_name; they carry no rule_id).
    "normal_balance_check": NextStep(
        "Balance on the wrong side",
        "Check whether the account is misclassified or a posting went to the wrong side; reclassify or pass a correction entry.",
        ("Ledger account extract for the period", "Vouchers behind the entries that turned the balance"),
    ),
    "normal_side_unknown": NextStep(
        "Normal side not known",
        "Check these balances by hand, or import a trial balance that files them under Assets, Liabilities, Income or Expenses.",
    ),
    "opening_balance_continuity": NextStep(
        "Opening balance does not match last year's closing",
        "Agree the opening balance to the prior-year audited closing balance; post a prior-period adjustment or fix the trial balance import.",
        ("Prior-year audited balance sheet", "Prior-year closing trial balance", "Journal voucher for any opening balance adjustment"),
    ),
    "trial_balance_balances": NextStep(
        "Trial balance does not tally",
        "Re-export the trial balance and trace the unbalanced voucher or the missing ledger before scrutiny continues.",
        ("Fresh trial balance export from the books", "Day book for the period"),
    ),
    "negative_cash_balance": NextStep(
        "Negative cash balance",
        "Cash cannot be negative: trace the unrecorded receipt or the payment posted to cash in error, and correct it.",
        ("Cash book for the period", "Cash count certificate as at the year end", "Vouchers for the payments that took cash negative"),
    ),
    "suspense_account_nonzero": NextStep(
        "Suspense account not cleared",
        "Clear the suspense balance to its correct ledgers before closing the books.",
        ("Item-wise breakup of the suspense balance", "Supporting documents for each suspense entry"),
    ),
    "current_account_credit_balance": NextStep(
        "Bank account in credit",
        "Confirm whether the account is an overdraft or cash credit facility; if so, reclassify it under borrowings, else reconcile it.",
        ("Bank statement as at the year end", "Bank reconciliation statement as at the year end", "Sanction letter if the account is an OD/CC facility"),
    ),
    "creditor_debit_balance": NextStep(
        "Creditor with a debit balance",
        "Confirm whether this is an advance to the supplier or an excess payment; reclassify advances under loans and advances.",
        ("Balance confirmation from the supplier", "Purchase order or agreement supporting the advance", "Payment proof for the advance"),
    ),
    "debtor_credit_balance": NextStep(
        "Debtor with a credit balance",
        "Confirm whether this is an advance from the customer; reclassify advances under current liabilities.",
        ("Balance confirmation from the customer", "Sales order or agreement supporting the advance", "Receipt proof for the advance"),
    ),
    "deposit_credit_balance": NextStep(
        "Deposit with a credit balance",
        "Ask whether the deposit was received or paid. If received, reclassify it under liabilities; if paid, correct the entry.",
        ("Rent agreement or other agreement for the deposit", "Deposit receipt or bank proof", "Confirmation of the deposit from the other party"),
    ),
    "tds_liability_check": NextStep(
        "Creditors without TDS payable",
        "Check whether TDS applied to the payments to these creditors and whether it was deducted and deposited.",
        ("Party-wise TDS working for the year", "TDS challans for the year", "Form 26Q returns filed for all quarters"),
    ),
    "SA-570-GOING-CONCERN": NextStep(
        "Going concern indicator",
        "Obtain management's going concern assessment and evaluate it under SA 570 before forming the audit opinion.",
        ("Management's going concern assessment", "Cash flow forecast for the next 12 months", "Sanction or renewal letters for borrowings", "Board minutes discussing funding"),
    ),
    "manufacturing_low_inventory_movement": NextStep(
        "Slow-moving inventory",
        "Check the stock for obsolescence and whether it should be written down to net realisable value.",
        ("Item-wise stock ageing as at the year end", "Physical stock verification report", "Management's assessment of slow-moving and obsolete items"),
    ),
    "manufacturing_gross_margin_shift": NextStep(
        "Gross margin moved sharply",
        "Get management's explanation for the margin change and test it against prices, costs and stock valuation.",
        ("Management's explanation of the margin change", "Product-wise cost sheet for both years", "Closing stock valuation working"),
    ),
    # Analytics rules: the auditor acts, so nothing is asked of the client.
    "ANALYTICS-VARIANCE": NextStep("Unusual movement", "Obtain reviewer support for the movement."),
    "ANALYTICS-MAPPING": NextStep("Account not mapped", "Map the account to its Schedule III line and have the mapping reviewed."),
    "ANALYTICS-CONTINUITY": NextStep("Opening balance does not match last year's closing", "Post a prior period adjustment or fix the trial balance import."),
    "ANALYTICS-TB-AGREEMENT": NextStep(
        "Client's trial balance does not agree to the books",
        "Trace the difference to unposted or later vouchers, a renamed or merged ledger, or an export taken on a different date.",
        ("Client's reconciliation of the trial balance to the ledger", "Ledger account for the period"),
    ),
    # TDS defaults (Form 3CD clause 34).
    "TDS-NOT_DEDUCTED": NextStep(
        "TDS not deducted",
        "Quantify the default with interest under section 201(1A) and report the section 40(a)(ia)/40(a)(i) disallowance.",
        ("Invoices for the payments where TDS was not deducted", "Form 15G/15H or lower deduction certificate, if any", "Deductee's PAN"),
    ),
    "TDS-SHORT_DEDUCTION": NextStep(
        "TDS deducted short",
        "Quantify the shortfall with interest and check the rate and section applied.",
        ("Invoices for the short-deducted payments", "Lower deduction certificate (section 197), if any", "TDS working for the party"),
    ),
    "TDS-NOT_DEPOSITED": NextStep(
        "TDS deducted but not deposited",
        "TDS deducted but not paid to the government: compute interest under section 201(1A) and report it in clause 34.",
        ("TDS challans for the deducted amounts", "Bank statement showing the payment", "TDS payable ledger"),
    ),
    "TDS-LATE_DEDUCTION": NextStep(
        "TDS deducted late",
        "Compute interest at 1% per month from the due date of deduction and report it in clause 34(c).",
        ("Invoices with their booking dates", "TDS payable ledger"),
    ),
    "TDS-LATE_DEPOSIT": NextStep(
        "TDS deposited late",
        "Compute interest at 1.5% per month from deduction to deposit and report it in clause 34(c).",
        ("TDS challans with their deposit dates", "Bank statement showing the payment dates"),
    ),
    "TDS-NOT_REPORTED": NextStep(
        "TDS not reported in the return",
        "Deduction is in the books but missing from the TDS return: file a correction return.",
        ("TDS return filed for the quarter", "Correction return acknowledgement, if filed"),
    ),
    "TDS-PAN_MISMATCH": NextStep(
        "Deductee PAN does not match",
        "Correct the deductee PAN in the books and in the TDS return.",
        ("Deductee's PAN card copy", "Correction return acknowledgement, if filed"),
    ),
    "TDS-SECTION_MISMATCH": NextStep(
        "TDS under the wrong section",
        "Confirm the nature of the payment and the correct section; revise the return if the section was wrong.",
        ("Contract or invoice showing the nature of the payment", "TDS return filed for the quarter"),
    ),
    "TDS-QUARTER_ERROR": NextStep(
        "TDS reported in the wrong quarter",
        "Correct the quarter of deduction in the TDS return.",
        ("TDS returns for the affected quarters", "Correction return acknowledgement, if filed"),
    ),
    "TDS-LATE_FILING": NextStep(
        "TDS return filed late",
        "Compute the late fee under section 234E and check whether a section 271H penalty applies.",
        ("TDS return filing acknowledgement with the filing date", "Challan for the late fee paid, if any"),
    ),
    "TDS-PAN_INOPERATIVE": NextStep(
        "Deductee PAN inoperative",
        "TDS applies at the higher rate under section 206AA for an inoperative PAN: compute the shortfall.",
        ("Deductee's PAN-Aadhaar link status", "TDS working for the party"),
    ),
    "TDS-CREDIT_NOT_IN_26AS": NextStep(
        "TDS credit not in Form 26AS",
        "Follow up with the deductor to file or correct their TDS return; do not claim the credit until it shows in Form 26AS.",
        ("Form 26AS or TRACES annual tax statement", "TDS certificates (Form 16A) from the deductor", "Correspondence with the deductor"),
    ),
    # AIS against the books (Rule 114-I).
    "AIS-NOT_IN_BOOKS": NextStep(
        "Reported in AIS, not in the books",
        "Account for the income or transaction, or explain why it is not the entity's and file feedback on the AIS portal.",
        ("Statement or certificate from the reporting party", "AIS feedback acknowledgement, if filed", "Explanation of the transaction"),
    ),
    "AIS-AMOUNT_DIFF": NextStep(
        "AIS amount differs from the books",
        "Reconcile the difference with the reporting party; correct the books or file feedback on the AIS portal.",
        ("Statement or certificate from the reporting party", "Party-wise reconciliation of AIS against the books", "AIS feedback acknowledgement, if filed"),
    ),
}

# PF and ESI defaults (Code on Social Security 2020; Form 3CD clause 20(b) / Form 26 clause 27(b)).
_PAYROLL_STEPS = {
    "NOT_ENROLLED": ("{name}: eligible employee not enrolled",
                     "Enrol the employee, get a {member}, and pay the contributions due from the date of eligibility with interest.",
                     ("Joining date and monthly wage records for the employee", "{member} allotment, if any")),
    "UNDER_DEDUCTED": ("{name} deducted short",
                       "Quantify the shortfall per month and recover the employer's liability; check the wage base and the ceiling applied.",
                       ("Salary structure and payslips for the months", "{name} working from the payroll software")),
    "WAGE_50PCT_ADDBACK": ("{name} wages below the 50% rule",
                           "Allowances above 50% of pay are wages under the Code: recompute contributions on the higher wages from 21 Nov 2025.",
                           ("Salary structure showing basic, DA and allowances", "{name} working from the payroll software")),
    "NO_RETURN": ("{name} return not provided",
                  "Obtain the {ret} filed for the month before concluding on the month.",
                  ("{ret} filed for the month", "Portal acknowledgement of the filing")),
    "NOT_IN_RETURN": ("Employee missing from the {name} return",
                      "Confirm why the employee is in payroll but not in the {ret}; file a revised or supplementary return if due.",
                      ("{ret} filed for the month", "Employee's exit or exemption records, if any")),
    "RETURN_VS_REGISTER": ("{name} return differs from payroll",
                           "Reconcile the {ret} with the payroll register for the month and explain each difference.",
                           ("{ret} filed for the month", "Payroll register for the month")),
    "NOT_DEPOSITED": ("{name} not deposited",
                      "Contributions are unpaid: quantify interest at 12% a year and estimated damages, and report the employee share in the tax audit.",
                      ("{name} challans for the month", "Bank statement showing the payment", "{name} payable ledger")),
    "LATE_DEPOSIT": ("{name} deposited late",
                     "Quantify interest at 12% a year and estimated damages, and report the employee share in the tax audit.",
                     ("{name} challans with payment dates", "Bank statement showing the payment dates")),
    "BOOKS_VS_RETURN": ("{name} in the books differs from the return",
                        "Reconcile the {name} payable ledger with the contributions due for the month.",
                        ("{name} payable ledger", "Salary and contribution journals for the month")),
    "BOOKS_VS_CHALLANS": ("{name} payments in the books differ from the challans",
                          "Agree each payment in the {name} payable ledger with a challan, its amount and its payment date.",
                          ("{name} payable ledger", "{name} challans and payment receipts", "Bank statement showing the payments")),
    "EXCESS_DEPOSIT": ("{name} challans exceed the contributions due",
                       "Find what the excess paid for: interest, damages, arrears of another month, or an overpayment to adjust or claim back.",
                       ("{name} challans for the month", "{ret} filed for the month", "Working for any interest, damages or arrears paid")),
    "BOOKS_EMPLOYER_COST": ("Employer {name} cost in the books differs from the return",
                            "Agree the employer's {name} expense with the employer share and charges due, and the employee share with the pay deductions.",
                            ("Employer {name} contribution ledger", "Salary and contribution journals for the period", "{ret} filed for the period")),
    "NO_PAYABLE_LEDGER": ("No {name} payable ledger found in the books",
                          "Find the ledger that carries the {name} dues, set its role under Payroll ledgers, and run the {name} audit again.",
                          ("Name of the ledger that carries {name} dues",)),
    "YEAR_END_PAYABLE": ("{name} payable at year end is unexplained",
                         "Agree the year-end {name} payable to unpaid contributions; trace the payment after year end.",
                         ("{name} payable ledger", "Challans paid after year end", "Bank statement showing the payment")),
}
for _scheme, _name, _member, _ret in (("PF", "PF", "UAN", "ECR"), ("ESI", "ESI", "IP number", "ESI contribution file")):
    for _code, (_title, _action, _documents) in _PAYROLL_STEPS.items():
        _fill = {"name": _name, "member": _member, "ret": _ret}
        CATALOGUE[f"{_scheme}-{_code}"] = NextStep(_title.format(**_fill), _action.format(**_fill), tuple(doc.format(**_fill) for doc in _documents))


def rule_key(row: AuditException) -> str:
    return row.rule_id or row.rule_name


def step_for(row: AuditException) -> NextStep | None:
    return CATALOGUE.get(rule_key(row))


def next_steps(row: AuditException) -> tuple[str | None, list[str]]:
    """The suggested action (the finding's own wins) and the documents to ask the client for."""
    step = step_for(row)
    return row.suggested_action or (step.action if step else None), list(step.documents) if step else []


def request_documents(db: Session, engagement: Any, actor: User, findings: list[AuditException]) -> list[EvidenceRequest]:
    """One evidence request per open finding whose rule needs client documents; a finding already requested is skipped.

    Keyed on the finding fingerprint, which survives re-runs, so running scrutiny again never asks twice.
    """
    wanted = [f for f in findings if f.fingerprint and f.status in OPEN_STATES and (step := step_for(f)) and step.documents]
    if not wanted:
        return []
    db.flush()  # so each finding's ledger account loads for the title
    seen = set(db.scalars(select(EvidenceRequest.finding_fingerprint).where(
        EvidenceRequest.engagement_id == engagement.id, EvidenceRequest.finding_fingerprint.in_({f.fingerprint for f in wanted}))))
    created = []
    for finding in wanted:
        if finding.fingerprint in seen:
            continue
        seen.add(finding.fingerprint)
        step = step_for(finding)
        account = finding.ledger_account.name if finding.ledger_account else "Entity-wide"
        listed = "\n".join(f"- {doc}" for doc in step.documents)
        description = f"Raised from a scrutiny finding.\n\n{finding.explanation or finding.message}\n\nPlease provide:\n{listed}"
        row = EvidenceRequest(
            organization_id=engagement.organization_id, engagement_id=engagement.id, title=f"{step.title}: {account}"[:255],
            description=description[:2000], requested_by_user_id=actor.id, finding_fingerprint=finding.fingerprint,
        )
        db.add(row)
        db.flush()
        append_activity(db, actor_id=actor.id, organization_id=engagement.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id,
                        # Drafted, not created: the client is told when the firm sends it, not before.
                        action="evidence.request_drafted", object_type="evidence_request", object_id=row.id,
                        metadata={"title": row.title, "finding_fingerprint": finding.fingerprint, "automatic": True})
        created.append(row)
    return created


__all__ = ["CATALOGUE", "OPEN_STATES", "NextStep", "next_steps", "request_documents", "rule_key", "step_for"]
