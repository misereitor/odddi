#!/usr/bin/env bash
# check-budget.sh — tetos de disco do projeto ingles-ia-local (Todo 2).
#
# Falha (exit != 0) se:
#   - espaco livre em / for < 25 GiB, OU
#   - total de imagens Docker crescer > 15 GiB vs baseline abaixo.
#
# Baseline capturado no Todo 2, ANTES de puxar ollama/ollama:
#   data: 2026-12-11T15:52:29+00:00
#   docker system df -> Images 107.9GB (LayersSize=107863233862 bytes, 99 imagens)
#   df / livre antes do pull: 100379926528 bytes (~94G avail)
# O Todo 1 nao registrou baseline de `docker system df` (so df 93.5 GiB livres
# em docs/model-decision.md / .omo/evidence/task-1-ingles-ia-local.txt), por
# isso o baseline acima e o registrado aqui.
set -u

BASELINE_IMAGES_BYTES=107863233862
MIN_FREE_BYTES=$((25 * 1024 * 1024 * 1024))
MAX_GROWTH_BYTES=$((15 * 1024 * 1024 * 1024))

fail=0

free_bytes=$(df --output=avail -B1 / 2>/dev/null | tail -n 1 | tr -d '[:space:]')
if [ -z "${free_bytes}" ]; then
    echo "FAIL: nao consegui ler espaco livre de / (df)" >&2
    exit 1
fi
if [ "${free_bytes}" -lt "${MIN_FREE_BYTES}" ]; then
    echo "FAIL: espaco livre em / = ${free_bytes} bytes (< 25 GiB = ${MIN_FREE_BYTES})" >&2
    fail=1
else
    echo "OK: espaco livre em / = ${free_bytes} bytes (>= 25 GiB)"
fi

# Total de imagens em bytes: via API do Docker (LayersSize, exato);
# fallback: parse do tamanho humano de `docker system df`.
images_bytes=""
if command -v curl >/dev/null 2>&1 && [ -S /var/run/docker.sock ]; then
    images_bytes=$(curl -s --unix-socket /var/run/docker.sock http://localhost/system/df 2>/dev/null \
        | sed -n 's/.*"LayersSize":\([0-9][0-9]*\).*/\1/p' | head -n 1)
fi
if [ -z "${images_bytes}" ]; then
    raw=$(docker system df 2>/dev/null | awk '$1 == "Images" {print $4}')
    images_bytes=$(awk -v s="${raw}" 'BEGIN {
        mult = 1
        if (s ~ /TB$/) mult = 1099511627776
        else if (s ~ /GB$/) mult = 1000000000
        else if (s ~ /MB$/) mult = 1000000
        else if (s ~ /KB$/) mult = 1000
        val = s; sub(/[A-Za-z]+$/, "", val)
        printf "%.0f", val * mult
    }')
fi
if [ -z "${images_bytes}" ]; then
    echo "FAIL: nao consegui ler total de imagens do Docker" >&2
    exit 1
fi

growth=$((images_bytes - BASELINE_IMAGES_BYTES))
if [ "${growth}" -gt "${MAX_GROWTH_BYTES}" ]; then
    echo "FAIL: imagens Docker = ${images_bytes} bytes; crescimento ${growth} > 15 GiB (${MAX_GROWTH_BYTES}) vs baseline ${BASELINE_IMAGES_BYTES}" >&2
    fail=1
else
    echo "OK: imagens Docker = ${images_bytes} bytes; crescimento ${growth} <= 15 GiB vs baseline ${BASELINE_IMAGES_BYTES}"
fi

exit "${fail}"
