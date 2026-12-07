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

## 한국 시세 받기

```
set DATA_GO_KR_KEY=<공공데이터포털 인증키>
.venv\Scripts\python scripts\collect_kr.py --begin 2026-12-01 --end 2026-12-04
```

- 대상: 코스피, 코스닥 지수와 005930, 000660, 042700 (`--targets` 로 고름). DB 는 기본 `data/kstock.sqlite`(`--db` 로 바꿈, 저장소에 올리지 않음).
- 저장 규칙(`kstock/store.py`): `raw_prices` 의 (source, code, date) 는 처음 받은 값을 지키고, 다시 받은 값이 다르면 `revisions` 에 남긴다.
