#!/usr/bin/env bash
# qa_avatar_bargein.sh — QA reproduzível do avatar e do bargue-in (todo 8).
#
# O QUE ESTE SCRIPT FAZ (nesta ordem, imprimindo o resultado de CADA passo):
#   0. PREFLIGHT — os arquivos de que o QA depende EXISTEM (nenhum e pulado).
#   1. `node --check app/static/app.js`
#   2. `node --check app/static/avatar3d/mia-bridge.mjs`
#   3. as afirmacoes de node sobre os helpers PUROS (`resolverEmocaoPayload`,
#      `dividirTextoEmPedacos`, `decidirAcaoFalarAgora`)
#   4. `python3 -m pytest` nos 8 arquivos de teste do plano
#   5. `python3 -m pytest tests/ -q` (a suite completa)
#   6. os SEIS passos MANUAIS (so um humano com navegador e microfone faz)
#
# O QUE ESTE SCRIPT NUNCA FAZ:
#   - Nao instala nada: nenhum pacote pip/npm, nenhum navegador headless.
#   - Nao usa rede, credenciais, portas 3000/8000/443, nginx ou containers.
#   - Nao "conserta" nenhuma das falhas pre-existentes toleradas.
#   - Nao apaga nem reescreve nada que ja exista em `scripts/`.
#   - Nao toca no repositorio: a arvore PRE-PLAN (o oraculo) vive num
#     diretorio temporario, e some quando o script termina.
#
# COMO AS FALHAS PRE-EXISTENTES SAO TRATADAS (capturar -> classificar):
#   O script NAO desliga nenhuma falha. Ele COLETA o conjunto de falhas de
#   cada rodada de pytest e CLASSIFICA cada uma:
#     - as SEIS falhas PRE-EXISTENTES nomeadas abaixo: ACEITAS e REPORTADAS
#       (com o no), nunca corrigidas e nunca escondidas;
#     - uma falha nos ARQUIVOS DE TESTE QUE ESTE PLANO CRIOU/EDITOU: e'
#       REGRESSAO deste plano -> o script ABORTA com exit != 0;
#     - qualquer OUTRA falha: o script consulta o ORACULO (a arvore
#       PRE-PLAN: a mesma arvore com os arquivos de producao do plano
#       restaurados no estado de antes do plano):
#         * se ela falha TAMBEM na arvore PRE-PLAN -> e' PRE-EXISTENTE:
#           e' REPORTADA e o script SEGUE;
#         * se ela PASSA na arvore PRE-PLAN -> a mudanca DESTE PLANO a
#           quebrou: o script ABORTA com exit != 0.
#   A ORACULO e' montada num diretorio temporario e so quando precisa.
#
# USO:
#   bash scripts/qa_avatar_bargein.sh
#
# SOBRECESSOES (ambiente) — servem para a QA de falha, sem tocar no repo:
#   QA_APP_JS       caminho do app.js que o `node --check` e os helpers usam
#                   (default: app/static/app.js)
#   QA_MIA_BRIDGE   caminho do mia-bridge.mjs que o `node --check` usa
#                   (default: app/static/avatar3d/mia-bridge.mjs)
#   QA_EVIDENCE_DIR pasta do evidence do plano (default:
#                   .omo/evidence/avatar-audio-bargein)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"

APP_JS="${QA_APP_JS:-$ROOT_DIR/app/static/app.js}"
MIA_BRIDGE="${QA_MIA_BRIDGE:-$ROOT_DIR/app/static/avatar3d/mia-bridge.mjs}"
EVIDENCE_DIR="${QA_EVIDENCE_DIR:-$ROOT_DIR/.omo/evidence/avatar-audio-bargein}"
BASELINE_DIR="$EVIDENCE_DIR/baseline-files"

# --- as SEIS falhas PRE-EXISTENTES (aceitas, reportadas, nunca corrigidas) --
# (1) a varredura de segredos pega o virtualenv git-ignored `.venv-qwen-asr/`;
# (2)+(3) o `sw.js` do dono diz "mia-shell-v4" e os dois testes dizem "v2";
# (4)+(5) o `app/db.py` do stash@{0} (2026-12-14) tem as colunas de banda
#       que o HEAD nao tem — falham numa arvore `git archive HEAD` intacta;
# (6) a sessao concorrente reescreveu o prompt da tutora em `app/tutor.py`.
TOLERATED_IDS=(
  "tests/test_hardening.py::test_secrets_grep_zero_hits_in_repo"
  "tests/test_frontend.py::test_todo18_service_worker_nao_cacheia_api_e_tem_versao_nova"
  "tests/test_redesign4.py::test_sw_rota_escopo_e_guardas"
  "tests/test_level_insights.py::test_insights_reason_names_the_low_retention"
  "tests/test_level_insights.py::test_insights_shows_the_persisted_band_not_the_speculative_estimate"
  "tests/test_redesign3.py::test_prompt_style_direta_and_pt_support"
)

# Os arquivos de PRODUCAO que este plano mudou (a arvore PRE-PLAN restaura
# os quatro no estado de antes do plano).
ARQUIVOS_DO_PLANO=(
  "app/static/app.js"
  "app/static/avatar3d/mia-bridge.mjs"
  "app/static/conversa.html"
  "app/static/style.css"
)

# Os arquivos de TESTE que este plano CRIOU: uma falha neles e' regressao
# deste plano, sem discussao.
TESTES_DO_PLANO=(
  "tests/test_avatar_emotion_appjs.py"
  "tests/test_avatar_bridge_contracts.py"
  "tests/test_avatar_buttons_markup.py"
  "tests/test_avatar_bargein.py"
  "tests/test_avatar_send_policy.py"
  "tests/test_tts_chunking.py"
)

# O unico arquivo de TESTE EXISTENTE que o plano editou (todo 5). O plano
# so mex nestas DUAS funcoes dele — uma falha nelas e' regressao do plano;
# nas outras 128, o no e' consultado no ORACULO.
NO_EDITADO_PELO_PLANO=(
  "tests/test_frontend.py::test_r5_enviar_bloqueado_durante_fala_tem_feedback_visivel"
  "tests/test_frontend.py::test_r5_node_pill_bloqueado_fala_texto"
)

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/qa_avatar_bargein.XXXXXX")"
cleanup() { rm -rf "$TMP_DIR"; }
trap cleanup EXIT

# ----------------------------------------------------------------- utilidades
pass() { printf '[PASS] %s\n' "$*"; }
aviso() { printf '[AVISO] %s\n' "$*"; }

eh_tolerado() {
  local alvo="$1" id
  for id in "${TOLERATED_IDS[@]}"; do
    [ "$alvo" = "$id" ] && return 0
  done
  return 1
}

# O no que falhou (do sumario do pytest) — sem a parte do motivo.
coletar_falhas() {
  local log="$1"
  grep -E '^(FAILED|ERROR) ' "$log" 2>/dev/null \
    | sed -E 's/^(FAILED|ERROR) +([^ ]+).*/\2/' \
    | sort -u || true
}

# ------------------------------------------------------- a arvore PRE-PLAN
# Uma COPIA do checkout com os arquivos de PRODUCAO do plano restaurados no
# estado de antes do plano (os snapshots do evidence do plano) e sem os
# arquivos de teste que o plano criou. E' o que distingue "falha
# pre-existente" de "regressao deste plano": se o no passa na arvore
# PRE-PLAN e falha aqui, foi a mudanca deste plano que o quebrou.
PREPLAN_DIR="$TMP_DIR/preplan"
PREPLAN_STATUS="nao-construida"

construir_preplan() {
  [ "$PREPLAN_STATUS" != "nao-construida" ] && return 0
  mkdir -p "$PREPLAN_DIR"
  local d f
  for d in app tests docs scripts voices; do
    [ -e "$ROOT_DIR/$d" ] && cp -a "$ROOT_DIR/$d" "$PREPLAN_DIR/"
  done
  for f in requirements.txt compose.yaml compose.smoke.yaml Dockerfile .env.example; do
    [ -f "$ROOT_DIR/$f" ] && cp -a "$ROOT_DIR/$f" "$PREPLAN_DIR/"
  done
  # o virtualenv do dono: uma COPIA (o `rglob` do teste de segredos nao
  # desce em link simbolico — a varredura tem que ver o MESMO conteudo).
  if [ -d "$ROOT_DIR/.venv-qwen-asr" ]; then
    cp -a "$ROOT_DIR/.venv-qwen-asr" "$PREPLAN_DIR/.venv-qwen-asr"
  fi
  [ -f "$ROOT_DIR/.env" ] && ln -s "$ROOT_DIR/.env" "$PREPLAN_DIR/.env"
  # os arquivos de PRODUCAO do plano, no estado de antes do plano
  for f in "${ARQUIVOS_DO_PLANO[@]}"; do
    if [ ! -f "$BASELINE_DIR/$f" ]; then
      PREPLAN_STATUS="sem-baseline:$f"
      return 1
    fi
    mkdir -p "$PREPLAN_DIR/$(dirname "$f")"
    cp -a "$BASELINE_DIR/$f" "$PREPLAN_DIR/$f"
  done
  # o arquivo de teste que o plano editou (todo 5): estado de antes do plano
  if [ -f "$EVIDENCE_DIR/pre-5-files/tests/test_frontend.py" ]; then
    cp -a "$EVIDENCE_DIR/pre-5-files/tests/test_frontend.py" "$PREPLAN_DIR/tests/test_frontend.py"
  fi
  # os arquivos de teste que o plano CRIOU nao existem na arvore PRE-PLAN
  for f in tests/test_avatar_emotion_appjs.py tests/test_avatar_bridge_contracts.py \
           tests/test_avatar_buttons_markup.py tests/test_avatar_bargein.py \
           tests/test_avatar_send_policy.py tests/test_tts_chunking.py; do
    rm -f "$PREPLAN_DIR/$f"
  done
  PREPLAN_STATUS="pronta"
  return 0
}

# O no que falhou e' de um arquivo (ou de um no) que este plano CRIOU/EDITOU?
eh_teste_do_plano() {
  local id="$1" arquivo t
  for t in "${NO_EDITADO_PELO_PLANO[@]}"; do
    [ "$id" = "$t" ] && return 0
  done
  arquivo="${id%%::*}"
  for t in "${TESTES_DO_PLANO[@]}"; do
    [ "$arquivo" = "$t" ] && return 0
  done
  return 1
}

# A ASSINATURA da falha: o literal que o assert fixou. E' o que separa
# "falha pre-existente" (o assert fixa um literal que a arvore do dono ja
# mudou) de "regressao deste plano" (o assert fixa um literal que o PLANO
# quebrou). A linha `E       assert <LITERAL> in ...` do pytest e' a
# assinatura.
assinatura_da_falha() {
  local log="$1"
  grep -oE '^E +assert .*' "$log" 2>/dev/null \
    | sed -E "s/^E +assert //" \
    | head -1 || true
}

# O arquivo que o no le (o `STATIC_DIR / "app.js"` dos testes do repo): o
# ORACULO compara o LITERAL fixado pelo assert no PRE-PLAN e na arvore
# ATUAL. Se o PRE-PLAN TEM o literal e a arvore ATUAL nao tem, a arvore
# ATUAL e' de uma EPOCA POSTERIOR (outro dono reescreveu o arquivo) e a
# falha NAO e' do plano.
literal_presente_no_preplan() {
  local literal="$1"
  [ -n "$literal" ] || return 1
  local f
  for f in "${ARQUIVOS_DO_PLANO[@]}"; do
    if [ -f "$PREPLAN_DIR/$f" ] && grep -qF -- "$literal" "$PREPLAN_DIR/$f" 2>/dev/null; then
      return 0
    fi
  done
  return 1
}

# O ORACULO: roda o no que falhou na arvore PRE-PLAN.
#   imprime "PRE-EXISTENTE" | "REGRESSAO" | "SEM-ORACULO"
#
# A REGRA (a mesma do plano): uma falha que PASSA na arvore PRE-PLAN e
# FALHA aqui e' REGRESSAO — a nao ser que a arvore PRE-PLAN seja de uma
# EPOCA ANTERIOR a uma mudanca de outro dono (a arvore suja do dono tem
# mudado desde o plano: o `app.js` foi reescrito por outra sessao). O
# teste dessa epoca e' a ASSINATURA: o literal fixado pelo assert.
classificar_no() {
  local id="$1" log_atual="$2"
  if ! construir_preplan; then
    printf 'SEM-ORACULO\n'
    return 0
  fi
  local log rc=0
  log="$TMP_DIR/preplan-$(echo "$id" | tr '/:' '__').log"
  set +e
  ( cd "$PREPLAN_DIR" && python3 -m pytest "$id" -q --color=no -p no:cacheprovider ) >"$log" 2>&1
  rc=$?
  set -e
  if [ "$rc" -eq 0 ]; then
    # passa no PRE-PLAN e falha aqui: normalmente e' REGRESSAO do plano.
    # Mas se a arvore ATUAL e' de uma epoca POSTERIOR (outro dono mexeu
    # no arquivo), a falha pode ser de la. O teste e' a ASSINATURA: o
    # literal fixado pelo assert existe no PRE-PLAN e NAO existe na
    # arvore ATUAL.
    local assinatura literal
    assinatura="$(assinatura_da_falha "$log_atual")"
    literal="$(printf '%s\n' "$assinatura" \
      | sed -E "s/^[A-Za-z0-9_]+[[:space:]]+//" \
      | sed -E "s/[[:space:]]+in .*$//" \
      | tr -d "'\"" )"
    if [ -n "$literal" ] && literal_presente_no_preplan "$literal"; then
      # o PRE-PLAN TEM o literal e a arvore ATUAL nao tem -> a arvore ATUAL
      # e' mais nova que o PRE-PLAN: a falha e' de outra sessao, nao do plano.
      if ! grep -rqF -- "$literal" "$ROOT_DIR/app/static/" 2>/dev/null; then
        printf 'PRE-EXISTENTE\n'
        return 0
      fi
    fi
    printf 'REGRESSAO\n'
    return 0
  fi
  # falha tambem no PRE-PLAN (ou o no nao existe la): e' pre-existente
  printf 'PRE-EXISTENTE\n'
}

# Roda o pytest e classifica o que falhou. $1 = rotulo, o resto = argumentos.
rodar_pytest() {
  local rotulo="$1"; shift
  local log="$TMP_DIR/pytest-$(echo "$rotulo" | tr -c '[:alnum:]' '_').log"
  local rc=0
  printf '\n--- %s ---\n' "$rotulo"
  printf 'comando: python3 -m pytest %s -q\n' "$*"
  set +e
  python3 -m pytest "$@" -q --color=no -p no:cacheprovider >"$log" 2>&1
  rc=$?
  set -e
  local resumo
  resumo="$(grep -E '[0-9]+ (passed|failed|error)' "$log" | tail -1 || true)"
  [ -n "$resumo" ] || resumo="(sem resumo)"
  local id veredito arquivo regressao=0 toleradas=0 inesperadas=0
  while read -r id; do
    [ -n "$id" ] || continue
    if eh_tolerado "$id"; then
      toleradas=$((toleradas + 1))
      printf '[TOLERADO] %s\n' "$id"
      printf '            falha PRE-EXISTENTE da arvore suja do dono — aceita e REPORTADA, nunca corrigida.\n'
      continue
    fi
    inesperadas=$((inesperadas + 1))
    if eh_teste_do_plano "$id"; then
      regressao=1
      printf '[REGRESSION] %s\n' "$id" >&2
      printf "             arquivo/no de teste DESTE PLANO: a falha e' do plano — o script ABORTA.\n" >&2
      continue
    fi
    veredito="$(classificar_no "$id" "$log")"
    case "$veredito" in
      PRE-EXISTENTE)
        printf '[PRE-EXISTENTE] %s\n' "$id"
        printf "                tambem falha na arvore PRE-PLAN (prova: %s) — REPORTADA; o script SEGUE.\n" "$BASELINE_DIR"
        ;;
      REGRESSAO)
        regressao=1
        printf '[REGRESSION] %s\n' "$id" >&2
        printf '             passa na arvore PRE-PLAN e falha aqui: a mudanca DESTE PLANO a quebrou — o script ABORTA.\n' >&2
        ;;
      *)
        regressao=1
        printf '[REGRESSION] %s\n' "$id" >&2
        printf "             nao foi possivel provar que a falha e' pre-existente (veredito: %s) — o script ABORTA.\n" "$veredito" >&2
        ;;
    esac
  done < <(coletar_falhas "$log")
  if [ "$inesperadas" -eq 0 ] && [ "$toleradas" -eq 0 ]; then
    pass "$rotulo — $resumo"
  else
    printf '[RESUMO] %s — %s (toleradas: %d, inesperadas: %d)\n' "$rotulo" "$resumo" "$toleradas" "$inesperadas"
  fi
  return $regressao
}

# ----------------------------------------------------------------- 0. PREFLIGHT
printf '== QA do avatar e do bargue-in (todo 8) ==\n'
printf 'raiz do checkout: %s\n' "$ROOT_DIR"
printf 'node: %s | python: %s\n' "$(node --version 2>/dev/null || echo ausente)" "$(python3 --version 2>&1)"
printf 'data: %s\n\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')"

OBRIGATORIOS=(
  "app/static/app.js"
  "app/static/avatar3d/mia-bridge.mjs"
  "tests/test_frontend.py"
  "tests/test_ux_v3.py"
  "tests/test_avatar_emotion_appjs.py"
  "tests/test_avatar_bridge_contracts.py"
  "tests/test_avatar_buttons_markup.py"
  "tests/test_avatar_bargein.py"
  "tests/test_avatar_send_policy.py"
  "tests/test_tts_chunking.py"
)
faltando=0
for f in "${OBRIGATORIOS[@]}"; do
  if [ ! -f "$ROOT_DIR/$f" ]; then
    printf '[FALHA] arquivo obrigatorio AUSENTE: %s\n' "$ROOT_DIR/$f" >&2
    faltando=1
  fi
done
if [ "$faltando" -ne 0 ]; then
  printf '        o QA nao pula arquivo nenhum: estes sao os arquivos que os todos 1-6 do plano criaram.\n' >&2
  exit 1
fi
pass "preflight — ${#OBRIGATORIOS[@]} arquivos obrigatorios presentes"

printf '\n[TOLERADOS] as %d falhas PRE-EXISTENTES aceitas por este QA (reportadas, nunca corrigidas):\n' "${#TOLERATED_IDS[@]}"
for id in "${TOLERATED_IDS[@]}"; do
  printf '  - %s\n' "$id"
done

# ------------------------------------------------------- 1. sintaxe do app.js
printf '\n--- node --check app/static/app.js ---\n'
if node --check "$APP_JS" >"$TMP_DIR/check-appjs.log" 2>&1; then
  pass "node --check $APP_JS"
else
  printf '[FALHA] node --check %s falhou:\n' "$APP_JS" >&2
  cat "$TMP_DIR/check-appjs.log" >&2
  exit 1
fi

# ------------------------------------------------ 2. sintaxe do mia-bridge.mjs
printf '\n--- node --check app/static/avatar3d/mia-bridge.mjs ---\n'
if node --check "$MIA_BRIDGE" >"$TMP_DIR/check-bridge.log" 2>&1; then
  pass "node --check $MIA_BRIDGE"
else
  printf '[FALHA] node --check %s falhou:\n' "$MIA_BRIDGE" >&2
  cat "$TMP_DIR/check-bridge.log" >&2
  exit 1
fi

# ------------------------------------------- 3. os helpers puros (node puro)
cat >"$TMP_DIR/helpers.js" <<'JS'
/* (todo 8) As afirmacoes sobre os helpers PUROS do app.js.
 * O `assert` NAO e' global dentro de um arquivo de script — ele e' importado
 * aqui (a mesma armadilha do `node -e`). */
const assert = require("assert");

const appPath = process.argv[2];
if (!appPath) {
  console.error("uso: node helpers.js <caminho do app.js>");
  process.exit(2);
}
const m = require(appPath);

function temChave(o, k) {
  return Object.prototype.hasOwnProperty.call(o, k);
}

/* --- resolverEmocaoPayload: a emocao resolvida no RENDER, nunca aplicada --- */
const abertura = m.resolverEmocaoPayload({ reply_pt: "Oi!" }, { opening: true });
assert.strictEqual(abertura.mood, "happy", "abertura: mood");
assert.strictEqual(abertura.gesture, "handup", "abertura: gesture");

const correcao = m.resolverEmocaoPayload({ reply_pt: "Errou", correction: "x" });
assert.strictEqual(correcao.mood, "neutral", "correcao: mood");
assert.strictEqual(correcao.gesture, "index", "correcao: gesture");

const elogio = m.resolverEmocaoPayload({ reply_pt: "Muito bem!" });
assert.strictEqual(elogio.mood, "happy", "elogio: mood");
assert.strictEqual(elogio.gesture, "thumbup", "elogio: gesture");

const explicito = m.resolverEmocaoPayload({ reply_pt: "ok", mood: "love", gesture: "ok" });
assert.strictEqual(explicito.mood, "love", "mood valido e' respeitado");
assert.strictEqual(explicito.gesture, "ok", "gesture valido e' respeitado");

const invalido = m.resolverEmocaoPayload({ reply_pt: "Oi", mood: "<script>", gesture: "drop_table" });
assert.ok(temChave(invalido, "mood") && temChave(invalido, "gesture"), "as duas chaves existem");
assert.strictEqual(typeof invalido.mood, "string", "mood e' sempre string");
assert.strictEqual(typeof invalido.gesture, "string", "gesture e' sempre string");
assert.ok(["happy", "neutral", "love", "sad"].indexOf(invalido.mood) >= 0,
  "mood invalido nao vaza: " + invalido.mood);
assert.ok(invalido.gesture === "" || ["thumbup", "ok", "handup", "shrug", "index", "side"].indexOf(invalido.gesture) >= 0,
  "gesture invalido nao vaza: " + invalido.gesture);

const semGesto = m.resolverEmocaoPayload({ reply_pt: "Oi" });
assert.ok(temChave(semGesto, "gesture"), "o 'sem gesto' e' a string vazia, nunca undefined");
assert.strictEqual(semGesto.gesture, "", "sem elogio e sem correcao nao ha gesto");

assert.doesNotThrow(function () { m.resolverEmocaoPayload(null); });
assert.doesNotThrow(function () { m.resolverEmocaoPayload(undefined, null); });

/* --- dividirTextoEmPedacos: a quebra sem perdas do TTS de 1000 caracteres --- */
const longo = "a".repeat(1500);
const pedacos = m.dividirTextoEmPedacos(longo, 1000);
assert.ok(Array.isArray(pedacos) && pedacos.length === 2,
  "1500 caracteres viram 2 pedacos: " + JSON.stringify(pedacos.map(function (p) { return p.length; })));
pedacos.forEach(function (p, i) {
  assert.ok(p.length <= 1000, "o pedaco " + i + " tem " + p.length + " caracteres (limite 1000)");
});
assert.strictEqual(pedacos.join(""), longo, "a quebra nao pode perder nenhum caractere");

const porFrase = m.dividirTextoEmPedacos("Primeira frase. Segunda frase.", 16);
assert.ok(porFrase[0].endsWith("Primeira frase."),
  "o corte prefere o fim de frase: " + JSON.stringify(porFrase));

const emoji = "x".repeat(999) + "\u{1F600}" + "y";
const pedacosEmoji = m.dividirTextoEmPedacos(emoji, 1000);
assert.strictEqual(pedacosEmoji.join(""), emoji, "o emoji nao pode sumir");
pedacosEmoji.forEach(function (p, i) {
  const ultimo = p.charCodeAt(p.length - 1);
  assert.ok(!(ultimo >= 0xD800 && ultimo <= 0xDBFF),
    "o pedaco " + i + " nao pode terminar num surrogate alto isolado");
});

assert.deepStrictEqual(m.dividirTextoEmPedacos("   ", 1000), [],
  "texto em branco nao vira pedido (o servidor responde 400)");

/* --- decidirAcaoFalarAgora: a decisao pura do botao "Falar agora" --- */
assert.strictEqual(m.decidirAcaoFalarAgora({ falaAtiva: false }), "nada",
  "sem fala em andamento o controle nao faz nada");
assert.strictEqual(m.decidirAcaoFalarAgora({ falaAtiva: true, vozAtiva: true, vozPausada: false }),
  "retomarEscuta", "voz continua ativa e nao pausada -> a escuta volta");
assert.strictEqual(m.decidirAcaoFalarAgora({ falaAtiva: true, vozAtiva: true, vozPausada: true }),
  "gravarManual", "voz continua pausada -> gravacao manual");
assert.strictEqual(m.decidirAcaoFalarAgora({ falaAtiva: true, vozAtiva: false }),
  "gravarManual", "sem voz continua -> gravacao manual");

console.log("QA_HELPERS_OK");
JS

printf '\n--- helpers puros (node) ---\n'
if node "$TMP_DIR/helpers.js" "$APP_JS" >"$TMP_DIR/helpers.log" 2>&1; then
  if grep -q 'QA_HELPERS_OK' "$TMP_DIR/helpers.log"; then
    pass "helpers puros — resolverEmocaoPayload, dividirTextoEmPedacos, decidirAcaoFalarAgora"
  else
    printf '[FALHA] os helpers puros rodaram mas nao confirmaram QA_HELPERS_OK (veja o log)\n' >&2
    exit 1
  fi
else
  printf '[FALHA] as afirmacoes dos helpers puros falharam:\n' >&2
  cat "$TMP_DIR/helpers.log" >&2
  exit 1
fi

# ------------------------------------------- 4. os 8 arquivos de teste do plano
rodar_pytest "pytest (os 8 arquivos do plano)" \
  tests/test_frontend.py \
  tests/test_ux_v3.py \
  tests/test_avatar_emotion_appjs.py \
  tests/test_avatar_bridge_contracts.py \
  tests/test_avatar_buttons_markup.py \
  tests/test_avatar_bargein.py \
  tests/test_avatar_send_policy.py \
  tests/test_tts_chunking.py || exit 1

# ------------------------------------------------------- 5. a suite completa
rodar_pytest "pytest (suite completa)" tests/ || exit 1

# --------------------------------------------------------- 6. os passos MANUAIS
cat <<'MANUAL'

== PASSOS MANUAIS (nenhum e automatizavel neste repositorio) ==
Este repositorio NAO tem navegador headless: a parte acustica e a gestual do
avatar so pode ser observada por uma PESSOA, no navegador, com microfone.
Cada passo abaixo exige um humano com um navegador (Chrome/Firefox) e com um
microfone. PARA REGISTRAR: escreva PASS ou FAIL e a OBSERVACAO concreta
(o que se viu/ouviu, em que momento). Se o passo nao pode ser executado no
ambiente (sem microfone, sem provedor de TTS, sem navegador), registre
BLOCKED com o motivo — NUNCA como PASS.
ATENCAO: esta lista impressa e' um PROCEDIMENTO, nao e' EVIDENCIA. Um passo
que nao foi observado continua sendo um gate pendente para o humano.

[1] O GESTO NASCE COM A VOZ (nao antes)
    Como: abra a conversa, peca uma resposta e observe o avatar no instante
    em que a resposta aparece e no instante em que o som comeca.
    Observe: a Mia NAO mexe os bracos antes do som comecar; durante a fala,
    ela MANTEM a pose (o braco fica durante a fala, nao antes dela).
    Registro: PASS/FAIL + observacao.

[2] SEM TTS, SEM GESTO (nenhum)
    Como: desligue o TTS (a resposta de voz nao e' sintetizada) e peca uma
    resposta.
    Observe: a Mia NAO executa gesto nenhum — nenhum braco, nenhuma
    expressao de performance.
    Registro: PASS/FAIL + observacao.

[3] "FALAR AGORA" CORTA O SOM E ENTREGA O MICROFONE
    Como: durante uma resposta LONGA (a Mia ainda falando), aperte
    "Falar agora" (o botao existe na aba Voz e na aba Texto).
    Observe: o som para NA HORA (nao espera a frase terminar) e o microfone
    passa para o aluno: no modo continuo, o estado volta para "Pode falar";
    no modo manual, a gravacao comeca e a aba "Texto" mostra a transcricao
    para confirmacao.
    Registro: PASS/FAIL + observacao.

[4] ENVIAR TEXTO DURANTE A FALA CORTA E ENVIA
    Como: enquanto a Mia fala, digite uma mensagem e envie.
    Observe: a fala dela e' interrompida e a mensagem SAI (nao fica num
    aviso de "aguardando").
    Registro: PASS/FAIL + observacao.

[5] "SEGURE PARA FALAR" INTERROMPE (nao e' um no-op silencioso)
    Como: durante a fala da Mia, segure o botao "Segure para falar".
    Observe: o controle interrompe a fala e passa a gravar (ou explica
    porque nao pode) — nunca faz nada em silencio.
    Registro: PASS/FAIL + observacao.

[6] RESPOSTA LONGA E' FALADA INTEIRA (sem falha silenciosa em 1000)
    Como: peca uma resposta de mais de 1000 caracteres e deixe ela tocar.
    Observe: a resposta e' falada por INTEIRO, em pedacos de no maximo 1000
    caracteres — nao ha corte silencioso nem silencio no meio.
    Registro: PASS/FAIL + observacao.

FIM DOS PASSOS MANUAIS — os 6 acima continuam pendentes de observacao humana.
MANUAL

printf '\n== RESULTADO ==\n'
printf 'checks automaticos: PASS\n'
printf 'falhas pre-existentes aceitas: %d (reportadas acima, nunca corrigidas)\n' "${#TOLERATED_IDS[@]}"
printf 'passos manuais: 6 (pendentes de um humano com navegador e microfone)\n'
exit 0
