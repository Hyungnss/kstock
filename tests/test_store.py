"""SQLite 저장 시험. 임시 DB 만 쓴다."""

import datetime
import sqlite3

import pytest

from kstock import store
from kstock.availability import KST

FETCHED = datetime.datetime(2026, 12, 7, 8, 0, tzinfo=KST)


def row(close=1100, day=datetime.date(2026, 12, 4)):
    return {"code": "005930", "base_date": day, "open": 1000, "high": 1200, "low": 900, "close": close,
            "volume": 5000, "available_at": datetime.datetime(2026, 12, 7, 13, 0, tzinfo=KST)}


def all_rows(conn, table):
    return conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()


def test_insert_and_time_formats(tmp_path):
    conn = store.connect(tmp_path / "sub" / "k.sqlite")  # 없는 폴더도 만든다
    assert store.save_prices(conn, "datagokr_stock", [row()], FETCHED) == {"inserted": 1, "unchanged": 0, "revised": 0}
    assert all_rows(conn, "raw_prices") == [("datagokr_stock", "005930", "2026-12-04", 1000, 1200, 900, 1100, 5000,
                                             "2026-12-06T23:00:00+00:00", "2026-12-07T13:00:00+09:00", None, None)]


def test_same_key_never_overwritten_and_revisions_only_on_change(tmp_path):
    conn = store.connect(tmp_path / "k.sqlite")
    store.save_prices(conn, "datagokr_stock", [row()], FETCHED)
    later = FETCHED + datetime.timedelta(days=1)
    assert store.save_prices(conn, "datagokr_stock", [row()], later)["unchanged"] == 1
    assert all_rows(conn, "revisions") == []
    assert store.save_prices(conn, "datagokr_stock", [row(close=1150)], later)["revised"] == 1
    assert store.save_prices(conn, "datagokr_stock", [row(close=1150)], later)["unchanged"] == 1  # 같은 수정은 한 번만
    assert store.save_prices(conn, "datagokr_stock", [row(close=1100)], later)["revised"] == 1  # 되돌아가도 남김
    assert [r[6] for r in all_rows(conn, "raw_prices")] == [1100]  # 처음 값 그대로
    assert [r[7] for r in all_rows(conn, "revisions")] == [1150, 1100]


def test_index_and_stock_share_table_by_source(tmp_path):
    conn = store.connect(tmp_path / "k.sqlite")
    index_row = {**row(), "code": "코스피", "open": 1230.0, "close": 1234.56}
    store.save_prices(conn, "datagokr_stock", [row()], FETCHED)
    store.save_prices(conn, "datagokr_index", [index_row], FETCHED)
    assert [(r[0], r[1]) for r in all_rows(conn, "raw_prices")] == [("datagokr_stock", "005930"),
                                                                    ("datagokr_index", "코스피")]


def test_naive_times_rejected(tmp_path):
    conn = store.connect(tmp_path / "k.sqlite")
    with pytest.raises(ValueError, match="fetched_at"):
        store.save_prices(conn, "datagokr_stock", [row()], datetime.datetime(2026, 12, 7))
    with pytest.raises(ValueError, match="available_at"):
        store.save_prices(conn, "datagokr_stock", [{**row(), "available_at": datetime.datetime(2026, 12, 7)}], FETCHED)
    assert all_rows(conn, "raw_prices") == []


OLD_SCHEMA = """
CREATE TABLE raw_prices (source TEXT NOT NULL, code TEXT NOT NULL, date TEXT NOT NULL,
    open REAL, high REAL, low REAL, close REAL, volume REAL, fetched_at TEXT NOT NULL, available_at TEXT NOT NULL,
    PRIMARY KEY (source, code, date));
CREATE TABLE revisions (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, code TEXT NOT NULL,
    date TEXT NOT NULL, open REAL, high REAL, low REAL, close REAL, volume REAL,
    fetched_at TEXT NOT NULL, available_at TEXT NOT NULL);
INSERT INTO raw_prices VALUES ('datagokr_stock', '005930', '2026-12-04', 1000, 1200, 900, 1100, 5000,
    '2026-12-06T23:00:00+00:00', '2026-12-07T13:00:00+09:00');
"""


def test_source_updated_at_saved_and_old_db_migrated(tmp_path):
    db = tmp_path / "old.sqlite"
    with sqlite3.connect(db) as old:
        old.executescript(OLD_SCHEMA)
    conn = store.connect(db)  # 예전 DB 에 열이 생기고 기존 행은 NULL
    store.connect(db).close()  # 두 번 열어도 그대로
    updated = datetime.datetime(2026, 11, 24, 17, 56, 12, tzinfo=KST)
    day = datetime.date(2026, 11, 10)
    counts = store.save_prices(conn, "treasury_par", [{**row(day=day), "source_updated_at": updated}], FETCHED)
    assert counts["inserted"] == 1
    assert [r[-2] for r in all_rows(conn, "raw_prices")] == [None, "2026-11-24T08:56:12+00:00"]
    later = {**row(day=day), "source_updated_at": updated + datetime.timedelta(days=1)}
    assert store.save_prices(conn, "treasury_par", [later], FETCHED)["unchanged"] == 1  # 값만 비교
    assert all_rows(conn, "revisions") == []
    with pytest.raises(ValueError, match="source_updated_at"):
        store.save_prices(conn, "treasury_par", [{**row(), "source_updated_at": datetime.datetime(2026, 11, 24)}],
                          FETCHED)


def test_base_price_saved_not_compared_and_old_db_migrated(tmp_path):
    db = tmp_path / "old.sqlite"
    with sqlite3.connect(db) as old:
        old.executescript(OLD_SCHEMA)
    conn = store.connect(db)
    assert all_rows(conn, "raw_prices")[0][-1] is None  # 예전 행은 NULL
    day = datetime.date(2026, 12, 3)
    store.save_prices(conn, "datagokr_stock", [{**row(day=day), "base_price": 1050}], FETCHED)
    assert all_rows(conn, "raw_prices")[-1][-1] == 1050
    again = store.save_prices(conn, "datagokr_stock", [{**row(day=day), "base_price": float("nan")}], FETCHED)
    assert again["unchanged"] == 1 and all_rows(conn, "revisions") == []  # 값만 비교
    store.save_prices(conn, "datagokr_stock", [{**row(day=datetime.date(2026, 12, 2)), "base_price": float("nan")}],
                      FETCHED)
    assert all_rows(conn, "raw_prices")[-1][-1] is None  # NaN 은 NULL
