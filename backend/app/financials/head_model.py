"""Statement heads suggested by a small language model, for ledgers no rule covers.

The model runs in our own service (model-server/), so ledger names never leave our servers. It can only pick one of
the format's heads, and it is asked twice with the heads in opposite order: an answer that changes with the order is
a guess and is dropped. The question carries hints read from the books: the group's other ledgers, and heads worded like
its names. Score changes here with evals/statement_heads/run.py.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests

from app import settings
from app.financials import captions
from app.financials.formatpack import FormatPack, words

REQUEST_TIMEOUT_SECONDS = 300  # the first request after a quiet spell waits for the model to load, over a minute on Railway
WAKE_SECONDS = 180  # after a restart, the service refuses requests until the model is loaded
NAME_LENGTH = 80
GROUP_LEDGERS = 5  # other ledgers of the same group shown to the model
QUESTION = 2  # raise it when the question below changes: saved answers to the old one are then asked again

# What belongs under a head, where its caption does not say.
HINTS = {
    "BS.SF.RS": "retained earnings, general reserve, securities premium", "BS.OF.RS": "retained earnings, general reserve",
    "BS.OF.CAP": "capital brought in", "BS.OF.CUR": "drawings, current account", "BS.NCL.LTB": "term loans, vehicle loans, mortgages",
    "BS.CL.STB": "cash credit, overdraft, working capital loan", "BS.CL.TP": "suppliers, vendors, creditors",
    "BS.CL.OCL": "taxes and dues payable, GST output, TDS, PF, advances from customers", "BS.CL.STP": "provision for tax, provision for expenses",
    "BS.NCL.LTP": "provision for gratuity, leave", "BS.NCA.PPE": "machinery, vehicles, furniture, computers, and their accumulated depreciation",
    "BS.NCA.INT": "software, goodwill, patents", "BS.NCA.CWIP": "assets under construction", "BS.NCA.NCI": "shares held in other companies",
    "BS.NCA.LTLA": "security deposits given", "BS.CA.CI": "liquid funds held for under a year", "BS.CA.INV": "stock in hand",
    "BS.CA.TR": "customers, debtors", "BS.CA.CCE": "bank accounts, cash", "BS.CA.STLA": "advances given, GST input credit, TDS receivable",
    "BS.CA.OCA": "prepaid expenses, accrued income", "PL.IN.REV": "sales, service income", "PL.IN.OI": "interest, dividend, rent, misc income",
    "PL.EX.MAT": "raw material used", "PL.EX.PUR": "goods bought for resale", "PL.EX.CHG": "increase or decrease in finished goods or WIP",
    "PL.EX.EMP": "salary, wages, PF, staff welfare, director pay", "PL.EX.FIN": "interest on loans, loan charges",
    "PL.EX.DEP": "the year's depreciation charge", "PL.EX.OEX": "rent, power, repairs, audit fee, travel, freight, advertising",
}
HINT_WORDS = {code: words(hint) - captions.GENERIC for code, hint in HINTS.items()}
HEADS_WITH_WORD = Counter(word for found in HINT_WORDS.values() for word in found)


class HeadModelUnavailable(RuntimeError):
    """The model service is not configured or does not answer."""


def _hints(pack: FormatPack, ledger: Mapping[str, Any], path: list[str], side: tuple[str, str] | None) -> list[str]:
    """What the file already says about the ledger: its neighbours, and the heads its names are close to."""
    near = captions.near(pack, path)
    names = words(str(ledger["name"])) | words(path[0] if path else "")
    fit = {code: sum(1 / HEADS_WITH_WORD[word] for word in found & names) for code, found in HINT_WORDS.items() if code in pack.line_items and side in (None, captions.head_side(pack, code))}
    fitting = [code for code in sorted(fit, key=lambda code: (-fit[code], code)) if fit[code] and code not in near][:2]

    def labels(codes: list[str]) -> str:
        return " or ".join(pack.line(code)["label"] for code in codes)

    lines = []
    if others := ledger.get("group_ledgers"):
        lines.append("Other ledgers in the same group: " + "; ".join(" ".join(str(name).split())[:NAME_LENGTH // 2] for name in others[:GROUP_LEDGERS]))
    if near:
        lines.append(f"Hint: the group names are close to the head {labels(near)}.")
    if fitting:
        lines.append(f"Hint: words in the names also fit {labels(fitting)}.")
    return lines


def _request(pack: FormatPack, ledger: Mapping[str, Any], reverse: bool) -> dict[str, Any]:
    codes = sorted(pack.line_items, reverse=reverse)
    heads = "\n".join(
        f"- {pack.line(code)['label']} ({pack.sections[pack.line(code)['section']]['label']})" + (f": {HINTS[code]}" if code in HINTS else "")
        for code in codes
    )
    path = captions.group_path(ledger)
    side = captions.group_side(pack, path)
    groups = " under ".join(name[:NAME_LENGTH] for name in path) or "not given"
    amount = ledger["closing_balance"]
    balance = "debit" if amount > 0 else "credit" if amount < 0 else "nil"
    return {
        "messages": [
            {"role": "system", "content": "You file Indian company ledgers under financial statement heads. Debit balances are usually assets or expenses, credit balances liabilities, equity or income. "
                                          "The group usually tells what the ledger is; the ledger's own name decides when the group is broad.\n"
                                          f"Heads:\n{heads}\nReply with the one head the ledger belongs under."},
            {"role": "user", "content": f"Ledger: {' '.join(str(ledger['name']).split())[:NAME_LENGTH]}\nGroup: {groups}\nBalance: {balance} balance" + "".join(f"\n{line}" for line in _hints(pack, ledger, path, side))},
        ],
        "temperature": 0, "max_tokens": 40, "chat_template_kwargs": {"enable_thinking": False},
        "id_slot": int(reverse),  # one server slot per order, so each keeps its long list of heads read
        "response_format": {"type": "json_object", "schema": {"enum": [pack.line(code)["label"] for code in codes if side in (None, captions.head_side(pack, code))]}},
    }


def wait_until_ready() -> None:
    """Wait out a restart of the service: it refuses requests until the model is loaded."""
    url = settings.head_model_url()
    if url is None:
        raise HeadModelUnavailable("The suggestion model is not set up on this server.")
    deadline = time.monotonic() + WAKE_SECONDS
    while True:
        try:
            if requests.get(f"{url}/health", timeout=30).ok:
                return
        except requests.RequestException:
            pass
        if time.monotonic() > deadline:
            raise HeadModelUnavailable("The suggestion model did not start. Try again in a few minutes.")
        time.sleep(2)


def _ask(pack: FormatPack, ledger: Mapping[str, Any], reverse: bool) -> str | None:
    try:
        response = requests.post(f"{settings.head_model_url()}/v1/chat/completions", json=_request(pack, ledger, reverse), timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
    except (requests.RequestException, KeyError, IndexError, ValueError) as exc:
        raise HeadModelUnavailable("The suggestion model stopped answering. Try again in a few minutes.") from exc
    try:
        label = json.loads(content)
    except ValueError:
        return None
    return next((code for code, line in pack.line_items.items() if line["label"] == label), None)


def suggest(pack: FormatPack, ledger: Mapping[str, Any]) -> str | None:
    """The head of a ledger given as name, group_path or group_name, closing_balance and group_ledgers, the names of others in
    its group. None when the model is not sure."""
    if any("suspense" in words(name) for name in (str(ledger["name"]), *captions.group_path(ledger))):
        return None  # nobody knows yet what it holds, so a head would be a guess: it waits for a person
    with ThreadPoolExecutor(2) as pool:
        code, again = pool.map(lambda reverse: _ask(pack, ledger, reverse), (False, True))
    if code is None or code != again:
        return None
    # With no group to go by, an answer on the other side from the balance is as likely wrong as a contra account.
    if captions.group_side(pack, captions.group_path(ledger)) is None and ledger["closing_balance"] and (captions.head_side(pack, code)[1] == "debit") != (ledger["closing_balance"] > 0):
        return None
    return code
