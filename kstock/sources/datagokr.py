"""공공데이터포털 금융위원회 주식시세정보·지수시세정보 V2 클라이언트.

- 주소(2026-12 확인, 포털 페이지 15094808·15094807 의 swagger): 서비스 GetStockSecuritiesInfoService_V2 의
  getStockPriceInfo_V2, GetMarketIndexInfoService_V2 의 getStockMarketIndex_V2. 예전 주소(V2 없음)는
  NO_OPENAPI_SERVICE_ERROR(12)로 막혔다. 요청·응답 필드 이름은 예전과 같다.
- 지수는 "2024-12-06 이후 일부 지수명 변경" 안내가 있다. 코스피·코스닥의 idxNm 값은 활용가이드(보안문자 뒤)를
  못 열어 확인하지 못했다. scripts/check_datagokr.py 가 실제 이름 목록을 출력한다.

- 인증키는 환경 변수 DATA_GO_KR_KEY 에서만 읽는다. 키는 로그, 예외 메시지, repr 에 남기지 않는다.
- 표준 라이브러리(urllib)만 쓴다.
- 요청·응답 이름(beginBasDt, srtnCd, mkp, clpr 등)은 공공데이터포털 활용명세를 따른다. 첫 실제 호출에서 다시 확인한다.
"""

import datetime
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import pandas as pd

from kstock.availability import KST, datagokr_available_at

KEY_ENV = "DATA_GO_KR_KEY"
_BASE = "https://apis.data.go.kr/1160100"
STOCK_URL = f"{_BASE}/GetStockSecuritiesInfoService_V2/getStockPriceInfo_V2"
INDEX_URL = f"{_BASE}/GetMarketIndexInfoService_V2/getStockMarketIndex_V2"
STOCK_CODES = ("005930", "000660", "042700")
INDEX_NAMES = ("코스피", "코스닥")

NO_DATA = "03"  # NODATA_ERROR: 빈 결과로 본다
_RETRY_CODES = {"01", "02", "04", "05"}  # 서버 쪽 일시 오류만 다시 시도. 30(키)·22(한도) 등은 바로 실패
TABLE_COLUMNS = ["kind", "code", "name", "base_date", "open", "high", "low", "close", "volume", "base_price",
                 "available_at"]


GATEWAY_FIELDS = ("returnReasonCode", "errMsg", "returnAuthMsg")


class DataGoKrError(Exception):
    """code: 결과 코드(또는 HTTP400 등). gateway: 게이트웨이 오류 XML 의 코드·영문 이름(없으면 빈 dict)."""

    def __init__(self, message, code=None, gateway=None):
        super().__init__(message)
        self.code = code
        self.gateway = gateway or {}


class MissingKeyError(DataGoKrError):
    pass


class DailyLimitError(DataGoKrError):
    pass


def _urlopen(url, timeout):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.read().decode("utf-8")


# 필드마다 남길 낱말의 형식과 최대 낱말 수. 앞에서부터 형식에 맞는 낱말만, 맞지 않는 낱말(주소, 키, 값 등)이
# 나오기 전까지 남긴다.
_GATEWAY_WORD = {"returnReasonCode": (r"\d{1,3}", 1), "returnAuthMsg": (r"[A-Z_]+", 1), "errMsg": (r"[A-Z]+", 5)}


def _plain_name(field, text):
    pattern, most = _GATEWAY_WORD[field]
    words = []
    for word in (text or "").split()[:most]:
        if not re.fullmatch(pattern, word):
            break
        words.append(word)
    return " ".join(words)


def gateway_error(text):
    """오류 응답 글에서 returnReasonCode·errMsg·returnAuthMsg 를 뽑는다. XML 이 아니면 ..._ERROR 이름만 찾는다."""
    try:
        root = ET.fromstring(text.strip())
        found = {name: _plain_name(name, root.findtext(f".//{name}")) for name in GATEWAY_FIELDS}
    except ET.ParseError:
        name = re.search(r"\b[A-Z][A-Z_]*_ERROR\b", text)
        found = {"returnAuthMsg": name.group(0)[:60]} if name else {}
    return {k: v for k, v in found.items() if v}


def describe_gateway(gateway):
    return ", ".join(f"{k} {gateway[k]}" for k in GATEWAY_FIELDS if k in gateway)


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
        raise DataGoKrError(f"API 오류 {code}: {message}", code=code, gateway=gateway_error(text))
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

    def _safe_gateway(self, gateway):
        """한 번 더 거른다: 키(영문·숫자 부분)와 8자 이상 겹치는 낱말만 뺀다. 가리기(_redact) 뒤의 예비 장치."""
        rest = re.sub(r"[^A-Za-z0-9_]", "", self.__key)
        safe = {k: " ".join(w for w in v.split() if not any(w[i:i + 8] in rest for i in range(len(w) - 7)))
                for k, v in gateway.items()}
        return {k: v for k, v in safe.items() if v}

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
                try:  # 400·403 도 본문에 게이트웨이 오류 XML 이 올 수 있다
                    gateway = self._safe_gateway(gateway_error(self._redact(e.read(4096).decode("utf-8", "replace"))))
                except (OSError, http.client.HTTPException, AttributeError, ValueError):
                    gateway = {}
                e.close()
                detail = f" ({describe_gateway(gateway)})" if gateway else ""
                last = DataGoKrError(self._redact(f"HTTP 오류 {e.code}{detail}"), code=f"HTTP{e.code}", gateway=gateway)
                if e.code < 500:
                    break
            except DataGoKrError as e:
                last = DataGoKrError(self._redact(str(e)), code=e.code, gateway=self._safe_gateway(e.gateway))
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
    """API 항목을 표준 표로 바꾼다. 값은 수정하지 않은 원주가 그대로다.

    base_price = clpr - vs (그날의 기준가). vs 가 없거나 빈 값이거나 숫자가 아니면(예: '-') 그 행의 base_price 만
    NaN(저장할 때 NULL)이고 나머지 변환은 그대로 한다.
    """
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
                "base_price": _base_price(item),
                "available_at": datagokr_available_at(base_date),
            })
        except (KeyError, ValueError, TypeError) as e:
            raise DataGoKrError(f"항목을 표로 바꾸지 못했습니다: {type(e).__name__}: {e}") from None
    table = pd.DataFrame(rows, columns=TABLE_COLUMNS)
    return table.sort_values(["base_date", "code"], ignore_index=True)


def _base_price(item):
    vs = item.get("vs")
    try:
        return float(pd.to_numeric(item["clpr"]) - pd.to_numeric(vs))
    except (ValueError, TypeError):  # None, 빈 값(NaN 이 됨), '-' 등
        return float("nan")
