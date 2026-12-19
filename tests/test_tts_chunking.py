"""Testes do TODO 6 (plano `avatar-audio-bargein`, l.379-410): a fala
LONGA em PEDACOS — no maximo 1000 caracteres por pedido ao TTS.

O que estes testes provam (o padrao ja usado pelo repo — nao ha
navegador headless aqui: contrato estatico sobre o texto-fonte +
`node --check` + `node -e` sobre o `module.exports` + o harness de DOM
falso com `vm` e a bridge 3D stubada + o `TestClient` do FastAPI):

- (1) O HELPER PURO `dividirTextoEmPedacos(texto, limite)`:
  vazio/branco -> `[]`; cada pedaco com `.length <= limite`; prefere o
  FIM DE FRASE, depois o FIM DE PALAVRA, depois o CORTE SECO; NUNCA
  parte um par de surrogates; e a quebra e' SEM PERDAS (concatenar os
  pedacos reproduz o texto original).
- (2) O PEDIDO EM BRANCO: um pedaco SO COM ESPACO nunca e' pedido
  (o servidor responde 400 — `_validate_text`, app/tts.py:792-802 — e
  a sequencia inteira morreria). A quebra continua sem perdas; o filtro
  e' do PEDIDO.
- (3) A ORDEM DA TOCA: os pedacos do texto principal sao tocados
  primeiro, em ordem, e o INGLES vem DEPOIS do ultimo pedaco do
  principal. A ordem dos PEDIDOS nao e' afirmada (o ingles e' buscado
  em paralelo, de proposito).
- (4) O SERVIDOR: um `POST /api/tts` com 1001 caracteres continua
  respondendo 400 e nunca chega ao motor de sintese (o cliente quebra
  o texto; o limite do servidor nao muda).

O repositorio nao tem navegador headless: o harness de DOM falso
(`vm` + DOM inventado) e' o caminho do repositorio para exercitar
codigo preso ao DOM.
"""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "app" / "static"
APP_JS = STATIC_DIR / "app.js"

# O limite do SERVIDOR (`MAX_TEXT_CHARS`, app/tts.py:149). O cliente
# nunca pede mais do que isso num pedido so.
LIMITE = 1000


def _js() -> str:
    return APP_JS.read_text(encoding="utf-8")


def _node() -> str:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    return node


def _corpo_de_funcao(js: str, nome: str) -> str:
    """O corpo da funcao de topo `nome` (do `function` ate o `}` que
    fecha a funcao — por CONTAGEM DE CHAVES, e nao por regex: o corpo
    tem funcoes aninhadas)."""
    m = re.search(r"^(?:async )?function %s\(" % re.escape(nome), js, re.M)
    assert m, "a funcao %s nao foi encontrada" % nome
    inicio = m.start()
    abre = js.index("{", m.end() - 1)
    profundidade = 0
    i = abre
    while i < len(js):
        c = js[i]
        if c == "{":
            profundidade += 1
        elif c == "}":
            profundidade -= 1
            if profundidade == 0:
                return js[inicio:i + 1]
        i += 1
    raise AssertionError("a funcao %s nao fecha" % nome)


def _rodar_node(script: str, app_js: Path = None) -> subprocess.CompletedProcess:
    """Roda um `node -e` com o `module.exports` do app.js carregado.

    O `app.js` e' carregado do CAMINHO (o arquivo real ou uma COPIA
    mutada) — e' assim que a QA de mutacao prova que o teste morde
    sem tocar no arquivo de verdade."""
    node = _node()
    caminho = str(Path(app_js) if app_js else APP_JS)
    fonte = (
        "const assert=require('assert');\n"
        "const m=require(%s);\n" % ('"%s"' % caminho)
    ) + script
    return subprocess.run(
        [node, "-e", fonte], capture_output=True, text=True, timeout=90,
    )


def _copia_mutada(js: str, antigo: str, novo: str, nome: str = "tocarTutor") -> str:
    """Aplica uma mutacao DENTRO do corpo de uma funcao (o arquivo real
    nunca e' tocado) e devolve o fonte inteiro."""
    corpo = _corpo_de_funcao(js, nome)
    assert antigo in corpo, (
        "a mutacao nao encontrou o alvo em %s: %r" % (nome, antigo[:80])
    )
    return js.replace(corpo, corpo.replace(antigo, novo, 1), 1)


# ------------------------------------------------------------------
# O HARNESS: DOM falso + `vm` + `window.MiaAvatar3D` stubado +
# um `fetch` FALSO que REGISTRA os textos pedidos.
#
# O harness e' parametrizado pelo cenario (o 2o argumento). E' ele que
# decide o que o `fetch` devolve e o que a bridge registra.
# ------------------------------------------------------------------

_HARNESS_JS = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const APP_JS = process.argv[2];
const CENARIO = process.argv[3] || "pedacos";
const src = fs.readFileSync(APP_JS, "utf8");

/* ---------- DOM falso ---------- */

function criaEl(tag, id) {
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
    id: id || "",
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
    toggle: (c, f) => {
      const on = f === undefined ? !el._classes.has(c) : !!f;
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
  el.addEventListener = (ev, fn) => {
    (el.listeners[ev] = el.listeners[ev] || []).push(fn);
  };
  el.removeEventListener = () => {};
  el.focus = () => {};
  el.click = function () {
    const fns = el.listeners["click"] || [];
    for (const fn of fns.slice()) fn({ preventDefault() {} });
  };
  el.querySelectorAll = () => [];
  el.querySelector = () => null;
  return el;
}

const slots = {};
function slot(id) {
  if (!slots[id]) {
    slots[id] = criaEl("div", id);
    slots[id].id = id;
  }
  return slots[id];
}

[
  "voz-legenda-mia", "voz-legenda-texto", "chat-messages", "send-btn",
  "estado-pill", "lista-sessoes", "voz-estado", "voz-erro", "voz-avatar",
  "voz-transcricao-atual", "main-conversa", "btn-foco-chat", "btn-foco-voz",
  "btn-falar-agora-voz", "btn-falar-agora-texto", "message-input",
  "chat-erro", "chat-pendente", "btn-enviar", "mia-boca-fala",
].forEach(slot);

/* ---------- a bridge 3D stubada ---------- */

const RELATORIO = {
  /* cada `playAudioUrl` e' uma TOCA: o que a bridge recebeu, em ordem */
  tocados: [],
  /* os TEXTOS pedidos ao TTS, em ordem de pedido */
  pedidos: [],
};

const MiaAvatar3D = {
  isReady: function () { return true; },
  playAudioUrl: function (url, rate, onEnded, opts) {
    RELATORIO.tocados.push({ url: String(url), opts: opts || {} });
    /* o audio "termina" no proximo tick: o playback e' sincrono do
     * ponto de vista do teste (sem temporizador, sem relogio). */
    if (typeof onEnded === "function") onEnded();
    return Promise.resolve({ stop: function () {} });
  },
  cancelarAudio: function () {},
  stopAudio: function () {},
  setVoiceState: function () {},
  setVisible: function () {},
  setEnabled: function () {},
  unlockAudio: function () {},
  getPreset: function () { return "custom"; },
  setPreset: function () {},
  init: function () {},
};

function FakeAudio(url) {
  this.src = url;
  this.listeners = {};
  this.paused = true;
  this.playbackRate = 1;
}
FakeAudio.prototype.addEventListener = function (ev, fn) {
  (this.listeners[ev] = this.listeners[ev] || []).push(fn);
};
FakeAudio.prototype.removeEventListener = function () {};
FakeAudio.prototype.play = function () { this.paused = false; return Promise.resolve(); };
FakeAudio.prototype.pause = function () { this.paused = true; };

/* ---------- contexto ---------- */

const ctx = {
  console: console,
  module: { exports: {} },
  document: {
    readyState: "loading",
    addEventListener: function () {},
    removeEventListener: function () {},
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
    URLSearchParams: URLSearchParams,
  },
  navigator: {},
  MediaRecorder: function () {},
  Audio: FakeAudio,
  Blob: Blob,
  AbortController: AbortController,
  URL: {
    /* A URL do blob carrega o TEXTO pedido: e' o que permite
     * afirmar a ORDEM da TOCA (a URL de cada tocada). */
    createObjectURL: function (b) { return "blob:" + String(b && b.texto || "fake"); },
  },
  /* O FETCH FALSO: ele REGISTRA o texto pedido (e' o contador de
   * pedidos do TTS) e devolve um blob. */
  fetch: function (url, opcoes) {
    if (String(url).endsWith("/health")) {
      return Promise.resolve({ok: true, json: function () { return Promise.resolve({}); }});
    }
    let texto = "";
    let lang = "";
    try {
      const corpo = JSON.parse(opcoes.body);
      texto = String(corpo.text || "");
      lang = String(corpo.lang || "");
    } catch (e) { /* sem corpo */ }
    RELATORIO.pedidos.push({ texto: texto, lang: lang });
    /* O cenario de ERRO: o pedido N fails (o `fetch` devolve 400 e o
     * `buscarAudioDireto` LANCA). */
    if (ctx.__falharNoPedido && RELATORIO.pedidos.length === ctx.__falharNoPedido) {
      return Promise.resolve({
        ok: false, status: 400,
        json: function () { return Promise.resolve({ detail: "erro" }); },
        headers: { get: function () { return null; } },
      });
    }
    return Promise.resolve({
      ok: true, status: 200,
      blob: function () { return Promise.resolve({ texto: texto }); },
      headers: { get: function () { return null; } },
      json: function () { return Promise.resolve({}); },
    });
  },
  setTimeout: setTimeout,
  clearTimeout: clearTimeout,
  setInterval: setInterval,
  clearInterval: clearInterval,
  requestAnimationFrame: function () { return 0; },
  cancelAnimationFrame: function () {},
};
ctx.exports = ctx.module.exports;
vm.createContext(ctx);
vm.runInContext(src, ctx);

ctx.__relatorio = RELATORIO;

function dormir(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

async function main() {
  const m = ctx.module.exports;

  /* ================= (1) O HELPER PURO ================= */

  /* Vazio / so com espaco -> nenhum pedaco. */
  assert.equal(JSON.stringify(m.dividirTextoEmPedacos("", 1000)), "[]", "vazio -> []");
  assert.equal(JSON.stringify(m.dividirTextoEmPedacos("   ", 1000)), "[]", "branco -> []");
  assert.equal(JSON.stringify(m.dividirTextoEmPedacos("\n\t ", 1000)), "[]", "branco -> []");
  assert.equal(JSON.stringify(m.dividirTextoEmPedacos(null, 1000)), "[]", "null -> []");
  assert.equal(JSON.stringify(m.dividirTextoEmPedacos(undefined, 1000)), "[]", "undefined -> []");

  /* O limite padrao e' o do SERVIDOR (1000). */
  assert.strictEqual(m.MAX_CARACTERES_TTS, 1000,
    "o limite padrao do cliente tem que ser o MAX_TEXT_CHARS do servidor");
  const milEUm = m.dividirTextoEmPedacos("a".repeat(1001));
  assert.strictEqual(milEUm.length, 2, "1001 caracteres -> 2 pedacos");
  assert(milEUm.every(function (x) { return x.length <= 1000; }),
    "nenhum pedaco pode passar do limite");

  /* Um texto que cabe inteiro -> UM pedaco, igual a entrada. */
  assert.equal(JSON.stringify(m.dividirTextoEmPedacos("First. Second. Third.", 1000)),
    JSON.stringify(["First. Second. Third."]));

  /* SEM ESPACO e SEM FRASE: 1500 caracteres -> 2 pedacos, sem perdas. */
  const semEspaco = "a".repeat(1500);
  const pSemEspaco = m.dividirTextoEmPedacos(semEspaco, 1000);
  assert.strictEqual(pSemEspaco.length, 2, "1500 sem espaco -> 2 pedacos");
  assert(pSemEspaco.every(function (x) { return x.length <= 1000; }),
    "todo pedaco tem que caber no limite");
  assert.strictEqual(pSemEspaco.join(""), semEspaco,
    "a quebra tem que ser SEM PERDAS (1500 sem espaco)");

  /* O FIM DE FRASE e' preferido: o corte acontece DEPOIS do sinal. */
  const comFrase = ("Frase um. ").repeat(120) + "Fim.";
  const pFrase = m.dividirTextoEmPedacos(comFrase, 1000);
  assert(pFrase.every(function (x) { return x.length <= 1000; }),
    "todo pedaco tem que caber no limite");
  assert.strictEqual(pFrase.join(""), comFrase, "a quebra tem que ser SEM PERDAS");
  assert(/[.!?]\s*$/.test(pFrase[0]),
    "o primeiro pedaco tem que terminar num fim de frase: " + JSON.stringify(pFrase[0].slice(-12)));

  /* O FIM DE PALAVRA quando nao ha frase: o corte e' no ultimo espaco. */
  const comPalavra = ("palavra ".repeat(200)).trim();
  const pPalavra = m.dividirTextoEmPedacos(comPalavra, 1000);
  assert(pPalavra.every(function (x) { return x.length <= 1000; }));
  assert.strictEqual(pPalavra.join(""), comPalavra, "a quebra tem que ser SEM PERDAS");
  assert(/\s$/.test(pPalavra[0]) || /^\S/.test(pPalavra[0]),
    "o primeiro pedaco tem que quebrar num limite de palavra");

  /* (2) O CASO DO ESPACO INTERNO: o CORPO do texto e' maior que o
   * limite, entao o corte cai sobre uma corrida de espacos e um
   * pedaco SO COM ESPACO aparece. A quebra CONTINUA sem perdas. */
  const comEspacoLongo = "a".repeat(20) + " ".repeat(2200) + "b".repeat(20);
  const pEspaco = m.dividirTextoEmPedacos(comEspacoLongo, 1000);
  assert(pEspaco.some(function (x) { return x.trim() === ""; }),
    "a entrada tem que produzir pelo menos um pedaco SO COM ESPACO "
    + "(o corte cai sobre a corrida de espacos)");
  assert.strictEqual(pEspaco.join(""), comEspacoLongo,
    "mesmo com o pedaco em branco, a quebra tem que ser SEM PERDAS");

  /* (3) O PAR DE SURROGATES: o emoji nao pode ser partido. A
   * afirmacao e' sobre a LISTA de pedacos (o `join` conserta a
   * string e esconderia um corte quebrado). */
  const comEmoji = "x".repeat(999) + "\u{1F600}" + "y";
  const pEmoji = m.dividirTextoEmPedacos(comEmoji, 1000);
  assert(pEmoji.every(function (x) { return x.length <= 1000; }),
    "todo pedaco tem que caber no limite");
  assert.strictEqual(pEmoji.join(""), comEmoji,
    "a quebra tem que ser SEM PERDAS (com emoji)");
  pEmoji.forEach(function (pedaco, i) {
    if (!pedaco.length) return;
    const ultimo = pedaco.charCodeAt(pedaco.length - 1);
    assert(!(ultimo >= 0xD800 && ultimo <= 0xDBFF),
      "o pedaco " + i + " termina num surrogate ALTO solto (o emoji foi partido): "
      + JSON.stringify(pedaco.slice(-3)));
  });

  console.log("NODE_HELPER_OK");

  /* ================= (2)/(3) A TOCA EM SEQUENCIA ================= */

  /* Um texto principal LONGO (2 pedacos) e uma parte em ingles. */
  const principalLongo = "Frase um do texto principal. ".repeat(45)
    + "Segunda parte do texto principal que termina aqui.";
  const pedacosEsperados = m.dividirTextoEmPedacos(principalLongo, 1000)
    .filter(function (c) { return c.trim() !== ""; });
  assert(pedacosEsperados.length >= 2,
    "o texto principal do cenario tem que gerar pelo menos 2 pedacos");

  RELATORIO.pedidos.length = 0;
  RELATORIO.tocados.length = 0;
  ctx.voz.active = false;
  ctx.voz.paused = false;

  await ctx.tocarTutor(
    { reply_pt: principalLongo, main_lang: "pt", target_en: "Good morning!" },
    { emotion: { mood: "happy", gesture: "thumbup" } }
  );

  /* (a) O NUMERO DE PEDIDOS: um pedido por pedaco NAO EM BRANCO (e o
   * ingles conta como um pedido). */
  const naoBrancos = pedacosEsperados.length + 1; /* + o ingles */
  assert.strictEqual(RELATORIO.pedidos.length, naoBrancos,
    "tem que haver um pedido por pedaco nao em branco (pedidos="
    + RELATORIO.pedidos.length + ", esperado=" + naoBrancos + ")");
  assert(RELATORIO.pedidos.every(function (p) { return p.texto.trim() !== ""; }),
    "nenhum pedido pode levar um texto em branco (o servidor responde 400)");

  /* (b) A ORDEM DA TOCA: os pedacos do PRIMEIRO texto, em ordem, e o
   * INGLES depois do ultimo. A ordem dos PEDIDOS nao e' afirmada (o
   * ingles e' buscado em paralelo, de proposito). */
  assert.strictEqual(RELATORIO.tocados.length, naoBrancos,
    "tem que haver uma TOCA por pedaco");
  pedacosEsperados.forEach(function (pedaco, i) {
    assert.strictEqual(RELATORIO.tocados[i].url.indexOf(pedaco) >= 0, true,
      "a tocada " + i + " tem que ser o pedaco " + i + " do texto principal");
  });
  assert(RELATORIO.tocados[pedacosEsperados.length].url.indexOf("Good morning!") >= 0,
    "o ingles tem que tocar DEPOIS do ultimo pedaco do texto principal: "
    + JSON.stringify(RELATORIO.tocados.map(function (t) { return t.url; })));

  /* (c) A EMOCAO e' REARMADA em CADA pedaco (cada pedaco e' um
   * segmento de audio PROPRIO). */
  RELATORIO.tocados.forEach(function (t, i) {
    assert.ok(t.opts && Object.prototype.hasOwnProperty.call(t.opts, "emotion"),
      "a tocada " + i + " tem que levar a chave `emotion`");
    assert.deepStrictEqual(
      JSON.parse(JSON.stringify(t.opts.emotion)),
      { mood: "happy", gesture: "thumbup" },
      "a tocada " + i + " tem que levar o gesto da resposta");
  });

  console.log("NODE_TOCA_OK");

  /* ================= (4) O PEDIDO EM BRANCO ================= */

  /* O MESMO texto com o ESPACO INTERIOR LONGO: um pedaco em branco
   * aparece e ele NUNCA pode ser pedido. */
  const comEspacoLongo2 = "a".repeat(20) + " ".repeat(2200) + "b".repeat(20);
  const todosOsPedacos = m.dividirTextoEmPedacos(comEspacoLongo2, 1000);
  const emBranco = todosOsPedacos.filter(function (c) { return c.trim() === ""; });
  assert(emBranco.length >= 1,
    "o cenario tem que produzir pelo menos um pedaco em branco");

  RELATORIO.pedidos.length = 0;
  RELATORIO.tocados.length = 0;
  await ctx.tocarTutor(
    { reply_pt: comEspacoLongo2, main_lang: "pt" },
    { emotion: { mood: "neutral", gesture: "index" } }
  );
  const naoBrancos2 = todosOsPedacos.filter(function (c) { return c.trim() !== ""; });
  assert.strictEqual(RELATORIO.pedidos.length, naoBrancos2.length,
    "o numero de pedidos tem que ser o numero de pedacos NAO EM BRANCO "
    + "(pedidos=" + RELATORIO.pedidos.length + ", nao-brancos=" + naoBrancos2.length + ")");
  assert(RELATORIO.pedidos.every(function (p) { return p.texto.trim() !== ""; }),
    "nenhum pedido pode levar um texto em branco");
  assert(RELATORIO.pedidos.some(function (p) { return p.texto.trim() === ""; }) === false,
    "o pedaco em branco nao pode ser pedido (o servidor responderia 400)");

  console.log("NODE_BRANCOS_OK");

  /* ================= (5) O ERRO NO MEIO ================= */

  /* Um erro no SEGUNDO pedido: a sequencia PARA (o terceiro nao e'
   * pedido) e o erro sobe. */
  RELATORIO.pedidos.length = 0;
  RELATORIO.tocados.length = 0;
  ctx.__falharNoPedido = 2;
  const longo3 = "Frase um do texto principal. ".repeat(45)
    + "Segunda parte do texto principal que termina aqui.";
  let erroRecebido = null;
  try {
    await ctx.tocarTutor({ reply_pt: longo3, main_lang: "pt" }, { emotion: null });
  } catch (e) {
    erroRecebido = e;
  }
  assert(erroRecebido !== null, "o erro do TTS tem que subir (o `catch` relanca)");
  assert.strictEqual(RELATORIO.pedidos.length, 2,
    "a sequencia tem que PARAR no primeiro erro (pedidos="
    + RELATORIO.pedidos.length + ")");
  assert.strictEqual(ctx.falaTutoraEmAndamento, false,
    "o estado do turno tem que ter sido limpo pelo `catch`");

  console.log("NODE_ERRO_OK");
}

main().then(function () {
  console.log("NODE_OK");
  /* o app real deixa timers vivos: o harness precisa SAIR. */
  process.exit(0);
}).catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""


def _rodar_harness(cenario: str = "pedacos", app_js: Path = None) -> subprocess.CompletedProcess:
    """Roda o harness node com um cenario e devolve o resultado."""
    node = _node()
    app_js = Path(app_js) if app_js else APP_JS
    with tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / "harness.js"
        harness.write_text(_HARNESS_JS, encoding="utf-8")
        return subprocess.run(
            [node, str(harness), str(app_js), cenario],
            capture_output=True, text=True, timeout=90,
        )


# ------------------------------------------------------------------
# (1) O CONTRATO ESTATICO
# ------------------------------------------------------------------


def test_o_app_js_declara_o_helper_dos_pedacos():
    """O helper puro existe, esta no `module.exports` e o `tocarTutor`
    usa ele."""
    js = _js()
    assert "function dividirTextoEmPedacos(texto, limite)" in js, (
        "o helper puro `dividirTextoEmPedacos` tem que existir no app.js"
    )
    assert "dividirTextoEmPedacos: dividirTextoEmPedacos" in js, (
        "o helper puro tem que estar no `module.exports`"
    )
    # O `tocarTutor` usa o helper para o texto principal E para o ingles.
    corpo = _corpo_de_funcao(js, "tocarTutor")
    assert "dividirTextoEmPedacos(principal," in corpo, (
        "o `tocarTutor` tem que quebrar o texto principal"
    )
    assert "dividirTextoEmPedacos(alvoEn," in corpo, (
        "o `tocarTutor` tem que quebrar a parte em ingles"
    )
    # O FILTRO do pedido: um pedaco so com espaco nunca e' pedido.
    assert "pedacosParaPedir(" in corpo, (
        "o `tocarTutor` tem que filtrar os pedacos em branco ANTES do pedido"
    )


def test_o_app_js_passa_no_node_check():
    node = _node()
    run = subprocess.run([node, "--check", str(APP_JS)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr + run.stdout


def test_o_limite_do_cliente_e_o_limite_do_servidor():
    """O cliente usa o MESMO limite do servidor (`MAX_TEXT_CHARS`,
    app/tts.py:149)."""
    js = _js()
    assert "var MAX_CARACTERES_TTS = 1000;" in js, (
        "o cliente tem que usar o limite de 1000 caracteres do servidor"
    )
    tts_py = (REPO_ROOT / "app" / "tts.py").read_text(encoding="utf-8")
    assert "MAX_TEXT_CHARS = 1000" in tts_py, (
        "o `MAX_TEXT_CHARS` do servidor mudou (o cliente tem que acompanhar)"
    )


# ------------------------------------------------------------------
# (2) O HELPER PURO (node)
# ------------------------------------------------------------------


def test_o_helper_puro_quebra_sem_perdas_e_respeita_o_limite():
    """As PROPRIEDADES do helper: `[]` no vazio, nenhum pedaco acima do
    limite, e a quebra sem perdas."""
    run = _rodar_node("""
const t = "a".repeat(1001);
const c = m.dividirTextoEmPedacos(t, 1000);
assert.strictEqual(c.length, 2);
assert(c.every(x => x.length <= 1000));
assert.strictEqual(c.join(""), t);
assert.deepStrictEqual(m.dividirTextoEmPedacos("First. Second. Third.", 1000), ["First. Second. Third."]);
assert.deepStrictEqual(m.dividirTextoEmPedacos("", 1000), []);
const sp = "x".repeat(999) + "\\u{1F600}" + "y";
const cs = m.dividirTextoEmPedacos(sp, 1000);
assert.strictEqual(cs.join(""), sp);
assert(cs.every(x => x.length <= 1000));
console.log("NODE_PLANO_OK");
""")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "NODE_PLANO_OK" in run.stdout


def test_o_helper_puro_cai_no_texto_malformado():
    """O helper sobrevive: vazio, so com espaco, sem espaco, sem frase e
    o corte dentro de um emoji."""
    run = _rodar_node("""
/* vazio / branco */
assert.deepStrictEqual(m.dividirTextoEmPedacos("", 1000), []);
assert.deepStrictEqual(m.dividirTextoEmPedacos("    ", 1000), []);
assert.deepStrictEqual(m.dividirTextoEmPedacos(null, 1000), []);
assert.deepStrictEqual(m.dividirTextoEmPedacos(undefined, 1000), []);
/* limite invalido -> o padrao (1000) */
assert.strictEqual(m.dividirTextoEmPedacos("a".repeat(1200), 0).length, 2);
assert.strictEqual(m.dividirTextoEmPedacos("a".repeat(1200), -5).length, 2);
assert.strictEqual(m.dividirTextoEmPedacos("a".repeat(1200), NaN).length, 2);
/* sem espaco e sem frase: corte seco */
const duro = "z".repeat(2500);
const pDuro = m.dividirTextoEmPedacos(duro, 1000);
assert.strictEqual(pDuro.length, 3);
assert(pDuro.every(x => x.length <= 1000));
assert.strictEqual(pDuro.join(""), duro);
/* o corte dentro de um emoji: o par de surrogates nao e partido */
const emoji = "q".repeat(999) + "\\u{1F600}" + "w";
const pEmoji = m.dividirTextoEmPedacos(emoji, 1000);
assert(pEmoji.every(x => x.length <= 1000));
assert.strictEqual(pEmoji.join(""), emoji);
pEmoji.forEach((pedaco, i) => {
  if (!pedaco.length) return;
  const ultimo = pedaco.charCodeAt(pedaco.length - 1);
  assert(!(ultimo >= 0xD800 && ultimo <= 0xDBFF),
    "pedaco " + i + " termina num surrogate ALTO solto");
});
console.log("NODE_MALFORMADO_OK");
""")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "NODE_MALFORMADO_OK" in run.stdout


# ------------------------------------------------------------------
# (3) O PEDIDO EM BRANCO (o caso que o plano exige)
# ------------------------------------------------------------------


def test_o_pedido_em_branco_e_o_erro_do_meio_e_a_ordem_da_toca():
    """O harness node: o pedaco em branco nunca e' pedido, a ordem da
    TOCA e' principal-depois-ingles, e o erro no meio para a
    sequencia."""
    run = _rodar_harness()
    assert run.returncode == 0, run.stdout + run.stderr
    for marcador in ("NODE_HELPER_OK", "NODE_TOCA_OK", "NODE_BRANCOS_OK", "NODE_ERRO_OK", "NODE_OK"):
        assert marcador in run.stdout, (
            "faltou o marcador %s na saida do harness:\n%s" % (marcador, run.stdout + run.stderr)
        )


def test_a_mutacao_sem_o_filtro_do_pedido_em_branco_faz_o_contrato_falhar():
    """A MUTACAO que remove o filtro do pedido (o pedaco em branco
    passa a ser pedido) tem que fazer o teste do numero de PEDIDOS
    falhar. E' a prova de que o teste morde — um `grep` verde nao e'
    prova."""
    js = _js()
    mutada = _copia_mutada(
        js,
        "var pedacosPrincipal = pedacosParaPedir(dividirTextoEmPedacos(principal, MAX_CARACTERES_TTS));",
        "var pedacosPrincipal = dividirTextoEmPedacos(principal, MAX_CARACTERES_TTS);",
    )
    with tempfile.TemporaryDirectory() as tmp:
        caminho = Path(tmp) / "app.js"
        caminho.write_text(mutada, encoding="utf-8")
        run = _rodar_harness(app_js=caminho)
    assert run.returncode != 0, (
        "a mutacao (sem o filtro do pedido em branco) NAO foi detectada:\n"
        + run.stdout + run.stderr
    )
    assert "NODE_BRANCOS_OK" not in run.stdout, (
        "a mutacao parou antes do caso do pedaco em branco:\n" + run.stdout + run.stderr
    )


def test_a_mutacao_com_o_corte_quebrado_no_surrogate_faz_o_contrato_falhar():
    """A MUTACAO que quebra o par de surrogates (o corte cai no meio do
    emoji) tem que fazer o teste do helper falhar."""
    js = _js()
    mutada = _copia_mutada(
        js,
        "      if (codigo >= 0xDC00 && codigo <= 0xDFFF) corte -= 1;",
        "      /* MUTADO: o par de surrogates pode ser partido */",
        nome="dividirTextoEmPedacos",
    )
    with tempfile.TemporaryDirectory() as tmp:
        caminho = Path(tmp) / "app.js"
        caminho.write_text(mutada, encoding="utf-8")
        run = _rodar_harness(app_js=caminho)
    assert run.returncode != 0, (
        "a mutacao (corte no meio do par de surrogates) NAO foi detectada:\n"
        + run.stdout + run.stderr
    )


def test_a_mutacao_com_a_ordem_da_toca_invertida_faz_o_contrato_falhar():
    """A MUTACAO que toca o ingles ANTES do texto principal tem que
    fazer o teste da ORDEM DA TOCA falhar (a ordem dos PEDIDOS nunca
    e' afirmada — e' a ordem da TOCA)."""
    js = _js()
    corpo = _corpo_de_funcao(js, "tocarTutor")
    # A mutacao: o bloco do INGLES (que hoje e' tocado DEPOIS do texto
    # principal) passa a ser tocado ANTES. O `tocarUrlAguardandoFim`
    # do ingles e' movido para antes do primeiro pedaco do principal.
    antigo = "    /* (todo 6) O PRIMEIRO pedaco do texto principal. */\n"
    assert antigo in corpo
    novo = (
        "    /* MUTADO: o ingles e' tocado ANTES do texto principal. */\n"
        "    if (alvoEn) {\n"
        "      var urlInglesMutado = await promEn;\n"
        "      if (urlInglesMutado) {\n"
        "        await tocarUrlAguardandoFim(urlInglesMutado, token, true, { emotion: emocao });\n"
        "      }\n"
        "    }\n"
        + antigo
    )
    mutada = _copia_mutada(js, antigo, novo)
    with tempfile.TemporaryDirectory() as tmp:
        caminho = Path(tmp) / "app.js"
        caminho.write_text(mutada, encoding="utf-8")
        run = _rodar_harness(app_js=caminho)
    assert run.returncode != 0, (
        "a mutacao (a ordem da TOCA invertida) NAO foi detectada:\n"
        + run.stdout + run.stderr
    )
    assert "NODE_TOCA_OK" not in run.stdout, (
        "a mutacao parou antes do teste da ordem da TOCA:\n" + run.stdout + run.stderr
    )


# ------------------------------------------------------------------
# (4) O SERVIDOR: o limite NAO mudou (TestClient)
# ------------------------------------------------------------------


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    from app import auth, db

    db.init_db()
    auth.reset_rate_limits()
    yield path


@pytest.fixture()
def cache_dir(tmp_path, monkeypatch):
    folder = tmp_path / "tts-cache"
    monkeypatch.setenv("TTS_CACHE_DIR", str(folder))
    monkeypatch.delenv("TTS_ENABLED", raising=False)
    monkeypatch.delenv("TTS_VOICE_EN", raising=False)
    monkeypatch.delenv("TTS_VOICE_PT", raising=False)
    yield folder


class _FakeEngine:
    """Um motor que REGISTRA as chamadas e escreve um wav real (o
    `synthesize_cached` exige um arquivo de audio valido). O 400 do
    texto longo tem que acontecer ANTES do motor — e' o que o teste
    afirma."""

    def __init__(self):
        self.calls = []

    def synthesize(self, text, lang, voice, out_path):
        import math
        import struct
        import wave

        self.calls.append({"text": text, "lang": lang, "voice": voice})
        rate = 24000
        frames = b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
            for i in range(rate // 10)
        )
        with wave.open(out_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(frames)


@pytest.fixture()
def fake_engine(monkeypatch):
    from app import tts

    fake = _FakeEngine()
    monkeypatch.setattr(tts, "_engine", fake)
    return fake


@pytest.fixture()
def client(db_file, cache_dir):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture()
def logged_client(client):
    resp = client.post(
        "/api/auth/register",
        json={"nome": "Ana", "email": "ana@example.com", "senha": "senha-forte-1"},
    )
    assert resp.status_code == 201, resp.text
    return client


def test_o_servidor_ainda_rejeita_1001_caracteres(logged_client, fake_engine):
    """O LIMITE DO SERVIDOR NAO MUDOU: um `POST /api/tts` com 1001
    caracteres continua respondendo 400 e NUNCA chega ao motor de
    sintese (e' o cliente que quebra o texto)."""
    resp = logged_client.post("/api/tts", json={"text": "a" * 1001, "lang": "en"})
    assert resp.status_code == 400, resp.text
    assert "1000" in resp.text, resp.text
    assert fake_engine.calls == [], (
        "o texto de 1001 caracteres nao pode chegar no motor de sintese"
    )


def test_o_servidor_aceita_1000_caracteres(logged_client, fake_engine):
    """O limite exato: 1000 caracteres PASSAM da validacao de texto (o
    cliente nunca pede mais do que isso num pedido so)."""
    resp = logged_client.post("/api/tts", json={"text": "a" * 1000, "lang": "en"})
    assert resp.status_code == 200, resp.text
    assert len(fake_engine.calls) == 1, (
        "com 1000 caracteres o motor TEM que ser chamado (o texto passou "
        "da validacao): " + repr(fake_engine.calls)
    )
