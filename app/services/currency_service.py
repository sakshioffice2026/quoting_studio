"""
Currency setting + money formatting for the whole application.

The selected currency is stored per tenant in
    <UPLOAD_FOLDER>/settings/tenant-<id>.json
so no database migration is needed.

Templates use the `money` / `money0` filters and the `currency_symbol` /
`currency_code` globals registered in app/__init__.py.
Server code uses format_money() and get_currency().
"""
from __future__ import annotations

import json
import os
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

from flask import current_app, g, has_request_context

DEFAULT_CODE = "INR"

# code -> display data.
#   pdf_symbol : symbol safe for built-in PDF fonts (no rupee/dirham glyph).
#   indian     : use lakh/crore digit grouping (12,34,567.00).
CURRENCIES = {
    "INR": {"name": "Indian Rupee",        "symbol": "\u20b9", "pdf_symbol": "Rs. ",  "indian": True},
    "USD": {"name": "US Dollar",           "symbol": "$",      "pdf_symbol": "$",     "indian": False},
    "EUR": {"name": "Euro",                "symbol": "\u20ac", "pdf_symbol": "EUR ",  "indian": False},
    "GBP": {"name": "British Pound",       "symbol": "\u00a3", "pdf_symbol": "\u00a3", "indian": False},
    "AED": {"name": "UAE Dirham",          "symbol": "AED ",   "pdf_symbol": "AED ",  "indian": False},
    "SAR": {"name": "Saudi Riyal",         "symbol": "SAR ",   "pdf_symbol": "SAR ",  "indian": False},
    "QAR": {"name": "Qatari Riyal",        "symbol": "QAR ",   "pdf_symbol": "QAR ",  "indian": False},
    "AUD": {"name": "Australian Dollar",   "symbol": "A$",     "pdf_symbol": "A$",    "indian": False},
    "CAD": {"name": "Canadian Dollar",     "symbol": "C$",     "pdf_symbol": "C$",    "indian": False},
    "NZD": {"name": "New Zealand Dollar",  "symbol": "NZ$",    "pdf_symbol": "NZ$",   "indian": False},
    "SGD": {"name": "Singapore Dollar",    "symbol": "S$",     "pdf_symbol": "S$",    "indian": False},
    "ZAR": {"name": "South African Rand",  "symbol": "R ",     "pdf_symbol": "R ",    "indian": False},
}


# ------------------------------------------------------------------ #
#  Storage
# ------------------------------------------------------------------ #

def _settings_path(tenant_id: int) -> str:
    folder = os.path.join(current_app.config["UPLOAD_FOLDER"], "settings")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, f"tenant-{int(tenant_id)}.json")


def _read_settings(tenant_id: int) -> dict:
    try:
        with open(_settings_path(tenant_id), "r", encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_settings(tenant_id: int, data: dict) -> None:
    path = _settings_path(tenant_id)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, path)


# ------------------------------------------------------------------ #
#  Tenant resolution
# ------------------------------------------------------------------ #

def resolve_tenant_id() -> int | None:
    """Tenant for the current request: public-link override first, then the
    logged-in user."""
    if not has_request_context():
        return None

    override = getattr(g, "currency_tenant_id", None)
    if override:
        return override

    try:
        from flask_login import current_user
        if current_user and current_user.is_authenticated:
            return current_user.tenant_id
    except Exception:
        pass
    return None


def use_tenant(tenant_id: int | None) -> None:
    """Pin the tenant for this request (used by public share pages)."""
    if has_request_context() and tenant_id:
        g.currency_tenant_id = tenant_id
        g.pop("_currency_cache", None)


# ------------------------------------------------------------------ #
#  Public API
# ------------------------------------------------------------------ #

def get_currency_code(tenant_id: int | None = None) -> str:
    tid = tenant_id or resolve_tenant_id()
    if not tid:
        return DEFAULT_CODE

    if has_request_context():
        cache = g.setdefault("_currency_cache", {})
        if tid in cache:
            return cache[tid]

    code = str(_read_settings(tid).get("currency_code") or DEFAULT_CODE).upper()
    if code not in CURRENCIES:
        code = DEFAULT_CODE

    if has_request_context():
        g._currency_cache[tid] = code
    return code


def get_currency(tenant_id: int | None = None) -> dict:
    code = get_currency_code(tenant_id)
    info = CURRENCIES[code]
    return {
        "code": code,
        "name": info["name"],
        "symbol": info["symbol"],
        "pdf_symbol": info["pdf_symbol"],
        "indian": info["indian"],
    }


def set_currency_code(tenant_id: int, code: str) -> str:
    code = (code or "").strip().upper()
    if code not in CURRENCIES:
        raise ValueError("Unsupported currency.")
    data = _read_settings(tenant_id)
    data["currency_code"] = code
    _write_settings(tenant_id, data)
    if has_request_context():
        g.pop("_currency_cache", None)
    return code


def list_currencies() -> list[dict]:
    return [
        {"code": code, "name": info["name"], "symbol": info["symbol"].strip()}
        for code, info in CURRENCIES.items()
    ]


def symbol(tenant_id: int | None = None, for_pdf: bool = False) -> str:
    info = get_currency(tenant_id)
    return info["pdf_symbol"] if for_pdf else info["symbol"]


# ------------------------------------------------------------------ #
#  Formatting
# ------------------------------------------------------------------ #

def _group_indian(digits: str) -> str:
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts + [tail])


def _group_western(digits: str) -> str:
    return f"{int(digits):,}"


def format_number(value, decimals: int = 2, indian: bool = False) -> str:
    try:
        number = Decimal(str(value if value not in (None, "") else 0))
    except (InvalidOperation, ValueError):
        number = Decimal(0)

    quantum = Decimal(10) ** -decimals
    number = number.quantize(quantum, rounding=ROUND_HALF_UP)

    negative = number < 0
    text = f"{abs(number):f}"
    whole, _, fraction = text.partition(".")
    whole = _group_indian(whole) if indian else _group_western(whole)

    out = whole + (("." + fraction) if decimals > 0 else "")
    return ("-" + out) if negative else out


def format_money(
    value,
    decimals: int = 2,
    tenant_id: int | None = None,
    for_pdf: bool = False,
) -> str:
    """e.g. format_money(1234567.5) -> '₹12,34,567.50' (INR) or '$1,234,567.50' (USD)."""
    info = get_currency(tenant_id)
    sym = info["pdf_symbol"] if for_pdf else info["symbol"]
    number = format_number(value, decimals, info["indian"])
    if number.startswith("-"):
        return "-" + sym + number[1:]
    return sym + number
