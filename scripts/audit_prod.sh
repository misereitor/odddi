#!/usr/bin/env bash
# audit_prod.sh — auditoria de nao-impacto em producao (Todo 11, IS-9/IS-10).
#
# Tira um snapshot ANTES e um DEPOIS (com a stack DESTE projeto de pe) de:
#   - `ss -tln` ............ portas de producao 3000/443/80/8000 devem estar
#                            IDENTICAS antes/depois; a porta do app (3100)
#                            deve ouvir SOMENTE no bind esperado
#                            ${BIND_ADDR:-127.0.0.1} (lido de .env/.env.example)
#   - `docker ps --format '{{.Names}} {{.Ports}}'`
#                          containers de outros projetos (nome+portas) NAO
#                            podem mudar; nenhum mapeamento alem do compose:
#                            so o app publica ${BIND}:${APP_PORT}->3100 e o
#                            llm NAO publica porta nenhuma (so expose interno)
#   - `df -h /` ............ espaco livre >= 25 GiB (gate de disco)
#   - sha256 de compose.yaml + docs/*.md registrados nos dois snapshots
#
# READ-ONLY em producao: so le ss/docker ps/df no host inteiro; o unico
# comando com efeito e `docker compose up -d` DESTE projeto (idempotente,
# 127.0.0.1:3100). Nunca toca nginx, WAHA, portas 3000/443/80/8000 nem o
# servico ollama do host. Rodar com a stack parada: o "antes" e o baseline
# de producao puro; rodar com a stack de pe: antes==depois, mesmo criterio.
#
# Uso: ./scripts/audit_prod.sh [--out .omo/evidence/prod-audit.json]
# Exit: 0 = producao inalterada + bind/disco ok; 1 = alguma checagem falhou;
#       2 = erro de infra (ex.: compose up falhou / app nao saudavel).
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR" || exit 2

OUT=".omo/evidence/prod-audit.json"
while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT="${2:?--out precisa de um caminho}"; shift 2 ;;
    *) echo "argumento desconhecido: $1" >&2; exit 2 ;;
  esac
done
case "$OUT" in
  /*) ;;
  *) OUT="$ROOT_DIR/$OUT" ;;
esac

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
EXPECTED_BIND="$(expected_from_files BIND_ADDR || echo 127.0.0.1)"
EXPECTED_PORT="$(expected_from_files APP_PORT || echo 3100)"
export EXPECTED_BIND EXPECTED_PORT
# Sonda de saude sempre por loopback quando o bind e wildcard.
PROBE_HOST="$EXPECTED_BIND"
case "$PROBE_HOST" in 0.0.0.0|::|"") PROBE_HOST="127.0.0.1" ;; esac

COMPOSE_ENV=()
if [ ! -f .env ] && [ -f .env.example ]; then
  COMPOSE_ENV=(--env-file .env.example)
fi
compose() { docker compose "${COMPOSE_ENV[@]}" "$@"; }

SNAPDIR="$(mktemp -d)"
export SNAPDIR
trap 'rm -rf "$SNAPDIR"' EXIT

snapshot() { # $1 = rotulo (before|after)
  local dir="$SNAPDIR/$1"
  mkdir -p "$dir"
  date -u +%FT%TZ > "$dir/captured_at.txt"
  ss -tln > "$dir/ss_tln.txt" 2>/dev/null || true
  docker ps --format '{{.Names}} {{.Ports}}' > "$dir/docker_ps.txt" 2>/dev/null || true
  df -h / > "$dir/df_h.txt" 2>/dev/null || true
  df -B1 --output=avail / > "$dir/df_avail_bytes.txt" 2>/dev/null || true
  (sha256sum compose.yaml docs/*.md) > "$dir/sha256.txt" 2>/dev/null || true
}

echo "[audit_prod] snapshot BEFORE (bind esperado ${EXPECTED_BIND}:${EXPECTED_PORT})..."
snapshot before

echo "[audit_prod] docker compose up -d (somente este projeto, idempotente)..."
if ! compose up -d; then
  echo "[audit_prod] ERRO: docker compose up -d falhou" >&2
  exit 2
fi
echo "[audit_prod] aguardando GET http://${PROBE_HOST}:${EXPECTED_PORT}/health ..."
healthy=""
for _ in $(seq 1 90); do
  if curl -fsS --max-time 5 "http://${PROBE_HOST}:${EXPECTED_PORT}/health" >/dev/null 2>&1; then
    healthy=1; break
  fi
  sleep 2
done
if [ -z "$healthy" ]; then
  echo "[audit_prod] ERRO: app nao ficou saudavel em 180s (ver: docker compose logs app)" >&2
  exit 2
fi

echo "[audit_prod] snapshot AFTER..."
snapshot after

python3 - "$OUT" <<'PYEOF'
import json, os, re, sys
from datetime import datetime, timezone
from pathlib import Path

out_path = Path(sys.argv[1])
snapdir = Path(os.environ["SNAPDIR"])
bind = os.environ.get("EXPECTED_BIND", "127.0.0.1")
port = int(os.environ.get("EXPECTED_PORT", "3100"))
PROD_PORTS = [3000, 443, 80, 8000]
REQUIRED_DISK_GIB = 25
PROJECT_PREFIX = "ingles-ia-local-"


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
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    return lines


def parse_avail_bytes(snap):
    raw = read(snap / "df_avail_bytes.txt").split()
    for tok in raw:  # cabecalho "Avail" + numero em bytes
        if tok.isdigit():
            return int(tok)
    for line in read(snap / "df_h.txt").splitlines()[1:]:  # fallback: df -h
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


def snapshot(label):
    base = snapdir / label
    avail = parse_avail_bytes(base)
    return {
        "captured_at": read(base / "captured_at.txt").strip(),
        "ss_tln_by_port": parse_ss(read(base / "ss_tln.txt")),
        "docker_ps_all": parse_ps(read(base / "docker_ps.txt")),
        "df_h": [ln for ln in read(base / "df_h.txt").splitlines() if ln.strip()],
        "disk_avail_bytes": avail,
        "disk_avail_gib": round(avail / 1024**3, 2) if avail is not None else None,
        "sha256": parse_hashes(base),
    }


before, after = snapshot("before"), snapshot("after")

prod_unchanged = all(
    before["ss_tln_by_port"].get(str(p)) == after["ss_tln_by_port"].get(str(p))
    for p in PROD_PORTS
)

expected_local = f"[{bind}]:{port}" if ":" in bind and not bind.startswith("[") else f"{bind}:{port}"
after_bind = after["ss_tln_by_port"].get(str(port), [])
before_bind = before["ss_tln_by_port"].get(str(port), [])
bind_ok = after_bind == [expected_local.rsplit(":", 1)[0]]
bind_before_ok = before_bind in ([], [expected_local.rsplit(":", 1)[0]])


def is_foreign(line):
    return not line.split(maxsplit=1)[0].startswith(PROJECT_PREFIX)


foreign_before = sorted(ln for ln in before["docker_ps_all"] if is_foreign(ln))
foreign_after = sorted(ln for ln in after["docker_ps_all"] if is_foreign(ln))
foreign_unchanged = foreign_before == foreign_after

app_lines = [ln for ln in after["docker_ps_all"]
             if ln.split(maxsplit=1)[0].startswith(PROJECT_PREFIX + "app")]
app_mapping_ok = any(f"{expected_local}->3100/tcp" in ln for ln in app_lines)

# llm/llm-llama: expose interno ("11434/tcp") ok; publicar ("->") nao pode.
llm_lines = [ln for ln in after["docker_ps_all"]
             if ln.split(maxsplit=1)[0].startswith((PROJECT_PREFIX + "llm-"))]
llm_no_publish = all("->" not in ln.split(maxsplit=1)[1] for ln in llm_lines)

# Nenhum outro container pode mapear a porta do app (nada alem do compose).
extra_3100 = [ln for ln in after["docker_ps_all"]
              if f":{port}->" in ln
              and not ln.split(maxsplit=1)[0].startswith(PROJECT_PREFIX + "app")]
no_extra_mapping = not extra_3100

avail = after["disk_avail_bytes"]
disk_ok = avail is not None and avail >= REQUIRED_DISK_GIB * 1024**3
hashes_ok = bool(after["sha256"]) and before["sha256"] == after["sha256"]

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
    "disk_avail_gib": after["disk_avail_gib"],
    "disk_required_gib": REQUIRED_DISK_GIB,
    "expected_bind": bind,
    "expected_port": port,
    "extra_app_port_mappings": extra_3100,
}
passed = all(v for k, v in checks.items() if isinstance(v, bool))

report = {
    "generated_at": datetime.now(timezone.utc).isoformat(),
    "script": "scripts/audit_prod.sh",
    "todo": "Todo 11 (ingles-ia-local): hardening E2E e auditoria de nao-impacto",
    "prod_ports": PROD_PORTS,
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
print(f"[audit_prod] prod_ports_unchanged={prod_unchanged} bind_ok={bind_ok} "
      f"foreign_unchanged={foreign_unchanged} app_mapping_ok={app_mapping_ok} "
      f"llm_no_publish={llm_no_publish} no_extra_mapping={no_extra_mapping} "
      f"disk_gib={after['disk_avail_gib']} (>= {REQUIRED_DISK_GIB}) verdict_pass={passed}")
sys.exit(0 if passed else 1)
PYEOF
rc=$?
if [ "$rc" -eq 0 ]; then
  echo "[audit_prod] PASS: producao inalterada, bind ${EXPECTED_BIND}:${EXPECTED_PORT}, disco ok."
else
  echo "[audit_prod] FAIL (rc=$rc): ver ${OUT}" >&2
fi
exit "$rc"
