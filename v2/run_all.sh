#!/usr/bin/env bash
# 以 Uvicorn 啟動四個服務（專家先、Coordinator 後）。Ctrl+C 一併結束。
set -e
cd "$(dirname "$0")"
[ -f .env ] && set -a && . ./.env && set +a
export PYTHONPATH="$PWD"
mkdir -p logs
pids=()
trap 'kill ${pids[@]} 2>/dev/null' EXIT INT TERM
start() { # module port
  uvicorn "$1:a2a_app" --host 0.0.0.0 --port "$2" --log-level info > "logs/$2.log" 2>&1 &
  pids+=($!); echo "started $1 on :$2 (pid $!)"
}
start billing_agent.agent 8001
start appointment_agent.agent 8002
start tech_support_agent.agent 8003
sleep 2
start coordinator_agent.agent 8000
echo "全部就緒。Agent Card: http://localhost:8000/.well-known/agent-card.json"
wait
