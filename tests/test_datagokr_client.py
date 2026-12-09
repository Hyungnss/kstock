"""금융위원회 시세 API 클라이언트 시험. 실제 호출 없이 가짜 응답만 쓴다 (표 변환은 test_datagokr_table.py)."""

import datetime
import http.client
import json
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

from kstock.availability import KST
from kstock.sources import datagokr

FIXTURES = Path(__file__).parent / "fixtures" / "datagokr"
KEY = "FAKE+KEY/abc=="  # 가짜 키. + / = 가 URL 인코딩되는 경우를 함께 본다.
NOW = datetime.datetime(2026, 12, 7, 8, 0, tzinfo=KST)


def fixture(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def page(items, total, code="00"):
    body = {"totalCount": total, "items": {"item": items} if items else ""}
    return json.dumps({"response": {"header": {"resultCode": code, "resultMsg": "MSG"}, "body": body}})


def gateway_error(code, msg):
    return (f"<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg>"
            f"<returnAuthMsg>{msg}</returnAuthMsg><returnReasonCode>{code}</returnReasonCode>"
            f"</cmmMsgHeader></OpenAPI_ServiceResponse>")


class FakeTransport:
    def __init__(self, *responses):
        self.responses, self.urls = list(responses), []

    def __call__(self, url, timeout):
        self.urls.append(url)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def params(self, i):
        return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.urls[i]).query))


def client(*responses, **kwargs):
    transport = FakeTransport(*responses)
    kwargs.setdefault("sleep", lambda s: None)
    c = datagokr.DataGoKrClient(environ={"DATA_GO_KR_KEY": KEY}, transport=transport, now=lambda: NOW, **kwargs)
    return c, transport


def http_error(status):
    return urllib.error.HTTPError(f"https://x?serviceKey={KEY}", status, "err", {}, None)


def test_missing_key():
    for environ in ({}, {"DATA_GO_KR_KEY": "  "}):
        with pytest.raises(datagokr.MissingKeyError, match="DATA_GO_KR_KEY"):
            datagokr.DataGoKrClient(environ=environ, transport=FakeTransport())


def test_key_sent_once_and_encoded_key_not_double_encoded():
    c, t = client(fixture("index.json"))
    table = c.index_prices("코스피", datetime.date(2026, 12, 4), datetime.date(2026, 12, 4))
    assert len(table) == 1  # 결과가 한 건이면 item 이 목록이 아니라 객체로 옴
    assert (t.params(0)["serviceKey"], t.params(0)["idxNm"]) == (KEY, "코스피")
    encoded = datagokr.DataGoKrClient(environ={"DATA_GO_KR_KEY": urllib.parse.quote(KEY, safe="")},
                                      transport=FakeTransport(fixture("index.json")))
    assert encoded._DataGoKrClient__key == KEY
    assert "FAKE" not in repr(c)  # 키는 어떤 인코딩으로도 남지 않음 (모두 FAKE 를 포함)


def test_stock_query_and_exact_filter():
    c, t = client(fixture("stock.json"))
    table = c.stock_prices("005930", datetime.date(2026, 12, 3), datetime.date(2026, 12, 4))
    assert (t.params(0)["likeSrtnCd"], t.params(0)["resultType"]) == ("005930", "json")
    assert (t.params(0)["beginBasDt"], t.params(0)["endBasDt"]) == ("20261203", "20261205")  # 끝 날짜를 넣으려고 하루 뒤
    assert list(table["code"]) == ["005930", "005930"]  # 부분 일치한 0059300 은 빠짐
    only_friday = client(fixture("stock.json"))[0].stock_prices(
        "005930", datetime.date(2026, 12, 4), datetime.date(2026, 12, 4))
    assert list(only_friday["base_date"]) == [datetime.date(2026, 12, 4)]  # 기간 밖 행은 빠짐


def test_empty_responses():
    for response in (page([], 0), page([], 0, code="03"), gateway_error("03", "NODATA_ERROR")):
        c, _ = client(response)
        table = c.stock_prices("005930", datetime.date(2026, 12, 5), datetime.date(2026, 12, 6))
        assert table.empty and list(table.columns) == datagokr.TABLE_COLUMNS


def test_pagination():
    row = json.loads(fixture("stock.json"))["response"]["body"]["items"]["item"][0]
    c, t = client(page([row, row], 3), page([row], 3), page_size=2)
    assert len(c.fetch_all(datagokr.STOCK_URL, {})) == 3 and c.calls_today() == 2
    assert [(t.params(i)["pageNo"], t.params(i)["numOfRows"]) for i in range(2)] == [("1", "2"), ("2", "2")]


@pytest.mark.parametrize("code,msg", [("30", "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"),
                                      ("22", "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR")])
def test_key_and_limit_errors_not_retried(code, msg):
    c, t = client(gateway_error(code, msg), fixture("stock.json"))
    with pytest.raises(datagokr.DataGoKrError) as info:
        c.stock_prices("005930", datetime.date(2026, 12, 4), datetime.date(2026, 12, 4))
    assert info.value.code == code and msg in str(info.value)
    assert len(t.urls) == 1 and "FAKE" not in str(info.value)


def test_server_errors_retried():
    waits = []
    c, t = client(page([], 0, code="05"), http_error(502), http.client.IncompleteRead(b""), fixture("index.json"),
                  sleep=waits.append, max_attempts=4)
    assert len(c.index_prices("코스피", datetime.date(2026, 12, 4), datetime.date(2026, 12, 4))) == 1
    assert waits == [0.5, 1.0, 1.5] and len(t.urls) == c.calls_today() == 4  # 다시 시도한 요청도 셈


def test_network_error_message_hides_key():
    url = f"https://apis.data.go.kr/x?serviceKey={urllib.parse.quote_plus(KEY)}&raw={KEY}"
    c, t = client(*[urllib.error.URLError(f"timed out for {url}") for _ in range(3)])
    with pytest.raises(datagokr.DataGoKrError) as info:
        c.stock_prices("005930", datetime.date(2026, 12, 4), datetime.date(2026, 12, 4))
    assert len(t.urls) == 3 and "***" in str(info.value) and "FAKE" not in str(info.value)


def test_http_4xx_not_retried_and_max_attempts_checked():
    c, t = client(http_error(403), fixture("stock.json"))
    with pytest.raises(datagokr.DataGoKrError, match="HTTP 오류 403"):
        c.stock_prices("005930", datetime.date(2026, 12, 4), datetime.date(2026, 12, 4))
    assert len(t.urls) == 1
    with pytest.raises(ValueError, match="max_attempts"):
        client(max_attempts=0)


def test_bad_response_body():
    for text in ("not json", "<broken", json.dumps({"x": 1})):
        c, _ = client(text)
        with pytest.raises(datagokr.DataGoKrError, match="해석하지 못했습니다"):
            c.fetch_all(datagokr.STOCK_URL, {})


def test_daily_limit_checked_before_call():
    c, t = client(fixture("index.json"), fixture("index.json"), daily_limit=1)
    c.index_prices("코스피", datetime.date(2026, 12, 4), datetime.date(2026, 12, 4))
    with pytest.raises(datagokr.DailyLimitError):
        c.index_prices("코스피", datetime.date(2026, 12, 4), datetime.date(2026, 12, 4))
    assert len(t.urls) == 1


def test_gateway_fields_narrowed_and_key_words_dropped():
    xml = ("<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR 87654</errMsg>"
           "<returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR 87654</returnAuthMsg>"
           "<returnReasonCode>30 x</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>")
    assert datagokr.gateway_error(xml) == {"returnReasonCode": "30", "errMsg": "SERVICE ERROR",
                                           "returnAuthMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"}
    assert datagokr.gateway_error("Forbidden: NO_OPENAPI_SERVICE_ERROR (12)") == {
        "returnAuthMsg": "NO_OPENAPI_SERVICE_ERROR"}
    plain = "ABCDEFGHIJKLMNOP"  # 영문만으로 된 키: 게이트웨이가 되돌려 줘도 그 낱말만 빠짐
    c = datagokr.DataGoKrClient(environ={"DATA_GO_KR_KEY": plain}, transport=FakeTransport())
    assert c._safe_gateway({"errMsg": "SERVICE ERROR ABCDEFGHIJ", "returnAuthMsg": "ABCDEFGHIJKL"}) == {
        "errMsg": "SERVICE ERROR"}
