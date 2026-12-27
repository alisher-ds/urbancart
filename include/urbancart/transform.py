from __future__ import annotations

import csv
import datetime as dt
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from . import parsing

WHITESPACE_RE = re.compile(r"\s+")


@dataclass
class Batch:
    """The result of reading one POS file (given: don't change it)."""
    file_name: str
    rows: list[dict] = field(default_factory=list)       # valid, de-duplicated lines
    rejects: list[tuple[int, str]] = field(default_factory=list)   # (line_number, reason)
    rows_read: int = 0
    duplicates: int = 0


def load_catalog(landing_dir) -> dict[str, str]:
    """sku -> unit ('pcs' or 'kg'). Given."""
    with open(Path(landing_dir) / "catalog" / "products.csv", newline="", encoding="utf-8") as f:
        return {r["sku"].strip().upper(): r["unit"].strip() for r in csv.DictReader(f)}


def read_sales_file(path, business_date: dt.date, catalog: dict[str, str]) -> Batch:
    file_path = Path(path)
    batch = Batch(file_name=file_path.name)

    with file_path.open("r", newline="", encoding="utf-8") as fh:
        header_line = fh.readline()
        if not header_line:
            return batch
        delimiter = ";" if ";" in header_line else ","
        fh.seek(0)

        reader = csv.DictReader(fh, delimiter=delimiter)
        seen_keys: set[tuple[str, int]] = set()

        for line_number, rec in enumerate(reader, start=2):
            batch.rows_read += 1

            try:
                sold_at = parsing.parse_sold_at(rec.get("sold_at", ""))
            except ValueError:
                batch.rejects.append((line_number, "BAD_TIMESTAMP"))
                continue

            if parsing.business_date_of(sold_at) != business_date:
                batch.rejects.append((line_number, "WRONG_DATE"))
                continue

            sku = WHITESPACE_RE.sub("", rec.get("sku", "")).upper()
            unit = catalog.get(sku)
            if unit is None:
                batch.rejects.append((line_number, "UNKNOWN_SKU"))
                continue

            try:
                qty = parsing.parse_qty(rec.get("qty", ""), unit)
            except ValueError:
                batch.rejects.append((line_number, "BAD_QTY"))
                continue

            try:
                unit_price = parsing.parse_price(rec.get("unit_price", ""))
            except ValueError:
                batch.rejects.append((line_number, "BAD_PRICE"))
                continue

            try:
                discount = parsing.parse_discount(rec.get("discount", ""))
            except ValueError:
                batch.rejects.append((line_number, "BAD_DISCOUNT"))
                continue

            receipt_id = rec["receipt_id"].strip()
            line_no = int(rec["line_no"].strip())
            key = (receipt_id, line_no)
            if key in seen_keys:
                batch.duplicates += 1
                continue
            seen_keys.add(key)

            amount = (qty * unit_price * (Decimal("1") - discount)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            payment = (rec.get("payment") or "").strip().upper()

            batch.rows.append(
                {
                    "receipt_id": receipt_id,
                    "line_no": line_no,
                    "sold_at": sold_at,
                    "sku": sku,
                    "qty": qty,
                    "unit_price": unit_price,
                    "discount": discount,
                    "amount": amount,
                    "payment": payment,
                }
            )

    return batch
