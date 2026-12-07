"""미 재무부 Daily Treasury Par Yield Curve Rates XML 수집. 표준 라이브러리(urllib, xml)만 쓴다.

- 이용 조건: 금지 문구 없음, 출처(U.S. Department of the Treasury) 표시, 하루 한 번 (docs/data-sources.md 2장).
- 날짜 D 값은 D 미 동부 18:00 에 공개된다고 본다(재무부 안내 "usually available ... by 6:00 PM Eastern Time
  each trading day, but may be delayed"). 늦어질 수 있어 T 에는 D-1 값만 쓴다(docs/availability.md).
- 채권시장 휴장일(재향군인의 날 등)은 NYSE 와 달라 값이 없다.
"""

import datetime
import http.client
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from kstock.availability import KST

ET_ZONE = ZoneInfo("America/New_York")
RELEASE_TIME = datetime.time(18, 0)
URL = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
       "?data=daily_treasury_yield_curve&field_tdr_date_value_month={month}")
SOURCE = "treasury_par"
_NS = {"a": "http://www.w3.org/2005/Atom",
       "m": "http://schemas.microsoft.com/ado/2007/08/dataservices/metadata",
       "d": "http://schemas.microsoft.com/ado/2007/08/dataservices"}
# XML 이름 → 저장 코드. BC_30YEARDISPLAY 는 BC_30YEAR 와 같은 값이라 뺀다.
MATURITIES = {
    "BC_1MONTH": "1M", "BC_1_5MONTH": "6W", "BC_2MONTH": "2M", "BC_3MONTH": "3M", "BC_4MONTH": "4M",
    "BC_6MONTH": "6M", "BC_1YEAR": "1Y", "BC_2YEAR": "2Y", "BC_3YEAR": "3Y", "BC_5YEAR": "5Y",
    "BC_7YEAR": "7Y", "BC_10YEAR": "10Y", "BC_20YEAR": "20Y", "BC_30YEAR": "30Y",
}


class TreasuryError(Exception):
    pass


def available_at(day):
    """날짜 D 값 공개 시각 = D 미 동부 18:00 을 KST 로 바꾼 값 (서머타임은 zoneinfo 가 처리)."""
    return datetime.datetime.combine(day, RELEASE_TIME, tzinfo=ET_ZONE).astimezone(KST)


def parse_xml(text):
    """XML 을 행 목록으로 바꾼다. 행 하나 = 날짜 하나의 만기 하나 (store.save_prices 형식, 금리는 close)."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise TreasuryError("재무부 XML 을 해석하지 못했습니다.") from None
    rows = []
    for props in root.iterfind("a:entry/a:content/m:properties", _NS):
        raw_date = props.findtext("d:NEW_DATE", namespaces=_NS)
        try:
            day = datetime.date.fromisoformat(raw_date[:10])
        except (TypeError, ValueError):
            raise TreasuryError(f"날짜를 읽지 못했습니다: {raw_date!r}") from None
        for field, code in MATURITIES.items():
            value = (props.findtext(f"d:{field}", namespaces=_NS) or "").strip()
            if not value:  # 그 만기가 없던 날(예: 6W 신설 전)이나 m:null
                continue
            try:
                rate = float(value)
            except ValueError:
                raise TreasuryError(f"{day} {field} 값을 읽지 못했습니다: {value!r}") from None
            rows.append({"code": code, "base_date": day, "open": None, "high": None, "low": None,
                         "close": rate, "volume": None, "available_at": available_at(day)})
    return sorted(rows, key=lambda r: (r["base_date"], list(MATURITIES.values()).index(r["code"])))


def _urlopen(url, timeout):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.read().decode("utf-8")


def fetch_month(year, month, transport=None, timeout=30):
    """한 달치 행을 받는다. 키는 필요 없다. 다시 시도하지 않는다(하루 한 번 실행)."""
    try:
        text = (transport or _urlopen)(URL.format(month=f"{year:04d}{month:02d}"), timeout)
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        raise TreasuryError(f"재무부 XML 을 받지 못했습니다: {type(e).__name__}: {e}") from None
    return parse_xml(text)
