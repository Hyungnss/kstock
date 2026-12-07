"""미 재무부 Daily Treasury Par Yield Curve Rates XML 수집. 표준 라이브러리(urllib, xml)만 쓴다.

- 이용 조건: 금지 문구 없음, 출처(U.S. Department of the Treasury) 표시, 하루 한 번 (docs/data-sources.md 2장).
- 날짜 D 값은 D 미 동부 18:00 에 공개된다고 본다(재무부 안내 "usually available ... by 6:00 PM Eastern Time
  each trading day, but may be delayed"). 늦어질 수 있어 T 에는 D-1 값만 쓴다(docs/availability.md):
  available_at = max(D 18:00 ET, D 다음 한국 날짜의 T 직후, 항목의 <updated>). 늘 늦은 쪽을 쓴다.
- 받는 쪽에서 오래된(캐시된) 사본을 받을 수 있다. freshness() 로 표시하고, 휴장으로 넘기지 않는다.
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
AFTER_T = datetime.time(7, 41)  # T(07:40 KST, 계획서 4-1) 직후. usable_at 은 available_at <= T 만 통과시킨다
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


def available_at(day, source_updated_at=None):
    """미국 날짜 D 값을 쓸 수 있는 시각(KST). 아래 중 가장 늦은 시각이다.

    - D 미 동부 18:00 (서머타임은 zoneinfo 가 처리): 여름 D+1 07:00, 겨울 D+1 08:00 KST
    - D 다음 한국 날짜의 T 직후(07:41): 여름에도 X-1 값은 X 의 T 에 쓰지 못하게 한다
    - source_updated_at: 항목의 <updated>(마지막으로 고친 시각). 첫 공개보다 같거나 늦으니 안전한 쪽이다
    """
    release = datetime.datetime.combine(day, RELEASE_TIME, tzinfo=ET_ZONE).astimezone(KST)
    after_t = datetime.datetime.combine(day + datetime.timedelta(days=1), AFTER_T, tzinfo=KST)
    times = [release, after_t] + ([source_updated_at.astimezone(KST)] if source_updated_at else [])
    return max(times)


def freshness(rows, now):
    """받은 자료가 오래된 사본인지. 마지막 날짜가 now 에 이미 공개됐어야 할 마지막 평일보다 이르면 stale.

    채권시장 달력이 아직 없어 평일 기준이다. 채권시장 휴장일 다음에도 stale 로 나올 수 있지만, 휴장으로 넘기지 않고
    "오래된 사본"으로 남긴다(틀려도 수집을 다시 보게 되는 쪽).
    """
    expected = now.astimezone(ET_ZONE).date()
    while expected.weekday() >= 5 or datetime.datetime.combine(expected, RELEASE_TIME, tzinfo=ET_ZONE) > now:
        expected -= datetime.timedelta(days=1)
    last = max((r["base_date"] for r in rows), default=None)
    return {"last_date": last, "expected_date": expected, "stale": last is None or last < expected}


def parse_xml(text):
    """XML 을 행 목록으로 바꾼다. 행 하나 = 날짜 하나의 만기 하나 (store.save_prices 형식, 금리는 close)."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise TreasuryError("재무부 XML 을 해석하지 못했습니다.") from None
    rows = []
    for entry in root.iterfind("a:entry", _NS):
        props = entry.find("a:content/m:properties", _NS)
        if props is None:
            continue
        raw_date = props.findtext("d:NEW_DATE", namespaces=_NS)
        updated = _updated_at(entry)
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
            rows.append({"code": code, "base_date": day, "open": None, "high": None, "low": None, "close": rate,
                         "volume": None, "source_updated_at": updated, "available_at": available_at(day, updated)})
    return sorted(rows, key=lambda r: (r["base_date"], list(MATURITIES.values()).index(r["code"])))


def _updated_at(entry):
    """<entry><updated>(UTC, 마지막으로 고친 시각). 없으면 None."""
    text = (entry.findtext("a:updated", namespaces=_NS) or "").strip()
    if not text:
        return None
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise TreasuryError(f"<updated> 를 읽지 못했습니다: {text!r}") from None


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
