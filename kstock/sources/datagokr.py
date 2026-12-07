"""공공데이터포털 금융위원회 주식시세정보(getStockPriceInfo)·지수시세정보(getStockMarketIndex).

- 응답 이름(basDt, srtnCd, mkp, clpr 등)은 공공데이터포털 활용명세를 따른다. 첫 실제 호출에서 다시 확인한다.
"""

import datetime

import pandas as pd

from kstock.availability import datagokr_available_at

STOCK_CODES = ("005930", "000660", "042700")
INDEX_NAMES = ("코스피", "코스닥")
TABLE_COLUMNS = ["kind", "code", "name", "base_date", "open", "high", "low", "close", "volume", "available_at"]


class DataGoKrError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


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
