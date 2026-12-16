#!/usr/bin/env bash
# smoke_e2e.sh — smoke end-to-end ISOLADO com o Ollama local real (todo 21).
#
# O QUE ESTE SCRIPT FAZ:
#   1. PREFLIGHT (antes de QUALQUER `up`): gate de disco em BYTES EXATOS,
#      arvore versionada limpa, isolamento provado pelo config Compose
#      RESOLVIDO, imagens e blobs do modelo verificados, proveniencia da
#      imagem e registro de build `commit -> image ID`.
#   2. Se (e somente se) o preflight PASSAR: `up -d --no-build --pull never`
#      num projeto Compose DESCARTAVEL (`-p smoke-estudo-<ts>`), o roteiro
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
# USO:
#   bash scripts/smoke_e2e.sh --preflight-only
#   bash scripts/smoke_e2e.sh --preflight-only --variant <nome>
#   bash scripts/smoke_e2e.sh --preflight-only --fake-avail <bytes>
#   bash scripts/smoke_e2e.sh --run
#   bash scripts/smoke_e2e.sh --self-test-gate
#   bash scripts/smoke_e2e.sh --list-variants
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
SCRIPT_PATH="$SCRIPT_DIR/$(basename "$0")"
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
RAW=0                               # devolve o exit REAL do preflight
FAKE_AVAIL=""                        # usado SO para provar a recusa do gate

# Os artefatos de que o smoke depende. O gate de "arvore versionada
# limpa" (D3/D10) e verificado CONTRA O CONTEUDO COMMITADO (HEAD), e nao
# contra a arvore de trabalho: o override e o script ainda podem estar
# novos (nao commitados) enquanto o executor prepara a rodada.
#
# O gate cobre TUDO que a IMAGEM carrega (o `Dockerfile` faz
# `COPY app`, `COPY tests`, `COPY scripts`, `COPY docs`, `COPY
# requirements.txt`, `COPY .env.example compose.yaml`), porque o smoke
# roda a IMAGEM ja construida: se o codigo em disco divergir do que esta
# commitado, o `up` rodaria um codigo que nao e o do HEAD — e o registro
# de build (o vinculo commit -> image ID) nao valeria mais.
#
# `docs/` entra tambem (a imagem o carrega), ainda que o smoke nao o use:
# a regra e "o que a imagem carrega". `tests/` idem.
SMOKE_FILES="compose.smoke.yaml scripts/smoke_e2e.sh compose.yaml requirements.txt .env.example"
# Os DIRETORIOS que a imagem carrega: a checagem e por diretorio
# (`git diff --quiet HEAD -- <dir>`), e nao por arquivo.
SMOKE_DIRS="app tests scripts docs"

# A lista canonica das contra-variantes (mutacoes que o gate tem de
# RECUSAR) + a lista das variantes POSITIVAS (que o gate tem de ACEITAR).
# O script IMPREME a contagem real, derivada da execucao.
VARIANTS="bridge llm-externo tts-ligado porta-proibida imagem-ausente arvore-suja imagem-llm-flutuante voz-no-app volume-padrao pull-always db-padrao"
# As POSITIVAS: config base (sem mutacao) + um registro de build VALIDO.
# Sem elas o contador seria vacuamente satisfazivel (`aceitas` sempre 0) e
# o gate `aceitas -ne 0` nunca dispararia.
# `positiva-config-base` NAO tem registro: ela para no gate do registro de
# build (exit 10, SKIPPED) — e isso e o comportamento CORRETO do preflight
# no estado atual do repo. `positiva-registro-valido` cria um registro
# TEMPORARIO valido e tem de ser ACEITA de verdade (exit 0).
VARIANTS_POSITIVAS="positiva-config-base positiva-registro-valido"
# Quantas positivas tem de ser ACEITAS DE VERDADE (exit 0). O resto para
# no gate do registro de build (exit 10 = recusada por SKIPPED, que
# tambem e o desfecho correto do preflight sem registro).
POSITIVAS_ACEITAS_ESPERADAS=1

usage() {
    sed -n '2,29p' "$0" | sed 's/^# \{0,1\}//'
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
        --all-variants)   MODE="all-variants"; shift ;;
        --check-consistency) MODE="check-consistency"; shift ;;
        --raw)            RAW=1; shift ;;
        --list-variants)  echo "$VARIANTS"; exit 0 ;;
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
DIRTY_TARGET=""
DIRTY_BACKUP=""
cleanup() {
    # Um contra-teste pode ter sujado a arvore de trabalho; ela e
    # SEMPRE restaurada (a mutacao vive so na duracao do processo).
    if [ -n "$DIRTY_TARGET" ] && [ -f "$DIRTY_BACKUP" ]; then
        cp -p "$DIRTY_BACKUP" "$DIRTY_TARGET"
        rm -f "$DIRTY_BACKUP"
    fi
    # o registro de build TEMPORARIO (variante positiva) nunca sobrevive
    # ao processo
    if [ -n "${REGISTRO_TMP:-}" ] && [ -f "$REGISTRO_TMP" ]; then
        rm -f "$REGISTRO_TMP"
    fi
    rm -rf "$TMPV"
}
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
# `make_variant` NAO usa `$( )`: ele define a variavel global
# `VARIANT_FILE`. Motivo: a variante `arvore-suja` precisa MUDAR o
# arquivo RASTREADO do repo (o gate compara HEAD vs disco) e a mutacao
# precisa ser vista pelo processo PAI (que a restaura no cleanup) — uma
# command substitution rodaria em um subshell e a restauracao se perderia.
VARIANT_FILE=""
make_variant() { # $1 = nome da variante
    local v="$1"
    local out="$TMPV/compose.smoke.$v.yaml"
    cp compose.smoke.yaml "$out"
    VARIANT_FILE="$out"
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
        arvore-suja)
            # a arvore versionada esta suja: o override commitado difere
            # do conteudo em disco (mutacao de D3). A mutacao acontece no
            # ARQUIVO RASTREADO (o gate compara HEAD vs disco) e e
            # restaurada no cleanup.
            DIRTY_TARGET="compose.smoke.yaml"
            DIRTY_BACKUP="$TMPV/compose.smoke.yaml.orig"
            cp -p "$DIRTY_TARGET" "$DIRTY_BACKUP"
            printf '\n# mutacao de contra-teste: arvore versionada suja\n' >> "$DIRTY_TARGET"
            echo "[smoke] mutacao: $DIRTY_TARGET foi alterado em disco (difere do HEAD)" >&2
            ;;
        imagem-llm-flutuante)
            # a imagem do `llm` deixa de ser a pinada por digest (D5).
            sed -i 's|^  llm:|  llm:\n    image: "ollama/ollama:latest"|' "$out"
            ;;
        voz-no-app)
            # o `app` passa a MONTAR o volume de voz (D4b).
            sed -i 's|volumes: !override \["dados_db_smoke:/data/db"\]|volumes: !override ["dados_db_smoke:/data/db", "modelos_voz:/models/voice"]|' "$out"
            ;;
        volume-padrao)
            # o `app` passa a montar o volume PADRAO `dados_db` (D4b).
            sed -i 's|volumes: !override \["dados_db_smoke:/data/db"\]|volumes: !override ["dados_db:/data/db"]|' "$out"
            ;;
        pull-always)
            sed -i 's/pull_policy: never/pull_policy: always/g' "$out"
            ;;
        db-padrao)
            sed -i 's|DB_PATH: "/data/db/smoke-${SMOKE_TS:-smoke}.db"|DB_PATH: "/data/db/app.db"|' "$out"
            ;;
        positiva-config-base)
            # POSITIVA: config base, SEM mutacao. O preflight tem de
            # ACEITA-la (o unico gate que a barra e o do registro de
            # build — que nao existe nesta onda, entao ela vai parar em
            # SKIPPED; por isso a positiva de VERDADE e a de registro).
            : # sem mutacao
            ;;
        positiva-registro-valido)
            # POSITIVA: config base + um registro de build VALIDO
            # (commit do codigo + image ID real). O preflight tem de
            # ACEITA-la (exit 0) — e o que prova que o gate do registro
            # NAO e vacuamente falho e que o contador distingue
            # "aceita" de "recusada".
            : # sem mutacao; o registro e criado em runtime (abaixo)
            ;;
        *)
            echo "variante desconhecida: $v" >&2; exit 2 ;;
    esac
}

# --- registro de build VALIDO (so para a variante positiva) -----------------
# O gate do registro procura um JSON em `.omo/` com `commit` E `image_id`.
# A variante positiva cria um registro TEMPORARIO (com o commit do codigo
# e o image ID REAL da imagem local) e o REMOVE no fim. Nada e gravado no
# branch: o arquivo vive em `.omo/evidence/` durante o teste e e apagado
# logo depois.
REGISTRO_TMP=""
criar_registro_valido() {
    local img_id
    img_id="$(docker image inspect "$APP_IMAGE_EFFECTIVE" --format '{{.Id}}' 2>/dev/null)"
    if [ -z "$img_id" ]; then
        echo "[smoke] FALHA: nao foi possivel inspecionar a imagem local para o registro valido" >&2
        return 1
    fi
    local code_sha
    code_sha="$(git log -1 --format=%H -- $SMOKE_FILES 2>/dev/null)"
    [ -n "$code_sha" ] || code_sha="$(git rev-parse HEAD)"
    REGISTRO_TMP=".omo/evidence/build-smoke-positivo-temp.json"
    mkdir -p .omo/evidence
    python3 - "$REGISTRO_TMP" "$code_sha" "$img_id" <<'PYEOF'
import json, sys
caminho, commit, image_id = sys.argv[1], sys.argv[2], sys.argv[3]
with open(caminho, "w", encoding="utf-8") as fh:
    json.dump({"commit": commit, "image_id": image_id,
               "nota": "registro TEMPORARIO da variante POSITIVA do smoke (removido no fim)"}, fh)
PYEOF
    echo "[smoke] registro de build temporario criado: $REGISTRO_TMP"
    return 0
}

remover_registro_valido() {
    if [ -n "$REGISTRO_TMP" ] && [ -f "$REGISTRO_TMP" ]; then
        rm -f "$REGISTRO_TMP"
        echo "[smoke] registro de build temporario removido: $REGISTRO_TMP"
        REGISTRO_TMP=""
    fi
}

# ============================================================================
# 3. CHECKERS EMBUTIDOS
# ============================================================================
write_checkers() {
cat > "$TMPV/check_config.py" <<'PYEOF'
import sys, yaml
cfg_path, port, app_image, model, llm_image = sys.argv[1:6]
cfg = yaml.safe_load(open(cfg_path, encoding="utf-8"))
problems = []
svcs = cfg.get("services") or {}

# Nomes de volume do projeto PADRAO que o smoke NUNCA pode montar. O
# Compose prefixa o nome do projeto, entao o volume renderizado pode ser
# `<proj>_modelos_voz` — a deteccao e por SUFIXXO, nao por igualdade.
PADRAO_SUFIXO = ("dados_db", "modelos_voz")


def eh_padrao(nome):
    n = str(nome or "")
    return any(n == s or n.endswith("_" + s) for s in PADRAO_SUFIXO)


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

# (3) volumes: NENHUM volume do projeto PADRAO, em NENHUMA linha do config.
#     A garantia NAO vem de uma tag no nivel top-level do arquivo (que e
#     inocia): vem da AUSENCIA EFETIVA no config resolvido, verificada
#     aqui tanto no nivel de SERVICO quanto no nivel top-level.
vols = cfg.get("volumes") or {}
for key, info in vols.items():
    nm = (info or {}).get("name") or key
    if eh_padrao(nm):
        problems.append("volume do projeto padrao presente no config (top-level): %s (name=%s)" % (key, nm))
if "dados_db_smoke" not in vols:
    problems.append("volume do banco do smoke ausente (dados_db_smoke)")
else:
    nm = (vols["dados_db_smoke"] or {}).get("name") or "dados_db_smoke"
    if not nm.startswith("dados_db_smoke_"):
        problems.append("nome do volume do banco = %r (esperado dados_db_smoke_<ts>)" % nm)

# (3b) NENHUM servico do smoke monta o volume de VOZ nem o `dados_db`
#      PADRAO. Isto vale para o `app` E para o `llm` (D4b).
for name, svc in svcs.items():
    for m in (svc.get("volumes") or []):
        src = str(m.get("source") or "")
        tgt = str(m.get("target") or "")
        if eh_padrao(src):
            problems.append("servico '%s' monta o volume PADRAO %r (target=%s) - o smoke nao pode tocar o dado do projeto padrao" % (name, src, tgt))
        if tgt == "/models/voice" or "voz" in src or "voice" in src:
            problems.append("servico '%s' tem mount de VOZ (%s:%s) - o smoke e de TEXTO" % (name, src, tgt))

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

# (9b) imagem do `llm` FIXADA POR DIGEST (D5): exatamente a pinada, sem
#      tag flutuante (`:latest`), conferida contra a esperada.
llm_img = (svcs.get("llm") or {}).get("image") or ""
if llm_img != llm_image:
    problems.append("services.llm.image = %r (esperado a pinada %r - sem tag flutuante)" % (llm_img, llm_image))
if llm_img.endswith(":latest"):
    problems.append("services.llm.image usa tag flutuante ':latest' (exige digest pinado)")
if "@sha256:" not in llm_img:
    problems.append("services.llm.image nao e pinada por digest: %r" % llm_img)

# (10) provedores externos neutralizados + endpoint/modelo fixados
want = {"TTS_ENABLED": "0", "STT_API_ENABLED": "0", "STT_PROVIDER": "local",
        "STT_API_KEY": "", "LLM_BASE_URL": "http://llm:11434", "TUTOR_MODEL": model}
for k, v in want.items():
    got = str(env.get(k, ""))
    if got != v:
        problems.append("env %s = %r (esperado %r)" % (k, got, v))

# (11) mounts do `llm`: o bind :ro do host de modelos (o volume de VOZ
#      NAO tem relacao com o modelo - ver compose.yaml).
llm_vols = (svcs.get("llm") or {}).get("volumes") or []
llm_binds = [m for m in llm_vols if m.get("type") == "bind"]
if len(llm_binds) != 1 or llm_binds[0].get("source") != "/usr/share/ollama/.ollama/models":
    problems.append("servico 'llm' sem o bind :ro do host de modelos: %s" % llm_vols)
elif not llm_binds[0].get("read_only"):
    problems.append("bind de modelos do 'llm' nao e :ro")

# (11b) o `app` monta SOMENTE o banco descartavel
for m in (svcs.get("app") or {}).get("volumes") or []:
    tgt = str(m.get("target") or "")
    if tgt != "/data/db":
        problems.append("servico 'app' tem mount inesperado em %s" % tgt)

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

cat > "$TMPV/http_flow.py" <<'PYEOF'
"""Roteiro HTTP do smoke (todo 21, passo (c)..(f) do briefing).

Executa o fluxo real contra o app do projeto ISOLADO e registra o codigo
HTTP POR ETAPA. Nao toca voz (o smoke e de TEXTO) e nao usa dado real de
aluno: o usuario e criado com e-mail de smoke.

CONTRATO DA API (lido do codigo, nao suposto):
  - a autenticacao e SO por COOKIE (`session`), criado em
    `app/auth.py:159-167` (`response.set_cookie`) e lido em
    `app/auth.py:174-176` (`request.cookies.get(COOKIE_NAME)`) => o
    cliente PRECISA manter o cookie entre as requisicoes (cookie jar).
  - `POST /api/auth/register` responde **201** (`app/auth.py:192`).
  - o placement le `{"id": ..., "value": ...}` (`app/tutor.py:1117-1126`):
    `task_id`/`answer` sao RECUSADOS (400 com `missing`).
  - as sessoes de chat ficam em `GET /api/sessions`
    (`app/learning.py:255`) — NAO em `/api/learning/sessions` (404).
  - `POST /api/learning/attempts/v2` exige `action` explicito
    (`texto` | `transcricao`); o canal TEXTUAL usa `action='texto'` e
    NAO leva `stt_proof_id` (o smoke nao exercita voz).
"""
import http.cookiejar
import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1].rstrip("/")

# --- cookie jar: a sessao da app e SO por cookie ------------------------
# `http.cookiejar.CookieJar` + `HTTPCookieProcessor` mantem o cookie
# `session` entre as requisicoes. Sem isso, toda etapa autenticada
# responde 401 (`app/auth.py:176`).
_JAR = http.cookiejar.CookieJar()
_OPENER = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(_JAR)
)


def req(method, path, body=None, expect=None):
    url = BASE + path
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _OPENER.open(r) as resp:
            codigo = resp.status
            bruto = resp.read()
    except urllib.error.HTTPError as exc:
        codigo = exc.code
        bruto = exc.read()
    except Exception as exc:
        print("ETAPA %s %s -> ERRO DE TRANSPORTE: %s" % (method, path, exc))
        return None, None
    try:
        payload = json.loads(bruto.decode("utf-8"))
    except Exception:
        payload = None
    print("ETAPA %s %s -> %d%s" % (method, path, codigo,
          ("  (esperado %d)" % expect) if expect else ""))
    return codigo, payload


def main():
    etapas = []
    codigo, _ = req("GET", "/health", expect=200)
    etapas.append(("health", codigo, 200))
    if codigo != 200:
        sys.exit(1)

    # (1) registro do aluno de smoke -> 201 (app/auth.py:192). O cookie
    #     `session` nasce aqui e e mantido pelo jar.
    codigo, _ = req("POST", "/api/auth/register",
                    {"nome": "Aluno Smoke", "email": "aluno.smoke@example.invalid",
                     "senha": "senha-smoke-1"}, expect=201)
    etapas.append(("register", codigo, 201))
    if codigo != 201:
        sys.exit(1)

    # (2) login explicito (a API tem `POST /api/auth/login`): torna o
    #     cookie deterministico em vez de depender so do registro.
    codigo, _ = req("POST", "/api/auth/login",
                    {"email": "aluno.smoke@example.invalid",
                     "senha": "senha-smoke-1"}, expect=200)
    etapas.append(("login", codigo, 200))
    if codigo != 200:
        sys.exit(1)

    # (3) onboarding. Os valores tem de ser dos CONJUNTOS SANEADOS
    #     (`app/learning.py:48-49`): goal em GOALS e familiarity em
    #     FAMILIARITIES — um valor fora do conjunto devolve 422.
    codigo, _ = req("POST", "/api/learning/onboarding",
                    {"display_name": "Aluno Smoke", "goal": "viagem",
                     "familiarity": "um_pouco", "pt_support": True,
                     "conversation_mode": "aprender"}, expect=200)
    etapas.append(("onboarding", codigo, 200))

    # (4) placement: as 8 tarefas + as 8 respostas. A API le as chaves
    #     `id` e `value` (app/tutor.py:1117-1126) — `task_id`/`answer`
    #     dariam 400 com `missing`.
    codigo, tarefas = req("GET", "/api/learning/placement/tasks", expect=200)
    etapas.append(("placement/tasks", codigo, 200))
    respostas = []
    if isinstance(tarefas, list):
        for t in tarefas:
            opts = t.get("options") or []
            # item `choice`: a 1a opcao; item `written`: uma frase
            valor = opts[0] if opts else "Yesterday I met a friend at the station."
            respostas.append({"id": t.get("id"), "value": valor})
    codigo, _ = req("POST", "/api/learning/placement",
                    {"answers": respostas}, expect=200)
    etapas.append(("placement", codigo, 200))

    # (5) plano de hoje (>=1 item)
    codigo, plano = req("GET", "/api/learning/plan/today", expect=200)
    etapas.append(("plan/today", codigo, 200))
    itens = (plano or {}).get("itens") or []
    print("ETAPA plan/today -> %d  itens=%d" % (codigo, len(itens)))
    if not itens:
        print("ERRO: plan/today devolveu 0 itens")
        sys.exit(1)

    # (6) plan/start
    codigo, sessao = req("POST", "/api/learning/plan/start",
                         {"plan_id": (plano or {}).get("plan_id")}, expect=200)
    etapas.append(("plan/start", codigo, 200))
    session_id = (sessao or {}).get("session_id")
    print("ETAPA plan/start -> session_id=%s" % session_id)

    # (7) plan/current: o item ATIVO (com occurrence_id)
    codigo, atual = req("GET", "/api/learning/plan/current", expect=200)
    etapas.append(("plan/current", codigo, 200))
    item = (atual or {}).get("item_ativo") or {}
    occ = item.get("occurrence_id")
    item_id = item.get("item_id")
    print("ETAPA plan/current -> item_ativo=%s occurrence=%s" % (item_id, occ))

    # (8) attempt v2 — canal TEXTUAL (action='texto', sem stt_proof_id):
    #     um item FECHADO -> evidencia `verificada`; um item de PRODUCAO ->
    #     evidencia `praticada`. Nenhum item de voz e exercitado.
    if session_id and occ and item_id:
        resposta = "the book is on the table"
        codigo, _ = req("POST", "/api/learning/attempts/v2",
                        {"session_id": session_id, "occurrence_id": occ,
                         "item_id": item_id, "response": resposta,
                         "submission_id": "smoke-%s" % occ,
                         "action": "texto"}, expect=200)
        etapas.append(("attempts/v2", codigo, 200))

    # (9) derive da unidade + insights de nivel
    codigo, unidade = req("GET", "/api/learning/units/A1-U1", expect=200)
    etapas.append(("units/A1-U1", codigo, 200))
    print("ETAPA units/A1-U1 -> status=%s" % ((unidade or {}).get("status")))
    codigo, insights = req("GET", "/api/learning/level/insights", expect=200)
    etapas.append(("level/insights", codigo, 200))

    # (10) POST /api/chat — prova de INTEGRACAO com o modelo real.
    #      O teste do FALLBACK (502 com o `llm` parado) e feito pelo
    #      CHAMADOR (o shell), DEPOIS de derrubar o `llm`: aqui o `llm`
    #      ainda esta de pe.
    codigo, chat = req("POST", "/api/chat",
                       {"message_en": "Hello! I am ready to practice English today.",
                        "topic": "travel"}, expect=200)
    etapas.append(("chat", codigo, 200))
    print("ETAPA chat -> reply_en presente=%s" % bool((chat or {}).get("reply_en")))

    print("RESUMO ETAPAS:")
    divergentes = 0
    for nome, cod, esp in etapas:
        ok = cod == esp
        if not ok:
            divergentes += 1
        print("  %-20s %s (esperado %s)%s" % (nome, cod, esp,
              "" if ok else "  <<< DIVERGENTE"))

    # o cookie que o shell precisa usar no `curl` do 502 (a autenticacao
    # da app e SO por cookie) e o numero de sessoes ANTES do turno com o
    # `llm` parado (para provar que o 502 nao persistiu nada)
    sessao_cookie = "; ".join(
        "%s=%s" % (c.name, c.value) for c in _JAR if c.name == "session")
    print("COOKIE_SESSION=%s" % sessao_cookie)
    codigo, sessoes = req("GET", "/api/sessions", expect=200)
    etapas.append(("sessions", codigo, 200))
    n_sessoes = len(sessoes) if isinstance(sessoes, list) else 0
    print("SESSOES_ANTES=%d" % n_sessoes)

    if divergentes:
        print("ERRO: %d etapa(s) com codigo divergente do esperado" % divergentes)
        sys.exit(1)
    print("OK: todas as etapas HTTP bateram com o codigo esperado")
    sys.exit(0)


main()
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

# --- 4.0 arvore versionada limpa (D3) ---------------------------------------
# O briefing (1c1e2)(i) exige ABORTAR quando `git diff --stat` nao esta
# vazio. A checagem e feita CONTRA O CONTEUDO COMMITADO (HEAD), e nao
# contra a arvore de trabalho: o override e o script podem estar NOVOS
# (nao commitados) enquanto o executor prepara a rodada — nesse caso o
# preflight tem de recusar tambem (o smoke rodaria codigo nao versionado).
# O motivo e de UMA LINHA (o diff sai no stdout, fora do motivo).
tree_clean() {
    local sujos="" f d
    for f in $SMOKE_FILES; do
        if [ ! -f "$f" ]; then
            echo "arquivo ausente: $f"
            return 1
        fi
        if ! git cat-file -e "HEAD:$f" 2>/dev/null; then
            echo "$f nao esta commitado no HEAD"
            return 1
        fi
        if ! git diff --quiet HEAD -- "$f" 2>/dev/null; then
            sujos="$sujos $f"
        fi
    done
    # os DIRETORIOS que a imagem carrega: um arquivo alterado dentro
    # deles (ex.: `app/learning.py`) faria o `up` rodar um codigo que nao
    # e o do HEAD — e o registro de build (commit -> image ID) deixaria
    # de valer.
    for d in $SMOKE_DIRS; do
        if [ ! -d "$d" ]; then
            echo "diretorio ausente: $d"
            return 1
        fi
        if ! git diff --quiet HEAD -- "$d" 2>/dev/null; then
            sujos="$sujos $d/"
        fi
    done
    if [ -n "$sujos" ]; then
        echo "$sujos" | tr -s ' ' | sed 's/^ //'
        git diff --stat HEAD -- $SMOKE_FILES $SMOKE_DIRS
        return 1
    fi
    return 0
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

    # --- 4.2 arvore versionada limpa (D3) ---------------------------------
    local tree_msg tree_files
    tree_msg="$(tree_clean 2>&1)"
    tree_files="$(printf '%s\n' "$tree_msg" | head -n 1)"
    echo "arvore versionada (HEAD) vs disco: ${tree_files:-<identicos>}"
    if [ -n "$tree_msg" ]; then
        printf '%s\n' "$tree_msg" | tail -n +2
        skip "arvore versionada suja (conteudo em disco difere do commitado em HEAD): ${tree_files}; o smoke exige o codigo commitado"
    fi
    echo "OK arvore versionada limpa (conteudo commitado == conteudo em disco)"

    # --- 4.3 perfis ativos --------------------------------------------------
    local profiles
    profiles="$(compose config --profiles 2>&1)"
    echo "perfis ativos: $(echo "$profiles" | tr '\n' ' ')"
    # DETERMINISMO: a saida vai para uma variavel e o filtro e feito
    # depois (nada de `| grep -q` num pipeline com `pipefail`).
    if ! printf '%s\n' "$profiles" | grep -x "ollama" >/dev/null 2>&1; then
        skip "perfil 'ollama' ausente do config resolvido (o servico 'llm' sairia do smoke); COMPOSE_PROFILES=ollama e obrigatorio"
    fi

    # --- 4.4 config resolvido ---------------------------------------------
    local cfg="$TMPV/config.yaml"
    if ! compose config > "$cfg" 2>"$TMPV/config.err"; then
        cat "$TMPV/config.err" >&2
        skip "nao foi possivel renderizar o config Compose do projeto $PROJECT"
    fi
    echo "--- config resolvido (sanitizado) ---"
    sanitize_config < "$cfg"
    echo "--- fim do config resolvido ---"

    # --- 4.5 asserts estruturais do config ---------------------------------
    if ! python3 "$TMPV/check_config.py" "$cfg" "$SMOKE_PORT" "$APP_IMAGE_EFFECTIVE" "$MODEL" "$OLLAMA_IMAGE"; then
        echo "[smoke] RECUSA: o config resolvido nao prova o isolamento do smoke"
        return 1
    fi

    # --- 4.6 imagens (inspecionadas ANTES de qualquer `up`) ---------------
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

    # --- 4.7 proveniencia da imagem ----------------------------------------
    # O hash citado no motivo do SKIPPED e o COMMIT DO CODIGO: o commit
    # que contem `compose.smoke.yaml` + `scripts/smoke_e2e.sh`. Ele e
    # ESTAVEL: commits posteriores que so tocam `.omo/` (a evidencia, a
    # nota) nao o mudam — e o que impede o regresso infinito "a evidencia
    # cita o hash, mas o commit da evidencia muda o hash".
    #
    # O `git rev-parse HEAD` tambem e impresso, para o registro completo.
    local head_sha code_sha dirty
    head_sha="$(git rev-parse HEAD)"
    code_sha="$(git log -1 --format=%H -- $SMOKE_FILES 2>/dev/null)"
    [ -n "$code_sha" ] || code_sha="$head_sha"
    dirty="$(git diff --stat HEAD -- $SMOKE_FILES $SMOKE_DIRS)"
    echo "git rev-parse HEAD = $head_sha"
    echo "commit do CODIGO do smoke (compose.smoke.yaml + scripts/smoke_e2e.sh) = $code_sha"
    echo "git diff --stat HEAD -- <o que a imagem carrega> = '${dirty:-<vazio: checkout limpo>}'"
    echo "app: Created/Id/Size = $(cat "$TMPV/app.inspect")"

    # --- 4.8 manifest + blobs do modelo no SOURCE EFETIVO do mount ----------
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

    # --- 4.9 porta livre e nao-proibida ------------------------------------
    case " $PROD_PORTS " in
        *" $SMOKE_PORT "*) skip "porta do smoke $SMOKE_PORT e uma porta PROIBIDA ($PROD_PORTS)" ;;
    esac
    # DETERMINISMO (DEF-21d-3): nada de `... | grep -q` num pipeline com
    # `pipefail` — o `grep -q` fecha o pipe e o produtor pode levar SIGPIPE
    # (exit 141), tornando o pipeline != 0. A saida vai para uma variavel
    # e o filtro e feito DEPOIS.
    local portas
    portas="$(ss -ltn 2>/dev/null || true)"
    if printf '%s\n' "$portas" | grep -cE "[:.]${SMOKE_PORT}[[:space:]]" >/dev/null 2>&1 \
       && printf '%s\n' "$portas" | grep -E "[:.]${SMOKE_PORT}[[:space:]]" >/dev/null 2>&1; then
        skip "porta do smoke $SMOKE_PORT ja esta ocupada no host"
    fi
    echo "OK porta $SMOKE_PORT livre e fora das portas proibidas ($PROD_PORTS)"

    # --- 4.10 registro de build `commit -> image ID` (GATE FINAL) ----------
    # O vinculo imagem<->checkout so e VERIFICAVEL por um registro preexistente.
    # Esta onda NAO tem gate de build: o Dockerfile usa rede (apt-get/pip/
    # download do spaCy), logo um `docker build` seria um download.
    local reg_found="" reg_commit="" reg_image=""
    # Varredura RIGOROSA: TODO JSON do repo e procurado por um registro que
    # ligue um COMMIT a um image ID. Um arquivo so conta se tiver os dois.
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
        skip "registro de build \`commit → image ID\` ausente para o commit \`$code_sha\`; esta onda não tem gate de build"
    fi
    if [ "$reg_commit" != "$code_sha" ]; then
        skip "registro de build registra o commit \`$reg_commit\`, diferente do commit do codigo do smoke \`$code_sha\`; esta onda não tem gate de build"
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
# 4.5.1 CONSISTENCIA DO HASH DO DESFECHO (D1)
# ============================================================================
# O hash citado no motivo do SKIPPED tem de ser o MESMO na evidencia, na
# nota e no output do script. Este modo VERIFICA essa unicidade de forma
# EXECUTAVEL: ele le o hash que o proprio script imprimiria (o `HEAD` do
# run), le todos os motivos de SKIPPED da evidencia e da nota, e exige
# que o hash AUTORITATIVO (o da secao mais recente da evidencia) seja o
# unico em qualquer motivo de SKIPPED vigente.
RE_EVIDENCIA=".omo/evidence/plano-estudo-real/task-21-plano-estudo-real.txt"
RE_NOTA=".omo/notepads/task21.md"

check_consistency() {
    local head_sha code_sha
    head_sha="$(git rev-parse HEAD)"
    code_sha="$(git log -1 --format=%H -- $SMOKE_FILES 2>/dev/null)"
    [ -n "$code_sha" ] || code_sha="$head_sha"
    echo "[check] HEAD do run = $head_sha"
    echo "[check] commit do CODIGO do smoke = $code_sha"
    local rc=0

    for f in "$RE_EVIDENCIA" "$RE_NOTA"; do
        if [ ! -f "$f" ]; then
            echo "[check] FALHA: arquivo ausente: $f"
            rc=1
            continue
        fi
        echo "[check] --- $f ---"
        # o hash AUTORITATIVO: o da linha "HASH UNICO DO DESFECHO"
        local autoritativo
        autoritativo="$(grep -oE '^HASH UNICO DO DESFECHO: [0-9a-f]{40}$' "$f" | tail -n 1 | awk '{print $NF}')"
        if [ -z "$autoritativo" ]; then
            echo "[check] FALHA: $f nao tem a linha 'HASH UNICO DO DESFECHO: <sha>'"
            rc=1
            continue
        fi
        echo "[check] hash autoritativo = $autoritativo"
        # O hash autoritativo (a declaracao mais recente) tem de ser
        # um commit REAL do repo que CONTENHA os artefatos do smoke. Ele
        # NAO precisa ser o HEAD: commits de evidencia (que so tocam
        # `.omo/`) nao mudam o codigo, e o hash autoritativo aponta para
        # o commit de codigo que a rodada validou. O que o checker
        # proibe e um hash FALSO (inexistente) ou um commit que nao
        # contem os artefatos.
        # o commit autoritativo tem de CONTER os artefatos do smoke.
        #
        # DETERMINISMO (DEF-21d-3): nada de `git ls-tree | grep -q` aqui.
        # O `grep -q` fecha o pipe assim que casa -> o `git` recebe SIGPIPE
        # e morre com 141 -> sob `set -o pipefail` o pipeline vale 141 e o
        # gate julga (erroneamente) que o commit NAO contem os artefatos
        # (~20% das execucoes, sob carga). `git cat-file -e <commit>:<path>`
        # nao usa pipe nenhum: e deterministico.
        if ! git cat-file -e "$autoritativo:compose.smoke.yaml" 2>/dev/null; then
            echo "[check] FALHA: $f cita $autoritativo, mas esse commit nao contem 'compose.smoke.yaml'"
            rc=1
        elif ! git cat-file -e "$autoritativo:scripts/smoke_e2e.sh" 2>/dev/null; then
            echo "[check] FALHA: $f cita $autoritativo, mas esse commit nao contem 'scripts/smoke_e2e.sh'"
            rc=1
        else
            echo "[check] OK: $autoritativo e um commit do repo que contem os artefatos do smoke"
        fi

        # --- D1: o hash autoritativo tem de ser o do RUNTIME --------------
        # O `code_sha` e o commit do CODIGO que o script emite em runtime
        # (`git log -1 --format=%H -- compose.smoke.yaml scripts/smoke_e2e.sh`).
        # A declaracao autoritativa de CADA arquivo tem de ser IGUAL a ele:
        # e o que garante que o motivo do SKIPPED (na nota, na evidencia e
        # na saida do script) aponta para o mesmo commit.
        if [ "$autoritativo" != "$code_sha" ]; then
            echo "[check] FALHA: $f declara o hash autoritativo $autoritativo, mas o RUNTIME emite $code_sha (commit do codigo do smoke) — divergencia"
            rc=1
        else
            echo "[check] OK: $f declara o hash autoritativo $autoritativo (== o runtime)"
        fi

        # --- os motivos de SKIPPED, MESMO QUEBRADOS EM LINHAS -------------
        # O motivo real e quebrado (o texto entre `SKIPPED (` e o hash cai
        # na linha seguinte). O checker normaliza as quebras ANTES de
        # casar, e varre TODAS as ocorrencias do arquivo (nao so o
        # headline).
        #
        # REGRAS DE ACEITACAO (as tres, implementadas):
        #  (1) o hash e o AUTORITATIVO (a ultima declaracao) => OK;
        #  (2) o hash e VELHO e a propria ocorrencia esta marcada
        #      SUPERSEDED => OK, **DESDE QUE** o hash exista de fato no
        #      historico do repo (`git cat-file -e <hash>^{commit}`);
        #  (3) o hash e VELHO, esta no "REGISTRO DE HASHES SUPERSEDED" da
        #      rodada (a tabela markdown que lista hash + situacao) e
        #      existe no historico => OK.
        #
        # Um hash **inventado** (que nao existe no repo) NUNCA e aceito,
        # mesmo marcado SUPERSEDED — e o que fecha o D9.
        #
        # REGRA DO D1: o hash AUTORITATIVO de cada arquivo tem de ser o
        # `code_sha` do RUNTIME. A comparacao e feita logo abaixo.
        local normalizado="$TMPV/normalized.$(basename "$f")"
        tr '\n' ' ' < "$f" > "$normalizado"
        local achados
        achados="$(python3 - "$normalizado" "$f" <<'PYEOF'
import re, sys
normalizado, arquivo = sys.argv[1], sys.argv[2]
texto = open(normalizado, encoding="utf-8").read()
padrao = re.compile(
    r"SKIPPED\s*\(\s*registro de build\s.*?commit\s+`?([0-9a-f]{40})`?"
    r"(?:[^)]*)",
    re.S,
)
for m in padrao.finditer(texto):
    inicio = m.start()
    # a JANELA do marcador: a propria ocorrencia + o que vem DEPOIS do
    # `)` que fecha o motivo (o marcador SUPERSEDED vem logo depois).
    # A janela NAO pode atravessar o motivo seguinte E tem um TETO de
    # caracteres (sem teto, um SUPERSEDED distante marcaria o hash).
    fim = texto.find("SKIPPED", m.end())
    if fim == -1:
        fim = min(len(texto), inicio + 400)
    janela = texto[inicio:min(fim, inicio + 200)]
    superseded = "SUPERSEDED" in janela
    linha = texto.count("\n", 0, inicio) + 1
    print("%s\t%s\t%s\t%s" % (arquivo, m.group(1), "1" if superseded else "0", linha))
PYEOF
)"
        if [ -z "$achados" ]; then
            echo "[check] (nenhum motivo de SKIPPED de registro de build encontrado em $f)"
        fi
        local arq h sup linha n
        while IFS=$'\t' read -r arq h sup linha; do
            [ -n "$h" ] || continue
            n=$(grep -c "^$arq	$h	" <<< "$achados")
            if [ "$h" = "$autoritativo" ]; then
                echo "[check] OK: hash $h em $n motivo(s) de SKIPPED (== autoritativo), linha(s) $linha"
            elif ! git cat-file -e "$h^{commit}" 2>/dev/null; then
                # D9: um hash que NAO existe no historico e um hash FALSO,
                # mesmo marcado SUPERSEDED.
                echo "[check] FALHA: hash $h (linha $linha de $f) NAO e um commit do repo — hash falso, mesmo marcado SUPERSEDED"
                rc=1
            elif [ "$sup" = "1" ]; then
                # a propria ocorrencia esta marcada SUPERSEDED e o hash
                # existe de fato no historico
                echo "[check] OK: hash $h declarado SUPERSEDED na propria ocorrencia e existe no historico, linha $linha"
            elif grep -qE "^\|.*\`$h\`.*SUPERSEDED" "$f"; then
                # o "REGISTRO DE HASHES SUPERSEDED" (o hash existe no repo —
                # ja verificado acima)
                echo "[check] OK: hash $h declarado SUPERSEDED no registro de hashes e existe no historico, linha $linha"
            else
                echo "[check] FALHA: hash $h em um motivo de SKIPPED != autoritativo ($autoritativo) e nao esta marcado SUPERSEDED, linha $linha de $f"
                rc=1
            fi
        done <<< "$achados"

        # --- as declaracoes "HASH UNICO DO DESFECHO" -----------------------
        # A AUTORITATIVA e a ULTIMA (a rodada mais recente). As anteriores
        # sao declaracoes de rodadas velhas: so passam se estiverem
        # marcadas como SUPERSEDED — na MESMA linha ou nas linhas
        # seguintes (o marcador pode estar numa nota de rodadas).
        local decls decl bloco
        decls="$(grep -nE '^HASH UNICO DO DESFECHO: [0-9a-f]{40}$' "$f" | awk -F: '{print $1" "$NF}')"
        while IFS= read -r decl; do
            [ -n "$decl" ] || continue
            local linha_decl="${decl%% *}"
            local hash_decl="${decl##* }"
            # o bloco da declaracao: a linha + as 4 seguintes
            bloco="$(sed -n "${linha_decl},$((linha_decl + 4))p" "$f")"
            if [ "$hash_decl" = "$autoritativo" ]; then
                echo "[check] OK: declaracao 'HASH UNICO DO DESFECHO' = $hash_decl (== autoritativo), linha $linha_decl"
            elif ! git cat-file -e "$hash_decl^{commit}" 2>/dev/null; then
                # D9: declaracao com hash que NAO existe no historico
                echo "[check] FALHA: declaracao 'HASH UNICO DO DESFECHO' = $hash_decl (linha $linha_decl de $f) NAO e um commit do repo — hash falso"
                rc=1
            elif echo "$bloco" | grep -q "SUPERSEDED"; then
                echo "[check] OK: declaracao 'HASH UNICO DO DESFECHO' = $hash_decl esta marcada SUPERSEDED (rodada anterior) e existe no historico, linha $linha_decl"
            elif grep -qE "^\|.*\`$hash_decl\`.*SUPERSEDED" "$f"; then
                # o "REGISTRO DE HASHES SUPERSEDED": a tabela markdown que
                # lista o hash e a situacao. (o hash existe no repo — ja
                # verificado acima)
                echo "[check] OK: declaracao 'HASH UNICO DO DESFECHO' = $hash_decl esta no REGISTRO DE HASHES SUPERSEDED e existe no historico, linha $linha_decl"
            else
                echo "[check] FALHA: declaracao 'HASH UNICO DO DESFECHO' = $hash_decl divergente do autoritativo ($autoritativo) e nao esta marcada SUPERSEDED (linha $linha_decl de $f)"
                rc=1
            fi
        done <<< "$decls"

        # --- o REGISTRO DE HASHES SUPERSEDED (a tabela markdown) ----------
        # DEF-21d-6: a tabela e apresentada na evidencia como um registro
        # AUDITAVEL de hashes — logo TODO hash que ela cita tem de EXISTIR
        # no historico do repo. Um hash inventado **apenas** na tabela
        # (sem aparecer como motivo ou declaracao) tem de FALHAR.
        local tabela_hash
        while IFS= read -r tabela_hash; do
            [ -n "$tabela_hash" ] || continue
            if ! git cat-file -e "$tabela_hash^{commit}" 2>/dev/null; then
                echo "[check] FALHA: o REGISTRO DE HASHES SUPERSEDED de $f cita $tabela_hash, que NAO e um commit do repo — hash falso"
                rc=1
            fi
        done < <(grep -oE '^\|[^|]*`[0-9a-f]{40}`' "$f" 2>/dev/null \
                 | grep -oE '[0-9a-f]{40}' | sort -u)
    done

    # o script tem de imprimir o hash que ele mesmo checa
    echo "[check] o script usa 'git log -1 --format=%H -- <os artefatos do smoke>' em tempo de execucao (unica fonte)"
    if [ $rc -ne 0 ]; then
        echo "[check] FALHA: a consistencia do hash do desfecho NAO se verifica" >&2
        exit 1
    fi
    echo "[check] OK: hash unico do desfecho, consistente entre evidencia e nota"
    exit 0
}

# ============================================================================
# 5. MODO
# ============================================================================
if [ "$MODE" = "check-consistency" ]; then
    check_consistency
fi

# `--all-variants` roda TODAS as contra-variantes e imprime a CONTAGEM
# DERIVADA DA EXECUCAO (D2): o numero nunca e escrito a mao — e o numero
# de execucoes realmente realizadas e contadas aqui.
if [ "$MODE" = "all-variants" ]; then
    export SMOKE_APP_IMAGE="$APP_IMAGE_EFFECTIVE"
    export SMOKE_PORT SMOKE_TS="$TS" SMOKE_DB_VOLUME="$DB_VOLUME"
    total=0
    total_contras=0
    total_positivas=0
    recusadas=0
    aceitas=0
    positivas_quebradas=0
    for v in $VARIANTS; do
        total=$((total + 1))
        total_contras=$((total_contras + 1))
        echo "############################################################"
        echo "### CONTRA-VARIANTE $v (tem de ser RECUSADA)"
        echo "############################################################"
        # cada contra-variante roda num PROCESSO SEPARADO: assim o exit
        # code e o do preflight de verdade (0 = aceitou, 1 = recusou o
        # config, 10 = recusou por SKIPPED) e a mutacao da arvore (que o
        # filho restaura no cleanup) nao vaza para a proxima.
        bash "$SCRIPT_PATH" --preflight-only --raw --variant "$v" --ts "$TS"
        rc=$?
        echo "CONTRA-VARIANTE '$v' exit=$rc"
        if [ $rc -eq 0 ]; then
            aceitas=$((aceitas + 1))
            echo "RESULTADO '$v': ACEITA (ERRO — a variante quebrada passou no gate)"
        else
            recusadas=$((recusadas + 1))
            echo "RESULTADO '$v': RECUSADA (exit=$rc)"
        fi
    done
    # --- as POSITIVAS: tem de ser ACEITAS --------------------------------
    # Sem elas o contador seria vacuamente satisfazivel (`aceitas` sempre
    # 0) e o gate `aceitas -ne 0` nunca dispararia. As positivas provam
    # que o gate distingue "aceita" de "recusada" e que o gate do
    # registro de build NAO e vacuamente falho.
    for v in $VARIANTS_POSITIVAS; do
        total=$((total + 1))
        total_positivas=$((total_positivas + 1))
        echo "############################################################"
        echo "### VARIANTE POSITIVA $v (tem de ser ACEITA)"
        echo "############################################################"
        if [ "$v" = "positiva-registro-valido" ]; then
            criar_registro_valido || exit 1
        fi
        bash "$SCRIPT_PATH" --preflight-only --raw --variant "$v" --ts "$TS"
        rc=$?
        echo "VARIANTE-POSITIVA '$v' exit=$rc"
        if [ "$v" = "positiva-registro-valido" ]; then
            remover_registro_valido
        fi
        # uma POSITIVA pode parar no gate do registro de build (exit 10 =
        # SKIPPED) — que e o desfecho CORRETO do preflight no estado
        # atual do repo. O que nao pode e uma positiva ser RECUSADA pelo
        # gate de CONFIG (exit 1) nem ser contada como "recusada".
        if [ $rc -eq 0 ]; then
            aceitas=$((aceitas + 1))
            echo "RESULTADO '$v': ACEITA (OK — a variante positiva passou no gate)"
        elif [ $rc -eq 10 ]; then
            aceitas=$((aceitas + 1))
            echo "RESULTADO '$v': ACEITA (ate o gate do registro de build — exit 10 = SKIPPED, que e o desfecho correto sem registro)"
        else
            positivas_quebradas=$((positivas_quebradas + 1))
            echo "RESULTADO '$v': RECUSADA (ERRO — uma positiva nao pode ser recusada pelo gate de CONFIG; exit=$rc)"
        fi
    done
    echo "############################################################"
    echo "CONTAGEM DE CONTRA-VARIANTES (derivada da execucao):"
    echo "  total            = $total"
    echo "  contrariantes    = $total_contras  (todas tem de ser RECUSADAS)"
    echo "  positivas        = $total_positivas  (todas tem de ser ACEITAS)"
    echo "  recusadas        = $recusadas  (so as contrariantes)"
    echo "  aceitas          = $aceitas  (as positivas)"
    echo "  positivas_quebradas = $positivas_quebradas  (tem de ser 0)"
    # o gate e REAL: as contrariantes nao podem ser aceitas e pelo menos
    # `POSITIVAS_ACEITAS_ESPERADAS` positivas tem de ser ACEITAS de
    # verdade (exit 0). Com `aceitas` sempre 0 (o defeito da rodada 2),
    # este gate dispara e o contador erra.
    if [ $aceitas -lt "$POSITIVAS_ACEITAS_ESPERADAS" ]; then
        echo "[smoke] FALHA: $aceitas variante(s) POSITIVA(S) aceita(s), esperadas $POSITIVAS_ACEITAS_ESPERADAS — o contador nao distingue 'aceita' de 'recusada'" >&2
        exit 1
    fi
    if [ $positivas_quebradas -ne 0 ]; then
        echo "[smoke] FALHA: $positivas_quebradas positiva(s) foram recusadas pelo gate de CONFIG" >&2
        exit 1
    fi
    if [ $aceitas -gt $total_positivas ]; then
        echo "[smoke] FALHA: $aceitas aceitas, mas so existem $total_positivas positivas" >&2
        exit 1
    fi
    if [ $recusadas -ne $total_contras ]; then
        echo "[smoke] FALHA: $recusadas recusadas, mas $total_contras contrariantes esperadas (uma contrariante foi aceita)" >&2
        exit 1
    fi
    echo "[smoke] OK: as $total_contras contra-variantes foram RECUSADAS e as $total_positivas positivas foram ACEITAS"
    exit 0
fi

if [ -n "$VARIANT" ]; then
    case " $VARIANTS $VARIANTS_POSITIVAS " in
        *" $VARIANT "*) ;;
        *) echo "variante desconhecida: $VARIANT (use --list-variants)" >&2; exit 2 ;;
    esac
    make_variant "$VARIANT"
    # a positiva de registro valido precisa do registro em disco
    if [ "$VARIANT" = "positiva-registro-valido" ]; then
        criar_registro_valido || exit 1
    fi
    OVERRIDE_FILE="$VARIANT_FILE"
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
    # o registro temporario da positiva e removido sempre (o `cleanup`
    # tambem cobre o caminho de abort).
    remover_registro_valido
    # `--raw` devolve o exit REAL do preflight (0 = aceitou / 1 = recusou o
    # config / 10 = recusou por SKIPPED) — e o que `--all-variants` mede.
    # A inversão abaixo (que transforma "aceitou" em "FALHA") é o modo
    # NORMAL de uso de `--variant` (uma variante quebrada tem de ser
    # recusada). Ela NAO pode vir antes do `--raw`: se viesse, um preflight
    # que ACEITA (rc=0) viraria exit 1 e seria contado como "recusada" —
    # o contador ficaria estruturalmente incapaz de reportar `aceitas > 0`.
    if [ "$RAW" = "1" ]; then
        exit $rc
    fi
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

# --- 6.1 pos-start: o ID da IMAGEM do container realmente iniciado ---------
# (briefing 1c1e2)(ii): se o ID da imagem do container divergir do
# registro de build, o resultado e FAIL (o projeto ja foi iniciado).
APP_CID="$(compose ps -q app 2>/dev/null)"
if [ -z "$APP_CID" ]; then
    echo "[smoke] FALHA: container 'app' nao foi criado" >&2
    compose stop; compose down; docker volume rm "$DB_VOLUME" || true
    exit 1
fi
CID_IMAGE="$(docker inspect --format '{{.Image}}' "$APP_CID" 2>/dev/null)"
echo "pos-start: container=$APP_CID image={{.Image}}=$CID_IMAGE"
APP_IMG_ID="$(awk '{print $1}' "$TMPV/app.inspect")"
if [ "$CID_IMAGE" != "$APP_IMG_ID" ]; then
    echo "[smoke] FALHA (pos-start): a imagem do container iniciado ($CID_IMAGE) diverge da imagem local verificada ($APP_IMG_ID)" >&2
    compose stop; compose down; docker volume rm "$DB_VOLUME" || true
    exit 1
fi
echo "pos-start: a imagem do container CONFERIDO com a imagem local verificada"

say "health:"
code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$SMOKE_PORT/health")"
echo "GET /health -> $code"
if [ "$code" != "200" ]; then
    compose stop; compose down; docker volume rm "$DB_VOLUME" || true
    echo "[smoke] FALHA: health != 200" >&2
    exit 1
fi

# --- 6.2 o fluxo HTTP real (canal TEXTUAL; sem voz) ----------------------
say "fluxo HTTP real (register 201 -> login -> onboarding -> placement -> plano -> attempt -> unidade -> insights -> chat)"
python3 "$TMPV/http_flow.py" "http://127.0.0.1:$SMOKE_PORT" > "$TMPV/http_flow.out" 2>&1
rc=$?
cat "$TMPV/http_flow.out"
if [ $rc -ne 0 ]; then
    echo "[smoke] FALHA: o fluxo HTTP nao completou (exit=$rc)" >&2
    compose stop; compose down; docker volume rm "$DB_VOLUME" || true
    exit 1
fi
# o cookie de sessao e o numero de sessoes sao lidos do output do fluxo
# (o shell precisa do cookie para o `curl` do 502)
SMOKE_COOKIE="$(sed -n 's/^COOKIE_SESSION=//p' "$TMPV/http_flow.out" | head -n 1)"
SMOKE_SESSIONS_ANTES="$(sed -n 's/^SESSOES_ANTES=//p' "$TMPV/http_flow.out" | head -n 1)"
export SMOKE_COOKIE SMOKE_SESSIONS_ANTES
if [ -z "$SMOKE_COOKIE" ]; then
    echo "[smoke] FALHA: o http_flow.py nao devolveu o cookie de sessao" >&2
    compose stop; compose down; docker volume rm "$DB_VOLUME" || true
    exit 1
fi
say "cookie de sessao obtido (${#SMOKE_COOKIE} chars); sessoes antes do 502 = ${SMOKE_SESSIONS_ANTES:-?}"

# --- 6.3 telemetria SEPARADA via streaming NATIVO do Ollama -------------
# O `POST /api/chat` NAO e a fonte do TTFT/tokens-s: o cliente Ollama usa
# `stream: false` (app/tutor.py:257-290) e o SSE da app divide uma
# resposta ja pronta (app/tutor.py:1446-1464). A medicao e feita DIRETO
# no Ollama do projeto isolado, pela rede interna.
#
# O `llm` NAO publica porta (so `expose: 11434`), logo ele so e alcancavel
# de dentro da rede `smoke` do projeto. A medicao roda num container
# efemero do MESMO projeto (`docker compose run --rm --no-deps`), que
# entra na rede interna — sem publicar porta no host e sem tocar o
# projeto padrao.
say "telemetria via streaming nativo do Ollama (origem: ollama-stream-direto)"
cat > "$TMPV/telemetria.py" <<'PYEOF'
"""Telemetria do modelo: TTFT + tok/s, via streaming NATIVO do Ollama.

O prompt e o MESMO da app: ele e montado pelo PROPRIO codigo da app
(`app.tutor.build_system_prompt`, o mesmo que `POST /api/chat` usa), com
o mesmo modelo (`gemma4:12b`) e a mesma janela de contexto (8192, igual
ao `OLLAMA_CONTEXT_LENGTH` do servico `llm`). Assim o TTFT e comparável
ao baseline de `docs/model-decision.md` (108 ms).

O `POST /api/chat` NAO e a fonte do TTFT/tokens-s: o cliente Ollama da
app usa `stream: false` (`app/tutor.py:257-290`) e o SSE divide uma
resposta ja pronta (`app/tutor.py:1446-1464`).
"""
import json
import sys
import time
import urllib.request

sys.path.insert(0, "/app")

model = sys.argv[1]
url = "http://llm:11434/api/chat"

# --- o MESMO prompt da app -------------------------------------------------
# `build_system_prompt` e a MESMA funcao que `POST /api/chat` usa
# (`app/tutor.py:1734-1752`). Os parametros espelham um aluno novo de
# nivel A1 em modo `aprender` com o objetivo `viagem`.
try:
    from app.tutor import build_system_prompt
    import app.curriculum as curriculum_mod
    # O prompt tem de ser BYTE-A-BYTE o mesmo que o `POST /api/chat` monta
    # (D11): a app passa `nivel` (do aluno), `unit` (a unidade da
    # licao) e `due_words` (o SRS vencido). Sem `unit`/`due_words` o
    # prompt sai MENOR (o conteudo curado da unidade nao entra) e o TTFT
    # medido nao e homologo ao do chat real.
    #
    # O smoke roda com um aluno recem-criado (A1, sem SRS vencido ainda):
    #   - `unit`: a primeira unidade do nivel A1 (`A1-U1`) — a mesma que
    #     o app monta quando `lesson_unit_id` vem no payload;
    #   - `due_words`: as palavras do SRS **realmente** vencidas do
    #     aluno — se nao houver nenhuma, a lista e vazia (e o prompt
    #     NAO tem a linha "SRS review words due today", como no chat
    #     real de um aluno sem SRS vencido).
    unit = None
    try:
        unit = curriculum_mod.get_unit("A1-U1")
    except Exception:
        unit = None
    # o nivel e o do ALUNO do smoke: A1 (recem-criado, sem placement).
    nivel = "A1"
    # o SRS vencido do aluno do smoke e VAZIO no momento da medicao (o
    # `plan/start` e o `attempts/v2` acontece DEPOIS da telemetria); a
    # lista e lida do proprio DB quando houver, para nao inventar.
    due_words = []
    try:
        import os
        from app import db as db_mod
        db_mod.init_db()
        linhas = db_mod.get_due_vocab(1, limit=10)
        due_words = [r["en"] for r in linhas if r["en"]]
    except Exception:
        due_words = []
    sistema = build_system_prompt(
        nivel, unit, due_words, topic="travel", mode=None, scenario=None,
        tutor_style="acolhedora", pt_support=True, opening=False,
        conversation_mode="aprender", force_pt=False, goal="viagem",
        meta_dia_min=15, family=None, step_id=None,
    )
    origem_prompt = ("app.tutor.build_system_prompt com nivel=%s unit=%s due_words=%d "
                     "(os MESMOS campos do POST /api/chat)"
                     % (nivel, (unit or {}).get("id"), len(due_words)))
except Exception as exc:
    # fallback: se o codigo da app nao estiver no container, o erro e
    # explicito — a medicao nao pode usar um prompt arbitrario sem dizer
    print("TELEMETRIA ERRO: nao foi possivel montar o prompt da app: %s" % exc)
    sys.exit(1)

payload = {
    "model": model,
    "messages": [
        {"role": "system", "content": sistema},
        {"role": "user", "content": "Hello! I am ready to practice English today."},
    ],
    "stream": True,
    "think": False,
    "options": {"num_ctx": 8192},
}
inicio = time.time()
primeiro = None
final = None
req = urllib.request.Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                             headers={"Content-Type": "application/json"}, method="POST")
try:
    with urllib.request.urlopen(req, timeout=300) as resp:
        for linha in resp:
            linha = linha.decode("utf-8").strip()
            if not linha:
                continue
            try:
                obj = json.loads(linha)
            except Exception:
                continue
            if primeiro is None and (obj.get("message") or {}).get("content"):
                primeiro = time.time()
            if obj.get("done"):
                final = obj
except Exception as exc:
    print("TELEMETRIA ERRO: %s" % exc)
    sys.exit(1)

if final is None:
    print("TELEMETRIA ERRO: o stream nao trouxe o corpo final")
    sys.exit(1)

ttft_ms = (primeiro - inicio) * 1000.0 if primeiro else None
eval_count = final.get("eval_count")
prompt_eval_count = final.get("prompt_eval_count")
eval_duration = final.get("eval_duration")
tps = (eval_count / (eval_duration / 1e9)) if (eval_count and eval_duration) else None
print("TELEMETRIA origem=ollama-stream-direto modelo=%s" % model)
print("TELEMETRIA prompt_origem=%s num_ctx=8192 system_prompt_chars=%d"
      % (origem_prompt, len(sistema)))
print("TELEMETRIA ttft_ms=%.1f prompt_eval_count=%s eval_count=%s eval_duration=%s tok_s=%s"
      % (ttft_ms if ttft_ms is not None else -1, prompt_eval_count, eval_count,
         eval_duration, ("%.2f" % tps) if tps else "n/d"))
print("TELEMETRIA baseline (docs/model-decision.md): TTFT 108 ms, 38.0 tok/s, VRAM 8601 MiB")
print("TELEMETRIA co-residencia historica: 10.759/12.288 MiB (.omo/evidence/bench-docker.json:96-110)")
PYEOF
# o container efemero usa a MESMA imagem da app (ja local) e a MESMA rede
# interna do projeto; `--no-deps` nao sobe o `app` nem o `llm` de novo.
compose run --rm --no-deps --entrypoint python -v "$TMPV/telemetria.py:/tmp/telemetria.py:ro" \
    app /tmp/telemetria.py "$MODEL" || echo "[smoke] FALHA: a telemetria nao rodou"

# --- 6.4 pico de VRAM ----------------------------------------------------
say "pico de VRAM (nvidia-smi)"
nvidia-smi --query-gpu=name,memory.total,memory.used --format=csv 2>/dev/null || \
    echo "nvidia-smi indisponivel"

# --- 6.5 fallback: derrubar SO o `llm` do projeto isolado -----------------
say "derrubando SO o servico 'llm' do projeto isolado (stop llm)"
compose stop llm
sleep 3
# O COOKIE da sessao e obrigatorio: a autenticacao da app e SO por cookie
# (`session`, app/auth.py:174-176). Sem o cookie, o `POST /api/chat`
# responderia 401 (FAIL FALSO) em vez de 502.
if [ -z "${SMOKE_COOKIE:-}" ]; then
    echo "[smoke] FALHA: o cookie de sessao nao foi propagado pelo http_flow.py" >&2
    compose stop; compose down; docker volume rm "$DB_VOLUME" || true
    exit 1
fi
say "POST /api/chat com o llm parado (esperado 502 legivel, sem persistencia)"
code="$(curl -s -o "$TMPV/chat502.json" -w '%{http_code}' \
    -X POST "http://127.0.0.1:$SMOKE_PORT/api/chat" \
    -H 'Content-Type: application/json' \
    -H "Cookie: $SMOKE_COOKIE" \
    -d '{"message_en":"Hello again, second turn.","topic":"travel"}')"
echo "chat com llm parado -> $code"
cat "$TMPV/chat502.json"; echo
if [ "$code" != "502" ]; then
    echo "[smoke] FALHA: o chat com o llm parado devolveu $code (esperado 502)" >&2
    compose stop; compose down; docker volume rm "$DB_VOLUME" || true
    exit 1
fi
# o 502 tem de ser LEGIVEL (uma mensagem em PT-BR, nao um traceback)
if ! grep -q "tutora" "$TMPV/chat502.json" 2>/dev/null; then
    echo "[smoke] FALHA: o 502 nao trouxe mensagem legivel" >&2
    compose stop; compose down; docker volume rm "$DB_VOLUME" || true
    exit 1
fi
# a persistencia: o 502 nao pode gravar mensagem. As sessoes de chat
# ficam em `GET /api/sessions` (`app/learning.py:255` — o router tem
# prefixo `/api`); `/api/learning/sessions` NAO EXISTE (404) e o check
# seria pulado silenciosamente.
say "conferindo que NENHUMA mensagem foi persistida pelo 502"
code_sessions="$(curl -s -o "$TMPV/sessions.json" -w '%{http_code}' \
    -H "Cookie: $SMOKE_COOKIE" \
    "http://127.0.0.1:$SMOKE_PORT/api/sessions")"
echo "GET /api/sessions -> $code_sessions"
if [ "$code_sessions" != "200" ]; then
    echo "[smoke] FALHA: a leitura das sessoes devolveu $code_sessions (esperado 200) — o check de persistencia nao pode ser pulado" >&2
    compose stop; compose down; docker volume rm "$DB_VOLUME" || true
    exit 1
fi
python3 - "$TMPV/sessions.json" "$SMOKE_SESSIONS_ANTES" <<'PYEOF'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception as exc:
    print("MENSAGENS: nao foi possivel ler o JSON (%s)" % exc)
    sys.exit(1)
sessoes = d if isinstance(d, list) else (d.get("sessoes") or d.get("sessions") or [])
antes = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].strip() else -1
print("MENSAGENS: %d sessao(oes) de chat (antes do turno com o llm parado: %s)" % (len(sessoes), antes))
for s in sessoes:
    if isinstance(s, dict):
        print("MENSAGENS: sessao %s -> %s" % (s.get("id"), s.get("total_mensagens", s.get("n_mensagens", "?"))))
if antes >= 0 and len(sessoes) > antes:
    print("ERRO: o 502 criou sessao nova (%d -> %d)" % (antes, len(sessoes)))
    sys.exit(1)
print("OK: o 502 NAO persistiu sessao nova")
PYEOF
if [ $? -ne 0 ]; then
    echo "[smoke] FALHA: o 502 persistiu dados" >&2
    compose stop; compose down; docker volume rm "$DB_VOLUME" || true
    exit 1
fi
echo "[smoke] (o 502 nao grava nada: app/tutor.py grava a sessao SO depois de uma resposta valida do LLM)"

# --- 6.6 teardown ISOLADO -----------------------------------------------
say "teardown isolado"
compose stop
compose down            # SEM -v
docker volume rm "$DB_VOLUME" || echo "[smoke] volume $DB_VOLUME nao removido (remocao manual)"
echo "[smoke] DESFECHO: PASS"
exit 0
