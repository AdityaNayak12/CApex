from __future__ import annotations

import logging

from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.audit.activity import require_role, get_engagement
from app.audit.analytics import build_schedule_iii
from app.audit.exports import export_evidence_zip, export_pdf, export_xlsx, preview_sheets
from app.audit.evidence import EvidenceFile, EvidenceVersion
from app.audit.immutability import require_mutable_engagement
from app.audit.findings import engagement_finding_scope
from app.audit.planning import Engagement
from app.audit.reconciliations import Reconciliation, bank_summary
from app.audit.workpapers import (
    WORKPAPER_REGISTRY,
    AlreadyLinked,
    Workpaper,
    WorkpaperService,
    WorkpaperVersion,
    generate_workpaper,
    missing_workpaper_inputs,
)
from app.auth.rate_limit import limit_heavy
from app.auth.security import get_current_user
from app.db.models import AuditActivity, AuditException, LedgerAccount, User
from app.db.session import get_db
from app.routers.analytics import _dataset_for_engagement, one_heavy_build_at_a_time
from app.errors import public_detail
from app.financials.models import Disclosure
from app.rules.account_groups import account_in_group


router = APIRouter(tags=["workpapers"])
logger = logging.getLogger(__name__)
WRITE_ROLES = ("admin", "partner", "manager", "preparer")


class WorkpaperCreate(BaseModel):
    workpaper_type: str
    name: str | None = Field(default=None, max_length=255)
    commentary: str | None = None


class WorkpaperPatch(BaseModel):
    name: str | None = Field(default=None, max_length=255)
    commentary: str | None = None
    status: str | None = None


class EvidenceLinkInput(BaseModel):
    version_id: int | None = None
    evidence_file_id: int | None = None
    evidence_version_id: int | None = None
    link_role: str = Field(default="supporting", max_length=50)


class FindingLinkInput(BaseModel):
    version_id: int | None = None
    exception_id: int
    link_role: str = Field(default="addressed", max_length=50)


class ReviewNoteInput(BaseModel):
    version_id: int | None = None
    body: str


def _workpaper(db: Session, engagement: Engagement, workpaper_id: int) -> Workpaper:
    row = db.execute(
        select(Workpaper).options(joinedload(Workpaper.versions)).where(
            Workpaper.id == workpaper_id,
            Workpaper.engagement_id == engagement.id,
            Workpaper.organization_id == engagement.organization_id,
        )
    ).unique().scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workpaper not found")
    return row


# Types no import can supply yet; none today. Readiness reports them as not obtainable rather than "run something".
NO_SOURCE_YET: frozenset[str] = frozenset()
# The books do not carry these schedules; the Financial statements disclosure forms collect them.
DISCLOSURE_SOURCES = {"fixed_assets": "ppe_movement", "related_party": "related_parties", "contingent_liabilities": "contingencies"}
LOANS_GROUP = "Loans & Advances (Asset)"


def _amount(value: Any) -> Decimal:
    return Decimal(str(value)) if value not in (None, "") else Decimal("0")


def _disclosure_schedule(db: Session, engagement: Engagement, workpaper_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    if workpaper_type == "fixed_assets":
        assets = []
        for row in payload.get("assets") or ():
            gross = _amount(row.get("gross_opening")) + _amount(row.get("additions")) - _amount(row.get("disposals"))
            depreciation = _amount(row.get("dep_opening")) + _amount(row.get("dep_for_year")) - _amount(row.get("dep_on_disposals"))
            assets.append({**row, "gross_closing": format(gross, "f"), "dep_closing": format(depreciation, "f"), "net_block": format(gross - depreciation, "f")})
        return {"assets": assets}
    if workpaper_type == "related_party":
        names = dict(db.execute(select(LedgerAccount.id, LedgerAccount.name).where(LedgerAccount.entity_id == engagement.entity_id)).all())
        parties = [{**row, "ledger": names.get(row.get("ledger"), row.get("ledger"))} for row in payload.get("parties") or ()]
        return {"parties": parties, "transactions": list(payload.get("transactions") or ())}
    return {"contingent": list(payload.get("contingent") or ()), "commitments": list(payload.get("commitments") or ())}


def _loans_schedule(db: Session, engagement: Engagement, dataset: dict[str, Any]) -> list[dict[str, Any]]:
    """Balances of ledgers under Loans & Advances (Asset); the ledger name stands in for the counterparty."""
    accounts = db.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == engagement.entity_id)).all()
    loans = {account.id: account for account in accounts if account_in_group(account, LOANS_GROUP)}
    return [
        {
            "counterparty": loans[row["ledger_account_id"]].name,
            "group": loans[row["ledger_account_id"]].group_name,
            "opening_balance": row["opening_balance"],
            "total_debits": row["total_debits"],
            "total_credits": row["total_credits"],
            "closing_balance": row["closing_balance"],
            "due_date": None,  # not held in the books
        }
        for row in dataset.get("snapshots") or ()
        if row["ledger_account_id"] in loans
    ]


@one_heavy_build_at_a_time
def _schedule_iii(db: Session, engagement: Engagement, cache: dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """(dataset, Schedule III report) for the engagement, or None without data; `cache` shares it across types."""
    if cache is not None and "schedule_iii" in cache:
        return cache["schedule_iii"]
    try:
        dataset = _dataset_for_engagement(db, engagement)
        built = None if not dataset.get("snapshots") and not dataset.get("journal_entries") else (dataset, build_schedule_iii(dataset, entity_id=engagement.entity_id))
    except Exception:
        logger.warning("Could not resolve workpaper source dataset", exc_info=True)
        built = None
    if cache is not None:
        cache["schedule_iii"] = built
    return built


def _source_data(db: Session, engagement: Engagement, workpaper_type: str, cache: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Collect only source rows that exist; no source means missing_inputs. `cache` shares the analytics build across types."""
    source: dict[str, Any] = {"engagement": {"id": engagement.id, "entity_id": engagement.entity_id}}
    if workpaper_type == "engagement_planning":
        source["planning"] = {"status": engagement.status, "scope": engagement.scope or {}}
        return source
    if workpaper_type in {"risk_assessment", "materiality_assessment", "sampling_plan"}:
        relation, source_key = {
            "risk_assessment": ("risks", "risks"),
            "materiality_assessment": ("materiality_assessments", "materiality"),
            "sampling_plan": ("sampling_plans", "sampling"),
        }[workpaper_type]
        rows = getattr(engagement, relation, [])
        if rows:
            source["planning"] = {source_key: [{"id": row.id, "inputs": getattr(row, "inputs_json", {}) or {}, "result": getattr(row, "calculation_result", {}) or {}} for row in rows]}
        return source if len(source) > 1 else None
    if workpaper_type in {"findings_summary", "exception_register"}:
        findings = db.scalars(
            select(AuditException).where(
                AuditException.entity_id == engagement.entity_id,
                AuditException.period_start == engagement.period_start,
                AuditException.period_end == engagement.period_end,
                engagement_finding_scope(db, engagement),
            ).order_by(AuditException.id)
        ).all()
        return {**source, "findings": [{"id": item.id, "rule_id": item.rule_id, "status": item.status, "message": item.message} for item in findings]} if findings else None
    if workpaper_type == "evidence_index":
        files = db.scalars(select(EvidenceFile).where(EvidenceFile.engagement_id == engagement.id).order_by(EvidenceFile.id)).all()
        return {**source, "evidence": [{"id": item.id, "name": item.name} for item in files]} if files else None
    if workpaper_type == "audit_trail":
        activities = db.scalars(select(AuditActivity).where(AuditActivity.engagement_id == engagement.id).order_by(AuditActivity.id)).all()
        return {**source, "audit_activity": [{"id": item.id, "action": item.action, "object_type": item.object_type} for item in activities]} if activities else None
    if workpaper_type == "workpaper_summary":
        rows = db.scalars(select(Workpaper).where(Workpaper.engagement_id == engagement.id).order_by(Workpaper.id)).all()
        return {**source, "workpapers": [{"id": item.id, "type": item.workpaper_type, "status": item.status} for item in rows]} if rows else None
    if workpaper_type == "tds_clause34":
        from app.routers.tds import clause34_schedule
        from app.tds.models import TdsRun

        run = db.scalar(select(TdsRun).where(TdsRun.engagement_id == engagement.id).order_by(TdsRun.id.desc()))
        return {**source, "tds": {"run_id": run.id, "pack": f"{run.pack_id} {run.pack_version}", "clause34": clause34_schedule(run)}} if run else None
    if workpaper_type == "ais_reconciliation":
        from app.ais.models import AisRun
        from app.routers.ais import _run_payload

        run = db.scalar(select(AisRun).where(AisRun.engagement_id == engagement.id).order_by(AisRun.id.desc()))
        if run is None:
            return None
        payload = _run_payload(run)
        return {**source, "ais": {"reconciliation": {
            "run_id": run.id, "source_id": run.source_id, "rule_version": run.rule_version, "config": run.config,
            "result_fingerprint": run.result_fingerprint, "summary": payload["summary"], "exceptions": payload["exceptions"],
        }}}
    if workpaper_type in DISCLOSURE_SOURCES:
        form_code = DISCLOSURE_SOURCES[workpaper_type]
        row = db.scalar(select(Disclosure).where(Disclosure.engagement_id == engagement.id, Disclosure.form_code == form_code))
        if row is not None and row.status == "not_applicable":
            schedule = {"not_applicable": row.reason or "Marked not applicable in Financial statements."}
        elif row is not None and row.payload:
            schedule = _disclosure_schedule(db, engagement, workpaper_type, row.payload)
            if row.status == "confirmed" and not any(schedule.values()):
                # A confirmed form with no rows is a nil return, not a missing input.
                schedule["none_reported"] = "Confirmed in Financial statements with no entries."
        else:
            return None
        return {
            **source,
            "analytics": {workpaper_type: {"status": "ready", **schedule}},
            "source_references": {"fs_disclosure_id": row.id, "form_code": form_code, "disclosure_status": row.status},
        }
    if workpaper_type == "loans_advances":
        built = _schedule_iii(db, engagement, cache)
        loans = _loans_schedule(db, engagement, built[0]) if built else []
        if not loans:
            return None
        return {
            **source,
            "analytics": {"loans_advances": {"status": "ready", "loans_and_advances": loans}},
            "dataset_fingerprint": built[0].get("dataset_fingerprint"),
            "source_batch_ids": built[0].get("source_batch_ids", []),
        }
    if workpaper_type == "bank_reconciliation":
        rows = db.scalars(select(Reconciliation).where(Reconciliation.engagement_id == engagement.id, Reconciliation.kind == "bank", Reconciliation.status != "discarded").order_by(Reconciliation.id)).all()
        if not rows:
            return None
        statements = [{"reconciliation_id": row.id, "status": row.status, **bank_summary(row)} for row in rows]  # one per bank account
        return {**source, "analytics": {"bank_reconciliation": {"status": "ready", "statements": statements}}, "source_references": {"reconciliation_ids": [row.id for row in rows]}}
    if workpaper_type in {"pf_reconciliation", "esi_reconciliation"}:
        from app.payroll.models import PayrollRun
        from app.payroll.rulepack import RulePackError
        from app.routers.payroll import _run_payload, tax_schedule
        from app.routers.tds import _jsonable

        scheme = workpaper_type.removesuffix("_reconciliation")
        rows = [{"id": row.id, "kind": row.kind, "status": row.status, "source_total": row.source_total, "matched_total": row.matched_total, "exception_total": row.exception_total}
                for row in db.scalars(select(Reconciliation).where(Reconciliation.engagement_id == engagement.id, Reconciliation.kind == scheme, Reconciliation.status != "discarded"))]
        run = db.scalar(select(PayrollRun).where(PayrollRun.engagement_id == engagement.id, PayrollRun.scheme == scheme).order_by(PayrollRun.id.desc()))
        if run is not None:
            payload = _run_payload(run, with_details=False)
            try:
                schedule = tax_schedule(db, engagement)
            except RulePackError:
                schedule = None
            rows.append(_jsonable({
                "payroll_run_id": run.id, "kind": f"payroll_{scheme}", "pack": f"{run.pack_id} {run.pack_version}", "pack_signed_off": run.pack_signed_off,
                "reconciled": payload["reconciled"], "gates": payload["gates"], "summary": run.summary,
                "tax_schedule": {**schedule, "employee": [r for r in schedule["employee"] if r["scheme"] == scheme], "employer": [r for r in schedule["employer"] if r["scheme"] == scheme]} if schedule else None,
            }))
        return {**source, "reconciliations": {scheme: rows}} if rows else None
    recon_types = {key.removesuffix("_reconciliation") for key in ("gst_2b_purchases", "gstr1_sales", "gstr3b_books", "tds_26as", "tds_deductor_deductee", "pf_reconciliation", "pt_reconciliation", "esi_reconciliation")}
    recon_kind = workpaper_type.removesuffix("_reconciliation")
    if workpaper_type in recon_types or recon_kind in {"gst_2b_purchases", "gstr1_sales", "gstr3b_books", "tds_26as", "tds_deductor_deductee", "pf", "pt", "esi"}:
        rows = db.scalars(select(Reconciliation).where(Reconciliation.engagement_id == engagement.id, Reconciliation.kind == recon_kind, Reconciliation.status != "discarded")).all()
        return {**source, "reconciliations": {recon_kind: [{"id": row.id, "kind": row.kind, "status": row.status, "source_total": row.source_total, "matched_total": row.matched_total, "exception_total": row.exception_total} for row in rows]}} if rows else None
    if workpaper_type in {"schedule_iii_balance_sheet", "schedule_iii_profit_loss", "financial_statements_notes"}:
        from app.financials.models import FinancialStatementDraft

        # The latest released draft is what the client signs; analytics are only the fallback before a release.
        draft = db.scalar(select(FinancialStatementDraft).where(FinancialStatementDraft.engagement_id == engagement.id).order_by(FinancialStatementDraft.version.desc()))
        if draft is not None:
            statements = draft.statements
            return {
                **source,
                "analytics": {"balance_sheet": statements["balance_sheet"], "profit_and_loss": statements["profit_and_loss"]},
                "financial_statements": {"notes": statements.get("notes", [])},
                "source_references": {"fs_draft_id": draft.id, "fs_draft_version": draft.version, "pack": f"{draft.pack_id} {draft.pack_version}", "result_fingerprint": draft.result_fingerprint},
            }
        if workpaper_type == "financial_statements_notes":
            return None
    built = _schedule_iii(db, engagement, cache)
    if built is None:
        return None
    dataset, report = built
    source["analytics"] = report
    source["dataset_fingerprint"] = dataset.get("dataset_fingerprint")
    source["source_batch_ids"] = dataset.get("source_batch_ids", [])
    return source


def _serialize(row: Workpaper) -> dict[str, Any]:
    current = row.versions[-1] if row.versions else None
    return {
        "id": row.id,
        "organization_id": row.organization_id,
        "engagement_id": row.engagement_id,
        "entity_id": row.entity_id,
        "workpaper_type": row.workpaper_type,
        "name": row.name,
        "commentary": row.commentary,
        "status": row.status,
        "version": row.version,
        "prepared_by_user_id": row.prepared_by_user_id,
        "reviewed_by_user_id": row.reviewed_by_user_id,
        "locked_at": row.locked_at,
        "payload": current.payload_json if current else {},
        "source_references": current.source_references if current else {},
        "professional_references": current.professional_references if current else [],
        "versions": [{"id": item.id, "version_number": item.version_number, "status": item.status, "created_at": item.created_at} for item in row.versions],
        "evidence_links": [{"id": link.id, "version_id": link.version_id, "evidence_file_id": link.evidence_file_id, "evidence_version_id": link.evidence_version_id, "link_role": link.link_role} for link in row.evidence_links],
        "finding_links": [{"id": link.id, "version_id": link.version_id, "exception_id": link.exception_id, "link_role": link.link_role} for link in row.finding_links],
        "review_notes": [{"id": note.id, "version_id": note.version_id, "author_user_id": note.author_user_id, "body": note.body, "created_at": note.created_at} for note in row.review_notes],
    }


def _export_data(db: Session, row: Workpaper) -> dict[str, Any]:
    current = row.versions[-1] if row.versions else None
    activities = db.scalars(
        select(AuditActivity).where(
            AuditActivity.engagement_id == row.engagement_id,
            AuditActivity.object_type == "workpaper",
            AuditActivity.object_id == row.id,
        ).order_by(AuditActivity.id)
    ).all()
    return {
        **_serialize(row),
        "payload_json": current.payload_json if current else {},
        "source_references": current.source_references if current else {},
        "evidence_links": [{"id": link.id, "version_id": link.version_id, "evidence_file_id": link.evidence_file_id, "evidence_version_id": link.evidence_version_id, "link_role": link.link_role} for link in row.evidence_links],
        "finding_links": [{"id": link.id, "version_id": link.version_id, "exception_id": link.exception_id, "link_role": link.link_role} for link in row.finding_links],
        "review_notes": [{"id": note.id, "version_id": note.version_id, "author_user_id": note.author_user_id, "body": note.body} for note in row.review_notes],
        "audit_trail": [{"id": item.id, "action": item.action, "actor_id": item.actor_id, "metadata": item.metadata_json} for item in activities],
    }


def _evidence_for_export(db: Session, row: Workpaper) -> list[EvidenceVersion]:
    """Resolve each valid link to one deterministic evidence version for ZIP export."""
    versions: list[EvidenceVersion] = []
    seen: set[int] = set()
    for link in sorted(row.evidence_links, key=lambda item: item.id):
        if link.evidence_version_id is not None:
            version = db.scalar(
                select(EvidenceVersion).where(
                    EvidenceVersion.id == link.evidence_version_id,
                    EvidenceVersion.organization_id == row.organization_id,
                    EvidenceVersion.engagement_id == row.engagement_id,
                )
            )
        elif link.evidence_file_id is not None:
            version = db.scalar(
                select(EvidenceVersion).where(
                    EvidenceVersion.evidence_file_id == link.evidence_file_id,
                    EvidenceVersion.organization_id == row.organization_id,
                    EvidenceVersion.engagement_id == row.engagement_id,
                ).order_by(EvidenceVersion.version_number.desc(), EvidenceVersion.id.desc()).limit(1)
            )
        else:
            version = None
        if version is not None and version.id not in seen:
            seen.add(version.id)
            versions.append(version)
    return versions


@router.get("/engagements/{engagement_id}/workpapers")
def list_workpapers(engagement_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement = get_engagement(db, engagement_id, current_user)
    rows = db.scalars(select(Workpaper).options(joinedload(Workpaper.versions)).where(Workpaper.engagement_id == engagement.id, Workpaper.organization_id == current_user.organization_id).order_by(Workpaper.id)).unique().all()
    return [_serialize(row) for row in rows]


@router.get("/engagements/{engagement_id}/workpaper-readiness", dependencies=[Depends(limit_heavy)])
def workpaper_readiness(engagement_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Which workpaper types could be generated right now, and what each missing one still needs. Saves nothing."""
    engagement = get_engagement(db, engagement_id, current_user)
    cache: dict[str, Any] = {}
    rows = []
    for key, spec in WORKPAPER_REGISTRY.items():
        missing = missing_workpaper_inputs(key, _source_data(db, engagement, key, cache))
        rows.append({
            "workpaper_type": key,
            "title": spec.title,
            "status": "missing_inputs" if missing else "ready",
            "missing_inputs": list(missing),
            "obtainable": not missing or key not in NO_SOURCE_YET,
        })
    return rows


@router.post("/engagements/{engagement_id}/workpapers", status_code=status.HTTP_201_CREATED)
def create_workpaper(engagement_id: int, payload: WorkpaperCreate, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement = get_engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, *WRITE_ROLES)
    if payload.workpaper_type not in WORKPAPER_REGISTRY:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Unsupported workpaper type")
    result = generate_workpaper(engagement, payload.workpaper_type, _source_data(db, engagement, payload.workpaper_type))
    if result.status == "missing_inputs":
        return {**result.to_dict(), "name": payload.name or WORKPAPER_REGISTRY[payload.workpaper_type].title}
    row = Workpaper(organization_id=current_user.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, workpaper_type=payload.workpaper_type, name=payload.name or WORKPAPER_REGISTRY[payload.workpaper_type].title, commentary=payload.commentary, prepared_by_user_id=current_user.id)
    db.add(row)
    db.flush()
    db.add(WorkpaperVersion(workpaper_id=row.id, version_number=1, status="draft", payload_json=result.payload, source_dataset_fingerprint=result.source_references.get("dataset_fingerprint"), source_references=result.source_references, professional_references=list(result.professional_references), prepared_by_user_id=current_user.id))
    db.commit()
    db.refresh(row)
    return _serialize(row)


@router.get("/engagements/{engagement_id}/workpapers/{workpaper_id}")
def get_workpaper(engagement_id: int, workpaper_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _serialize(_workpaper(db, get_engagement(db, engagement_id, current_user), workpaper_id))


@router.patch("/engagements/{engagement_id}/workpapers/{workpaper_id}")
def update_workpaper(engagement_id: int, workpaper_id: int, payload: WorkpaperPatch, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement = get_engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, *WRITE_ROLES)
    _workpaper(db, engagement, workpaper_id)  # 404 unless it belongs to this engagement
    try:
        updated = WorkpaperService(db).update(workpaper_id, payload.model_dump(exclude_unset=True), actor_id=current_user.id)
    except ValueError as exc:
        detail = public_detail(exc)
        error_status = status.HTTP_403_FORBIDDEN if "role" in detail.lower() or "outside the organization" in detail.lower() else status.HTTP_409_CONFLICT
        raise HTTPException(status_code=error_status, detail=detail) from exc
    db.commit()
    db.refresh(updated)
    return _serialize(updated)


@router.post("/engagements/{engagement_id}/workpapers/{workpaper_id}/evidence-links", status_code=status.HTTP_201_CREATED)
def add_evidence_link(engagement_id: int, workpaper_id: int, payload: EvidenceLinkInput, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement = get_engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, *WRITE_ROLES)
    row = _workpaper(db, engagement, workpaper_id)
    try:
        link = WorkpaperService(db).add_evidence_link(workpaper_id, version_id=payload.version_id, evidence_file_id=payload.evidence_file_id, evidence_version_id=payload.evidence_version_id, link_role=payload.link_role, actor_id=current_user.id)
    except AlreadyLinked as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=public_detail(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=public_detail(exc)) from exc
    db.commit()
    return {"id": link.id, "workpaper_id": row.id, "version_id": link.version_id, "evidence_file_id": link.evidence_file_id, "evidence_version_id": link.evidence_version_id, "link_role": link.link_role}


@router.post("/engagements/{engagement_id}/workpapers/{workpaper_id}/finding-links", status_code=status.HTTP_201_CREATED)
def add_finding_link(engagement_id: int, workpaper_id: int, payload: FindingLinkInput, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement = get_engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, *WRITE_ROLES)
    row = _workpaper(db, engagement, workpaper_id)
    try:
        link = WorkpaperService(db).add_finding_link(workpaper_id, version_id=payload.version_id, exception_id=payload.exception_id, link_role=payload.link_role, actor_id=current_user.id)
    except AlreadyLinked as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=public_detail(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=public_detail(exc)) from exc
    db.commit()
    return {"id": link.id, "workpaper_id": row.id, "version_id": link.version_id, "exception_id": link.exception_id, "link_role": link.link_role}


@router.post("/engagements/{engagement_id}/workpapers/{workpaper_id}/review-notes", status_code=status.HTTP_201_CREATED)
def add_review_note(engagement_id: int, workpaper_id: int, payload: ReviewNoteInput, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement = get_engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, *WRITE_ROLES)
    row = _workpaper(db, engagement, workpaper_id)
    try:
        note = WorkpaperService(db).add_review_note(workpaper_id, version_id=payload.version_id, body=payload.body, actor_id=current_user.id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=public_detail(exc)) from exc
    db.commit()
    return {"id": note.id, "workpaper_id": row.id, "version_id": note.version_id, "author_user_id": note.author_user_id, "body": note.body, "created_at": note.created_at}


@router.get("/engagements/{engagement_id}/workpapers/{workpaper_id}/preview/sheets", dependencies=[Depends(limit_heavy)])
def preview_workpaper_sheets(engagement_id: int, workpaper_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = _workpaper(db, get_engagement(db, engagement_id, current_user), workpaper_id)
    return {"sheets": preview_sheets(_export_data(db, row))}


@router.get("/engagements/{engagement_id}/workpapers/{workpaper_id}/export/{kind}", dependencies=[Depends(limit_heavy)])
def export_workpaper(engagement_id: int, workpaper_id: int, kind: Literal["pdf", "xlsx", "zip"], current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = _workpaper(db, get_engagement(db, engagement_id, current_user), workpaper_id)
    export_data = _export_data(db, row)
    if kind == "pdf":
        return Response(export_pdf(export_data), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="workpaper-{row.id}.pdf"'})
    if kind == "xlsx":
        return Response(export_xlsx(export_data), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="workpaper-{row.id}.xlsx"'})
    return Response(export_evidence_zip(export_data, _evidence_for_export(db, row)), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="workpaper-{row.id}-evidence.zip"'})
