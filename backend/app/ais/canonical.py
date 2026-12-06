"""Canonical AIS rows and the information-code table.

An AIS row is a plain dict, one per detail line of the AIS (the lowest grain the file has):

  category, info_code, info_description   from the block header and ais_codes_v1.json
  source_name, source_tan, source_pan     who reported it; SFT sources carry PAN.reporting-id
  txn_date, quarter                       payment/credit date, or reported-on date for SFT
  reported_value, modified_value          modified_value is None until taxpayer feedback changes it
  feedback_status                         taxpayer feedback (None when the file shows none)
  status                                  the AIS's own Active / Inactive marker; only Active counts
  source_ref                              {"page", "block", "line"}: where the row is in the file
  details                                 the layout's other columns (TDS deducted, GSTIN, period...)
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

CODES_FILE = Path(__file__).parent / "mappings" / "ais_codes_v1.json"


@lru_cache(maxsize=1)
def codes() -> dict[str, Any]:
    return json.loads(CODES_FILE.read_text(encoding="utf-8"))


def category_for(info_code: str) -> str:
    entry = codes()["codes"].get(info_code)
    return entry["category"] if entry else "UNMAPPED"
