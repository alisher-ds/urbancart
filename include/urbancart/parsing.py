from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Tashkent")

NUMBER_RE = re.compile(r"^-?\d+(?:[.,]\d+)?$")
OFFSET_RE = re.compile(r"([+-])(\d{2}):?(\d{2})$")

NAIVE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%d.%m.%Y %H:%M:%S",
)


def parse_sold_at(text: str) -> dt.datetime:
    if not isinstance(text, str):
        raise ValueError(f"invalid timestamp: {text!r}")
    s = text.strip()
    if not s:
        raise ValueError("empty timestamp")

    src_tz = None
    core = s
    if core.endswith(("Z", "z")):
        src_tz = dt.timezone.utc
        core = core[:-1]
    else:
        m = OFFSET_RE.search(core)
        if m:
            sign = 1 if m.group(1) == "+" else -1
            hours = int(m.group(2))
            minutes = int(m.group(3))
            if hours > 23 or minutes > 59:
                raise ValueError(f"invalid offset: {text!r}")
            src_tz = dt.timezone(dt.timedelta(hours=sign * hours, minutes=sign * minutes))
            core = core[: m.start()]

    parsed = None
    for fmt in NAIVE_FORMATS:
        try:
            parsed = dt.datetime.strptime(core, fmt)
            break
        except ValueError:
            continue

    if parsed is None:
        raise ValueError(f"invalid timestamp: {text!r}")

    if src_tz is not None:
        return parsed.replace(tzinfo=src_tz).astimezone(TZ)
    return parsed.replace(tzinfo=TZ)


def business_date_of(ts: dt.datetime) -> dt.date:
    local = ts.astimezone(TZ) if ts.tzinfo is not None else ts.replace(tzinfo=TZ)
    return (local - dt.timedelta(hours=4)).date()


def parse_decimal(text: str) -> Decimal:
    if not isinstance(text, str):
        raise ValueError(f"invalid number: {text!r}")
    s = text.strip()
    if not NUMBER_RE.match(s):
        raise ValueError(f"invalid number: {text!r}")
    try:
        return Decimal(s.replace(",", "."))
    except InvalidOperation as exc:
        raise ValueError(f"invalid number: {text!r}") from exc


def parse_qty(text: str, unit: str) -> Decimal:
    qty = parse_decimal(text)
    if qty == 0:
        raise ValueError("qty cannot be zero")
    if unit == "pcs" and qty != qty.to_integral_value():
        raise ValueError(f"fractional qty for pcs: {text!r}")
    return qty


def parse_price(text: str) -> Decimal:
    price = parse_decimal(text)
    if price <= 0:
        raise ValueError(f"price must be positive: {text!r}")
    return price


def parse_discount(text: str) -> Decimal:
    if not isinstance(text, str):
        raise ValueError(f"invalid discount: {text!r}")
    s = text.strip()
    if not s:
        return Decimal("0")

    if s.endswith("%"):
        val = parse_decimal(s[:-1]) / Decimal("100")
    else:
        val = parse_decimal(s)

    if val < 0 or val >= 1:
        raise ValueError(f"discount out of range: {text!r}")
    return val
