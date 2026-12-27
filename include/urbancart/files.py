from __future__ import annotations

import csv
import datetime as dt
import re
from pathlib import Path

SALES_FILE_RE = re.compile(r"^([A-Za-z0-9_-]+?)(?:_v([1-9]\d*))?\.csv$", re.IGNORECASE)


def list_sales_files(landing_dir, business_date: dt.date) -> dict[str, Path]:
    day_dir = Path(landing_dir) / "sales" / business_date.isoformat()
    if not day_dir.is_dir():
        return {}

    best: dict[str, tuple[int, Path]] = {}
    for entry in day_dir.iterdir():
        if not entry.is_file() or entry.stat().st_size == 0:
            continue
        m = SALES_FILE_RE.match(entry.name)
        if not m:
            continue

        store_id = m.group(1).upper()
        version = int(m.group(2)) if m.group(2) is not None else 1

        prev = best.get(store_id)
        if prev is None or version > prev[0]:
            best[store_id] = (version, entry)

    return {sid: best[sid][1] for sid in sorted(best)}


def expected_stores(landing_dir, business_date: dt.date) -> list[str]:
    stores_path = Path(landing_dir) / "stores.csv"
    result: list[str] = []
    with stores_path.open("r", newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            opened = dt.date.fromisoformat(row["opened_on"].strip())
            closed_raw = row["closed_on"].strip()
            closed = dt.date.fromisoformat(closed_raw) if closed_raw else None
            if opened <= business_date and (closed is None or business_date < closed):
                result.append(row["store_id"].strip().upper())
    return sorted(result)


def sales_ready(landing_dir, business_date: dt.date, min_share: float) -> bool:
    expected = expected_stores(landing_dir, business_date)
    if not expected:
        return True
    found = list_sales_files(landing_dir, business_date)
    present = sum(1 for sid in expected if sid in found)
    return (present / len(expected)) >= min_share
