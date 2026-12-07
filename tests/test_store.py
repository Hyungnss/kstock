"""SQLite 저장 시험. 임시 DB 만 쓴다."""

import datetime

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
                                             "2026-12-06T23:00:00+00:00", "2026-12-07T13:00:00+09:00")]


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
