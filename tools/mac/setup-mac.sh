#!/bin/zsh
# kstock-records 실행 요청기 설치 (Mac, 관리자 권한 없이 본인 계정에서 실행)
# - 평일 07:40·08:10 에 daily-predict, 14:20·15:00 에 daily-collect,
#   금요일 15:40 에 eval-report(주간 비교표) 실행을 GitHub에 요청한다.
# - Mac은 요청만 보낸다. 키·데이터·계산은 모두 GitHub Actions 에 있다.
# - 토큰은 화면에 보이지 않게 입력받아 ~/.config/kstock/auth-header (권한 600) 에만 저장한다.
# 사용법 (설명: docs/mac-trigger.md)
#   zsh setup-mac.sh            crontab 에 등록(재부팅 뒤에도 돈다). SSH 에서는 macOS 가 막을 수 있어
#                               Mac 화면의 터미널 앱에서 실행하는 것을 권한다.
#   zsh setup-mac.sh --loop     백그라운드 반복 실행으로 돌린다(SSH 에서도 됨). Mac 을 재부팅하면 다시 실행해야 한다.
#   zsh setup-mac.sh --agent    사용자 LaunchAgent 로 등록(Mac 화면의 터미널 앱에서만 됨).
#   zsh setup-mac.sh --status   등록 상태와 최근 기록 보기
#   zsh setup-mac.sh --uninstall
set -eu

DIR="$HOME/.config/kstock"
LOG="$HOME/Library/Logs/kstock-trigger.log"
MODE="${1:-}"
AGENTS="predict collect eval"
SCHEDULE_TEXT="평일 07:40·08:10 예측, 14:20·15:00 수집, 금 15:40 주간 비교표 (Mac 현지 시각)"

stop_loop() {
  if [ -s "$DIR/loop.pid" ] && kill -0 "$(cat "$DIR/loop.pid")" 2>/dev/null; then
    kill "$(cat "$DIR/loop.pid")" || true
  fi
  rm -f "$DIR/loop.pid"
}

remove_cron() {
  if crontab -l 2>/dev/null | grep -q 'kstock/trigger.sh'; then
    crontab -l | grep -v 'kstock/trigger.sh' | crontab -
  fi
}

remove_agents() {
  for name in ${=AGENTS}; do
    launchctl bootout "gui/$(id -u)/com.kstock.$name" 2>/dev/null || true
    rm -f "$HOME/Library/LaunchAgents/com.kstock.$name.plist"
  done
}

if [ "$MODE" = "--status" ]; then
  echo "crontab: $(crontab -l 2>/dev/null | grep -c 'kstock/trigger.sh' || true)줄"
  echo "launchd: $(launchctl list 2>/dev/null | grep -c 'com.kstock' || true)개"
  if [ -s "$DIR/loop.pid" ] && kill -0 "$(cat "$DIR/loop.pid")" 2>/dev/null; then
    echo "반복 실행: 동작 중 (pid $(cat "$DIR/loop.pid"))"
  else
    echo "반복 실행: 꺼짐"
  fi
  echo "최근 기록:"; tail -n 5 "$LOG" 2>/dev/null || echo "(없음)"
  exit 0
fi

if [ "$MODE" = "--uninstall" ]; then
  stop_loop; remove_cron; remove_agents
  rm -rf "$DIR"
  echo "삭제 완료. GitHub 에서 토큰도 지우세요(Settings > Developer settings > Fine-grained tokens)."
  exit 0
fi

mkdir -p "$DIR" "$HOME/Library/Logs"
chmod 700 "$DIR"

if [ ! -s "$DIR/auth-header" ]; then
  printf "GitHub 토큰 붙여넣기 (화면에 보이지 않음) 후 Enter: "
  read -rs TOK; echo
  case "$TOK" in
    github_pat_*) ;;
    *) echo "토큰 모양이 다릅니다(github_pat_ 로 시작해야 함). 다시 실행하세요."; exit 1 ;;
  esac
  ( umask 077; printf 'Authorization: Bearer %s\n' "$TOK" > "$DIR/auth-header" )
  unset TOK
fi
chmod 600 "$DIR/auth-header"

cat > "$DIR/trigger.sh" <<'EOF'
#!/bin/zsh
# 사용법: trigger.sh <workflow 파일 이름>   예) trigger.sh daily-predict.yml
# 토큰은 파일로 넘겨(-H @파일) 프로세스 목록에 보이지 않게 한다. 로그에는 시각·이름·HTTP 코드만 남긴다.
set -u
WF="$1"
LOG="$HOME/Library/Logs/kstock-trigger.log"
CODE=$(/usr/bin/curl -sS -o /dev/null -w '%{http_code}' --max-time 30 -X POST \
  -H "Accept: application/vnd.github+json" \
  -H "X-GitHub-Api-Version: 2022-11-28" \
  -H @"$HOME/.config/kstock/auth-header" \
  "https://api.github.com/repos/Hyungnss/kstock-records/actions/workflows/$WF/dispatches" \
  -d '{"ref":"main"}' 2>/dev/null) || CODE="curl-fail"
echo "$(date '+%F %T %Z') $WF $CODE" >> "$LOG"
[ "$CODE" = "204" ]
EOF
chmod 700 "$DIR/trigger.sh"

# 반복 실행: 30초마다 현지 시각을 보고, 지정 시각(분 단위)에 하루 한 번씩만 요청한다.
# 시각 판정은 pick/tick 으로 나눠 두어 --tick 으로 시각을 넣어 시험할 수 있다(tests/test_mac_trigger.py).
cat > "$DIR/loop.sh" <<'EOF'
#!/bin/zsh
# 사용법: loop.sh                       30초마다 현재 시각으로 판정(끝나지 않음)
#         loop.sh --pick 요일 시각       그 시각에 요청할 workflow 이름만 출력(시험용)
#         loop.sh --tick 날짜 요일 시각  주어진 시각으로 한 번만 판정하고 끝냄(시험용)
#                                        예) loop.sh --tick 2026-12-11 5 15:40   (요일 1=월 … 7=일)
set -u
D="$HOME/.config/kstock"

# 요일·시각에 요청할 workflow 이름을 출력한다. 없으면 아무것도 출력하지 않는다.
pick() {
  [ "$1" -le 5 ] || return 0
  case "$2" in
    07:40|08:10) echo daily-predict.yml ;;
    14:20|15:00) echo daily-collect.yml ;;
    15:40) if [ "$1" -eq 5 ]; then echo eval-report.yml; fi ;;
  esac
}

# 날짜·요일·시각 하나를 판정하고, 요청할 것이 있으면 그날 그 시각에 한 번만 요청한다.
tick() {
  wf=$(pick "$2" "$3")
  if [ -n "$wf" ] && ! grep -qx "$1 $3" "$D/loop.done" 2>/dev/null; then
    echo "$1 $3" >> "$D/loop.done"
    "$D/trigger.sh" "$wf" || true
  fi
}

case "${1:-}" in
  --pick) pick "$2" "$3"; exit 0 ;;
  --tick) tick "$2" "$3" "$4"; exit 0 ;;
esac

while true; do
  tick "$(date +%F)" "$(date +%u)" "$(date +%H:%M)"
  sleep 30
done
EOF
chmod 700 "$DIR/loop.sh"

# 연결 시험: 아무 일도 하지 않는 heartbeat 실행을 한 번 요청(workflow_dispatch 전용 workflow).
if zsh "$DIR/trigger.sh" schedule-heartbeat.yml; then
  echo "연결 시험 성공(204)."
else
  echo "연결 시험 실패: $(tail -n 1 "$LOG")"
  echo "401/403/404 이면 토큰(kstock-records 선택, Actions: Read and write)을 확인하세요."
  echo "토큰을 다시 넣으려면: rm ~/.config/kstock/auth-header 후 이 스크립트를 다시 실행."
  exit 1
fi

if [ "$MODE" = "--agent" ]; then
  # 사용자 LaunchAgent: 관리자 권한 없이 지정 시각에만 실행. 이 Mac 사용자가 화면에 로그인돼 있어야 돈다
  # (화면 잠금은 괜찮음). Mac 화면의 터미널 앱에서 실행해야 등록된다(SSH 에서는 거부됨).
  # spec: 이름 workflow 요일들(쉼표) 시각들...
  stop_loop; remove_cron 2>/dev/null || true
  AG="$HOME/Library/LaunchAgents"; mkdir -p "$AG"
  for spec in "predict daily-predict.yml 1,2,3,4,5 07:40 08:10" \
              "collect daily-collect.yml 1,2,3,4,5 14:20 15:00" \
              "eval eval-report.yml 5 15:40"; do
    set -- ${=spec}
    name=$1 wf=$2 days=$3; shift 3
    f="$AG/com.kstock.$name.plist"
    {
      echo '<?xml version="1.0" encoding="UTF-8"?>'
      echo '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">'
      echo '<plist version="1.0"><dict>'
      echo "  <key>Label</key><string>com.kstock.$name</string>"
      echo "  <key>ProgramArguments</key><array><string>/bin/zsh</string><string>$DIR/trigger.sh</string><string>$wf</string></array>"
      echo '  <key>StartCalendarInterval</key><array>'
      for t in "$@"; do
        h=${t%:*} m=${t#*:}
        h=${h#0} m=${m#0}
        for d in ${(s:,:)days}; do
          echo "    <dict><key>Weekday</key><integer>$d</integer><key>Hour</key><integer>$h</integer><key>Minute</key><integer>$m</integer></dict>"
        done
      done
      echo '  </array>'
      echo '</dict></plist>'
    } > "$f"
    plutil -lint "$f" >/dev/null
    launchctl bootout "gui/$(id -u)/com.kstock.$name" 2>/dev/null || true
    if ! launchctl bootstrap "gui/$(id -u)" "$f"; then
      echo "launchd 등록이 거부됐습니다. Mac 화면의 터미널 앱에서 실행했는지 확인하세요. 안 되면 --loop 를 쓰세요."
      exit 1
    fi
  done
  echo "예약 등록 완료(launchd): $SCHEDULE_TEXT"
  echo "이 Mac 사용자가 화면에 로그인돼 있을 때 돕니다(잠금은 괜찮음). 재부팅 뒤 로그인하면 자동으로 다시 켜집니다."
elif [ "$MODE" = "--loop" ]; then
  remove_cron 2>/dev/null || true
  remove_agents
  stop_loop
  nohup /bin/zsh "$DIR/loop.sh" >/dev/null 2>&1 &
  echo $! > "$DIR/loop.pid"
  disown 2>/dev/null || true
  echo "반복 실행 시작(pid $(cat "$DIR/loop.pid")): $SCHEDULE_TEXT"
  echo "Mac 을 재부팅하면 이 명령을 다시 실행해야 합니다."
else
  stop_loop
  T="$DIR/trigger.sh"
  if { crontab -l 2>/dev/null | grep -v 'kstock/trigger.sh' || true
       echo "40 7 * * 1-5 /bin/zsh $T daily-predict.yml"
       echo "10 8 * * 1-5 /bin/zsh $T daily-predict.yml"
       echo "20 14 * * 1-5 /bin/zsh $T daily-collect.yml"
       echo "0 15 * * 1-5 /bin/zsh $T daily-collect.yml"
       echo "40 15 * * 5 /bin/zsh $T eval-report.yml"
     } | crontab -; then
    echo "예약 등록 완료(crontab): $SCHEDULE_TEXT"
  else
    echo "crontab 등록이 막혔습니다. Mac 화면의 터미널 앱에서 다시 실행하거나, --loop 로 실행하세요."
    exit 1
  fi
fi
echo "Mac 현재 시각: $(date '+%F %T %Z')"
