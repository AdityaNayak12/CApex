"""TallyPrime XML request builder and post-parse checks for the connector upload path."""

from datetime import date
from xml.sax.saxutils import escape

from app.ingestion.tally_parser import TallyConnectorError


def _tally_date(value: date) -> str:
    return value.strftime("%-d-%b-%Y")


def build_ledger_request(company_name: str, period_start: date, period_end: date) -> bytes:
    """Build one read-only TDL request for account master data and vouchers."""
    company = escape(company_name)
    return f"""<ENVELOPE>
  <HEADER><VERSION>1</VERSION><TALLYREQUEST>EXPORT</TALLYREQUEST><TYPE>COLLECTION</TYPE><ID>LedgerScrutinyCollection</ID></HEADER>
  <BODY><DESC>
    <STATICVARIABLES>
      <SVCURRENTCOMPANY>{company}</SVCURRENTCOMPANY>
      <SVFROMDATE TYPE="Date">{_tally_date(period_start)}</SVFROMDATE>
      <SVTODATE TYPE="Date">{_tally_date(period_end)}</SVTODATE>
      <SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>
    </STATICVARIABLES>
    <TDL><TDLMESSAGE>
      <COLLECTION NAME="LedgerScrutinyCollection" ISINITIALIZE="Yes">
        <COLLECTION>LedgerScrutinyLedgers, LedgerScrutinyGroups, LedgerScrutinyVouchers</COLLECTION>
      </COLLECTION>
      <COLLECTION NAME="LedgerScrutinyGroups" ISINITIALIZE="Yes">
        <TYPE>Group</TYPE>
        <FETCH>Name, GUID, MasterID, Parent, ReservedName, IsRevenue, IsDeemedPositive, AffectsGrossProfit</FETCH>
      </COLLECTION>
      <COLLECTION NAME="LedgerScrutinyLedgers" ISINITIALIZE="Yes">
        <TYPE>Ledger</TYPE>
        <FETCH>Name, GUID, MasterID, Parent, OpeningBalance, ClosingBalance, IncomeTaxNumber, IsTDSApplicable, TDSApplicable, TDSRateName, TDSDeducteeType, TaxType, TDSDeducteeIsSpecialRate, TDSDeducteeSpecialRate, PartyGSTIN, LedGSTRegDetails.GSTIN, LedGSTRegDetails.ApplicableFrom</FETCH>
      </COLLECTION>
      <COLLECTION NAME="LedgerScrutinyVouchers" ISINITIALIZE="Yes">
        <TYPE>Voucher</TYPE>
        <FETCH>GUID, VCHKEY, MasterID, VoucherNumber, Date, VoucherTypeName, Narration, Reference, ReferenceDate, PartyGSTIN, AllLedgerEntries.LedgerName, AllLedgerEntries.Amount, AllLedgerEntries.IsDeemedPositive</FETCH>
      </COLLECTION>
    </TDLMESSAGE></TDL>
  </DESC></BODY>
</ENVELOPE>""".encode("utf-8")


def validate_parsed_tally(
    parsed: dict,
    *,
    company_name: str,
    period_start: date,
    period_end: date,
) -> None:
    """Post-parse checks for a connector upload."""
    if parsed["entity"]["name"] != company_name:
        raise TallyConnectorError("Tally response company does not match the requested company.")
    if (
        parsed["entity"]["financial_year_start"] != period_start
        or parsed["entity"]["financial_year_end"] != period_end
    ):
        raise TallyConnectorError("Tally response period does not match the requested period.")
    for ledger in parsed["ledgers"]:
        if ledger.get("closing_balance") is None:
            raise TallyConnectorError(
                "Tally response omitted a required closing balance."
            )
    if not parsed["vouchers"]:
        raise TallyConnectorError(
            "Tally response returned no vouchers. Check the selected company, period, and export configuration."
        )
