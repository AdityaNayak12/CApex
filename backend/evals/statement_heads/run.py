"""Score the statement heads the rules and the small model suggest. Every ledger here is invented; no client data.

From backend/, with the model service (model-server/) or a local llama-server running:
    HEAD_MODEL_URL=http://127.0.0.1:8089 DATABASE_URL=sqlite:// SECRET_KEY=eval-only python evals/statement_heads/run.py [--show]
Run it before changing the model, the prompt or the hints. "--show" prints wrong answers for tune ledgers only, so
held ones stay a fair test.
"""

import collections
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.financials import formatpack, head_model  # noqa: E402
from app.financials.engine import suggest_line  # noqa: E402

# source | ledger | groups, deepest first | side | heads a reviewer would accept. Odd lines are tune, even lines are held.
LEDGERS = """
tally|HDFC Bank CA 0021|Bank Accounts > Current Assets|Dr|BS.CA.CCE
tally|Cash|Cash-in-hand > Current Assets|Dr|BS.CA.CCE
tally|Director Remuneration|Indirect Expenses|Dr|PL.EX.EMP
tally|EPF Employer Contribution|Indirect Expenses|Dr|PL.EX.EMP
tally|SBI Cash Credit A/c|Secured Loans > Loans (Liability)|Cr|BS.CL.STB
tally|Working Capital Demand Loan|Secured Loans > Loans (Liability)|Cr|BS.CL.STB
tally|Loan Processing Charges|Indirect Expenses|Dr|PL.EX.FIN
tally|Discount on Bills Discounting|Indirect Expenses|Dr|PL.EX.FIN
tally|Deferred Tax Liability|Provisions > Current Liabilities|Cr|BS.NCL.DTL
tally|Liquid Mutual Fund|Investments|Dr|BS.CA.CI
tally|Rent Paid|Indirect Expenses|Dr|PL.EX.OEX
tally|Audit Fees|Indirect Expenses|Dr|PL.EX.OEX
tally|Sales GST 18%|Sales Accounts|Cr|PL.IN.REV
tally|Interest on FD|Indirect Incomes|Cr|PL.IN.OI
tally|Input CGST|Duties & Taxes > Current Liabilities|Dr|BS.CA.STLA,BS.CA.OCA,BS.CL.OCL
tally|TDS Payable 194C|Duties & Taxes > Current Liabilities|Cr|BS.CL.OCL
tally|Sharma Traders|Sundry Creditors > Current Liabilities|Cr|BS.CL.TP
tally|Mehta & Sons|Sundry Debtors > Current Assets|Dr|BS.CA.TR
tally|Staff Medical Insurance|Indirect Expenses|Dr|PL.EX.EMP
tally|Canteen Expenses for Workers|Direct Expenses|Dr|PL.EX.EMP
tb|Office Rent|Administrative Expenses > Expenses|Dr|PL.EX.OEX
tb|Printing and Stationery|Admin & General Expenses > Expenditure|Dr|PL.EX.OEX
tb|Basic Salary|Employee Cost > Indirect Expenses|Dr|PL.EX.EMP
tb|Staff Incentive|Personnel Expenses > Indirect Expenses|Dr|PL.EX.EMP
tb|Export Debtors - Gulf Foods LLC|Trade Receivables > Current Assets|Dr|BS.CA.TR
tb|Kaveri Stores|Trade Receivables > Current Assets|Dr|BS.CA.TR
tb|Lathe Machine|Plant & Machinery > Fixed Assets|Dr|BS.NCA.PPE
tb|Office Laptops|Computers > Fixed Assets|Dr|BS.NCA.PPE
tb|Accumulated Depreciation - Vehicles|Vehicles > Fixed Assets|Cr|BS.NCA.PPE
tb|Accumulated Depreciation - Furniture|Furniture > Fixed Assets|Cr|BS.NCA.PPE
tb|HDFC Vehicle Loan|Term Loans > Secured Loans|Cr|BS.NCL.LTB
tb|ICICI Term Loan|Bank Borrowings > Loans|Cr|BS.NCL.LTB
tb|Professional Tax Payable|Statutory Dues > Current Liabilities|Cr|BS.CL.OCL
tb|GST Payable|Statutory Liabilities > Current Liabilities|Cr|BS.CL.OCL
tb|Freight Outward|Selling & Distribution Expenses > Expenses|Dr|PL.EX.OEX
tb|Advertisement|Marketing Expenses > Expenses|Dr|PL.EX.OEX
tb|Food Sales|Revenue from Operations|Cr|PL.IN.REV
tb|Room Revenue|Operating Revenue|Cr|PL.IN.REV
tb|Scrap Sales|Other Income|Cr|PL.IN.OI,PL.IN.REV
tb|Dividend Received|Non-operating Income|Cr|PL.IN.OI
tb|Bank Interest on OD|Finance Cost > Expenses|Dr|PL.EX.FIN
tb|Term Loan Interest|Finance Charges > Expenses|Dr|PL.EX.FIN
tb|Raw Cotton Stock|Inventories > Current Assets|Dr|BS.CA.INV
tb|Packing Material Stock|Stock > Current Assets|Dr|BS.CA.INV
tb|Prepaid Insurance|Prepaid Expenses > Current Assets|Dr|BS.CA.OCA,BS.CA.STLA
tb|Advance to Staff|Advances > Current Assets|Dr|BS.CA.STLA
tb|Equity Shares of Rs 10|Share Capital|Cr|BS.SF.SC
tb|Paid up Capital|Shareholders Funds|Cr|BS.SF.SC
tb|General Reserve|Shareholders Funds|Cr|BS.SF.RS
tb|Securities Premium|Shareholders Funds|Cr|BS.SF.RS
sap|Trade Rec-Domestic||Dr|BS.CA.TR
sap|Sundry Debtors - Export||Dr|BS.CA.TR
sap|Vendors - Domestic||Cr|BS.CL.TP
sap|GR/IR Clearing A/c||Cr|BS.CL.TP,BS.CL.OCL
sap|Plant & Mach-Gross Block||Dr|BS.NCA.PPE
sap|Accum Depn-Buildings||Cr|BS.NCA.PPE
sap|AuC - Factory Extension||Dr|BS.NCA.CWIP
sap|SAP Software Licence||Dr|BS.NCA.INT
sap|Depn-Plant & Machinery||Dr|PL.EX.DEP
sap|Depreciation-Furniture||Dr|PL.EX.DEP
sap|Sal & Wages-Factory||Dr|PL.EX.EMP
sap|Leave Encashment Exp||Dr|PL.EX.EMP
sap|Input SGST 9%||Dr|BS.CA.STLA,BS.CA.OCA
sap|TDS Receivable||Dr|BS.CA.STLA,BS.CA.OCA
sap|Output IGST Payable||Cr|BS.CL.OCL
sap|PF Payable||Cr|BS.CL.OCL
sap|Sales-Domestic FG||Cr|PL.IN.REV
sap|Revenue-Job Work||Cr|PL.IN.REV
sap|RM Consumption||Dr|PL.EX.MAT
sap|Raw Material Consumed||Dr|PL.EX.MAT
sap|Change in Stock-FG||Cr|PL.EX.CHG
sap|Inc/Dec in WIP||Dr|PL.EX.CHG
sap|Power & Fuel||Dr|PL.EX.OEX
sap|Repairs-Machinery||Dr|PL.EX.OEX
sap|Interest on Term Loan||Dr|PL.EX.FIN
sap|Bank Charges||Dr|PL.EX.FIN,PL.EX.OEX
sap|Exch Gain/Loss-Realised||Cr|PL.IN.OI,PL.EX.OEX
sap|Interest Income-FD||Cr|PL.IN.OI
sap|Provision for Gratuity||Cr|BS.NCL.LTP,BS.CL.STP
sap|Provision for Income Tax||Cr|BS.CL.STP
sap|Inventory-Raw Material||Dr|BS.CA.INV
sap|Stores & Spares Stock||Dr|BS.CA.INV
sap|Investment in Subsidiary||Dr|BS.NCA.NCI
sap|Security Deposit-Electricity||Dr|BS.NCA.LTLA,BS.NCA.ONCA
zoho|Accounts Receivable|Accounts Receivable|Dr|BS.CA.TR
zoho|Accounts Payable|Accounts Payable|Cr|BS.CL.TP
zoho|Undeposited Funds|Cash|Dr|BS.CA.CCE
zoho|Petty Cash|Cash|Dr|BS.CA.CCE
zoho|Kotak Current Account|Bank|Dr|BS.CA.CCE
zoho|Axis Bank 4410|Bank|Dr|BS.CA.CCE
zoho|Inventory Asset|Stock|Dr|BS.CA.INV
zoho|Finished Goods|Stock|Dr|BS.CA.INV
zoho|Employee Advance|Other Current Asset|Dr|BS.CA.STLA,BS.CA.OCA
zoho|Prepaid Expenses|Other Current Asset|Dr|BS.CA.OCA,BS.CA.STLA
zoho|Furniture and Equipment|Fixed Asset|Dr|BS.NCA.PPE
zoho|Delivery Van|Fixed Asset|Dr|BS.NCA.PPE
zoho|Unearned Revenue|Other Current Liability|Cr|BS.CL.OCL
zoho|Output CGST|Other Current Liability|Cr|BS.CL.OCL
zoho|Mortgages|Long Term Liability|Cr|BS.NCL.LTB
zoho|Bajaj Finance Loan|Long Term Liability|Cr|BS.NCL.LTB
zoho|Retained Earnings|Equity|Cr|BS.SF.RS
zoho|Share Capital|Equity|Cr|BS.SF.SC
zoho|Sales|Income|Cr|PL.IN.REV
zoho|Consulting Fees|Income|Cr|PL.IN.REV
zoho|Late Fee Income|Other Income|Cr|PL.IN.OI
zoho|Interest Income|Other Income|Cr|PL.IN.OI
zoho|Salaries and Employee Wages|Expense|Dr|PL.EX.EMP
zoho|Staff Welfare|Expense|Dr|PL.EX.EMP
zoho|Bank Fees and Charges|Expense|Dr|PL.EX.FIN,PL.EX.OEX
zoho|Telephone Expense|Expense|Dr|PL.EX.OEX
zoho|Depreciation Expense|Expense|Dr|PL.EX.DEP
zoho|IT and Internet Expenses|Expense|Dr|PL.EX.OEX
zoho|Cost of Goods Sold|Cost Of Goods Sold|Dr|PL.EX.PUR,PL.EX.MAT
zoho|Purchase of Trading Goods|Cost Of Goods Sold|Dr|PL.EX.PUR
"""
PACK = formatpack.load("schedule_iii_div1")
rows = []
for number, text in enumerate(LEDGERS.strip().splitlines()):
    source, name, groups, side, heads = text.split("|")
    path = [{"name": group} for group in groups.split(" > ") if group]
    rows.append({"source": source, "name": name, "group_path": path or None, "closing_balance": 1 if side == "Dr" else -1, "want": set(heads.split(",")), "split": "held" if number % 2 else "tune"})
assert all(code in PACK.line_items for row in rows for code in row["want"])

started = time.perf_counter()
with ThreadPoolExecutor(2) as pool:
    answers = list(pool.map(lambda row: head_model.suggest(PACK, row), rows))
seconds = time.perf_counter() - started
scores = collections.defaultdict(collections.Counter)
for row, model in zip(rows, answers):
    rule, _ = suggest_line(row, PACK)
    for way, code in {"1 rules": rule, "2 model": model, "3 rules, then model": rule or model}.items():
        verdict = "none" if code is None else "right" if code in row["want"] else "WRONG"
        for group in (row["source"], f"all {row['split']}", "all"):
            scores[group, way][verdict] += 1
    if "--show" in sys.argv and row["split"] == "tune" and model and model not in row["want"]:
        print(f"{row['source']:5} {row['name']:36} want {','.join(sorted(row['want'])):22} rule {rule or '-':11} model {model}")
for (group, way), count in sorted(scores.items()):
    print(f"{group:9} {way:20} right {count['right']:3}  wrong {count['WRONG']:3}  none {count['none']:3}")
print(f"{len(rows)} ledgers, {seconds:.0f} s")
