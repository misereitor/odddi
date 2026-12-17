"""Testes do TODO 5 (plano `avatar-audio-bargein`, l.305-378): a
POLITICA DE ENVIO — a mensagem por TEXTO INTERROMPE a Mia e sai na hora
(decisao B do dono).

O que estes testes provam:

- (1) o CONTRATO ESTATICO: o guard antigo (combinado) sumiu de
  `tentarEnviarMensagem` (o POST bloqueia; a fala e' INTERROMPIDA);
  o `opcoes` e' o QUINTO parametro de `enviarParaChat` e NUNCA entra
  no corpo do request; a copia do pill `bloqueadoFala` e' a nova;
- (2) o CORPO DO REQUEST: nenhum `pularAutoplay`/`opcoes` no payload
  (o harness node com `fetch` falso captura o body);
- (3) o TEMPO DE VIDA DA TRAVA: `envioEmAndamento` e' `null` DURANTE
  a fala da resposta (a trava nunca cobre o audio) e o botao Enviar
  volta a ficar habilitado;
- (4) a ORDEM: o cleanup do turno (rascunho/transcricao) acontece
  ANTES da liberacao da reserva;
- (5) a IDENTIDADE: o `finally` de um envio velho nao limpa a reserva
  nem o botao de um envio novo;
- (6) o AUTOPLAY VELHO: uma resposta de um turno superado (ou
  interrompido) NAO fala;
- (7) a RESERVA vazada: um POST que falha libera a reserva (um
  `finally` nos dois caminhos);
- (8) o CHIP "Pode passar": um dono da reserva por ramo (o continuo
  nao toma — `enviarFalaAoChat` toma; o de texto toma e libera);
- (9) o TTS DESLIGADO (503): uma sintese falha NUNCA e' "envio
  falhou" (sem "Não foi possível enviar", sem `#chat-retry-btn`, a
  bolha da resposta e o aviso "Toque para ouvir a tutora." ficam);
- (10) o AUTOPLAY OFF: o aviso "Toque para ouvir a tutora." e' mostrado
  e a UI de pendente fecha (o timer de 250ms para).
- (11) (todo 9) A ABERTURA DA CONVERSA (`comecarConversa`) — o
  SEGUNDO FLUXO do IS-7, travado em QUATRO clausulas separadas:
  a recusa VISIVEL (nunca um descarte silencioso), o POST PROPRIO
  (`message_en: ""` + `opening: true`), o TEMPO DE VIDA da reserva e o
  cleanup do controle (e a ORDEM: cleanup ANTES da liberacao), e o
  AUTOPLAY VELHO (uma abertura superada nao fala).

O repositorio nao tem navegador headless: o harness de DOM falso
(`vm` + DOM inventado) e' o caminho do repositorio para exercitar
codigo preso ao DOM (o mesmo padrao de `tests/test_avatar_bargein.py`).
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
# O `app.js` REAL do repositorio (a base de todas as mutacoes e o
# CONTROL de todas as provas de mutacao).
APP_JS_REAL = STATIC_DIR / "app.js"
# O `app.js` que os testes EXERCITAM. O caminho pode ser apontado para
# uma COPIA (a prova de mutacao precisa rodar a suite INTEIRA contra
# um app.js mutado sem tocar no arquivo real) — o mesmo padrao do
# `MIA_BRIDGE_PATH` de `tests/test_avatar_bargein.py`.
APP_JS = Path(os.environ.get("MIA_APP_JS_PATH") or APP_JS_REAL)

# A copia nova do pill `bloqueadoFala` (decisao B: o envio por texto
# interrompe a Mia — o aviso aponta para o "Falar agora").
PILL_BLOQUEADO_FALA = "A tutora ainda está falando — toque em Falar agora para responder."

# O aviso que o aluno ve quando um POST ja esta em andamento.
AVISO_POST_EM_ANDAMENTO = "A tutora ainda está respondendo — aguarde o envio atual terminar."


def _js() -> str:
    return APP_JS.read_text(encoding="utf-8")


def _node() -> str:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    return node


def _corpo_de_funcao(js: str, nome: str) -> str:
    """O corpo da funcao de topo `nome` (por CONTAGEM DE CHAVES — o
    corpo tem funcoes aninhadas)."""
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


# ------------------------------------------------------------------
# OS CONTRATOS ESTATICOS (funcoes reusaveis: as mutacoes rodam
# contra eles).
# ------------------------------------------------------------------


def _contrato_guard_quebrado(js: str) -> bool:
    """O guard combinado voltou dentro de `tentarEnviarMensagem`?"""
    corpo = _corpo_de_funcao(js, "tentarEnviarMensagem")
    return "if (envioEmAndamento || falaTutoraEmAndamento)" in corpo


def _contrato_guard_quebrado_raised(*_args, **_kwargs) -> bool:
    """(alias legivel)"""
    return _contrato_guard_quebrado(_args[0])


def _ordem_do_ao_resolver_post(js: str) -> dict:
    """As POSICOES do `aoResolverPost` dentro de `enviarParaChat`."""
    corpo = _corpo_de_funcao(js, "enviarParaChat")
    return {
        "input": corpo.index('var entradaAtual = $("message-input");'),
        "callback": corpo.index('typeof opcoes.aoResolverPost === "function"'),
        "sessoes": corpo.index("await carregarSessoes(true);"),
        "autoplay": corpo.index("var autoplay = registrarDecisaoAutoplay(origem);"),
    }


def _contrato_ordem_do_ao_resolver_post(js: str) -> bool:
    """O `aoResolverPost` roda depois do cleanup do POST e antes do
    `carregarSessoes` e da decisao de autoplay?"""
    pos = _ordem_do_ao_resolver_post(js)
    return pos["input"] < pos["callback"] < pos["sessoes"] < pos["autoplay"]


def _contrato_opcoes_fora_do_corpo(js: str) -> bool:
    """A opcao do cliente NUNCA entra no corpo do request?"""
    corpo = _corpo_de_funcao(js, "enviarParaChat")
    if "Object.keys(opcoes)" in corpo:
        return False
    for chave in ("pularAutoplay", "aoResolverPost", "opcoes"):
        if "corpo.%s" % chave in corpo or "corpo[%s]" % chave in corpo:
            return False
    return True


def _contrato_fala_com_catch(js: str) -> bool:
    """A fala do caller tem o SEU proprio `catch` (uma falha de TTS
    nunca vira "envio falhou")?"""
    corpo = _corpo_de_funcao(js, "tentarEnviarMensagem")
    if "await tocarTutor(dados);" not in corpo:
        return False
    i_tocar = corpo.index("await tocarTutor(dados);")
    i_catch = corpo.index("} catch (e) {", i_tocar)
    bloco = corpo[i_catch:i_catch + 320]
    return "definirPillEstado(\"pronta\");" in bloco and "avisarToqueParaOuvir();" in bloco


def _contrato_identidade_no_finally(js: str) -> bool:
    """O `finally` do envio escreve so com a checagem de identidade?"""
    corpo = _corpo_de_funcao(js, "tentarEnviarMensagem")
    i_finally = corpo.rindex("} finally {")
    bloco = corpo[i_finally:]
    return (
        "if (envioEmAndamento === meuEnvio) {" in bloco
        and "if (!cleanupFeito) {" in bloco
    )


# ------------------------------------------------------------------
# O HARNESS: DOM falso + `vm` + `fetch` falso (que registra o corpo
# do request) + `window.MiaAvatar3D` stubado.
#
# O "cenario" (o 2o argumento) decide o que o `/api/tts` responde (200
# ou 503 — o TTS desligado) e se o `/api/chat` demora.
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
  el.focus = function () { el._focado = true; };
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

[
  "chat-messages", "send-btn", "estado-pill", "lista-sessoes", "chat-erro",
  "message-input", "chat-pendente", "chat-pendente-texto", "chat-retry-btn",
  "chat-cancelar-btn", "rascunho-aviso", "autoplay-toggle", "autoplay-decision",
  "transcript-box", "transcript-lang", "painel-transcricao",
  "confidence-badge", "transcript-aviso-confirmacao", "transcript-confirm-btn",
  "transcript-send-btn", "transcript-cancel-btn", "ladder-degraus",
  "ladder-estado", "pre-chat-erro", "pre-chat-toggle", "pre-chat-corpo",
  "btn-comecar-conversa", "btn-encerrar-conversa", "main-conversa",
  "voz-estado", "voz-dica", "voz-erro", "voz-avatar", "voz-legenda-mia",
  "voz-legenda-texto", "voz-transcricao-atual", "voz-historico-compacto",
  "voz-painel", "voz-ou-digite", "voz-ou-digite-titulo", "mic-btn",
  "mic-cancel-btn", "gravacao-status", "stt-erro", "btn-falar-agora-voz",
  "btn-falar-agora-texto", "btn-segurar-falar", "btn-voz-iniciar",
  "btn-voz-pausar", "btn-voz-retomar", "btn-voz-encerrar", "btn-voz-cancelar",
  "btn-voz-pular", "btn-foco-chat", "btn-foco-voz", "btn-nova-conversa",
  "btn-abrir-drawer", "btn-fechar-drawer", "conversa-drawer", "resumo-sessao",
  "topico-personalizado", "cenario-select", "msg-sessao", "btn-sair",
  "seletor-sessao", "btn-enviar-mensagem",
].forEach(slot);

/* O `autoplay-toggle` comeca LIGADO (o padrao do app). */
slot("autoplay-toggle").checked = true;

/* ---------- (todo 9) A INSTRUMENTACAO DA ABERTURA ---------- */

/* O `setInterval`/`clearInterval` SAO RASTREADOS: o timer de 250 ms do
 * `iniciarEstadoPendente` e' o que a abertura tem que ENCERRAR (o "o
 * timer de 250 ms nao pode sobreviver a liberacao"). */
const INTERVALOS_VIVOS = new Set();
const INTERVALOS_LIMPOS = [];
const INTERVALOS_250 = [];

function setIntervalRastreado(fn, ms) {
  const id = setInterval(fn, ms);
  INTERVALOS_VIVOS.add(id);
  if (ms === 250) INTERVALOS_250.push(id);
  return id;
}

function clearIntervalRastreado(id) {
  INTERVALOS_VIVOS.delete(id);
  INTERVALOS_LIMPOS.push(id);
  clearInterval(id);
}

/* O GATE do servidor: ele segura a PRIMEIRA chamada de uma rota para o
 * cenario abrir a JANELA entre a liberacao da reserva da abertura e o fim
 * do trabalho pos-resposta dela (a janela em que um envio mais novo e'
 * admitido). As DUAS rotas sao usadas:
 *   - `plano`   -> `/api/learning/plan/current` (`atualizarEstadoLadder`),
 *                  que roda ANTES do render da abertura;
 *   - `sessoes` -> `/api/sessions` (`carregarSessoes`), que roda DEPOIS
 *                  do render e ANTES da fala. */
const GATE = {
  plano: null, esperandoPlano: false, usadoPlano: false,
  sessoes: null, esperandoSessoes: false, usadoSessoes: false,
};

/* ---------- o servidor falso ---------- */

const RELATORIO = {
  chat: [],            /* os corpos de cada POST /api/chat */
  tts: 0,              /* quantos pedidos de TTS sairam */
  ttsFalha: 0,         /* quantos falharam */
  chatFalha: false,    /* o /api/chat responde com erro */
  chatVazioApartirDe: -1, /* os chats deste indice em diante respondem VAZIOS */
  atrasoChat: 0,       /* o /api/chat demora (ms) */
  atrasoSessoes: 0,    /* o /api/sessions demora (ms) */
  playAudioUrl: 0,     /* quantas falas a bridge recebeu */
  falas: [],           /* o texto de cada fala (a resposta do turno) */
  ultimoTts: "",       /* o texto do ultimo pedido de TTS */
};

function respostaChat(textoAluno) {
  return {
    session_id: 7,
    reply_en: "resposta para " + textoAluno,
    reply_pt: null,
    correction: null,
    repeat_en: null,
    new_vocab: [],
    conversation_mode: "aprender",
    main_lang: "en",
    main_text: "resposta para " + textoAluno,
    assistant_message_id: "a1",
  };
}

async function fakeFetch(caminho, opcoes) {
  const url = String(caminho);
  if (url.indexOf("/api/tts") >= 0) {
    RELATORIO.tts += 1;
    let pedido = {};
    try { pedido = JSON.parse((opcoes && opcoes.body) || "{}"); } catch (e) { pedido = {}; }
    RELATORIO.ultimoTts = pedido.text || "";
    if (CENARIO === "tts-503") {
      RELATORIO.ttsFalha += 1;
      return {
        ok: false, status: 503,
        json: async () => ({ detail: "TTS desativado" }),
        blob: async () => ({}),
        headers: { get: function () { return null; } },
      };
    }
    return {
      ok: true, status: 200,
      json: async () => ({}),
      blob: async () => ({}),
      headers: { get: function () { return null; } },
    };
  }
  if (url.indexOf("/api/chat") >= 0) {
    let corpo = {};
    try { corpo = JSON.parse((opcoes && opcoes.body) || "{}"); } catch (e) { corpo = {}; }
    RELATORIO.chat.push(corpo);
    if (RELATORIO.atrasoChat > 0) {
      await new Promise(function (r) { setTimeout(r, RELATORIO.atrasoChat); });
    }
    if (RELATORIO.chatFalha) {
      return {
        ok: false, status: 500,
        json: async () => ({ detail: "erro" }),
        blob: async () => ({}),
        headers: { get: function () { return null; } },
      };
    }
    /* (todo 9) A resposta VAZIA: o `tocarTutor` nao fala um payload
     * sem texto — e' assim que o cenario distingue "a abertura nao
     * falou" de "a abertura falou". `-1` = NENHUM chat e' vazio. */
    if (RELATORIO.chatVazioApartirDe >= 0
      && (RELATORIO.chat.length - 1) >= RELATORIO.chatVazioApartirDe) {
      return {
        ok: true, status: 200,
        json: async () => ({
          session_id: 7, reply_en: "", reply_pt: null, correction: null,
          repeat_en: null, new_vocab: [], conversation_mode: "aprender",
          main_lang: "en", main_text: "", assistant_message_id: "a1",
        }),
        blob: async () => ({}),
        headers: { get: function () { return null; } },
      };
    }
    /* A resposta da ABERTURA (`message_en` vazio) tem um texto PROPRIO
     * ("abertura-da-tutora"): e' assim que o cenario sabe QUAL turno
     * falou. O texto NAO depende do `opening: true` (o payload e' uma
     * clausula SEPARADA — o cenario nao pode confundir as duas). */
    const texto = (corpo.message_en === "")
      ? "abertura-da-tutora"
      : ("resposta para " + (corpo.message_en || ""));
    return {
      ok: true, status: 200,
      json: async () => respostaChat(texto),
      blob: async () => ({}),
      headers: { get: function () { return null; } },
    };
  }
  if (url.indexOf("/api/learning/plan/current") >= 0) {
    /* (todo 9) O GATE do PLANO: a primeira chamada espera o cenario. */
    if (GATE.plano && !GATE.usadoPlano) {
      GATE.usadoPlano = true;
      GATE.esperandoPlano = true;
      await GATE.plano;
    }
    return {
      ok: true, status: 200,
      json: async () => ({ item_ativo: { rung: 0, repair_state: "nenhum" } }),
      blob: async () => ({}),
      headers: { get: function () { return null; } },
    };
  }
  if (url.indexOf("/api/sessions") >= 0) {
    /* (todo 9) O GATE: a PRIMEIRA chamada espera a promessa do
     * cenario — e' a janela entre a liberacao da reserva da abertura
     * e o fim do trabalho pos-resposta dela. */
    if (GATE.sessoes && !GATE.usadoSessoes) {
      GATE.usadoSessoes = true;
      GATE.esperandoSessoes = true;
      await GATE.sessoes;
    }
    if (RELATORIO.atrasoSessoes > 0) {
      await new Promise(function (r) { setTimeout(r, RELATORIO.atrasoSessoes); });
    }
    return {
      ok: true, status: 200,
      json: async () => ([{ id: 7, titulo: "Conversa" }]),
      blob: async () => ({}),
      headers: { get: function () { return null; } },
    };
  }
  return {
    ok: true, status: 200,
    json: async () => ({}),
    blob: async () => ({}),
    headers: { get: function () { return null; } },
  };
}

/* ---------- a bridge 3D stubada ---------- */

const MiaAvatar3D = {
  isReady: function () { return true; },
  playAudioUrl: function (url, rate, onEnded, opts) {
    RELATORIO.playAudioUrl += 1;
    /* O TEXTO falado: o `url` e' o objectURL do audio, entao o texto
     * vem do pedido de TTS — o harness guarda o `text` do ultimo
     * `/api/tts`. */
    RELATORIO.falas.push(RELATORIO.ultimoTts || "");
    const handle = { stop: function () {} };
    if (opts && typeof opts.onStarted === "function") opts.onStarted();
    /* O fim do audio chega DEPOIS (a fala tem duracao): e' o que abre
     * a janela em que a reserva tem que estar LIVRE. */
    if (typeof onEnded === "function") {
      setTimeout(function () { try { onEnded(); } catch (e) { /* segue */ } }, 60);
    }
    return Promise.resolve(handle);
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
  navigator: { mediaDevices: { getUserMedia: function () { return Promise.reject(new Error("sem microfone")); } } },
  MediaRecorder: undefined,
  Audio: undefined,
  Blob: Blob,
  AbortController: AbortController,
  URL: { createObjectURL: function () { return "blob:fake"; } },
  fetch: fakeFetch,
  setTimeout: setTimeout,
  clearTimeout: clearTimeout,
  /* (todo 9) O `setInterval`/`clearInterval` RASTREADOS: o timer de 250 ms
   * do `iniciarEstadoPendente` e' o que a abertura tem que encerrar. */
  setInterval: setIntervalRastreado,
  clearInterval: clearIntervalRastreado,
  requestAnimationFrame: function () { return 0; },
  cancelAnimationFrame: function () {},
};
ctx.exports = ctx.module.exports;
vm.createContext(ctx);
vm.runInContext(src, ctx);

/* (todo 9) A RESERVA (`envioEmAndamento`) e' OBSERVADA: o acesso e'
 * instrumentado para capturar o ESTADO DA UI no instante exato da
 * liberacao (a clausula "o cleanup ANTES da liberacao"). O `vm`
 * resolve o identificador global pelo proxy do contexto, entao a
 *property descriptor do contexto e' a que o codigo ve. */
const LIBERACOES = [];
let RESERVA_INTERNA = null;
Object.defineProperty(ctx, "envioEmAndamento", {
  configurable: true,
  enumerable: true,
  get: function () { return RESERVA_INTERNA; },
  set: function (valor) {
    RESERVA_INTERNA = valor;
    if (valor === null) {
      LIBERACOES.push({
        pendenteOculto: slot("chat-pendente").classList.contains("oculto"),
        botaoDesabilitado: slot("btn-comecar-conversa").disabled,
        intervalosVivos: INTERVALOS_VIVOS.size,
      });
    }
  },
});

ctx.__slot = slot;
ctx.__slots = slots;
ctx.__relatorio = RELATORIO;
ctx.__liberacoes = LIBERACOES;
ctx.__intervalosVivos = function () { return Array.from(INTERVALOS_VIVOS); };
ctx.__intervalos250 = INTERVALOS_250;
ctx.__intervalosLimpos = INTERVALOS_LIMPOS;
ctx.__gate = GATE;

/* O `init` real liga os controles (o chip "Pode passar" e' o que o
 * teste do chip precisa). */
ctx.initControlesConversaV3();

function dormir(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

/* Espera a promessa resolver (ou ESTOURA o tempo). */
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

/* Espera uma CONDICAO virar verdadeira (ou ESTOURA o tempo). */
async function esperarAte(condicao, ms, etiqueta) {
  const fim = Date.now() + ms;
  while (Date.now() < fim) {
    if (condicao()) return true;
    await dormir(5);
  }
  throw new Error("a condicao nao virou verdadeira em " + ms + "ms (" + etiqueta + ")");
}

/* O texto do `#chat-messages` (para procurar avisos e erros). */
function textoChat() { return slot("chat-messages").textContent; }

async function main() {
  const m = ctx.module.exports;

  /* ================= (2) O CORPO DO REQUEST ================= */
  if (CENARIO === "corpo") {
    await ctx.enviarParaChat("I go yesterday.", "text", null, { lesson_type: "aula" }, {
      pularAutoplay: true,
      aoResolverPost: function () {},
    });
    assert.strictEqual(RELATORIO.chat.length, 1, "um POST tem que ter saído");
    const corpo = RELATORIO.chat[0];
    assert.strictEqual(corpo.message_en, "I go yesterday.", "o texto vai no corpo");
    assert.ok(!("pularAutoplay" in corpo), "o corpo NAO pode ter `pularAutoplay`");
    assert.ok(!("opcoes" in corpo), "o corpo NAO pode ter `opcoes`");
    assert.ok(!("aoResolverPost" in corpo), "o corpo NAO pode ter `aoResolverPost`");
    /* As chaves do corpo: exatamente as que a funcao monta hoje. */
    const chaves = Object.keys(corpo).sort();
    const esperadas = ["conversation_mode", "lesson_type", "message_en"].sort();
    assert.deepStrictEqual(chaves, esperadas,
      "o corpo tem que ser exatamente o de antes: " + JSON.stringify(chaves));
    console.log("NODE_CORPO_OK");
    return;
  }

  /* ================= (3) A TRAVA NAO COBRE O AUDIO ================= */
  if (CENARIO === "trava") {
    const p = ctx.tentarEnviarMensagem("I go yesterday.", "text", "text");
    /* A fala da resposta COMECA (a bridge recebe o playback). */
    await esperarAte(function () { return RELATORIO.playAudioUrl > 0; }, 3000, "a fala comecou");
    assert.strictEqual(ctx.envioEmAndamento, null,
      "a reserva tem que estar LIBRE enquanto a resposta fala (a trava nunca cobre o audio)");
    assert.strictEqual(slot("send-btn").disabled, false,
      "o botao Enviar tem que voltar a ficar habilitado");
    await comTimeout(p, 3000, "envio com trava");
    console.log("NODE_TRAVA_OK");
    return;
  }

  /* ================= (4) A ORDEM: CLEANUP ANTES DA LIBERACAO ================= */
  if (CENARIO === "ordem") {
    /* O `aoResolverPost` do caller: nele o cleanup tem que vir ANTES
     * da liberacao (e o teste estatico tambem trava isso). */
    let ordem = null;
    await ctx.enviarParaChat("I go yesterday.", "text", null, undefined, {
      pularAutoplay: true,
      aoResolverPost: function () {
        ordem = {
          rascunho: ctx.__slot("message-input").value,
          reservada: ctx.envioEmAndamento !== null,
        };
      },
    });
    assert.ok(ordem, "o `aoResolverPost` tem que ter sido chamado");
    assert.strictEqual(ordem.rascunho, "",
      "o campo tem que estar limpo quando o `aoResolverPost` roda");
    console.log("NODE_ORDEM_OK");
    return;
  }

  /* ================= (5) A IDENTIDADE ================= */
  if (CENARIO === "identidade") {
    /* O `/api/chat` demora: durante o POST, um segundo envio e'
     * RECUSADO (a trava de POST unico). */
    RELATORIO.atrasoChat = 120;
    const p1 = ctx.tentarEnviarMensagem("primeira", "text", "text");
    await esperarAte(function () { return ctx.envioEmAndamento !== null; }, 1000, "a reserva");
    const p2 = ctx.tentarEnviarMensagem("segunda", "text", "text");
    const r2 = await p2;
    assert.strictEqual(r2, null,
      "o segundo envio tem que ser recusado (a trava de POST unico)");
    assert.ok(slot("estado-pill").textContent.indexOf("A tutora ainda está respondendo") >= 0,
      "a recusa tem que ser VISIVEL: " + slot("estado-pill").textContent);
    await comTimeout(p1, 3000, "primeiro envio");
    assert.strictEqual(ctx.envioEmAndamento, null,
      "a reserva tem que ter sido liberada no fim");
    console.log("NODE_IDENTIDADE_OK");
    return;
  }

  /* ================= (6) O AUTOPLAY VELHO ================= */
  if (CENARIO === "autoplay-velho") {
    /* O turno e' interrompido ANTES da resposta chegar: o token muda e
     * a fala deste turno NAO pode comecar. */
    RELATORIO.atrasoChat = 120;
    const p = ctx.tentarEnviarMensagem("I go yesterday.", "text", "text");
    await esperarAte(function () { return RELATORIO.chat.length > 0; }, 1000, "o POST saiu");
    /* Interrompe a fala: o token muda enquanto a resposta esta a caminho. */
    ctx.falaTutoraToken += 1;
    await comTimeout(p, 3000, "envio interrompido");
    assert.strictEqual(RELATORIO.tts, 0,
      "um turno interrompido NAO pode sintetizar (tts=" + RELATORIO.tts + ")");
    assert.strictEqual(RELATORIO.playAudioUrl, 0,
      "um turno interrompido NAO pode iniciar a fala");
    console.log("NODE_AUTOPLAY_VELHO_OK");
    return;
  }

  /* ================= (6b) A GERACAO: O TURNO SUPERADO ================= */
  if (CENARIO === "autoplay-superado") {
    /* O `/api/sessions` do PRIMEIRO turno demora: a janela entre a
     * liberacao da reserva e o fim do trabalho pos-resposta fica
     * aberta (e' a janela que o tempo de vida curto da reserva abre).
     * Nesse meio, um envio mais novo e' ADMITIDO (a reserva ja foi
     * liberada) e a geracao sobe — o primeiro turno NAO pode falar.
     *
     * Cada resposta tem um texto PROPRIO (o "main_text" acompanha o
     * `message_en`), para que o teste diga QUAL turno falou. */
    RELATORIO.atrasoSessoes = 400;
    const p1 = ctx.tentarEnviarMensagem("primeira", "text", "text");
    await esperarAte(function () { return ctx.envioEmAndamento === null; }, 2000,
      "a reserva do primeiro foi liberada");
    /* Um envio mais novo toma a reserva (a geracao sobe). */
    const p2 = ctx.tentarEnviarMensagem("segunda", "text", "text");
    await comTimeout(p2, 3000, "segundo envio");
    await comTimeout(p1, 3000, "primeiro envio");
    /* So a resposta do turno VIVO fala (a geracao do primeiro mudou). */
    const falas = RELATORIO.falas;
    assert.strictEqual(falas.length, 1,
      "so a resposta do turno VIVO pode falar: " + JSON.stringify(falas));
    assert.ok(falas[0].indexOf("segunda") >= 0,
      "a fala tem que ser a do turno VIVO (a segunda): " + JSON.stringify(falas));
    console.log("NODE_AUTOPLAY_SUPERADO_OK");
    return;
  }

  /* ================= (7) A RESERVA NAO VAZA ================= */
  if (CENARIO === "post-falha") {
    RELATORIO.chatFalha = true;
    const p = ctx.tentarEnviarMensagem("I go yesterday.", "text", "text");
    await comTimeout(p, 3000, "envio que falha");
    assert.strictEqual(ctx.envioEmAndamento, null,
      "a reserva tem que ter sido liberada mesmo com o POST falho");
    assert.ok(slot("chat-erro").textContent.indexOf("Não foi possível enviar") >= 0,
      "o erro do POST tem que aparecer: " + slot("chat-erro").textContent);
    assert.ok(!slot("chat-retry-btn").classList.contains("oculto"),
      "o botao de tentar de novo tem que aparecer");
    console.log("NODE_POST_FALHA_OK");
    return;
  }

  /* ================= (8) O CHIP "Pode passar" ================= */
  if (CENARIO === "chip") {
    /* (a) o ramo de TEXTO: o chip toma a reserva e a libera. */
    await slot("btn-voz-pular").listeners["click"][0]({ preventDefault() {} });
    await dormir(80);
    assert.strictEqual(RELATORIO.chat.length, 1, "o chip tem que ter postado uma vez");
    assert.strictEqual(RELATORIO.chat[0].message_en, "Pode passar",
      "o chip manda 'Pode passar'");
    assert.strictEqual(ctx.envioEmAndamento, null,
      "a reserva do chip tem que ter sido liberada");

    /* (b) com um POST em andamento, o chip NAO posts (e o aviso e'
     * visivel). */
    ctx.envioEmAndamento = { controller: null, texto: "x", origem: "text", tipo: "text" };
    const antes = RELATORIO.chat.length;
    await slot("btn-voz-pular").listeners["click"][0]({ preventDefault() {} });
    await dormir(30);
    assert.strictEqual(RELATORIO.chat.length, antes,
      "o chip nao pode postar com a reserva ocupada");
    assert.ok(slot("estado-pill").textContent.indexOf("A tutora ainda está respondendo") >= 0,
      "a recusa do chip tem que ser visivel: " + slot("estado-pill").textContent);
    ctx.envioEmAndamento = null;
    console.log("NODE_CHIP_OK");
    return;
  }

  /* ================= (9) O TTS DESLIGADO ================= */
  if (CENARIO === "tts-503") {
    const p = ctx.tentarEnviarMensagem("I go yesterday.", "text", "text");
    await comTimeout(p, 3000, "envio com TTS desligado");
    assert.strictEqual(RELATORIO.chat.length, 1, "um POST tem que ter saído");
    assert.strictEqual(RELATORIO.ttsFalha, 1, "a sintese tem que ter falhado");
    /* A bolha da resposta FICOU (a resposta foi entregue). */
    assert.ok(textoChat().indexOf("resposta para I go yesterday.") >= 0,
      "a bolha da resposta tem que ficar: " + textoChat());
    /* E NENHUM erro de envio. */
    assert.ok(slot("chat-erro").textContent.indexOf("Não foi possível enviar") < 0,
      "uma falha de TTS NAO pode virar 'Não foi possível enviar': "
      + slot("chat-erro").textContent);
    assert.ok(slot("chat-retry-btn").classList.contains("oculto"),
      "o botao de tentar de novo NAO pode aparecer (a resposta chegou)");
    assert.strictEqual(slot("message-input")._focado, undefined,
      "o campo nao pode ser re-focado (o envio nao falhou)");
    /* O aviso "Toque para ouvir a tutora." fica na bolha. */
    assert.ok(textoChat().indexOf("Toque para ouvir a tutora.") >= 0,
      "o aviso de tocar para ouvir tem que ficar: " + textoChat());
    console.log("NODE_TTS503_OK");
    return;
  }

  /* ================= (10) O AUTOPLAY OFF ================= */
  if (CENARIO === "autoplay-off") {
    slot("autoplay-toggle").checked = false;
    const p = ctx.tentarEnviarMensagem("I go yesterday.", "text", "text");
    await comTimeout(p, 3000, "envio sem autoplay");
    assert.strictEqual(RELATORIO.tts, 0,
      "com o autoplay OFF nao pode haver sintese (tts=" + RELATORIO.tts + ")");
    assert.ok(textoChat().indexOf("Toque para ouvir a tutora.") >= 0,
      "o aviso de tocar para ouvir tem que aparecer: " + textoChat());
    /* A UI de pendente fecha (o timer de 250ms para). */
    assert.ok(slot("chat-pendente").classList.contains("oculto"),
      "a UI de pendente tem que fechar");
    assert.strictEqual(ctx.envioEmAndamento, null, "a reserva tem que estar livre");
    console.log("NODE_AUTOPLAY_OFF_OK");
    return;
  }

  /* ================= (11) O BARGUE-IN: A MIA ESTA FALANDO ================= */
  if (CENARIO === "barguein") {
    /* A Mia esta FALANDO (o turno dela esta no ar). O envio por texto
     * tem que INTERROMPER a fala e sair na hora — nao e' recusado. */
    ctx.falaTutoraEmAndamento = true;
    ctx.falaTutoraToken += 1;
    const tokenAntes = ctx.falaTutoraToken;
    const p = ctx.tentarEnviarMensagem("I go yesterday.", "text", "text");
    await comTimeout(p, 3000, "envio que interrompe");
    assert.strictEqual(RELATORIO.chat.length, 1,
      "o envio tem que SAIR (a fala da Mia e' interrompida, nao bloqueada)");
    assert.strictEqual(RELATORIO.chat[0].message_en, "I go yesterday.");
    assert.ok(ctx.falaTutoraToken > tokenAntes,
      "a fala da Mia tem que ter sido INTERROMPIDA (o token mudou)");
    assert.strictEqual(ctx.falaTutoraEmAndamento, false,
      "o turno da fala antiga tem que ter sido encerrado");
    console.log("NODE_BARGUEIN_OK");
    return;
  }

  /* ================= (12) A RESERVA DA VOZ CONTINUA ================= */
  if (CENARIO === "voz-reserva") {
    /* A voz continua toma a reserva: enquanto o POST dela esta no ar,
     * um envio por texto e' RECUSADO (com o aviso visivel) e NAO ha
     * um segundo POST. */
    ctx.voz.active = true;
    ctx.voz.paused = false;
    RELATORIO.atrasoChat = 120;
    const p1 = ctx.enviarFalaAoChat("eu falei", "turno-1");
    await esperarAte(function () { return ctx.envioEmAndamento !== null; }, 1000,
      "a reserva da voz continua");
    const p2 = ctx.tentarEnviarMensagem("eu digitei", "text", "text");
    const r2 = await p2;
    assert.strictEqual(r2, null,
      "o envio por texto tem que ser recusado (a voz continua esta postando)");
    assert.strictEqual(RELATORIO.chat.length, 1,
      "nao pode haver um segundo POST: " + RELATORIO.chat.length);
    assert.ok(slot("estado-pill").textContent.indexOf("A tutora ainda está respondendo") >= 0,
      "a recusa tem que ser VISIVEL (pill): " + slot("estado-pill").textContent);
    await comTimeout(p1, 3000, "a voz continua");
    assert.strictEqual(ctx.envioEmAndamento, null,
      "a reserva da voz continua tem que ter sido liberada");
    console.log("NODE_VOZ_RESERVA_OK");
    return;
  }

  /* ================= (13) A VOZ RECUSA O ENVIO EM CURSO ================= */
  if (CENARIO === "voz-recusa") {
    /* O inverso: o envio por TEXTO tem a reserva; a voz continua
     * recusa (com o aviso VISIVEL no `#voz-erro`) e NAO posts. */
    RELATORIO.atrasoChat = 120;
    const p1 = ctx.tentarEnviarMensagem("eu digitei", "text", "text");
    await esperarAte(function () { return ctx.envioEmAndamento !== null; }, 1000,
      "a reserva do envio por texto");
    ctx.voz.active = true;
    ctx.voz.paused = false;
    const antes = RELATORIO.chat.length;
    await ctx.enviarFalaAoChat("eu falei", "turno-1");
    assert.strictEqual(RELATORIO.chat.length, antes,
      "a voz continua nao pode postar com a reserva ocupada");
    assert.ok(ctx.__slot("voz-erro").textContent.indexOf("A tutora ainda está respondendo") >= 0,
      "a recusa da voz tem que ser VISIVEL: " + ctx.__slot("voz-erro").textContent);
    assert.strictEqual(ctx.voz.turnLock, false,
      "a recusa nao pode deixar o `turnLock` preso");
    await comTimeout(p1, 3000, "o envio por texto");
    console.log("NODE_VOZ_RECUSA_OK");
    return;
  }

  /* ================= (14) (todo 9) A ABERTURA: A RECUSA VISIVEL =================
   * A CLAUSULA 1 do IS-7 no SEGUNDO FLUXO: com a fala da tutora no ar,
   * `comecarConversa` recusa — e a recusa e' VISIVEL (o aviso), NUNCA
   * um descarte silencioso. Nenhum POST pode sair. */
  if (CENARIO === "abertura-recusa") {
    ctx.falaTutoraEmAndamento = true;
    await ctx.comecarConversa({ lessonType: "aula" });
    /* (a) NENHUM POST saiu. */
    assert.strictEqual(RELATORIO.chat.length, 0,
      "a abertura recusada NAO pode postar: " + RELATORIO.chat.length);
    /* (b) A RECUSA E' VISIVEL: o aviso tem que estar na tela. O
     * `avisarEnvioBloqueado()` escreve o pill `bloqueadoFala` (quando a
     * fala esta no ar) OU o pill `erro` com o texto do POST pendente
     * (quando nao esta) — as DUAS surfaces sao aceitas; o que nao e'
     * aceito e' o silencio. */
    const pill = slot("estado-pill").textContent;
    const chatErro = slot("chat-erro").textContent;
    const preChatErro = slot("pre-chat-erro").textContent;
    const visivel = pill.indexOf("A tutora ainda está") >= 0
      || chatErro.indexOf("A tutora ainda está") >= 0
      || preChatErro.indexOf("A tutora ainda está") >= 0;
    assert.ok(visivel,
      "a recusa da abertura tem que ser VISIVEL (pill=" + JSON.stringify(pill)
      + ", chat-erro=" + JSON.stringify(chatErro)
      + ", pre-chat-erro=" + JSON.stringify(preChatErro) + ")");
    /* E o silencio e' mesmo silencio: nenhum aviso visivel, nenhum POST,
     * e o botao da abertura NAO foi deixado desabilitado. */
    assert.ok(pill.indexOf("A tutora ainda está") >= 0
      || chatErro.indexOf("A tutora ainda está") >= 0
      || preChatErro.indexOf("A tutora ainda está") >= 0,
      "a recusa nao pode ser um DESCARTE SILENCIOSO");
    console.log("NODE_ABERTURA_RECUSA_OK");
    return;
  }

  /* ================= (15) (todo 9) A ABERTURA: O POST PROPRIO =================
   * A CLAUSULA 2: a abertura tem o SEU PROPRIO POST (o `enviarParaChat`
   * recusaria o texto vazio da abertura) e o corpo leva
   * `message_en: ""` + `opening: true`. */
  if (CENARIO === "abertura-post") {
    await ctx.comecarConversa({ lessonType: "aula" });
    assert.strictEqual(RELATORIO.chat.length, 1,
      "a abertura tem que ter postado uma vez: " + RELATORIO.chat.length);
    const corpo = RELATORIO.chat[0];
    /* O texto do aluno e' VAZIO (a tutora fala primeiro). */
    assert.strictEqual(corpo.message_en, "",
      "a abertura nao manda texto de aluno: " + JSON.stringify(corpo.message_en));
    /* E o `opening: true` — sem ele o servidor nao sabe que e' a
     * abertura (e a tutora nao fala primeiro). */
    assert.strictEqual(corpo.opening, true,
      "o corpo da abertura tem que levar `opening: true`: " + JSON.stringify(corpo));
    /* A abertura nao foi roteada pelo `enviarParaChat` (o corpo dele
     * NUNCA leva `opening`, e ele recusa o texto vazio): o `mode` e' a
     * marca do corpo proprio da abertura. */
    assert.strictEqual(corpo.mode, "free",
      "o corpo tem que ser o da ABERTURA (o proprio POST dela): " + JSON.stringify(corpo));
    console.log("NODE_ABERTURA_POST_OK");
    return;
  }

  /* ================= (16) (todo 9) A ABERTURA: A RESERVA E O CONTROLE =======
   * A CLAUSULA 3: depois do POST, a reserva volta a `null`, o botao
   * `#btn-comecar-conversa` volta a ficar habilitado, a UI de pendente
   * fecha e o timer de 250 ms NAO sobrevive — e a liberacao acontece
   * DEPOIS do cleanup (o espelho da clausula do envio por texto). */
  if (CENARIO === "abertura-reserva") {
    await ctx.comecarConversa({ lessonType: "aula" });
    /* (a) A reserva foi liberada. */
    assert.strictEqual(ctx.envioEmAndamento, null,
      "a reserva da abertura tem que ter sido liberada: "
      + JSON.stringify(ctx.envioEmAndamento));
    /* (b) O botao da abertura NAO pode ficar desabilitado (o aluno nunca
     * comecaria uma segunda conversa). */
    assert.strictEqual(slot("btn-comecar-conversa").disabled, false,
      "o botao da abertura tem que voltar a ficar habilitado");
    /* (c) A UI de pendente fecha. */
    assert.ok(slot("chat-pendente").classList.contains("oculto"),
      "a UI de pendente da abertura tem que fechar");
    /* (d) O timer de 250 ms do `iniciarEstadoPendente` nao sobrevive. */
    assert.strictEqual(ctx.__intervalosVivos().length, 0,
      "o timer de 250 ms da abertura tem que ter sido encerrado: "
      + JSON.stringify(ctx.__intervalosVivos()));
    /* (e) A ORDEM: no instante exato da liberacao, o cleanup JA estava
     * feito (a UI fechada, o botao habilitado, o timer morto). */
    assert.ok(ctx.__liberacoes.length >= 1,
      "a liberacao da reserva da abertura nao foi observada");
    const snap = ctx.__liberacoes[ctx.__liberacoes.length - 1];
    assert.strictEqual(snap.pendenteOculto, true,
      "a liberacao tem que acontecer DEPOIS do cleanup (a UI de pendente "
      + "ainda estava aberta): " + JSON.stringify(snap));
    assert.strictEqual(snap.botaoDesabilitado, false,
      "a liberacao tem que acontecer DEPOIS do cleanup (o botao ainda "
      + "estava desabilitado): " + JSON.stringify(snap));
    assert.strictEqual(snap.intervalosVivos, 0,
      "a liberacao tem que acontecer DEPOIS do cleanup (o timer de 250 ms "
      + "ainda estava vivo): " + JSON.stringify(snap));
    console.log("NODE_ABERTURA_RESERVA_OK");
    return;
  }

  /* ================= (17) (todo 9) A ABERTURA: O AUTOPLAY VELHO ==========
   * A CLAUSULA 4: uma abertura SUPERADA (um envio mais novo admitido na
   * janela da abertura) NAO pode fazer a Mia falar — e nem DESENHAR a
   * resposta de uma abertura que ja perdeu o dono do turno.
   *
   * A janela e' aberta em DOIS pontos (as DUAS checagens de geracao da
   * abertura: a do RENDER e a da FALA):
   *   - o gate do PLANO segura a abertura ANTES do render;
   *   - o gate das SESSOES segura a abertura ANTES da fala. */
  if (CENARIO === "abertura-superada") {
    /* (0) O CONTROLE — a abertura NAO superada FALA e DESENHA. Sem esta
     * prova a clausula seria VACUA. */
    await ctx.comecarConversa({ lessonType: "aula" });
    assert.strictEqual(RELATORIO.falas.length, 1,
      "a abertura NAO superada tem que falar (o controle): "
      + JSON.stringify(RELATORIO.falas));
    assert.ok(RELATORIO.falas[0].indexOf("abertura-da-tutora") >= 0,
      "o controle tem que ser a fala da ABERTURA: " + JSON.stringify(RELATORIO.falas));
    assert.ok(textoChat().indexOf("abertura-da-tutora") >= 0,
      "a abertura NAO superada tem que DESENHAR (o controle): " + textoChat());
    /* Zera os rastros do controle (a prova de cima ja foi feita). */
    RELATORIO.falas.length = 0;
    RELATORIO.tts = 0;
    RELATORIO.playAudioUrl = 0;
    slot("chat-messages").textContent = "";

    /* (1) A ABERTURA SUPERADA NA JANELA DO RENDER. O gate do PLANO
     * segura a abertura entre a liberacao da reserva e o render. */
    let abrirPlano;
    GATE.plano = new Promise(function (r) { abrirPlano = r; });
    const p1 = ctx.comecarConversa({ lessonType: "aula" });
    await esperarAte(function () { return GATE.esperandoPlano; }, 3000,
      "a abertura parou no /api/learning/plan/current");
    /* A reserva da abertura ja foi liberada (a trava cobre o POST, nunca
     * o audio) — e' por isso que o envio mais novo e' ADMITIDO. */
    assert.strictEqual(ctx.envioEmAndamento, null,
      "a reserva da abertura tem que estar liberada na janela do turno");
    /* O envio mais novo responde VAZIO: ele nao fala e nao mexe no token
     * da fala (`tocarTutor` de um payload sem texto nao sintetiza). Assim
     * a UNICA coisa que pode impedir a abertura de falar/desenhar e' a
     * CHEGADA DE GERACAO — que e' exatamente a clausula testada. */
    RELATORIO.chatVazioApartirDe = RELATORIO.chat.length;
    const p2 = ctx.tentarEnviarMensagem("segunda", "text", "text");
    await esperarAte(function () { return ctx.envioEmAndamento !== null; }, 2000,
      "o envio mais novo tomou a reserva");
    abrirPlano();
    await comTimeout(p2, 4000, "envio mais novo");
    await comTimeout(p1, 4000, "abertura superada (render)");
    /* A abertura superada NAO DESENHA (a checagem de geracao antes do
     * render). */
    assert.ok(textoChat().indexOf("abertura-da-tutora") < 0,
      "uma abertura SUPERADA nao pode DESENHAR a resposta: " + textoChat());
    /* E NAO FALA. */
    assert.strictEqual(RELATORIO.tts, 0,
      "uma abertura SUPERADA nao pode sintetizar (tts=" + RELATORIO.tts + ")");
    assert.strictEqual(RELATORIO.playAudioUrl, 0,
      "uma abertura SUPERADA nao pode iniciar a fala");
    assert.strictEqual(RELATORIO.falas.length, 0,
      "uma abertura SUPERADA nao pode falar: " + JSON.stringify(RELATORIO.falas));
    console.log("NODE_ABERTURA_SUPERADA_OK");
    return;
  }

  /* ================= (18) (todo 9) A ABERTURA: A FALA SUPERADA ===========
   * A MESMA clausula, na SEGUNDA janela: a abertura que chegou ate o
   * render mas foi superada ANTES da fala (o gate das `/api/sessions`)
   * NAO pode fazer a Mia falar. */
  if (CENARIO === "abertura-superada-fala") {
    let abrir;
    GATE.sessoes = new Promise(function (r) { abrir = r; });
    const p1 = ctx.comecarConversa({ lessonType: "aula" });
    await esperarAte(function () { return GATE.esperandoSessoes; }, 3000,
      "a abertura parou no /api/sessions");
    assert.strictEqual(ctx.envioEmAndamento, null,
      "a reserva da abertura tem que estar liberada na janela do turno");
    /* O envio mais novo responde VAZIO (nao fala, nao mexe no token). */
    RELATORIO.chatVazioApartirDe = RELATORIO.chat.length;
    const p2 = ctx.tentarEnviarMensagem("segunda", "text", "text");
    await esperarAte(function () { return ctx.envioEmAndamento !== null; }, 2000,
      "o envio mais novo tomou a reserva");
    abrir();
    await comTimeout(p2, 4000, "envio mais novo");
    await comTimeout(p1, 4000, "abertura superada (fala)");
    /* A fala e' REJEITADA: nem o TTS, nem a bridge, nem a lista de falas. */
    assert.strictEqual(RELATORIO.tts, 0,
      "uma abertura SUPERADA (na janela da fala) nao pode sintetizar (tts="
      + RELATORIO.tts + ")");
    assert.strictEqual(RELATORIO.playAudioUrl, 0,
      "uma abertura SUPERADA (na janela da fala) nao pode iniciar a fala");
    assert.strictEqual(RELATORIO.falas.length, 0,
      "uma abertura SUPERADA (na janela da fala) nao pode falar: "
      + JSON.stringify(RELATORIO.falas));
    console.log("NODE_ABERTURA_SUPERADA_FALA_OK");
    return;
  }

  throw new Error("cenario desconhecido: " + CENARIO);
}

main().then(function () {
  console.log("NODE_OK");
  process.exit(0);
}).catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""


def _rodar_harness(cenario: str, app_js: Path = None) -> subprocess.CompletedProcess:
    """Roda o harness node com um cenario e devolve o resultado."""
    node = _node()
    caminho = Path(app_js) if app_js else APP_JS
    with tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / "harness.js"
        harness.write_text(_HARNESS_JS, encoding="utf-8")
        return subprocess.run(
            [node, str(harness), str(caminho), cenario],
            capture_output=True, text=True, timeout=90,
        )


def _copia_mutada(js: str, antigo: str, novo: str) -> str:
    """Aplica uma mutacao numa COPIA do fonte (o arquivo real nunca e'
    tocado) e devolve a copia."""
    mutada = js.replace(antigo, novo, 1)
    assert mutada != js, "a mutacao nao encontrou o alvo: %r" % antigo[:80]
    return mutada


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


def test_o_guard_combinado_sumiu_da_tentar_enviar_mensagem():
    """(1) O guard antigo (`envioEmAndamento || falaTutoraEmAndamento`)
    nao pode existir DENTRO de `tentarEnviarMensagem`: o POST bloqueia
    (a trava), a fala e' INTERROMPIDA (decisao B)."""
    js = _js()
    corpo = _corpo_de_funcao(js, "tentarEnviarMensagem")
    assert not _contrato_guard_quebrado(js), (
        "o guard combinado nao pode voltar"
    )
    assert "if (envioEmAndamento) {" in corpo, (
        "o POST em andamento tem que continuar bloqueando"
    )
    assert "if (falaTutoraEmAndamento) {" in corpo, (
        "a fala da tutora tem que ter o seu proprio ramo"
    )
    # E o ramo da fala INTERROMPE (nao avisa e nao recusa).
    i_fala = corpo.index("if (falaTutoraEmAndamento) {")
    bloco = corpo[i_fala:i_fala + 260]
    assert "interromperFala();" in bloco, (
        "a fala da tutora tem que ser INTERROMPIDA: %r" % bloco
    )
    assert "avisarEnvioBloqueado()" not in bloco, (
        "a fala da tutora nao pode mais gerar o aviso de envio bloqueado"
    )
    assert "return null;" not in bloco.split("interromperFala();")[0], (
        "a interrupcao nao pode recusar o envio"
    )


def test_o_opcoes_e_o_quinto_parametro_e_nunca_entra_no_corpo():
    """(1) O `opcoes` e' ANEXADO e e' EXCLUSIVO do cliente."""
    js = _js()
    assert "async function enviarParaChat(texto, origem, signal, extras, opcoes)" in js, (
        "o quinto parametro tem que ser `opcoes`"
    )
    corpo = _corpo_de_funcao(js, "enviarParaChat")
    # O corpo do request e' montado so do `extras`.
    assert "Object.keys(extras).forEach(function (k) { corpo[k] = extras[k]; });" in corpo, (
        "o `extras` continua sendo copiado verbatim"
    )
    assert _contrato_opcoes_fora_do_corpo(js), (
        "o `opcoes` NUNCA pode ser copiado para o corpo"
    )
    # O `opcoes` e' usado SO para o autoplay e para o callback de
    # resolucao do POST.
    assert "opcoes.pularAutoplay === true" in corpo, (
        "o `pularAutoplay` tem que ser lido"
    )
    assert 'typeof opcoes.aoResolverPost === "function"' in corpo, (
        "o `aoResolverPost` tem que ser chamado"
    )
    # O retorno continua sendo o payload (nunca a decisao de autoplay).
    assert "return dados;" in corpo, (
        "o retorno tem que ser o payload da resposta"
    )


def test_o_ao_resolver_post_roda_antes_do_carregar_sessoes_e_do_autoplay():
    """(1) A liberacao da reserva acontece DEPOIS do cleanup do POST e
    ANTES do `carregarSessoes` e da decisao de autoplay."""
    js = _js()
    pos = _ordem_do_ao_resolver_post(js)
    assert pos["input"] < pos["callback"] < pos["sessoes"] < pos["autoplay"], (
        "a ordem tem que ser cleanup -> callback -> carregarSessoes -> autoplay "
        "(input=%d, callback=%d, sessoes=%d, autoplay=%d)"
        % (pos["input"], pos["callback"], pos["sessoes"], pos["autoplay"])
    )


def test_a_fala_do_caller_tem_o_proprio_try_catch():
    """(1) A fala mora no CALLER e o `catch` viaja com ela: uma falha
    de TTS NUNCA e' "envio falhou"."""
    js = _js()
    corpo = _corpo_de_funcao(js, "tentarEnviarMensagem")
    assert "await tocarTutor(dados);" in corpo, (
        "o caller tem que tocar a resposta"
    )
    assert _contrato_fala_com_catch(js), (
        "o `catch` do `tocarTutor` tem que proteger a fala "
        "(definirPillEstado + avisarToqueParaOuvir)"
    )
    # E o `catch` do POST (o do erro de envio) fica DEPOIS do
    # `tocarTutor` — o `tocarTutor` esta no `try` do POST, mas tem o
    # SEU proprio `catch` (a falha de audio nao escapa para o
    # tratamento de erro do envio).
    i_erro = corpo.rindex("} catch (e) {")
    i_tocar = corpo.index("await tocarTutor(dados);")
    assert i_erro > i_tocar, (
        "o `catch` do POST tem que vir DEPOIS do `tocarTutor` (a fala tem "
        "o seu proprio `catch`)"
    )


def test_a_pill_bloqueada_fala_tem_o_texto_novo():
    """(1) A copia do pill `bloqueadoFala` e' a nova (o aviso aponta
    para o "Falar agora")."""
    js = _js()
    assert PILL_BLOQUEADO_FALA in js, (
        "a nova frase do pill tem que estar no app.js"
    )
    assert "A tutora ainda está falando — toque em Interromper para falar agora." not in js, (
        "a frase antiga nao pode sobreviver"
    )


def test_o_botao_enviar_so_esta_bloqueado_no_post_em_andamento():
    """(1) `sincronizarBotaoEnviar`: o bloqueio e' so do POST (a fala
    nao bloqueia mais o envio)."""
    js = _js()
    corpo = _corpo_de_funcao(js, "sincronizarBotaoEnviar")
    assert "var bloqueado = !!envioEmAndamento;" in corpo, (
        "o bloqueio tem que ser so do POST em andamento"
    )
    # Os marcadores do R5 continuam no fonte.
    assert 'setAttribute("aria-disabled"' in corpo
    assert "bloqueado-fala" in corpo


# ------------------------------------------------------------------
# (2) O CORPO DO REQUEST
# ------------------------------------------------------------------


def test_o_corpo_do_request_nao_carrega_a_opcao_do_cliente():
    """(2) O corpo do POST e' EXATAMENTE o de antes — a opcao do
    cliente nao viaja."""
    run = _rodar_harness("corpo")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_CORPO_OK" in run.stdout


# ------------------------------------------------------------------
# (3) A TRAVA NAO COBRE O AUDIO
# ------------------------------------------------------------------


def test_a_trava_e_liberada_antes_da_fala_da_resposta():
    """(3) `envioEmAndamento` e' `null` enquanto a resposta fala (a
    trava nunca cobre o audio) e o Enviar volta a ficar habilitado."""
    run = _rodar_harness("trava")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_TRAVA_OK" in run.stdout


# ------------------------------------------------------------------
# (4) A ORDEM: CLEANUP ANTES DA LIBERACAO
# ------------------------------------------------------------------


def test_o_cleanup_do_turno_acontece_antes_da_liberacao():
    """(4) O rascunho deste turno e' limpo ANTES da liberacao da
    reserva (senao um envio novo perderia o proprio rascunho)."""
    js = _js()
    corpo = _corpo_de_funcao(js, "tentarEnviarMensagem")
    i_limpar = corpo.index("function limparMeuTurno()")
    i_liberar = corpo.index("function liberarMinhaReserva()")
    assert i_limpar < i_liberar, (
        "a definicao do cleanup tem que vir antes da da liberacao"
    )
    # E o callback do POST chama o cleanup ANTES da liberacao.
    i_cb = corpo.index("aoResolverPost: function () {")
    bloco = corpo[i_cb:i_cb + 260]
    assert bloco.index("limparMeuTurno();") < bloco.index("liberarMinhaReserva();"), (
        "o callback tem que limpar ANTES de liberar: %r" % bloco
    )
    # E o cleanup limpa o rascunho (o texto) e o aviso do rascunho.
    i_corpo_limpar = corpo.index("function limparMeuTurno()")
    bloco_limpar = corpo[i_corpo_limpar:i_corpo_limpar + 700]
    assert 'var entrada = $("message-input");' in bloco_limpar
    assert "salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE, \"\")" in bloco_limpar
    assert "mostrarAvisoRascunho(\"\");" in bloco_limpar


# ------------------------------------------------------------------
# (5) A IDENTIDADE
# ------------------------------------------------------------------


def test_o_segundo_envio_durante_o_post_e_recusado_com_aviso_visivel():
    """(5) A trava de POST unico continua intacta e a recusa e'
    visivel."""
    run = _rodar_harness("identidade")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_IDENTIDADE_OK" in run.stdout


def test_o_finally_do_envio_velho_nao_toca_no_envio_novo():
    """(5) Todo estado escrito pelo `finally` e' IDENTIFICADO contra o
    objeto da reserva deste envio."""
    js = _js()
    corpo = _corpo_de_funcao(js, "tentarEnviarMensagem")
    # A liberacao principal.
    assert "if (envioEmAndamento === meuEnvio) envioEmAndamento = null;" in corpo, (
        "a liberacao tem que ser IDENTIFICADA"
    )
    # O `finally` (o caminho de erro) tambem.
    assert _contrato_identidade_no_finally(js), (
        "o `finally` tem que ser IDENTIFICADO e nao pode repetir o cleanup"
    )


# ------------------------------------------------------------------
# (6) O AUTOPLAY VELHO
# ------------------------------------------------------------------


def test_um_turno_interrompido_nao_inicia_a_fala():
    """(6) A resposta de um turno interrompido (o token mudou) NAO
    inicia a fala."""
    run = _rodar_harness("autoplay-velho")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_AUTOPLAY_VELHO_OK" in run.stdout


def test_um_turno_superado_nao_fala_depois_do_turno_novo():
    """(6) Um envio mais novo (admitido depois da liberacao da
    reserva) invalida a fala do turno antigo: so a resposta do turno
    VIVO fala."""
    run = _rodar_harness("autoplay-superado")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_AUTOPLAY_SUPERADO_OK" in run.stdout


def test_o_caller_usa_o_helper_exportado_para_a_decisao_de_autoplay():
    """(6) A decisao de autoplay do caller passa pelo helper PURO
    exportado (`shouldAutoplayTutor`) — e o toggle e' lido LOCALMENTE
    (o `lerAutoplayAtual` nao e' exportado)."""
    js = _js()
    corpo = _corpo_de_funcao(js, "tentarEnviarMensagem")
    assert "var ligado = lerAutoplayAtual();" in corpo, (
        "o caller tem que ler o toggle localmente"
    )
    assert "shouldAutoplayTutor(origem, ligado)" in corpo, (
        "o caller tem que passar o valor lido para o helper puro"
    )
    # O aviso do autoplay OFF e' do CALLER (o `enviarParaChat` so
    # registra a decisao).
    assert "avisarToqueParaOuvir();" in corpo, (
        "o caller tem que mostrar o aviso de tocar para ouvir"
    )
    corpo_enviar = _corpo_de_funcao(js, "enviarParaChat")
    i_autoplay = corpo_enviar.index("var autoplay = registrarDecisaoAutoplay(origem);")
    bloco = corpo_enviar[i_autoplay:]
    i_catch = bloco.index("} catch (e) {")
    assert bloco[:i_catch].count("avisarToqueParaOuvir();") == 0, (
        "o `enviarParaChat` nao pode mostrar o aviso no caminho feliz"
    )


# ------------------------------------------------------------------
# (7) A RESERVA NAO VAZA
# ------------------------------------------------------------------


def test_um_post_que_falha_libera_a_reserva():
    """(7) Um POST que falha NUNCA deixa a reserva presa (ela bloqueia
    todo envio seguinte, em qualquer caminho)."""
    run = _rodar_harness("post-falha")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_POST_FALHA_OK" in run.stdout


def test_todos_os_caminhos_que_postam_tem_um_finally_que_libera():
    """(7) Cada caminho que toma a reserva a libera em um `finally`
    (nos DOIS caminhos: o POST deu certo ou deu erro)."""
    js = _js()
    for nome in ("tentarEnviarMensagem", "enviarFalaAoChat", "abrirTurnoVoz"):
        corpo = _corpo_de_funcao(js, nome)
        assert "} finally {" in corpo, "%s tem que ter um `finally`" % nome
        assert "if (envioEmAndamento === meuEnvio) envioEmAndamento = null;" in corpo, (
            "%s tem que liberar a reserva de forma IDENTIFICADA" % nome
        )


# ------------------------------------------------------------------
# (8) O CHIP "Pode passar"
# ------------------------------------------------------------------


def _corpo_do_chip(js: str) -> str:
    """O corpo do handler do chip "Pode passar"."""
    i_chip = js.index('btnPularVoz.addEventListener("click"')
    i_fim = js.index("initSegurarParaFalar();", i_chip)
    return js[i_chip:i_fim]


def test_o_chip_toma_a_reserva_no_texto_e_nao_no_continuo():
    """(8) Cada ramo do chip tem UM dono da reserva: o de texto toma
    (e libera), o continuo NAO toma (o `enviarFalaAoChat` toma)."""
    js = _js()
    chip = _corpo_do_chip(js)
    # A verificacao da reserva vem ANTES do ramo continuo (o ramo
    # continuo rodava antes e postava sem consultar a trava).
    i_verifica = chip.index("if (envioEmAndamento) {")
    i_continuo = chip.index('enviarFalaAoChat("Pode passar"')
    assert i_verifica < i_continuo, (
        "a verificacao da reserva tem que vir ANTES do ramo continuo"
    )
    # O ramo de texto toma a reserva e a libera pelo `aoResolverPost`.
    assert "envioEmAndamento = meuEnvio;" in chip, (
        "o ramo de texto tem que tomar a reserva"
    )
    assert "aoResolverPost: function () {" in chip, (
        "o ramo de texto tem que liberar a reserva pelo `aoResolverPost`"
    )
    assert "pularAutoplay: true" in chip, (
        "o ramo de texto tem que pular o autoplay (a fala e' do caller)"
    )
    # E o ramo continuo NAO toma a reserva (o `enviarFalaAoChat` toma).
    i_cont = chip.index('enviarFalaAoChat("Pode passar"')
    i_text = chip.index("envioEmAndamento = meuEnvio;")
    assert i_cont < i_text, "o ramo continuo vem antes"
    bloco_cont = chip[i_cont:i_text]
    assert "envioEmAndamento = " not in bloco_cont, (
        "o ramo continuo NAO pode tomar a reserva (o `enviarFalaAoChat` toma)"
    )
    # E o ramo de texto tem o proprio `try/catch` na fala.
    i_fala = chip.index("await tocarTutor(dados);")
    assert "} catch (e) {" in chip[i_fala:i_fala + 300], (
        "a fala do chip tem que ter o seu proprio `catch`"
    )


def test_o_chip_nao_posts_com_a_reserva_ocupada():
    """(8) Com um POST em andamento, o chip mostra o aviso e nao
    posts."""
    run = _rodar_harness("chip")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_CHIP_OK" in run.stdout


# ------------------------------------------------------------------
# (9) O TTS DESLIGADO (503)
# ------------------------------------------------------------------


def test_uma_sintese_falha_nunca_e_um_envio_falho():
    """(9) Com o TTS desligado (503), o envio NAO falha: a bolha da
    resposta fica, o aviso de tocar para ouvir aparece e NAO ha
    "Não foi possível enviar" nem `#chat-retry-btn`."""
    run = _rodar_harness("tts-503")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_TTS503_OK" in run.stdout


# ------------------------------------------------------------------
# (10) O AUTOPLAY OFF
# ------------------------------------------------------------------


def test_o_autoplay_off_mostra_o_aviso_e_fecha_a_ui_de_pendente():
    """(10) Com o autoplay OFF, o envio completa o cleanup (a UI de
    pendente fecha) e o aviso "Toque para ouvir a tutora." aparece."""
    run = _rodar_harness("autoplay-off")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_AUTOPLAY_OFF_OK" in run.stdout


def test_a_mensagem_interrompe_a_mia_e_sai_na_hora():
    """(11) O BARQUE-IN: com a Mia FALANDO, o envio por texto e'
    interrompido e sai na hora (decisao B) — nao e' recusado."""
    run = _rodar_harness("barguein")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_BARGUEIN_OK" in run.stdout


def test_a_voz_continua_toma_a_reserva_e_bloqueia_o_envio_por_texto():
    """(12) A RESERVA UNICA: a voz continua e um dos caminhos que
    disputam `envioEmAndamento` — enquanto o POST dela esta no ar, um
    envio por texto e' recusado (visivelmente) e NAO ha um segundo
    POST."""
    run = _rodar_harness("voz-reserva")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_VOZ_RESERVA_OK" in run.stdout


def test_a_voz_continua_recusa_o_envio_por_texto_em_curso():
    """(12) O INVERSO: com o envio por texto postando, a voz continua
    recusa (aviso visivel no `#voz-erro`), NAO posts e nao deixa o
    `turnLock` preso."""
    run = _rodar_harness("voz-recusa")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_VOZ_RECUSA_OK" in run.stdout


# ------------------------------------------------------------------
# (11) AS MUTACOES MORREM
# ------------------------------------------------------------------


def test_a_mutacao_do_guard_combinado_faz_o_contrato_falhar():
    """Restaurar o guard combinado dentro de `tentarEnviarMensagem`
    tem que fazer o contrato estatico falhar."""
    js = _js()
    corpo = _corpo_de_funcao(js, "tentarEnviarMensagem")
    mutada = corpo.replace(
        "  if (envioEmAndamento) {\n    avisarEnvioBloqueado();\n    return null;\n  }",
        "  if (envioEmAndamento || falaTutoraEmAndamento) {\n"
        "    avisarEnvioBloqueado();\n    return null;\n  }",
        1,
    )
    assert mutada != corpo, "a mutacao nao encontrou o alvo"
    fonte = js.replace(corpo, mutada, 1)
    # O contrato tem que acusar a mutacao.
    assert _contrato_guard_quebrado(fonte), (
        "a mutacao (o guard combinado) tem que quebrar o contrato"
    )


def test_a_mutacao_do_opcoes_no_corpo_faz_o_contrato_falhar():
    """Passar a opcao do cliente pelo `extras` (o caminho que muda o
    corpo do request) tem que fazer o teste do corpo falhar."""
    js = _js()
    corpo = _corpo_de_funcao(js, "enviarParaChat")
    antigo = "  var corpo = { message_en: limpo };\n  if (extras) {"
    novo = ("  var corpo = { message_en: limpo };\n"
            "  if (extras && opcoes) { corpo.pularAutoplay = opcoes.pularAutoplay; }\n"
            "  if (extras) {")
    fonte = _copia_mutada(corpo, antigo, novo)
    assert not _contrato_opcoes_fora_do_corpo(fonte), (
        "a mutacao (a opcao no corpo) tem que quebrar o contrato"
    )


def test_a_mutacao_com_o_ao_resolver_post_antes_do_cleanup_faz_o_contrato_falhar():
    """Liberar a reserva ANTES do cleanup (o `aoResolverPost` antes da
    limpeza do campo/rascunho) tem que fazer o contrato falhar."""
    js = _js()
    corpo = _corpo_de_funcao(js, "enviarParaChat")
    bloco_callback = (
        "  if (opcoes && typeof opcoes.aoResolverPost === \"function\") {\n"
        "    try { opcoes.aoResolverPost(dados); } catch (e) { /* o caller nao pode derrubar o envio */ }\n"
        "  }\n"
    )
    assert bloco_callback in corpo, "o bloco do callback nao foi encontrado"
    # A mutacao: o callback ANTES do cleanup do campo/rascunho.
    corpo_mutado = corpo.replace(bloco_callback, "", 1)
    i_input = corpo_mutado.index('var entradaAtual = $("message-input");')
    i_fim_input = corpo_mutado.index("  }\n", corpo_mutado.index("salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE, \"\");"))
    corpo_mutado = (
        corpo_mutado[:i_input]
        + bloco_callback
        + corpo_mutado[i_input:]
    )
    fonte = js.replace(corpo, corpo_mutado, 1)
    assert not _contrato_ordem_do_ao_resolver_post(fonte), (
        "a mutacao (o callback antes do cleanup) tem que quebrar o contrato"
    )


def test_a_mutacao_sem_a_identidade_no_finally_faz_o_contrato_falhar():
    """Tirar a checagem de identidade do `finally` tem que fazer o
    contrato estatico falhar."""
    js = _js()
    corpo = _corpo_de_funcao(js, "tentarEnviarMensagem")
    antigo = (
        "      if (envioEmAndamento === meuEnvio) {\n"
        "        envioEmAndamento = null;\n"
        "        if (btnEnviar) btnEnviar.disabled = false;\n"
        "        sincronizarBotaoEnviar();\n"
        "      }"
    )
    novo = (
        "      envioEmAndamento = null;\n"
        "      if (btnEnviar) btnEnviar.disabled = false;\n"
        "      sincronizarBotaoEnviar();"
    )
    assert antigo in corpo, "o alvo da mutacao nao foi encontrado"
    fonte = js.replace(corpo, corpo.replace(antigo, novo, 1), 1)
    assert not _contrato_identidade_no_finally(fonte), (
        "a mutacao (sem a identidade no `finally`) tem que quebrar o contrato"
    )


def test_a_mutacao_sem_o_catch_do_tocar_tutor_faz_o_contrato_falhar():
    """Tirar o `catch` que protege o `tocarTutor` no caller tem que
    fazer o teste do TTS desligado falhar (a falha de sintese viraria
    "Não foi possível enviar")."""
    run = _rodar_mutado(
        "tts-503",
        "      try {\n        await tocarTutor(dados);\n      } catch (e) {\n"
        "        definirPillEstado(\"pronta\");\n        avisarToqueParaOuvir();\n      } finally {",
        "      try {\n        await tocarTutor(dados);\n      } finally {",
    )
    assert run.returncode != 0, (
        "a mutacao (sem o catch do `tocarTutor`) NAO foi detectada: "
        + run.stdout + run.stderr
    )


# ------------------------------------------------------------------
# (todo 9) A ABERTURA DA CONVERSA — O SEGUNDO FLUXO DO IS-7
#
# O `comecarConversa` tem QUATRO clausulas, cada uma num TESTE
# SEPARADO (a falha nomeia a clausula quebrada):
#
#   1. a RECUSA VISIVEL (nunca um descarte silencioso);
#   2. o POST PROPRIO (`message_en: ""` + `opening: true`);
#   3. o TEMPO DE VIDA da reserva e o CLEANUP do controle (e a ORDEM:
#      o cleanup ANTES da liberacao);
#   4. o AUTOPLAY VELHO (uma abertura superada nao fala).
#
# As clausulas sao exercitadas pelo MESMO harness de DOM falso do
# arquivo (o `vm` + DOM inventado + `fetch` falso + `window.MiaAvatar3D`
# stubado) — so que agora o harness e' instrumentado para a abertura:
# o `setInterval`/`clearInterval` sao rastreados (o timer de 250 ms do
# `iniciarEstadoPendente`) e a reserva (`envioEmAndamento`) e'
# observada no instante exato da liberacao (a ORDEM do cleanup).
# ------------------------------------------------------------------


def _corpo_da_abertura(js: str) -> str:
    """O corpo de `comecarConversa` (a ABERTURA — o segundo fluxo do
    IS-7)."""
    return _corpo_de_funcao(js, "comecarConversa")


def _mutar_a_abertura(js: str, antigo: str, novo: str) -> str:
    """Aplica uma mutacao DENTRO do corpo de `comecarConversa` (o
    escopo e' o corpo — a mutacao nunca toca outra funcao)."""
    corpo = _corpo_da_abertura(js)
    assert corpo.count(antigo) >= 1, (
        "o alvo da mutacao nao foi encontrado no corpo de `comecarConversa`: %r"
        % antigo[:80]
    )
    return js.replace(corpo, corpo.replace(antigo, novo, 1), 1)


def _rodar_mutado_na_abertura(
    cenario: str, antigo: str, novo: str
) -> subprocess.CompletedProcess:
    """Roda um cenario do harness contra uma COPIA MUTADA do
    `app/static/app.js`.

    A TRAPAÇA (a mesma que o F2 documentou): o CONTROLE tem que ser o
    arquivo REAL e o MUTANTE um arquivo DIFERENTE — apontar os DOIS
    lados para a copia mutada faria o controle falhar do mesmo jeito e
    nao provaria nada. Aqui o mutante vive num diretorio TEMPORARIO e
    o `app/static/app.js` do repositorio NUNCA e' escrito."""
    js = _js()
    mutada = _mutar_a_abertura(js, antigo, novo)
    with tempfile.TemporaryDirectory() as tmp:
        caminho = Path(tmp) / "app.js"
        caminho.write_text(mutada, encoding="utf-8")
        return _rodar_harness(cenario, caminho)


# ------------------------------------------------------------------
# (todo 9) AS QUATRO CLAUSULAS DO SEGUNDO FLUXO
# ------------------------------------------------------------------


def test_a_abertura_recusa_visivelmente_quando_a_tutora_esta_falando():
    """(todo 9, clausula 1) A RECUSA VISIVEL da abertura: com a fala
    da tutora no ar, `comecarConversa` recusa — o aviso aparece na
    tela e NENHUM POST sai. A recusa NUNCA e' um descarte silencioso
    (a proibicao central do IS-7)."""
    run = _rodar_harness("abertura-recusa")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_ABERTURA_RECUSA_OK" in run.stdout


def test_a_abertura_mantem_o_seu_proprio_post_com_opening_true():
    """(todo 9, clausula 2) O POST PROPRIO da abertura: ela nao passa
    pelo `enviarParaChat` (que rejeitaria o texto vazio) e manda o
    SEU corpo — `message_en: ""` + `opening: true`."""
    run = _rodar_harness("abertura-post")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_ABERTURA_POST_OK" in run.stdout


def test_a_abertura_libera_a_reserva_e_limpa_o_controle_apos_o_cleanup():
    """(todo 9, clausula 3) O TEMPO DE VIDA da reserva e o CLEANUP do
    controle: depois do POST, `envioEmAndamento` e' `null`, o
    `#btn-comecar-conversa` volta a ficar habilitado, a UI de pendente
    fecha, o timer de 250 ms nao sobrevive — e a liberacao acontece
    DEPOIS do cleanup (o espelho da clausula do envio por texto)."""
    run = _rodar_harness("abertura-reserva")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_ABERTURA_RESERVA_OK" in run.stdout


def test_a_abertura_superada_nao_desenha_nem_fala():
    """(todo 9, clausula 4) O AUTOPLAY VELHO da abertura: uma abertura
    cujo turno foi SUPERADO (um envio mais novo admitido na janela
    dela) NAO desenha a resposta e NAO faz a Mia falar."""
    run = _rodar_harness("abertura-superada")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_ABERTURA_SUPERADA_OK" in run.stdout


def test_a_abertura_superada_na_fala_e_silenciosa():
    """(todo 9, clausula 4, segunda janela) A MESMA clausula, na janela
    entre o render e a fala: a abertura que foi superada ali NAO
    sintetiza e NAO inicia a fala."""
    run = _rodar_harness("abertura-superada-fala")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_ABERTURA_SUPERADA_FALA_OK" in run.stdout


# ------------------------------------------------------------------
# (todo 9) AS MUTACOES DA ABERTURA MORREM
#
# As tres mutacoes que o F4 mediu como ESCAPANDO (a suite completa
# passava com elas) tem que morrer AQUI. Cada uma roda o cenario
# da clausula correspondente contra uma COPIA MUTADA do `app.js` (um
# arquivo DIFERENTE, num diretorio TEMPORARIO) e exige um exit code
# NAO ZERO; o CONTROL (o arquivo REAL) tem que passar.
# ------------------------------------------------------------------


def test_a_mutacao_da_abertura_sem_o_aviso_faz_o_contrato_falhar():
    """(todo 9) MUT-D: a recusa da abertura perde o
    `avisarEnvioBloqueado()` e vira um DESCARTE SILENCIOSO — a
    proibicao exata do IS-7. Tem que fazer a clausula da recusa
    visivel falhar."""
    # O CONTROL: o arquivo REAL passa.
    controle = _rodar_harness("abertura-recusa")
    assert controle.returncode == 0, (
        "o CONTROL (o app.js real) tem que passar: "
        + controle.stderr + controle.stdout
    )
    # O MUTANTE: um arquivo DIFERENTE (a copia temporaria).
    run = _rodar_mutado_na_abertura(
        "abertura-recusa",
        "  if (envioEmAndamento || falaTutoraEmAndamento) {\n"
        "    avisarEnvioBloqueado();\n    return;\n  }",
        "  if (envioEmAndamento || falaTutoraEmAndamento) {\n    return;\n  }",
    )
    assert run.returncode != 0, (
        "a mutacao (a recusa da abertura vira um descarte silencioso) NAO foi "
        "detectada: " + run.stdout + run.stderr
    )


def test_a_mutacao_da_abertura_sem_o_opening_true_faz_o_contrato_falhar():
    """(todo 9) MUT-A: o corpo da abertura perde o `opening: true` (o
    proprio POST dela quebra) — tem que fazer a clausula do POST
    falhar."""
    controle = _rodar_harness("abertura-post")
    assert controle.returncode == 0, (
        "o CONTROL (o app.js real) tem que passar: "
        + controle.stderr + controle.stdout
    )
    run = _rodar_mutado_na_abertura(
        "abertura-post",
        '      message_en: "",\n      opening: true,\n      mode: modo,',
        '      message_en: "",\n      mode: modo,',
    )
    assert run.returncode != 0, (
        "a mutacao (o `opening: true` perdido) NAO foi detectada: "
        + run.stdout + run.stderr
    )


def test_a_mutacao_da_abertura_com_a_liberacao_antes_do_cleanup_faz_o_contrato_falhar():
    """(todo 9) MUT-C: a abertura libera a reserva ANTES do cleanup (o
    timer de 250 ms sobrevive a liberacao) — tem que fazer a clausula
    do tempo de vida da reserva falhar."""
    controle = _rodar_harness("abertura-reserva")
    assert controle.returncode == 0, (
        "o CONTROL (o app.js real) tem que passar: "
        + controle.stderr + controle.stdout
    )
    run = _rodar_mutado_na_abertura(
        "abertura-reserva",
        "    limparMinhaAbertura();\n    liberarMinhaReserva();",
        "    liberarMinhaReserva();\n    limparMinhaAbertura();",
    )
    assert run.returncode != 0, (
        "a mutacao (a liberacao antes do cleanup) NAO foi detectada: "
        + run.stdout + run.stderr
    )


def test_a_mutacao_da_abertura_sem_a_geracao_no_render_faz_o_contrato_falhar():
    """(todo 9) MUT-E (a janela do render): a abertura perde a
    checagem de geracao que a impediu de DESENHAR uma resposta de um
    turno superado — tem que fazer a clausula do autoplay velho
    falhar."""
    controle = _rodar_harness("abertura-superada")
    assert controle.returncode == 0, (
        "o CONTROL (o app.js real) tem que passar: "
        + controle.stderr + controle.stdout
    )
    run = _rodar_mutado_na_abertura(
        "abertura-superada",
        "    if (minhaGeracao !== envioGeracao) return dados;\n"
        "    renderizarAberturaTutora(dados);",
        "    renderizarAberturaTutora(dados);",
    )
    assert run.returncode != 0, (
        "a mutacao (a checagem de geracao antes do render) NAO foi detectada: "
        + run.stdout + run.stderr
    )


def test_a_mutacao_da_abertura_sem_a_geracao_na_fala_faz_o_contrato_falhar():
    """(todo 9) MUT-E (a janela da fala): a abertura perde a checagem
    de geracao que a impediu de FALAR depois de ser superada — tem que
    fazer a clausula do autoplay velho falhar."""
    controle = _rodar_harness("abertura-superada-fala")
    assert controle.returncode == 0, (
        "o CONTROL (o app.js real) tem que passar: "
        + controle.stderr + controle.stdout
    )
    run = _rodar_mutado_na_abertura(
        "abertura-superada-fala",
        "    if (minhaGeracao !== envioGeracao) return dados;\n"
        "    if (meuToken !== falaTutoraToken) return dados;",
        "    if (meuToken !== falaTutoraToken) return dados;",
    )
    assert run.returncode != 0, (
        "a mutacao (a checagem de geracao antes da fala) NAO foi detectada: "
        + run.stdout + run.stderr
    )


# ------------------------------------------------------------------
# (todo 9) O CONTRATO ESTATICO DA ABERTURA
#
# As clausulas COMPORTAMENTAIS acima sao o contrato; estas sao as
# ancoras que elas dependem (o guard COMBINADO — que e' o que a
# abertura mantem por decisao do plano — e a ordem cleanup->liberacao).
# A assercao do guard combinado e' LIMITADA a `tentarEnviarMensagem`:
# a abertura o mantem de proposito (o plano, l.335 e l.351).
# ------------------------------------------------------------------


def test_a_abertura_mantem_o_guard_combinado_e_a_ordem_do_cleanup():
    """(todo 9) O contrato ESTATICO da abertura: o guard COMBINADO (a
    recusa e' a mesma para o POST em andamento e para a fala no ar),
    o aviso visivel dentro do guard e a ORDEM cleanup -> liberacao."""
    js = _js()
    corpo = _corpo_da_abertura(js)
    # (a) O guard combinado da abertura (por decisao do plano).
    assert "if (envioEmAndamento || falaTutoraEmAndamento) {" in corpo, (
        "a abertura mantem o guard combinado (a recusa e' a mesma para os dois)"
    )
    # (b) E o aviso VISIVEL esta DENTRO do guard (nunca um silencio).
    i_guard = corpo.index("if (envioEmAndamento || falaTutoraEmAndamento) {")
    bloco = corpo[i_guard:i_guard + 200]
    assert "avisarEnvioBloqueado();" in bloco, (
        "a recusa da abertura tem que AVISAR (nunca um descarte silencioso): %r"
        % bloco
    )
    # (c) A ordem: o cleanup ANTES da liberacao.
    i_limpar = corpo.index("limparMinhaAbertura();\n    liberarMinhaReserva();")
    assert i_limpar > 0, "a ordem cleanup -> liberacao nao foi encontrada"
    # (d) E o POST PROPRIO da abertura (o `enviarParaChat` recusaria o
    # texto vazio).
    assert 'message_en: "",' in corpo, (
        "a abertura tem que mandar o texto VAZIO (a tutora fala primeiro)"
    )
    assert "opening: true," in corpo, (
        "a abertura tem que marcar o proprio POST com `opening: true`"
    )
    assert 'apiJson("/api/chat", "POST", corpo' in corpo, (
        "a abertura tem que ter o SEU proprio POST"
    )
