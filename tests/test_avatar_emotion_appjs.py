"""Testes do TODO 1 (plano `avatar-audio-bargein`, l.120-157): o gesto da
Mia passa a ser um EVENTO DE AUDIO, nao teatro de render.

O que estes testes provam (o padrao ja usado pelo repo — nao ha navegador
headless aqui: contrato estatico sobre o texto-fonte + `node --check` +
`node -e` sobre `module.exports` + o harness de DOM falso com `vm`):

- (1) o `applyReplyEmotion` SUMIU do `app.js` (o gesto nao e mais
  aplicado no render — GAP-1);
- (2) `resolverEmocaoPayload` reproduz EXATAMENTE as heuristicas que
  viviam na bridge (`mia-bridge.mjs:376-404`): `mood`/`gesture` validos;
  senao abertura -> happy+handup; senao correcao -> neutral+index; senao
  elogio -> happy+thumbup; senao mood `happy` e gesto VAZIO (`""`, nunca
  `undefined`);
- (3) o helper nao LANCA com payload malformado (a QA de falha do
  plano);
- (4) o `render` ARMA a emocao e NUNCA a aplica;
- (5) o HISTORICO zera a emocao (uma bolha replayada nao herda o gesto
  de outro turno);
- (6) a resposta DEDUPLICADA nao gesticula em NENHUM dos dois caminhos
  de render (o `correction` dela nao pode disparar o heuristica);
- (7) o contrato de `null` EXPLICITO no LIMITE DE PLAYBACK: um
  `{emotion: null}` explicito resolve para `null` (sem gesto) mesmo
  com a emocao global armada — a presenca da chave, nunca a
  veracidade do valor;
- (8) a voz leva um SNAPSHOT LOCAL da resposta (`emocaoResposta`),
  tirado antes do `carregarSessoes` e passado explicitamente;
- (9) as MUTACOES morrem: tirar o teste de presenca e fazer o ramo de
  dedup disparar tem que fazer o contrato falhar (o teste e provado
  capaz de pegar cada defeito).
"""

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "app" / "static"
APP_JS = STATIC_DIR / "app.js"


def _js() -> str:
    return APP_JS.read_text(encoding="utf-8")


def _node() -> str:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    return node


# ------------------------------------------------------------------
# O HARNESS: DOM falso + `vm` + `window.MiaAvatar3D` stubado.
# O `tocarTutor` e DOM-bound (nao da para exercita-lo como funcao
# solta), entao o harness e o caminho do repositorio para provalo.
# ------------------------------------------------------------------

_HARNESS_JS = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const APP_JS = process.argv[2];
const src = fs.readFileSync(APP_JS, "utf8");

function criaEl(tag) {
  const el = {
    tagName: String(tag).toUpperCase(),
    _children: [],
    _attrs: {},
    _classes: new Set(),
    _text: "",
    parentNode: null,
    value: "",
    checked: false,
    disabled: false,
    scrollTop: 0,
    scrollHeight: 0,
    listeners: {},
  };
  Object.defineProperty(el, "className", {
    get() { return Array.from(el._classes).join(" "); },
    set(v) { el._classes = new Set(String(v).split(/\s+/).filter(Boolean)); },
  });
  Object.defineProperty(el, "textContent", {
    get() { return el._text + el._children.map((c) => c.textContent).join(""); },
    set(v) { el._text = String(v === undefined ? "" : v); el._children = []; },
  });
  el.classList = {
    add: (c) => el._classes.add(c),
    remove: (c) => el._classes.delete(c),
    contains: (c) => el._classes.has(c),
    toggle: (c, force) => {
      const on = force === undefined ? !el._classes.has(c) : !!force;
      if (on) el._classes.add(c); else el._classes.delete(c);
      return on;
    },
  };
  el.setAttribute = (k, v) => { el._attrs[k] = String(v); };
  el.getAttribute = (k) => (k in el._attrs ? el._attrs[k] : null);
  el.removeAttribute = (k) => { delete el._attrs[k]; };
  el.hasAttribute = (k) => k in el._attrs;
  el.appendChild = (c) => { c.parentNode = el; el._children.push(c); return c; };
  el.removeChild = (c) => {
    const i = el._children.indexOf(c);
    if (i >= 0) el._children.splice(i, 1);
    return c;
  };
  el.addEventListener = (ev, fn) => { el.listeners[ev] = fn; };
  el.removeEventListener = () => {};
  el.focus = () => {};
  el.click = () => {};
  el.querySelectorAll = (sel) => {
    const out = [];
    const alvo = sel.replace(/^\./, "");
    (function anda(node) {
      for (const c of node._children) {
        if (alvo === "button") {
          if (c.tagName === "BUTTON") out.push(c);
        } else if (c._classes && c._classes.has(alvo)) {
          out.push(c);
        }
        anda(c);
      }
    })(el);
    return out;
  };
  el.querySelector = (sel) => el.querySelectorAll(sel)[0] || null;
  return el;
}

const slots = {};
function slot(id) {
  if (!slots[id]) {
    slots[id] = criaEl("div");
    slots[id].id = id;
  }
  return slots[id];
}

/* Cada chamada da bridge 3D fica registrada: e o ponto onde a emocao
 * e observavel (a bridge a APLICA no inicio real do audio). */
const plays = [];
const MiaAvatar3D = {
  isReady: function () { return true; },
  playAudioUrl: function (url, rate, onEnded, opts) {
    plays.push({ url: String(url), rate: rate, opts: opts });
    setTimeout(function () {
      if (typeof onEnded === "function") onEnded();
    }, 0);
    return Promise.resolve({ stop: function () {} });
  },
  setVoiceState: function () {},
  setVisible: function () {},
  setEnabled: function () {},
  unlockAudio: function () {},
  getPreset: function () { return ""; },
  setPreset: function () {},
  init: function () {},
  stopAudio: function () {},
};

const ctx = {
  console: console,
  module: { exports: {} },
  document: {
    readyState: "loading",
    addEventListener: function () {},
    getElementById: function (id) { return id in slots ? slots[id] : null; },
    createElement: function (tag) { return criaEl(tag); },
    createTextNode: function (txt) { const n = criaEl("#text"); n._text = String(txt); return n; },
    querySelector: function () { return null; },
    querySelectorAll: function () { return []; },
    body: criaEl("body"),
    documentElement: criaEl("html"),
    activeElement: null,
    hidden: false,
  },
  window: {
    MiaAvatar3D: MiaAvatar3D,
    location: { href: "", hash: "", search: "" },
    localStorage: null,
    isSecureContext: false,
    addEventListener: function () {},
    removeEventListener: function () {},
    innerWidth: 1280,
    innerHeight: 800,
  },
  navigator: {},
  AbortController: AbortController,
  URL: { createObjectURL: function () { return "blob:fake"; } },
  fetch: function () {
    return Promise.resolve({
      ok: true,
      status: 200,
      blob: function () { return Promise.resolve({}); },
      headers: { get: function () { return null; } },
      json: function () { return Promise.resolve({}); },
    });
  },
  setTimeout: setTimeout,
  clearTimeout: clearTimeout,
  setInterval: setInterval,
  clearInterval: clearInterval,
};
ctx.exports = ctx.module.exports;
vm.createContext(ctx);
vm.runInContext(src, ctx);

/* Os slots minimos que o render e a fala tocam. */
["voz-legenda-mia", "voz-legenda-texto", "chat-messages", "send-btn",
 "estado-pill", "btn-interromper-fala", "lista-sessoes"].forEach(slot);

/* O `enviarFalaAoChat` fala com a API: aqui o `fetch` e o do
 * harness (JSON vazio). O teste do snapshot reescreve o `fetch`. */
ctx.__plays = plays;
ctx.__slot = slot;
ctx.__criaEl = criaEl;

async function main() {
  const m = ctx.module.exports;

  /* --- (4) O RENDER ARMA a emocao e NAO a aplica -------------- */
  ctx.atualizarLegendaVoz({ reply_en: "Great job!", main_text: "Great job!" });
  assert.deepStrictEqual(
    JSON.parse(JSON.stringify(ctx.emocaoTurno)),
    { mood: "happy", gesture: "thumbup" },
    "o render tem que ARMAR a emocao do turno: " + JSON.stringify(ctx.emocaoTurno));

  /* --- (5) O HISTORICO zera a emocao -------------------------- */
  ctx.emocaoTurno = { mood: "happy", gesture: "thumbup" };
  ctx.renderizarHistorico([
    { role: "user", text_en: "I go yesterday." },
    { role: "assistant", text_en: "I went yesterday." },
  ]);
  assert.strictEqual(ctx.emocaoTurno, null,
    "o historico tem que ZERAR a emocao (a bolha replayada nao herda o gesto)");

  /* --- (6) DEDUPLICADO: sem gesto em NENHUM caminho ----------- */
  ctx.atualizarLegendaVoz({
    reply_en: "Great job!", main_text: "Great job!",
    deduplicated: true, correction: { corrected: "I went yesterday." },
  });
  assert.strictEqual(ctx.emocaoTurno, null,
    "uma resposta deduplicada nao pode gesticular: " + JSON.stringify(ctx.emocaoTurno));

  /* --- (7) O CONTRATO DE NULL EXPLICITO no limite de PLAYBACK - */
  /* O global esta ARMADO (um gesto vivo) e a chamada carrega um
   * `null` EXPLICITO: o resultado tem que ser `null` (sem gesto) —
   * a presenca da chave, nunca a veracidade do valor. */
  ctx.emocaoTurno = { mood: "happy", gesture: "thumbup" };
  const antes = plays.length;
  await ctx.tocarTutor({ reply_en: "Hello there", main_lang: "en" }, { emotion: null });
  assert.strictEqual(plays.length, antes + 1, "a fala tem que tocar o audio");
  const optsDaPlay = plays[plays.length - 1].opts;
  assert.ok(optsDaPlay && Object.prototype.hasOwnProperty.call(optsDaPlay, "emotion"),
    "a bridge tem que receber a chave `emotion`: " + JSON.stringify(optsDaPlay));
  assert.strictEqual(optsDaPlay.emotion, null,
    "um `null` explicito tem que chegar como `null` (sem gesto): "
    + JSON.stringify(optsDaPlay));

  /* --- (7b) SEM a chave: o global ARMADO e o que viaja ------- */
  await ctx.tocarTutor({ reply_en: "Hello again", main_lang: "en" });
  const optsDaPlay2 = plays[plays.length - 1].opts;
  assert.deepStrictEqual(
    JSON.parse(JSON.stringify(optsDaPlay2.emotion)),
    { mood: "happy", gesture: "thumbup" },
    "sem a chave `emotion`, a emocao armada global e a que viaja: "
    + JSON.stringify(optsDaPlay2));

  /* --- (8) A VOZ leva o SNAPSHOT LOCAL da resposta ------------ */
  /* `enviarFalaAoChat` calcula `emocaoResposta` e passa para
   * `falarPayloadVoz(dados, {emotion: ...})`. Aqui o `fetch` do
   * harness responde o `/api/chat` com um payload NORMAL (nao
   * deduplicado) e o `/api/tts` devolve um blob. */
  const chamadas = [];
  ctx.fetch = function (url, opcoes) {
    chamadas.push(String(url));
    if (String(url).indexOf("/api/chat") >= 0) {
      return Promise.resolve({
        ok: true, status: 200,
        json: function () {
          return Promise.resolve({
            session_id: 1, assistant_message_id: 7,
            reply_en: "Great job!", main_text: "Great job!",
            conversation_mode: "aprender", main_lang: "en",
            deduplicated: false,
          });
        },
      });
    }
    return Promise.resolve({
      ok: true, status: 200,
      blob: function () { return Promise.resolve({}); },
      headers: { get: function () { return null; } },
      json: function () { return Promise.resolve({}); },
    });
  };
  ctx.voz.active = true;
  ctx.voz.paused = false;
  ctx.atualizarLegendaVoz({ reply_en: "Great job!", main_text: "Great job!" });
  await ctx.enviarFalaAoChat("I go yesterday.", "turno-1");
  const ultimaPlay = plays[plays.length - 1];
  assert.ok(ultimaPlay.opts && ultimaPlay.opts.emotion
    && ultimaPlay.opts.emotion.gesture === "thumbup",
    "a voz tem que falar com a emocao do SEU turno: " + JSON.stringify(ultimaPlay.opts));

  console.log("NODE_T1_EMOcao_OK");
}

main().catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""


def _roda_harness(script: str = "", marcador: str = "NODE_T1_EMOcao_OK") -> subprocess.CompletedProcess:
    """Roda o harness (DOM falso + `vm`) contra o app.js."""
    node = _node()
    with tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / "harness.js"
        harness.write_text(_HARNESS_JS + script, encoding="utf-8")
        return subprocess.run(
            [node, str(harness), str(APP_JS)],
            capture_output=True, text=True, timeout=60,
        )


# ------------------------------------------------------------------
# (1) O MARCADOR DO RENDER SUMIU
# ------------------------------------------------------------------

def test_apply_reply_emotion_sumiu_do_app_js():
    """GAP-1: o gesto nao e mais aplicado no render."""
    js = _js()
    assert "applyReplyEmotion" not in js, (
        "app/static/app.js ainda chama o applyReplyEmotion — o gesto "
        "volta a ser teatro de render: %r" % js[:0]
    )


def test_o_resolver_e_exportado():
    js = _js()
    assert js.count("resolverEmocaoPayload") >= 2, (
        "o helper precisa de definicao + uso: %d" % js.count("resolverEmocaoPayload")
    )
    assert re.search(r"resolverEmocaoPayload\s*:\s*resolverEmocaoPayload", js), (
        "o helper puro precisa estar no bloco module.exports"
    )


# ------------------------------------------------------------------
# (2) O RESOLVER REPRODUZ AS HEURISTICAS DA BRIDGE
# ------------------------------------------------------------------

_BRIDGE_RE = r"""
const MOODS = new Set(["happy", "neutral", "love", "sad"]);
const GESTURES = new Set(["thumbup", "ok", "handup", "shrug", "index", "side"]);
const PRAISE_RE = /(?:ótimo|muito bem|parabéns|excelente|mandou bem|great|awesome|perfect|well done|nice job)/i;
function ponte(payload, opts) {
  opts = opts || {};
  const rawMood = payload && typeof payload.mood === "string" ? payload.mood.trim().toLowerCase() : "";
  const rawGesture = payload && typeof payload.gesture === "string" ? payload.gesture.trim().toLowerCase() : "";
  let mood = MOODS.has(rawMood) ? rawMood : "";
  let gesture = GESTURES.has(rawGesture) ? rawGesture : "";
  if (!mood || (!gesture && !rawGesture)) {
    const mainText = (payload && (payload.main_text || payload.reply_pt || payload.reply_en)) || "";
    if (opts && opts.opening) {
      if (!mood) mood = "happy";
      if (!gesture) gesture = "handup";
    } else if (payload && payload.correction) {
      if (!mood) mood = "neutral";
      if (!gesture) gesture = "index";
    } else if (PRAISE_RE.test(mainText)) {
      if (!mood) mood = "happy";
      if (!gesture) gesture = "thumbup";
    } else if (!mood) {
      mood = "happy";
    }
  }
  return { mood: mood, gesture: gesture };
}
"""


def test_resolver_reproduz_exatamente_a_heuristica_da_bridge():
    """O helper relocated NAO pode divergir da bridge (mia-bridge.mjs)."""
    node = _node()
    script = _BRIDGE_RE + r"""
const assert = require("assert");
const m = require(process.argv[2]);

const payloads = [
  null, undefined, {}, "texto", 42, [],
  {main_text: "Great job!"}, {main_text: "hi"}, {main_text: "parabéns"},
  {correction: {corrected: "x"}}, {mood: "love", gesture: "ok"},
  {gesture: "nao-existe"}, {mood: "SAD"}, {mood: " sad ", gesture: " SIDE "},
  {mood: "bogus"}, {reply_pt: "muito bem"}, {reply_en: "awesome"},
  {main_text: "Great job!", correction: {corrected: "y"}},
  {mood: "happy"}, {mood: "happy", gesture: "shrug"}, {gesture: ""},
  {mood: "", gesture: ""}, {mood: null, gesture: null}, {mood: 123, gesture: 456},
  {main_text: null}, {mood: "love"}, {gesture: "handup"}, {correction: null},
  {correction: false},
];
const opcoes = [undefined, null, {}, {opening: true}, {opening: false}, {opening: "sim"}];
let combos = 0;
for (const p of payloads) {
  for (const o of opcoes) {
    const a = m.resolverEmocaoPayload(p, o);
    const b = ponte(p, o);
    combos += 1;
    assert.strictEqual(a.mood, b.mood,
      "divergencia de mood em " + JSON.stringify(p) + " / " + JSON.stringify(o)
      + ": " + JSON.stringify(a) + " vs " + JSON.stringify(b));
    assert.strictEqual(a.gesture, b.gesture,
      "divergencia de gesture em " + JSON.stringify(p) + " / " + JSON.stringify(o)
      + ": " + JSON.stringify(a) + " vs " + JSON.stringify(b));
  }
}
console.log("NODE_T1_DIFERENCIAL_OK " + combos);
"""
    with tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / "dif.js"
        harness.write_text(script, encoding="utf-8")
        run = subprocess.run(
            [node, str(harness), str(APP_JS)],
            capture_output=True, text=True, timeout=60,
        )
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_T1_DIFERENCIAL_OK" in run.stdout


def test_resolver_devolve_o_gesto_vazio_e_nao_undefined():
    """O "sem gesto" e a string VAZIA (`""`) — nunca `undefined`."""
    node = _node()
    script = r"""
const assert = require("assert");
const m = require(process.argv[2]);
const r = m.resolverEmocaoPayload({main_text: "oi, tudo bem?"}, {});
assert.strictEqual(r.gesture, "", "o gesto ausente e a string vazia");
assert.notStrictEqual(r.gesture, undefined, "o gesto ausente NUNCA e undefined");
assert.strictEqual(r.mood, "happy", "sem gesto a emocao e happy");
assert.ok("gesture" in r && "mood" in r, "o contrato e {mood, gesture}: " + JSON.stringify(r));
console.log("NODE_T1_VAZIO_OK");
"""
    with tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / "vazio.js"
        harness.write_text(script, encoding="utf-8")
        run = subprocess.run(
            [node, str(harness), str(APP_JS)],
            capture_output=True, text=True, timeout=60,
        )
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_T1_VAZIO_OK" in run.stdout


# ------------------------------------------------------------------
# (3) A QA DE FALHA: payload malformado NAO lanca
# ------------------------------------------------------------------

def test_payload_malformado_nao_lanca():
    node = _node()
    script = r"""
const m = require(process.argv[2]);
const r = m.resolverEmocaoPayload(undefined, undefined);
if (!r || !r.mood) { console.error("sem mood"); process.exit(1); }
console.log("OK");
"""
    with tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / "falha.js"
        harness.write_text(script, encoding="utf-8")
        run = subprocess.run(
            [node, str(harness), str(APP_JS)],
            capture_output=True, text=True, timeout=60,
        )
    assert run.returncode == 0, run.stderr + run.stdout
    assert "OK" in run.stdout


def test_app_js_passa_no_node_check():
    node = _node()
    run = subprocess.run(
        [node, "--check", str(APP_JS)],
        capture_output=True, text=True, timeout=60,
    )
    assert run.returncode == 0, run.stderr + run.stdout


# ------------------------------------------------------------------
# (4)-(8) O CONTRATO NO HARNESS (DOM falso + vm)
# ------------------------------------------------------------------

def test_render_arma_a_emocao_e_o_historico_a_zera():
    run = _roda_harness()
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_T1_EMOcao_OK" in run.stdout


# ------------------------------------------------------------------
# (8) O SNAPSHOT LOCAL DA RESPOSTA (contrato estatico do texto-fonte)
# ------------------------------------------------------------------

def _corpo_de_funcao(js: str, nome: str) -> str:
    """O corpo da funcao `nome` (ate a proxima funcao de topo)."""
    m = re.search(
        r"^(?:async )?function %s\(.*?\n\}\n" % re.escape(nome),
        js, re.M | re.S,
    )
    assert m, "a funcao %s nao foi encontrada" % nome
    return m.group(0)


# ------------------------------------------------------------------
# (8) AS CHAMADAS DE PLAYBACK: a emocao viaja como ULTIMO argumento
# ------------------------------------------------------------------

# O objeto de opcoes da emocao: `{ emotion: <identificador> }`. E' o
# IDENTIFICADOR (e nao o valor) que importa: o contrato e' "a emocao
# viaja como ULTIMO argumento", nao "a emocao e' esta variavel".
_ARGUMENTO_EMOCAO_RE = re.compile(
    r"^\{\s*emotion:\s*[A-Za-z_$][A-Za-z0-9_$]*\s*\}$"
)


def _argumentos(texto: str) -> list:
    """Os ARGUMENTOS de uma chamada, separados por virgula no nivel
    mais externo (o `{ emotion: ... }` e' UM argumento)."""
    partes = []
    atual = ""
    profundidade = 0
    for c in texto:
        if c in "([{":
            profundidade += 1
        elif c in ")]}":
            profundidade -= 1
        if c == "," and profundidade == 0:
            partes.append(atual.strip())
            atual = ""
            continue
        atual += c
    if atual.strip():
        partes.append(atual.strip())
    return partes


def _chamadas_de_tocar_url_aguardando_fim(texto: str) -> list:
    """As CHAMADAS de `tocarUrlAguardandoFim(` de um texto — cada uma
    como `(posicao, argumentos)`. A DEFINICAO da funcao nao conta (ela
    nao e' uma chamada): o que a precede nao pode ser `function`."""
    chamadas = []
    for m in re.finditer(r"tocarUrlAguardandoFim\s*\(", texto):
        antes = texto[:m.start()].rstrip()
        if antes.endswith("function"):
            continue
        abre = m.end() - 1
        profundidade = 0
        i = abre
        while i < len(texto):
            c = texto[i]
            if c in "([{":
                profundidade += 1
            elif c in ")]}":
                profundidade -= 1
                if profundidade == 0:
                    break
            i += 1
        chamadas.append((m.start(), _argumentos(texto[abre + 1:i])))
    return chamadas


def _numero_de_parametros(js: str, nome: str) -> int:
    """Quantos parametros a funcao `nome` declara."""
    m = re.search(r"function %s\s*\(([^)]*)\)" % re.escape(nome), js)
    assert m, "a funcao %s nao foi encontrada" % nome
    return len([p for p in m.group(1).split(",") if p.strip()])


def _lista_de_pedacos(corpo: str, origem: str) -> str:
    """O NOME da lista de pedacos que o `tocarTutor` monta para um texto
    de origem (`principal` -> o texto principal; `alvoEn` -> o alvo
    em ingles). A identificacao e' SEMANTICA: a lista nasce do texto
    pedido, nao do nome da variavel."""
    m = re.search(
        r"([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*(?:pedacosParaPedir\()?dividirTextoEmPedacos\(\s*%s\s*,"
        % re.escape(origem),
        corpo,
    )
    assert m, "a lista de pedacos de %s nao foi encontrada" % origem
    return m.group(1)


def _urls_de(corpo: str, lista: str) -> set:
    """Os NOMES das variaveis que guardam o audio pedido para uma lista
    de pedacos: a URL do PRIMEIRO pedido (que vira uma promessa, porque
    o ingles e' buscado em paralelo) e a URL de cada pedaco seguinte."""
    nomes = set(re.findall(
        r"(?:var\s+)?([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*await\s+buscarAudioDireto\(\s*%s\s*\[" % re.escape(lista),
        corpo,
    ))
    promessas = set(re.findall(
        r"([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*[^;]*?buscarAudioDireto\(\s*%s\s*\[\s*0\s*\]" % re.escape(lista),
        corpo,
    ))
    for p in promessas:
        nomes |= set(re.findall(
            r"(?:var\s+)?([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*await\s+%s\b" % re.escape(p),
            corpo,
        ))
    return nomes


def test_a_voz_carrega_o_snapshot_local_da_resposta():
    """`enviarFalaAoChat` tira o snapshot ANTES do `carregarSessoes` e
    passa para `falarPayloadVoz` explicitamente."""
    js = _js()
    corpo = _corpo_de_funcao(js, "enviarFalaAoChat")
    assert "var emocaoResposta = dados.deduplicated ? null : emocaoTurno;" in corpo, (
        "o snapshot local tem que ser calculado logo apos o POST: %r" % corpo[-800:]
    )
    assert "if (!dados.deduplicated) emocaoResposta = emocaoTurno;" in corpo, (
        "apos o render (nao-duplicado) o snapshot tem que ser atualizado"
    )
    assert "falarPayloadVoz(dados, { emotion: emocaoResposta })" in corpo, (
        "o snapshot tem que ser passado explicitamente para a fala"
    )
    # A ordem: o snapshot ANTES do `carregarSessoes` (que pode trocar o global).
    pos_snapshot = corpo.index("var emocaoResposta = dados.deduplicated ? null : emocaoTurno;")
    pos_carregar = corpo.index("await carregarSessoes(true);")
    pos_fala = corpo.index("falarPayloadVoz(dados, { emotion: emocaoResposta })")
    assert pos_snapshot < pos_carregar < pos_fala, (
        "a ordem tem que ser snapshot -> carregarSessoes -> fala "
        "(snapshot=%d, carregar=%d, fala=%d)" % (pos_snapshot, pos_carregar, pos_fala)
    )


def test_a_fala_repassa_a_emocao_para_o_tocar_tutor():
    """`falarPayloadVoz(payload, opts)` repassa o `opts` ao `tocarTutor`."""
    js = _js()
    corpo = _corpo_de_funcao(js, "falarPayloadVoz")
    assert "async function falarPayloadVoz(payload, opts)" in corpo, (
        "`falarPayloadVoz` ganha o segundo parametro `opts`"
    )
    assert "tocarTutor(payload, opts)" in corpo, (
        "`falarPayloadVoz` tem que repassar o `opts` ao `tocarTutor`"
    )


def test_o_tocar_tutor_testa_a_presenca_da_chave_e_nao_a_veracidade():
    """O contrato do `null` explicito: presenca da chave, nunca
    veracidade do valor."""
    js = _js()
    corpo = _corpo_de_funcao(js, "tocarTutor")
    assert 'Object.prototype.hasOwnProperty.call(opts, "emotion")' in corpo, (
        "`tocarTutor` tem que testar a PRESENCA da chave `emotion`"
    )
    assert "opts.emotion ? opts.emotion" not in js, (
        "a forma por veracidade (`opts.emotion ? opts.emotion`) nao pode existir"
    )
    assert "var emocao = temEmocao ? opts.emotion : emocaoTurno;" in corpo, (
        "sem a chave, a emocao global armada e a que vale"
    )


def test_o_parametro_novo_e_no_final_em_toda_a_cadeia():
    """O parametro novo e ANEXADO — nenhum parametro existente muda de
    lugar nem a ordem das chamadas."""
    js = _js()
    assert "function tocarAudio(url, token, manterEstadoNoFim, onFimExtra, optsEmocao)" in js
    assert "function tocarUrlAguardandoFim(url, token, manterEstadoNoFim, optsEmocao)" in js
    assert "async function tocarTutor(payload, opts)" in js
    assert "tocarAudio(url, token, manterEstadoNoFim, concluir, optsEmocao)" in js
    # A EMOCAO viaja em TODAS as tocadas — o texto PRINCIPAL e o ALVO EM
    # INGLES — como ULTIMO argumento do `tocarUrlAguardandoFim`.
    #
    # A forma `not in js` (o que o teste afirmava antes) era TOOTHLESS:
    # ela so passava porque a sessao concorrente renomeou a variavel
    # (`urlEn` -> `urlIngles`) e reestruturou o `tocarTutor` (os pedacos
    # do todo 6). Os literais nao existiam mais, entao o teste passava
    # sem olhar para a emocao: SE somebody tirasse `{ emotion: emocao }`
    # de qualquer das duas tocadas, o teste continuaria verde.
    #
    # O contrato e' ESTRUTURAL, nao literal: (a) o texto principal e o
    # alvo em ingles sao reconhecidos pelo PEDIDO que os origina (a
    # lista de pedacos de `principal` / de `alvoEn`), e nao pelo nome da
    # variavel; (b) cada uma das suas tocadas tem que carregar a emocao
    # como ULTIMO argumento. Um `grep` por literal nao sobrevive ao
    # renomeamento — a contagem por call site sobrevive.
    corpo = _corpo_de_funcao(js, "tocarTutor")
    lista_principal = _lista_de_pedacos(corpo, "principal")
    lista_ingles = _lista_de_pedacos(corpo, "alvoEn")
    assert lista_principal != lista_ingles, (
        "o texto principal e o alvo em ingles tem que ter listas de "
        "pedacos distintas (principal=%s, ingles=%s)" % (lista_principal, lista_ingles)
    )
    urls_principal = _urls_de(corpo, lista_principal)
    urls_ingles = _urls_de(corpo, lista_ingles)
    assert urls_principal, "nenhuma URL do texto principal foi encontrada"
    assert urls_ingles, "nenhuma URL do alvo em ingles foi encontrada"
    assert not (urls_principal & urls_ingles), (
        "as URLs do texto principal e do alvo em ingles nao podem se "
        "confundir: %r" % (urls_principal & urls_ingles,)
    )

    # O numero de parametros que a chamada tem que ter: o do
    # `tocarUrlAguardandoFim` (o novo e' ANEXADO, nunca inserido).
    n_parametros = _numero_de_parametros(js, "tocarUrlAguardandoFim")

    # (a) O TEXTO PRINCIPAL: toda a sua tocada leva a emocao.
    chamadas_principal = [
        args for _pos, args in _chamadas_de_tocar_url_aguardando_fim(corpo)
        if args and args[0] in urls_principal
    ]
    assert chamadas_principal, (
        "o texto principal nao tem nenhuma tocada: urls=%r" % (sorted(urls_principal),)
    )
    for args in chamadas_principal:
        assert len(args) == n_parametros, (
            "a chamada do texto principal tem que ter os %d argumentos "
            "(url, token, manterEstadoNoFim, optsEmocao): %r" % (n_parametros, args)
        )
        assert _ARGUMENTO_EMOCAO_RE.match(args[-1]), (
            "a tocada do texto principal tem que carregar a emocao como "
            "ULTIMO argumento: %r" % (args[-1],)
        )
    # (b) O ALVO EM INGLES: TODAS as suas tocadas (o primeiro pedaco e
    # cada pedaco seguinte) levam a emocao. E' aqui que o `not in js`
    # antigo era cego.
    chamadas_ingles = [
        args for _pos, args in _chamadas_de_tocar_url_aguardando_fim(corpo)
        if args and args[0] in urls_ingles
    ]
    assert chamadas_ingles, (
        "o alvo em ingles nao tem nenhuma tocada (a frase em ingles "
        "precisa ser falada): urls=%r" % (sorted(urls_ingles),)
    )
    for args in chamadas_ingles:
        assert len(args) == n_parametros, (
            "a chamada do alvo em ingles tem que ter os %d argumentos "
            "(url, token, manterEstadoNoFim, optsEmocao): %r" % (n_parametros, args)
        )
        assert _ARGUMENTO_EMOCAO_RE.match(args[-1]), (
            "a tocada do alvo em INGLES tem que carregar a emocao como "
            "ULTIMO argumento (o gesto viaja com a frase em ingles): %r" % (args[-1],)
        )
    # (c) NENHUMA tocada do `tocarTutor` fica sem a emocao (a contagem
    # fecha: toda chamada ou e' do principal ou e' do ingles).
    total = len(_chamadas_de_tocar_url_aguardando_fim(corpo))
    assert total == len(chamadas_principal) + len(chamadas_ingles), (
        "toda tocada do `tocarTutor` tem que ser do texto principal ou do "
        "alvo em ingles (e as DUAS tem que levar a emocao): %d" % total
    )


def test_a_bridge_3d_recebe_a_emocao_no_play_audio_url():
    """A emocao viaja para a bridge 3D (que a aplica no inicio real)."""
    js = _js()
    assert "window.MiaAvatar3D.playAudioUrl(url, rateReproducao, fim3d, { emotion: emocaoAudio })" in js, (
        "a chamada da bridge 3D tem que carregar a emocao"
    )


def test_o_balao_captura_a_emocao_no_momento_da_bolha():
    """A bolha captura a emocao do SEU turno e a passa no replay."""
    js = _js()
    corpo = _corpo_de_funcao(js, "balaoTutor")
    assert "var emocaoBalao = emocaoTurno;" in corpo, (
        "a bolha tem que capturar a emocao armada no momento da montagem"
    )
    assert "tocarTutor(obj, { emotion: emocaoBalao })" in corpo, (
        "o replay tem que passar a emocao capturada"
    )


def test_o_historico_zera_a_emocao_antes_das_bolhas():
    """O historico nunca herda o gesto de outro turno."""
    js = _js()
    corpo = _corpo_de_funcao(js, "renderizarHistorico")
    pos_zero = corpo.index("emocaoTurno = null;")
    pos_bolhas = corpo.index("balaoTutor(payloadHist, correction)")
    assert pos_zero < pos_bolhas, (
        "o historico tem que zerar a emocao ANTES de montar as bolhas "
        "(zero=%d, bolhas=%d)" % (pos_zero, pos_bolhas)
    )


def test_o_render_arma_a_emocao_e_nao_a_aplica():
    """O render ARMA; ele nao APLICA gesto nenhum."""
    js = _js()
    corpo = _corpo_de_funcao(js, "atualizarLegendaVoz")
    assert "emocaoTurno = resolverEmocaoPayload(payload, { opening: aberturaRenderEmCurso });" in corpo, (
        "o render tem que ARMAR a emocao resolvida"
    )
    assert "MiaAvatar3D" not in corpo, (
        "o render nao pode mexer no avatar 3D: %r" % corpo
    )


def test_a_resposta_deduplicada_nao_arma_gesto():
    """O guarda de dedup: uma resposta deduplicada nao arma gesto."""
    js = _js()
    corpo = _corpo_de_funcao(js, "atualizarLegendaVoz")
    assert "var duplicada = !!(payload && payload.deduplicated);" in corpo
    assert "if (duplicada) {" in corpo and "emocaoTurno = null;" in corpo, (
        "a resposta deduplicada tem que zerar a emocao armada"
    )
    assert "} else {\n    emocaoTurno = resolverEmocaoPayload(payload, { opening: aberturaRenderEmCurso });" in corpo, (
        "a resolucao da emocao so acontece para o turno que NAO e duplicado"
    )
    # A guarda vem ANTES do early return (`if (!wrap || !txtEl) return;`):
    # um payload duplicado nunca deixa a emocao de outro turno viva.
    pos_guarda = corpo.index("var duplicada = !!(payload && payload.deduplicated);")
    pos_return = corpo.index("if (!wrap || !txtEl) return;")
    assert pos_guarda < pos_return, (
        "a guarda de dedup tem que vir antes do early return "
        "(guarda=%d, return=%d)" % (pos_guarda, pos_return)
    )


# ------------------------------------------------------------------
# (9) AS MUTACOES: o contrato tem que pegar cada defeito
# ------------------------------------------------------------------

def test_mutacao_tirar_o_teste_de_presenca_faz_o_contrato_falhar():
    """A `null` explicito passa a herdar o global quando o teste de
    presenca da chave some (o defeito classico de veracidade)."""
    js = _js()
    original = 'var temEmocao = opts && Object.prototype.hasOwnProperty.call(opts, "emotion");'
    mutado = 'var temEmocao = !!(opts && opts.emotion);'
    assert original in js, "o teste de presenca da chave nao foi encontrado"
    js_mutado = js.replace(original, mutado, 1)
    assert js_mutado != js, "a mutacao nao mudou nada"

    with tempfile.TemporaryDirectory() as tmp:
        app_mutado = Path(tmp) / "app.js"
        app_mutado.write_text(js_mutado, encoding="utf-8")
        harness = Path(tmp) / "harness.js"
        harness.write_text(_HARNESS_JS, encoding="utf-8")
        run = subprocess.run(
            [_node(), str(harness), str(app_mutado)],
            capture_output=True, text=True, timeout=60,
        )
    assert run.returncode != 0, (
        "a mutacao (tirar o teste de presenca) NAO pode passar: " + run.stdout + run.stderr
    )
    assert "NODE_T1_EMOcao_OK" not in run.stdout


def test_mutacao_fazer_o_ramo_de_dedup_disparar_faz_o_contrato_falhar():
    """O ramo de deduplicacao some: o `correction` do duplicado passa a
    disparar a heuristica e a resposta duplicada gesticula."""
    js = _js()
    original = "var duplicada = !!(payload && payload.deduplicated);"
    mutado = "var duplicada = false;"
    assert original in js, "o guarda de dedup nao foi encontrado"
    js_mutado = js.replace(original, mutado, 1)
    assert js_mutado != js, "a mutacao nao mudou nada"

    with tempfile.TemporaryDirectory() as tmp:
        app_mutado = Path(tmp) / "app.js"
        app_mutado.write_text(js_mutado, encoding="utf-8")
        harness = Path(tmp) / "harness.js"
        harness.write_text(_HARNESS_JS, encoding="utf-8")
        run = subprocess.run(
            [_node(), str(harness), str(app_mutado)],
            capture_output=True, text=True, timeout=60,
        )
    assert run.returncode != 0, (
        "a mutacao (o ramo de dedup deixa de disparar) NAO pode passar: "
        + run.stdout + run.stderr
    )
    assert "NODE_T1_EMOcao_OK" not in run.stdout
