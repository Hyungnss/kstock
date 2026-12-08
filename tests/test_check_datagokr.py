"""check_datagokr 스크립트 시험. 가짜 transport 만 쓰고, 출력에 값·키·URL 이 없는지 본다."""

import datetime
import json
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import check_datagokr  # noqa: E402
from kstock.availability import KST  # noqa: E402
from kstock.sources import datagokr  # noqa: E402

KEY = "FAKE+KEY/abc=="
TODAY = datetime.date(2026, 12, 8)  # 화요일. 최근 5 영업일 = 12/1 ~ 12/7
PRICES = ("87654.3", "87655.1", "87601.9", "87700.2", "4321987")  # 출력에 나오면 안 되는 값


def page(items):
    return json.dumps({"response": {"header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."},
                                    "body": {"totalCount": len(items), "items": {"item": items}}}})


def item(target, day, mkp=PRICES[0], clpr=PRICES[3], extra=True):
    base = {"basDt": day, "mkp": mkp, "hipr": PRICES[1], "lopr": PRICES[2], "clpr": clpr, "trqu": PRICES[4]}
    base.update({"idxNm": target} if target in datagokr.INDEX_NAMES else {"srtnCd": target, "itmsNm": "가짜"})
    if extra:
        base.update(vs="12.5", fltRt="0.01")
    return base


def run(responses, capsys):
    urls = []

    def transport(url, timeout):
        urls.append(url)
        response = responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    client = datagokr.DataGoKrClient(environ={"DATA_GO_KR_KEY": KEY}, transport=transport, sleep=lambda s: None,
                                     now=lambda: datetime.datetime(2026, 12, 8, 9, 0, tzinfo=KST))
    code = check_datagokr.main([], client=client, today=TODAY)
    out = capsys.readouterr()
    return code, out.out + out.err, urls


def assert_clean(text):
    for secret in (*PRICES, "FAKE", "serviceKey", "apis.data.go.kr", "http"):
        assert secret not in text


def test_recent_business_days():
    assert check_datagokr.recent_business_days(TODAY, 5) == (datetime.date(2026, 12, 1), datetime.date(2026, 12, 7))


def test_summary_has_no_values_or_key(capsys):
    responses = [page([item("코스피", "20261201"), item("코스피", "20261207", mkp="0")]),
                 page([item("코스닥", "20261202", clpr="", extra=False)]),
                 page([item("005930", "20261203"), item("0059300", "20261203")]),  # 부분 일치는 빠짐
                 page([{k: v for k, v in item("000660", "20261204").items() if k != "trqu"}]),
                 page([])]
    code, text, urls = run(responses, capsys)
    assert len(urls) == 5 and "FAKE" in urls[0]  # 키는 요청에만 쓰임
    assert_clean(text)
    assert "[코스피] 결과 00, 호출 1회" in text and "행 2개, 날짜 20261201 ~ 20261207" in text
    assert "mkp 0/빈 값 1행, clpr 0/빈 값 0행" in text
    assert "mkp 0/빈 값 0행, clpr 0/빈 값 1행" in text and "vs 없음, fltRt 없음" in text
    assert "필드: basDt, clpr, fltRt, hipr, idxNm, lopr, mkp, trqu, vs" in text
    assert "빠진 필드: trqu" in text and "[000660] 결과 변환 실패" in text
    assert "[042700] 결과 00, 호출 1회\n  행 0개, 날짜 없음" in text
    assert "API 호출 합계 5회" in text and code == 1  # 000660 변환 실패


def test_errors_are_redacted(capsys):
    gateway = ("<OpenAPI_ServiceResponse><cmmMsgHeader><returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR"
               "</returnAuthMsg><returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>")
    url = f"https://apis.data.go.kr/x?serviceKey={KEY}"
    responses = [gateway, *[urllib.error.URLError(f"timed out {url}")] * 3, *[page([])] * 3]
    code, text, urls = run(responses, capsys)
    assert_clean(text)
    assert "[코스피] 결과 30, 호출 1회" in text and "SERVICE_KEY_IS_NOT_REGISTERED_ERROR" in text
    assert "[코스닥] 결과 DataGoKrError, 호출 3회" in text and "<URL>" in text
    assert code == 1 and len(urls) == 7


def test_missing_key(monkeypatch, capsys):
    monkeypatch.delenv("DATA_GO_KR_KEY", raising=False)
    assert check_datagokr.main([], today=TODAY) == 2
    assert "DATA_GO_KR_KEY" in capsys.readouterr().err
