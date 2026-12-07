"""금융위원회 시세 API 로 한국 지수·종목 일봉(원주가)을 받아 SQLite 에 넣는다.

    python scripts/collect_kr.py --begin 2026-12-01 --end 2026-12-04
    python scripts/collect_kr.py --begin 2026-12-01 --end 2026-12-04 --targets 코스피 005930 --db data/kstock.sqlite

- 인증키는 환경 변수 DATA_GO_KR_KEY 에서만 읽는다. 인자나 파일로 받지 않는다.
- DB 는 기본 data/kstock.sqlite 이다(.gitignore 대상, 저장소에 올리지 않음).
- 같은 날짜를 다시 받아도 덮어쓰지 않는다. 값이 바뀌었으면 revisions 표에 남는다(kstock/store.py).
- 대상 하나가 실패해도 나머지는 계속하고, 하나라도 실패하면 종료 코드 1 이다.
"""

import argparse
import contextlib
import datetime
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kstock import store  # noqa: E402
from kstock.sources import datagokr  # noqa: E402

DEFAULT_DB = Path("data") / "kstock.sqlite"
TARGETS = datagokr.INDEX_NAMES + datagokr.STOCK_CODES  # 코스피, 코스닥, 005930, 000660, 042700


def parse_args(argv):
    parser = argparse.ArgumentParser(description="한국 지수·종목 일봉을 받아 SQLite 에 넣는다.")
    parser.add_argument("--begin", type=datetime.date.fromisoformat, required=True, help="시작일 YYYY-MM-DD (포함)")
    parser.add_argument("--end", type=datetime.date.fromisoformat, required=True, help="끝일 YYYY-MM-DD (포함)")
    parser.add_argument("--targets", nargs="+", choices=TARGETS, default=list(TARGETS), help="기본: 전부")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help=f"SQLite 경로 (기본 {DEFAULT_DB})")
    args = parser.parse_args(argv)
    if args.begin > args.end:
        parser.error("--begin 이 --end 보다 늦습니다.")
    return args


def collect(client, conn, targets, begin, end, now=None):
    """대상마다 받아 저장한다. 돌려주는 값: {대상: 저장 결과 dict 또는 오류 글}."""
    results = {}
    for target in targets:
        kind = "index" if target in datagokr.INDEX_NAMES else "stock"
        try:
            fetch = client.index_prices if kind == "index" else client.stock_prices
            table = fetch(target, begin, end)
            fetched_at = now() if now else datetime.datetime.now(datetime.timezone.utc)
            results[target] = store.save_prices(conn, f"datagokr_{kind}", table.to_dict("records"), fetched_at)
        except datagokr.DailyLimitError as e:
            results[target] = f"실패: {e}"
            break  # 한도에 이르면 남은 대상도 못 받는다
        except datagokr.DataGoKrError as e:  # 메시지에는 키가 가려져 있다
            results[target] = f"실패: {e}"
    return results


def main(argv=None, client=None):
    args = parse_args(argv)
    try:
        client = client or datagokr.DataGoKrClient()
    except datagokr.MissingKeyError as e:
        print(e, file=sys.stderr)
        return 2
    with contextlib.closing(store.connect(args.db)) as conn:
        results = collect(client, conn, args.targets, args.begin, args.end)
    for target, result in results.items():
        print(f"{target}: {result}")
    print(f"API 호출 {client.calls_today()}회 (이 실행 기준)")
    return 0 if all(isinstance(r, dict) for r in results.values()) and len(results) == len(args.targets) else 1


if __name__ == "__main__":
    sys.exit(main())
