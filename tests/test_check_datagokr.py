"""check_datagokr 스크립트 시험. 가짜 transport 만 쓰고, 출력에 값·키·URL 이 없는지 본다."""

import datetime
import io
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
NOW = datetime.datetime(2026, 12, 8, 9, 0, tzinfo=KST)  # 12/7 값은 12/8 13:00 공개 전 → 마지막 공개일 12/4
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
    code = check_datagokr.main([], client=client, now=NOW)
    out = capsys.readouterr()
    return code, out.out + out.err, urls


def assert_clean(text):
    for secret in (*PRICES, "FAKE", "serviceKey", "apis.data.go.kr", "http"):
        assert secret not in text


def test_recent_business_days():
    assert check_datagokr.recent_business_days(TODAY, 5) == (datetime.date(2026, 12, 1), datetime.date(2026, 12, 7))


NAMES = [page([{"idxNm": "코스피", "clpr": PRICES[3]}, {"idxNm": "코스피 200", "clpr": PRICES[3]}]), page([])]


def test_summary_has_no_values_or_key(capsys):
    responses = [page([item("코스피", "20261201"), item("코스피", "20261207", mkp="0")]),
                 page([item("코스닥", "20261202", clpr="", extra=False)]),
                 page([{**item("005930", "20261203"), "vs": "0"}, item("0059300", "20261203")]),  # 부분 일치는 빠짐
                 page([{k: v for k, v in item("000660", "20261204").items() if k != "trqu"}]),
                 page([]), *NAMES]
    code, text, urls = run(responses, capsys)
    assert len(urls) == 7 and "FAKE" in urls[0]  # 키는 요청에만 쓰임
    assert "/GetMarketIndexInfoService_V2/getStockMarketIndex_V2?" in urls[0]
    assert "/GetStockSecuritiesInfoService_V2/getStockPriceInfo_V2?" in urls[2]
    assert_clean(text)
    assert "[코스피] 결과 00, 호출 1회" in text and "행 2개, 날짜 20261201 ~ 20261207" in text
    assert "mkp 0/빈 값 1행, clpr 0/빈 값 0행" in text
    assert "mkp 0/빈 값 0행, clpr 0/빈 값 1행" in text and "vs 없음, fltRt 없음, vs = 0 0행" in text
    assert "vs 있음, fltRt 있음, vs = 0 1행" in text  # 005930 (부분 일치 행은 세지 않음)
    assert "필드: basDt, clpr, fltRt, hipr, idxNm, lopr, mkp, trqu, vs" in text
    assert "vs 뜻: 종가-vs=전날 종가 0/1행" in text
    assert "빠진 필드: trqu" in text and "[000660] 결과 변환 실패" in text
    assert "[042700] 결과 00, 호출 1회\n  행 0개, 날짜 없음" in text
    assert "지수 이름(2026-12-04 마지막 공개일, likeIdxNm 코스피·코스닥): 2개: 코스피, 코스피 200" in text
    assert "basDt=20261204" in urls[5]
    assert "API 호출 합계 7회" in text and code == 1  # 000660 변환 실패


def test_vs_checks_count_rows_only():
    rows = [{"basDt": "20261202", "clpr": "1100", "vs": "100", "fltRt": "10.00"},
            {"basDt": "20261201", "clpr": "1000", "vs": "-50", "fltRt": "-4.76"},  # 날짜순으로 맞춤
            {"basDt": "20261203", "clpr": "1100", "vs": "7", "fltRt": "0.64"},  # 전날 1100 과 안 맞음
            {"basDt": "20261204", "clpr": "", "vs": "1"}]  # 값이 없으면 세지 않음
    assert check_datagokr.vs_checks(rows) == {"prev_close": {"match": 1, "total": 2}, "flt_rate": {"match": 3, "total": 3}}


def test_errors_are_redacted(capsys):
    gateway = ("<OpenAPI_ServiceResponse><cmmMsgHeader><returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR"
               "</returnAuthMsg><returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>")
    url = f"https://apis.data.go.kr/x?serviceKey={KEY}"
    responses = [gateway, *[urllib.error.URLError(f"timed out {url}")] * 3, *[page([])] * 3, *NAMES]
    code, text, urls = run(responses, capsys)
    assert_clean(text)
    assert "[코스피] 결과 30, 호출 1회" in text and "returnReasonCode 30, returnAuthMsg SERVICE_KEY_IS_NOT_REG" in text
    assert "[코스닥] 결과 DataGoKrError, 호출 3회" in text and "<URL>" in text
    assert code == 1 and len(urls) == 9


def http_error(status, body):
    return urllib.error.HTTPError("https://x", status, "err", {}, io.BytesIO(body.encode("utf-8")))


def test_http_400_403_show_gateway_codes(capsys):
    url = f"https://apis.data.go.kr/x?serviceKey={KEY}"
    xml = ("<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg>"
           f"<returnAuthMsg>NO_OPENAPI_SERVICE_ERROR {url}</returnAuthMsg>"
           "<returnReasonCode>12</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>")
    responses = [http_error(400, xml), http_error(403, f"Forbidden: {url} {KEY}"), http_error(403, "Forbidden"),
                 *[page([])] * 2, *NAMES]
    code, text, _ = run(responses, capsys)
    assert_clean(text)
    assert "abc" not in text and "datagokr" not in text.replace(".", "")  # 키·주소 조각도 없음
    assert "[코스피] 결과 HTTP400" in text
    assert "게이트웨이: returnReasonCode 12, errMsg SERVICE ERROR, returnAuthMsg NO_OPENAPI_SERVICE_ERROR" in text
    assert "[코스닥] 결과 HTTP403" in text and "[005930] 결과 HTTP403, 호출 1회\n  오류: HTTP 오류 403\n" in text
    assert code == 1


def test_unexpected_error_keeps_type_only(capsys):
    responses = [page([item("코스피", "20261201", mkp={"x": PRICES[0]})]), *[page([])] * 4, *NAMES]
    code, text, _ = run(responses, capsys)
    assert_clean(text)
    assert "[코스피] 결과 TypeError, 호출 1회\n[코스닥] 결과 00" in text and code == 1


def test_missing_key(monkeypatch, capsys):
    monkeypatch.delenv("DATA_GO_KR_KEY", raising=False)
    assert check_datagokr.main([], now=NOW) == 2
    assert "DATA_GO_KR_KEY" in capsys.readouterr().err


def test_last_published_day_and_names_capped():
    assert check_datagokr.last_published_day(datetime.datetime(2026, 12, 8, 13, 0, tzinfo=KST)) == datetime.date(2026, 12, 7)
    assert check_datagokr.last_published_day(datetime.datetime(2026, 12, 6, 9, 0, tzinfo=KST)) == datetime.date(2026, 12, 3)
    many = [{"idxNm": f"코스피 {i:03d}"} for i in range(60)]
    client = datagokr.DataGoKrClient(environ={"DATA_GO_KR_KEY": KEY}, transport=lambda url, timeout: page(many),
                                     now=lambda: NOW)
    text = check_datagokr.index_names(client, TODAY, words=("코스피",))
    assert text.startswith("60개: 코스피 000, ") and text.endswith("코스피 049 외 10개")
