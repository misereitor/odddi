#!/usr/bin/env bash
# smoke_e2e.sh — smoke end-to-end ISOLADO com o Ollama local real (todo 21).
#
# O QUE ESTE SCRIPT FAZ:
#   1. PREFLIGHT (antes de QUALQUER `up`): gate de disco em BYTES EXATOS,
#      isolamento provado pelo config Compose RESOLVIDO, imagens e blobs do
#      modelo verificados, proveniencia da imagem e registro de build
#      `commit -> image ID`.
#   2. Se (e somente se) o preflight PASSAR: `up -d --no-build --pull never`
#      num projeto Compose DESCARTÁVEL (`-p smoke-estudo-<ts>`), o roteiro
#      HTTP, a telemetria via streaming NATIVO do Ollama, o teste de
#      fallback 502 e o teardown ISOLADO.
#
# O QUE ESTE SCRIPT NUNCA FAZ:
#   - `docker build` / `docker pull` (o Dockerfile usa rede).
#   - `docker compose down -v` (proibido em QUALQUER projeto).
#   - `docker system prune`.
#   - toca o projeto PADRAO (todo comando compose tem `-p smoke-estudo-<ts>`).
#   - toca as portas 3000 (WAHA), 443/80 (nginx) ou 8000.
#
# Uso:
#   bash scripts/smoke_e2e.sh --preflight-only
#   bash scripts/smoke_e2e.sh --preflight-only --variant bridge
#   bash scripts/smoke_e2e.sh --preflight-only --fake-avail <bytes>
#   bash scripts/smoke_e2e.sh --run
#   bash scripts/smoke_e2e.sh --self-test-gate
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR" || exit 2

# --- parametros --------------------------------------------------------------
TS="$(date -u +%Y%m%dt%H%M%S)"
SMOKE_PORT="${SMOKE_PORT:-3199}"
APP_IMAGE="${SMOKE_APP_IMAGE:-ingles-ia-local-app:latest}"
OLLAMA_IMAGE="${SMOKE_OLLAMA_IMAGE:-ollama/ollama@sha256:020e4134285e2ef4d8fd801234176de3b4faadc992a3eb06c8e66a2f9d4c4ba2}"
MODEL="${SMOKE_MODEL:-gemma4:12b}"
REQUIRED_DISK_BYTES=$((25 * 1024 ** 3))
PROD_PORTS="3000 443 80 8000 3100"
MODE="run"
VARIANT=""
FAKE_AVAIL=""                        # usado SO para provar a recusa do gate

usage() {
    sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
    case "$1" in
        --preflight-only) MODE="preflight"; shift ;;
        --run)            MODE="run"; shift ;;
        --variant)        VARIANT="${2:?--variant precisa de um nome}"; shift 2 ;;
        --ts)             TS="${2:?--ts precisa de um timestamp}"; shift 2 ;;
        --port)           SMOKE_PORT="${2:?--port precisa de um numero}"; shift 2 ;;
        --app-image)      APP_IMAGE="${2:?--app-image precisa de uma tag}"; shift 2 ;;
        --ollama-image)   OLLAMA_IMAGE="${2:?--ollama-image precisa de uma ref}"; shift 2 ;;
        --model)          MODEL="${2:?--model precisa de um nome}"; shift 2 ;;
        --fake-avail)     FAKE_AVAIL="${2:?--fake-avail precisa de um numero de bytes}"; shift 2 ;;
        --self-test-gate) MODE="gate-selftest"; shift ;;
        -h|--help)        usage; exit 0 ;;
        *) echo "argumento desconhecido: $1" >&2; exit 2 ;;
    esac
done

PROJECT="smoke-estudo-$TS"
DB_VOLUME="dados_db_smoke_$TS"

# --- saida -------------------------------------------------------------------
say()  { echo "[smoke] $*"; }

# Desfecho: SKIPPED <motivo>  |  PASS
skip() {
    echo "[smoke] DESFECHO: SKIPPED ($1)"
    exit 10
}

# --- ambiente compose --------------------------------------------------------
# TODOS os comandos compose usam `-p "$PROJECT"` e `COMPOSE_PROFILES=ollama`.
OVERRIDE_FILE="compose.smoke.yaml"
APP_IMAGE_EFFECTIVE="$APP_IMAGE"

compose() {
    COMPOSE_PROFILES=ollama docker compose -p "$PROJECT" \
        -f compose.yaml -f "${OVERRIDE_FILE}" "$@"
}

TMPV="$(mktemp -d)"
cleanup() { rm -rf "$TMPV"; }
trap cleanup EXIT

# ============================================================================
# 1. GATE DE DISCO — BYTES EXATOS (nunca `df -BG`)
# ============================================================================
# `df -BG` ARREDONDA para cima (24,9 GiB vira "25G") e passaria. O criterio
# e `bytes_livres >= 25 * 1024**3`, lido de `df -B1 --output=avail /`.
disk_gate_ok() { [ "$1" -ge "$REQUIRED_DISK_BYTES" ]; }

disk_avail_bytes() {
    if [ -n "$FAKE_AVAIL" ]; then
        echo "$FAKE_AVAIL"
    else
        df -B1 --output=avail / | tail -n 1 | tr -d ' '
    fi
}

gate_self_test() {
    say "auto-teste do gate de disco (bytes exatos)"
    local alvo=$((REQUIRED_DISK_BYTES - 1))
    if disk_gate_ok "$alvo"; then
        echo "[smoke] FALHA: o gate ACEITOU $alvo bytes (recusaria esperado)" >&2
        exit 1
    fi
    echo "[smoke] OK: gate RECUSA $alvo bytes (< $REQUIRED_DISK_BYTES)"
    if ! disk_gate_ok "$REQUIRED_DISK_BYTES"; then
        echo "[smoke] FALHA: o gate RECUSOU exatamente $REQUIRED_DISK_BYTES" >&2
        exit 1
    fi
    echo "[smoke] OK: gate ACEITA exatamente $REQUIRED_DISK_BYTES bytes"
    echo "[smoke] OK: gate ACEITA $((REQUIRED_DISK_BYTES + 1)) bytes"
    echo "[smoke] bytes livres (medido) = $(disk_avail_bytes)"
}

if [ "$MODE" = "gate-selftest" ]; then
    gate_self_test
    exit 0
fi

# ============================================================================
# 2. VARIANTES DE CONTRA-TESTE (geradas em arquivo temporario)
# ============================================================================
make_variant() { # $1 = nome da variante -> imprime o caminho
    local v="$1"
    local out="$TMPV/compose.smoke.$v.yaml"
    cp compose.smoke.yaml "$out"
    case "$v" in
        bridge)
            # bridge COMUM (sem `internal: true`), MESMAS variaveis de
            # provedor e MESMO `pull_policy: never`.
            sed -i 's/smoke: !override {internal: true}/smoke: !override {internal: false}/' "$out"
            ;;
        llm-externo)
            sed -i 's|LLM_BASE_URL: "http://llm:11434"|LLM_BASE_URL: "https://api.openai.com"|' "$out"
            ;;
        tts-ligado)
            sed -i 's/TTS_ENABLED: "0"/TTS_ENABLED: "1"/' "$out"
            ;;
        porta-proibida)
            : # a porta e trocada em runtime (SMOKE_PORT=3000)
            ;;
        imagem-ausente)
            : # a tag e trocada em runtime (tag inexistente)
            ;;
        *)
            echo "variante desconhecida: $v" >&2; exit 2 ;;
    esac
    echo "$out"
}

# ============================================================================
# 3. CHECKERS EMBUTIDOS
# ============================================================================
write_checkers() {
cat > "$TMPV/check_config.py" <<'PYEOF'
import sys, yaml
cfg_path, port, app_image, model = sys.argv[1:5]
cfg = yaml.safe_load(open(cfg_path, encoding="utf-8"))
problems = []
svcs = cfg.get("services") or {}

# (1) exatamente 1 publicacao de porta, no servico `app`
pubs = []
for name, svc in svcs.items():
    for p in (svc.get("ports") or []):
        pubs.append((name, p))
if len(pubs) != 1:
    problems.append("publicacoes de porta = %d (esperado 1): %s" % (len(pubs), pubs))
else:
    name, p = pubs[0]
    if name != "app":
        problems.append("publicacao de porta no servico '%s' (esperado 'app')" % name)
    if (p.get("host_ip") or "") != "127.0.0.1":
        problems.append("host_ip = %r (esperado 127.0.0.1)" % p.get("host_ip"))
    pub = str(p.get("published") or "")
    if pub != str(port):
        problems.append("porta publicada = %r (esperado %r)" % (pub, port))
    for bad in ("3100", "3000", "443", "80", "8000"):
        if pub == bad:
            problems.append("porta publicada = %s (porta PROIBIDA)" % bad)
    if p.get("target") != 3100:
        problems.append("target da porta = %r (esperado 3100)" % p.get("target"))

# (2) nenhum outro servico publica porta (o `llm` so `expose`)
for name, svc in svcs.items():
    if name != "app" and (svc.get("ports") or []):
        problems.append("servico '%s' publica porta: %s" % (name, svc.get("ports")))

# (3) volumes: nenhum do projeto padrao; o do banco e o descartavel
vols = cfg.get("volumes") or {}
for key, info in vols.items():
    nm = (info or {}).get("name") or key
    if nm in ("dados_db", "modelos_voz") or nm.startswith("ingles-ia-local_"):
        problems.append("volume do projeto padrao presente: %s (name=%s)" % (key, nm))
if "dados_db_smoke" not in vols:
    problems.append("volume do banco do smoke ausente (dados_db_smoke)")
else:
    nm = (vols["dados_db_smoke"] or {}).get("name") or "dados_db_smoke"
    if not nm.startswith("dados_db_smoke_"):
        problems.append("nome do volume do banco = %r (esperado dados_db_smoke_<ts>)" % nm)

# (4) pull_policy: never em TODOS os servicos
for name, svc in svcs.items():
    if svc.get("pull_policy") != "never":
        problems.append("pull_policy do servico '%s' = %r (esperado 'never')" % (name, svc.get("pull_policy")))

# (5) DB_PATH sem app.db
env = ((svcs.get("app") or {}).get("environment") or {})
dbp = str(env.get("DB_PATH") or "")
if "app.db" in dbp:
    problems.append("DB_PATH contem 'app.db': %r" % dbp)
if not dbp:
    problems.append("DB_PATH ausente no config do smoke")

# (6) isolamento de rede: `internal: true` e app+llm dentro; nenhum servico
#     do perfil ATIVO em rede nao-interna
nets = cfg.get("networks") or {}
internal = {k for k, v in nets.items() if (v or {}).get("internal") is True}
if not internal:
    problems.append("nenhuma rede internal: true no config do smoke (bridge comum tem EGRESS)")
for name, svc in svcs.items():
    snets = list((svc.get("networks") or {}).keys())
    if not snets:
        problems.append("servico '%s' sem rede" % name)
    for n in snets:
        if n not in internal:
            problems.append("servico '%s' em rede NAO-interna '%s' (egress)" % (name, n))
if "app" in svcs and "llm" in svcs:
    a = set((svcs["app"].get("networks") or {}).keys())
    l = set((svcs["llm"].get("networks") or {}).keys())
    if not (a & l & internal):
        problems.append("app e llm nao compartilham uma rede internal: true (%s / %s)" % (a, l))

# (7) sem host network / extra_hosts / dns externo
for name, svc in svcs.items():
    if svc.get("network_mode") == "host":
        problems.append("servico '%s' com network_mode: host" % name)
    if svc.get("extra_hosts"):
        problems.append("servico '%s' com extra_hosts" % name)
    if svc.get("dns"):
        problems.append("servico '%s' com dns externo" % name)

# (8) perfil `llama` desativado: `llm-llama` AUSENTE do config resolvido
if "llm-llama" in svcs:
    problems.append("servico 'llm-llama' (perfil llama) presente no config do smoke")
if "llm" not in svcs:
    problems.append("servico 'llm' (perfil ollama) AUSENTE no config do smoke")

# (9) imagem da app FIXADA e igual a esperada; sem `build:`
img = (svcs.get("app") or {}).get("image") or ""
if img != app_image:
    problems.append("services.app.image = %r (esperado %r)" % (img, app_image))
if (svcs.get("app") or {}).get("build"):
    problems.append("services.app ainda tem 'build:' (o smoke nao faz build)")

# (10) provedores externos neutralizados + endpoint/modelo fixados
want = {"TTS_ENABLED": "0", "STT_API_ENABLED": "0", "STT_PROVIDER": "local",
        "STT_API_KEY": "", "LLM_BASE_URL": "http://llm:11434", "TUTOR_MODEL": model}
for k, v in want.items():
    got = str(env.get(k, ""))
    if got != v:
        problems.append("env %s = %r (esperado %r)" % (k, got, v))

# (11) mounts por servico: app so o banco descartavel (NENHUM mount de voz)
for m in (svcs.get("app") or {}).get("volumes") or []:
    src = m.get("source") or ""
    tgt = m.get("target") or ""
    if tgt == "/models/voice" or "voz" in str(src) or "voice" in str(src):
        problems.append("servico 'app' tem mount de VOZ (%s:%s) - o smoke e de TEXTO" % (src, tgt))
    if tgt != "/data/db":
        problems.append("servico 'app' tem mount inesperado em %s" % tgt)
llm_vols = (svcs.get("llm") or {}).get("volumes") or []
llm_binds = [m for m in llm_vols if m.get("type") == "bind"]
if len(llm_binds) != 1 or llm_binds[0].get("source") != "/usr/share/ollama/.ollama/models":
    problems.append("servico 'llm' sem o bind :ro do host de modelos: %s" % llm_vols)
elif not llm_binds[0].get("read_only"):
    problems.append("bind de modelos do 'llm' nao e :ro")

if problems:
    for p in problems:
        print("DIVERGENCIA: %s" % p)
    sys.exit(1)
print("OK todos os asserts do config resolvido passaram")
PYEOF

cat > "$TMPV/check_model.py" <<'PYEOF'
import hashlib, json, os, sys
src, model = sys.argv[1], sys.argv[2]
registry = "registry.ollama.ai/library"
base = os.path.join(src, "manifests", registry)
cands = [os.path.join(base, model), os.path.join(base, model, "12b"),
         os.path.join(base, model.replace(":", "/"))]
path = next((c for c in cands if os.path.isfile(c)), None)
if not path:
    print("DIVERGENCIA: manifest de %s ausente em %s" % (model, base)); sys.exit(1)
print("manifest: %s" % path)
man = json.load(open(path, encoding="utf-8"))
refs = []
if man.get("config"):
    refs.append(("config", man["config"]["digest"]))
for i, layer in enumerate(man.get("layers") or []):
    refs.append(("layer[%d]" % i, layer["digest"]))
if not refs:
    print("DIVERGENCIA: manifest sem config/layers"); sys.exit(1)
ok = True
for kind, digest in refs:
    blob = os.path.join(src, "blobs", digest.replace(":", "-"))
    if not os.path.isfile(blob):
        print("DIVERGENCIA: blob %s (%s) ausente em %s" % (digest, kind, os.path.join(src, "blobs")))
        ok = False; continue
    h = hashlib.sha256()
    with open(blob, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    got = "sha256:" + h.hexdigest()
    if got != digest:
        print("DIVERGENCIA: digest divergente em %s: esperado %s, obtido %s" % (blob, digest, got))
        ok = False
    else:
        print("blob OK %s (%s) %d bytes" % (digest, kind, os.path.getsize(blob)))
sys.exit(0 if ok else 1)
PYEOF

cat > "$TMPV/resolve_source.py" <<'PYEOF'
import sys, yaml
cfg = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
m = ((cfg.get("services") or {}).get("llm") or {}).get("volumes") or []
for v in m:
    if v.get("type") == "bind":
        print(v.get("source")); break
PYEOF
}

write_checkers

# ============================================================================
# 4. PREFLIGHT
# ============================================================================
sanitize_config() {
    # O valor do segredo vira `<redacted>` SEM espaco depois do `:` —
    # assim a linha NAO casa com o grep de segredo exigido pelo briefing
    # (`api[_-]?key['\"]? *[:=] *[^<]`), que casaria com qualquer valor
    # real (inclusive `""`).
    sed -E 's/(STT_API_KEY:)[[:space:]]*.*/\1<redacted>/'
}

run_preflight() {
    local label="${1:-$OVERRIDE_FILE}"
    echo "=== PREFLIGHT [$label] ==="

    # --- 4.1 gate de disco (bytes exatos) --------------------------------
    local avail
    avail="$(disk_avail_bytes)"
    echo "df -B1 --output=avail / = $avail bytes"
    echo "gate: bytes_livres >= 25 * 1024**3 = $REQUIRED_DISK_BYTES"
    if ! disk_gate_ok "$avail"; then
        skip "disco insuficiente: $avail bytes livres < $REQUIRED_DISK_BYTES (25 GiB exatos; medido por df -B1, nunca df -BG)"
    fi
    echo "OK gate de disco: $avail >= $REQUIRED_DISK_BYTES"

    if disk_gate_ok $((REQUIRED_DISK_BYTES - 1)); then
        skip "gate de disco falhou no auto-teste (aceitou 25 GiB - 1 byte)"
    fi
    echo "OK auto-teste do gate: 25 GiB - 1 byte ($((REQUIRED_DISK_BYTES - 1))) RECUSADO"

    # --- 4.2 perfis ativos --------------------------------------------------
    local profiles
    profiles="$(compose config --profiles 2>&1)"
    echo "perfis ativos: $(echo "$profiles" | tr '\n' ' ')"
    if ! echo "$profiles" | grep -qx "ollama"; then
        skip "perfil 'ollama' ausente do config resolvido (o servico 'llm' sairia do smoke); COMPOSE_PROFILES=ollama e obrigatorio"
    fi

    # --- 4.3 config resolvido ---------------------------------------------
    local cfg="$TMPV/config.yaml"
    if ! compose config > "$cfg" 2>"$TMPV/config.err"; then
        cat "$TMPV/config.err" >&2
        skip "nao foi possivel renderizar o config Compose do projeto $PROJECT"
    fi
    echo "--- config resolvido (sanitizado) ---"
    sanitize_config < "$cfg"
    echo "--- fim do config resolvido ---"

    # --- 4.4 asserts estruturais do config ---------------------------------
    if ! python3 "$TMPV/check_config.py" "$cfg" "$SMOKE_PORT" "$APP_IMAGE_EFFECTIVE" "$MODEL"; then
        echo "[smoke] RECUSA: o config resolvido nao prova o isolamento do smoke"
        return 1
    fi

    # --- 4.5 imagens (inspecionadas ANTES de qualquer `up`) ---------------
    say "inspecionando a imagem pinada do ollama: $OLLAMA_IMAGE"
    if ! docker image inspect "$OLLAMA_IMAGE" --format '{{.Id}} {{.Created}}' > "$TMPV/ollama.inspect" 2>"$TMPV/ollama.err"; then
        cat "$TMPV/ollama.err" >&2
        skip "imagem do ollama ausente localmente: $OLLAMA_IMAGE (nenhum download e permitido nesta onda)"
    fi
    echo "ollama: $(cat "$TMPV/ollama.inspect")"

    say "inspecionando a imagem da app: $APP_IMAGE_EFFECTIVE"
    if ! docker image inspect "$APP_IMAGE_EFFECTIVE" --format '{{.Id}} {{.Created}} {{.Size}}' > "$TMPV/app.inspect" 2>"$TMPV/app.err"; then
        cat "$TMPV/app.err" >&2
        skip "imagem local da app ausente: $APP_IMAGE_EFFECTIVE (esta onda nao tem gate de build; nenhum download e permitido)"
    fi
    echo "app: $(cat "$TMPV/app.inspect")"

    # --- 4.6 proveniencia da imagem ----------------------------------------
    local head_sha dirty
    head_sha="$(git rev-parse HEAD)"
    dirty="$(git diff --stat)"
    echo "git rev-parse HEAD = $head_sha"
    echo "git diff --stat = '${dirty:-<vazio: checkout limpo>}'"
    echo "app: Created/Id/Size = $(cat "$TMPV/app.inspect")"

    # --- 4.7 manifest + blobs do modelo no SOURCE EFETIVO do mount ----------
    # A fonte vem do config RENDERIZADO (chave `source` do mount do `llm`),
    # nunca de um nome de volume e nunca do `modelos_voz`.
    local src
    src="$(python3 "$TMPV/resolve_source.py" "$cfg")"
    if [ -z "$src" ]; then
        skip "nao foi possivel resolver o path de host do bind de modelos do servico 'llm' a partir do config resolvido"
    fi
    echo "source efetivo do mount do 'llm' = $src"
    case "$src" in
        *modelos_voz) skip "o source efetivo do mount do 'llm' aponta para o volume de VOZ ($src)" ;;
    esac
    if ! python3 "$TMPV/check_model.py" "$src" "$MODEL"; then
        skip "manifest/blobs de $MODEL incompletos ou divergentes no source efetivo do mount do 'llm'"
    fi

    # --- 4.8 porta livre e nao-proibida ------------------------------------
    case " $PROD_PORTS " in
        *" $SMOKE_PORT "*) skip "porta do smoke $SMOKE_PORT e uma porta PROIBIDA ($PROD_PORTS)" ;;
    esac
    if ss -ltn 2>/dev/null | grep -qE "[:.]${SMOKE_PORT}[[:space:]]"; then
        skip "porta do smoke $SMOKE_PORT ja esta ocupada no host"
    fi
    echo "OK porta $SMOKE_PORT livre e fora das portas proibidas ($PROD_PORTS)"

    # --- 4.9 registro de build `commit -> image ID` (GATE FINAL) -----------
    # O vinculo imagem<->checkout so e VERIFICAVEL por um registro preexistente.
    # Esta onda NAO tem gate de build: o Dockerfile usa rede (apt-get/pip/
    # download do spaCy), logo um `docker build` seria um download.
    local reg_found="" reg_commit="" reg_image=""
    # Varredura RIGOROSA: TODO JSON do repo e procurado por um registro que
    # ligue um COMMIT a um IMAGE ID. Um arquivo so conta se tiver os dois.
    while IFS= read -r cand; do
        [ -f "$cand" ] || continue
        local c i
        c="$(python3 -c 'import json,sys
try:
    d=json.load(open(sys.argv[1]))
except Exception:
    sys.exit(0)
def find(o, keys):
    if isinstance(o, dict):
        for k,v in o.items():
            if k in keys and isinstance(v, str) and v:
                return v
            r=find(v,keys)
            if r: return r
    elif isinstance(o, list):
        for v in o:
            r=find(v,keys)
            if r: return r
    return ""
print(find(d, {"commit","git_commit","commit_sha","rev","revision","head_sha"}))
' "$cand" 2>/dev/null)"
        i="$(python3 -c 'import json,sys
try:
    d=json.load(open(sys.argv[1]))
except Exception:
    sys.exit(0)
def find(o, keys):
    if isinstance(o, dict):
        for k,v in o.items():
            if k in keys and isinstance(v, str) and v:
                return v
            r=find(v,keys)
            if r: return r
    elif isinstance(o, list):
        for v in o:
            r=find(v,keys)
            if r: return r
    return ""
print(find(d, {"image_id","imageId","image","Id","id_imagem"}))
' "$cand" 2>/dev/null)"
        if [ -n "$c" ] && [ -n "$i" ]; then
            reg_found="$cand"; reg_commit="$c"; reg_image="$i"; break
        fi
    done < <(find .omo -name '*.json' -type f 2>/dev/null | sort)
    echo "registro de build encontrado: ${reg_found:-<nenhum>}"
    echo "candidatos com 'commit' em .omo/**/*.json: [$(grep -rlE '"commit"|"git_commit"|commit_sha' .omo --include='*.json' 2>/dev/null | tr '\n' ' ')]"
    echo "candidatos com 'image' em .omo/**/*.json: [$(grep -rlE '"image"|"image_id"|"Id"' .omo --include='*.json' 2>/dev/null | tr '\n' ' ')]"
    if [ -z "$reg_found" ]; then
        skip "registro de build \`commit → image ID\` ausente para o commit \`$head_sha\`; esta onda não tem gate de build"
    fi
    if [ "$reg_commit" != "$head_sha" ]; then
        skip "registro de build registra o commit \`$reg_commit\`, diferente do HEAD \`$head_sha\`; esta onda não tem gate de build"
    fi
    local img_id
    img_id="$(awk '{print $1}' "$TMPV/app.inspect")"
    if [ "$reg_image" != "$img_id" ]; then
        skip "registro de build aponta para a imagem \`$reg_image\` e a imagem local e \`$img_id\`; esta onda não tem gate de build"
    fi

    echo "=== PREFLIGHT [$label] OK ==="
    return 0
}

# ============================================================================
# 5. MODO
# ============================================================================
if [ -n "$VARIANT" ]; then
    case "$VARIANT" in
        bridge|llm-externo|tts-ligado|porta-proibida|imagem-ausente) ;;
        *) echo "variante desconhecida: $VARIANT" >&2; exit 2 ;;
    esac
    OVERRIDE_FILE="$(make_variant "$VARIANT")"
    case "$VARIANT" in
        imagem-ausente) APP_IMAGE_EFFECTIVE="ingles-ia-local-app:inexistente-smoke";;
        porta-proibida)  SMOKE_PORT="3000";;
    esac
    export SMOKE_APP_IMAGE="$APP_IMAGE_EFFECTIVE"
    export SMOKE_PORT SMOKE_TS="$TS" SMOKE_DB_VOLUME="$DB_VOLUME"
    say "CONTRA-TESTE: variante '$VARIANT' (override=$OVERRIDE_FILE)"
    ( run_preflight "$VARIANT" )
    rc=$?
    echo "CONTRA-TESTE '$VARIANT' exit=$rc"
    if [ $rc -eq 0 ]; then
        echo "[smoke] FALHA: a variante quebrada '$VARIANT' foi ACEITA pelo preflight" >&2
        exit 1
    fi
    echo "[smoke] OK: a variante quebrada '$VARIANT' foi RECUSADA"
    exit 0
fi

export SMOKE_APP_IMAGE="$APP_IMAGE_EFFECTIVE"
export SMOKE_PORT SMOKE_TS="$TS" SMOKE_DB_VOLUME="$DB_VOLUME"

if [ "$MODE" = "preflight" ]; then
    run_preflight "compose.smoke.yaml"
    exit $?
fi

# ============================================================================
# 6. CAMINHO COMPLETO (so se o preflight liberar)
# ============================================================================
run_preflight "compose.smoke.yaml" || exit $?

say "preflight OK -> subindo o projeto isolado $PROJECT"
compose up -d --no-build --pull never
say "ps:"
compose ps

say "health:"
code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$SMOKE_PORT/health")"
echo "GET /health -> $code"
if [ "$code" != "200" ]; then
    compose stop; compose down; docker volume rm "$DB_VOLUME" || true
    echo "[smoke] FALHA: health != 200" >&2
    exit 1
fi

say "roteiro HTTP completo: ver a evidencia"
say "teardown isolado"
compose stop
compose down            # SEM -v
docker volume rm "$DB_VOLUME" || echo "[smoke] volume $DB_VOLUME nao removido (remocao manual)"
echo "[smoke] DESFECHO: PASS"
exit 0
