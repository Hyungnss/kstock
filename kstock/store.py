"""받은 원자료를 SQLite 에 저장한다. 표준 라이브러리(sqlite3)만 쓴다.

- raw_prices: (source, code, date) 하나에 처음 받은 값 한 줄. 다시 받아도 덮어쓰지 않는다(원자료 보존).
- revisions: 같은 키를 다시 받았는데 값이 마지막으로 알던 값과 다를 때만 새 값을 남긴다.
  비교는 값(open, high, low, close, volume)만 한다. 값은 같고 available_at 만 다르면(휴장일 목록을 고친 뒤 등)
  unchanged 로 넘기고 남기지 않는다.
- revision 값을 쓸 때 공개 시각은 max(available_at, fetched_at) 이다. 고쳐진 값은 받기(fetched_at) 전에는 알 수 없었다.
  revisions 의 available_at 은 규칙상 공개 시각일 뿐이라, 그대로 쓰면 미래 정보가 섞인다.
- 날짜·시각은 ISO 글자로 둔다. fetched_at 은 UTC, available_at 은 KST.
- source_updated_at(UTC, 없으면 NULL): 출처가 적어 준 "마지막으로 고친 시각"(예: 재무부 항목 <updated>).
  공개 시각에는 쓰지 않고 늦게 올라온 날을 찾는 감시용으로만 남긴다. 값 비교에는 들어가지 않는다.
  나중에 더한 열이라, 예전 DB 는 connect 할 때 열을 더한다.
- base_price(없으면 NULL): 그날의 기준가 = 종가 - vs(전일 대비). 원시 전날 종가와 다르면 기준가가 조정된 날
  (액면분할·권리락·배당락 등)이다. 응답의 vs 에서 계산한 값이라 값 비교에는 넣지 않는다. 나중에 더한 열이다.
  그래서 처음 저장할 때 NULL 이면, 나중에 vs 가 있는 응답을 다시 받아도 채워지지 않는다(unchanged 로 넘어감).
- 종목과 지수는 같은 표에 넣고 source 로 나눈다(datagokr_stock, datagokr_index).
"""

import datetime
import sqlite3
from pathlib import Path

from kstock.availability import KST

VALUE_COLUMNS = ("open", "high", "low", "close", "volume")
LATER_COLUMNS = ("source_updated_at", "base_price")  # 나중에 더한 nullable 열. 예전 DB 에는 connect 가 더한다
_COLUMNS = ("source", "code", "date", *VALUE_COLUMNS, "fetched_at", "available_at", *LATER_COLUMNS)
_INSERT = f"INSERT INTO {{table}} ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' * len(_COLUMNS))})"

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_prices (
    source TEXT NOT NULL, code TEXT NOT NULL, date TEXT NOT NULL,
    open REAL, high REAL, low REAL, close REAL, volume REAL,
    fetched_at TEXT NOT NULL, available_at TEXT NOT NULL, source_updated_at TEXT, base_price REAL,
    PRIMARY KEY (source, code, date)
);
CREATE TABLE IF NOT EXISTS revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL, code TEXT NOT NULL, date TEXT NOT NULL,
    open REAL, high REAL, low REAL, close REAL, volume REAL,
    fetched_at TEXT NOT NULL, available_at TEXT NOT NULL, source_updated_at TEXT, base_price REAL
);
CREATE INDEX IF NOT EXISTS revisions_key ON revisions (source, code, date);
"""


def connect(path):
    """DB 를 열고 표가 없으면 만든다. path 의 폴더가 없으면 만든다."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    for table in ("raw_prices", "revisions"):  # 나중에 더한 열이 없던 예전 DB
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for column, kind in zip(LATER_COLUMNS, ("TEXT", "REAL")):
            if column not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    conn.commit()
    return conn


def _iso_utc(t, name="fetched_at"):
    if t.tzinfo is None:
        raise ValueError(f"{name} 에는 시간대가 있어야 합니다.")
    return t.astimezone(datetime.timezone.utc).isoformat()


def _plain(value):
    """numpy 숫자를 파이썬 숫자로 바꾼다(sqlite3 가 받도록). NaN 은 None."""
    value = value.item() if hasattr(value, "item") else value
    return None if isinstance(value, float) and value != value else value


def save_prices(conn, source, rows, fetched_at):
    """rows(code, base_date, open..volume, available_at 을 가진 dict 목록)를 저장한다.

    돌려주는 값: {"inserted": 새 키 수, "unchanged": 같은 값 수, "revised": revisions 에 남긴 수}
    """
    fetched = _iso_utc(fetched_at)
    counts = {"inserted": 0, "unchanged": 0, "revised": 0}
    with conn:
        for row in rows:
            available_at = row["available_at"]
            if available_at.tzinfo is None:
                raise ValueError("available_at 에는 시간대가 있어야 합니다.")
            record = (source, str(row["code"]), row["base_date"].isoformat(),
                      *(_plain(row[c]) for c in VALUE_COLUMNS), fetched, available_at.astimezone(KST).isoformat(),
                      _iso_utc(updated, "source_updated_at") if (updated := row.get("source_updated_at")) else None,
                      _plain(row.get("base_price")))
            known = _latest_values(conn, record[:3])
            if known is None:
                conn.execute(_INSERT.format(table="raw_prices"), record)
                counts["inserted"] += 1
            elif known == record[3:8]:
                counts["unchanged"] += 1
            else:
                conn.execute(_INSERT.format(table="revisions"), record)
                counts["revised"] += 1
    return counts


def _latest_values(conn, key):
    """키의 마지막으로 알던 값(최근 revision, 없으면 raw_prices). 키가 없으면 None."""
    cols = ", ".join(VALUE_COLUMNS)
    found = conn.execute(f"SELECT {cols} FROM revisions WHERE source=? AND code=? AND date=? ORDER BY id DESC LIMIT 1",
                         key).fetchone()
    return found or conn.execute(f"SELECT {cols} FROM raw_prices WHERE source=? AND code=? AND date=?", key).fetchone()
