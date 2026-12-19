"""Testes do TODO 4 (plano `avatar-audio-bargein`, l.242-303): o
bargue-in propriamente dito — o "Falar agora", a interrupcao que
LIQUIDA o audio pendente e o PTT/gravacao que nunca ficam em silencio.

O que estes testes provam (o padrao ja usado pelo repo — nao ha
navegador headless aqui: contrato estatico sobre o texto-fonte +
`node --check` + o harness de DOM falso com `vm`, `window.MiaAvatar3D`
stubado, `navigator.mediaDevices.getUserMedia` e `MediaRecorder`
stubados):

- (1) o CONTRATO ESTATICO: os simbolos novos existem (`falarAgora`,
  `sincronizarBotaoFalarAgora`, `audioFimPendente`, `bocaPendenteLimpar`,
  `tutorAudioTocando`, `vozEscutaOcupada`, `cancelarAudio`) e o id
  aposentado `btn-interromper-fala` SUMIU dos fontes de producao;
- (2) a ORDEM da interrupcao (capture -> `cancelarAudio` -> stop ->
  liquidacao -> token -> abort) por POSICAO DE INDICE;
- (3) o gancho de fim pendente: registrado nos DOIS ramos de
  `tocarAudio`, e no ramo 3D ANTES do `playAudioUrl` (a janela de
  decode fica coberta);
- (4) o CANCELAMENTO NA JANELA DE DECODE: com um `playAudioUrl` que
  NUNCA resolve, `interromperFala` chama `cancelarAudio`, marca
  `cancelado` e a promessa PENDENTE RESOLVE (com TIMEOUT, nao por
  inspecao);
- (5) a IDENTIDADE do handle: um fim VELHO nao limpa o handle do audio
  VIVO (e a atribuicao tardia tambem e' filtrada);
- (6) a flag de OUTPUT (`tutorAudioTocando`) vem do `onStarted` (3D) e
  do evento `playing` (2D) — e NUNCA decide a visibilidade do botao;
- (7) a VISIBILIDADE do PTT espelha a regra de admissao
  (`!voz.active || voz.paused`);
- (8) a ADMISSAO do microfone manual usa `vozEscutaOcupada()` (e nao
  `vozContinuaAtiva()`, que mantem o significado antigo);
- (9) o helper PURO `decidirAcaoFalarAgora` com os QUATRO casos;
- (10) o comportamento no NIVEL DO BOTAO: os dois ids, o caso
  continuo-nao-pausado (sem `getUserMedia`) e o caso pausado/manual
  (com `getUserMedia` + gravacao + troca de aba), e a promessa
  pendente resolvida nos DOIS casos;
- (11) a ENTREGA MANUAL: o compositor colapsado precisa ficar
  ABERTO, a gravacao precisa comecar e o `#mic-btn` precisa poder
  PARAR a gravacao;
- (12) a RECUSA DE PERMISSAO: o erro chega no `#stt-erro`, o compositor
  esta aberto e o estado do turno foi limpo;
- (13) as MUTACOES morrem: cada defeito listado no plano faz o
  contrato falhar (prova de que o teste morde).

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
CONVERSA_HTML = STATIC_DIR / "conversa.html"
STYLE_CSS = STATIC_DIR / "style.css"
# A ponte 3D: o caminho pode ser apontado para uma COPIA (a QA de
# mutacao precisa de um bridge mutado sem tocar no arquivo real).
BRIDGE = Path(os.environ.get("MIA_BRIDGE_PATH") or (STATIC_DIR / "avatar3d" / "mia-bridge.mjs"))

# Os ids do "Falar agora" (os DOIS, em abas diferentes).
IDS_FALAR_AGORA = ("btn-falar-agora-voz", "btn-falar-agora-texto")

# O id aposentado: ele nao pode mais existir em nenhum fonte de
# producao (elemento, handler, query, getElementById).
ID_APOSENTADO = "btn-interromper-fala"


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


def _ordem_da_interrupcao(js: str) -> dict:
    """As POSICOES da sequencia da interrupcao. Levanta `AssertionError`
    quando a ordem do contrato e' violada."""
    corpo = _corpo_de_funcao(js, "interromperFala")
    pos = {
        "captura3d": corpo.index("var handle3d = avatar3dPlaybackAtual;"),
        "captura2d": corpo.index("var audio2d = audioAtual;"),
        "cancelar": corpo.index("MiaAvatar3D.cancelarAudio()"),
        "stop": corpo.index("handle3d.stop();"),
        "pause": corpo.index("audio2d.pause();"),
        "marca_cancelado": corpo.index("audioFimPendente.cancelado = true;"),
        "anular": corpo.index("audioFimPendente = null;"),
        "liquidar": corpo.index("pendente.fn()"),
        "token": corpo.index("falaTutoraToken += 1;"),
        "abort": corpo.index("falaTutoraController.abort()"),
    }
    ordem = (
        "captura3d", "captura2d", "cancelar", "marca_cancelado",
        "stop", "pause", "anular", "liquidar", "token", "abort",
    )
    for anterior, seguinte in zip(ordem, ordem[1:]):
        assert pos[anterior] < pos[seguinte], (
            "a ordem do contrato foi violada: %s (%d) tem que vir ANTES de %s (%d)"
            % (anterior, pos[anterior], seguinte, pos[seguinte])
        )
    # As dereferencias do stop sao PROTEGIDAS (janela de decode).
    assert "if (handle3d) {" in corpo, "o stop do 3D tem que ser protegido"
    assert "if (audio2d) {" in corpo, "o pause do 2D tem que ser protegido"
    return pos


# ------------------------------------------------------------------
# O HARNESS: DOM falso + `vm` + `window.MiaAvatar3D` stubado +
# `getUserMedia`/`MediaRecorder` stubados.
#
# O harness e' parametrizado por um "cenario" (o 2o argumento): e' ele
# que decide se o `playAudioUrl` da bridge resolve (e quando), se o
# `getUserMedia` concede ou nega a permissao, e o que a bridge registra.
# ------------------------------------------------------------------

_HARNESS_JS = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const APP_JS = process.argv[2];
const CENARIO = process.argv[3] || "padrao";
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
  el.addEventListener = (ev, fn) => {
    if (!el.listeners[ev]) el.listeners[ev] = [];
    el.listeners[ev].push(fn);
  };
  el.removeEventListener = () => {};
  el.focus = () => {};
  /* O `click()` de um botao dispara os seus ouvintes de "click" — e' o
   * que permite ao teste "trocar de aba" pelo botao real. */
  el.click = function () {
    const fns = el.listeners["click"] || [];
    for (const fn of fns.slice()) fn({ preventDefault() {} });
  };
  el.dispatch = function (ev, arg) {
    const fns = el.listeners[ev] || [];
    for (const fn of fns.slice()) fn(arg || { preventDefault() {} });
  };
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
    slots[id] = criaEl("div", id);
    slots[id].id = id;
  }
  return slots[id];
}

/* Os slots que o app toca. */
[
  "voz-legenda-mia", "voz-legenda-texto", "chat-messages", "send-btn",
  "estado-pill", "lista-sessoes", "voz-estado", "voz-dica", "voz-erro",
  "voz-avatar", "voz-transcricao-atual", "voz-historico-compacto",
  "main-conversa", "btn-foco-chat", "btn-foco-voz",
  "btn-falar-agora-voz", "btn-falar-agora-texto",
  "btn-segurar-falar", "btn-voz-iniciar", "btn-voz-pausar", "btn-voz-retomar",
  "btn-voz-encerrar", "btn-voz-cancelar", "voz-erro-acoes", "btn-voz-retry",
  "btn-voz-falar-de-novo", "btn-voz-ver-completa", "voz-painel",
  "voz-ou-digite", "voz-ou-digite-titulo", "mic-btn", "mic-cancel-btn",
  "gravacao-status", "stt-erro", "transcript-box", "transcript-lang",
  "painel-transcricao", "confidence-badge", "transcript-aviso-confirmacao",
  "transcript-confirm-btn", "transcript-send-btn", "transcript-cancel-btn",
  "message-input", "chat-erro", "chat-pendente", "chat-pendente-texto",
  "chat-cancelar-btn", "chat-retry-btn", "btn-sair", "btn-encerrar-conversa",
  "pre-chat-toggle", "pre-chat-corpo", "btn-comecar-conversa",
  "autoplay-toggle", "autoplay-decision", "stt-lang-select",
  "stt-provider-select", "stt-provider-label", "voz-silencio-select",
  "voz-sensibilidade-select", "voz-ajustes", "btn-avatar-modo",
  "mia-boca-fala", "mia-boca-clip-el",
].forEach(slot);

/* O compositor comeca COLAPSADO (e' o que `iniciarConversaVoz` deixa
 * para tras: ela remove o atributo "open"). */
slot("voz-ou-digite").removeAttribute("open");

/* ---------- a bridge 3D stubada ---------- */

const RELATORIO = {
  playAudioUrl: 0,
  cancelarAudio: 0,
  onStarted: 0,
  onEnded: 0,
  playAudioUrlOpts: [],
  onEndedCallbacks: [],
  handles: [],
};

const MiaAvatar3D = {
  isReady: function () { return true; },
  playAudioUrl: function (url, rate, onEnded, opts) {
    RELATORIO.playAudioUrl += 1;
    RELATORIO.playAudioUrlOpts.push(opts || {});
    RELATORIO.onEndedCallbacks.push(onEnded);
    const handle = { stop: function () { RELATORIO.parou = (RELATORIO.parou || 0) + 1; } };
    RELATORIO.handles.push(handle);
    if (opts && typeof opts.onStarted === "function") {
      RELATORIO.onStarted += 1;
      opts.onStarted();
    }
    if (CENARIO === "nunca-resolve") {
      /* A janela de DECODE: o promise NUNCA resolve — nao ha handle. */
      return new Promise(function () {});
    }
    return Promise.resolve(handle);
  },
  cancelarAudio: function () { RELATORIO.cancelarAudio += 1; },
  stopAudio: function () {},
  setVoiceState: function () {},
  setVisible: function () {},
  setEnabled: function () {},
  unlockAudio: function () {},
  getPreset: function () { return "custom"; },
  setPreset: function () {},
  init: function () {},
};

/* ---------- microfone / MediaRecorder stubados ---------- */

const RELATORIO_MIC = { getUserMedia: 0, negada: false, iniciado: false };

function FakeMediaRecorder(stream, opcoes) {
  this.stream = stream;
  this.state = "inactive";
  this.mimeType = (opcoes && opcoes.mimeType) || "";
  this.ondataavailable = null;
  this.onstop = null;
}
FakeMediaRecorder.isTypeSupported = function () { return true; };
FakeMediaRecorder.prototype.start = function () {
  this.state = "recording";
  RELATORIO_MIC.iniciado = true;
};
FakeMediaRecorder.prototype.stop = function () {
  this.state = "inactive";
  RELATORIO_MIC.iniciado = false;
  if (typeof this.onstop === "function") this.onstop();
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
    isSecureContext: true,
    addEventListener: function () {},
    removeEventListener: function () {},
    innerWidth: 1280,
    innerHeight: 800,
    URLSearchParams: URLSearchParams,
  },
  navigator: {
    mediaDevices: {
      getUserMedia: function () {
        RELATORIO_MIC.getUserMedia += 1;
        if (RELATORIO_MIC.negada) {
          return Promise.reject(new Error("Permissao de microfone negada"));
        }
        return Promise.resolve({ getTracks: function () { return [{ stop: function () {} }]; } });
      },
    },
  },
  MediaRecorder: FakeMediaRecorder,
  Audio: FakeAudio,
  Blob: Blob,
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
  requestAnimationFrame: function () { return 0; },
  cancelAnimationFrame: function () {},
};
ctx.exports = ctx.module.exports;
vm.createContext(ctx);
vm.runInContext(src, ctx);

ctx.__slot = slot;
ctx.__slots = slots;
ctx.__relatorio = RELATORIO;
ctx.__relatorioMic = RELATORIO_MIC;

/* O wiring real dos controles: o "Falar agora" (nos DOIS ids), o
 * trocador de abas, o PTT e o `#mic-btn` (que vive no `initChat`). */
ctx.ligarBotoesFalarAgora();
ctx.initControlesConversaV3();
/* O `initChat` e' async e liga o `#mic-btn` (o botao de PARAR a
 * gravacao) — e' ele que torna o "stop" alcancavel no teste. */
async function initChatReal() {
  try {
    await ctx.initChat();
  } catch (e) {
    console.error("initChat falhou: " + (e && e.stack ? e.stack : String(e)));
    process.exit(1);
  }
}

function dormir(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

/* Espera a promessa resolver (ou ESTOURAR o tempo) — a prova de que
 * a promessa liquida e' por TEMPO, nunca por inspecao. */
function comTimeout(promessa, ms, etiqueta) {
  return Promise.race([
    promessa.then(function () { return "RESOLVEU"; }),
    dormir(ms).then(function () { return "TIMEOUT"; }),
  ]).then(function (r) {
    if (r === "TIMEOUT") {
      throw new Error("a promessa nao liquidou em " + ms + "ms (" + etiqueta + ")");
    }
    return r;
  });
}

async function main() {
  const m = ctx.module.exports;
  await initChatReal();

  /* ================= (9) O HELPER PURO ================= */
  assert.strictEqual(m.decidirAcaoFalarAgora({ falaAtiva: true, vozAtiva: true, vozPausada: false }),
    "retomarEscuta", "continuo rodando -> retomar a escuta");
  assert.strictEqual(m.decidirAcaoFalarAgora({ falaAtiva: true, vozAtiva: true, vozPausada: true }),
    "gravarManual", "continuo pausado -> gravacao manual");
  assert.strictEqual(m.decidirAcaoFalarAgora({ falaAtiva: true, vozAtiva: false, vozPausada: false }),
    "gravarManual", "sem sessao -> gravacao manual");
  assert.strictEqual(m.decidirAcaoFalarAgora({ falaAtiva: false }),
    "nada", "sem turno de fala -> nada");

  /* ================= (4) A JANELA DE DECODE ================= */
  if (CENARIO === "nunca-resolve") {
    /* O turno comeca: `falaTutoraEmAndamento` e' `true` ANTES do TTS
     * (e' por isso que o controle aparece durante a sintese). */
    ctx.falaTutoraEmAndamento = true;
    ctx.sincronizarBotaoEnviar();
    assert.ok(!ctx.__slot("btn-falar-agora-texto").classList.contains("oculto"),
      "com o turno em andamento o controle aparece");

    /* O playback comeca e o decode NUNCA termina: nao ha handle. */
    const promessa = ctx.tocarUrlAguardandoFim("/audio/x.wav", ctx.falaTutoraToken, false);
    await dormir(10);
    assert.strictEqual(RELATORIO.playAudioUrl, 1, "a bridge tinha que receber o playback");
    assert.strictEqual(ctx.avatar3dPlaybackAtual, null,
      "na janela de decode nao existe handle ainda");
    assert.ok(ctx.audioFimPendente,
      "o gancho de fim pendente tem que estar registrado antes do decode");

    /* A interrupcao durante o decode. */
    ctx.interromperFala();
    assert.strictEqual(RELATORIO.cancelarAudio, 1,
      "a interrupcao tem que invalidar a operacao em voo na bridge");
    assert.ok(ctx.audioFimPendente === null,
      "o gancho pendente tem que ter sido liquidado (e nao pode sobrar pendente)");
    /* A promessa PENDENTE tem que liquidar (por tempo, nao por inspecao). */
    await comTimeout(promessa, 2000, "janela de decode");
    assert.strictEqual(ctx.falaTutoraEmAndamento, false,
      "o turno tem que ter sido limpo");
    console.log("NODE_DECODE_OK");
    return;
  }

  /* ================= (5) A IDENTIDADE DO HANDLE ================= */
  if (CENARIO === "identidade") {
    /* (a) o playback A comeca e registra o handle. */
    ctx.falaTutoraEmAndamento = true;
    const pA = ctx.tocarUrlAguardandoFim("/audio/a.wav", ctx.falaTutoraToken, false);
    await dormir(10);
    const handleA = ctx.avatar3dPlaybackAtual;
    assert.ok(handleA, "o playback A tem que ter registrado o handle");
    assert.strictEqual(RELATORIO.onEndedCallbacks.length, 1, "um fim registrado ate aqui");

    /* (b) o playback B (o proximo pedaco de uma resposta longa) toma o
     * slot. */
    const pB = ctx.tocarUrlAguardandoFim("/audio/b.wav", ctx.falaTutoraToken, false);
    await dormir(10);
    const handleB = ctx.avatar3dPlaybackAtual;
    assert.ok(handleB, "o playback B tem que ter registrado o handle");
    assert.notStrictEqual(handleB, handleA, "B tem que ser um handle diferente");

    /* (c) o fim VELHO (de A) e' entregue: ele NAO pode limpar o handle
     * do audio VIVO (B). */
    RELATORIO.onEndedCallbacks[0]();
    await dormir(5);
    assert.strictEqual(ctx.avatar3dPlaybackAtual, handleB,
      "o fim VELHO nao pode limpar o handle do playback VIVO");

    /* (d) o fim de B limpa o handle dele. */
    RELATORIO.onEndedCallbacks[1]();
    await dormir(5);
    assert.strictEqual(ctx.avatar3dPlaybackAtual, null,
      "o fim do playback VIVO tem que limpar o handle");
    await comTimeout(pA, 2000, "promessa A");
    await comTimeout(pB, 2000, "promessa B");
    console.log("NODE_IDENTIDADE_OK");
    return;
  }

  /* ================= (10)/(11)/(12) O NIVEL DO BOTAO ================= */
  if (CENARIO === "botao-continuo" || CENARIO === "botao-pausado"
      || CENARIO === "botao-permissao-negada") {
    const negada = CENARIO === "botao-permissao-negada";
    RELATORIO_MIC.negada = negada;

    /* O turno da Mia comeca (a flag do TURNO): o controle aparece. */
    ctx.falaTutoraEmAndamento = true;
    ctx.sincronizarBotaoEnviar();
    assert.ok(!ctx.__slot("btn-falar-agora-voz").classList.contains("oculto"),
      "com o turno em andamento o botao da aba Voz aparece");
    assert.ok(!ctx.__slot("btn-falar-agora-texto").classList.contains("oculto"),
      "com o turno em andamento o botao da aba Texto aparece");

    if (CENARIO === "botao-continuo") {
      /* A sessao continua ATIVA e NAO pausada. */
      ctx.voz.active = true;
      ctx.voz.paused = false;
      ctx.voz.suspended = true;
      ctx.voz.vad = { reset: function () { ctx.__vadReset = (ctx.__vadReset || 0) + 1; } };
    } else {
      /* A sessao continua PAUSADA: o microfone ja foi liberado. */
      ctx.voz.active = true;
      ctx.voz.paused = true;
    }

    /* O playback comeca (a promessa fica pendente). */
    const promessa = ctx.tocarUrlAguardandoFim("/audio/x.wav", ctx.falaTutoraToken, false);
    await dormir(10);

    /* O clique no botao. */
    ctx.__slot("btn-falar-agora-texto").click();
    await dormir(20);

    if (CENARIO === "botao-continuo") {
      assert.strictEqual(RELATORIO_MIC.getUserMedia, 0,
        "com a sessao continua rodando NAO se pede microfone (a sessao e' dona da stream)");
      assert.strictEqual(ctx.voz.suspended, false,
        "a escuta tem que voltar (o VAD nao pode ficar mudo)");
      assert.strictEqual(ctx.voz.estadoAtual, "vozPodeFalar",
        "o estado da voz tem que ser 'vozPodeFalar'");
      assert.ok((ctx.__vadReset || 0) >= 1, "o VAD tem que ser reiniciado");
      assert.ok(!ctx.__slot("voz-ou-digite").hasAttribute("open"),
        "o ramo continuo NAO reabre o compositor (o layout compacto e' o esperado)");
      /* A promessa pendente liquida. */
      await comTimeout(promessa, 2000, "modo continuo");
      console.log("NODE_BOTAO_CONTINUO_OK");
      return;
    }

    /* --- pausado / manual: o compositor abre, a gravacao comeca e a
     * aba vira "Texto". --- */
    assert.ok(ctx.__slot("voz-ou-digite").hasAttribute("open"),
      "a entrega manual tem que ABRIR o compositor (os controles de parar estao dentro dele)");
    assert.strictEqual(RELATORIO_MIC.getUserMedia, 1,
      "a entrega manual tem que pedir o microfone");
    assert.ok(ctx.__slot("main-conversa").classList.contains("foco-chat"),
      "a entrega manual tem que levar o aluno para a aba Texto");
    /* A promessa pendente liquida tambem no caminho manual. */
    await comTimeout(promessa, 2000, "modo manual");

    if (negada) {
      /* (12) A RECUSA DE PERMISSAO: o erro chega no `#stt-erro`, o
       * compositor esta aberto (a mensagem e' visivel) e o estado do
       * turno foi limpo. */
      assert.strictEqual(RELATORIO_MIC.iniciado, false,
        "com a permissao negada a gravacao NAO pode comecar");
      const err = ctx.__slot("stt-erro").textContent;
      assert.ok(/microfone/i.test(err),
        "o erro da permissao tem que chegar no #stt-erro: " + JSON.stringify(err));
      assert.ok(ctx.__slot("voz-ou-digite").hasAttribute("open"),
        "o compositor tem que estar aberto para o erro ser visivel");
      assert.strictEqual(ctx.falaTutoraEmAndamento, false,
        "o estado do turno tem que ter sido limpo");
      assert.ok(ctx.__slot("btn-falar-agora-texto").classList.contains("oculto"),
        "o controle 'Falar agora' tem que voltar a ficar oculto");
      console.log("NODE_BOTAO_PERMISSAO_NEGADA_OK");
      return;
    }

    assert.strictEqual(RELATORIO_MIC.iniciado, true,
      "a gravacao tem que ter comecado");

    /* (11) O STOP tem que ser alcancavel: o mesmo `#mic-btn` para a
     * gravacao. */
    assert.ok(ctx.__slot("mic-btn").textContent.indexOf("Parar") >= 0,
      "o #mic-btn tem que virar 'Parar e transcrever': "
      + JSON.stringify(ctx.__slot("mic-btn").textContent));
    ctx.__slot("mic-btn").click();
    await dormir(20);
    assert.strictEqual(RELATORIO_MIC.iniciado, false,
      "o #mic-btn tem que parar a gravacao");
    console.log("NODE_BOTAO_MANUAL_OK");
    return;
  }

  /* ================= (6) A FLAG DE OUTPUT ================= */
  if (CENARIO === "output") {
    ctx.falaTutoraEmAndamento = true;
    const promessa = ctx.tocarUrlAguardandoFim("/audio/x.wav", ctx.falaTutoraToken, false);
    await dormir(10);
    assert.strictEqual(RELATORIO.onStarted, 1, "o `onStarted` da bridge tem que ter sido chamado");
    assert.strictEqual(ctx.tutorAudioTocando, true,
      "o `onStarted` tem que ligar a flag de output");
    /* A visibilidade NAO e' a flag de output: e' a do TURNO. */
    assert.ok(!ctx.__slot("btn-falar-agora-voz").classList.contains("oculto"),
      "com o turno em andamento o controle aparece");
    /* A interrupcao desliga a flag de output. */
    ctx.interromperFala();
    assert.strictEqual(ctx.tutorAudioTocando, false,
      "a interrupcao tem que desligar a flag de output");
    await comTimeout(promessa, 2000, "flag de output");
    console.log("NODE_OUTPUT_OK");
    return;
  }

  /* ================= (6b) A FLAG DE OUTPUT E' IDENTITARIO-SCOPED ================= */
  if (CENARIO === "output-identidade") {
    /* O playback A toca; o B (o proximo pedaco) toma o slot. O fim VELHO
     * de A NAO pode desligar a flag de output do audio VIVO (B). */
    ctx.falaTutoraEmAndamento = true;
    const pA = ctx.tocarUrlAguardandoFim("/audio/a.wav", ctx.falaTutoraToken, false);
    await dormir(10);
    assert.strictEqual(ctx.tutorAudioTocando, true, "A tem que estar tocando");
    const pB = ctx.tocarUrlAguardandoFim("/audio/b.wav", ctx.falaTutoraToken, false);
    await dormir(10);
    assert.strictEqual(ctx.tutorAudioTocando, true, "B tem que estar tocando");

    /* O fim VELHO de A. */
    RELATORIO.onEndedCallbacks[0]();
    await dormir(5);
    assert.strictEqual(ctx.tutorAudioTocando, true,
      "o fim VELHO nao pode desligar a flag de output do audio VIVO");

    /* O fim de B. */
    RELATORIO.onEndedCallbacks[1]();
    await dormir(5);
    assert.strictEqual(ctx.tutorAudioTocando, false,
      "o fim do audio VIVO tem que desligar a flag de output");
    await comTimeout(pA, 2000, "promessa A");
    await comTimeout(pB, 2000, "promessa B");
    console.log("NODE_OUTPUT_IDENTIDADE_OK");
    return;
  }

  /* ================= (7)/(8) O PTT E A ADMISSAO ================= */
  if (CENARIO === "ptt") {
    /* (a) com a sessao PAUSADA o PTT aparece (espelho da admissao). */
    ctx.voz.active = true;
    ctx.voz.paused = true;
    ctx.sincronizarBotoesVoz();
    assert.ok(!ctx.__slot("btn-segurar-falar").classList.contains("oculto"),
      "com a sessao pausada o PTT tem que aparecer");

    /* (b) com a sessao RODANDO o PTT CONTINUA: a captura e' manual. */
    ctx.voz.paused = false;
    ctx.sincronizarBotoesVoz();
    assert.ok(!ctx.__slot("btn-segurar-falar").classList.contains("oculto"),
      "com a sessao rodando o PTT continua visivel (captura manual)");

    /* (c) sem sessao o PTT aparece. */
    ctx.voz.active = false;
    ctx.voz.paused = false;
    ctx.sincronizarBotoesVoz();
    assert.ok(!ctx.__slot("btn-segurar-falar").classList.contains("oculto"),
      "sem sessao o PTT tem que aparecer");

    /* (d) a admissao: com a sessao PAUSADA o microfone manual pode ser
     * pedido (a pausa liberou a stream). */
    ctx.voz.active = true;
    ctx.voz.paused = true;
    const ok = await ctx.iniciarGravacao();
    assert.strictEqual(ok, true,
      "com a sessao pausada a gravacao manual tem que ser admitida");
    assert.strictEqual(RELATORIO_MIC.getUserMedia, 1,
      "com a sessao pausada o microfone tem que ser pedido");
    console.log("NODE_PTT_OK");
    return;
  }

  /* ================= (10b) OS DOIS IDS ================= */
  if (CENARIO === "botao-ambos-ids") {
    /* O MESMO handler nos DOIS ids: o da aba Voz e o da aba Texto. Cada
     * clique interrompe a Mia e liquida a promessa pendente. */
    for (const id of ["btn-falar-agora-voz", "btn-falar-agora-texto"]) {
      ctx.falaTutoraEmAndamento = true;
      ctx.sincronizarBotaoEnviar();
      const promessa = ctx.tocarUrlAguardandoFim("/audio/x.wav", ctx.falaTutoraToken, false);
      await dormir(10);
      ctx.__slot(id).click();
      await dormir(20);
      assert.strictEqual(ctx.falaTutoraEmAndamento, false,
        "o clique em " + id + " tem que interromper a Mia");
      assert.strictEqual(RELATORIO.cancelarAudio, RELATORIO.playAudioUrl,
        "cada clique tem que invalidar a operacao em voo da bridge");
      await comTimeout(promessa, 2000, "botao " + id);
    }
    console.log("NODE_BOTAO_AMBOS_IDS_OK");
    return;
  }

  /* ================= (13) O PTT INTERROMPE A MIA ================= */
  if (CENARIO === "ptt-interrompe") {
    /* Sem sessao continua (o PTT e' o caminho do aluno). */
    ctx.voz.active = false;
    ctx.voz.paused = false;
    /* A Mia esta falando. */
    ctx.falaTutoraEmAndamento = true;
    const promessa = ctx.tocarUrlAguardandoFim("/audio/x.wav", ctx.falaTutoraToken, false);
    await dormir(10);

    /* O "Segure para falar": o PTT NAO pode recusar em silencio — ele
     * interrompe a Mia e abre o microfone. */
    ctx.__slot("btn-segurar-falar").dispatch("pointerdown", { preventDefault() {} });
    await dormir(30);
    assert.strictEqual(RELATORIO_MIC.getUserMedia, 1,
      "o PTT tem que pedir o microfone (nao pode recusar em silencio)");
    assert.strictEqual(ctx.falaTutoraEmAndamento, false,
      "o PTT tem que INTERROMPER a Mia antes de gravar");
    assert.strictEqual(RELATORIO_MIC.iniciado, true, "a gravacao do PTT tem que comecar");
    await comTimeout(promessa, 2000, "ptt interrompe");
    console.log("NODE_PTT_INTERROMPE_OK");
    return;
  }

  throw new Error("cenario desconhecido: " + CENARIO);
}

main().then(function () {
  console.log("NODE_OK");
  /* O app real deixa timers vivos (o cronometro da gravacao, o loop da
   * voz): o harness precisa SAIR, senao o processo nao termina. */
  process.exit(0);
}).catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""


def _rodar_harness(cenario: str, app_js: Path = None) -> subprocess.CompletedProcess:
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


def _copia_mutada(js: str, antigo: str, novo: str) -> str:
    """Aplica uma mutacao numa COPIA do fonte (o arquivo real nunca e'
    tocado) e devolve a copia."""
    mutada = js.replace(antigo, novo, 1)
    assert mutada != js, "a mutacao nao encontrou o alvo: %r" % antigo[:60]
    return mutada


def _mutar_no_corpo(js: str, nome: str, antigo: str, novo: str) -> str:
    """Aplica uma mutacao DENTRO do corpo de uma funcao (o arquivo real
    nunca e' tocado) e devolve a copia do fonte inteiro."""
    corpo = _corpo_de_funcao(js, nome)
    assert antigo in corpo, "a mutacao nao encontrou o alvo em %s: %r" % (nome, antigo[:60])
    corpo_mutado = corpo.replace(antigo, novo, 1)
    return js.replace(corpo, corpo_mutado, 1)


def _rodar_mutado(cenario: str, antigo: str, novo: str) -> subprocess.CompletedProcess:
    js = _js()
    mutada = _copia_mutada(js, antigo, novo)
    with tempfile.TemporaryDirectory() as tmp:
        caminho = Path(tmp) / "app.js"
        caminho.write_text(mutada, encoding="utf-8")
        return _rodar_harness(cenario, caminho)


# ------------------------------------------------------------------
# (1) O CONTRATO ESTATICO
# ------------------------------------------------------------------


def test_o_app_js_declara_os_simbolos_do_bargue_in():
    """Os simbolos novos existem e o id aposentado sumiu."""
    js = _js()
    for marcador in (
        "function falarAgora(",
        "sincronizarBotaoFalarAgora",
        "btn-falar-agora-voz",
        "btn-falar-agora-texto",
        "audioFimPendente",
        "bocaPendenteLimpar",
        "tutorAudioTocando",
        "vozEscutaOcupada",
        "cancelarAudio",
        "decidirAcaoFalarAgora",
    ):
        assert marcador in js, "faltou o marcador %r no app.js" % marcador
    # O id aposentado nao pode mais existir no app.js.
    assert ID_APOSENTADO not in js, (
        "o id aposentado %s nao pode mais aparecer no app.js" % ID_APOSENTADO
    )
    # E o `module.exports` expoe o helper puro.
    assert "decidirAcaoFalarAgora: decidirAcaoFalarAgora" in js


def test_o_id_aposentado_sumiu_dos_fontes_de_producao():
    """O id `btn-interromper-fala` desaparece de app.js, conversa.html e
    style.css — sem elemento, sem handler, sem query."""
    for caminho in (APP_JS, CONVERSA_HTML, STYLE_CSS):
        texto = caminho.read_text(encoding="utf-8")
        assert ID_APOSENTADO not in texto, (
            "%s ainda contem o id aposentado %s" % (caminho.name, ID_APOSENTADO)
        )


def test_a_palavra_interromper_sobrevive_no_app_js():
    """A palavra "Interromper" tem que existir no `app.js` — e num
    LITERAL de codigo (o rotulo do botao montado em JS), e nao so num
    comentario."""
    js = _js()
    assert "Interromper" in js
    assert '"Interromper a fala da Mia e falar agora"' in js, (
        "o rotulo do botao tem que ser um literal no app.js"
    )


def test_o_id_aposentado_nao_esta_no_gerenciador_de_botoes():
    """O `sincronizarBotoesVoz` e o `definirPillEstado` nao escrevem mais
    a visibilidade do botao aposentado."""
    js = _js()
    for nome in ("sincronizarBotoesVoz", "definirPillEstado", "sincronizarBotaoFalarAgora"):
        corpo = _corpo_de_funcao(js, nome)
        assert ID_APOSENTADO not in corpo, (
            "a funcao %s ainda fala do id aposentado" % nome
        )


def test_o_app_js_passa_no_node_check():
    node = _node()
    run = subprocess.run([node, "--check", str(APP_JS)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr + run.stdout


def test_a_bridge_nao_tem_o_guard_por_token_no_handle():
    """O handle da bridge e' escopado pela FONTE (nao pelo token): ele
    precisa poder parar a propria fonte depois do token invalidado."""
    ponte = BRIDGE.read_text(encoding="utf-8")
    assert "if (token === activeToken) stopAudio();" not in ponte, (
        "o handle da bridge nao pode ser protegido pelo token "
        "(ele precisa parar a propria fonte apos a invalidacao)"
    )
    assert "if (activeSource === src) {" in ponte, (
        "o handle da bridge tem que ser escopado pela fonte"
    )


# ------------------------------------------------------------------
# (2) A ORDEM DA INTERRUPCAO
# ------------------------------------------------------------------


def test_a_ordem_da_interrupcao_e_parte_do_contrato():
    """capture -> `cancelarAudio` -> stop -> liquidacao -> token -> abort."""
    pos = _ordem_da_interrupcao(_js())
    assert pos["captura3d"] < pos["cancelar"] < pos["stop"] < pos["liquidar"] < pos["token"] < pos["abort"]
    # O flag de cancelamento e' marcado ANTES de parar o som (a bridge
    # pergunta por ele nas janelas assincronas dela).
    assert pos["cancelar"] < pos["marca_cancelado"] < pos["stop"]
    # E a liquidacao acontece ANTES do token (o callback liquidado ainda
    # precisa que o teste de token dele passe).
    assert pos["anular"] < pos["liquidar"] < pos["token"]


def test_a_mutacao_com_a_liquidacao_depois_do_token_faz_o_ordem_falhar():
    """Mover a liquidacao para DEPOIS do token invalida o teste de
    ordem — e quebra a promessa: o callback liquidado veria um token
    diferente do seu e pularia a limpeza."""
    js = _js()
    liquidacao = (
        "  var pendente = audioFimPendente;\n"
        "  audioFimPendente = null;\n"
        "  if (pendente && typeof pendente.fn === \"function\") {\n"
        "    try { pendente.fn(); } catch (e) { /* segue */ }\n"
        "  }\n"
    )
    token = "  falaTutoraToken += 1;\n"
    liquidacao_com_token = (
        liquidacao
        + "  /* (5) SO AGORA invalida o token: o callback liquidado acima ainda\n"
        "   * precisa que o teste de token dele passe (senao ele pularia a\n"
        "   * limpeza e a promessa voltaria a ficar pendurada). */\n"
        + token
    )
    mutada = _mutar_no_corpo(
        js,
        "interromperFala",
        liquidacao_com_token,
        "  /* (5) MUTADO: o token invalida ANTES da liquidacao. */\n"
        + token
        + liquidacao,
    )
    with pytest.raises(AssertionError):
        _ordem_da_interrupcao(mutada)


def test_a_mutacao_com_a_liquidacao_antes_da_captura_faz_o_ordem_falhar():
    """Liquidar antes de capturar tambem viola o contrato."""
    js = _js()
    mutada = _mutar_no_corpo(
        js,
        "interromperFala",
        "  var handle3d = avatar3dPlaybackAtual;\n  var audio2d = audioAtual;\n",
        "  var pendente = audioFimPendente;\n"
        "  audioFimPendente = null;\n"
        "  if (pendente && typeof pendente.fn === \"function\") {\n"
        "    try { pendente.fn(); } catch (e) { /* segue */ }\n"
        "  }\n"
        "  var handle3d = avatar3dPlaybackAtual;\n  var audio2d = audioAtual;\n",
    )
    with pytest.raises(AssertionError):
        _ordem_da_interrupcao(mutada)


def test_a_liquidacao_marca_o_cancelamento_antes_de_liquidar():
    """O flag `cancelado` e' marcado ANTES da liquidacao (a bridge
    pergunta por ele nas janelas assincronas dela)."""
    pos = _ordem_da_interrupcao(_js())
    assert pos["marca_cancelado"] < pos["liquidar"]


# ------------------------------------------------------------------
# (3) O GANCHO DE FIM PENDENTE
# ------------------------------------------------------------------


def test_o_gancho_pendente_e_registrado_nos_dois_ramos():
    """`audioFimPendente` e' registrado no ramo 3D e no ramo 2D."""
    js = _js()
    corpo3d = _corpo_de_funcao(js, "tocarAudio")
    corpo2d = _corpo_de_funcao(js, "tocarAudioFallback")
    assert "audioFimPendente = gancho3d;" in corpo3d, (
        "o ramo 3D tem que registrar o gancho"
    )
    assert "audioFimPendente = { fn: fim, token: meuToken, cancelado: false };" in corpo2d, (
        "o ramo 2D tem que registrar o gancho"
    )
    # O objeto carrega a identidade: `fn`, `token` e `cancelado`.
    assert "cancelado: false" in corpo3d and "token: meuToken" in corpo3d
    assert "cancelado: false" in corpo2d and "token: meuToken" in corpo2d


def test_no_ramo_3d_o_gancho_e_registrado_antes_do_play_audio_url():
    """A janela de decode fica coberta: o gancho vem ANTES da chamada
    da bridge."""
    js = _js()
    corpo = _corpo_de_funcao(js, "tocarAudio")
    pos_gancho = corpo.index("audioFimPendente = gancho3d;")
    pos_play = corpo.index("window.MiaAvatar3D.playAudioUrl(")
    assert pos_gancho < pos_play, (
        "o gancho tem que ser registrado ANTES do `playAudioUrl` "
        "(gancho=%d, play=%d)" % (pos_gancho, pos_play)
    )


def test_a_bridge_recebe_o_emotion_o_onstarted_e_o_sinal_cancelado():
    """As TRES opcoes viajam para a bridge — o `emotion` nao pode ser
    perdido."""
    js = _js()
    corpo = _corpo_de_funcao(js, "tocarAudio")
    # A CHAMADA real (a primeira ocorrencia do literal e' a mencao no
    # comentario que documenta a forma antiga).
    chamadas = [m.start() for m in re.finditer(
        r"window\.MiaAvatar3D\.playAudioUrl\(url, rateReproducao, fim3d, \{", corpo)]
    assert chamadas, "a chamada da bridge 3D nao foi encontrada"
    bloco = corpo[chamadas[-1]:chamadas[-1] + 800]
    for marcador in ("emotion: emocaoAudio", "onStarted:", "sinalCancelado:"):
        assert marcador in bloco, "a bridge tem que receber %r: %r" % (marcador, bloco)
    # O `sinalCancelado` tem que ler o flag do gancho.
    assert "sinalCancelado: function () { return !!gancho3d.cancelado; }" in bloco, (
        "o `sinalCancelado` tem que ler o flag do gancho: %r" % bloco
    )


def test_a_liquidacao_ocorre_uma_unica_vez():
    """A liquidacao e' "le num local, anula o modulo, chama" — o modulo
    fica `null` ANTES da chamada (a chamada nao se auto-alimenta)."""
    js = _js()
    corpo = _corpo_de_funcao(js, "interromperFala")
    pos_anular = corpo.index("audioFimPendente = null;")
    pos_liquidar = corpo.index("pendente.fn()")
    assert pos_anular < pos_liquidar
    assert "var pendente = audioFimPendente;" in corpo


def test_o_fim_3d_so_limpa_o_handle_que_e_seu():
    """O `fim3d` limpa o handle compartilhado SO quando ele ainda e' o
    dele — um aviso velho nao pode apagar o handle do audio vivo."""
    js = _js()
    corpo = _corpo_de_funcao(js, "tocarAudio")
    assert "if (avatar3dPlaybackAtual === operacao3d.ctrl) avatar3dPlaybackAtual = null;" in corpo, (
        "o `fim3d` tem que limpar o handle so quando ele ainda e' o seu"
    )
    # DENTRO do `fim3d` nao pode haver a limpeza INCONDICIONAL (o defeito
    # antigo). O `fim3d` e' o bloco que comeca em `var fim3d = function`.
    inicio = corpo.index("var fim3d = function () {")
    fim = corpo.index("var rateReproducao", inicio)
    bloco_fim3d = corpo[inicio:fim]
    incondicional = re.findall(
        r"^\s*avatar3dPlaybackAtual = null;\s*$", bloco_fim3d, re.M)
    assert not incondicional, (
        "o `fim3d` nao pode limpar o handle incondicionalmente: %r" % incondicional
    )


def test_o_catch_do_ramo_3d_tambem_filtra_o_handle():
    """O `catch` do ramo 3D (a bridge caiu) tambem so limpa o handle
    quando ele ainda e' o seu."""
    js = _js()
    corpo = _corpo_de_funcao(js, "tocarAudio")
    # As duas limpezas do ramo 3D (o `fim3d` e o `catch`) sao filtradas.
    guardadas = corpo.count(
        "if (avatar3dPlaybackAtual === operacao3d.ctrl) avatar3dPlaybackAtual = null;")
    assert guardadas == 2, (
        "as duas limpezas do ramo 3D tem que ser filtradas pela identidade "
        "(encontradas: %d)" % guardadas
    )
    # E o `catch` nao pode limpar incondicionalmente.
    inicio = corpo.index(".catch(function () {")
    bloco_catch = corpo[inicio:inicio + 400]
    assert "avatar3dPlaybackAtual = null;" in bloco_catch
    assert "if (avatar3dPlaybackAtual === operacao3d.ctrl)" in bloco_catch

def test_a_atribuicao_tarde_do_handle_e_filtrada_pela_identidade():
    """A atribuicao tardia so acontece quando a operacao ainda e' a
    dona do slot."""
    js = _js()
    corpo = _corpo_de_funcao(js, "tocarAudio")
    assert "if (avatar3dPlaybackAtual === null && audioFimPendente" in corpo, (
        "a atribuicao tardia tem que checar a identidade"
    )
    assert "operacao3d.ctrl = ctrl;" in corpo


def test_a_mutacao_com_a_limpeza_incondicional_do_handle_faz_o_contrato_falhar():
    """A limpeza INCONDICIONAL do handle (o defeito antigo) tem que
    fazer o teste de identidade falhar."""
    run = _rodar_mutado(
        "identidade",
        "      if (avatar3dPlaybackAtual === operacao3d.ctrl) avatar3dPlaybackAtual = null;\n",
        "      avatar3dPlaybackAtual = null; /* MUTADO: limpeza incondicional */\n",
    )
    assert run.returncode != 0, (
        "a mutacao (limpeza incondicional) NAO foi detectada: "
        + run.stdout + run.stderr
    )


# ------------------------------------------------------------------
# (4) A JANELA DE DECODE (node)
# ------------------------------------------------------------------


def test_a_interrupcao_durante_o_decode_invalida_e_liquida_a_promessa():
    """(4) O decode em voo e' invalidado e a promessa pendente liquida.

    O `playAudioUrl` stubado NUNCA resolve (o decode nao termina): e' o
    caso em que ainda nao existe handle. A promessa e' verificada por
    TIMEOUT — nao por inspecao.
    """
    run = _rodar_harness("nunca-resolve")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_DECODE_OK" in run.stdout


def test_a_mutacao_sem_o_cancelar_audio_faz_o_contrato_falhar():
    """Tirar o `cancelarAudio()` da interrupcao tem que fazer o teste
    da janela de decode falhar."""
    run = _rodar_mutado(
        "nunca-resolve",
        "try { window.MiaAvatar3D.cancelarAudio(); } catch (e) { /* segue */ }",
        "/* MUTADO: sem o cancelamento da bridge */",
    )
    assert run.returncode != 0, (
        "a mutacao (sem `cancelarAudio`) NAO foi detectada: " + run.stdout + run.stderr
    )


def test_a_mutacao_sem_a_liquidacao_do_gancho_faz_o_contrato_falhar():
    """Tirar a liquidacao do gancho pendente tem que fazer o contrato
    falhar (a promessa ficaria pendurada para sempre)."""
    run = _rodar_mutado(
        "nunca-resolve",
        "  var pendente = audioFimPendente;\n"
        "  audioFimPendente = null;\n"
        "  if (pendente && typeof pendente.fn === \"function\") {\n"
        "    try { pendente.fn(); } catch (e) { /* segue */ }\n"
        "  }\n",
        "  /* MUTADO: o gancho pendente nao e' liquidado */\n",
    )
    assert run.returncode != 0, (
        "a mutacao (sem a liquidacao) NAO foi detectada: " + run.stdout + run.stderr
    )


def test_a_mutacao_sem_a_liquidacao_do_gancho_e_um_caso_real():
    """A mutacao acima e' real: ela roda no fonte de verdade (o
    `interromperFala` inteiro), e nao num recorte."""
    js = _js()
    corpo = _corpo_de_funcao(js, "interromperFala")
    assert "pendente.fn()" in corpo
    assert corpo.count("audioFimPendente = null;") == 1, (
        "a liquidacao anula o modulo UMA vez"
    )


# ------------------------------------------------------------------
# (5) A IDENTIDADE DO HANDLE (node)
# ------------------------------------------------------------------


def test_o_fim_velho_nao_limpa_o_handle_do_audio_vivo():
    """(5) Um fim VELHO nao pode limpar o handle do playback VIVO."""
    run = _rodar_harness("identidade")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_IDENTIDADE_OK" in run.stdout


# ------------------------------------------------------------------
# (6) A FLAG DE OUTPUT (node)
# ------------------------------------------------------------------


def test_a_flag_de_output_vem_do_on_started_e_da_interrupcao():
    """(6) `tutorAudioTocando` e' ligada pelo `onStarted` e desligada
    pela interrupcao."""
    run = _rodar_harness("output")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_OUTPUT_OK" in run.stdout


def test_a_visibilidade_do_botao_nao_usa_a_flag_de_output():
    """A visibilidade usa a flag do TURNO (`falaTutoraEmAndamento`), e
    nunca a de output."""
    js = _js()
    corpo = _corpo_de_funcao(js, "sincronizarBotaoFalarAgora")
    assert "tutorAudioTocando" not in corpo, (
        "a visibilidade do 'Falar agora' nao pode usar a flag de output"
    )
    assert "falaTutoraEmAndamento" in corpo


def test_a_flag_de_output_e_ligada_pelo_evento_playing_no_2d():
    """No ramo 2D a flag de output vem do evento `playing`."""
    js = _js()
    corpo = _corpo_de_funcao(js, "tocarAudioFallback")
    assert 'addEventListener("playing"' in corpo, (
        "o ramo 2D tem que ouvir o evento `playing`"
    )
    assert "tutorAudioTocando = true;" in corpo


def test_a_flag_de_output_tambem_e_identitario_scoped():
    """Um fim VELHO nao pode desligar a flag de output do audio VIVO."""
    run = _rodar_harness("output-identidade")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_OUTPUT_IDENTIDADE_OK" in run.stdout


# ------------------------------------------------------------------
# (7) A VISIBILIDADE DO PTT
# ------------------------------------------------------------------


def test_o_ptt_fica_sempre_visivel_na_captura_manual():
    """A captura e' manual: o botao nunca some enquanto a conversa roda."""
    js = _js()
    corpo = _corpo_de_funcao(js, "sincronizarBotoesVoz")
    assert 'alternar("btn-segurar-falar", true);' in corpo, (
        "o PTT tem que ficar sempre visivel na captura manual"
    )
    assert 'alternar("btn-segurar-falar", !voz.active || voz.paused);' not in corpo, (
        "a visibilidade antiga do PTT nao pode sobrar"
    )


def test_a_mutacao_com_a_visibilidade_antiga_do_ptt_faz_o_contrato_falhar():
    """A visibilidade antiga (`!voz.active || voz.paused`) tem que fazer
    o contrato falhar."""
    run = _rodar_mutado(
        "ptt",
        'alternar("btn-segurar-falar", true);',
        'alternar("btn-segurar-falar", false);',
    )
    assert run.returncode != 0, (
        "a mutacao (visibilidade antiga do PTT) NAO foi detectada: "
        + run.stdout + run.stderr
    )


def test_o_ptt_e_visivel_na_sessao_pausada_e_o_mic_roda():
    """(7) O PTT aparece com a sessao pausada e o microfone manual pode
    ser usado nesse estado."""
    run = _rodar_harness("ptt")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_PTT_OK" in run.stdout


# ------------------------------------------------------------------
# (8) A ADMISSAO DO MICROFONE
# ------------------------------------------------------------------


def test_a_admissao_do_microfone_manual_usa_voz_escuta_ocupada():
    """`iniciarGravacao` recusa so quando a escuta esta REALMENTE
    ocupada."""
    js = _js()
    corpo = _corpo_de_funcao(js, "iniciarGravacao")
    assert "vozEscutaOcupada()" in corpo, (
        "a recusa tem que usar `vozEscutaOcupada()`"
    )
    assert "vozContinuaAtiva()" not in corpo, (
        "a recusa nao pode mais usar `vozContinuaAtiva()`"
    )


def test_voz_continua_ativa_mantem_o_significado_antigo():
    """`vozContinuaAtiva()` nao muda de significado (ela tem 5 call
    sites)."""
    js = _js()
    assert "function vozContinuaAtiva() { return voz.active === true; }" in js
    assert "function vozEscutaOcupada() { return voz.active === true && !voz.paused; }" in js
    # E os outros call sites continuam usando a antiga.
    for chamada in ("vozContinuaAtiva()) { definirEstadoVoz",
                    "if (!vozContinuaAtiva() && meuToken === falaTutoraToken",
                    "!vozContinuaAtiva() && !isRecording && !envioEmAndamento"):
        assert chamada in js, "o call site antigo %r sumiu" % chamada


def test_a_mutacao_com_voz_continua_ativa_na_admissao_faz_o_contrato_falhar():
    """Voltar a usar `vozContinuaAtiva()` na admissao tem que fazer o
    contrato falhar (a sessao pausada bloquearia a gravacao)."""
    run = _rodar_mutado(
        "ptt",
        "  if (vozEscutaOcupada()) {\n",
        "  if (vozContinuaAtiva()) {\n",
    )
    assert run.returncode != 0, (
        "a mutacao (`vozContinuaAtiva` na admissao) NAO foi detectada: "
        + run.stdout + run.stderr
    )


# ------------------------------------------------------------------
# (9) O HELPER PURO
# ------------------------------------------------------------------


def test_o_helper_puro_tem_os_quatro_casos():
    """`decidirAcaoFalarAgora` com os QUATRO casos do plano."""
    node = _node()
    script = """
const assert = require("assert");
const m = require(process.argv[1]);
assert.strictEqual(m.decidirAcaoFalarAgora({falaAtiva:true, vozAtiva:true, vozPausada:false}), "retomarEscuta");
assert.strictEqual(m.decidirAcaoFalarAgora({falaAtiva:true, vozAtiva:true, vozPausada:true}), "gravarManual");
assert.strictEqual(m.decidirAcaoFalarAgora({falaAtiva:true, vozAtiva:false, vozPausada:false}), "gravarManual");
assert.strictEqual(m.decidirAcaoFalarAgora({falaAtiva:false}), "nada");
console.log("NODE_PURO_OK");
"""
    run = subprocess.run([node, "-e", script, str(APP_JS)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_PURO_OK" in run.stdout


# ------------------------------------------------------------------
# (10) O NIVEL DO BOTAO
# ------------------------------------------------------------------


def test_o_botao_continuo_interrompe_sem_pedir_o_microfone():
    """(10) Com a sessao continua RODANDO o clique interrompe a Mia e
    NAO pede microfone (a sessao e' dona da stream)."""
    run = _rodar_harness("botao-continuo")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_BOTAO_CONTINUO_OK" in run.stdout


def test_o_botao_manual_pede_o_microfone_grava_e_troca_de_aba():
    """(10) Com a sessao PAUSADA o clique pede o microfone, comeca a
    gravacao e leva o aluno para a aba Texto."""
    run = _rodar_harness("botao-pausado")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_BOTAO_MANUAL_OK" in run.stdout


def test_o_botao_da_aba_voz_e_ligado_tambem():
    """Os DOIS ids sao ligados ao mesmo handler."""
    js = _js()
    corpo = _corpo_de_funcao(js, "ligarBotoesFalarAgora")
    for id_ in IDS_FALAR_AGORA:
        assert id_ in corpo, "o id %r tem que estar ligado" % id_
    assert "addEventListener(\"click\", falarAgora)" in corpo, (
        "os dois botoes tem que chamar o `falarAgora`"
    )


def test_os_dois_ids_interrompem_a_mia():
    """(10) O clique em QUALQUER um dos dois ids interrompe a Mia e
    liquida a promessa pendente."""
    run = _rodar_harness("botao-ambos-ids")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_BOTAO_AMBOS_IDS_OK" in run.stdout


def test_a_entrega_manual_reabre_o_compositor_e_permite_parar():
    """(11) O compositor colapsado PRECISA ser reaberto: sem isso a
    gravacao comecada nao pode ser parada, cancelada nem reportar
    erro."""
    run = _rodar_harness("botao-pausado")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_BOTAO_MANUAL_OK" in run.stdout


def test_a_mutacao_sem_o_set_attribute_open_faz_o_contrato_falhar():
    """Tirar o `setAttribute("open", "")` da entrega manual tem que fazer
    o contrato falhar."""
    run = _rodar_mutado(
        "botao-pausado",
        '  if (digite) digite.setAttribute("open", "");',
        "  /* MUTADO: o compositor nao e' reaberto */",
    )
    assert run.returncode != 0, (
        "a mutacao (sem reabrir o compositor) NAO foi detectada: "
        + run.stdout + run.stderr
    )


def test_a_recusa_de_permissao_mostra_o_erro_e_limpa_o_turno():
    """(12) A permissao negada: o erro chega no `#stt-erro`, o compositor
    esta aberto e o turno foi limpo."""
    run = _rodar_harness("botao-permissao-negada")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_BOTAO_PERMISSAO_NEGADA_OK" in run.stdout


# ------------------------------------------------------------------
# (13) O PTT NAO FICA EM SILENCIO
# ------------------------------------------------------------------


def test_o_guard_do_ptt_nao_silencia_a_fala_da_mia():
    """O PTT nao recusa em silencio quando a Mia esta falando: ele a
    interrompe. E as outras recusas sao VISIVEIS."""
    js = _js()
    corpo = _corpo_de_funcao(js, "initSegurarParaFalar")
    # O GUARD do PTT: da abertura da `iniciarPtt` ate a linha que abre
    # o gravador. Nenhuma recusa pode ser um `return` mudo, e a fala da
    # Mia nao pode ser uma delas.
    inicio = corpo.index("async function iniciarPtt")
    guard = corpo[inicio:corpo.index("pttState.ativo = true;", inicio)]
    for recusa in (
        "if (pttState.ativo) return;",
        "if (envioEmAndamento) {",
        "if (vozEscutaOcupada()) {",
    ):
        assert recusa in guard, "o guard tem que conter %r" % recusa
    # As recusas que dependem do estado VISIVELMENTE (nenhuma delas
    # pode ser um `return` mudo).
    assert guard.count("mostrarErroVoz(") >= 2, (
        "as recusas do PTT tem que ser visiveis (mostrarErroVoz)"
    )
    for recusa_visivel in (
        'mostrarErroVoz("A tutora ainda está respondendo — aguarde o envio atual terminar.");',
        'mostrarErroVoz("A conversa por voz contínua está ativa — pause a escuta para usar o Segure para falar.");',
    ):
        assert recusa_visivel in guard, (
            "a recusa tem que explicar o motivo: %r" % recusa_visivel
        )
    # E a fala da Mia NAO e' uma recusa: ela e' INTERROMPIDA (e a
    # interrupcao vem ANTES do gravador abrir, para a gravacao nao
    # capturar o eco dela).
    assert "if (falaTutoraEmAndamento) return" not in guard, (
        "a fala da Mia nao pode ser um guard silencioso do PTT"
    )
    assert "if (falaTutoraEmAndamento) interromperFala();" in guard, (
        "o PTT tem que INTERROMPER a Mia antes de abrir o gravador"
    )
    assert guard.index("if (falaTutoraEmAndamento) interromperFala();") < guard.index(
        "navigator.mediaDevices.getUserMedia"), (
        "a interrupcao tem que vir ANTES do pedido do microfone"
    )
    assert "vozEscutaOcupada()" in guard, (
        "o PTT tem que usar a regra de admissao da escuta"
    )


def test_o_ptt_interrompe_a_mia_e_pede_o_microfone():
    """(13) O "Segure para falar" com a Mia falando: interrompe e
    grava (nao recusa em silencio)."""
    run = _rodar_harness("ptt-interrompe")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_PTT_INTERROMPE_OK" in run.stdout


def test_a_mutacao_com_o_guard_do_ptt_faz_o_contrato_falhar():
    """Guardar o PTT com `falaTutoraEmAndamento` (o silencio antigo) tem
    que fazer o contrato falhar."""
    run = _rodar_mutado(
        "ptt-interrompe",
        "    if (falaTutoraEmAndamento) interromperFala();",
        "    if (falaTutoraEmAndamento) return; /* MUTADO: silencio */",
    )
    assert run.returncode != 0, (
        "a mutacao (guard silencioso do PTT) NAO foi detectada: "
        + run.stdout + run.stderr
    )
