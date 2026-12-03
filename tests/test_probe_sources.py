"""scripts/probe_sources.py 의 결과 분류 시험. 네트워크는 쓰지 않는다."""

import datetime
import importlib.util
from pathlib import Path

import pandas as pd

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "probe_sources.py"
spec = importlib.util.spec_from_file_location("probe_sources", SCRIPT)
probe_sources = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe_sources)


def frame(dates):
    index = pd.to_datetime(dates)
    return pd.DataFrame({"Close": range(len(dates))}, index=index)


def test_success_keeps_last_ten_rows():
    dates = pd.bdate_range("2026-11-01", periods=15)
    result = probe_sources.probe("src", "item", lambda: frame(dates))
    assert result.status == "성공"
    assert result.rows == 10
    assert result.last_date == str(dates[-1].date())
    assert result.detail == ""


def test_holiday_gap_and_fewer_rows():
    # 휴장일이 낀 기간: 날짜가 건너뛰어도 받은 행만 세고, 10행보다 적으면 비고에 적는다.
    dates = ["2026-09-23", "2026-09-24", "2026-10-06", "2026-10-07"]
    result = probe_sources.probe("src", "item", lambda: frame(dates))
    assert result.status == "성공"
    assert result.rows == 4
    assert result.last_date == "2026-10-07"
    assert "10행보다 적음" in result.detail


def test_unsorted_index_uses_latest_date():
    dates = ["2026-12-02", "2026-11-28", "2026-12-01"]
    result = probe_sources.probe("src", "item", lambda: frame(dates))
    assert result.last_date == "2026-12-02"


def test_timezone_aware_index():
    index = pd.date_range("2026-12-01", periods=2, tz="America/New_York")
    data = pd.DataFrame({"Close": [1.0, 2.0]}, index=index)
    result = probe_sources.probe("src", "item", lambda: data)
    assert result.last_date == "2026-12-02"


def test_empty_frame_is_zero_rows():
    result = probe_sources.probe("src", "item", lambda: pd.DataFrame())
    assert result.status == "0행"
    assert result.rows == 0
    assert result.last_date == "-"


def test_all_nan_rows_is_zero_rows():
    data = pd.DataFrame({"Close": [float("nan")]}, index=pd.to_datetime(["2026-12-01"]))
    result = probe_sources.probe("src", "item", lambda: data)
    assert result.status == "0행"


def test_exception_is_failure_and_does_not_raise():
    def boom():
        raise ConnectionError("blocked\nsecond line")

    result = probe_sources.probe("src", "item", boom)
    assert result.status == "실패"
    assert result.detail == "ConnectionError: blocked"


def test_exception_without_message():
    def boom():
        raise KeyError()

    result = probe_sources.probe("src", "item", boom)
    assert result.status == "실패"
    assert result.detail == "KeyError"


def test_non_frame_is_failure():
    result = probe_sources.probe("src", "item", lambda: None)
    assert result.status == "실패"
    assert "표가 아님" in result.detail


def test_one_failure_does_not_stop_others():
    fetchers = [
        ("a", "1", lambda: frame(["2026-12-01"])),
        ("b", "2", lambda: 1 / 0),
        ("c", "3", lambda: pd.DataFrame()),
    ]
    results = [probe_sources.probe(s, i, f) for s, i, f in fetchers]
    assert [r.status for r in results] == ["성공", "실패", "0행"]
    assert probe_sources.summarize(results) == "성공 1, 0행 1, 실패 1 (모두 3)"
    table = probe_sources.format_table(results)
    assert table.count("\n") == 4
    assert "| b | 2 | 실패 | 0 | - |" in table


def test_empty_error_is_zero_rows():
    class NoPrices(Exception):
        pass

    def missing():
        raise NoPrices("no price data")

    result = probe_sources.probe("src", "item", missing, empty_errors=(NoPrices,))
    assert result.status == "0행"
    assert result.detail == "NoPrices: no price data"
    # empty_errors 에 없는 예외는 그대로 실패다.
    result = probe_sources.probe("src", "item", lambda: 1 / 0, empty_errors=(NoPrices,))
    assert result.status == "실패"


def test_yfinance_prices_missing_is_zero_rows():
    from yfinance.exceptions import YFPricesMissingError

    def missing():
        raise YFPricesMissingError("^XX", "period=1d")

    probes = probe_sources.build_probes(datetime.date(2026, 12, 3))
    yf_empty_errors = [e for source, _, _, e in probes if source == "yfinance"]
    assert all(YFPricesMissingError in errors for errors in yf_empty_errors)
    result = probe_sources.probe("yfinance", "^XX", missing, yf_empty_errors[0])
    assert result.status == "0행"
    assert "YFPricesMissingError" in result.detail
    # 다른 출처는 이 예외를 0행으로 보지 않는다.
    other = [e for source, _, _, e in probes if source != "yfinance"]
    assert all(errors == () for errors in other)


def test_build_probes_covers_requested_sources():
    probes = probe_sources.build_probes(datetime.date(2026, 12, 3))
    names = [(source, item) for source, item, _, _ in probes]
    for ticker in ["^GSPC", "^IXIC", "^SOX", "^VIX", "EWY", "KRW=X", "^TNX"]:
        assert ("yfinance", ticker) in names
    for source in ["pykrx", "FinanceDataReader"]:
        items = [item for s, item in names if s == source]
        assert len(items) == 3
        assert any("005930" in item for item in items)
        assert any("000660" in item for item in items)
