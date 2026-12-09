"""금융위원회 시세 API 의 실제 응답을 확인한다(수동 실행 워크플로 datagokr-check 용).

    python scripts/check_datagokr.py            # 오늘(KST) 전까지 최근 5 영업일
    python scripts/check_datagokr.py --days 3

- 대상 5개(코스피, 코스닥, 005930, 000660, 042700)를 받아 임시 DB 에 넣어 보고, 끝나면 DB 를 지운다.
- 공개 저장소의 Actions 로그에 남으므로 요약만 출력한다: 행 수, 첫·마지막 날짜, 호출 수, 필드 이름,
  빠진 필드, mkp/clpr 가 0 이나 빈 값인 행 수, vs·fltRt 유무와 뜻 확인(맞는 행 수), 결과 코드와 오류(키·URL 을 가린 글),
  게이트웨이 오류의 returnReasonCode·errMsg·returnAuthMsg(코드와 영문 이름만), 지수 이름 목록(likeIdxNm 검색).
- 가격 값, 인증키, 요청 URL 은 출력하지 않는다. 받은 데이터는 파일로 남기지 않는다.
"""

import argparse
import contextlib
import datetime
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kstock import store  # noqa: E402
from kstock.availability import KST, datagokr_available_at, is_business_day  # noqa: E402
from kstock.sources import datagokr  # noqa: E402

EXPECTED = {  # to_price_table 이 읽는 필드
    "index": ("basDt", "idxNm", "mkp", "hipr", "lopr", "clpr", "trqu"),
    "stock": ("basDt", "srtnCd", "itmsNm", "mkp", "hipr", "lopr", "clpr", "trqu"),
}
TARGETS = datagokr.INDEX_NAMES + datagokr.STOCK_CODES
_URL = re.compile(r"\w+://\S+")


def recent_business_days(today, days):
    """today 전(today 제외)의 최근 영업일 days 개 중 (첫날, 끝날)."""
    found, day = [], today
    while len(found) < days:
        day -= datetime.timedelta(days=1)
        if is_business_day(day):
            found.append(day)
    return found[-1], found[0]


def _blank_or_zero(value):
    try:
        return value is None or str(value).strip() == "" or float(value) == 0
    except ValueError:
        return False  # 숫자가 아닌 글은 0 으로 세지 않는다(변환 단계에서 오류로 나옴)


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def vs_checks(items):
    """vs 가 '전날 종가 대비'인지 값 없이 확인한다. 날짜순으로
    prev_close: clpr - vs == 전날 clpr 인 행 수 / 전날이 있는 행 수,
    flt_rate: fltRt ≈ vs / (clpr - vs) × 100 (0.01 차이까지) 인 행 수 / 계산할 수 있는 행 수."""
    rows = sorted(items, key=lambda i: str(i.get("basDt", "")))
    prev = {"match": 0, "total": 0}
    rate = {"match": 0, "total": 0}
    for before, item in zip([None, *rows], rows):
        clpr, vs, flt = _number(item.get("clpr")), _number(item.get("vs")), _number(item.get("fltRt"))
        if clpr is None or vs is None:
            continue
        before_close = _number(before.get("clpr")) if before else None
        if before_close is not None:
            prev["total"] += 1
            prev["match"] += abs(clpr - vs - before_close) < 1e-6
        if flt is not None and clpr != vs:
            rate["total"] += 1
            rate["match"] += abs(vs / (clpr - vs) * 100 - flt) <= 0.01 + 1e-9
    return {"prev_close": prev, "flt_rate": rate}


def _safe(message):
    """오류 글에서 URL 을 지운다(키는 클라이언트가 이미 가렸다)."""
    return _URL.sub("<URL>", message)


def check_target(client, conn, target, begin, end):
    """대상 하나를 받아 요약 dict 를 돌려준다. 값은 담지 않는다."""
    kind = "index" if target in datagokr.INDEX_NAMES else "stock"
    url, key_field, query = ((datagokr.INDEX_URL, "idxNm", {"idxNm": target}) if kind == "index"
                             else (datagokr.STOCK_URL, "srtnCd", {"likeSrtnCd": target}))
    calls_before = client.calls_today()
    summary = {"target": target, "result": "00"}
    try:
        items = client.fetch_all(url, {**query, "beginBasDt": begin.strftime("%Y%m%d"),
                                       "endBasDt": (end + datetime.timedelta(days=1)).strftime("%Y%m%d")})
        first, last = begin.strftime("%Y%m%d"), end.strftime("%Y%m%d")
        items = [i for i in items if i.get(key_field) == target and first <= str(i.get("basDt", "")) <= last]
        fields = sorted({name for item in items for name in item})
        summary.update(
            rows=len(items), fields=fields,
            missing=[f for f in EXPECTED[kind] if any(f not in item for item in items)],
            mkp_blank_or_zero=sum(_blank_or_zero(i.get("mkp")) for i in items),
            clpr_blank_or_zero=sum(_blank_or_zero(i.get("clpr")) for i in items),
            has_vs="vs" in fields, has_fltRt="fltRt" in fields, vs_checks=vs_checks(items),
            vs_zero=sum(_number(i.get("vs")) == 0 for i in items))
        dates = sorted(str(i.get("basDt", "")) for i in items)
        summary["dates"] = (dates[0], dates[-1]) if dates else None
        try:
            table = datagokr.to_price_table(items, kind)
            summary["saved"] = store.save_prices(conn, f"datagokr_{kind}", table.to_dict("records"),
                                                 datetime.datetime.now(datetime.timezone.utc))
        except datagokr.DataGoKrError as e:  # 변환 오류 글에는 값이 들어갈 수 있어 종류만 남긴다
            summary["result"] = "변환 실패"
            summary["error"] = ":".join(str(e).split(":")[:2])  # 안내 글과 예외 종류 이름까지만
    except datagokr.DataGoKrError as e:
        summary["result"] = e.code or type(e).__name__
        summary["error"] = _safe(str(e))
        if e.gateway:
            summary["gateway"] = e.gateway
    except Exception as e:  # noqa: BLE001  예상 못 한 예외: 글에 값이 섞일 수 있어 종류 이름만 남기고 다음 대상으로
        summary["result"] = type(e).__name__
    summary["calls"] = client.calls_today() - calls_before
    return summary


NAMES_SHOWN = 50


def last_published_day(now):
    """now 에 값이 이미 공개된(datagokr_available_at <= now) 가장 최근 영업일."""
    day = now.date()
    while not (is_business_day(day) and datagokr_available_at(day) <= now):
        day -= datetime.timedelta(days=1)
    return day


def index_names(client, day, words=("코스피", "코스닥")):
    """day 하루치에서 이름에 words 가 든 지수 이름 목록(이름만, 값은 빼고). 2024-12-06 이후 지수명 변경 확인용."""
    names = set()
    try:
        for word in words:
            items = client.fetch_all(datagokr.INDEX_URL, {"likeIdxNm": word, "basDt": day.strftime("%Y%m%d")})
            names.update(str(i.get("idxNm", "")) for i in items)
    except datagokr.DataGoKrError as e:
        return f"실패 {e.code or type(e).__name__}"
    except Exception as e:  # noqa: BLE001
        return f"실패 {type(e).__name__}"
    shown = sorted(names)[:NAMES_SHOWN]
    more = f" 외 {len(names) - len(shown)}개" if len(names) > len(shown) else ""
    return f"{len(names)}개: {', '.join(shown) or '없음'}{more}"


def format_summary(s):
    lines = [f"[{s['target']}] 결과 {s['result']}, 호출 {s['calls']}회"]
    if "error" in s:
        lines.append(f"  오류: {s['error']}")
    if "gateway" in s:
        lines.append(f"  게이트웨이: {datagokr.describe_gateway(s['gateway'])}")
    if "rows" in s:
        span = f"{s['dates'][0]} ~ {s['dates'][1]}" if s["dates"] else "없음"
        lines += [f"  행 {s['rows']}개, 날짜 {span}",
                  f"  필드: {', '.join(s['fields']) or '없음'}",
                  f"  빠진 필드: {', '.join(s['missing']) or '없음'}",
                  f"  mkp 0/빈 값 {s['mkp_blank_or_zero']}행, clpr 0/빈 값 {s['clpr_blank_or_zero']}행",
                  f"  vs {'있음' if s['has_vs'] else '없음'}, fltRt {'있음' if s['has_fltRt'] else '없음'}, "
                  f"vs = 0 {s['vs_zero']}행",
                  "  vs 뜻: 종가-vs=전날 종가 {0[match]}/{0[total]}행, fltRt≈vs/(종가-vs)×100 {1[match]}/{1[total]}행"
                  .format(s["vs_checks"]["prev_close"], s["vs_checks"]["flt_rate"])]
    if "saved" in s:
        lines.append(f"  임시 DB 저장: {s['saved']}")
    return "\n".join(lines)


def main(argv=None, client=None, now=None):
    parser = argparse.ArgumentParser(description="금융위원회 시세 API 실제 응답 확인(요약만 출력).")
    parser.add_argument("--days", type=int, default=5, help="최근 영업일 수 (기본 5)")
    args = parser.parse_args(argv)
    try:
        client = client or datagokr.DataGoKrClient()
    except datagokr.MissingKeyError as e:
        print(e, file=sys.stderr)
        return 2
    now = now or datetime.datetime.now(KST)
    begin, end = recent_business_days(now.date(), args.days)
    print(f"기간 {begin} ~ {end} (영업일 {args.days}일)")
    with tempfile.TemporaryDirectory() as tmp, contextlib.closing(store.connect(Path(tmp) / "check.sqlite")) as conn:
        summaries = [check_target(client, conn, target, begin, end) for target in TARGETS]
    for s in summaries:
        print(format_summary(s))
    published = last_published_day(now)
    print(f"지수 이름({published} 마지막 공개일, likeIdxNm 코스피·코스닥): {index_names(client, published)}")
    print(f"API 호출 합계 {client.calls_today()}회")
    return 0 if all(s["result"] == "00" for s in summaries) else 1


if __name__ == "__main__":
    sys.exit(main())
