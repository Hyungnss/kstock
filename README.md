# kstock

밤사이 해외 시장 정보로 다음 날 한국 주가(코스피, 삼성전자, SK하이닉스 등)의 시가 방향과 예측가를 내는 **개인 공부용** 프로젝트입니다.

- 투자 권유가 아닙니다. 예측 결과와 수집 데이터는 이 저장소에 올리지 않습니다.
- 계획: 팀 계획서 `kstock-계획서.md` (v2.2)

## 개발

Python 3.11 을 쓴다.

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt -c constraints.txt
.venv\Scripts\python -m pytest -q
```

- CI: main 에 push 할 때와 pull request 때 GitHub Actions 가 `pytest` 를 돌린다 (`.github/workflows/ci.yml`).
- 의존성: `requirements.txt` 는 실행에 필요한 직접 의존(== 고정), `requirements-dev.txt` 는 그에 더해 개발용(pytest), `constraints.txt` 는 CI 가 설치한 전체 패키지 버전이다. 실행만 할 때는 `pip install -r requirements.txt -c constraints.txt`. 버전을 올릴 때는 세 파일을 함께 고쳐 PR 로 올리고 CI 로 확인한다.
- 데이터 출처와 코드 표: `docs/data-sources.md`
- 쓸 수 있는 시각 표: `docs/availability.md`
- Mac 실행 요청기(kstock-records workflow 를 시각에 맞춰 요청): `docs/mac-trigger.md`

## 한국 시세 받기

```
set DATA_GO_KR_KEY=<공공데이터포털 인증키>
.venv\Scripts\python scripts\collect_kr.py --begin 2026-12-01 --end 2026-12-04
```

- 대상: 코스피, 코스닥 지수와 005930, 000660, 042700 (`--targets` 로 고름). DB 는 기본 `data/kstock.sqlite`(`--db` 로 바꿈, 저장소에 올리지 않음).
- 저장 규칙(`kstock/store.py`): `raw_prices` 의 (source, code, date) 는 처음 받은 값을 지키고, 다시 받은 값이 다르면 `revisions` 에 남긴다.

## 슬랙 알림

`scripts/notify_slack.py` 는 kstock-records workflow 가 부른다. 주소는 환경변수 `SLACK_WEBHOOK_URL`(kstock-records Secrets)에서만 읽고, 없으면 건너뛴다(종료 코드 0). 주소와 메시지 내용은 출력하지 않고, 전송이 실패해도 경고 한 줄만 낸다(10초 제한).

- 메시지에서는 예측기를 뜻으로 부른다: 기준 A2 → "최근 60일", 기준 A → "장기 평균". 아침·주간 메시지 끝에 "읽는 법" 설명을 붙인다.
- `morning --records R --date X`: 아침 예측(품목별 오름·내림 예상, 오를 확률, 시가 등락 예상, 80% 확률 범위, 원 단위 가격. 전날 종가가 아직 없으면 기록의 last_close 로 계산한 "참고 가격"과 그 종가 날짜). 미실행이면 그 이유 한 줄
- `scores --records R <새 채점 파일...>`: 새로 채점된 날의 적중·예상 시가 오차·구간 안/밖과 누적 적중률. 파일이 없으면 보내지 않음
- `weekly --report <eval-*.md>`: 주간 비교표 요약

## 로컬 대시보드 (내 PC 에서만)

```
.venv\Scripts\python scripts\local_dashboard.py --records <kstock-records 클론> [--port 8765] [--pull] [--cache .cache]
```

- 브라우저에서 `http://127.0.0.1:8765/` 를 연다. 127.0.0.1 에만 묶여 다른 PC 에서는 열 수 없다. 끝내려면 Ctrl+C.
- 증권 앱 모양의 화면이다.
  - 위쪽 시세 띠: 품목 5개의 최근 종가, 전일 대비, 다음 거래일 예측.
  - 품목 화면: 일봉 캔들과 거래량, 기간 버튼(휠 확대, 끌어 이동), 십자선 툴팁, 예상 시가와 80% 구간, 요약 카드, 최근 예측과 실제 표.
  - 메뉴의 비교표·브리핑.
- 다음 거래일은 아직 시가가 나오지 않은 가장 이른 KRX 거래일이다(거래일 09:00 전이면 오늘). 그날 실제 기록이 없으면 predict_today 와 같은 계산으로 만든 '미리보기(기록 아님)'를 보여 준다. 마지막 일봉과 그날 사이의 날은 '시세 미공개' 빈 칸으로 둔다.
- 예측은 두 출처로 나눠 보여 준다: 실제 기록(`predictions/`)과 과거 재현(백테스트)이다. 과거 재현은 실제 기록이 시작되기 전 날짜에 대해 기준 A·A2 를 매월 재학습 walk-forward 로 다시 계산한 값이다. 실제로 그날 낸 예측이 아니다.
- 과거 재현은 시작할 때 한 번 계산해 `--cache` 폴더(기본: 실행 폴더의 `.cache`, 기록 저장소 밖이어야 함)에 둔다. DB 가 바뀌면 다시 시작할 때 새로 계산한다. 예측·채점 기록은 새로고침할 때마다 다시 읽는다.
- `--pull` 이면 시작할 때와 '새로 받기' 버튼에서 클론에 `git pull --ff-only` 를 돌린다. 그 밖에는 기록 저장소에 아무것도 쓰지 않는다.
