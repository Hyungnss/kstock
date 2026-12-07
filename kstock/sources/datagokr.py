"""공공데이터포털 금융위원회 주식시세정보(getStockPriceInfo)·지수시세정보(getStockMarketIndex) 클라이언트.

- 인증키는 환경 변수 DATA_GO_KR_KEY 에서만 읽는다. 키는 로그, 예외 메시지, repr 에 남기지 않는다.
- 표준 라이브러리(urllib)만 쓴다.
- 요청·응답 이름(beginBasDt, srtnCd, mkp, clpr 등)은 공공데이터포털 활용명세를 따른다. 첫 실제 호출에서 다시 확인한다.
"""

import datetime
import http.client
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import pandas as pd

from kstock.availability import KST, datagokr_available_at

KEY_ENV = "DATA_GO_KR_KEY"
_BASE = "https://apis.data.go.kr/1160100/service"
STOCK_URL = f"{_BASE}/GetStockSecuritiesInfoService/getStockPriceInfo"
INDEX_URL = f"{_BASE}/GetMarketIndexInfoService/getStockMarketIndex"
STOCK_CODES = ("005930", "000660", "042700")
INDEX_NAMES = ("코스피", "코스닥")

NO_DATA = "03"  # NODATA_ERROR: 빈 결과로 본다
_RETRY_CODES = {"01", "02", "04", "05"}  # 서버 쪽 일시 오류만 다시 시도. 30(키)·22(한도) 등은 바로 실패
TABLE_COLUMNS = ["kind", "code", "name", "base_date", "open", "high", "low", "close", "volume", "available_at"]


class DataGoKrError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class MissingKeyError(DataGoKrError):
    pass


class DailyLimitError(DataGoKrError):
    pass


def _urlopen(url, timeout):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.read().decode("utf-8")


def parse_response(text):
    """응답 글을 (items, total_count) 로 바꾼다. 오류 응답이면 DataGoKrError."""
    text = text.strip()
    if text.startswith("<"):
        # 게이트웨이 오류(키, 한도 등)는 resultType=json 이어도 XML 로 온다.
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            raise DataGoKrError("XML 응답을 해석하지 못했습니다.") from None
        code = root.findtext(".//returnReasonCode") or root.findtext(".//resultCode")
        message = root.findtext(".//returnAuthMsg") or root.findtext(".//resultMsg") or ""
        if code == NO_DATA:
            return [], 0
        raise DataGoKrError(f"API 오류 {code}: {message}", code=code)
    try:
        response = json.loads(text)["response"]
        header, body = response["header"], response.get("body") or {}
    except (ValueError, KeyError, TypeError):
        raise DataGoKrError("응답 형식을 해석하지 못했습니다.") from None
    code = header.get("resultCode")
    if code == NO_DATA:
        return [], 0
    if code != "00":
        raise DataGoKrError(f"API 오류 {code}: {header.get('resultMsg', '')}", code=code)
    items = body.get("items") or {}
    item = items.get("item", []) if isinstance(items, dict) else []
    if isinstance(item, dict):  # 결과가 한 건이면 목록이 아니라 객체로 온다.
        item = [item]
    return item, int(body.get("totalCount") or 0)


class DataGoKrClient:
    def __init__(self, environ=None, transport=None, page_size=1000, max_attempts=3,
                 retry_wait=0.5, daily_limit=10000, timeout=20, sleep=time.sleep, now=None):
        key = (os.environ if environ is None else environ).get(KEY_ENV, "").strip()
        if not key:
            raise MissingKeyError(f"환경 변수 {KEY_ENV} 에 공공데이터포털 인증키를 넣어 주세요.")
        # 포털의 Encoding 키(% 포함)를 넣어도 두 번 인코딩되지 않게 Decoding 키로 맞춘다.
        self.__key = urllib.parse.unquote(key)
        if max_attempts < 1:
            raise ValueError("max_attempts 는 1 이상이어야 합니다.")
        self._transport = transport or _urlopen
        self.page_size, self.max_attempts, self.retry_wait = page_size, max_attempts, retry_wait
        self.daily_limit, self.timeout, self._sleep = daily_limit, timeout, sleep
        self._now = now or (lambda: datetime.datetime.now(KST))
        self._calls = {}

    def __repr__(self):
        return f"DataGoKrClient(calls_today={self.calls_today()})"

    def calls_today(self):
        """오늘(KST) 이 객체 기준으로 보낸 HTTP 요청 수. 다시 시도한 요청도 센다(포털 한도에 모두 잡힘)."""
        return self._calls.get(self._now().date(), 0)

    def _redact(self, text):
        for secret in {self.__key, urllib.parse.quote(self.__key, safe=""), urllib.parse.quote_plus(self.__key)}:
            text = text.replace(secret, "***")
        return text

    def _count_call(self):
        today = self._now().date()
        if self._calls.get(today, 0) >= self.daily_limit:
            raise DailyLimitError(f"오늘 호출 한도 {self.daily_limit}회에 이르렀습니다.")
        self._calls[today] = self._calls.get(today, 0) + 1

    def _request(self, url, params):
        query = urllib.parse.urlencode({"serviceKey": self.__key, "resultType": "json", **params})
        for attempt in range(self.max_attempts):  # max_attempts >= 1 이라 last 는 늘 정해짐
            if attempt:
                self._sleep(self.retry_wait * attempt)
            self._count_call()
            try:
                return parse_response(self._transport(f"{url}?{query}", self.timeout))
            except urllib.error.HTTPError as e:
                last = DataGoKrError(self._redact(f"HTTP 오류 {e.code}"), code=f"HTTP{e.code}")
                e.close()
                if e.code < 500:
                    break
            except DataGoKrError as e:
                last = DataGoKrError(self._redact(str(e)), code=e.code)
                if e.code not in _RETRY_CODES:
                    break
            except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
                last = DataGoKrError(self._redact(f"연결 오류: {type(e).__name__}: {e}"))
        raise last

    def fetch_all(self, url, params, max_pages=100):
        """페이지를 넘기며 모든 행을 받는다."""
        rows = []
        for page in range(1, max_pages + 1):
            items, total = self._request(url, {**params, "numOfRows": self.page_size, "pageNo": page})
            rows.extend(items)
            if not items or len(rows) >= total:
                return rows
        raise DataGoKrError(f"{max_pages} 페이지를 넘었습니다. 기간을 줄여 주세요.")

    def _prices(self, url, kind, key_field, key, params, begin, end):
        # endBasDt 는 "기준일자가 검색값보다 작은" 조건이라, end 를 넣으려면 하루 뒤를 준다.
        period = {"beginBasDt": begin.strftime("%Y%m%d"),
                  "endBasDt": (end + datetime.timedelta(days=1)).strftime("%Y%m%d")}
        items = self.fetch_all(url, {**params, **period})
        # likeSrtnCd 는 부분 일치라서, 코드와 기간을 다시 정확히 거른다.
        first, last = period["beginBasDt"], end.strftime("%Y%m%d")
        items = [i for i in items if i.get(key_field) == key and first <= str(i.get("basDt", "")) <= last]
        return to_price_table(items, kind)

    def stock_prices(self, code, begin, end):
        """종목(단축코드) 의 begin~end(포함) 일봉 원주가 표."""
        return self._prices(STOCK_URL, "stock", "srtnCd", code, {"likeSrtnCd": code}, begin, end)

    def index_prices(self, name, begin, end):
        """지수(코스피, 코스닥) 의 begin~end(포함) 일봉 표."""
        return self._prices(INDEX_URL, "index", "idxNm", name, {"idxNm": name}, begin, end)


def to_price_table(items, kind):
    """API 항목을 표준 표로 바꾼다. 값은 수정하지 않은 원주가 그대로다."""
    rows = []
    for item in items:
        try:
            base_date = datetime.datetime.strptime(item["basDt"], "%Y%m%d").date()
            rows.append({
                "kind": kind,
                "code": item["srtnCd"] if kind == "stock" else item["idxNm"],
                "name": item["itmsNm"] if kind == "stock" else item["idxNm"],
                "base_date": base_date,
                **{col: pd.to_numeric(item[field]) for col, field in
                   (("open", "mkp"), ("high", "hipr"), ("low", "lopr"), ("close", "clpr"), ("volume", "trqu"))},
                "available_at": datagokr_available_at(base_date),
            })
        except (KeyError, ValueError, TypeError) as e:
            raise DataGoKrError(f"항목을 표로 바꾸지 못했습니다: {type(e).__name__}: {e}") from None
    table = pd.DataFrame(rows, columns=TABLE_COLUMNS)
    return table.sort_values(["base_date", "code"], ignore_index=True)
