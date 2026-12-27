from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest

from urbancart import files, parsing, report, transform, warehouse

LANDING = Path(__file__).resolve().parents[1] / "data" / "landing"
D = dt.date.fromisoformat


def test_list_sales_files_versions_empty_and_case(tmp_path):
    day = D("2026-12-09")
    d = tmp_path / "sales" / "2026-12-09"
    d.mkdir(parents=True)
    (d / "s03.csv").write_text("h\n1\n", encoding="utf-8")
    (d / "S03_v2.csv").write_text("h\n2\n", encoding="utf-8")
    (d / "S03_v10.csv").write_text("h\n10\n", encoding="utf-8")
    (d / "S04.csv.part").write_text("h\n1\n", encoding="utf-8")
    (d / "S08.csv").write_text("", encoding="utf-8")
    (d / "README.txt").write_text("ignore", encoding="utf-8")

    found = files.list_sales_files(tmp_path, day)
    assert list(found.keys()) == ["S03"]
    assert found["S03"].name == "S03_v10.csv"
    assert files.list_sales_files(tmp_path, D("2026-12-25")) == {}


def test_expected_stores_open_close_and_ready():
    assert "S13" in files.expected_stores(LANDING, D("2026-12-07"))
    assert "S13" not in files.expected_stores(LANDING, D("2026-12-08"))
    # No stores expected -> always ready
    assert files.sales_ready(LANDING, D("2020-01-01"), 1.0) is True


def test_parsing_edge_cases():
    ts = parsing.parse_sold_at("2026-12-05T14:40:47+05:00")
    assert ts == dt.datetime(2026, 12, 5, 14, 40, 47, tzinfo=parsing.TZ)
    assert parsing.business_date_of(parsing.parse_sold_at("2026-12-06 03:59:59")) == D("2026-12-05")
    assert parsing.business_date_of(parsing.parse_sold_at("2026-12-06 04:00:00")) == D("2026-12-06")

    assert parsing.parse_qty("-2", "pcs") == Decimal("-2")
    assert parsing.parse_qty("0,848", "kg") == Decimal("0.848")
    assert parsing.parse_discount("0,15") == Decimal("0.15")
    assert parsing.parse_discount("0%") == Decimal("0")

    for bad in ("12 500", "1,250.50", "abc", "-", ""):
        with pytest.raises(ValueError):
            parsing.parse_decimal(bad)

    for bad_disc in ("1", "1.5", "-0.1", "100%", "120%"):
        with pytest.raises(ValueError):
            parsing.parse_discount(bad_disc)


def test_transform_validation_order_and_duplicates(tmp_path):
    f = tmp_path / "S01.csv"
    f.write_text(
        "\n".join(
            [
                "receipt_id,line_no,sold_at,sku,qty,unit_price,discount,payment",
                "R1,1,bad-ts,NOPE,0,-5,200%,cash",
                "R2,1,2026-12-04 12:00:00,NOPE,0,-5,200%,cash",
                "R3,1,2026-12-05 12:00:00,NOPE,0,-5,200%,cash",
                "R4,1,2026-12-05 12:00:00, sku-1 ,1.5,-5,200%,cash",
                "R5,1,2026-12-05 12:00:00,SKU-1,2,0,200%,cash",
                "R6,1,2026-12-05 12:00:00,SKU-1,2,100,100%,cash",
                "R7,1,2026-12-05 12:00:00, sku-1 ,2,100,10%,card",
                "R7,1,2026-12-05 12:00:00, sku-1 ,2,100,10%,card",
                "R7R,1,2026-12-05 12:05:00,SKU-2,-0.5,200,,cash",
            ]
        ),
        encoding="utf-8",
    )
    catalog = {"SKU-1": "pcs", "SKU-2": "kg"}
    b = transform.read_sales_file(f, D("2026-12-05"), catalog)
    assert b.rows_read == 9
    assert b.duplicates == 1
    assert b.rejects == [
        (2, "BAD_TIMESTAMP"),
        (3, "WRONG_DATE"),
        (4, "UNKNOWN_SKU"),
        (5, "BAD_QTY"),
        (6, "BAD_PRICE"),
        (7, "BAD_DISCOUNT"),
    ]
    assert len(b.rows) == 2
    assert b.rows[0]["amount"] == Decimal("180.00")
    assert b.rows[0]["payment"] == "CARD"
    assert b.rows[1]["amount"] == Decimal("-100.00")


def test_quality_and_report_with_fake_conn():
    class FakeCursor:
        def __init__(self, responses):
            self._responses = list(responses)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, params=None):
            pass

        def fetchall(self):
            return self._responses.pop(0)

        def fetchone(self):
            return self._responses.pop(0)

    class FakeConn:
        def __init__(self, responses):
            self._responses = responses

        def cursor(self):
            return FakeCursor(self._responses)

    assert warehouse.check_quality(FakeConn([[]]), D("2026-12-07"), 0.05) == ["NO_DATA"]
    assert warehouse.check_quality(
        FakeConn([[("S01", 100, 5), ("S08", 505, 177), ("S11", 0, 0)]]),
        D("2026-12-07"),
        0.05,
    ) == ["HIGH_REJECTS:S08"]

    rep_conn = FakeConn(
        [
            [("S01", 100, 2, 1)],
            [("BAD_PRICE", 2)],
            (Decimal("12345.60"),),
        ]
    )
    rep = report.build_report(
        rep_conn,
        D("2026-12-09"),
        ["S01", "S02"],
        {"S01": Path("S01.csv"), "S13": Path("S13.csv")},
    )
    assert rep["missing_stores"] == ["S02"]
    assert rep["ignored_files"] == ["S13.csv"]
    assert rep["net_amount"] == "12345.60"
    assert rep["rejects_by_reason"] == {"BAD_PRICE": 2}
