"""슬랙 알림 (Incoming Webhook). 기록 저장소 workflow 가 부른다.

    python scripts/notify_slack.py morning --records records --date 2026-12-11
    python scripts/notify_slack.py scores --records records scores/2026/2026-12-11.json [...]
    python scripts/notify_slack.py weekly --report records/reports/eval-20261211.md

- 주소는 환경변수 SLACK_WEBHOOK_URL 에서만 읽는다. 없으면 '건너뜀'을 출력하고 종료 코드 0.
- 주소는 어디에도 출력하지 않는다(성공·실패·오류 메시지 모두). 실패하면 경고 한 줄만 내고 종료 코드 0
  (알림 실패로 workflow 를 실패시키지 않는다). 메시지 내용(확률·가격)도 화면에 내지 않는다.
- 표준 라이브러리 urllib 로 JSON {"text": ...} 을 POST 한다. 시간 제한 10초.
- 중복 방지는 부르는 쪽(workflow)이 한다: 새 커밋이 생겼을 때만, 새로 생긴 채점 파일만 넘긴다.
- 메시지(Slack mrkdwn, 표 대신 줄 단위). 예측기 이름은 기준 A2 → '최근 60일', 기준 A → '장기 평균'. 끝에 '참고 정보이며 투자 판단은 본인이 합니다.'
  1. morning: 예측일, 판단 규칙 한 줄, 대상별(한글 이름) 기준 A2·A 의 '시가가 전날 종가보다 높을 확률', 예상 갭 %, A2 80% 구간.
     미실행이면 '오늘 예측 미실행: 이유' 한 줄.
  2. scores: 넘겨받은 새 채점 파일마다 대상별 실제 방향, 예측기별 적중, 예상 시가 오차 %, 구간 안/밖.
     그 뒤에 누적 적중률(채점 일수). 넘겨받은 파일이 없으면 보내지 않는다.
  3. weekly: 비교표(eval_report.py 결과)에서 대상별 오른 날 비율, A2·A 적중률, 짝 비교 판정(A2/A 이름으로), 80% 구간 적중.
"""

import argparse
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import score_predictions  # noqa: E402
from kstock.briefing import DISCLAIMER, INDEX_CODES, PROB_LABEL, _day, _missing, _num, _pct  # noqa: E402
from kstock.price import STOCK_MARKET, price_from_gap  # noqa: E402

ENV = "SLACK_WEBHOOK_URL"
TIMEOUT = 10
NAMES = {"코스피": "코스피", "코스닥": "코스닥", "005930": "삼성전자", "000660": "SK하이닉스", "042700": "한미반도체"}
MAIN, OTHER = "기준 A2", "기준 A"
# 슬랙에서는 기록의 예측기 이름(기준 A2/A) 대신 뜻이 드러나는 이름을 쓴다 (사용자 요청 2026-12-14)
SHORT = {MAIN: "최근 60일", OTHER: "장기 평균"}
UP, DOWN = "▲ 오름", "▼ 내림"
HIT, MISS = "⭕ 맞음", "❌ 틀림"
GUIDE = {MAIN: "최근 60일 = 최근 60거래일 중 시가가 전날 종가보다 오른 날의 비율. 50% 이상이면 '오름' 예측.",
         OTHER: "장기 평균 = 2020년부터 전체 기간의 같은 비율. 비교용 기준이라 늘 '오름'으로 칩니다."}
REF_NOTE = ("참고 가격 = 아침에 가진 마지막 종가 × (1 + 시가 등락 예상). 시세가 하루 늦게 공개돼 전날 종가가 아니므로 "
            "그 사이 움직임만큼 어긋날 수 있습니다.")
NOTE = "아직 해외 시장 정보를 쓰지 않는 기본 예측입니다. 앞으로 나올 예측기를 이 기준과 비교합니다."
# 비교표 짝 비교(A = 기준 A2, B = 기준 A)의 판정을 슬랙에서 바로 읽히게 바꾼다
PAIR_VERDICT = {"A 가 나음": f"{SHORT[MAIN]}이 나음", "B 가 나음": f"{SHORT[OTHER]}이 나음", "차이 없음": "차이 없음"}


def _name(code):
    return NAMES.get(code, code)


def _gap(g):
    return f"{g * 100:+.2f}%"


def _arrow(direction):
    return {"오름": UP, "내림": DOWN}.get(direction, direction)


# --- 메시지 ---------------------------------------------------------------

def _morning_target(x, code, entry, names):
    probs = entry.get("prob_up", {})
    if all(probs.get(n) is None for n in names):
        return [f"*{_name(code)}*  {_missing(entry)}"]
    main = probs.get(MAIN) if MAIN in names else None
    if main is not None:
        head = f"*{_name(code)}*  {UP if main >= 0.5 else DOWN} 예상  (오를 확률 {_pct(main)}"
    else:
        head = f"*{_name(code)}*  {SHORT[MAIN]} 예측 없음  ("
    if OTHER in names and probs.get(OTHER) is not None:
        head += ("" if head.endswith("(") else ", ") + f"{SHORT[OTHER]} {_pct(probs[OTHER])}"
    lines = [head + ")"]
    price = (entry.get("price") or {}).get(MAIN) if MAIN in names else None
    if price:
        lines.append(f"      시가 등락 예상 {_gap(price['gap'])}  ·  80% 확률 범위 {_gap(price['low'])} ~ {_gap(price['high'])}")
        lines += _price_line(x, code, entry, price)
    return lines


def _price_line(x, code, entry, price):
    """원 단위 한 줄. 전날 종가를 알면 예상 시가, 모르면 마지막 종가로 계산한 참고 가격(날짜 표시)."""
    if code not in INDEX_CODES and code not in STOCK_MARKET:
        return []
    if entry.get("prev_close") is not None:
        base, label, when = entry["prev_close"], "예상 시가", ""
    elif entry.get("last_close"):
        base, label = entry["last_close"]["close"], "참고 가격 약"
        when = f"  ({entry['last_close']['date'][5:]} 종가 기준)"
    else:
        return []
    source = "datagokr_index" if code in INDEX_CODES else "datagokr_stock"
    day = datetime.date.fromisoformat(x)
    open_, low, high = (_num(price_from_gap(base, price[k], day, source, code), code) for k in ("gap", "low", "high"))
    unit = "" if code in INDEX_CODES else "원"
    return [f"      {label} {open_}{unit}  ·  80% 범위 {low} ~ {high}{unit}{when}"]


def morning_text(x, prediction):
    """아침 예측 메시지. prediction 은 predictions/YYYY/X.json 내용(없으면 None)."""
    head = f"*kstock 아침 예측 · {_day(x)}*"
    if prediction is None or prediction.get("status") != "예측":
        status = "미실행" if prediction is None else prediction.get("status", "미실행")
        reason = "예측 기록 없음" if prediction is None else prediction.get("reason") or "이유 없음"
        return "\n".join([head, f"오늘 예측 {status}: {reason}", DISCLAIMER])
    names = [n for n in (MAIN, OTHER) if n in prediction.get("predictors", [])]
    lines = [head, "오늘 시가가 어제 종가보다 오를까요?", ""]
    for code, entry in prediction.get("targets", {}).items():
        lines += _morning_target(x, code, entry, names)
    if names:
        lines += ["", "_읽는 법_"] + [f"• {GUIDE[n]}" for n in names]
        if any(t.get("prev_close") is None and t.get("last_close") for t in prediction.get("targets", {}).values()):
            lines.append(f"• {REF_NOTE}")
        lines.append(f"• {NOTE}")
    lines.append(DISCLAIMER)
    return "\n".join(lines)


def _price_text(code, s):
    unit = "" if code in INDEX_CODES else "원"
    head = f"예상 시가 {_num(s['open'], code)}{unit} → " if s.get("open") is not None else ""
    return f"{head}실제와 {s['abs_err_pct']:.2f}% 차이 (80% 범위 {'안' if s['in_interval'] else '밖'})"


def _why(target):
    reason = target.get("reason")
    return f" ({reason})" if reason else ""


def _score_target(code, target):
    if target.get("label_status") != "완료":
        return f"*{_name(code)}*  {target.get('label_status') or '채점 못 함'}{_why(target)}"
    parts = []
    for name in (MAIN, OTHER):
        p = target.get("predictions", {}).get(name)
        if p is None:
            continue
        if p.get("prob_up") is None:
            parts.append(f"{SHORT[name]} 예측 없음")
        elif p.get("hit") is None:
            parts.append(f"{SHORT[name]} 보합(채점 제외)")
        else:
            parts.append(f"{SHORT[name]} {HIT if p['hit'] else MISS}")
    head = f"*{_name(code)}*  실제 {_arrow(target['direction'])}  |  " + (" · ".join(parts) or "예측 없음" + _why(target))
    price = (target.get("price") or {}).get(MAIN)
    return head + (f"\n      {_price_text(code, price)}" if price else "")


def scores_text(scores, cumulative):
    """새 채점 메시지. scores 는 새로 생긴 채점 파일 내용 목록, cumulative 는 score_predictions.cumulative()."""
    lines = []
    for score in sorted(scores, key=lambda s: s["x"]):
        if score.get("status") != "채점":
            lines += [f"*kstock 채점 · {_day(score['x'])}* {score.get('status')}: {score.get('reason') or '이유 없음'}", ""]
            continue
        lines += [f"*kstock 채점 · {_day(score['x'])} 예측 결과*"]
        lines += [_score_target(code, t) for code, t in score.get("targets", {}).items()]
        lines.append("")
    lines.append("*누적 성적* (5개 품목 합계)")
    held = False
    for name in (MAIN, OTHER):
        total = (cumulative or {}).get(name, {}).get("전체")
        if total is None:
            lines.append(f"• {SHORT[name]}: 채점된 날 없음")
            continue
        hits = round(total["hit_rate"] * total["n"])
        lines.append(f"• {SHORT[name]}: {total['n']}번 중 {hits}번 맞음 ({total['hit_rate'] * 100:.0f}%, 채점 {total['days']}일)")
        held = held or total["verdict"] == score_predictions.HELD
    if held:
        lines.append(f"_{score_predictions.MIN_DAYS}거래일이 쌓이기 전에는 운의 영향이 커서 어느 쪽이 나은지 판단하지 않습니다._")
    lines.append(DISCLAIMER)
    return "\n".join(lines)


_UP = re.compile(r"^시가 갭 오른 날 비율\(보합 제외\): ([\d.]+)")
_ROW = re.compile(r"^\| (기준 A2?) \| (\d+) \| (\d+) \| ([\d.]+|-) \| ([\d.]+|-) \|")
_PAIR = re.compile(r"^짝 비교 \(Brier, A = 기준 A2, B = 기준 A,")
_PAIR_ROW = re.compile(r"^\| \d+ \| [-\d.]+ \| \[[^]]*\] \| ([^|]+) \|")
_COV = re.compile(r"^\| (기준 A2?) \| (\d+) \| ([\d.]+) \| \[[^]]*\] \| ([^|]+) \|")


def weekly_text(report_name, report):
    """비교표 마크다운에서 대상별 핵심 몇 줄. 형식은 scripts/eval_report.py 가 만든 것."""
    sections, cur, in_pair = {}, None, False
    for line in report.splitlines():
        if line.startswith("## "):
            cur = sections.setdefault(line[3:].strip(), {})
            in_pair = False
            continue
        if cur is None:
            continue
        if m := _UP.match(line):
            cur["up"] = float(m.group(1))
        elif _PAIR.match(line):
            in_pair = True
        elif in_pair and (m := _PAIR_ROW.match(line)):
            cur["pair"] = m.group(1).strip()
            in_pair = False
        elif m := _COV.match(line):
            cur.setdefault("cov", {})[m.group(1)] = (float(m.group(3)), m.group(4).strip())
        elif (m := _ROW.match(line)) and m.group(5) != "-":
            cur.setdefault("hit", {})[m.group(1)] = float(m.group(5))
    lines = [f"*kstock 주간 비교표* ({report_name})", "_과거 데이터로 매달 다시 학습해 계산한 성적입니다 (실제로 그날 낸 예측 아님)._", ""]
    for code, s in sections.items():
        if not s:
            lines.append(f"*{_name(code)}*  자료 없음")
            continue
        parts = []
        if "up" in s:
            parts.append(f"실제 오른 날 {s['up'] * 100:.0f}%")
        hit = s.get("hit", {})
        if hit:
            parts.append("맞힌 비율 " + " · ".join(f"{SHORT[n]} {hit[n] * 100:.0f}%" for n in (MAIN, OTHER) if n in hit))
        if "pair" in s:
            parts.append(f"확률 정확도: {PAIR_VERDICT.get(s['pair'], s['pair'])}")
        cov = s.get("cov", {})
        if cov:
            parts.append("80% 범위 적중 " + " · ".join(f"{SHORT[n]} {cov[n][0] * 100:.0f}%({cov[n][1]})"
                                                for n in (MAIN, OTHER) if n in cov))
        lines.append(f"*{_name(code)}*" + "".join(f"\n      {x}" for x in parts))
    if len(lines) == 3:
        lines.append("요약할 대상이 없습니다. 비교표 파일을 직접 보세요.")
    lines += ["", "_읽는 법_", f"• {GUIDE[MAIN]}", f"• {GUIDE[OTHER]} 그래서 장기 평균의 맞힌 비율은 실제 오른 날 비율과 같습니다.",
              "• 확률 정확도는 확률이 실제 결과와 얼마나 가까웠는지(Brier 점수)를 두 예측기끼리 비교한 결과입니다."]
    lines.append(DISCLAIMER)
    return "\n".join(lines)


# --- 전송 -----------------------------------------------------------------

def send(text, url):
    """보내고 결과 한 줄을 돌려준다. 주소·응답 본문·예외 문구는 결과에 넣지 않는다."""
    if not (url.startswith("https://") or url.startswith("http://127.0.0.1:")):
        return "경고: SLACK_WEBHOOK_URL 형식이 맞지 않아 보내지 않았습니다."
    body = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return f"슬랙으로 보냈습니다 (HTTP {resp.status})."
    except urllib.error.HTTPError as e:
        return f"경고: 슬랙 전송 실패 (HTTP {e.code})."
    except urllib.error.URLError as e:
        return f"경고: 슬랙 전송 실패 ({type(e.reason).__name__})."
    except Exception as e:  # 시간 초과 등. 문구에 주소가 들어갈 수 있어 종류만 낸다
        return f"경고: 슬랙 전송 실패 ({type(e).__name__})."


def _load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def build(args):
    """보낼 글. 보낼 것이 없으면 None."""
    if args.kind == "morning":
        x = datetime.date.fromisoformat(args.date)
        path = args.records / "predictions" / f"{x.year:04d}" / f"{x.isoformat()}.json"
        return morning_text(x.isoformat(), _load(path) if path.exists() else None)
    if args.kind == "scores":
        if not args.files:
            return None
        scores = [_load(args.records / f) for f in args.files]
        return scores_text(scores, score_predictions.cumulative(args.records))
    return weekly_text(args.report.name, args.report.read_text(encoding="utf-8"))


def parse_args(argv):
    parser = argparse.ArgumentParser(description="슬랙 Incoming Webhook 알림 (주소는 SLACK_WEBHOOK_URL).")
    sub = parser.add_subparsers(dest="kind", required=True)
    m = sub.add_parser("morning", help="아침 예측")
    m.add_argument("--records", type=Path, required=True)
    m.add_argument("--date", required=True, help="예측일 YYYY-MM-DD")
    s = sub.add_parser("scores", help="새 채점")
    s.add_argument("--records", type=Path, required=True)
    s.add_argument("files", nargs="*", help="새로 생긴 채점 파일(records 기준 경로)")
    w = sub.add_parser("weekly", help="주간 비교표 요약")
    w.add_argument("--report", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    url = os.environ.get(ENV, "").strip()
    if not url:
        print(f"{ENV} 가 없어 슬랙 알림을 건너뜁니다.")
        return 0
    try:
        text = build(args)
    except Exception as e:  # 알림 때문에 workflow 를 실패시키지 않는다
        print(f"경고: 슬랙 메시지를 만들지 못했습니다 ({type(e).__name__}).")
        return 0
    if text is None:
        print("보낼 내용이 없어 건너뜁니다.")
        return 0
    print(send(text, url))
    return 0


if __name__ == "__main__":
    sys.exit(main())
