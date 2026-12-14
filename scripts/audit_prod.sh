#!/usr/bin/env bash
# audit_prod.sh — auditoria de nao-impacto em producao (Todo 11, IS-9/IS-10)
# + gate de deploy da migracao v10 (todo 12, item e2).
#
# DOIS MODOS:
#
#   --read-only   Snapshot/probe ESTATICO. NAO executa NENHUMA operacao de
#                 Compose (up/stop/down/exec) e NAO depende da stack de pe:
#                   - com a stack DE PE: faz o probe completo (/health, bind,
#                     rotas) e compara antes/depois;
#                   - com a stack PARADA: nao faz probe de /health, reporta o
#                     estado observavel no host (containers, mounts, volumes,
#                     config renderizada, tamanho do .db, PRAGMA
#                     integrity_check em COPIA de leitura) e marca como
#                     `SKIPPED (stack parada)` o que exige a app no ar.
#                 Exit 0 nos DOIS estados. O que se verifica e que ele NAO
#                 executa up/stop/down/exec — nao que a stack esteja no ar.
#
#   (padrao)      Faz as MESMAS checagens estaticas do --read-only e depois
#                 resolve o PROJETO explicitamente (--project <proj>;
#                 --allow-default-project obrigatorio para o projeto padrao).
#                 So executa `compose up -d` se o `user_version` do DB_PATH
#                 resolvido pelo MESMO mecanismo do --verify-gate do
#                 scripts/backup-db.sh JA for o da versao corrente (a
#                 migracao ja aconteceu). Em v9 ele RECUSA: nao sobe, nao
#                 migra, e aponta o UNICO caminho do runbook.
#
#                 Um marcador de gate antigo NAO e autorizacao reutilizavel:
#                 o `compose up` do projeto padrao executa db.init_db() no
#                 startup (app/main.py:83) = QUALQUER `up` do projeto padrao
#                 E uma migracao. Da v10 em diante o unico caminho de deploy
#                 e: --mark-quiesced -> snapshot -> --verify-gate
#                 --allow-migration -> up.
#
# AUDITORIA (o que ela prova, nos dois modos):
#   - `ss -tln` ............ portas de producao 3000/443/80/8000 devem estar
#                            IDENTICAS antes/depois; a porta do app deve
#                            ouvir SOMENTE no bind esperado
#                            ${BIND_ADDR:-127.0.0.1} (lido do config
#                            renderizado do projeto)
#   - `docker ps --format '{{.Names}} {{.Ports}}'`
#                          containers de outros projetos (nome+portas) NAO
#                            podem mudar; nenhum mapeamento alem do compose:
#                            so o app publica ${BIND}:${APP_PORT}->3100 e o
#                            llm NAO publica porta nenhuma (so expose interno)
#   - `df -h /` ............ espaco livre >= 25 GiB (gate de disco, lido em
#                            BYTES EXATOS: df -B1 --output=avail /)
#   - sha256 de compose.yaml + docs/*.md registrados nos dois snapshots
#
# NUNCA: remocao de volume pelo compose (a flag que apaga volumes junto com
# o container e proibida no ambiente — no projeto padrao destruiria o volume
# dados_db), nunca limpeza global de imagens/volumes do Docker, nunca toque
# em nginx/WAHA/portas 3000/443/80/8000.
#
# Uso: ./scripts/audit_prod.sh [--read-only] [--project <proj>]
#                              [--allow-default-project] [--out <arquivo>]
# Exit: 0 = auditoria ok (nos dois estados, no --read-only);
#       1 = alguma checagem falhou (ou o gate recusou o `up`);
#       2 = erro de infra / uso invalido.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR" || exit 2

OUT=".omo/evidence/prod-audit.json"
READ_ONLY=0
ALLOW_DEFAULT_PROJECT=0
PROJECT=""
DEFAULT_PROJECT="ingles-ia-local"
PROD_PORTS="3000 443 80 8000"
REQUIRED_DISK_GIB=25

usage() {
    sed -n '2,45p' "$0" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT="${2:?--out precisa de um caminho}"; shift 2 ;;
    --read-only) READ_ONLY=1; shift ;;
    --project) PROJECT="${2:?--project precisa de um valor}"; shift 2 ;;
    --allow-default-project) ALLOW_DEFAULT_PROJECT=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "argumento desconhecido: $1" >&2; exit 2 ;;
  esac
done
case "$OUT" in
  /*) ;;
  *) OUT="$ROOT_DIR/$OUT" ;;
esac

[ -n "$PROJECT" ] || PROJECT="$DEFAULT_PROJECT"

# --- helpers -----------------------------------------------------------------
log() { echo "[audit_prod] $*"; }

# --- bind/porta esperados: env do operador > .env > .env.example > default
expected_from_files() { # $1 = nome da variavel
    local v=""
    if [ -n "${!1:-}" ]; then echo "${!1}"; return; fi
    local f
    for f in .env .env.example; do
        if [ -f "$f" ]; then
            v="$(grep -E "^$1=" "$f" | tail -n 1 | cut -d= -f2- | tr -d '\r' || true)"
            if [ -n "$v" ]; then echo "$v"; return; fi
        fi
    done
    return 1
}

COMPOSE_ENV=()
if [ ! -f .env ] && [ -f .env.example ]; then
    COMPOSE_ENV=(--env-file .env.example)
fi
# Todo o `docker compose` deste script passa por aqui: SEMPRE com `-p`.
compose() { docker compose -p "$PROJECT" "${COMPOSE_ENV[@]}" "$@"; }

# --- resolucao do alvo pelo PROJETO (o MESMO mecanismo do --verify-gate) -----
# config renderizado -> chave logica `dados_db` -> NOME REAL -> mountpoint.
HELPER_DIR="$(mktemp -d)"
HELPER="$HELPER_DIR/audit_helper.py"
cleanup() { python3 - "$HELPER_DIR" <<'PYEOF' 2>/dev/null
import shutil, sys
shutil.rmtree(sys.argv[1], ignore_errors=True)
PYEOF
}
trap cleanup EXIT

cat > "$HELPER" <<'PYEOF'
"""Resolucao do alvo do projeto + leitura do user_version (audit_prod.sh)."""
import json
import os
import shutil
import sqlite3
import sys
import tempfile


def resolve(cfg):
    volumes = cfg.get("volumes") or {}
    app = (cfg.get("services") or {}).get("app") or {}
    env = app.get("environment") or {}
    db_path = env.get("DB_PATH") or ""
    ports = app.get("ports") or []
    out = {"db_path": db_path, "volume_real": "", "mountpoint": "", "db_path_host": ""}
    if ports:
        first = ports[0]
        out["bind"] = first.get("host_ip") or ""
        out["port"] = str(first.get("published") or "")
    if db_path and db_path.startswith("/"):
        mount_dir = os.path.dirname(db_path)
        mounts = [
            m
            for m in (app.get("volumes") or [])
            if m.get("type") == "volume" and m.get("target") == mount_dir
        ]
        if len(mounts) == 1:
            key = mounts[0].get("source")
            info = volumes.get(key) or {}
            out["volume_logico"] = key
            out["volume_real"] = info.get("name") or ""
            rel = db_path[len(mount_dir):].lstrip("/")
            out["db_rel"] = rel
    return out


def read_db(path):
    """Le o .db numa COPIA temporaria (a origem nunca e aberta: em WAL o
    modo=ro cria um -shm no volume = escrita)."""
    info = {
        "existe": os.path.exists(path),
        "bytes": 0,
        "user_version": None,
        "integrity_check": None,
    }
    if not info["existe"]:
        return info
    info["bytes"] = os.path.getsize(path)
    with tempfile.TemporaryDirectory() as td:
        dst = os.path.join(td, "db.sqlite")
        shutil.copyfile(path, dst)
        wal = path + "-wal"
        if os.path.exists(wal):
            shutil.copyfile(wal, dst + "-wal")
        conn = sqlite3.connect(dst)
        try:
            info["user_version"] = int(conn.execute("PRAGMA user_version").fetchone()[0])
            info["integrity_check"] = conn.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            conn.close()
    return info


def main():
    cmd = sys.argv[1]
    if cmd == "resolve":
        cfg = json.load(sys.stdin)
        print(json.dumps(resolve(cfg), sort_keys=True))
    elif cmd == "read-db":
        print(json.dumps(read_db(sys.argv[2]), sort_keys=True))
    elif cmd == "schema-version":
        # versao corrente do schema = app/db.py:SCHEMA_USER_VERSION
        try:
            src = open(sys.argv[2], encoding="utf-8").read()
        except OSError:
            src = ""
        version = None
        for line in src.splitlines():
            if line.startswith("SCHEMA_USER_VERSION"):
                try:
                    version = int(line.split("=")[1].split("#")[0].strip())
                except (IndexError, ValueError):
                    version = None
                break
        print("" if version is None else version)
    else:
        raise SystemExit("comando invalido: %s" % cmd)


main()
PYEOF

TARGET_JSON="$HELPER_DIR/target.json"
resolve_target() {
    local cfg
    cfg="$(compose config --format json 2>/dev/null)" \
        || die 2 "nao foi possivel renderizar o compose do projeto $PROJECT"
    printf '%s' "$cfg" | python3 "$HELPER" resolve > "$TARGET_JSON" \
        || die 2 "nao foi possivel resolver o alvo do projeto $PROJECT"
    VOLUME_REAL="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("volume_real",""))' "$TARGET_JSON")"
    MOUNTPOINT=""
    DB_PATH_HOST=""
    if [ -n "$VOLUME_REAL" ]; then
        MOUNTPOINT="$(docker volume inspect "$VOLUME_REAL" --format '{{ .Mountpoint }}' 2>/dev/null || true)"
        DB_REL="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("db_rel",""))' "$TARGET_JSON")"
        [ -n "$DB_REL" ] && [ -n "$MOUNTPOINT" ] && DB_PATH_HOST="$MOUNTPOINT/$DB_REL"
    fi
    DB_PATH_CONTAINER="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("db_path",""))' "$TARGET_JSON")"
    RENDERED_BIND="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("bind",""))' "$TARGET_JSON")"
    RENDERED_PORT="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("port",""))' "$TARGET_JSON")"
}

die() { # $1 = rc, $2 = mensagem
    echo "[audit_prod] ERRO: $2" >&2
    exit "$1"
}

EXPECTED_BIND="$(expected_from_files BIND_ADDR || echo 127.0.0.1)"
EXPECTED_PORT="$(expected_from_files APP_PORT || echo 3100)"
resolve_target
# O bind/porta esperados vem do config RENDERIZADO do projeto (a mesma
# fonte do --verify-gate): o padrao so e usado se o config nao disser.
[ -n "$RENDERED_BIND" ] && EXPECTED_BIND="$RENDERED_BIND"
[ -n "$RENDERED_PORT" ] && EXPECTED_PORT="$RENDERED_PORT"
export EXPECTED_BIND EXPECTED_PORT
PROBE_HOST="$EXPECTED_BIND"
case "$PROBE_HOST" in 0.0.0.0|::|"") PROBE_HOST="127.0.0.1" ;; esac

SCHEMA_CURRENT="$(python3 "$HELPER" schema-version "$ROOT_DIR/app/db.py" 2>/dev/null || true)"

# --- snapshot estatico (host inteiro, sem Compose) ---------------------------
SNAPDIR="$(mktemp -d)"
export SNAPDIR
cleanup() {
    python3 - "$SNAPDIR" "$HELPER_DIR" <<'PYEOF' 2>/dev/null
import shutil, sys
for p in sys.argv[1:]:
    shutil.rmtree(p, ignore_errors=True)
PYEOF
}
trap cleanup EXIT

snapshot() { # $1 = rotulo (before|after)
    local dir="$SNAPDIR/$1"
    mkdir -p "$dir"
    date -u +%FT%TZ > "$dir/captured_at.txt"
    ss -tln > "$dir/ss_tln.txt" 2>/dev/null || true
    docker ps --format '{{.Names}} {{.Ports}}' > "$dir/docker_ps.txt" 2>/dev/null || true
    docker ps -a --format '{{.Names}} {{.Status}}' > "$dir/docker_ps_all.txt" 2>/dev/null || true
    df -h / > "$dir/df_h.txt" 2>/dev/null || true
    df -B1 --output=avail / > "$dir/df_avail_bytes.txt" 2>/dev/null || true
    (sha256sum compose.yaml docs/*.md) > "$dir/sha256.txt" 2>/dev/null || true
    if [ -n "$DB_PATH_HOST" ] && [ -f "$DB_PATH_HOST" ]; then
        python3 "$HELPER" read-db "$DB_PATH_HOST" > "$dir/db.json" 2>/dev/null || echo '{}' > "$dir/db.json"
    else
        echo '{}' > "$dir/db.json"
    fi
}

# A stack do projeto esta de pe?
stack_up() {
    [ -n "$(docker ps \
        --filter "label=com.docker.compose.project=$PROJECT" \
        --filter "label=com.docker.compose.service=app" \
        --filter "status=running" \
        --format '{{.ID}}' 2>/dev/null)" ]
}

PROBE_RESULT="SKIPPED (stack parada)"
HEALTHY=""
if [ "$READ_ONLY" -eq 1 ]; then
    log "modo --read-only: NENHUMA operacao de Compose (up/stop/down/exec)."
    log "projeto resolvido: $PROJECT (volume=${VOLUME_REAL:-<nenhum>}) DB_PATH=${DB_PATH_CONTAINER:-<nenhum>}"
    snapshot before
    if stack_up; then
        log "stack de pe: probe completo em http://${PROBE_HOST}:${EXPECTED_PORT}/health ..."
        for _ in $(seq 1 90); do
            if curl -fsS --max-time 5 "http://${PROBE_HOST}:${EXPECTED_PORT}/health" >/dev/null 2>&1; then
                HEALTHY=1; break
            fi
            sleep 2
        done
        if [ -n "$HEALTHY" ]; then
            PROBE_RESULT="ok"
        else
            PROBE_RESULT="FALHOU (app nao respondeu /health)"
        fi
    else
        log "stack PARADA: sem probe de /health — SKIPPED (stack parada)."
    fi
    snapshot after
else
    # --- modo padrao: estatico + gate do `up` -------------------------------
    if [ "$PROJECT" = "$DEFAULT_PROJECT" ] && [ "$ALLOW_DEFAULT_PROJECT" -ne 1 ]; then
        die 2 "projeto padrao ($DEFAULT_PROJECT) exige --allow-default-project (o modo padrao pode executar 'compose up', que roda db.init_db() no startup = migracao)."
    fi
    log "modo padrao: checagens estaticas + gate do 'up' (projeto=$PROJECT)."
    snapshot before
    if [ -z "$DB_PATH_HOST" ] || [ ! -f "$DB_PATH_HOST" ]; then
        die 1 "gate de deploy: o banco do projeto $PROJECT nao existe ($DB_PATH_HOST) — nao ha como provar que a migracao ja aconteceu; NADA foi subido."
    fi
    DB_UV="$(python3 "$HELPER" read-db "$DB_PATH_HOST" | python3 -c 'import json,sys;v=json.load(sys.stdin).get("user_version");print("" if v is None else v)')"
    if [ -z "$SCHEMA_CURRENT" ]; then
        die 1 "gate de deploy: nao foi possivel ler SCHEMA_USER_VERSION de app/db.py — NADA foi subido."
    fi
    if [ "$DB_UV" != "$SCHEMA_CURRENT" ]; then
        log "RECUSA: user_version do banco do projeto $PROJECT = ${DB_UV:-<desconhecido>}, versao corrente = $SCHEMA_CURRENT."
        log "RECUSA: o modo padrao NAO e um caminho de deploy (o startup executa db.init_db() = migracao). Nada foi subido, nada foi migrado."
        log "Unico caminho de deploy (docs/runbook.md):"
        log "  1) scripts/backup-db.sh --mark-quiesced --project $PROJECT   (disco >= 25 GiB + app parada)"
        log "  2) scripts/backup-db.sh --check-offline --project $PROJECT   (snapshot offline verificado)"
        log "  3) scripts/backup-db.sh --verify-gate --project $PROJECT --allow-migration"
        log "  4) docker compose -p $PROJECT up -d"
        exit 1
    fi
    log "user_version do projeto $PROJECT = $DB_UV (versao corrente): o 'up' e permitido."
    log "docker compose up -d (somente este projeto, idempotente)..."
    if ! compose up -d; then
        die 2 "docker compose up -d falhou"
    fi
    log "aguardando GET http://${PROBE_HOST}:${EXPECTED_PORT}/health ..."
    for _ in $(seq 1 90); do
        if curl -fsS --max-time 5 "http://${PROBE_HOST}:${EXPECTED_PORT}/health" >/dev/null 2>&1; then
            HEALTHY=1; break
        fi
        sleep 2
    done
    if [ -z "$HEALTHY" ]; then
        die 2 "app nao ficou saudavel em 180s (ver: docker compose -p $PROJECT logs app)"
    fi
    PROBE_RESULT="ok"
    snapshot after
fi

export PROJECT PROBE_RESULT HEALTHY READ_ONLY SCHEMA_CURRENT
export VOLUME_REAL MOUNTPOINT DB_PATH_HOST DB_PATH_CONTAINER
export EXPECTED_BIND EXPECTED_PORT PROD_PORTS REQUIRED_DISK_GIB

python3 - "$OUT" <<'PYEOF'
import json, os, re, sys
from datetime import datetime, timezone
from pathlib import Path

out_path = Path(sys.argv[1])
snapdir = Path(os.environ["SNAPDIR"])
project = os.environ.get("PROJECT", "")
read_only = os.environ.get("READ_ONLY") == "1"
bind = os.environ.get("EXPECTED_BIND", "127.0.0.1")
port = int(os.environ.get("EXPECTED_PORT", "3100"))
prod_ports = [int(p) for p in os.environ.get("PROD_PORTS", "3000 443 80 8000").split()]
required_disk_gib = int(os.environ.get("REQUIRED_DISK_GIB", "25"))
project_prefix = project + "-"
probe_result = os.environ.get("PROBE_RESULT", "SKIPPED (stack parada)")
healthy = bool(os.environ.get("HEALTHY"))
schema_current = os.environ.get("SCHEMA_CURRENT", "")
stack_running = healthy or probe_result == "ok"


def read(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def parse_ss(text):
    """porta -> [addrs locais] a partir de `ss -tln` (coluna Local)."""
    by_port = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0] == "State":
            continue
        local = parts[3]
        if ":" not in local:
            continue
        addr, _, p = local.rpartition(":")
        if not p.isdigit():
            continue
        by_port.setdefault(int(p), []).append(addr)
    return {str(k): sorted(v) for k, v in sorted(by_port.items())}


def parse_ps(text):
    return [ln.rstrip() for ln in text.splitlines() if ln.strip()]


def parse_avail_bytes(snap):
    raw = read(snap / "df_avail_bytes.txt").split()
    for tok in raw:
        if tok.isdigit():
            return int(tok)
    for line in read(snap / "df_h.txt").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 4:
            m = re.fullmatch(r"([\d.]+)([KMGT])", parts[3])
            if m:
                mult = {"K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}[m.group(2)]
                return int(float(m.group(1)) * mult)
    return None


def parse_hashes(snap):
    out = {}
    for line in read(snap / "sha256.txt").splitlines():
        parts = line.split()
        if len(parts) >= 2 and re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            out[parts[-1].lstrip("*")] = parts[0]
    return out


def parse_db(snap):
    raw = read(snap / "db.json").strip()
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except ValueError:
        return {}


def snapshot(label):
    base = snapdir / label
    avail = parse_avail_bytes(base)
    return {
        "captured_at": read(base / "captured_at.txt").strip(),
        "ss_tln_by_port": parse_ss(read(base / "ss_tln.txt")),
        "docker_ps_all": parse_ps(read(base / "docker_ps.txt")),
        "containers_all": parse_ps(read(base / "docker_ps_all.txt")),
        "df_h": [ln for ln in read(base / "df_h.txt").splitlines() if ln.strip()],
        "disk_avail_bytes": avail,
        "disk_avail_gib": round(avail / 1024**3, 2) if avail is not None else None,
        "sha256": parse_hashes(base),
        "db": parse_db(base),
    }


before, after = snapshot("before"), snapshot("after")
skipped = []

# --- portas de producao: identicas antes/depois -----------------------------
prod_unchanged = all(
    before["ss_tln_by_port"].get(str(p)) == after["ss_tln_by_port"].get(str(p))
    for p in prod_ports
)

# --- bind do app -------------------------------------------------------------
expected_local = f"[{bind}]:{port}" if ":" in bind and not bind.startswith("[") else f"{bind}:{port}"
after_bind = after["ss_tln_by_port"].get(str(port), [])
before_bind = before["ss_tln_by_port"].get(str(port), [])
if stack_running:
    bind_ok = after_bind == [expected_local.rsplit(":", 1)[0]]
    bind_before_ok = before_bind in ([], [expected_local.rsplit(":", 1)[0]])
else:
    bind_ok = None
    bind_before_ok = None
    skipped.append({"check": "app_port_bind_ok", "motivo": "SKIPPED (stack parada)"})
    skipped.append({"check": "app_port_bind_before_ok", "motivo": "SKIPPED (stack parada)"})


def is_foreign(line):
    return not line.split(maxsplit=1)[0].startswith(project_prefix)


foreign_before = sorted(ln for ln in before["docker_ps_all"] if is_foreign(ln))
foreign_after = sorted(ln for ln in after["docker_ps_all"] if is_foreign(ln))
foreign_unchanged = foreign_before == foreign_after

app_lines = [
    ln for ln in after["docker_ps_all"] if ln.split(maxsplit=1)[0].startswith(project_prefix + "app")
]
if stack_running:
    app_mapping_ok = any(f"{expected_local}->3100/tcp" in ln for ln in app_lines)
else:
    app_mapping_ok = None
    skipped.append({"check": "app_port_mapping_ok", "motivo": "SKIPPED (stack parada)"})

llm_lines = [
    ln for ln in after["docker_ps_all"] if ln.split(maxsplit=1)[0].startswith(project_prefix + "llm-")
]
llm_no_publish = all("->" not in ln.split(maxsplit=1)[1] for ln in llm_lines)

extra_3100 = [
    ln
    for ln in after["docker_ps_all"]
    if f":{port}->" in ln and not ln.split(maxsplit=1)[0].startswith(project_prefix + "app")
]
no_extra_mapping = not extra_3100

avail = after["disk_avail_bytes"]
disk_ok = avail is not None and avail >= required_disk_gib * 1024**3
hashes_ok = bool(after["sha256"]) and before["sha256"] == after["sha256"]

db_info = after.get("db") or {}
db_uv = db_info.get("user_version")
db_integrity = db_info.get("integrity_check")

checks = {
    "prod_ports_unchanged": prod_unchanged,
    "app_port_bind_ok": bind_ok,
    "app_port_bind_before_ok": bind_before_ok,
    "foreign_containers_unchanged": foreign_unchanged,
    "app_port_mapping_ok": app_mapping_ok,
    "llm_no_published_port": llm_no_publish,
    "no_extra_app_port_mapping": no_extra_mapping,
    "disk_headroom_ok": disk_ok,
    "hashes_recorded_and_stable": hashes_ok,
}
passed = all(v for k, v in checks.items() if isinstance(v, bool))
if read_only and not stack_running:
    # No --read-only com a stack parada, o probe de /health e as rotas sao
    # SKIPPED — nao podem reprovar a auditoria.
    passed = all(
        v for k, v in checks.items() if isinstance(v, bool)
    ) and probe_result.startswith("SKIPPED")

report = {
    "generated_at": datetime.now(timezone.utc).isoformat(),
    "script": "scripts/audit_prod.sh",
    "modo": "read-only" if read_only else "padrao",
    "projeto": project,
    "stack_running": stack_running,
    "probe_health": probe_result,
    "skipped": skipped,
    "volume_real": os.environ.get("VOLUME_REAL", ""),
    "mountpoint": os.environ.get("MOUNTPOINT", ""),
    "DB_PATH_alvo": os.environ.get("DB_PATH_CONTAINER", ""),
    "db_path_host": os.environ.get("DB_PATH_HOST", ""),
    "db": db_info,
    "schema_current": schema_current,
    "prod_ports": prod_ports,
    "expected_bind": bind,
    "expected_port": port,
    "before": before,
    "after": after,
    "checks": checks,
    "verdict": {"pass": passed},
}
out_path.parent.mkdir(parents=True, exist_ok=True)
tmp = out_path.with_suffix(".json.tmp")
tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
tmp.replace(out_path)
print(f"[audit_prod] relatorio -> {out_path}")
print(
    f"[audit_prod] modo={report['modo']} projeto={project} stack_running={stack_running} "
    f"probe={probe_result} prod_ports_unchanged={prod_unchanged} "
    f"bind_ok={checks['app_port_bind_ok']} foreign_unchanged={foreign_unchanged} "
    f"app_mapping_ok={checks['app_port_mapping_ok']} llm_no_publish={llm_no_publish} "
    f"no_extra_mapping={no_extra_mapping} disk_gib={after['disk_avail_gib']} "
    f"(>= {required_disk_gib}) verdict_pass={passed}"
)
sys.exit(0 if passed else 1)
PYEOF
rc=$?
if [ "$rc" -eq 0 ]; then
  echo "[audit_prod] PASS: producao inalterada, bind ${EXPECTED_BIND}:${EXPECTED_PORT}, disco ok."
else
  echo "[audit_prod] FAIL (rc=$rc): ver ${OUT}" >&2
fi
exit "$rc"
