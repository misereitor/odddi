#!/usr/bin/env bash
# Backup do SQLite do app p/ backups/app-YYYYMMDDHHMMSS.db (Todo 5/plano).
# Copia o .db DE DENTRO do container app em execucao (leitura via
# `docker compose exec -T app cat`) — nao para nenhum servico.
# Uso (da raiz do worktree): scripts/backup-db.sh
# Stack parada -> erro claro no stderr e exit 1, sem arquivo parcial.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
BACKUP_DIR="$ROOT_DIR/backups"
DB_CONTAINER_PATH="${DB_PATH:-/data/db/app.db}"

mkdir -p "$BACKUP_DIR"

cd "$ROOT_DIR" || exit 1

if ! docker compose exec -T app true >/dev/null 2>&1; then
    echo "backup-db: container 'app' nao esta rodando (stack parada?)." >&2
    echo "backup-db: suba com 'docker compose up -d app' e tente de novo." >&2
    exit 1
fi

TIMESTAMP="$(date +%Y%m%d%H%M%S)"
OUT_FILE="$BACKUP_DIR/app-$TIMESTAMP.db"
TMP_FILE="$OUT_FILE.tmp"

if ! docker compose exec -T app cat "$DB_CONTAINER_PATH" > "$TMP_FILE"; then
    rm -f "$TMP_FILE"
    echo "backup-db: falha ao ler $DB_CONTAINER_PATH do container app." >&2
    exit 1
fi

if [ ! -s "$TMP_FILE" ]; then
    rm -f "$TMP_FILE"
    echo "backup-db: copia vazia ($DB_CONTAINER_PATH ilegivel?). Abortando." >&2
    exit 1
fi

mv "$TMP_FILE" "$OUT_FILE"
echo "$OUT_FILE"
