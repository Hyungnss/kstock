# kstock

밤사이 해외 시장 정보로 다음 날 한국 주가(코스피, 삼성전자, SK하이닉스 등)의 시가 방향과 예측가를 내는 **개인 공부용** 프로젝트입니다.

- 투자 권유가 아닙니다. 예측 결과와 수집 데이터는 이 저장소에 올리지 않습니다.
- 계획: 팀 계획서 `kstock-계획서.md` (v2.2)

## 개발

Python 3.11 을 쓴다.

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pytest -q
```

- CI: push 와 pull request 때 GitHub Actions 가 `pytest` 를 돌린다 (`.github/workflows/ci.yml`).
- 데이터 출처와 코드 표: `docs/data-sources.md`
- 쓸 수 있는 시각 표: `docs/availability.md`
