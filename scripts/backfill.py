"""과거 자료를 받아 기록 저장소(kstock-records)의 data/kstock.sqlite 에 이어서 넣고 새 커밋 하나로 push 한다.

    python scripts/backfill.py --repo records [--begin 2020-01-02] [--end 마지막 공개일]
    python scripts/backfill.py --repo records --last-business-days 10 --skip-holiday   # 매일 수집

- 대상: 코스피, 코스닥, 005930, 000660, 042700(금융위원회 API), 미 국채 금리(재무부 XML). 덮어쓰지 않기는 store 그대로.
- kstock-records 의 워크플로가 이 저장소를 고정 커밋으로 받아 돌린다. --repo 는 기록 저장소 checkout 폴더,
  커밋·push 는 records_git.py.
- 공개 로그에는 대상별 행 수, inserted/unchanged/revised, 호출 수, 커밋 해시만 남긴다. 가격 값은 남기지 않는다.
- 실패한 대상이 있어도 받은 만큼은 커밋하고 종료 코드 1 을 낸다(다시 돌리면 이어서 넣음).
"""

import argparse
import contextlib
import datetime
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import records_git  # noqa: E402
from kstock import store  # noqa: E402
from kstock.availability import KRX_HOLIDAYS, KST, is_business_day, last_published_day  # noqa: E402
from kstock.sources import datagokr, treasury  # noqa: E402

DEFAULT_BEGIN = datetime.date(2020, 1, 2)  # 금융위원회 API 가 주는 첫 해
TARGETS = datagokr.INDEX_NAMES + datagokr.STOCK_CODES
TREASURY_WAIT = 1.0  # 재무부 XML 을 달마다 받을 때 사이에 쉬는 초


class BackfillError(Exception):
    pass


def parse_args(argv):
    parser = argparse.ArgumentParser(description="과거 자료를 받아 기록 저장소에 커밋한다.")
    parser.add_argument("--repo", type=Path, required=True, help="기록 저장소 git 폴더")
    parser.add_argument("--begin", type=_date, default=DEFAULT_BEGIN, help="시작일 YYYY-MM-DD (기본 2020-01-02)")
    parser.add_argument("--end", type=_date, default=None, help="끝일 YYYY-MM-DD (기본: 마지막 공개일)")
    parser.add_argument("--last-business-days", type=int, default=None, metavar="N",
                        help="끝일까지 최근 N 영업일만 받는다(--begin 무시). 매일 수집용")
    parser.add_argument("--dashboard", action="store_true",
                        help="커밋 전에 기록 저장소 README.md 대시보드(scripts/dashboard.py)를 갱신해 같은 커밋에 넣는다")
    parser.add_argument("--skip-holiday", action="store_true",
                        help="오늘(KST)이 KRX 휴장일이면 아무것도 하지 않고 성공(0)으로 끝낸다")
    args = parser.parse_args(argv)
    if args.last_business_days is not None and args.last_business_days < 1:
        parser.error("--last-business-days 는 1 이상이어야 합니다.")
    return args


def business_days_back(end, n):
    """end 를 포함해 거꾸로 센 n 번째 KRX 영업일(end 가 휴장일이면 그 전 영업일부터 센다)."""
    day, found = end, 0
    while True:
        if is_business_day(day):
            found += 1
            if found == n:
                return day
        day -= datetime.timedelta(days=1)


def _date(text):
    return datetime.date.fromisoformat(text) if text.strip() else None


def check_range(begin, end):
    """호출하기 전에 기간을 확인한다. KRX 휴장일 목록이 없는 해는 공개 시각을 못 구하므로 막는다."""
    if begin > end:
        raise BackfillError(f"시작일 {begin} 이 끝일 {end} 보다 늦습니다.")
    missing = [y for y in range(begin.year, end.year + 1) if y not in KRX_HOLIDAYS]
    if missing:
        raise BackfillError(f"KRX 휴장일 목록이 없는 해가 있습니다: {missing}. kstock/availability.py 에 먼저 넣어 주세요.")


def year_chunks(begin, end):
    """기간을 해 단위로 나눈다(한 번에 받는 행 수를 줄임)."""
    while begin <= end:
        last = min(end, datetime.date(begin.year, 12, 31))
        yield begin, last
        begin = last + datetime.timedelta(days=1)


def months(begin, end):
    year, month = begin.year, begin.month
    while (year, month) <= (end.year, end.month):
        yield year, month
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


def _add(total, counts):
    for k, v in counts.items():
        total[k] = total.get(k, 0) + v


def collect_kr(client, conn, begin, end, now):
    """대상마다 해 단위로 받아 저장한다. 돌려주는 값: {대상: {rows, inserted, unchanged, revised, calls[, error]}}."""
    results = {}
    for target in TARGETS:
        kind = "index" if target in datagokr.INDEX_NAMES else "stock"
        fetch = client.index_prices if kind == "index" else client.stock_prices
        result = {"rows": 0, "inserted": 0, "unchanged": 0, "revised": 0}
        calls_before = client.calls_today()
        try:
            for first, last in year_chunks(begin, end):
                table = fetch(target, first, last)
                result["rows"] += len(table)
                _add(result, store.save_prices(conn, f"datagokr_{kind}", table.to_dict("records"), now))
        except datagokr.DataGoKrError as e:  # 결과 코드나 종류 이름만 남긴다(글은 남기지 않음)
            result["error"] = e.code or type(e).__name__
        except Exception as e:  # noqa: BLE001  예상 못 한 예외: 글에 값이 섞일 수 있어 종류 이름만, 다음 대상으로
            result["error"] = type(e).__name__
        result["calls"] = client.calls_today() - calls_before
        results[target] = result
        if result.get("error") == "DailyLimitError":
            break  # 한도에 이르면 남은 대상도 못 받는다
    return results


def collect_treasury(conn, begin, end, now, transport=None, sleep=time.sleep):
    result = {"rows": 0, "inserted": 0, "unchanged": 0, "revised": 0, "calls": 0}
    try:
        for i, (year, month) in enumerate(months(begin, end)):
            if i:
                sleep(TREASURY_WAIT)
            result["calls"] += 1
            rows = [r for r in treasury.fetch_month(year, month, transport=transport) if begin <= r["base_date"] <= end]
            result["rows"] += len(rows)
            _add(result, store.save_prices(conn, treasury.SOURCE, rows, now))
    except Exception as e:  # noqa: BLE001  TreasuryError 와 예상 못 한 예외 모두 종류 이름만
        result["error"] = type(e).__name__
    return {"미 국채 금리": result}


def format_result(name, r):
    line = (f"{name}: 행 {r['rows']}, inserted {r['inserted']}, unchanged {r['unchanged']}, "
            f"revised {r['revised']}, 호출 {r['calls']}회")
    return line + (f", 실패 {r['error']}" if "error" in r else "")


def main(argv=None, client=None, treasury_transport=None, now=None, sleep=time.sleep):
    args = parse_args(argv)
    now = now or datetime.datetime.now(KST)
    if args.skip_holiday and not is_business_day(now.date()):
        print(f"오늘({now.date()})은 KRX 휴장일이라 하지 않습니다.")
        return 0
    begin, end = args.begin or DEFAULT_BEGIN, args.end or last_published_day(now)
    if args.last_business_days:
        begin = business_days_back(end, args.last_business_days)
    try:
        check_range(begin, end)
        client = client or datagokr.DataGoKrClient()
        state = records_git.prepare_branch(args.repo)
    except (BackfillError, datagokr.MissingKeyError, records_git.RecordsGitError) as e:
        print(f"실패: {e}", file=sys.stderr)
        return 2
    print(f"기간 {begin} ~ {end}, 기록 저장소 {'이어서' if state == 'existing' else '빈 저장소(첫 커밋)'}")
    with contextlib.closing(store.connect(args.repo / records_git.DB_PATH)) as conn:
        results = collect_kr(client, conn, begin, end, now)
        results.update(collect_treasury(conn, begin, end, now, treasury_transport, sleep))
    for name, r in results.items():
        print(format_result(name, r))
    total = {k: sum(r[k] for r in results.values()) for k in ("inserted", "revised")}
    message = f"backfill {begin} ~ {end} (inserted {total['inserted']}, revised {total['revised']})"
    if args.dashboard:  # README 도 같은 커밋에(commit_and_push 는 스테이지 전체를 본다)
        try:
            import dashboard
            (args.repo / "README.md").write_text(dashboard.build_dashboard(args.repo, now), encoding="utf-8",
                                                 newline="\n")
            records_git.git(args.repo, "add", "--", "README.md")
        except Exception as e:  # noqa: BLE001  대시보드가 실패해도 받은 자료는 커밋한다(종류 이름만)
            print(f"대시보드 갱신 실패: {type(e).__name__}", file=sys.stderr)
    try:
        commit = records_git.commit_and_push(args.repo, message)
    except records_git.RecordsGitError as e:
        print(f"실패: {e}", file=sys.stderr)
        return 1
    print(f"커밋 {commit}" if commit else "바뀐 것이 없어 커밋하지 않았습니다.")
    return 1 if any("error" in r for r in results.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
