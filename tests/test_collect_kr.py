"""scripts/collect_kr.py 시험. 가짜 transport 와 임시 DB 만 쓴다."""

import datetime
import importlib.util
import json
import sqlite3
import urllib.parse
from pathlib import Path

from kstock.sources import datagokr

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("collect_kr", ROOT / "scripts" / "collect_kr.py")
collect_kr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect_kr)

FIXTURES = ROOT / "tests" / "fixtures" / "datagokr"
EMPTY = json.dumps({"response": {"header": {"resultCode": "03", "resultMsg": "NODATA_ERROR"}, "body": {}}})


def transport(fail=()):
    """요청한 대상에 맞는 가짜 응답. 코스피·005930 만 값이 있고 나머지는 빈 결과."""
    def send(url, timeout):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        target = q.get("idxNm") or q.get("likeSrtnCd")
        if target in fail:
            return json.dumps({"response": {"header": {"resultCode": "30", "resultMsg": "KEY"}, "body": {}}})
        name = {"코스피": "index.json", "005930": "stock.json"}.get(target)
        return (FIXTURES / name).read_text(encoding="utf-8") if name else EMPTY
    return send


def client(**kwargs):
    return datagokr.DataGoKrClient(environ={"DATA_GO_KR_KEY": "FAKE+KEY"}, transport=transport(**kwargs))


def raw(db):
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT source, code, date, close FROM raw_prices ORDER BY source, code, date").fetchall()


def test_collect_all_targets_into_db(tmp_path, capsys):
    db = tmp_path / "k.sqlite"
    argv = ["--begin", "2026-12-03", "--end", "2026-12-04", "--db", str(db)]
    assert collect_kr.main(argv, client=client()) == 0
    assert raw(db) == [("datagokr_index", "코스피", "2026-12-04", 1234.56),
                       ("datagokr_stock", "005930", "2026-12-03", 1000), ("datagokr_stock", "005930", "2026-12-04", 1100)]
    assert "API 호출 5회" in capsys.readouterr().out
    assert collect_kr.main(argv, client=client()) == 0  # 다시 받아도 그대로
    assert len(raw(db)) == 3


def test_one_target_fails_others_continue(tmp_path, capsys):
    db = tmp_path / "k.sqlite"
    argv = ["--begin", "2026-12-04", "--end", "2026-12-04", "--db", str(db), "--targets", "005930", "코스피"]
    assert collect_kr.main(argv, client=client(fail=("005930",))) == 1
    assert raw(db) == [("datagokr_index", "코스피", "2026-12-04", 1234.56)]
    out = capsys.readouterr().out
    assert "005930: 실패" in out and "FAKE" not in out


def test_defaults_and_missing_key(tmp_path, monkeypatch, capsys):
    args = collect_kr.parse_args(["--begin", "2026-12-04", "--end", "2026-12-04"])
    assert args.db == Path("data") / "kstock.sqlite"
    assert args.targets == ["코스피", "코스닥", "005930", "000660", "042700"]
    monkeypatch.delenv("DATA_GO_KR_KEY", raising=False)
    assert collect_kr.main(["--begin", "2026-12-04", "--end", "2026-12-04", "--db", str(tmp_path / "k.sqlite")]) == 2
    assert "DATA_GO_KR_KEY" in capsys.readouterr().err
