"""O REPARO dos FAILs (d1) e (k3) do verificador F3 (QA manual).

O verificador F3 (`ses_d8355ba80ffe1MLWFIP7QkvwVm`, evidencia em
`.omo/evidence/plano-estudo-real/task-F3-plano-estudo-real.txt`,
commit `c68da55`) reprovou em exatamente DOIS itens:

  - (d1) o feedback do item ERRADO dizia "Resposta certa — evidencia
    verificada" numa resposta ERRADA (o texto so olhava o
    `evidence_state`, nunca o `score`) E sumia da tela (o
    `runnerLimpar()` o apagava no reload do runner);
  - (k3) o 401 na HOME nao produzia mensagem em pt-BR (o boot
    chamava `requireLogin()`, que jogava o aluno para `/login` em
    QUALQUER 401 — e `#home-erro`/`#home-plano-erro` ficavam
    vazios).

ESTE arquivo e' o GATE do reparo: ele prova (1) o texto do feedback
diz a VERDADE (o `score` do servidor), (2) o feedback SOBREVIVE ao
reload do MESMO item, (3) o feedback do item ANTERIOR some quando o
item MUDA, e (4) o 401 na home mostra mensagem em pt-BR (sem JSON
cru) com acao de retry — sem quebrar o "usuario sem sessao", que
continua indo para o `/login`.

Os testes usam o `app.js` DE VERDADE (node + `vm`, o mesmo padrao do
todo 14/15) e o backend DE VERDADE (o `TestClient` com o
`attempts/v2` real) — o shape do payload vem do `app/learning.py`
(`_payload_do_attempt_v2`): `evidence_state`, `score`, `unit_id`,
`step_id`, `unit_status`, `next_step_id`, `occurrence_id`, `repair`
(+ `answer_key` so para item FECHADO e so DEPOIS da avaliacao —
regra 19).
"""

import json
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
import math
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db, tts
from app.main import app

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "app" / "static"
APP_JS = STATIC_DIR / "app.js"


class FakeKokoroEngine:
    """A mesma superficie do KokoroEngine: escreve wav real, sem pesos."""

    def synthesise(self, text, lang, voice, out_path):
        rate = 24000
        frames = b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
            for i in range(rate // 2)
        )
        with wave.open(out_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(frames)

    synthesize = synthesise


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    monkeypatch.setenv("LLM_WARMUP", "0")
    monkeypatch.setenv("TTS_CACHE_DIR", str(tmp_path / "tts-cache"))
    monkeypatch.delenv("TTS_ENABLED", raising=False)
    db.init_db()
    auth.reset_rate_limits()
    yield path
    auth.reset_rate_limits()


@pytest.fixture()
def fake_tts(monkeypatch):
    engine = FakeKokoroEngine()
    monkeypatch.setattr(tts, "_engine", engine)
    return engine


@pytest.fixture()
def client(db_file, fake_tts):
    """O cliente do app (o LLM nao e' usado por este teste)."""
    with TestClient(app) as c:
        yield c


def _node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    return node


def _rodar_harness(script: str, *args: str):
    """Roda um harness node contra o `app.js` de verdade.

    Devolve o `CompletedProcess` (o caller le o stdout/stderr).
    """
    node = _node()
    with tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / "harness.js"
        harness.write_text(script, encoding="utf-8")
        return subprocess.run(
            [node, str(harness), str(APP_JS), *args],
            capture_output=True, text=True, timeout=180,
        )


# ---------------------------------------------------------------------------
# O HARNESS do runner (o `app.js` de verdade + um DOM falso)
# ---------------------------------------------------------------------------

_HARNESS_RUNNER_JS = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const APP_JS = process.argv[2];
const src = fs.readFileSync(APP_JS, "utf8");

function makeEl(id) {
  const el = {
    id: id, value: "", textContent: "", innerText: "", className: "",
    attrs: {}, _classes: new Set(), _children: [], listeners: {},
    setAttribute: function (k, v) { this.attrs[k] = v; },
    removeAttribute: function (k) { delete this.attrs[k]; },
    getAttribute: function (k) { return this.attrs[k] || null; },
    addEventListener: function (ev, fn) { this.listeners[ev] = fn; },
    appendChild: function (c) { this._children.push(c); return c; },
    removeChild: function (c) {
      this._children = this._children.filter(function (x) { return x !== c; });
    },
    querySelector: function () { return null; },
    querySelectorAll: function () { return []; },
    childNodes: [], focus: function () {}, scrollIntoView: function () {},
  };
  el.classList = {
    add: function (c) { el._classes.add(c); },
    remove: function (c) { el._classes.delete(c); },
    contains: function (c) { return el._classes.has(c); },
    toggle: function (c, force) {
      const on = force === undefined ? !el._classes.has(c) : !!force;
      if (on) el._classes.add(c); else el._classes.delete(c);
      return on;
    },
  };
  return el;
}

/* O item ATIVO de CURRICULO (um `s1` FECHADO). */
function itemDe(itemId, occurrenceId) {
  return {
    occurrence_id: occurrenceId,
    item_id: itemId,
    kind: "new",
    item_kind: "verificada",
    unit_id: "A1-U1",
    step_id: "A1-U1-s1",
    prompt_pt: 'Qual é a tradução de "friend"?',
    can_do: "Cumprimentar pessoas e me apresentar em inglês",
    repair_state: "nenhum",
    rung: 0,
  };
}

function planoDe(item) {
  return {
    session_id: 7,
    step_id: item ? item.step_id : null,
    sessao: {
      session_id: 7, plan_id: "plano-x", plan_date: "2026-12-15",
      status: "em_andamento", unit_id: "A1-U1",
      step_id: item ? item.step_id : null, stale: false,
    },
    itens: item ? [item] : [],
    cursor: 0,
    item_ativo: item,
  };
}

/* O payload do `attempts/v2` (o shape REAL do backend —
 * `app/learning.py:_payload_do_attempt_v2`). */
function payloadDe(evidenceState, score, answerKey) {
  const corpo = {
    evidence_state: evidenceState, score: score, unit_id: "A1-U1",
    step_id: "A1-U1-s1", unit_status: "em_andamento",
    next_step_id: "A1-U1-s2", occurrence_id: "occ-s1", repair: false,
    attempt_id: 1,
  };
  if (answerKey !== undefined && answerKey !== null) corpo.answer_key = answerKey;
  return corpo;
}

function novoContexto(cfg) {
  const config = cfg || {};
  const els = {};
  [
    "runner-passo", "runner-unidade", "runner-tipo", "runner-can-do",
    "runner-enunciado", "runner-modelo", "runner-modelo-frase",
    "runner-modelo-banco", "runner-modelo-dica", "runner-srs",
    "runner-srs-palavra", "runner-srs-aviso", "runner-resposta",
    "btn-enviar-passo", "runner-estado", "runner-degrau", "runner-erro",
    "runner-feedback", "runner-acoes", "btn-tentar-de-novo",
    "btn-seguir-sem-corrigir", "btn-encerrar-sessao", "runner-sessao-status",
    "runner-aviso-unidade", "btn-trocar-unidade", "runner-unidade-select",
    "runner-derivado", "runner-derivado-status", "runner-derivado-motivo",
    "runner-derivado-passos",
  ].forEach(function (id) { els[id] = makeEl(id); });
  els["runner-passo"]._classes.add("oculto");
  els["runner-modelo"]._classes.add("oculto");
  els["runner-srs"]._classes.add("oculto");
  els["runner-acoes"]._classes.add("oculto");
  els["runner-aviso-unidade"]._classes.add("oculto");
  els["runner-derivado"]._classes.add("oculto");
  els["btn-trocar-unidade"]._classes.add("oculto");

  const chamadas = [];
  let planoAtual = config.plano !== undefined
    ? config.plano : planoDe(itemDe("A1-U1-s1-i1", "occ-s1"));
  /* O que o `attempts/v2` devolve (o cenario do teste). */
  const respostaAttempts = config.respostaAttempts !== undefined
    ? config.respostaAttempts : payloadDe("verificada", 1.0);

  const ctx = {
    console: console,
    document: {
      readyState: "loading",
      addEventListener: function () {},
      getElementById: function (id) { return els[id] || null; },
      createElement: function (tag) { return makeEl(tag); },
      querySelectorAll: function () { return []; },
      activeElement: null,
    },
    window: {
      location: { hash: "", search: "" }, localStorage: null,
      isSecureContext: false, addEventListener: function () {},
    },
    navigator: {},
    setTimeout: setTimeout, clearTimeout: clearTimeout,
    setInterval: setInterval, clearInterval: clearInterval,
    fetch: function (caminho, opts) {
      const opcoes = opts || {};
      const url = String(caminho);
      chamadas.push({url: url, method: opcoes.method || "GET"});
      function ok(corpo) {
        return Promise.resolve({
          ok: true, status: 200,
          json: function () { return Promise.resolve(corpo); },
        });
      }
      if (url.indexOf("/api/learning/attempts/v2") >= 0) return ok(respostaAttempts);
      if (url.indexOf("/api/learning/plan/current") >= 0) return ok(planoAtual);
      if (url.indexOf("/api/learning/units/") >= 0 && url.indexOf("/steps") < 0) {
        return ok({
          unit_id: "A1-U1", status: "em_andamento", motivo: "", steps: [],
        });
      }
      if (url.indexOf("/api/learning/units/") >= 0) return ok({unit_id: "A1-U1", steps: []});
      if (url.indexOf("/api/learning/units") >= 0) return ok({units: []});
      return ok({});
    },
  };
  vm.createContext(ctx);
  vm.runInContext(src, ctx);
  ctx.registrarServiceWorker = function () { return false; };
  ctx.exigirOnboardingConcluido = async function () { return true; };
  ctx.__setPlano = function (novo) { planoAtual = novo; };
  ctx.__el = els;
  return {ctx: ctx, els: els, chamadas: chamadas};
}

(async function () {
  const relatorio = {};

  /* ---------- (1) o texto do feedback diz a VERDADE ------------- */
  /* (1a) o item ERRADO: o servidor devolve `evidence_state='verificada'`
   * e `score=0.0` (a resposta estava errada). O texto NAO pode dizer
   * "Resposta certa" — e tem que dizer que a resposta estava ERRADA
   * e que a evidencia foi gravada COMO ERRADA (ela conta no
   * denominador da bateria — regra 15). */
  const cErro = novoContexto({
    respostaAttempts: payloadDe("verificada", 0.0, "amigo"),
  });
  await cErro.ctx.runnerCarregar();
  cErro.els["runner-resposta"].value = "tchau";
  await cErro.ctx.runnerEnviarResposta("tchau", "texto", null, false, "turno-erro");
  const textoErro = cErro.els["runner-feedback"].textContent;
  relatorio.textoErro = textoErro;
  assert.ok(textoErro.length > 0, "o item errado tem que-produzir feedback");
  assert.ok(textoErro.indexOf("Resposta certa") < 0,
    "o feedback de uma resposta ERRADA nao pode dizer 'Resposta certa': " + textoErro);
  assert.ok(textoErro.indexOf("errada") >= 0,
    "o feedback de uma resposta ERRADA tem que dizer que ela estava errada: " + textoErro);
  assert.ok(textoErro.indexOf("errada") >= 0 &&
    textoErro.toLowerCase().indexOf("denominador") >= 0,
    "o feedback tem que dizer que a evidencia errada conta no denominador: " + textoErro);

  /* (1b) o item CERTO: `score=1.0` -> a mensagem de ACERTO. */
  const cAcerto = novoContexto({
    respostaAttempts: payloadDe("verificada", 1.0, "amigo"),
  });
  await cAcerto.ctx.runnerCarregar();
  cAcerto.els["runner-resposta"].value = "amigo";
  await cAcerto.ctx.runnerEnviarResposta("amigo", "texto", null, false, "turno-acerto");
  const textoAcerto = cAcerto.els["runner-feedback"].textContent;
  relatorio.textoAcerto = textoAcerto;
  assert.ok(textoAcerto.indexOf("Resposta certa") >= 0,
    "o feedback de uma resposta CERTA tem que dizer 'Resposta certa': " + textoAcerto);

  /* (1c) a `praticada` e a `desconhecida` mantem os textos atuais. */
  const cPrat = novoContexto({
    respostaAttempts: payloadDe("praticada", null),
  });
  await cPrat.ctx.runnerCarregar();
  cPrat.els["runner-resposta"].value = "my answer";
  await cPrat.ctx.runnerEnviarResposta("my answer", "texto", null, false, "turno-prat");
  relatorio.textoPraticada = cPrat.els["runner-feedback"].textContent;
  assert.ok(cPrat.els["runner-feedback"].textContent.indexOf("evidência praticada") >= 0,
    "a `praticada` tem que manter o texto atual: " + cPrat.els["runner-feedback"].textContent);

  const cDesc = novoContexto({
    respostaAttempts: payloadDe("desconhecida", null),
  });
  await cDesc.ctx.runnerCarregar();
  cDesc.els["runner-resposta"].value = "my answer";
  await cDesc.ctx.runnerEnviarResposta("my answer", "texto", null, false, "turno-desc");
  relatorio.textoDesconhecida = cDesc.els["runner-feedback"].textContent;
  assert.ok(cDesc.els["runner-feedback"].textContent.indexOf("evidência desconhecida") >= 0,
    "a `desconhecida` tem que manter o texto atual: " + cDesc.els["runner-feedback"].textContent);

  /* (1d) SEM `score` (o `null` do backend): o cliente nao afirma NEM
   * acerto NEM erro (a producao livre nao recebe nota). */
  const cSemScore = novoContexto({
    respostaAttempts: payloadDe("verificada", null),
  });
  await cSemScore.ctx.runnerCarregar();
  cSemScore.els["runner-resposta"].value = "amigo";
  await cSemScore.ctx.runnerEnviarResposta("amigo", "texto", null, false, "turno-sem-score");
  const textoSemScore = cSemScore.els["runner-feedback"].textContent;
  relatorio.textoSemScore = textoSemScore;
  assert.ok(textoSemScore.indexOf("Resposta certa") < 0,
    "sem `score` o cliente nao pode afirmar acerto: " + textoSemScore);
  assert.ok(textoSemScore.indexOf("errada") < 0,
    "sem `score` o cliente nao pode afirmar erro: " + textoSemScore);

  /* ---------- (2) o feedback SOBREVIVE ao reload do MESMO item -- */
  const cReload = novoContexto({
    respostaAttempts: payloadDe("verificada", 0.0, "amigo"),
  });
  await cReload.ctx.runnerCarregar();
  cReload.els["runner-resposta"].value = "tchau";
  await cReload.ctx.runnerEnviarResposta("tchau", "texto", null, false, "turno-reload");
  const antesDoReload = cReload.els["runner-feedback"].textContent;
  assert.ok(antesDoReload.length > 0, "o feedback tem que existir antes do reload");
  /* O RELOAD (o `runnerCarregar()` de novo, o MESMO item ativo). */
  await cReload.ctx.runnerCarregar();
  const depoisDoReload = cReload.els["runner-feedback"].textContent;
  relatorio.depoisDoReload = depoisDoReload;
  assert.ok(depoisDoReload.length > 0,
    "o feedback do ultimo resultado tem que SOBREVIVER ao reload: " + depoisDoReload);
  assert.strictEqual(depoisDoReload, antesDoReload,
    "o feedback do reload tem que ser o MESMO texto: " + depoisDoReload);

  /* ---------- (3) a TROCA de item APAGA o feedback antigo -------- */
  const cTroca = novoContexto({
    respostaAttempts: payloadDe("verificada", 0.0, "amigo"),
  });
  await cTroca.ctx.runnerCarregar();
  cTroca.els["runner-resposta"].value = "tchau";
  await cTroca.ctx.runnerEnviarResposta("tchau", "texto", null, false, "turno-troca");
  assert.ok(cTroca.els["runner-feedback"].textContent.length > 0,
    "o feedback tem que existir antes da troca de item");
  /* O ITEM MUCA (o `plan/current` devolve outro `item_ativo`). */
  cTroca.ctx.__setPlano(planoDe(itemDe("A1-U1-s1-i2", "occ-s2")));
  await cTroca.ctx.runnerCarregar();
  const depoisDaTroca = cTroca.els["runner-feedback"].textContent;
  relatorio.depoisDaTroca = depoisDaTroca;
  assert.strictEqual(depoisDaTroca, "",
    "o feedback do item ANTERIOR tem que sumir quando o item muda: " + depoisDaTroca);

  console.log("RELATORIO " + JSON.stringify(relatorio));
})().catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""


def test_runner_feedback_diz_a_verdade_e_sobrevive_ao_reload():
    """(d1) O feedback do runner diz a VERDADE e SOBREVIVE ao reload.

    Cobre os 4 criterios do reparo:
      1. o item ERRADO (`evidence_state='verificada'`, `score=0.0`)
         NAO produz "Resposta certa" — produz a mensagem de ERRO
         (que diz que a evidencia foi gravada COMO ERRADA e conta no
         denominador da bateria — regra 15);
      2. o item CERTO (`score=1.0`) produz a mensagem de acerto;
      3. o feedback SOBREVIVE ao reload do MESMO item;
      4. o feedback do item ANTERIOR some quando o ITEM MUDA.

    A `praticada`/`desconhecida` mantem os textos atuais (o canal do
    SRS — `srsFeedback` — nao e' tocado).
    """
    run = _rodar_harness(_HARNESS_RUNNER_JS)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "RELATORIO " in run.stdout, run.stdout
    linha = next(
        l for l in run.stdout.splitlines() if l.startswith("RELATORIO ")
    )
    relatorio = json.loads(linha[len("RELATORIO "):])
    # O texto do item ERRADO.
    assert "Resposta certa" not in relatorio["textoErro"], relatorio
    assert "errada" in relatorio["textoErro"], relatorio
    assert "denominador" in relatorio["textoErro"].lower(), relatorio
    # O texto do item CERTO.
    assert "Resposta certa" in relatorio["textoAcerto"], relatorio
    # O feedback sobrevive ao reload do MESMO item.
    assert relatorio["depoisDoReload"], relatorio
    assert relatorio["depoisDoReload"] == relatorio["textoErro"], relatorio
    # O feedback do item ANTERIOR some na troca de item.
    assert relatorio["depoisDaTroca"] == "", relatorio


def test_runner_limpar_nao_apaga_o_feedback_do_ultimo_resultado():
    """(d1) O `runnerLimpar()` NAO pode apagar o `#runner-feedback`.

    O `runnerLimpar()` roda no RELOAD do runner (o `runnerDesenharItem()`
    chama ele antes de desenhar). Se ele apagasse o `#runner-feedback`, o
    texto do ultimo resultado sumiria da tela — foi o segundo defeito
    do (d1) (o feedback vivia < 1 s na tela).

    O texto do feedback vive no estado do modulo (`runnerFeedback`) e e'
    RESTAURADO pelo `runnerAplicarFeedbackDoItem()` — o mesmo padrao do
    `srsFeedback` (o todo 14).

    Este teste e' o INVARIANTE ESTATICO: a lista de ids do
    `runnerLimpar()` nao pode conter "runner-feedback".
    """
    js = APP_JS.read_text(encoding="utf-8")
    inicio = js.index("function runnerLimpar(")
    fim = js.index("\n}\n", inicio)
    corpo = js[inicio:fim]
    assert '"runner-feedback"' not in corpo, (
        "o runnerLimpar() nao pode apagar o #runner-feedback (o feedback do "
        "ultimo resultado tem que sobreviver ao reload): " + corpo
    )
    # E o estado do modulo existe (o padrao do `srsFeedback`).
    assert "var runnerFeedback" in js, js[:200]
    assert "runnerFeedback" in js


# ---------------------------------------------------------------------------
# O HARNESS da HOME (o `app.js` de verdade + um DOM falso)
# ---------------------------------------------------------------------------

_HARNESS_HOME_JS = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const APP_JS = process.argv[2];
const src = fs.readFileSync(APP_JS, "utf8");

function makeEl(id) {
  const el = {
    id: id, value: "", textContent: "", innerText: "", className: "",
    attrs: {}, _classes: new Set(), _children: [], listeners: {},
    setAttribute: function (k, v) { this.attrs[k] = v; },
    removeAttribute: function (k) { delete this.attrs[k]; },
    getAttribute: function (k) { return this.attrs[k] || null; },
    addEventListener: function (ev, fn) { this.listeners[ev] = fn; },
    appendChild: function (c) { this._children.push(c); return c; },
    querySelector: function () { return null; },
    querySelectorAll: function () { return []; },
    childNodes: [], focus: function () {}, scrollIntoView: function () {},
  };
  el.classList = {
    add: function (c) { el._classes.add(c); },
    remove: function (c) { el._classes.delete(c); },
    contains: function (c) { return el._classes.has(c); },
    toggle: function (c, force) {
      const on = force === undefined ? !el._classes.has(c) : !!force;
      if (on) el._classes.add(c); else el._classes.delete(c);
      return on;
    },
  };
  return el;
}

/* O DOM da HOME (os ids do `index.html`). */
function novoContexto(cfg) {
  const config = cfg || {};
  const els = {};
  [
    "home-saudacao", "home-erro", "home-retry-btn",
    "home-recomendado-texto", "home-plano-motivo", "home-plano-can-do",
    "home-plano-razoes", "home-palavras-vencidas", "home-recomendado-link",
    "home-plano-erro", "home-plano-retry-btn", "home-plano-completo",
    "home-ultima-sessao-cartao", "home-ultima-sessao-texto",
    "home-ultima-sessao-link", "home-nivel", "home-streak",
    "btn-sair",
  ].forEach(function (id) { els[id] = makeEl(id); });
  els["home-retry-btn"]._classes.add("oculto");
  els["home-plano-retry-btn"]._classes.add("oculto");
  els["home-ultima-sessao-cartao"]._classes.add("oculto");

  const redirecionado = [];
  /* As respostas do servidor (por caminho). */
  const rotas = config.rotas || {};

  const ctx = {
    console: console,
    document: {
      readyState: "loading",
      addEventListener: function () {},
      getElementById: function (id) { return els[id] || null; },
      createElement: function (tag) { return makeEl(tag); },
      querySelectorAll: function () { return []; },
      activeElement: null,
    },
    window: {
      location: {
        hash: "", search: "",
        get href() { return redirecionado.length ? redirecionado[redirecionado.length - 1] : ""; },
        set href(v) { redirecionado.push(v); },
      },
      localStorage: null, isSecureContext: false,
      addEventListener: function () {},
    },
    navigator: {},
    setTimeout: setTimeout, clearTimeout: clearTimeout,
    setInterval: setInterval, clearInterval: clearInterval,
    fetch: function (caminho, opts) {
      const opcoes = opts || {};
      const url = String(caminho);
      if (Object.prototype.hasOwnProperty.call(rotas, url)) {
        const r = rotas[url];
        return Promise.resolve({
          ok: false, status: r.status,
          type: r.type || "basic",
          json: function () { return Promise.resolve(r.corpo); },
        });
      }
      /* O `redirect: "manual"` da sondagem da sessao. */
      if (url === "/plano" && opcoes.redirect === "manual") {
        const s = config.sessaoNoServidor;
        if (s === "existe") {
          return Promise.resolve({ok: true, status: 200, type: "basic", json: function () { return Promise.resolve({}); }});
        }
        return Promise.resolve({ok: false, status: 0, type: "opaqueredirect", json: function () { return Promise.resolve({}); }});
      }
      return Promise.resolve({
        ok: true, status: 200, type: "basic",
        json: function () { return Promise.resolve({}); },
      });
    },
  };
  vm.createContext(ctx);
  vm.runInContext(src, ctx);
  ctx.registrarServiceWorker = function () { return false; };
  ctx.__el = els;
  ctx.__redirecionado = redirecionado;
  return {ctx: ctx, els: els, redirecionado: redirecionado};
}

function textoDosSlots(els) {
  return [
    els["home-erro"].textContent,
    els["home-plano-erro"].textContent,
  ].join(" | ");
}

(async function () {
  const relatorio = {};

  /* ---------- (4a) o 401 na HOME: mensagem em pt-BR ----------- */
  /* O BOOT inteiro (`init()` -> `requireLogin()` -> `initHome()`):
   * o `/api/auth/me` responde 401 E as chamadas de DADOS tambem; a
   * sessao EXISTE no servidor (o 401 e' de outra natureza) -> a home
   * mostra a mensagem em pt-BR + o retry (sem redirecionar em
   * silencio). */
  const corpo401 = {detail: "Nao autenticado"};
  const c401 = novoContexto({
    sessaoNoServidor: "existe",
    rotas: {
      "/api/auth/me": {status: 401, corpo: corpo401},
      "/api/learning/profile": {status: 401, corpo: corpo401},
      "/api/progress": {status: 401, corpo: corpo401},
      "/api/sessions": {status: 401, corpo: corpo401},
      "/api/learning/plan/today": {status: 401, corpo: corpo401},
      "/api/learning/plan/current": {status: 401, corpo: corpo401},
    },
  });
  await c401.ctx.init();
  const texto401 = textoDosSlots(c401.els);
  relatorio.texto401 = texto401;
  relatorio.retry401 = !c401.els["home-retry-btn"].classList.contains("oculto");
  relatorio.redirecionado401 = c401.redirecionado.slice();
  /* A mensagem esta em PT-BR (o tradutor do repo traduziu o
   * `detail` do servidor). */
  assert.ok(texto401.length > 0,
    "o 401 na home tem que produzir uma mensagem: '" + texto401 + "'");
  assert.ok(!/\{\s*"(detail|message)"/.test(texto401),
    "a mensagem da home nao pode ser JSON cru: " + texto401);
  assert.ok(texto401.indexOf("entrar na sua conta") >= 0,
    "a mensagem da home tem que estar em pt-BR (traduzida): " + texto401);
  /* O retry fica visivel (a acao de repetir). */
  assert.ok(relatorio.retry401,
    "o 401 na home tem que oferecer a acao de retry");
  /* A home NAO jogou o aluno para o `/login` em silencio. */
  assert.strictEqual(relatorio.redirecionado401.length, 0,
    "a home nao pode redirecionar em silencio: " + JSON.stringify(relatorio.redirecionado401));

  /* ---------- (4b) o USUARIO SEM SESSAO vai para o `/login` ---- */
  /* A sessao NAO existe no servidor -> o redirecionamento para o
   * `/login` continua (o comportamento de sempre, nunca quebrado). */
  const cSem = novoContexto({
    sessaoNoServidor: "nao-existe",
    rotas: {
      "/api/auth/me": {status: 401, corpo: corpo401},
    },
  });
  await cSem.ctx.init();
  relatorio.redirecionadoSemSessao = cSem.redirecionado.slice();
  assert.ok(cSem.redirecionado.indexOf("/login") >= 0,
    "o usuario SEM sessao tem que ir para o /login: " + JSON.stringify(cSem.redirecionado));

  /* ---------- (4c) as OUTRAS paginas continuam redirecionando --- */
  const cOutra = novoContexto({
    sessaoNoServidor: "existe",
    rotas: {
      "/api/auth/me": {status: 401, corpo: corpo401},
    },
  });
  await cOutra.ctx.requireLogin(false);
  relatorio.redirecionadoOutra = cOutra.redirecionado.slice();
  assert.ok(cOutra.redirecionado.indexOf("/login") >= 0,
    "as outras paginas continuam indo para o /login: " + JSON.stringify(cOutra.redirecionado));

  console.log("RELATORIO " + JSON.stringify(relatorio));
})().catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""


def test_home_401_mostra_mensagem_em_pt_br_sem_json_cru():
    """(k3) O 401 na HOME mostra mensagem em pt-BR (sem JSON cru).

    Tres criterios:
      1. com o `/api/auth/me` e as chamadas de DADOS respondendo 401
         (e a sessao EXISTINDO no servidor — o 401 e' de outra
         natureza), a home mostra a mensagem traduzida em `#home-erro`/
         `#home-plano-erro` e o botao de retry fica visivel — sem
         redirecionar em silencio e sem JSON cru;
      2. o USUARIO SEM SESSAO continua indo para o `/login` (o
         comportamento de sempre, nunca quebrado);
      3. as OUTRAS paginas continuam redirecionando para o `/login`.
    """
    run = _rodar_harness(_HARNESS_HOME_JS)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "RELATORIO " in run.stdout, run.stdout
    linha = next(
        l for l in run.stdout.splitlines() if l.startswith("RELATORIO ")
    )
    relatorio = json.loads(linha[len("RELATORIO "):])
    texto = relatorio["texto401"]
    assert texto.strip(), relatorio
    assert "entrar na sua conta" in texto, relatorio
    assert relatorio["retry401"] is True, relatorio
    assert relatorio["redirecionado401"] == [], relatorio
    assert "/login" in relatorio["redirecionadoSemSessao"], relatorio
    assert "/login" in relatorio["redirecionadoOutra"], relatorio


# ---------------------------------------------------------------------------
# O PAYLOAD REAL do `attempts/v2` (o backend de verdade)
# ---------------------------------------------------------------------------


def test_attempts_v2_real_devolve_o_score_e_o_evidence_state(client):
    """O shape do `attempts/v2` (o que o runner le) vem do BACKEND.

    Este teste fixa o CONTRATO que o runner consome: um item FECHADO
    ERRADO devolve `evidence_state='verificada'` com `score=0.0` (o
    `evidence_state` sozinho NAO diz se a resposta estava certa — e'
    exatamente o defeito (d1)), e um item CERTO devolve `score=1.0`.

    (O `answer_key` so vem para item FECHADO e so DEPOIS da
    avaliacao — regra 19.)
    """
    from app import curriculum, db

    resp = client.post("/api/auth/register", json={
        "nome": "Ana", "email": "ana-f3@example.com", "senha": "senha-forte-1",
    })
    assert resp.status_code == 201, resp.text
    user_id = resp.json()["id"]
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_learning (user_id, nivel, criado_em,"
                " atualizado_em, level_source, placement_taken_at)"
                " VALUES (?, 'A1', '2026-12-12T12:00:00+00:00',"
                " '2026-12-12T12:00:00+00:00', 'placement',"
                " '2026-12-12T12:00:00+00:00')",
                (int(user_id),),
            )
            conn.execute(
                "INSERT INTO user_prefs (user_id, goal) VALUES (?, 'trabalho')",
                (int(user_id),),
            )
    finally:
        conn.close()

    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post("/api/learning/plan/start", json={"plan_id": plano["plan_id"]})
    assert inicio.status_code == 200, inicio.text
    session_id = int(inicio.json()["session_id"])
    ativo = client.get("/api/learning/plan/current").json()["item_ativo"]
    item_id = str(ativo["item_id"])

    # A resposta CERTA do item (a chave curada do curriculo).
    item = curriculum.get_item(item_id)
    assert item is not None, item_id
    if item["item_type"] == "multiple_choice":
        certa = str(item["answer_key"])
    elif item["item_type"] == "keyword_set":
        certa = " ".join(str(k) for k in item["keywords"])
    else:
        certa = str(item["answer_key"])
    errada = "resposta-claramente-errada-xyz"

    # ---------- o item ERRADO ----------
    corpo = {
        "session_id": session_id,
        "occurrence_id": ativo["occurrence_id"],
        "item_id": item_id,
        "response": errada,
        "submission_id": "sub-errada-f3",
        "action": "texto",
    }
    resp_err = client.post("/api/learning/attempts/v2", json=corpo)
    assert resp_err.status_code == 200, resp_err.text
    dados_err = resp_err.json()
    # O CONTRATO que o runner consome: o `evidence_state` e' o mesmo
    # do acerto — quem diz "errada" e' o `score`.
    assert dados_err["evidence_state"] == "verificada", dados_err
    assert float(dados_err["score"]) < 1.0, dados_err
    assert "score" in dados_err, dados_err
    assert "unit_status" in dados_err, dados_err

    # ---------- o item CERTO (o reparo) ----------
    resp_certo = client.post("/api/learning/attempts/v2", json={
        "session_id": session_id,
        "occurrence_id": ativo["occurrence_id"],
        "item_id": item_id,
        "response": certa,
        "submission_id": "sub-certa-f3",
        "action": "texto",
        "repair": True,
    })
    assert resp_certo.status_code == 200, resp_certo.text
    dados_certo = resp_certo.json()
    assert dados_certo["evidence_state"] == "verificada", dados_certo
    assert float(dados_certo["score"]) >= 1.0, dados_certo
    # O gabarito so DEPOIS da resposta (regra 19) — e so para item
    # FECHADO.
    assert dados_certo.get("answer_key"), dados_certo
