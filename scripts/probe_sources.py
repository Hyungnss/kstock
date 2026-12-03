"""데이터 출처가 이 실행 환경(로컬, GitHub Actions)에서 받아지는지 시험한다.

출처별로 최근 10 거래일 일봉을 받아 성공 / 0행 / 실패, 행 수, 마지막 날짜만 출력한다.
- 성공: 예외 없이 1행 이상 받음
- 0행: 예외 없이 끝났지만 빈 표를 돌려줌 (휴장만 있는 기간, 출처가 조용히 막은 경우 등).
  출처가 "값 없음"을 예외로 알리는 경우(yfinance YFPricesMissingError)도 0행으로 본다
- 실패: 예외가 남, 또는 표(DataFrame)가 아닌 것을 돌려줌
하나가 실패해도 나머지는 계속하고, 마지막에 표로 요약한다.
받은 데이터는 화면에 요약만 내고 파일로 저장하지 않는다.

    python scripts/probe_sources.py
"""

import datetime
import os
import sys
import time
from dataclasses import dataclass

# 최근 10 거래일을 휴장일(연휴, 주말)이 끼어도 덮도록 넉넉한 달력 일수로 받는다.
TRADING_DAYS = 10
LOOKBACK_DAYS = 30

YF_TICKERS = ["^GSPC", "^IXIC", "^SOX", "^VIX", "EWY", "KRW=X", "^TNX"]
KR_TARGETS = [
    # (이름, pykrx 코드, pykrx 종류, FinanceDataReader 코드)
    ("코스피", "1001", "index", "KS11"),
    ("삼성전자", "005930", "stock", "005930"),
    ("SK하이닉스", "000660", "stock", "000660"),
]


@dataclass
class ProbeResult:
    source: str
    item: str
    status: str  # 성공 / 0행 / 실패
    rows: int = 0
    last_date: str = "-"
    detail: str = ""
    seconds: float = 0.0


def _date_window(today):
    return today - datetime.timedelta(days=LOOKBACK_DAYS), today


def _last_date(frame):
    value = frame.index[-1]
    if hasattr(value, "date"):
        value = value.date()
    return str(value)[:10]


def _error_detail(e):
    message = str(e).strip().splitlines()[0][:80] if str(e).strip() else ""
    return f"{type(e).__name__}: {message}".rstrip(": ")


def probe(source, item, fetch, empty_errors=()):
    """fetch() 를 불러 결과를 성공 / 0행 / 실패로 나눈다. 예외는 밖으로 내지 않는다.

    empty_errors 에 든 예외는 출처가 "값 없음"을 알리는 것으로 보고 0행으로 나눈다.
    """
    import pandas as pd

    started = time.monotonic()
    try:
        frame = fetch()
    except Exception as e:  # 출처 하나의 실패가 전체를 멈추지 않게 모두 잡는다.
        status = "0행" if empty_errors and isinstance(e, empty_errors) else "실패"
        return ProbeResult(
            source, item, status,
            detail=_error_detail(e), seconds=time.monotonic() - started,
        )
    elapsed = time.monotonic() - started
    if not isinstance(frame, pd.DataFrame):
        return ProbeResult(
            source, item, "실패",
            detail=f"표가 아님: {type(frame).__name__}", seconds=elapsed,
        )
    frame = frame.dropna(how="all")
    if frame.empty:
        return ProbeResult(source, item, "0행", detail="빈 표", seconds=elapsed)
    frame = frame.sort_index().tail(TRADING_DAYS)
    detail = "" if len(frame) >= TRADING_DAYS else f"{TRADING_DAYS}행보다 적음"
    return ProbeResult(
        source, item, "성공",
        rows=len(frame), last_date=_last_date(frame), detail=detail, seconds=elapsed,
    )


def _yfinance_empty_errors():
    """yfinance 가 "가격 없음"을 알리는 예외. yfinance 를 불러올 수 없으면 빈 튜플."""
    try:
        from yfinance.exceptions import YFPricesMissingError
    except ImportError:
        return ()
    return (YFPricesMissingError,)


def build_probes(today):
    """(출처, 항목, fetch, empty_errors) 목록.

    도구는 fetch 안에서 불러와, 설치 문제도 그 출처의 실패로 남긴다.
    """
    start, end = _date_window(today)
    probes = []
    yf_empty_errors = _yfinance_empty_errors()

    for ticker in YF_TICKERS:
        def fetch(ticker=ticker):
            import yfinance as yf

            # yfinance 는 기본으로 오류를 숨기고 빈 표를 돌려준다. 오류를 드러내 '실패'로 구분한다.
            yf.config.debug.hide_exceptions = False
            return yf.Ticker(ticker).history(
                start=start.isoformat(),
                end=(end + datetime.timedelta(days=1)).isoformat(),
                interval="1d",
                auto_adjust=False,
            )

        probes.append(("yfinance", ticker, fetch, yf_empty_errors))

    for name, code, kind, _ in KR_TARGETS:
        def fetch(code=code, kind=kind):
            from pykrx import stock

            s, e = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")
            if kind == "index":
                return stock.get_index_ohlcv(s, e, code)
            return stock.get_market_ohlcv(s, e, code)

        probes.append(("pykrx", f"{name} {code}", fetch, ()))

    for name, _, _, code in KR_TARGETS:
        def fetch(code=code):
            import FinanceDataReader as fdr

            return fdr.DataReader(code, start.isoformat(), end.isoformat())

        probes.append(("FinanceDataReader", f"{name} {code}", fetch, ()))

    return probes


def format_table(results):
    header = ["출처", "항목", "결과", "행 수", "마지막 날짜", "초", "비고"]
    rows = [
        [r.source, r.item, r.status, str(r.rows), r.last_date, f"{r.seconds:.1f}", r.detail]
        for r in results
    ]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join(lines)


def summarize(results):
    counts = {status: 0 for status in ("성공", "0행", "실패")}
    for r in results:
        counts[r.status] += 1
    return f"성공 {counts['성공']}, 0행 {counts['0행']}, 실패 {counts['실패']} (모두 {len(results)})"


def main(today=None):
    today = today or datetime.date.today()
    start, end = _date_window(today)
    print(f"기간: {start} ~ {end} (달력 {LOOKBACK_DAYS}일 중 최근 {TRADING_DAYS} 거래일)")
    results = []
    for source, item, fetch, empty_errors in build_probes(today):
        result = probe(source, item, fetch, empty_errors)
        results.append(result)
        print(
            f"[{result.status}] {source} {item}: {result.rows}행, "
            f"마지막 {result.last_date} {result.detail}".rstrip()
        )
    table = format_table(results)
    print()
    print(table)
    print()
    print(summarize(results))
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(f"## 데이터 출처 시험 ({today})\n\n{table}\n\n{summarize(results)}\n")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
