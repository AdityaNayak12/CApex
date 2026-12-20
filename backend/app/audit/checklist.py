"""Client document checklist: the standard tax documents plus requests built from the ledgers, raised after scrutiny.

Each item becomes an evidence request with a stable checklist key, so the client uploads against it in the evidence room
and a re-run never asks twice. Generated requests start as drafts: the firm prunes them (marks "not to be received")
and then sends them, so the client is not handed every item the moment scrutiny finishes.

Static on purpose, like next_steps.CATALOGUE: a reviewer can read every request the client will get here.
"""

from __future__ import annotations

import io
from decimal import Decimal
from typing import Any, Callable, NamedTuple

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.activity import append_activity
from app.audit.evidence import EvidenceRequest
from app.payroll.ledgers import payable_role
from app.rules.account_groups import account_in_group

BANK_GROUPS = ("Bank Accounts", "Bank OD A/c")
SECURED_GROUPS = ("Secured Loans",)
UNSECURED_GROUPS = ("Unsecured Loans", "Loans (Liability)")
UNBILLED_DOCUMENTS = ("Working of unbilled revenue as at the year end", "Contracts or work orders the working is based on", "Invoices raised after the year end against it")
PARTY_LIMIT = 20  # balance confirmations per side (debtors, creditors), largest first


class Context(NamedTuple):
    gstin: bool
    constitution: str
    tds: bool
    stock: bool
    fixed_assets: bool
    creditors: bool
    loans: bool
    payroll: bool


class StandardItem(NamedTuple):
    code: str
    title: str
    documents: tuple[str, ...]
    applies: Callable[[Context], bool] = lambda ctx: True


# The generic documents asked for on almost every audit: at most 16 apply to one entity (one constitution item at a time).
STANDARD: tuple[StandardItem, ...] = (
    StandardItem("prior_year_fs", "Prior-year audited financial statements", ("Audited financial statements with notes", "Tax audit report (Form 3CA/3CB and 3CD), if audited under section 44AB")),
    StandardItem("prior_year_itr", "Prior-year income tax return", ("ITR acknowledgement", "Computation of total income")),
    StandardItem("form_26as", "Form 26AS, AIS and TIS for the year", ("Form 26AS", "Annual Information Statement (AIS)", "Taxpayer Information Summary (TIS)")),
    StandardItem("tax_challans", "Advance tax and self-assessment tax challans", ("Challans for every advance tax instalment", "Self-assessment tax challan, if paid")),
    StandardItem("registrations", "PAN and registration certificates", ("PAN card of the entity", "Shops and establishment, Udyam or other registrations held")),
    StandardItem("company_records", "Company statutory records", ("Memorandum and Articles of Association", "Board and general meeting minutes", "Statutory registers"), lambda ctx: ctx.constitution == "company"),
    StandardItem("partnership_deed", "Partnership deed or LLP agreement", ("Deed or agreement with every amendment", "Partners' capital and interest working"), lambda ctx: ctx.constitution in {"partnership", "llp"}),
    StandardItem("trust_deed", "Trust deed and registrations", ("Trust deed", "12A/12AB and 80G registration certificates"), lambda ctx: ctx.constitution == "trust"),
    StandardItem("bank_statements", "Bank statements and reconciliations", ("Statement of every bank account for the full year", "Bank reconciliation statement as at the year end", "Balance confirmation from each bank as at the year end")),
    StandardItem("balance_confirmations", "Balance confirmations from debtors and creditors", ("Confirmations from major debtors and creditors as at the year end", "Ageing of debtors and creditors")),
    StandardItem("related_parties", "Related parties and transactions with them", ("List of related parties and the relationship", "Transactions with each during the year")),
    StandardItem("gst_returns", "GST registrations and returns", ("Registration certificate for every GSTIN", "GSTR-1 and GSTR-3B for every month or quarter", "GSTR-2B for every month", "GSTR-9 and GSTR-9C, if applicable"), lambda ctx: ctx.gstin),
    StandardItem("tds_returns", "TDS returns, certificates and challans", ("TDS returns (24Q, 26Q, 27Q) for every quarter", "Form 16 and 16A issued", "Challans for every TDS deposit"), lambda ctx: ctx.tds),
    StandardItem("pf_esi", "PF and ESI registrations, returns and challans", ("PF and ESIC registration certificates", "ECR and ESI contribution files for every month", "PF (TRRN) and ESIC challans for every month", "Inspection or damages notices, if any", "PF and ESI compliance of contractors who supply workers"), lambda ctx: ctx.payroll),
    StandardItem("loans", "Loan statements and confirmations", ("Loan account statements for the year", "Sanction letters and repayment schedules", "Confirmation of the balance from each lender"), lambda ctx: ctx.loans),
    StandardItem("fixed_asset_register", "Fixed asset register", ("Fixed asset register", "Purchase invoices for additions during the year", "Depreciation working under the Companies Act and the Income-tax Act"), lambda ctx: ctx.fixed_assets),
    StandardItem("stock", "Year-end stock statement", ("Physical verification record as at the year end", "Stock valuation and its basis"), lambda ctx: ctx.stock),
    StandardItem("msme", "MSME status of creditors", ("Udyam registration status of each creditor", "Ageing of amounts due to MSME creditors"), lambda ctx: ctx.creditors),
)


class Item(NamedTuple):
    key: str
    title: str
    description: str


def _amount(value: Decimal) -> str:
    return f"₹{abs(value):,.2f} {'Dr' if value >= 0 else 'Cr'}"


def _docs(lead: str, documents: tuple[str, ...]) -> str:
    return lead + "\n\nPlease provide:\n" + "\n".join(f"- {doc}" for doc in documents)


def _is_tds(account: Any) -> bool:
    details = account.tax_details or {}
    return str(details.get("tax_type") or "").upper() == "TDS" or ("tds" in account.name.lower() and account_in_group(account, "Duties & Taxes", "Current Liabilities"))


def _is_unbilled(account: Any) -> bool:
    return "unbilled" in account.name.lower()


def checklist_items(entity: Any, snapshots: list[Any], materiality: Decimal | None) -> list[Item]:
    """Every checklist item for this entity and period, standard first, then by ledger. Pure: no database access."""
    rows = [(s.ledger_account, Decimal(str(s.closing_balance or 0)), Decimal(str(s.total_debits or 0)), Decimal(str(s.total_credits or 0))) for s in snapshots if s.ledger_account is not None]
    active = [r for r in rows if r[1] or r[2] or r[3]]
    ctx = Context(
        gstin=bool(entity.gstin),
        constitution=(entity.constitution or "").lower(),
        tds=any(_is_tds(a) for a, *_ in active),
        stock=any(account_in_group(a, "Stock-in-hand") for a, *_ in active),
        fixed_assets=any(account_in_group(a, "Fixed Assets") for a, *_ in active),
        creditors=any(account_in_group(a, "Sundry Creditors") for a, *_ in active),
        loans=any(account_in_group(a, *SECURED_GROUPS, *UNSECURED_GROUPS) for a, *_ in active),
        payroll=any(payable_role(a) for a, *_ in active),
    )
    items = [Item(f"std:{s.code}", s.title, _docs("Standard document for the tax audit.", s.documents)) for s in STANDARD if s.applies(ctx)]

    for account, closing, debits, credits in sorted(active, key=lambda r: r[0].name.lower()):
        name = account.name
        lead = f"Ledger \"{name}\", closing balance {_amount(closing)}."
        if _is_unbilled(account):
            # Nobody can confirm an amount not yet billed: ask for the working behind it instead.
            if closing:
                items.append(Item(f"ledger:unbilled:{name}", f"Working of unbilled revenue: {name}", _docs(lead, UNBILLED_DOCUMENTS)))
        elif account_in_group(account, *BANK_GROUPS):
            items.append(Item(f"ledger:bank:{name}", f"Bank statement and reconciliation: {name}", _docs(lead, ("Bank statement for the full year", "Bank reconciliation statement as at the year end", "Balance confirmation from the bank as at the year end"))))
        elif account_in_group(account, *SECURED_GROUPS):
            items.append(Item(f"ledger:loan:{name}", f"Loan statement: {name}", _docs(lead, ("Loan account statement for the year", "Sanction letter and repayment schedule", "Interest certificate for the year"))))
        elif account_in_group(account, *UNSECURED_GROUPS):
            items.append(Item(f"ledger:loan:{name}", f"Loan confirmation: {name}", _docs(lead, ("Confirmation of the balance signed by the lender", "Lender's PAN", "Interest paid and TDS deducted on it, if any"))))
        elif account_in_group(account, "Fixed Assets") and debits:
            items.append(Item(f"ledger:asset:{name}", f"Invoices for additions: {name}", _docs(f"Ledger \"{name}\", additions of {_amount(debits)} during the year.", ("Purchase invoices for every addition", "Date each asset was put to use"))))
        elif account_in_group(account, "Investments") and closing:
            items.append(Item(f"ledger:investment:{name}", f"Investment holding statement: {name}", _docs(lead, ("Holding statement or certificates as at the year end", "Contract notes for purchases and sales during the year"))))
        elif account_in_group(account, "Indirect Expenses", "Direct Expenses") and debits and any(word in name.lower() for word in ("rent", "lease")):
            items.append(Item(f"ledger:rent:{name}", f"Rent or lease agreement: {name}", _docs(f"Ledger \"{name}\", {_amount(debits)} booked during the year.", ("Rent or lease agreement in force during the year", "Landlord's PAN"))))

    threshold = abs(materiality) if materiality else Decimal("0")
    for group, label in (("Sundry Debtors", "debtor"), ("Sundry Creditors", "creditor")):
        parties = [r for r in active if account_in_group(r[0], group) and not _is_unbilled(r[0]) and abs(r[1]) >= threshold and r[1]]
        for account, closing, *_ in sorted(parties, key=lambda r: abs(r[1]), reverse=True)[:PARTY_LIMIT]:
            items.append(Item(f"ledger:{label}:{account.name}", f"Balance confirmation: {account.name}", _docs(
                f"{label.capitalize()} \"{account.name}\", closing balance {_amount(closing)}.", ("Balance confirmation from the party as at the year end",))))
    return items


def pool_item(code: str) -> Item | None:
    """A standard item by its code, whether or not it applies to the entity: the pool "Add document" picks from."""
    item = next((s for s in STANDARD if s.code == code), None)
    return Item(f"std:{item.code}", item.title, _docs("Standard document for the tax audit.", item.documents)) if item else None


def build_checklist(db: Session, engagement: Any, actor: Any, items: list[Item]) -> dict[str, int]:
    """Raise a draft request for each new item; drop drafts nobody touched whose item no longer applies.

    A request the client has seen (sent), worked on (file, status) or the firm decided on is never removed.
    """
    existing = {row.checklist_key: row for row in db.scalars(select(EvidenceRequest).where(
        EvidenceRequest.engagement_id == engagement.id, EvidenceRequest.checklist_key.is_not(None)))}
    wanted = {item.key for item in items}
    created = removed = 0
    for item in items:
        if item.key in existing:
            continue
        db.add(EvidenceRequest(
            organization_id=engagement.organization_id, engagement_id=engagement.id, title=item.title[:255],
            description=item.description[:2000], requested_by_user_id=actor.id, checklist_key=item.key[:255],
        ))
        created += 1
    for key, row in existing.items():
        if key not in wanted and row.published_at is None and row.status == "requested" and row.evidence_file_id is None:
            db.delete(row)
            removed += 1
    if created or removed:
        db.flush()
        append_activity(db, actor_id=actor.id, organization_id=engagement.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id,
                        action="evidence.checklist_built", object_type="engagement", object_id=engagement.id,
                        metadata={"created": created, "removed": removed})
    return {"created": created, "removed": removed}


BUCKETS = {
    "requested": "Yet to be received", "rejected": "Yet to be received",
    "uploaded": "Received", "under_review": "Received", "resubmitted": "Received", "accepted": "Received",
    "not_applicable": "Not to be received",
}
COLUMNS = ("No.", "Section", "Document", "What to provide", "Status", "Reason / note", "Client response")
WIDTHS = (6, 14, 40, 60, 20, 36, 40)


def to_xlsx(rows: list[Any], *, entity_name: str, period: str) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Documents"
    sheet.append([f"Documents required: {entity_name}"])
    sheet.append([f"Period {period}. Please send each document, or tell us why it does not apply, in the last column."])
    sheet.append([])
    sheet.append(list(COLUMNS))
    sheet["A1"].font = Font(bold=True, size=13)
    for cell in sheet[4]:
        cell.font = Font(bold=True)
    for position, row in enumerate(rows, start=1):
        note = row.na_reason if row.status == "not_applicable" else (row.rejection_note if row.status == "rejected" else "")
        sheet.append([position, row.source, row.title, row.description or "", BUCKETS.get(row.status, row.status), note or "", ""])
    for index, width in enumerate(WIDTHS, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row in sheet.iter_rows(min_row=5):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    sheet.freeze_panes = "A5"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


__all__ = ["BUCKETS", "STANDARD", "Item", "build_checklist", "checklist_items", "pool_item", "to_xlsx"]
