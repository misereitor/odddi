#!/bin/bash
# Reinicia a app local do QA na porta 3100 com um instante FAKED.
# Mata QUALQUER processo na porta 3100 (inclusive o runner com o STT
# de mentira) e sobe o runner com o motor STT de mentira.
# Uso: run_app.sh "<timestamp faketime>" [db]
set -u
TS="${1:?timestamp}"
DB="${2:-/tmp/opencode/f3qa/app.db}"
cd /opt/odddi-wt/fv-F3

# mata o que estiver escutando a 3100 (qualquer flavor do runner)
PIDS=$(ss -tlnp 2>/dev/null | awk '/:3100 /{print $0}' | grep -o 'pid=[0-9]*' | cut -d= -f2 | sort -u)
for pid in $PIDS; do kill "$pid" 2>/dev/null || true; done
pkill -f "uvicorn app.main:app --host 127.0.0.1 --port 3100" 2>/dev/null || true
pkill -f "run_app_stt.py" 2>/dev/null || true
sleep 1.5

DB_PATH="$DB" \
LLM_BASE_URL=http://127.0.0.1:11435 \
TUTOR_MODEL=mock \
LLM_WARMUP=0 \
TTS_ENABLED=0 \
ALLOW_REGISTRATION=1 \
QA_PORT=3100 \
FAKETIME_NO_CACHE=1 \
nohup faketime -f "@$TS" python3 /tmp/opencode/f3qa/run_app_stt.py \
  >> /tmp/opencode/f3qa/uvicorn.log 2>&1 &

for i in $(seq 1 40); do
  sleep 0.5
  if curl -s -m 2 http://127.0.0.1:3100/health >/dev/null 2>&1; then
    echo "app no ar com faketime=$TS"
    exit 0
  fi
done
echo "FALHOU: app nao subiu"
tail -20 /tmp/opencode/f3qa/uvicorn.log
exit 1
