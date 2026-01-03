#!/bin/bash

DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_PY="$DIR/.venv/bin/python"
LOG_FILE="$DIR/start.log"
APP_LOG="$HOME/Library/Logs/JiraHelper.log"

echo "Jira Helper 啟動中..."
if [ -x "$VENV_PY" ]; then
  "$VENV_PY" "$DIR/run_app.py" 2>&1 | tee "$LOG_FILE"
else
  echo "找不到 .venv，改用系統 python3。"
  python3 "$DIR/run_app.py" 2>&1 | tee "$LOG_FILE"
fi
EXIT_CODE=${PIPESTATUS[0]}

if [ "$EXIT_CODE" -ne 0 ]; then
  echo ""
  echo "啟動失敗，請查看 $LOG_FILE"
  if [ -s "$APP_LOG" ]; then
    echo ""
    echo "JiraHelper.log："
    tail -n 120 "$APP_LOG"
  fi
fi

echo ""
echo "如果沒有自動開啟瀏覽器，請確認 .venv 已安裝依賴。"
read -r -p "按 Enter 結束..."
