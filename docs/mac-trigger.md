# Mac 실행 요청기

`tools/mac/setup-mac.sh` 는 Mac 한 대가 정해진 시각에 kstock-records 의 workflow 실행을
GitHub 에 요청(workflow_dispatch)하게 만든다. Mac 은 요청만 보낸다. 키·데이터·계산은 모두 GitHub Actions 에 있다.

## 왜 Mac 인가

GitHub 의 예약 실행(`on: schedule`)은 정시를 지키지 않는다. 부하에 따라 몇 시간씩 늦거나 아예 빠진다.
kstock-records 에서는 예약 실행이 약 12~18시간 늦게 돌거나 빠졌고(2026-12-10: 07:40 KST 예측이 19:49 KST 에,
14:10 KST 수집이 다음 날 05:48~08:08 KST 에 돎), 15분 간격 heartbeat 예약은 0회였다.
예측은 장 시작(09:00) 전에 끝나야 하므로, 시각은 Mac 이 지키고 GitHub 에는 "지금 돌려 달라"는 요청만 보낸다.

## 시각표 (Mac 현지 시각, KST 로 맞춰 둘 것)

| 요일 | 시각 | workflow | 하는 일 |
|---|---|---|---|
| 월~금 | 07:40, 08:10 | daily-predict.yml | 오늘 예측·어제까지 채점 (08:10 은 예비 요청) |
| 월~금 | 14:20, 15:00 | daily-collect.yml | 시세 수집 (15:00 은 예비 요청) |
| 금 | 15:40 | eval-report.yml | 주간 비교표 (`reports/eval-YYYYMMDD.md`) |

- 같은 날 같은 시각에는 한 번만 요청한다. 예비 요청 때 이미 끝난 일은 workflow 쪽에서 건너뛴다.
- eval-report 는 workflow_dispatch 로만 돌므로, 이 요청이 없으면 비교표가 갱신되지 않는다.
- 휴장일에도 요청은 간다. 예측·수집은 workflow 가 휴장일이면 아무것도 하지 않는다. 비교표는 휴장일 금요일에도 만든다.

## 토큰 만들기

GitHub > Settings > Developer settings > Personal access tokens > **Fine-grained tokens** > Generate new token

- Repository access: **Only select repositories** → `kstock-records` 하나만
- Permissions > Repository permissions > **Actions: Read and write** (나머지는 건드리지 않음. Metadata: Read 는 자동)
- 만료일을 정해 두고, 만료 전에 새로 만들어 넣는다.

토큰은 설치할 때 화면에 보이지 않게 입력받아 `~/.config/kstock/auth-header`(폴더 700, 파일 600)에만 저장한다.
요청할 때는 `curl -H @파일` 로 넘겨 프로세스 목록에 보이지 않는다. 로그(`~/Library/Logs/kstock-trigger.log`)에는
시각·workflow 이름·HTTP 코드만 남는다. 토큰을 바꾸려면 `rm ~/.config/kstock/auth-header` 후 설치를 다시 실행한다.

## 설치와 관리

저장소의 `tools/mac/setup-mac.sh` 를 Mac 에 복사한 뒤 그 폴더에서 실행한다. 설치할 때마다 heartbeat
(`schedule-heartbeat.yml`, workflow_dispatch 전용)를 한 번 요청해 연결을 시험한다. 204 가 아니면 멈춘다.

```sh
zsh setup-mac.sh --loop       # 지금 쓰는 방식. 백그라운드 반복 실행(SSH 에서도 됨)
zsh setup-mac.sh --status     # crontab·launchd·반복 실행 상태와 최근 기록 5줄
zsh setup-mac.sh --uninstall  # 반복 실행·crontab·LaunchAgent·~/.config/kstock 삭제
```

- **재부팅하면 `--loop` 는 꺼진다.** Mac 을 다시 켠 뒤 `zsh setup-mac.sh --loop` 를 다시 실행하고 `--status` 로 "동작 중"을 확인한다.
- `--status` 와 실제 상태가 다르다고 의심되면(예: pid 파일이 남았거나 지워짐) 반복 실행 프로세스를 직접 본다:
  `pgrep -f kstock/loop.sh` (번호가 나오면 도는 중, 아무것도 안 나오면 꺼짐. 두 개 이상이면 `pkill -f kstock/loop.sh` 뒤 `--loop` 를 다시 실행. `--loop` 는 pid 파일의 프로세스만 멈춘다)
- 스크립트를 새 버전으로 바꾼 뒤에도 `--loop` 를 다시 실행해야 새 시각표가 적용된다(이전 반복 실행을 멈추고 새로 띄운다).
- 옵션 없이 실행하면 crontab, `--agent` 는 사용자 LaunchAgent 로 등록한다. 둘 다 재부팅 뒤에도 돌지만,
  macOS 가 SSH 세션에서는 막을 수 있어 Mac 화면의 터미널 앱에서 실행해야 한다.
- `--uninstall` 뒤에는 GitHub 에서 토큰도 지운다.

## 시험

`tests/test_mac_trigger.py` 가 Mac 없이 확인한다: 문법(zsh 가 있으면 `zsh -n`, 없으면 `bash -n` 과 정적 점검),
토큰 처리 방식, 개인 경로·토큰 문자열이 없는지, crontab·LaunchAgent·loop 의 시각표가 같은지,
`loop.sh --pick 요일 시각` / `--tick 날짜 요일 시각` 으로 시각을 넣었을 때의 판정과 하루 한 번 요청.
