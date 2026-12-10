"""내 PC 에서만 여는 대시보드 웹 페이지. 표준 라이브러리 http.server 만 쓰고 127.0.0.1 에만 묶는다.

    python scripts/local_dashboard.py --records <kstock-records 클론> [--port 8765] [--pull]

- 요청마다 기록 파일(predictions/, scores/, reports/, data/kstock.sqlite)을 다시 읽는다. 새로고침하면 최신.
- 기록 저장소에는 아무것도 쓰지 않는다. DB 는 읽기 전용으로 연다. --pull 이면 시작할 때와 '새로 받기' 버튼에서
  git pull --ff-only 만 돌린다.
- 외부 CDN·폰트·스크립트 없음. 그래프는 인라인 SVG.
- 페이지: / (오늘 예측 카드, 누적 성적, 품목·파일 목록), /target/<코드> (예측·채점 이력과 그래프), /file/<경로> (비교표·브리핑).
"""

import argparse
import contextlib
import datetime
import html
import http.server
import json
import os
import sqlite3
import subprocess
import sys
import threading
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import dashboard  # noqa: E402
import score_predictions  # noqa: E402
from kstock import labels  # noqa: E402
from kstock.availability import KST, is_business_day, previous_business_day  # noqa: E402
from kstock.briefing import DISCLAIMER, PROB_LABEL  # noqa: E402

NAMES = {"코스피": "KOSPI", "코스닥": "KOSDAQ", "005930": "삼성전자", "000660": "SK하이닉스", "042700": "한미반도체"}
COLORS = ("#2a6fdb", "#d9822b", "#3a9d5d")
STYLE = ("body{font-family:sans-serif;margin:24px;max-width:1200px}table{border-collapse:collapse;margin:8px 0}"
         "td,th{border:1px solid #ccc;padding:4px 8px;text-align:right}th{background:#f3f3f3}"
         ".cards{display:flex;flex-wrap:wrap;gap:12px}.card{border:1px solid #ccc;border-radius:6px;padding:8px 12px}"
         "pre{white-space:pre-wrap;background:#f7f7f7;padding:12px}")
e = html.escape


def label(code):
    name = NAMES.get(code)
    return f"{code} {name}" if name else code


def _pct(p, digits=1):
    return "-" if p is None else f"{p * 100:.{digits}f}%"


def _gap(g):
    return "-" if g is None else dashboard._gap(g)


def _db(records):
    path = records / "data" / "kstock.sqlite"
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True) if path.exists() else None


def _prev_close(conn, code, x, entry):
    """기록의 전날 종가, 없으면 DB 의 전 거래일 종가(공개된 뒤에만 있음). 모르면 None."""
    if entry.get("prev_close") is not None or conn is None:
        return entry.get("prev_close")
    row = labels._row(conn, score_predictions.SOURCES.get(code, ""), code, previous_business_day(x))
    return row[1] if row and row[1] else None


def table(head, rows):
    out = "<table><tr>" + "".join(f"<th>{e(h)}</th>" for h in head) + "</tr>"
    return out + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</table>"


def today_cards(records, conn, x):
    head = f"<h2>오늘 예측 {e(dashboard._day(x))}</h2>"
    if not is_business_day(x):
        return head + "<p>KRX 휴장일이라 예측하지 않습니다.</p>"
    record = dashboard._load(records / "predictions" / f"{x.year:04d}" / f"{x.isoformat()}.json")
    if record is None:
        return head + "<p>예측 기록 없음 (미실행 또는 아직 실행 전)</p>"
    if record.get("status") != "예측":
        return head + f"<p>{e(record.get('status', ''))}: {e(record.get('reason', ''))}</p>"
    cards = []
    for code, entry in record.get("targets", {}).items():
        prev = _prev_close(conn, code, x, entry)
        rows = []
        for n in record.get("predictors", []):
            f = (entry.get("price") or {}).get(n)
            won = lambda g: dashboard._price(x, code, prev, g) or "-"  # noqa: E731
            if f is None:
                rows.append([e(n), _pct(entry.get("prob_up", {}).get(n)), "-", "-", "-"])
                continue
            interval = f"{_gap(f['low'])} ~ {_gap(f['high'])}" + (f" ({won(f['low'])} ~ {won(f['high'])})" if prev else "")
            rows.append([e(n), _pct(entry.get("prob_up", {}).get(n)), _gap(f["gap"]), e(won(f["gap"])), e(interval)])
        cards.append(f"<div class='card'><h3><a href='/target/{urllib.parse.quote(code)}'>{e(label(code))}</a></h3>"
                     + table(["예측기", PROB_LABEL, "예상 갭", "예상 시가", "80% 구간"], rows) + "</div>")
    return head + f"<p>T {e(record.get('t', '-'))}. 예상 시가는 전날 종가가 공개된 뒤에만 나옵니다.</p>" \
        f"<div class='cards'>{''.join(cards)}</div>"


def history(records, conn, code, now):
    """품목의 모든 예측·채점 이력. [{x, status, probs, direction, gap, price}] 날짜순."""
    days = {}
    for kind in ("predictions", "scores"):
        for path in sorted((records / kind).glob("*/*.json")):
            days.setdefault(path.stem, {})[kind] = json.loads(path.read_text(encoding="utf-8"))
    out = []
    for x, d in sorted(days.items()):
        pred, score = d.get("predictions") or {}, d.get("scores") or {}
        entry = pred.get("targets", {}).get(code, {})
        target = score.get("targets", {}).get(code, {})
        if pred.get("status") == "예측" and not entry:
            continue
        status = score.get("status") or pred.get("status")
        gap = None
        if conn is not None and status in ("예측", "채점"):
            lb = labels.make_label(conn, score_predictions.SOURCES.get(code, ""), code, datetime.date.fromisoformat(x), now)
            gap = lb.gap_rate if lb else None
        probs = entry.get("prob_up") or {n: q.get("prob_up") for n, q in target.get("predictions", {}).items()}
        out.append({"x": x, "status": status, "probs": probs, "gap": gap,
                    "direction": target.get("direction") or target.get("label_status") or ("대기" if status == "예측" else status),
                    "price": target.get("price") or {}})
    return out


def chart(rows, names):
    """확률 선(예측기별)과 실제 방향 점(오름 1, 내림 0). 인라인 SVG."""
    w, h, pad = 900, 220, 30
    if not rows:
        return ""
    step = (w - 2 * pad) / max(len(rows) - 1, 1)
    xy = lambda i, v: (pad + i * step, h - pad - v * (h - 2 * pad))  # noqa: E731
    parts = [f"<line x1='{pad}' x2='{w - pad}' y1='{xy(0, .5)[1]}' y2='{xy(0, .5)[1]}' stroke='#bbb' stroke-dasharray='4'/>"]
    for k, n in enumerate(names):
        pts = " ".join("%.1f,%.1f" % xy(i, r["probs"][n]) for i, r in enumerate(rows) if r["probs"].get(n) is not None)
        parts.append(f"<polyline fill='none' stroke='{COLORS[k % 3]}' stroke-width='2' points='{pts}'/>")
    for i, r in enumerate(rows):
        if r["direction"] in (labels.UP, labels.DOWN):
            cx, cy = xy(i, 1 if r["direction"] == labels.UP else 0)
            parts.append(f"<circle cx='{cx:.1f}' cy='{cy:.1f}' r='3' fill='#333'><title>{e(r['x'])} {e(r['direction'])}</title></circle>")
    legend = " · ".join(f"<span style='color:{COLORS[k % 3]}'>━ {e(n)}</span>" for k, n in enumerate(names))
    return (f"<p>{legend} · ● 실제(위 오름, 아래 내림) · 점선 50%</p>"
            f"<svg width='{w}' height='{h}' role='img' aria-label='확률과 실제'>{''.join(parts)}</svg>")


def target_page(records, conn, code, now):
    rows = history(records, conn, code, now)
    names = sorted({n for r in rows for n in r["probs"]})
    body = []
    for r in reversed(rows):
        err = " / ".join(f"{n} {s['abs_err_pct']:.2f}%" for n, s in r["price"].items()) or "-"
        inside = " / ".join(f"{n} {'안' if s['in_interval'] else '밖'}" for n, s in r["price"].items()) or "-"
        body.append([e(dashboard._day(datetime.date.fromisoformat(r["x"])))]
                    + [_pct(r["probs"].get(n)) for n in names] + [e(r["direction"] or "-"), _gap(r["gap"]), e(err), e(inside)])
    return (f"<h1>{e(label(code))}</h1><p><a href='/'>← 처음</a></p>{chart(rows, names)}"
            + table(["날짜", *names, "실제 방향", "실제 갭", "예측가 오차", "80% 구간"], body))


def cumulative(records, min_days):
    cum = score_predictions.cumulative(records, min_days)
    price = {}
    for path in sorted((records / "scores").glob("*/*.json")):
        for code, t in json.loads(path.read_text(encoding="utf-8")).get("targets", {}).items():
            for n, s in (t.get("price") or {}).items():
                acc = price.setdefault((code, n), [0, 0.0, 0.0, 0])
                acc[0] += 1
                acc[1] += s["abs_err_pct"]
                acc[2] += s["base_abs_err_pct"]
                acc[3] += s["in_interval"]
    keys = sorted({(c, n) for n, by in cum.items() for c in by if c != "전체"} | set(price))
    rows = []
    for code, n in keys:
        c, p = cum.get(n, {}).get(code), price.get((code, n))
        rows.append([e(label(code)), e(n), str(c["days"]) if c else "-", _pct(c and c["hit_rate"]),
                     f"{c['brier']:.3f}" if c else "-", f"{p[1] / p[0]:.2f}% ({p[2] / p[0]:.2f}%)" if p else "-",
                     _pct(p and p[3] / p[0]), e(c["verdict"] if c else score_predictions.HELD)])
    if not rows:
        return "<h2>누적 성적</h2><p>채점된 날이 아직 없습니다.</p>"
    return "<h2>누적 성적</h2>" + table(["품목", "예측기", "채점 거래일", "적중률", "Brier", "예측가 MAE (갭 0)",
                                       "80% 구간 적중", f"판단({min_days}일 기준)"], rows)


def report_files(records):
    return sorted((records / "reports").glob("eval-*.md"), reverse=True), \
        sorted((records / "reports" / "briefings").glob("briefing-*.md"), reverse=True)


def index_page(records, conn, now, min_days, pull, message=""):
    evals, briefs = report_files(records)
    links = lambda found: "".join(  # noqa: E731
        f"<li><a href='/file/{urllib.parse.quote(p.relative_to(records).as_posix())}'>{e(p.name)}</a></li>" for p in found)
    button = "<form method='post' action='/pull'><button>새로 받기 (git pull)</button></form>" if pull else ""
    return (f"<h1>kstock 대시보드</h1>{button}<p>{e(message)}</p>{today_cards(records, conn, now.date())}"
            + cumulative(records, min_days)
            + "<h2>품목별 이력</h2><ul>" + "".join(
                f"<li><a href='/target/{urllib.parse.quote(c)}'>{e(label(c))}</a></li>" for c in NAMES) + "</ul>"
            + f"<h2>비교표</h2><ul>{links(evals) or '<li>없음</li>'}</ul><h2>브리핑</h2><ul>{links(briefs) or '<li>없음</li>'}</ul>")


PULL_TIMEOUT = 60  # 초. 네트워크나 인증 대기로 멈추지 않게 한다
CSP = "default-src 'none'; style-src 'unsafe-inline'"  # 인라인 SVG·style 만 허용, 스크립트·외부 리소스 없음


def _kill_tree(proc):
    """시간이 지난 프로세스와 그 자식(git fetch, git-remote-http 등)까지 끝낸다."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        if os.name == "nt":  # 부모가 살아 있을 때 불러야 /T 가 자식 트리를 찾는다
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        else:
            os.killpg(proc.pid, 9)
    with contextlib.suppress(OSError):
        proc.kill()
    proc.wait()


def git_pull(records, cmd=None, timeout=PULL_TIMEOUT):
    """git pull --ff-only (cmd 를 주면 그 명령). 입력을 기다리지 않고(stdin 막음, 인증 프롬프트 끔) timeout 초가
    지나면 자식 트리까지 끝내고 실패로 본다. 출력은 쓰지 않으므로 파이프를 만들지 않는다(자식이 파이프를 쥐고
    살아 있으면 끝나기를 계속 기다리게 됨)."""
    cmd = cmd or ["git", "-C", str(records), "pull", "--ff-only"]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, start_new_session=os.name != "nt")
    except FileNotFoundError:
        return "새로 받기 실패 (git 을 찾을 수 없음)"
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        return f"새로 받기 실패 ({timeout}초 안에 끝나지 않음)"
    return "새로 받기 완료" if code == 0 else f"새로 받기 실패 (종료 코드 {code})"


def render(records, path, now, min_days=score_predictions.MIN_DAYS, pull=False, message=""):
    """(상태 코드, 본문 HTML). 파일은 비교표·브리핑 목록에 있는 것만 연다."""
    path = urllib.parse.unquote(path)
    files = {p.relative_to(records).as_posix() for found in report_files(records) for p in found}
    conn = _db(records)
    try:
        if path == "/":
            body = index_page(records, conn, now, min_days, pull, message)
        elif path.startswith("/target/") and path[8:] in NAMES:
            body = target_page(records, conn, path[8:], now)
        elif path.startswith("/file/") and path[6:] in files:
            text = (records / path[6:]).read_text(encoding="utf-8")
            body = f"<p><a href='/'>← 처음</a></p><h1>{e(path[6:])}</h1><pre>{e(text)}</pre>"
        else:
            return 404, "<p>없는 페이지입니다.</p>"
    finally:
        if conn is not None:
            conn.close()
    return 200, f"<!doctype html><meta charset='utf-8'><title>kstock</title><style>{STYLE}</style>{body}<p>{e(DISCLAIMER)}</p>"


def make_server(records, port, now=None, min_days=score_predictions.MIN_DAYS, pull=False):
    class Handler(http.server.BaseHTTPRequestHandler):
        message = ""
        lock = threading.Lock()  # 스레드 서버라 여러 요청이 message 를 함께 쓴다

        def _send(self, status, body, headers=()):
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Security-Policy", CSP)
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _local(self):  # 다른 사이트가 이름을 바꿔 붙는 것(DNS rebinding)을 막는다
            return self.headers.get("Host", "").rsplit(":", 1)[0] in ("127.0.0.1", "localhost")

        def _same_origin(self):  # 다른 사이트의 폼이 POST 를 보내는 것(CSRF)을 막는다
            site, origin = self.headers.get("Sec-Fetch-Site"), self.headers.get("Origin")
            if site is None and origin is None:
                return False
            return site in (None, "same-origin") and origin in (None, f"http://{self.headers.get('Host')}")

        def do_GET(self):
            if not self._local():
                return self._send(403, "")
            with Handler.lock:
                msg, Handler.message = Handler.message, ""
            self._send(*render(records, urllib.parse.urlsplit(self.path).path, now or datetime.datetime.now(KST),
                               min_days, pull, msg))

        def do_POST(self):
            if not self._local() or not self._same_origin() or not pull or self.path != "/pull":
                return self._send(403, "")
            result = git_pull(records)
            with Handler.lock:
                Handler.message = result
            self._send(303, "", [("Location", "/")])

        def log_message(self, *args):
            pass

    # 요청마다 스레드. 브라우저가 미리 열어 둔 빈 연결이 있어도 다른 요청이 막히지 않는다
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description="내 PC 에서만 여는 kstock 대시보드")
    parser.add_argument("--records", type=Path, required=True, help="kstock-records 클론 경로")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--pull", action="store_true", help="시작할 때와 '새로 받기' 버튼에서 git pull --ff-only")
    args = parser.parse_args(argv)
    if args.pull:
        print(git_pull(args.records))
    server = make_server(args.records, args.port, pull=args.pull)
    print(f"http://127.0.0.1:{server.server_port}/ 에서 엽니다. 끝내려면 Ctrl+C.")
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
