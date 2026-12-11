"""Facts a GSTIN carries on its own, without calling GSTN.

A regular GSTIN is 2-digit state code + 10-character PAN + entity number +
'Z' (by default) + a mod-36 check character.
"""

from __future__ import annotations

import re
from typing import Optional

_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
# shortcut: regular taxpayer format only; UN bodies, NRTP and TDS/TCS registrations use other layouts. Widen if a client needs one.
_PATTERN = re.compile(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z][A-Z0-9][0-9A-Z]")

STATES = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh",
    "05": "Uttarakhand", "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh",
    "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur",
    "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal",
    "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat",
    "25": "Daman and Diu", "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra",
    "28": "Andhra Pradesh (before division)", "29": "Karnataka", "30": "Goa", "31": "Lakshadweep",
    "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry", "35": "Andaman and Nicobar Islands",
    "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory",
    "99": "Centre Jurisdiction",
}

# PAN 4th character: (holder type, entity constitution it implies). F covers both
# partnership firms and LLPs, so it implies no single constitution.
PAN_HOLDERS = {
    "A": ("Association of persons", "aop"), "B": ("Body of individuals", None), "C": ("Company", "company"),
    "F": ("Firm or LLP", None), "G": ("Government", None), "H": ("Hindu undivided family", None),
    "J": ("Artificial juridical person", None), "L": ("Local authority", None),
    "P": ("Individual", "proprietorship"), "T": ("Trust", "trust"),
}


class GstinError(ValueError):
    pass


def check_char(first14: str) -> str:
    total = 0
    for index, char in enumerate(first14):
        product = _CHARS.index(char) * (2 if index % 2 else 1)
        total += product // 36 + product % 36
    return _CHARS[(36 - total % 36) % 36]


def parse_gstin(value: str) -> dict[str, str | None]:
    gstin = value.strip().upper()
    if not _PATTERN.fullmatch(gstin):
        raise GstinError("GSTIN must be 15 characters: state code, PAN, entity number, 'Z' and a check character.")
    if gstin[:2] not in STATES:
        raise GstinError(f"GSTIN state code {gstin[:2]} is not a GST state code.")
    if gstin[5] not in PAN_HOLDERS:
        raise GstinError(f"PAN holder type '{gstin[5]}' in the GSTIN is not a valid PAN category.")
    if check_char(gstin[:14]) != gstin[14]:
        raise GstinError("GSTIN check character does not match; the number has a typo.")
    holder, constitution = PAN_HOLDERS[gstin[5]]  # 4th character of the PAN
    return {
        "gstin": gstin,
        "state_code": gstin[:2],
        "state": STATES[gstin[:2]],
        "pan_holder": holder,
        "constitution_hint": constitution,
    }


# An LLP's name must carry "LLP" (LLP Act, s.15), so a firm PAN without it is a partnership.
_LLP = re.compile(r"\b(llp|limited liability partnership)\b")
# shortcut: only the legal-form suffixes that settle the question; names like "& Co" or "Traders" say nothing.
_COMPANY = re.compile(r"\b(pvt|private|public)\s+(ltd|limited)\b|\b(ltd|limited|opc|one person company)\b")


def _name_hint(name: str) -> Optional[str]:
    text = re.sub(r"[^a-z0-9]+", " ", (name or "").lower())
    if _LLP.search(text):
        return "llp"
    return "company" if _COMPANY.search(text) else None


def suggest_constitution(name: str, gstin: Optional[str]) -> Optional[dict[str, str]]:
    """Best guess at an entity's constitution from its GSTIN's PAN holder type and its name, with the reason.

    A suggestion only: the constitution picks the statement format, so a person confirms it.
    """
    letter = None
    if gstin:
        try:
            parsed = parse_gstin(gstin)
        except GstinError:
            parsed = None
        if parsed:
            letter = parsed["gstin"][5]
            if parsed["constitution_hint"]:
                return {"constitution": parsed["constitution_hint"], "reason": f"The GSTIN's PAN is a {parsed['pan_holder'].lower()} PAN."}
    hint = _name_hint(name)
    if letter == "F":
        if hint == "llp":
            return {"constitution": "llp", "reason": "The GSTIN's PAN is a firm or LLP PAN and the name says LLP."}
        if hint is None:
            return {"constitution": "partnership", "reason": "The GSTIN's PAN is a firm or LLP PAN and the name does not say LLP, which an LLP's name must."}
        return None
    if letter is None and hint:
        return {"constitution": hint, "reason": "The name ends in " + ("LLP." if hint == "llp" else "a company suffix (Ltd, Limited, Pvt Ltd).")}
    return None


PAN_PATTERN = re.compile(r"[A-Z]{5}\d{4}[A-Z]")


def parse_pan(value: Optional[str]) -> Optional[str]:
    """Upper-cased PAN, None for blank; raises GstinError for anything else."""
    pan = (value or "").strip().upper()
    if not pan:
        return None
    if not PAN_PATTERN.fullmatch(pan):
        raise GstinError("PAN must be 10 characters: five letters, four digits and a letter.")
    return pan


TAN_PATTERN = re.compile(r"[A-Z]{4}\d{5}[A-Z]")


def parse_tan(value: Optional[str]) -> Optional[str]:
    """Upper-cased TAN, None for blank; raises GstinError for anything else."""
    tan = (value or "").strip().upper()
    if not tan:
        return None
    if not TAN_PATTERN.fullmatch(tan):
        raise GstinError("TAN must be 10 characters: four letters, five digits and a letter.")
    return tan


def mask_pan(pan: Optional[str]) -> Optional[str]:
    return f"{pan[:5]}****{pan[-1]}" if pan else None
