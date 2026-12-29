"""A return uploaded as the books, or a SAP register uploaded as the return, is refused instead of matched the wrong way round."""
import gst_fixtures as fx
import pytest

import test_sap_purchase_register as purchase
import test_sap_sales_register as sales
from test_reconciliation_api import _entity_and_engagement, _register, client

XLSX = purchase.XLSX
PDF = "application/pdf"
SAP_PURCHASE = ("purchase.xlsx", purchase._register_xlsx(), XLSX)
SAP_SALES = ("sales.xlsx", sales._sheet([sales._line("A1", sales.C1, 100, (5, 0, 0))]), XLSX)
GSTR2B = ("2b.xlsx", fx.gstr2b_xlsx(), XLSX)
GSTR1 = ("gstr1.pdf", fx.gstr1_pdf(), PDF)
CHANGED = ("3b.pdf", fx._pdf(["Form GSTR-3B", "Year 2025-26", "Period January", "GSTIN of the supplier 09AAACZ9999Z1ZX"]), PDF)
LINES = ("lines.csv", b"invoice_number,amount\nINV-1,100\n", "text/csv")


def _import(kind, returns, books):
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    return client.post(f"/engagements/{engagement_id}/reconciliations/import", headers=headers, data={"kind": kind},
                       files=[*(("files", item) for item in returns), *(("book_file", item) for item in books)])


@pytest.mark.parametrize("kind, returns, books, message", [
    ("gst_2b_purchases", [SAP_PURCHASE], [GSTR2B], "purchase.xlsx is a SAP purchase register, not a return. Upload it as the books of a GSTR-2B reconciliation."),
    ("gstr1_sales", [SAP_SALES], [GSTR1], "sales.xlsx is a SAP sales register, not a return. Upload it as the books of a GSTR-1 reconciliation."),
    ("gstr1_sales", [SAP_SALES], [], "sales.xlsx is a SAP sales register, not a return."),
    ("gstr1_sales", [GSTR1, SAP_SALES], [], "sales.xlsx is a SAP sales register, not a return."),
    ("gst_2b_purchases", [LINES], [GSTR2B], "2b.xlsx is a GSTR-2B, not books. Upload it as the return."),
    ("gstr1_sales", [LINES], [GSTR1], "gstr1.pdf is a GSTR-1, not books. Upload it as the return."),
    ("gst_2b_purchases", [LINES], [("books.csv", b"invoice_number,amount\nINV-2,50\n", "text/csv"), GSTR2B], "2b.xlsx is a GSTR-2B, not books. Upload it as the return."),
    ("gstr3b_books", [LINES], [CHANGED], "3b.pdf is a GST return, not books. Upload it as the return."),
])
def test_a_file_in_the_wrong_slot_is_refused(kind, returns, books, message):
    response = _import(kind, returns, books)
    assert response.status_code == 422 and message in response.text, response.text


def test_a_return_added_later_as_the_books_is_refused():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    created = client.post(f"/engagements/{engagement_id}/reconciliations", headers=headers, json={"kind": "gst_2b_purchases", "source_rows": [{"invoice_number": "INV-1", "amount": 100}], "book_rows": []})
    assert created.status_code == 201, created.text
    url = f"/engagements/{engagement_id}/reconciliations/{created.json()['id']}/books"
    for item, name in ((GSTR2B, "GSTR-2B"), (GSTR1, "GSTR-1")):
        response = client.post(url, headers=headers, files={"book_file": item})
        assert response.status_code == 422 and f"is a {name}, not books. Upload it as the return." in response.text, response.text
