"""내 PC 에서만 여는 증권 앱 모양 대시보드. 표준 라이브러리 http.server 만 쓰고 127.0.0.1 에만 묶는다.

    python scripts/local_dashboard.py --records <kstock-records 클론> [--port 8765] [--pull] [--cache .cache]

- 화면: 위쪽 시세 띠(품목 5개의 최근 종가, 전일 대비, 다음 거래일 예측), 품목 화면(일봉 캔들·거래량 차트,
  기간 버튼·휠 확대·끌어 이동, 십자선 툴팁, 예상 시가와 80% 구간 겹쳐 그리기, 다음 거래일 칸, 요약 카드,
  최근 예측과 실제 표), 비교표·브리핑(/reports, /file/<경로>).
- 예측은 두 출처를 나눠 보여 준다: 실제 기록(predictions/)과 과거 재현(실제 기록이 시작되기 전 날짜에 기준 A2 를
  walk-forward 로 다시 계산한 값, local_dashboard_data.backtest). 과거 재현은 시작할 때 한 번 계산해 기록 저장소 밖
  캐시 폴더(--cache, 기본: 실행 폴더의 .cache)에 둔다.
- 요청마다 기록 파일(predictions/, scores/, reports/, data/kstock.sqlite)을 다시 읽는다. 새로고침하면 최신.
  (과거 재현은 시작할 때 값. DB 가 바뀌면 다시 시작하면 새로 계산한다.)
- 기록 저장소에는 아무것도 쓰지 않는다. DB 는 읽기 전용으로 연다. --pull 이면 시작할 때와 '새로 받기' 버튼에서
  git pull --ff-only 만 돌린다.
- 외부 CDN·폰트·라이브러리 없음. 차트는 dashboard_assets/app.js(직접 작성, canvas). 스크립트는 응답마다 새 nonce 를
  붙인 인라인 스크립트 하나뿐이고, 데이터는 그 안에 JSON 으로 넣는다(<, >, &, U+2028·2029 는 \\u 이스케이프).
"""

import argparse
import contextlib
import datetime
import html
import http.server
import json
import os
import secrets
import subprocess
import sys
import threading
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import local_dashboard_data as data  # noqa: E402
from kstock.availability import KST  # noqa: E402
from kstock.briefing import DISCLAIMER  # noqa: E402

ASSETS = Path(__file__).resolve().parent / "dashboard_assets"
NAMES = data.NAMES
e = html.escape


def report_files(records):
    return sorted((records / "reports").glob("eval-*.md"), reverse=True), \
        sorted((records / "reports" / "briefings").glob("briefing-*.md"), reverse=True)


def script_json(value):
    """인라인 <script> 안에 넣어도 깨지지 않는 JSON. </script>, <!--, & 와 줄 구분 문자를 \\u 로 바꾼다."""
    text = json.dumps(value, ensure_ascii=False, allow_nan=False)
    for ch in ("<", ">", "&", "\u2028", "\u2029"):
        text = text.replace(ch, f"\\u{ord(ch):04x}")
    return text


def reports_html(records):
    evals, briefs = report_files(records)

    def links(found):
        items = "".join(f"<li><a href='/file/{urllib.parse.quote(p.relative_to(records).as_posix())}'>{e(p.name)}</a></li>"
                        for p in found)
        return f"<ul class='files'>{items or '<li>없음</li>'}</ul>"
    return (f"<div class='panel full'><h2>비교표 (reports/eval-*.md)</h2>{links(evals)}</div>"
            f"<div class='panel full'><h2>브리핑 (reports/briefings)</h2>{links(briefs)}</div>")


def page(body, payload, nonce, pull, message, active, wide):
    button = "<form method='post' action='/pull'><button>새로 받기</button></form>" if pull else ""
    nav = "".join(f"<a href='{href}'{' class=on' if active == key else ''}>{label}</a>"
                  for key, href, label in (("chart", "/", "시세"), ("reports", "/reports", "비교표·브리핑")))
    css = (ASSETS / "app.css").read_text(encoding="utf-8")
    js = (ASSETS / "app.js").read_text(encoding="utf-8")
    return ("<!doctype html><html lang='ko'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'><title>kstock</title>"
            f"<style>{css}</style></head><body><header class='top'><a class='brand' href='/'>kstock</a>"
            f"<nav>{nav}</nav><span class='msg'>{e(message)}</span>{button}</header>"
            f"<div id='ticker' class='ticker'></div><main id='main'{' class=wide' if wide else ''}>{body}</main>"
            f"<footer>{e(DISCLAIMER)} 과거 재현은 실제로 그날 낸 예측이 아니라 지금의 규칙으로 다시 계산한 값입니다.</footer>"
            f"<script nonce='{nonce}'>const DATA = {script_json(payload)};\n{js}</script></body></html>")


def render(records, path, now, nonce, backtest=None, pull=False, message=""):
    """(상태 코드, 본문 HTML). 파일은 비교표·브리핑 목록에 있는 것만 연다."""
    path = urllib.parse.unquote(path)
    files = {p.relative_to(records).as_posix() for found in report_files(records) for p in found}
    conn = data.connect(records)
    try:
        payload = {"ticker": data.ticker(records, conn, now, backtest or {}), "target": None}
        if path == "/" or (path.startswith("/target/") and path[8:] in NAMES):
            code = path[8:] if path != "/" else data.TARGETS[0][1]
            payload["target"] = data.target_data(records, conn, code, now, backtest or {})
            body, active, wide = "", "chart", False
        elif path == "/reports":
            body, active, wide = reports_html(records), "reports", True
        elif path.startswith("/file/") and path[6:] in files:
            text = (records / path[6:]).read_text(encoding="utf-8")
            body, active, wide = f"<div class='panel'><h2>{e(path[6:])}</h2><pre>{e(text)}</pre></div>", "reports", True
        else:
            return 404, "<p>없는 페이지입니다.</p>"
    finally:
        if conn is not None:
            conn.close()
    return 200, page(body, payload, nonce, pull, message, active, wide)


PULL_TIMEOUT = 60  # 초. 네트워크나 인증 대기로 멈추지 않게 한다
# 스크립트는 응답마다 새 nonce 를 붙인 인라인 하나만. 외부 리소스 없음
CSP = "default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; img-src data:"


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


def make_server(records, port, now=None, pull=False, backtest=None):
    class Handler(http.server.BaseHTTPRequestHandler):
        message = ""
        lock = threading.Lock()  # 스레드 서버라 여러 요청이 message 를 함께 쓴다

        def _send(self, status, body, headers=(), nonce=None):
            body = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy", CSP.format(nonce=nonce or secrets.token_urlsafe(16)))
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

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
            nonce = secrets.token_urlsafe(16)  # 응답마다 새 값
            status, body = render(records, urllib.parse.urlsplit(self.path).path, now or datetime.datetime.now(KST),
                                  nonce, backtest, pull, msg)
            self._send(status, body, nonce=nonce)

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
    parser.add_argument("--cache", type=Path, default=Path(".cache"), help="과거 재현 캐시 폴더(기록 저장소 밖)")
    args = parser.parse_args(argv)
    if args.pull:
        print(git_pull(args.records))
    try:
        print("과거 재현을 준비합니다(처음에는 시간이 걸립니다)...")
        backtest = data.load_backtest(args.records, args.cache, datetime.datetime.now(KST))
    except ValueError as err:
        parser.error(str(err))
    server = make_server(args.records, args.port, pull=args.pull, backtest=backtest)
    print(f"http://127.0.0.1:{server.server_port}/ 에서 엽니다. 끝내려면 Ctrl+C.")
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
