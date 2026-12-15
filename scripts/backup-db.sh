#!/usr/bin/env bash
# backup-db.sh — backup VERIFICADO do SQLite + gate de deploy da migracao v10.
#
# UM MODO POR EXECUCAO. A ORDEM DO GATE DE DEPLOY E INVARIANTE:
#   disco >= 25 GiB (BYTES EXATOS) -> quiesce confirmado ->
#   snapshot offline verificado -> migracao autorizada.
# Um backup rotineiro ANTERIOR ao quiesce NAO satisfaz o gate, mesmo que
# integro e recente.
#
#   --check           backup ONLINE (app rodando): sqlite3.Connection.backup()
#                     via python3 DENTRO do container. Sem a app de pe ->
#                     aborta (o script NUNCA sobe nada).
#   --check-offline   snapshot OFFLINE (app parada): o volume e resolvido pelo
#                     PROJETO Compose (config --format json -> chave logica
#                     `dados_db` -> NOME REAL -> volume inspect -> mountpoint)
#                     e o arquivo e lido direto no host. Sem subir/parar nada.
#   --restore-drill   ensaio de restore em COPIA (nunca escreve no volume real).
#   --restore-real    restauracao REAL do volume: exige DUAS autorizacoes
#                     (ALLOW_RESTORE=1 E --confirm-restore) + quiesce vigente
#                     + snapshot valido. Reposicao por swap atomico.
#   --mark-quiesced   grava o marcador de quiesce (disco >= 25 GiB em BYTES
#                     EXATOS, app PARADA e user_version esperado). O script
#                     NUNCA para nada: recusa se a app estiver de pe.
#   --verify-gate     VALIDA o gate de migracao sem subir nada: e o produtor
#                     da decisao (exit 0 = gate valido, exit != 0 = recusa).
#   --resolve-target  imprime o alvo resolvido do projeto (JSON, diagnostico).
#
# O script NUNCA sobe a stack, NUNCA para a stack, NUNCA recria volume e
# NUNCA remove o .db original. O unico modo que escreve no volume `dados_db`
# e o --restore-real (com as duas autorizacoes) — os demais modos nunca
# escrevem no volume (o --restore-drill escreve so na copia temporaria; o
# --check escreve so no/tmp efemero do container, nunca no volume).
#
# O Dockerfile NAO instala o CLI `sqlite3`: todo o trabalho com SQLite usa a
# API do Python (sqlite3.Connection.backup()), que e o caminho garantido.
# Nenhuma rota HTTP de backup e criada (autenticar um aluno nao o autoriza a
# copiar o banco inteiro).
#
# Uso (da raiz do worktree):
#   scripts/backup-db.sh --check-offline --project backuptest-123
#   scripts/backup-db.sh --mark-quiesced  --project backuptest-123
#   scripts/backup-db.sh --verify-gate     --project backuptest-123 --allow-migration
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR" || exit 2

BACKUP_DIR="${BACKUP_DIR:-$ROOT_DIR/backups}"
EVIDENCE_DIR="${EVIDENCE_DIR:-$ROOT_DIR/.omo/evidence/backup}"
DEFAULT_PROJECT="ingles-ia-local"
# Gate de disco: 25 GiB. A comparacao e feita em BYTES EXATOS
# (df -B1 --output=avail /) — o `df -BG` arredonda para cima e passaria
# com 24,9 GiB.
MIN_FREE_GIB="${MIN_FREE_GIB:-25}"
# Ganchos de teste (so para QA; sem eles o script le o disco real):
#   FREE_DISK_BYTES_OVERRIDE=<bytes>  simula o espaco livre (exatos).
FREE_DISK_BYTES_OVERRIDE="${FREE_DISK_BYTES_OVERRIDE:-}"

PROJECT=""
MODE=""
SNAPSHOT=""
ALLOW_MIGRATION=0
ALLOW_DEFAULT_PROJECT=0
CONFIRM_RESTORE=0
EXPECT_USER_VERSION="${EXPECT_USER_VERSION:-}"

VOLUME_REAL=""
VOLUME_LOGICO=""
MOUNTPOINT=""
DB_PATH_CONTAINER=""
DB_PATH_HOST=""
QUIESCE_ID=""
QUIESCE_TIMESTAMP=""
QUIESCE_GENERATION=""

log() { echo "[backup-db] $*"; }
err() { echo "[backup-db] ERRO: $*" >&2; }
die() { err "$*"; exit 1; }
usage() { sed -n '2,33p' "$0" | sed 's/^# \{0,1\}//'; }

# --------------------------------------------------------------------------
# Nucleo Python (SQLite consistente + digest logico deterministico).
# Vive num arquivo temporario criado no start e descartado no fim.
# --------------------------------------------------------------------------
HELPER_DIR="$(mktemp -d)"
HELPER="$HELPER_DIR/backup_helper.py"

purge_path() {
    python3 - "$@" <<'PYEOF'
import os, shutil, sys
for p in sys.argv[1:]:
    try:
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p, ignore_errors=True)
        else:
            os.unlink(p)
    except OSError:
        pass
PYEOF
}
trap 'purge_path "$HELPER_DIR"' EXIT

cat > "$HELPER" <<'PYEOF'
"""Nucleo SQLite do scripts/backup-db.sh.

Regras deste modulo:
  - a ORIGEM nunca e aberta: toda leitura passa por uma REPLICA temporaria
    (.db + -wal) onde o WAL e consolidado. Abrir a origem em mode=ro num
    banco em WAL cria um `-shm` no diretorio = escrita no volume;
  - o backup consistente usa a API do SQLite (sqlite3.Connection.backup()),
    nunca o CLI `sqlite3` (o Dockerfile nao instala o binario);
  - o digest logico cobre o CONTEUDO LOGICO COMPLETO (todas as tabelas, todas
    as colunas, NULL distinguivel de texto vazio) — count(*)+sum nao bastam
    (uma edicao de texto preserva contagem, soma e user_version).
"""
import hashlib
import json
import os
import shlex
import shutil
import sqlite3
import sys
import tempfile


def _q(name):
    return '"' + str(name).replace('"', '""') + '"'


def _encode(value):
    """Serializa um valor de coluna: NULL (0x00) != texto vazio (0x01T0:)."""
    if value is None:
        return b"\x00"
    if isinstance(value, bytes):
        return b"\x01B" + str(len(value)).encode() + b":" + value
    if isinstance(value, bool):
        return b"\x01I" + (b"1" if value else b"0")
    if isinstance(value, int):
        return b"\x01I" + str(value).encode()
    if isinstance(value, float):
        return b"\x01F" + repr(value).encode()
    if isinstance(value, str):
        raw = value.encode("utf-8", "surrogatepass")
        return b"\x01T" + str(len(raw)).encode() + b":" + raw
    return b"\x01X" + repr(value).encode()


def replica(src, workdir):
    """Copia .db + -wal para um dir temporario (WAL aplicado na copia).

    O `-shm` NAO e copiado: ele e um indice derivado e pode ficar stale
    (o SQLite o recria)."""
    os.makedirs(workdir, exist_ok=True)
    dst = os.path.join(workdir, os.path.basename(src))
    shutil.copyfile(src, dst)
    side = src + "-wal"
    if os.path.exists(side):
        shutil.copyfile(side, dst + "-wal")
    return dst


def logical_digest(conn):
    """Digest deterministico do conteudo logico completo (WAL ja aplicado)."""
    tables = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    per_table = {}
    for table in tables:
        quoted = _q(table)
        info = list(conn.execute("PRAGMA table_info(%s)" % quoted))
        cols = [r[1] for r in info]
        pk = [r[1] for r in sorted([r for r in info if r[5]], key=lambda r: r[5])]
        order = pk if pk else cols
        order_sql = ", ".join(_q(c) for c in order)
        th = hashlib.sha256()
        th.update(("TABLE " + table + "\n").encode("utf-8"))
        rows = 0
        for row in conn.execute("SELECT * FROM %s ORDER BY %s" % (quoted, order_sql)):
            rh = hashlib.sha256()
            for idx, value in enumerate(row):
                rh.update(b"\x1f" + cols[idx].encode("utf-8") + b"\x1e")
                rh.update(_encode(value))
            th.update(rh.digest())
            rows += 1
        per_table[table] = {"linhas": rows, "digest": th.hexdigest()}
    final = hashlib.sha256()
    for table in sorted(per_table):
        final.update(table.encode("utf-8") + b"\x00")
        final.update(per_table[table]["digest"].encode("ascii") + b"\x00")
    return final.hexdigest(), per_table


def describe_conn(conn):
    uv = int(conn.execute("PRAGMA user_version").fetchone()[0])
    integ = conn.execute("PRAGMA integrity_check").fetchone()[0]
    digest, per_table = logical_digest(conn)
    has_users = any(
        r[0] == "users"
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    )
    users = 0
    if has_users:
        users = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
    return {
        "user_version": uv,
        "integrity_check": integ,
        "digest_logico": digest,
        "tabelas": per_table,
        "linhas_total": sum(v["linhas"] for v in per_table.values()),
        "users": users,
    }


def describe(path):
    conn = sqlite3.connect(path)
    try:
        return describe_conn(conn)
    finally:
        conn.close()


def mtimes(db):
    """mtime em SEGUNDOS INTEIROS (o gate compara com `stat -c %Y`)."""
    out = {}
    for label, path in (("db", db), ("wal", db + "-wal"), ("shm", db + "-shm")):
        if os.path.exists(path):
            out[label] = int(os.path.getmtime(path))
    return out


def _write_json(path, payload):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


# --------------------------------------------------------------------- cmds
def cmd_resolve_target():
    """Entrada: JSON do `docker compose -p <proj> config --format json`.
    Saida: atribuicoes shell (VOLUME_REAL, DB_PATH_CONTAINER, ...)."""
    cfg = json.load(sys.stdin)
    volumes = cfg.get("volumes") or {}
    services = cfg.get("services") or {}
    app = services.get("app") or {}
    env = app.get("environment") or {}
    db_path = env.get("DB_PATH") or ""
    if not db_path:
        raise SystemExit("DB_PATH ausente no config renderizado do projeto")
    if not db_path.startswith("/"):
        raise SystemExit("DB_PATH do config precisa ser absoluto: %s" % db_path)
    mount_dir = os.path.dirname(db_path)
    mounts = [
        m
        for m in (app.get("volumes") or [])
        if m.get("type") == "volume" and m.get("target") == mount_dir
    ]
    if not mounts:
        raise SystemExit(
            "nenhum volume do compose monta em %s (chave nao resolve)" % mount_dir
        )
    if len(mounts) > 1:
        raise SystemExit("volume ambiguo para %s: %s" % (mount_dir, mounts))
    key = mounts[0].get("source")
    info = volumes.get(key) or {}
    real = info.get("name")
    if not real:
        raise SystemExit("nome real do volume nao derivavel do config (chave %s)" % key)
    rel = db_path[len(mount_dir):].lstrip("/")
    if not rel:
        raise SystemExit("DB_PATH aponta para o proprio diretorio do volume")
    out = {
        "VOLUME_REAL": real,
        "VOLUME_LOGICO": key,
        "DB_PATH_CONTAINER": db_path,
        "MOUNT_TARGET": mount_dir,
        "DB_REL": rel,
    }
    for name, value in out.items():
        print("%s=%s" % (name, shlex.quote(value)))


def cmd_target_json():
    print(
        json.dumps(
            {
                "projeto": os.environ.get("PROJECT", ""),
                "volume_real": os.environ.get("VOLUME_REAL", ""),
                "volume_logico": os.environ.get("VOLUME_LOGICO", ""),
                "mountpoint": os.environ.get("MOUNTPOINT", ""),
                "DB_PATH_alvo": os.environ.get("DB_PATH_CONTAINER", ""),
                "db_path_host": os.environ.get("DB_PATH_HOST", ""),
            },
            sort_keys=True,
        )
    )


def cmd_inspect(db):
    with tempfile.TemporaryDirectory() as td:
        info = describe(replica(db, td))
    info["mtimes"] = mtimes(db)
    print(json.dumps(info, sort_keys=True))


def cmd_verify(db):
    with tempfile.TemporaryDirectory() as td:
        info = describe(replica(db, td))
    info["mtimes"] = mtimes(db)
    print(json.dumps(info, sort_keys=True))


def cmd_snapshot(orig, dest):
    """Backup consistente do arquivo de origem (WAL aplicado, sem tocar na
    origem) + digests de origem e da copia."""
    if os.path.exists(dest):
        os.unlink(dest)
    with tempfile.TemporaryDirectory() as td:
        src_path = replica(orig, td)
        origem = describe(src_path)
        src_conn = sqlite3.connect(src_path)
        dest_conn = sqlite3.connect(dest)
        try:
            src_conn.backup(dest_conn)
        finally:
            dest_conn.close()
            src_conn.close()
    with tempfile.TemporaryDirectory() as td:
        copia = describe(replica(dest, td))
    print(
        json.dumps(
            {
                "origem": origem,
                "snapshot": copia,
                "mtime_origem": mtimes(orig),
                "caminho_snapshot": dest,
                "bytes": os.path.getsize(dest),
            },
            sort_keys=True,
        )
    )


def cmd_restore_prepare(snapshot, tmp):
    """Copia o snapshot para `tmp` (mesmo filesystem do alvo) e valida
    integrity_check + user_version ANTES de qualquer troca."""
    shutil.copyfile(snapshot, tmp)
    for suffix in ("-wal", "-shm"):
        side = snapshot + suffix
        if os.path.exists(side):
            shutil.copyfile(side, tmp + suffix)
    conn = sqlite3.connect(tmp)
    try:
        if conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal":
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        uv = int(conn.execute("PRAGMA user_version").fetchone()[0])
        integ = conn.execute("PRAGMA integrity_check").fetchone()[0]
        digest, per_table = logical_digest(conn)
    finally:
        conn.close()
    for suffix in ("-wal", "-shm"):
        path = tmp + suffix
        if os.path.exists(path):
            os.unlink(path)
    print(
        json.dumps(
            {
                "user_version": uv,
                "integrity_check": integ,
                "digest_logico": digest,
                "tabelas": per_table,
                "tmp": tmp,
            },
            sort_keys=True,
        )
    )


def cmd_restore_swap(tmp, db, stamp):
    """Swap atomico (os.replace) + sidecars do banco antigo removidos."""
    for suffix in ("-wal", "-shm"):
        old = db + suffix
        if os.path.exists(old):
            os.unlink(old)
    os.replace(tmp, db)
    fd = os.open(os.path.dirname(os.path.abspath(db)), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    print(json.dumps({"ok": True, "db": db, "stamp": stamp}, sort_keys=True))


def cmd_read_json(path, key):
    try:
        with open(path, encoding="utf-8") as fh:
            payload = json.load(fh)
    except (OSError, ValueError):
        print("")
        return
    value = payload.get(key, "")
    if isinstance(value, (dict, list)):
        print(json.dumps(value, sort_keys=True))
    elif value is None:
        print("")
    else:
        print(value)


def cmd_schema_version(path):
    try:
        src = open(path, encoding="utf-8").read()
    except OSError:
        print("")
        return
    for line in src.splitlines():
        if line.startswith("SCHEMA_USER_VERSION"):
            try:
                print(int(line.split("=")[1].split("#")[0].strip()))
            except (IndexError, ValueError):
                print("")
            return
    print("")


def cmd_write_quiesce(path):
    _write_json(
        path,
        {
            "projeto": os.environ.get("QUIESCE_PROJET", ""),
            "volume_real": os.environ.get("QUIESCE_VOLUME", ""),
            "DB_PATH_alvo": os.environ.get("QUIESCE_DB_PATH", ""),
            "user_version_origem": int(os.environ.get("QUIESCE_UV", "0") or 0),
            "timestamp": os.environ.get("QUIESCE_TIMESTAMP", ""),
            "operador": os.environ.get("QUIESCE_OPERADOR", ""),
            "geracao_quiesce": os.environ.get("QUIESCE_GENERATION", ""),
            "quiesce_id": os.environ.get("QUIESCE_ID", ""),
            "app_container_id": os.environ.get("QUIESCE_APP_CID", ""),
            "mtime_db": int(float(os.environ.get("QUIESCE_MTIME_DB", "0") or 0)),
            "mtimes": json.loads(os.environ.get("QUIESCE_MTIMES", "{}") or "{}"),
            "mtime_check": os.environ.get("QUIESCE_MTIME_CHECK", ""),
        },
    )
    print(path)


def cmd_write_meta(path):
    _write_json(
        path,
        {
            "projeto": os.environ.get("META_PROJET", ""),
            "volume_real": os.environ.get("META_VOLUME", ""),
            "DB_PATH_alvo": os.environ.get("META_DB_PATH", ""),
            "db_path_host": os.environ.get("META_DB_HOST", ""),
            "sha256": os.environ.get("META_SHA256", ""),
            "user_version_origem": int(os.environ.get("META_UV", "0") or 0),
            "mtime_origem": int(float(os.environ.get("META_MTIME", "0") or 0)),
            "digest_logico": os.environ.get("META_DIGEST", ""),
            "contagem_linhas": json.loads(os.environ.get("META_CONTAGENS", "{}") or "{}"),
            "quiesce_id": os.environ.get("META_QUIESCE_ID", ""),
            "quiesce_timestamp": os.environ.get("META_QUIESCE_TIMESTAMP", ""),
            "geracao_quiesce": os.environ.get("META_GENERATION", ""),
            "criado_em": os.environ.get("META_CRIADO_EM", ""),
            "arquivo": os.environ.get("META_ARQUIVO", ""),
            "origem": os.environ.get("META_ORIGEM", ""),
            "bytes": int(os.environ.get("META_BYTES", "0") or 0),
        },
    )
    print(path)


COMMANDS = {
    "resolve-target": lambda argv: cmd_resolve_target(),
    "target-json": lambda argv: cmd_target_json(),
    "inspect": lambda argv: cmd_inspect(argv[0]),
    "verify": lambda argv: cmd_verify(argv[0]),
    "snapshot": lambda argv: cmd_snapshot(argv[0], argv[1]),
    "restore-prepare": lambda argv: cmd_restore_prepare(argv[0], argv[1]),
    "restore-swap": lambda argv: cmd_restore_swap(argv[0], argv[1], argv[2]),
    "read-json": lambda argv: cmd_read_json(argv[0], argv[1]),
    "schema-version": lambda argv: cmd_schema_version(argv[0]),
    "write-quiesce": lambda argv: cmd_write_quiesce(argv[0]),
    "write-meta": lambda argv: cmd_write_meta(argv[0]),
}


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        sys.stderr.write("helper: comando invalido\n")
        return 2
    try:
        COMMANDS[sys.argv[1]](sys.argv[2:])
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 — o helper reporta e sai
        sys.stderr.write("helper: %s: %s\n" % (type(exc).__name__, exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
PYEOF

# --------------------------------------------------------------------------
# Argumentos
# --------------------------------------------------------------------------
while [ $# -gt 0 ]; do
    case "$1" in
        --check|--check-offline|--restore-drill|--restore-real|--mark-quiesced|--verify-gate|--resolve-target)
            if [ -n "$MODE" ]; then
                err "apenas um modo por execucao (ja ha --$MODE)"
                exit 2
            fi
            MODE="${1#--}"
            shift
            ;;
        --project)      PROJECT="${2:?--project precisa de um valor}"; shift 2 ;;
        --snapshot)     SNAPSHOT="${2:?--snapshot precisa de um caminho}"; shift 2 ;;
        --expect-user-version) EXPECT_USER_VERSION="${2:?--expect-user-version precisa de um valor}"; shift 2 ;;
        --allow-migration)     ALLOW_MIGRATION=1; shift ;;
        --allow-default-project) ALLOW_DEFAULT_PROJECT=1; shift ;;
        --confirm-restore)     CONFIRM_RESTORE=1; shift ;;
        -h|--help)      usage; exit 0 ;;
        *) err "argumento desconhecido: $1"; usage >&2; exit 2 ;;
    esac
done

[ -n "$MODE" ] || { err "informe um modo (--help)"; exit 2; }
[ -n "$PROJECT" ] || { err "--project <proj> e obrigatorio"; exit 2; }
if [ "$PROJECT" = "$DEFAULT_PROJECT" ] && [ "$ALLOW_DEFAULT_PROJECT" -ne 1 ]; then
    die "projeto padrao ($DEFAULT_PROJECT) exige --allow-default-project: o volume de producao so e lido com autorizacao explicita"
fi

COMPOSE_ENV=()
if [ ! -f "$ROOT_DIR/.env" ] && [ -f "$ROOT_DIR/.env.example" ]; then
    COMPOSE_ENV=(--env-file .env.example)
fi
compose() { docker compose -p "$PROJECT" "${COMPOSE_ENV[@]}" "$@"; }

now_iso() { date -u +%FT%TZ; }
operator() { printf '%s@%s' "${SUDO_USER:-${USER:-$(id -un)}}" "$(hostname)"; }
json_field() { # $1 = json, $2 = chave
    printf '%s' "$1" | python3 -c '
import json, sys
value = json.load(sys.stdin)[sys.argv[1]]
if isinstance(value, (dict, list)):
    print(json.dumps(value, sort_keys=True))
elif value is None:
    print("")
else:
    print(value)
' "$2"
}

# Versao corrente do schema no repo (app/db.py:SCHEMA_USER_VERSION).
SCHEMA_CURRENT="$(python3 "$HELPER" schema-version "$ROOT_DIR/app/db.py" 2>/dev/null || true)"
[ -n "$SCHEMA_CURRENT" ] || die "nao foi possivel ler SCHEMA_USER_VERSION de app/db.py"

# --------------------------------------------------------------------------
# Gate de disco — BYTES EXATOS (df -B1 --output=avail /)
# --------------------------------------------------------------------------
disk_avail_bytes() {
    if [ -n "$FREE_DISK_BYTES_OVERRIDE" ]; then
        printf '%s\n' "$FREE_DISK_BYTES_OVERRIDE"
        return 0
    fi
    df -B1 --output=avail / 2>/dev/null | awk 'NR==2 {print $1; exit}'
}

require_disk() {
    local avail req
    avail="$(disk_avail_bytes)"
    req=$(( MIN_FREE_GIB * 1024 * 1024 * 1024 ))
    if [ -z "$avail" ]; then
        die "gate de disco: nao foi possivel medir o espaco livre de /"
    fi
    if [ "$avail" -lt "$req" ]; then
        die "gate de disco: ${avail} bytes livres < ${req} bytes (${MIN_FREE_GIB} GiB) — sem espaco, nada e feito"
    fi
    log "gate de disco: ${avail} bytes livres >= ${req} bytes (${MIN_FREE_GIB} GiB)"
}

# --------------------------------------------------------------------------
# Resolucao do alvo pelo PROJETO Compose (nunca pelo nome logico `dados_db`)
# --------------------------------------------------------------------------
resolve_target() {
    local cfg resolved
    cfg="$(compose config --format json 2>/dev/null)" \
        || die "nao foi possivel renderizar o compose do projeto $PROJECT"
    resolved="$(printf '%s' "$cfg" | python3 "$HELPER" resolve-target)" \
        || die "nao foi possivel resolver o volume do projeto $PROJECT (chave de volume ambigua ou ausente)"
    eval "$resolved"
    MOUNTPOINT="$(docker volume inspect "$VOLUME_REAL" --format '{{ .Mountpoint }}' 2>/dev/null)" \
        || die "volume $VOLUME_REAL nao existe (projeto $PROJECT): nada a fazer"
    [ -n "$MOUNTPOINT" ] || die "volume $VOLUME_REAL sem mountpoint"
    DB_PATH_HOST="$MOUNTPOINT/$DB_REL"
    # (i) o DB_PATH efetivo tem de estar DENTRO do volume resolvido pelo projeto
    case "$DB_PATH_HOST" in
        "$MOUNTPOINT"/*) ;;
        *) die "DB_PATH efetivo ($DB_PATH_HOST) fora do volume resolvido ($MOUNTPOINT) — recusa" ;;
    esac
    case "$DB_PATH_CONTAINER" in
        "$MOUNT_TARGET"/*) ;;
        *) die "DB_PATH do config ($DB_PATH_CONTAINER) fora do mount target do volume ($MOUNT_TARGET) — recusa" ;;
    esac
    log "alvo: projeto=$PROJECT volume=$VOLUME_REAL (chave $VOLUME_LOGICO)"
    log "alvo: mountpoint=$MOUNTPOINT DB_PATH_alvo=$DB_PATH_CONTAINER"
}

target_json() {
    PROJECT="$PROJECT" VOLUME_REAL="$VOLUME_REAL" VOLUME_LOGICO="$VOLUME_LOGICO" \
    MOUNTPOINT="$MOUNTPOINT" DB_PATH_CONTAINER="$DB_PATH_CONTAINER" \
    DB_PATH_HOST="$DB_PATH_HOST" python3 "$HELPER" target-json
}

# --------------------------------------------------------------------------
# Estado do container `app` do projeto (leitura de metadados; o script
# NUNCA para, reinicia ou sobe nada)
# --------------------------------------------------------------------------
app_container_id() {
    docker ps -a \
        --filter "label=com.docker.compose.project=$PROJECT" \
        --filter "label=com.docker.compose.service=app" \
        --format '{{.ID}}' 2>/dev/null | head -n 1
}

app_is_running() {
    [ -n "$(docker ps \
        --filter "label=com.docker.compose.project=$PROJECT" \
        --filter "label=com.docker.compose.service=app" \
        --filter "status=running" \
        --format '{{.ID}}' 2>/dev/null)" ]
}

# geracao de parada: StartedAt + RestartCount + FinishedAt do container
# (identifica um reinicio posterior ao quiesce).
app_generation() {
    local cid
    cid="$(app_container_id)"
    if [ -z "$cid" ]; then
        printf 'ausente\n'
        return 0
    fi
    docker inspect --format '{{.State.StartedAt}}|{{.RestartCount}}|{{.State.FinishedAt}}' "$cid" 2>/dev/null \
        || printf 'desconhecido\n'
}

# --------------------------------------------------------------------------
# Marcador de quiesce
# --------------------------------------------------------------------------
marker_path() { printf '%s/quiesce-%s.json\n' "$EVIDENCE_DIR" "$PROJECT"; }
marker_field() { python3 "$HELPER" read-json "$1" "$2"; }

# Confere o quiesce vigente (marcador + mesma geracao de parada). Usado pelo
# --verify-gate e pelo --restore-real. Nao escreve nada.
require_quiesce_vigente() {
    local marker gen m_gen m_projet m_volume m_dbpath
    marker="$(marker_path)"
    [ -f "$marker" ] || die "quiesce nao vigente: nenhum marcador ($marker). Parar a app, por si so, nao produz artefato nenhum — use --mark-quiesced."
    if app_is_running; then
        die "quiesce nao vigente: o container 'app' do projeto $PROJECT esta DE PE (escritor ativo)"
    fi
    gen="$(app_generation)"
    [ "$gen" != "ausente" ] || die "quiesce nao vigente: o container 'app' do projeto $PROJECT nao existe — nao ha parada efetiva a atestar"
    m_gen="$(marker_field "$marker" geracao_quiesce)"
    [ -n "$m_gen" ] || die "marcador de quiesce invalido (sem geracao_quiesce): $marker"
    if [ "$m_gen" != "$gen" ]; then
        die "quiesce INVALIDADO: a geracao de parada do container mudou (marcador=$m_gen, atual=$gen) — o app foi reiniciado depois do quiesce; snapshot e marcador invalidados"
    fi
    m_projet="$(marker_field "$marker" projeto)"
    m_volume="$(marker_field "$marker" volume_real)"
    m_dbpath="$(marker_field "$marker" DB_PATH_alvo)"
    [ "$m_projet" = "$PROJECT" ] || die "marcador de quiesce de outro projeto ($m_projet != $PROJECT)"
    [ "$m_volume" = "$VOLUME_REAL" ] || die "marcador de quiesce de outro volume ($m_volume != $VOLUME_REAL)"
    [ "$m_dbpath" = "$DB_PATH_CONTAINER" ] || die "marcador de quiesce de outro DB_PATH ($m_dbpath != $DB_PATH_CONTAINER)"
    QUIESCE_ID="$(marker_field "$marker" quiesce_id)"
    QUIESCE_TIMESTAMP="$(marker_field "$marker" timestamp)"
    QUIESCE_GENERATION="$m_gen"
    log "quiesce vigente: geracao=$m_gen id=$QUIESCE_ID"
}

# id do marker vigente (vazio se nao houver marker vigente)
current_quiesce_id() {
    local marker m_gen gen
    marker="$(marker_path)"
    [ -f "$marker" ] || return 0
    m_gen="$(marker_field "$marker" geracao_quiesce)"
    gen="$(app_generation)"
    if [ -n "$m_gen" ] && [ "$m_gen" = "$gen" ] && [ "$gen" != "ausente" ]; then
        marker_field "$marker" quiesce_id
    fi
}

# --------------------------------------------------------------------------
# Snapshot (.db + .sha256 + .meta.json)
# --------------------------------------------------------------------------
latest_snapshot() {
    ls -1t "$BACKUP_DIR"/backup-*.db 2>/dev/null | head -n 1
}

sha256_of() { sha256sum "$1" 2>/dev/null | cut -d' ' -f1; }

write_sha256() { # $1 = snapshot, $2 = hash
    ( cd "$(dirname "$1")" && printf '%s  %s\n' "$2" "$(basename "$1")" > "$(basename "$1").sha256" )
}

verify_sha256() { # $1 = snapshot -> 0 se confere
    local sha_file
    sha_file="$1.sha256"
    [ -f "$sha_file" ] || { err "checksum ausente: $sha_file"; return 1; }
    ( cd "$(dirname "$1")" && sha256sum -c "$(basename "$sha_file")" --status ) 2>/dev/null
}

write_meta() { # $1=snapshot $2=hash $3=uv $4=mtime $5=digest $6=contagens
              # $7=quiesce_id $8=origem
    META_PROJET="$PROJECT" META_VOLUME="$VOLUME_REAL" \
    META_DB_PATH="$DB_PATH_CONTAINER" META_DB_HOST="$DB_PATH_HOST" \
    META_SHA256="$2" META_UV="$3" META_MTIME="$4" META_DIGEST="$5" \
    META_CONTAGENS="$6" META_QUIESCE_ID="$7" \
    META_QUIESCE_TIMESTAMP="$(marker_field "$(marker_path)" timestamp)" \
    META_GENERATION="$(app_generation)" META_CRIADO_EM="$(now_iso)" \
    META_ARQUIVO="$(basename "$1")" META_ORIGEM="$8" \
    META_BYTES="$(stat -c %s "$1" 2>/dev/null || echo 0)" \
    python3 "$HELPER" write-meta "$1.meta.json" >/dev/null
}

# user_version esperado do banco de ORIGEM (o gate de deploy migra de
# SCHEMA_CURRENT-1 para SCHEMA_CURRENT).
expected_origin_version() {
    if [ -n "$EXPECT_USER_VERSION" ]; then
        printf '%s\n' "$EXPECT_USER_VERSION"
    else
        printf '%s\n' "$(( SCHEMA_CURRENT - 1 ))"
    fi
}

# ==========================================================================
# --mark-quiesced
# ==========================================================================
mode_mark_quiesced() {
    resolve_target
    require_disk
    if app_is_running; then
        die "quiesce nao confirmado: o container 'app' do projeto $PROJECT esta DE PE. O script NUNCA para nada: pare a stack explicitamente e tente de novo."
    fi
    [ -f "$DB_PATH_HOST" ] || die "banco alvo ausente: $DB_PATH_HOST (volume vazio)"

    local info uv mt_db gen finished max_mt mt_check stamp quiesce_id marker expected
    expected="$(expected_origin_version)"
    info="$(python3 "$HELPER" inspect "$DB_PATH_HOST")" \
        || die "nao foi possivel ler o banco alvo: $DB_PATH_HOST"
    uv="$(json_field "$info" user_version)"
    mt_db="$(stat -c %Y "$DB_PATH_HOST" 2>/dev/null || echo 0)"

    # (iii) o user_version do DB alvo e o esperado
    [ "$uv" = "$expected" ] || die "user_version do banco alvo = $uv, esperado = $expected — quiesce nao confirmado (use --expect-user-version para declarar outro valor)"

    # (iv) o mtime do DB alvo e o mais recente (nada escreveu depois da parada)
    gen="$(app_generation)"
    [ "$gen" != "ausente" ] || die "quiesce nao confirmado: o container 'app' do projeto $PROJECT nao existe — nao ha parada efetiva a atestar"
    finished="$(printf '%s' "$gen" | cut -d'|' -f3)"
    max_mt="$(printf '%s' "$info" | python3 -c 'import json,sys;m=json.load(sys.stdin)["mtimes"];print(max(m.values()) if m else 0)')"
    if [ -z "$finished" ] || [ "$finished" = "0001-01-01T00:00:00Z" ]; then
        mt_check="sem_finished_at"
    else
        local finished_epoch
        finished_epoch="$(date -u -d "${finished%%.*}" +%s 2>/dev/null || echo 0)"
        if [ "$max_mt" -gt "$finished_epoch" ]; then
            die "quiesce nao confirmado: o DB alvo (ou sidecar) foi escrito DEPOIS da parada do app (mtime=$max_mt > finished_at=$finished_epoch) — ha escrita concorrente"
        fi
        mt_check="ok(mtime<=finished_at)"
    fi

    stamp="$(now_iso)"
    quiesce_id="$(printf '%s' "$PROJECT|$VOLUME_REAL|$gen|$stamp|$mt_db" | sha256sum | cut -d' ' -f1)"
    marker="$(marker_path)"
    mkdir -p "$EVIDENCE_DIR" || die "nao foi possivel criar $EVIDENCE_DIR"

    QUIESCE_PROJET="$PROJECT" QUIESCE_VOLUME="$VOLUME_REAL" \
    QUIESCE_DB_PATH="$DB_PATH_CONTAINER" QUIESCE_UV="$uv" \
    QUIESCE_TIMESTAMP="$stamp" QUIESCE_OPERADOR="$(operator)" \
    QUIESCE_GENERATION="$gen" QUIESCE_ID="$quiesce_id" \
    QUIESCE_APP_CID="$(app_container_id)" QUIESCE_MTIME_DB="$mt_db" \
    QUIESCE_MTIMES="$(json_field "$info" mtimes)" \
    QUIESCE_MTIME_CHECK="$mt_check" \
    python3 "$HELPER" write-quiesce "$marker" >/dev/null \
        || die "falha ao gravar o marcador de quiesce"

    log "quiesce marcado: $marker"
    log "quiesce: projeto=$PROJECT volume=$VOLUME_REAL user_version=$uv geracao=$gen id=$quiesce_id"
    log "quiesce: mtime_check=$mt_check"
}

# ==========================================================================
# --check-offline (snapshot do gate: app parada, volume resolvido pelo projeto)
# ==========================================================================
mode_check_offline() {
    resolve_target
    require_disk
    if app_is_running; then
        die "caminho offline exige a app PARADA (o container 'app' do projeto $PROJECT esta DE PE). Use --check para o backup rotineiro com a app no ar."
    fi
    [ -f "$DB_PATH_HOST" ] || die "banco alvo ausente: $DB_PATH_HOST (volume vazio) — nada a copiar"

    mkdir -p "$BACKUP_DIR" || die "nao foi possivel criar $BACKUP_DIR"
    local ts out snap info uv digest counts integrity qid
    ts="$(date +%Y%m%d%H%M%S)"
    out="$BACKUP_DIR/backup-$ts.db"
    snap="$(python3 "$HELPER" snapshot "$DB_PATH_HOST" "$out")" \
        || die "falha no backup consistente do banco alvo"
    info="$(json_field "$snap" origem)"
    uv="$(json_field "$info" user_version)"
    digest="$(json_field "$info" digest_logico)"
    counts="$(json_field "$info" tabelas)"
    integrity="$(json_field "$snap" snapshot | python3 -c 'import json,sys;print(json.load(sys.stdin)["integrity_check"])')"
    [ "$integrity" = "ok" ] || die "integrity_check do snapshot = $integrity (esperado 'ok')"

    qid="$(current_quiesce_id)"
    if [ -z "$qid" ]; then
        log "aviso: nao ha quiesce vigente — este snapshot NAO satisfaz o gate de deploy (o --verify-gate vai recusar)"
    fi

    local hash
    hash="$(sha256_of "$out")"
    [ -n "$hash" ] || die "falha ao calcular o sha256 do snapshot"
    write_sha256 "$out" "$hash"
    write_meta "$out" "$hash" "$uv" "$(stat -c %Y "$DB_PATH_HOST" 2>/dev/null || echo 0)" \
        "$digest" "$counts" "$qid" "check-offline"

    log "snapshot offline: $out"
    log "integrity_check=$integrity user_version_origem=$uv digest_logico=$digest"
    log "sha256: $hash"
    log "sha256_file: $out.sha256"
    log "meta: $out.meta.json"
    log "quiesce de referencia: ${qid:-<nenhum>}"
}

# ==========================================================================
# --check (backup online: app rodando, sqlite3.Connection.backup() no container)
# ==========================================================================
mode_check() {
    resolve_target
    require_disk
    if ! app_is_running; then
        die "app parado: suba a stack explicitamente (o script NUNCA sobe nada — subir a stack implicitamente migraria o app.db no startup) ou use o caminho offline (--check-offline) com a app parada."
    fi
    mkdir -p "$BACKUP_DIR" || die "nao foi possivel criar $BACKUP_DIR"
    local ts out tmp container_tmp
    ts="$(date +%Y%m%d%H%M%S)"
    out="$BACKUP_DIR/backup-$ts.db"
    tmp="$BACKUP_DIR/.download-$ts.db"
    # O backup temporario vive no /tmp EFEMERO do container (nao no volume
    # dados_db): o volume do alvo nao e tocado por este modo.
    container_tmp="/tmp/backup-$ts.db"

    # Backup consistente DENTRO do container (API do SQLite; o CLI sqlite3
    # nao existe na imagem).
    if ! compose exec -T app python3 -c '
import os, sqlite3, sys
src = os.environ.get("DB_PATH") or "/data/db/app.db"
dest = sys.argv[1]
s = sqlite3.connect("file:%s?mode=ro" % src, uri=True)
d = sqlite3.connect(dest)
try:
    s.backup(d)
finally:
    d.close(); s.close()
' "$container_tmp"; then
        die "falha no backup online (sqlite3.Connection.backup()) dentro do container"
    fi
    if ! compose exec -T app cat "$container_tmp" > "$tmp" 2>/dev/null; then
        purge_path "$tmp"
        die "falha ao copiar o backup do container para $BACKUP_DIR"
    fi
    compose exec -T app python3 -c '
import os, sys
p = sys.argv[1]
if os.path.exists(p):
    os.unlink(p)
' "$container_tmp" >/dev/null 2>&1 || true
    if [ ! -s "$tmp" ]; then
        purge_path "$tmp"
        die "backup online veio vazio — abortando"
    fi
    mv "$tmp" "$out"

    local info integrity hash
    info="$(python3 "$HELPER" verify "$out")" || die "falha ao verificar o backup"
    integrity="$(json_field "$info" integrity_check)"
    [ "$integrity" = "ok" ] || die "integrity_check do backup = $integrity (esperado 'ok')"
    hash="$(sha256_of "$out")"
    write_sha256 "$out" "$hash"
    write_meta "$out" "$hash" \
        "$(json_field "$info" user_version)" \
        "$(stat -c %Y "$out" 2>/dev/null || echo 0)" \
        "$(json_field "$info" digest_logico)" \
        "$(json_field "$info" tabelas)" \
        "" "check-online"

    log "backup online: $out"
    log "integrity_check=$integrity"
    log "sha256: $hash"
    log "sha256_file: $out.sha256"
}

# ==========================================================================
# --restore-drill (ensaio em COPIA — nunca escreve no volume real)
# ==========================================================================
mode_restore_drill() {
    resolve_target
    require_disk
    local snap="${SNAPSHOT:-$(latest_snapshot)}"
    [ -n "$snap" ] && [ -f "$snap" ] || die "nenhum snapshot encontrado (use --snapshot <arquivo>)"
    verify_sha256 "$snap" || die "checksum do snapshot nao confere: $snap"
    local work info integrity snap_users snap_digest meta m_digest m_users orig_users
    work="$(mktemp -d)"
    cp "$snap" "$work/restore.db" || die "falha ao copiar o snapshot para o ensaio"
    info="$(python3 "$HELPER" verify "$work/restore.db")" || die "falha ao abrir a copia do ensaio"
    integrity="$(json_field "$info" integrity_check)"
    snap_users="$(json_field "$info" users)"
    snap_digest="$(json_field "$info" digest_logico)"
    [ "$integrity" = "ok" ] || die "integrity_check do ensaio = $integrity"

    # O ensaio compara a COPIA com a ORIGEM DE ORIGEM (a que estava no
    # volume quando o snapshot foi tirado, registrada no .meta.json) — nao
    # com o estado atual do volume (que pode ter advanced legitimamente
    # desde o backup).
    meta="$snap.meta.json"
    m_digest=""
    m_users=""
    if [ -f "$meta" ]; then
        m_digest="$(marker_field "$meta" digest_logico)"
        m_users="$(python3 "$HELPER" read-json "$meta" contagem_linhas | python3 -c '
import json, sys
raw = sys.stdin.read().strip()
data = json.loads(raw) if raw else {}
print((data.get("users") or {}).get("linhas", ""))
')"
    fi
    orig_users="$snap_users"
    if [ -n "$m_users" ]; then
        orig_users="$m_users"
    elif [ -f "$DB_PATH_HOST" ]; then
        local oinfo
        oinfo="$(python3 "$HELPER" inspect "$DB_PATH_HOST")" || oinfo=""
        if [ -n "$oinfo" ]; then
            orig_users="$(json_field "$oinfo" users)"
        fi
    fi

    if [ -n "$m_digest" ]; then
        [ "$snap_digest" = "$m_digest" ] \
            || die "ensaio de restore DIVERGE: o digest logico da copia ($snap_digest) != o da origem de origem ($m_digest)"
        log "ensaio de restore (em COPIA): $snap"
        log "integrity_check=$integrity"
        log "COUNT(*) FROM users: backup=$snap_users original=$orig_users"
        log "digest logico: copia=$snap_digest original=$m_digest (iguais)"
    else
        log "ensaio de restore (em COPIA): $snap"
        log "integrity_check=$integrity"
        log "COUNT(*) FROM users: backup=$snap_users original=$orig_users"
        if [ "$snap_users" != "$orig_users" ]; then
            die "ensaio de restore DIVERGE: users no backup=$snap_users, no original=$orig_users"
        fi
    fi
    purge_path "$work"
    log "ensaio OK: o backup e restauravel (nada foi escrito no volume real)"
}

# ==========================================================================
# --verify-gate (produtor da decisao de migrar; nao sobe nada)
# ==========================================================================
mode_verify_gate() {
    resolve_target
    require_disk
    require_quiesce_vigente

    local snap meta sha_file
    snap="${SNAPSHOT:-$(latest_snapshot)}"
    [ -n "$snap" ] && [ -f "$snap" ] || die "nenhum snapshot encontrado em $BACKUP_DIR (use --snapshot <arquivo>)"
    meta="$snap.meta.json"
    sha_file="$snap.sha256"
    [ -f "$sha_file" ] || die "checksum ausente: $sha_file"
    [ -f "$meta" ] || die "metadado ausente: $meta (o snapshot nao esta vinculado a origem nenhuma)"

    # (iii) checksum da copia
    verify_sha256 "$snap" || die "checksum do snapshot nao confere com $sha_file"

    local m_sha m_projet m_volume m_dbpath m_quiesce m_uv m_digest m_mtime
    m_sha="$(marker_field "$meta" sha256)"
    m_projet="$(marker_field "$meta" projeto)"
    m_volume="$(marker_field "$meta" volume_real)"
    m_dbpath="$(marker_field "$meta" DB_PATH_alvo)"
    m_quiesce="$(marker_field "$meta" quiesce_id)"
    m_uv="$(marker_field "$meta" user_version_origem)"
    m_digest="$(marker_field "$meta" digest_logico)"
    m_mtime="$(marker_field "$meta" mtime_origem)"

    # (iii2) metadado ausente ou com hash inconsistente com a copia -> recusa
    local real_sha
    real_sha="$(sha256_of "$snap")"
    [ "$m_sha" = "$real_sha" ] || die "metadado inconsistente: sha256 do .meta.json ($m_sha) != sha256 da copia ($real_sha)"

    # (vi) o .meta.json declara projeto/volume/DB_PATH diferentes do destino
    [ "$m_projet" = "$PROJECT" ] || die "snapshot de outro projeto (meta=$m_projet, destino=$PROJECT) — recusa (o sha256 prova a integridade da copia, nao a pertencia ao destino)"
    [ "$m_volume" = "$VOLUME_REAL" ] || die "snapshot de outro volume (meta=$m_volume, destino=$VOLUME_REAL) — recusa"
    [ "$m_dbpath" = "$DB_PATH_CONTAINER" ] || die "snapshot de outro DB_PATH (meta=$m_dbpath, destino=$DB_PATH_CONTAINER) — recusa"

    # (ii) o snapshot tem de referenciar o quiesce VIGENTE
    [ -n "$m_quiesce" ] || die "snapshot sem quiesce de referencia (foi tirado antes do quiesce) — recusa"
    [ "$m_quiesce" = "$QUIESCE_ID" ] || die "snapshot de um quiesce ANTERIOR (meta=$m_quiesce, vigente=$QUIESCE_ID) — recusa"

    # (iii2) reconfirma a ORIGEM: user_version + digest + contagem
    [ -f "$DB_PATH_HOST" ] || die "banco alvo ausente: $DB_PATH_HOST"
    local oinfo o_uv o_digest o_counts o_mtime
    oinfo="$(python3 "$HELPER" inspect "$DB_PATH_HOST")" || die "nao foi possivel ler a origem: $DB_PATH_HOST"
    o_uv="$(json_field "$oinfo" user_version)"
    o_digest="$(json_field "$oinfo" digest_logico)"
    o_counts="$(json_field "$oinfo" tabelas)"
    o_mtime="$(stat -c %Y "$DB_PATH_HOST" 2>/dev/null || echo 0)"
    [ "$o_uv" = "$m_uv" ] || die "a origem mudou depois do snapshot (user_version origem=$o_uv, snapshot=$m_uv) — recusa"
    [ "$o_digest" = "$m_digest" ] || die "a origem mudou depois do snapshot: digest logico divergente (origem=$o_digest, snapshot=$m_digest) — recusa (o sha256 sozinho nao detectaria isto)"
    if [ -n "$m_mtime" ] && [ "$o_mtime" != "$m_mtime" ]; then
        log "aviso: mtime da origem mudou ($m_mtime -> $o_mtime) sem mudanca de conteudo logico"
    fi

    # (v) o digest da PROPRIA copia (WAL aplicado, em copia temporaria)
    local sinfo snap_digest snap_counts
    sinfo="$(python3 "$HELPER" verify "$snap")" || die "falha ao verificar a copia do snapshot"
    snap_digest="$(json_field "$sinfo" digest_logico)"
    snap_counts="$(json_field "$sinfo" tabelas)"
    [ "$snap_digest" = "$m_digest" ] || die "digest do conteudo logico da propria copia diverge do da origem vigente (copia=$snap_digest, origem=$m_digest) — recusa"
    [ "$snap_counts" = "$o_counts" ] || die "a copia nao e a imagem do conteudo logico da origem — recusa"

    # (iv) autorizacao explicita
    if [ "$ALLOW_MIGRATION" -ne 1 ]; then
        die "falta a autorizacao explicita: use --verify-gate --project $PROJECT --allow-migration (o gate e a pre-condicao do unico caminho de deploy)"
    fi

    log "GATE PASS: projeto=$PROJECT volume=$VOLUME_REAL"
    log "GATE PASS: user_version=$o_uv digest_logico=$o_digest quiesce=$QUIESCE_ID"
    log "GATE PASS: snapshot=$snap sha256=$real_sha"
    log "GATE PASS: caminho autorizado -- a migracao pode ser executada (--allow-migration)"
    log "GATE PASS: origem nao foi alterada (user_version segue $o_uv)"
}

# ==========================================================================
# --restore-real (a unica operacao que escreve no volume; DUAS autorizacoes)
# ==========================================================================
mode_restore_real() {
    # As DUAS autorizacoes sao conferidas ANTES de qualquer interacao com o
    # Docker e antes de qualquer escrita no volume.
    if [ "${ALLOW_RESTORE:-0}" != "1" ]; then
        die "restauracao real exige ALLOW_RESTORE=1 no ambiente (autorizacao 1 de 2) — nada foi escrito"
    fi
    if [ "$CONFIRM_RESTORE" -ne 1 ]; then
        die "restauracao real exige --confirm-restore (autorizacao 2 de 2) — nada foi escrito"
    fi
    resolve_target
    require_quiesce_vigente

    local snap meta
    [ -n "$SNAPSHOT" ] || die "--restore-real exige --snapshot <arquivo>"
    snap="$SNAPSHOT"
    [ -f "$snap" ] || die "snapshot inexistente: $snap"
    meta="$snap.meta.json"
    [ -f "$meta" ] || die "metadado ausente: $meta"
    verify_sha256 "$snap" || die "checksum do snapshot nao confere: $snap.sha256"

    local m_projet m_volume m_dbpath m_uv
    m_projet="$(marker_field "$meta" projeto)"
    m_volume="$(marker_field "$meta" volume_real)"
    m_dbpath="$(marker_field "$meta" DB_PATH_alvo)"
    m_uv="$(marker_field "$meta" user_version_origem)"
    [ "$m_projet" = "$PROJECT" ] || die "snapshot de outro projeto (meta=$m_projet, destino=$PROJECT) — recusa (nada foi escrito)"
    [ "$m_volume" = "$VOLUME_REAL" ] || die "snapshot de outro volume (meta=$m_volume, destino=$VOLUME_REAL) — recusa (nada foi escrito)"
    [ "$m_dbpath" = "$DB_PATH_CONTAINER" ] || die "snapshot de outro DB_PATH (meta=$m_dbpath, destino=$DB_PATH_CONTAINER) — recusa (nada foi escrito)"

    local prep snap_uv snap_integrity snap_digest
    prep="$(python3 "$HELPER" restore-prepare "$snap" "$DB_PATH_HOST.restore.tmp")" \
        || die "falha ao preparar o conteudo do snapshot (nada foi escrito)"
    snap_uv="$(json_field "$prep" user_version)"
    snap_integrity="$(json_field "$prep" integrity_check)"
    snap_digest="$(json_field "$prep" digest_logico)"
    [ "$snap_integrity" = "ok" ] || die "integrity_check do snapshot = $snap_integrity — nada foi escrito"
    [ "$snap_uv" = "$m_uv" ] || die "user_version do snapshot ($snap_uv) != o do metadado ($m_uv) — nada foi escrito"
    if [ -n "$EXPECT_USER_VERSION" ]; then
        [ "$snap_uv" = "$EXPECT_USER_VERSION" ] || die "user_version do snapshot ($snap_uv) != o esperado ($EXPECT_USER_VERSION) — nada foi escrito"
    fi

    local stamp
    stamp="$(date +%Y%m%d%H%M%S)"
    python3 "$HELPER" restore-swap "$DB_PATH_HOST.restore.tmp" "$DB_PATH_HOST" "$stamp" \
        || die "falha no swap atomico (o banco alvo permanece como estava)"

    local post post_uv post_integrity post_digest
    post="$(python3 "$HELPER" verify "$DB_PATH_HOST")" || die "banco restaurado nao pode ser lido"
    post_uv="$(json_field "$post" user_version)"
    post_integrity="$(json_field "$post" integrity_check)"
    post_digest="$(json_field "$post" digest_logico)"
    [ "$post_uv" = "$snap_uv" ] || die "pos-restauracao: user_version=$post_uv != $snap_uv"
    [ "$post_integrity" = "ok" ] || die "pos-restauracao: integrity_check=$post_integrity"
    [ "$post_digest" = "$snap_digest" ] || die "pos-restauracao: conteudo logico divergente do snapshot"

    log "restauracao real concluida: $DB_PATH_HOST"
    log "restauracao: user_version=$post_uv integrity_check=$post_integrity digest_logico=$post_digest"
    log "restauracao: sidecars -wal/-shm do banco substituido foram removidos"
}

# ==========================================================================
# --resolve-target (diagnostico)
# ==========================================================================
mode_resolve_target() {
    resolve_target
    target_json
}

case "$MODE" in
    mark-quiesced) mode_mark_quiesced ;;
    check-offline)  mode_check_offline ;;
    check)          mode_check ;;
    restore-drill)  mode_restore_drill ;;
    verify-gate)    mode_verify_gate ;;
    restore-real)   mode_restore_real ;;
    resolve-target) mode_resolve_target ;;
    *) err "modo desconhecido: $MODE"; exit 2 ;;
esac
