"""Testes do Todo 9 (plano l.179-187): frontend PT-BR estatico.

- Paginas / /login /plano (e /progresso) servem 200 com HTML PT-BR para
  usuario logado; sem login, /plano (e /, /progresso) redireciona p/ login.
- Zero src/href externo nos estaticos (app/static): nenhum http:// ou
  https:// (a busca cobre tudo, inclusive comentarios — nao ha nenhum).
- node --check app/static/app.js + logica pura de confirmacao do STT e
  de autoplay executada de verdade com node (funcoes exportadas).
- Fluxo E2E (TestClient): register -> placement fixture -> chat texto
  (mock LLM) -> correction presente -> POST /api/tts/reply (engine fake
  escreve wav real) -> review de 1 vocab devido. Tudo 200.
"""

import importlib.util
import json
import math
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, curriculum, db, tts
from app.main import app

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "app" / "static"
CURRICULUM = json.loads((STATIC_DIR.parent / "curriculum.json").read_text(encoding="utf-8"))

# O instante CONGELADO do fluxo do ladder (o mesmo padrao do
# `tests/test_attempts_v2.py`): o `plan_date` e o `stale` ficam
# deterministicos.
T0 = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)


def _ladder_iso(momento: datetime) -> str:
    return momento.isoformat()

_mock_path = Path(__file__).resolve().parent / "mock_llm_server.py"
_spec = importlib.util.spec_from_file_location("mock_llm_server", _mock_path)
mock_llm_server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_llm_server)


class FakeKokoroEngine:
    """Mesma superficie do KokoroEngine: escreve wav real, sem pesos/GPU."""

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
    monkeypatch.setenv("LLM_WARMUP", "0")  # contagem do mock nao pode sofrer com warmup
    monkeypatch.setenv("TTS_CACHE_DIR", str(tmp_path / "tts-cache"))
    monkeypatch.delenv("TTS_ENABLED", raising=False)
    db.init_db()
    auth.reset_rate_limits()
    yield path
    auth.reset_rate_limits()


@pytest.fixture()
def mock_llm(tmp_path, monkeypatch):
    log_path = tmp_path / "mock_llm_last_request.json"
    server, base_url = mock_llm_server.start_mock_llm(
        mode="valid", log_path=str(log_path)
    )
    monkeypatch.setenv("LLM_BASE_URL", base_url)
    monkeypatch.setenv("TUTOR_MODEL", "mock-model")
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture()
def fake_tts(monkeypatch):
    fake = FakeKokoroEngine()
    monkeypatch.setattr(tts, "_engine", fake)
    return fake


@pytest.fixture()
def client(db_file, mock_llm, fake_tts):
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def cliente_ladder(db_file, mock_llm, fake_tts, monkeypatch):
    """O cliente do FLUXO DO LADDER com o relogio do servidor CONGELADO
    em `T0` (o `plan_date` e deterministico)."""
    import app.learning as learn

    monkeypatch.setattr(learn, "_relogio_do_servidor", lambda: T0)
    with TestClient(app) as c:
        yield c


def _register(client, email="ana@example.com", senha="senha-forte-1", nome="Ana"):
    resp = client.post(
        "/api/auth/register", json={"nome": nome, "email": email, "senha": senha}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _perfect_answers():
    answers = []
    for task in CURRICULUM["placement"]:
        if task["kind"] == "choice":
            answers.append({"id": task["id"], "value": task["answer"]})
        elif task["id"] == "p7":
            answers.append(
                {"id": task["id"], "value": "Yesterday I went to school and was happy."}
            )
        else:
            answers.append(
                {"id": task["id"], "value": "Although it is hard, I learn English because it is useful."}
            )
    return answers


# --------------------------------------------------------------- paginas


def test_login_page_serves_200_ptbr_without_login(client):
    resp = client.get("/login")
    assert resp.status_code == 200, resp.text
    html = resp.text
    assert 'lang="pt-BR"' in html
    assert 'name="viewport"' in html
    assert "Entrar" in html
    assert "Criar conta" in html
    assert "/static/app.js" in html


@pytest.mark.parametrize("path", ["/", "/conversa", "/onboarding", "/plano", "/progresso"])
def test_protected_pages_redirect_to_login_without_session(client, path):
    resp = client.get(path, follow_redirects=False)
    assert resp.status_code in (301, 302, 303, 307, 308), resp.text
    assert resp.headers["location"] == "/login"


@pytest.mark.parametrize(
    "path,markers",
    [
        ("/", ["Olá", "Conversar com a tutora", "home-saudacao", "nav-inferior",
               "O que faço agora"]),
        ("/conversa", ["Conversa com a Mia", "Gravar", "transcript-box", "Confirmo o texto acima",
               "Ouvir tutor automaticamente", "autoplay-toggle"]),
        ("/onboarding", ["Eu sou a Mia", "Permitir microfone", "Começar a conversar",
               "Fazer teste rápido", "Escolher nível provisório"]),
        ("/plano", ["Meu plano", "Fazer teste de nível", "Trilha de unidades",
                    "Unidade atual", "Começar unidade",
                    "Estudar vocabulário de hoje", "progresso-lista"]),
        ("/progresso", ["Progresso", "Sequência de dias", "Correções recebidas"]),
    ],
)
def test_pages_serve_200_ptbr_when_logged_in(client, path, markers):
    _register(client)
    resp = client.get(path)
    assert resp.status_code == 200, resp.text
    html = resp.text
    assert 'lang="pt-BR"' in html
    assert 'name="viewport"' in html
    assert "Sair" in html
    for marker in markers:
        assert marker in html, f"{marker!r} ausente em {path}"


def test_static_assets_served(client):
    _register(client)
    for asset, marker in [("/static/app.js", "MediaRecorder"), ("/static/style.css", "44px")]:
        resp = client.get(asset)
        assert resp.status_code == 200, resp.text
        assert marker in resp.text


def test_r5_enviar_bloqueado_durante_fala_tem_feedback_visivel():
    """R5: clicar/Enter em Enviar com a tutora falando nao cai em silencio.

    O pill mostra o aviso de Interromper, o botao Enviar fica marcado como
    bloqueado durante a sintese/o audio e Interromper libera na hora (pill
    volta para Pronta). A trava de duplo envio continua intacta.
    """
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    for marcador in (
        "A tutora ainda está falando — toque em Interromper para falar agora.",
        "bloqueadoFala",
        "falaTutoraEmAndamento",
        "sincronizarBotaoEnviar",
        'setAttribute("aria-disabled"',
        "bloqueado-fala",
        "mostrarFeedbackFalaBloqueada",
        "avisarEnvioBloqueado()",
        "if (envioEmAndamento || falaTutoraEmAndamento)",
        "falaTutoraController.abort()",
        'definirPillEstado(tinhaFala ? "pronta" : "pausada")',
        'ev.key === "Enter"',
        # trava de duplo envio preservada (R5 nao enfraquece o guard):
        "if (btnEnviar) btnEnviar.disabled = true;",
    ):
        assert marcador in js, marcador
    assert "button.bloqueado-fala" in css


def test_r5_node_pill_bloqueado_fala_texto():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
assert.strictEqual(
  m.textoEstadoPill("bloqueadoFala"),
  "A tutora ainda está falando — toque em Interromper para falar agora."
);
assert.strictEqual(m.PILL_TEXTOS.bloqueadoFala, m.textoEstadoPill("bloqueadoFala"));
assert.strictEqual(m.textoEstadoPill("pronta"), "Pronta para ouvir");
console.log("NODE_R5_OK");
"""
    run = subprocess.run([node, "-e", script, app_js], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_R5_OK" in run.stdout


# ------------------------------------------------- zero externo / regras


def test_no_external_refs_in_static_files():
    # R1: localStorage guarda SO rascunho de texto, autoplay e sessao
    # selecionada (chaves tutora.* abaixo) — nunca token/credencial.
    chaves_permitidas = {
        "tutora.rascunhoMensagem.v1",
        "tutora.rascunhoTranscricao.v1",
        "tutora.autoplay.v1",
        "tutora.sessaoSelecionada.v1",
    }
    arquivos = sorted(STATIC_DIR.glob("*"))
    assert arquivos, "app/static vazio"
    for path in arquivos:
        if path.is_dir():
            continue
        conteudo = path.read_text(encoding="utf-8")
        assert "http://" not in conteudo, f"ref externa em {path.name}"
        assert "https://" not in conteudo, f"ref externa em {path.name}"
        assert "sessionStorage" not in conteudo, f"storage de sessao em {path.name}"
        import re

        for chave in re.findall(r'"(tutora\.[^"]+)"', conteudo):
            assert chave in chaves_permitidas, f"chave de storage nao permitida {chave} em {path.name}"
            assert "token" not in chave, f"token em storage em {path.name}"


def test_frontend_css_mobile_rules():
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert "min-height: 44px" in css
    assert "needs-confirmation" in css  # destaque amarelo da baixa confianca
    for nome in ("index.html", "conversa.html", "onboarding.html", "login.html", "plano.html", "progresso.html"):
        html = (STATIC_DIR / nome).read_text(encoding="utf-8")
        assert 'name="viewport"' in html, nome


def test_confirmation_and_stt_flow_present_in_js():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    for marker in [
        "MediaRecorder",
        '"/api/stt',
        "needs_confirmation",
        "transcript-confirm-btn",
        "canSendTranscript",
        "sttNeedsConfirmation",
        "/api/tts/reply",
        "/api/vocab/due",
        "/review",
        "/api/progress",
        "/api/learning/path",
        "/api/learning/placement",
        "/api/auth/logout",
        "/api/auth/me",
        "provider_api_available",
    ]:
        assert marker in js, f"marcador ausente no app.js: {marker}"


# --------------------------------------------------------- node (logica)


def test_node_check_and_pure_confirmation_logic():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    check = subprocess.run(
        [node, "--check", app_js], capture_output=True, text=True, timeout=60
    )
    assert check.returncode == 0, check.stderr + check.stdout

    script = """
const m = require(process.argv[1]);
const assert = require("assert");
// needs_confirmation=true BLOQUEIA o envio direto ate confirmar.
assert.strictEqual(m.sttNeedsConfirmation({confidence: 0.5, needs_confirmation: true}), true);
assert.strictEqual(m.canSendTranscript({transcript: "I go to school", confidence: 0.5, needs_confirmation: true, confirmed: false}), false);
assert.strictEqual(m.canSendTranscript({transcript: "I go to school", confidence: 0.5, needs_confirmation: true, confirmed: true}), true);
// >= 0.75: sem confirmacao extra, mas o envio continua sendo um clique
// explicito do aluno (a funcao so devolve a decisao; nao envia nada).
assert.strictEqual(m.sttNeedsConfirmation({confidence: 0.9, needs_confirmation: false}), false);
assert.strictEqual(m.sttNeedsConfirmation({confidence: 0.75, needs_confirmation: false}), false);
assert.strictEqual(m.canSendTranscript({transcript: "Hello", confidence: 0.9, needs_confirmation: false, confirmed: false}), true);
// texto vazio nunca envia.
assert.strictEqual(m.canSendTranscript({transcript: "   ", confidence: 0.99, confirmed: true}), false);
// autoplay R1: um estado so — ligado toca voz E texto; off nunca toca.
assert.strictEqual(m.shouldAutoplayTutor("voice", true), true);
assert.strictEqual(m.shouldAutoplayTutor("text", true), true);
assert.strictEqual(m.shouldAutoplayTutor("voice", false), false);
assert.strictEqual(m.shouldAutoplayTutor("text", false), false);
assert.strictEqual(m.shouldAutoplayTutor({source: "text", toggleOn: true}), true);
assert.strictEqual(m.autoplayDecisionText("text", true), "A tutora vai falar as respostas em voz alta.");
assert.strictEqual(m.autoplayDecisionText("voice", false), "A tutora responde só por texto. Toque no áudio para ouvir.");
console.log("NODE_PURE_OK");
"""
    run = subprocess.run(
        [node, "-e", script, app_js], capture_output=True, text=True, timeout=60
    )
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_PURE_OK" in run.stdout


def test_node_r1_draft_autoplay_and_session_helpers():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
function fakeStorage() {
  const d = {};
  return {
    getItem: (k) => (k in d ? d[k] : null),
    setItem: (k, v) => { d[k] = String(v); },
    removeItem: (k) => { delete d[k]; },
  };
}
const s = fakeStorage();
assert.strictEqual(m.salvarTextoArmazenado(s, m.RASCUNHO_MENSAGEM_CHAVE, "hello draft"), true);
assert.strictEqual(m.lerTextoArmazenado(s, m.RASCUNHO_MENSAGEM_CHAVE), "hello draft");
m.salvarTextoArmazenado(s, m.RASCUNHO_MENSAGEM_CHAVE, "   ");
assert.strictEqual(m.lerTextoArmazenado(s, m.RASCUNHO_MENSAGEM_CHAVE), "");
assert.strictEqual(m.lerAutoplayEm(s), true);
m.salvarAutoplayEm(s, false);
assert.strictEqual(m.lerAutoplayEm(s), false);
m.salvarAutoplayEm(s, true);
assert.strictEqual(m.lerAutoplayEm(s), true);
m.salvarTextoArmazenado(s, m.SESSAO_SELECIONADA_CHAVE, "17");
assert.strictEqual(m.lerSessaoSelecionadaEm(s), 17);
m.salvarTextoArmazenado(s, m.SESSAO_SELECIONADA_CHAVE, "");
assert.strictEqual(m.lerSessaoSelecionadaEm(s), null);
// Transcricao restaurada mantem a gate: baixa confianca exige confirmar.
m.salvarRascunhoTranscricaoEm(s, {transcript: "I go school", confidence: 0.5, needs_confirmation: true, confirmed: false});
const p = m.parseRascunhoTranscricao(m.lerTextoArmazenado(s, m.RASCUNHO_TRANSCRICAO_CHAVE));
assert.strictEqual(p.transcript, "I go school");
assert.strictEqual(p.needs_confirmation, true);
assert.strictEqual(m.canSendTranscript(p), false);
p.confirmed = true;
assert.strictEqual(m.canSendTranscript(p), true);
assert.deepStrictEqual(m.parseRascunhoTranscricao("plain text"),
  {transcript: "plain text", confidence: null, needs_confirmation: false, confirmed: false});
assert.strictEqual(m.parseRascunhoTranscricao(""), null);
console.log("NODE_R1_OK");
"""
    run = subprocess.run(
        [node, "-e", script, app_js], capture_output=True, text=True, timeout=60
    )
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_R1_OK" in run.stdout


def test_r1_no_jargon_and_plain_autoplay_copy():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    for nome in ("conversa.html", "plano.html", "progresso.html"):
        html = (STATIC_DIR / nome).read_text(encoding="utf-8")
        for jargao in ("decisão registrada", "turno de voz", "desligado após texto",
                       "desligado pelo botão"):
            assert jargao not in html, f"{jargao!r} em {nome}"
            assert jargao not in js, f"{jargao!r} no app.js"
    assert "A tutora vai falar as respostas em voz alta." in js
    assert "A tutora responde só por texto. Toque no áudio para ouvir." in js
    assert "A tutora vai falar as respostas em voz alta." in (
        STATIC_DIR / "conversa.html").read_text(encoding="utf-8")
    assert "autoplay-toggle" in js and ".addEventListener" in js


def test_r1_transcript_panel_hidden_and_chat_layout():
    import re

    html = (STATIC_DIR / "conversa.html").read_text(encoding="utf-8")
    painel = re.search(r'<section[^>]*id="painel-transcricao"[^>]*>', html)
    assert painel and "oculto" in painel.group(0), "painel deve nascer oculto"
    for marcador in ("chat-pendente", "chat-cancelar-btn", "chat-retry-btn",
                     "Tentar de novo", "Cancelar envio", "rascunho-aviso",
                     "gravacao-status"):
        assert marcador in html, marcador
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert "100dvh" in css
    assert "overflow-y: auto" in css
    assert "position: sticky" in css
    assert "safe-area-inset-bottom" in css
    assert "pulso-gravacao" in css
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    for marcador in ("AbortController", "chat-cancelar-btn", "chat-retry-btn",
                     "tentarEnviarMensagem", "Toque para ouvir a tutora",
                     "Pedindo permissão do microfone", "127.0.0.1:3100"):
        assert marcador in js, marcador


def test_r1_plano_progresso_loading_empty_error_states():
    plano = (STATIC_DIR / "plano.html").read_text(encoding="utf-8")
    progresso = (STATIC_DIR / "progresso.html").read_text(encoding="utf-8")
    for html in (plano, progresso):
        assert "Carregando..." in html
        assert ">—<" not in html and ">—</dd>" not in html
    assert "plano-retry-btn" in plano and "progresso-retry-btn" in plano
    assert "progresso-retry-btn" in progresso
    assert plano.count("Tentar de novo") >= 2
    assert progresso.count("Tentar de novo") >= 1
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    for marcador in ("renderProgressoCarregando", "renderPlanoCarregando",
                     "renderProgressoIndisponivel", "renderPlanoIndisponivel",
                     "Nenhuma unidade disponível neste nível ainda."):
        assert marcador in js, marcador


def test_r2_home_onboarding_placement_static_contracts():
    home = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    conversa = (STATIC_DIR / "conversa.html").read_text(encoding="utf-8")
    onboarding = (STATIC_DIR / "onboarding.html").read_text(encoding="utf-8")
    plano = (STATIC_DIR / "plano.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")

    # Home: saudacao, CTA principal, recomendado, nav inferior.
    # Todo 13 (6b): o bloco "O que faço agora" virou UM CTA do plano de
    # hoje — os dois rotulos antigos ("Revisar frases de hoje" / "Fazer
    # uma conversa curta") foram REMOVIDOS (nao renomeados) e o que a
    # home expoe agora e o CTA do plano (o id a preservar + o titulo do
    # plano + o can-do alvo).
    for marcador in ("home-saudacao", "Conversar com a tutora", "home-recomendado-link",
                     "Sessão de hoje", "Continue de onde parou", "nav-inferior"):
        assert marcador in home or marcador in js, marcador
    assert "Revisar frases de hoje" not in home and "Revisar frases de hoje" not in js
    assert "Fazer uma conversa curta" not in home and "Fazer uma conversa curta" not in js
    assert "Objetivo de hoje" in js
    # Chat saiu da home p/ /conversa com o nome da tutora.
    assert "Conversa com a Mia" in conversa
    assert "chat-messages" in conversa and "chat-messages" not in home
    # Onboarding: campos saneados, microfone, nivel provisorio/teste/skip.
    for marcador in ("Eu sou a Mia, sua tutora", "praticar falando inglês",
                     'value="viagem"', 'value="morar-fora"', 'value="nunca_estudei"',
                     'value="consigo_conversar"', "Muito apoio em português",
                     "Pouco apoio em português", "Fazer teste rápido",
                     "estimativa, você pode mudar depois", "Permitir microfone",
                     "Começar a conversar", "Pular por enquanto"):
        assert marcador in onboarding, marcador
    # Placement: placeholder vazio+disabled (nada pre-marcado), contador,
    # resultado com estimativa e ajuste manual.
    for marcador in ("Escolha uma alternativa", 'placeholder.value = ""',
                     "placeholder.disabled = true", "placeholder.selected = true",
                     "Faltam ", "placement-contador", "Sua estimativa de nível: ",
                     "pontuação ", " de ", "Ajustar manualmente",
                     "Você pode refazer quando quiser", "campo-incompleto"):
        assert marcador in js or marcador in plano, marcador
    assert ".campo-incompleto" in css or ".incompleto" in css
    # Nivel por origem e unidade pendente (chave literal da spec R2).
    for marcador in ("Nível atual: ", "Nível estimado: ", "(teste)",
                     "(escolhido por você)", "Nível ainda não definido",
                     "inglesia.pendingUnit", "lesson_unit_id",
                     "Começar unidade", "Continuar unidade"):
        assert marcador in js or marcador in plano, marcador
    # Redirects R2 no cliente.
    assert 'window.location.href = "/onboarding"' in js
    assert "/api/learning/profile" in js and "/api/learning/onboarding" in js


def test_node_r2_pure_helpers():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
// Nivel nunca inventado: null fica null; rotulo segue a origem.
assert.strictEqual(m.pickProgress({}).nivel, null);
assert.strictEqual(m.pickProgress({nivel: "B1", vocab_due: 3}).due, 3);
assert.strictEqual(m.rotuloNivelPerfil(null), "Nível ainda não definido");
assert.strictEqual(m.rotuloNivelPerfil({nivel: null}), "Nível ainda não definido");
assert.strictEqual(
  m.rotuloNivelPerfil({nivel: "B1", level_source: "placement", placement_taken: true}),
  "Nível atual: B1 (teste)");
assert.strictEqual(
  m.rotuloNivelPerfil({nivel: "A2", level_source: "manual"}),
  "Nível estimado: A2 (escolhido por você)");
assert.strictEqual(
  m.rotuloNivelPerfil({nivel: "A1", level_source: "onboarding"}),
  "Nível estimado: A1 (escolhido por você)");
// Saudacao: display_name primeiro; senao prefixo do e-mail.
assert.strictEqual(m.primeiroNome("Ana Maria", "bia@exemplo.local"), "Ana");
assert.strictEqual(m.primeiroNome("", "bia.silva@exemplo.local"), "bia.silva");
assert.strictEqual(m.primeiroNome(null, null), "");
// Completeza do placement: choice vazia e written em branco faltam.
assert.deepStrictEqual(m.placementFaltantes(["is", "", "  ", "went"]), [1, 2]);
assert.strictEqual(m.placementCompleto(["is", "went"]), true);
assert.strictEqual(m.placementCompleto(["is", " "]), false);
assert.deepStrictEqual(
  m.placementFaltantes([{value: "is"}, {value: " "}]), [1]);
// Unidade pendente: roundtrip JSON {unit_id} + leitura tolerante.
function fakeStorage() {
  const d = {};
  return {
    getItem: (k) => (k in d ? d[k] : null),
    setItem: (k, v) => { d[k] = String(v); },
    removeItem: (k) => { delete d[k]; },
  };
}
const s = fakeStorage();
assert.strictEqual(m.salvarUnidadePendenteEm(s, "A1-U1"), true);
assert.deepStrictEqual(m.lerUnidadePendenteEm(s), {unit_id: "A1-U1"});
m.limparUnidadePendenteEm(s);
assert.strictEqual(m.lerUnidadePendenteEm(s), null);
console.log("NODE_R2_OK");
"""
    run = subprocess.run(
        [node, "-e", script, app_js], capture_output=True, text=True, timeout=60
    )
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_R2_OK" in run.stdout


# -------------------------------------------------------------- E2E HTTP


def test_e2e_register_placement_chat_tts_review_vocab(client):
    _register(client)

    # placement fixture perfeito -> nivel sobe (banda 7-8 = C1)
    resp = client.post("/api/learning/placement", json={"answers": _perfect_answers()})
    assert resp.status_code == 200, resp.text
    assert resp.json()["nivel"] in ("B2", "C1")

    # chat texto -> correction em PT + new_vocab gravado
    resp = client.post("/api/chat", json={"message_en": "I go yesterday to school"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["reply_en"]
    assert body["correction"] is not None
    assert "went" in body["correction"]["corrected"]
    assert body["correction"]["explanation_pt"]

    # TTS composto usado pelos botoes play EN/PT do cartao de correcao
    resp = client.post(
        "/api/tts/reply",
        json={
            "reply_en": body["correction"]["corrected"],
            "explanation_pt": body["correction"]["explanation_pt"],
        },
    )
    assert resp.status_code == 200, resp.text
    tts_body = resp.json()
    assert tts_body["en_audio_url"] and tts_body["en_audio_url"].endswith(".wav")
    assert tts_body["pt_audio_url"] and tts_body["pt_audio_url"].endswith(".wav")
    audio = client.get(tts_body["en_audio_url"])
    assert audio.status_code == 200 and audio.content[:4] == b"RIFF"

    # SRS: new_vocab do chat entra na fila de hoje; review grade 4 = 200
    due = client.get("/api/vocab/due")
    assert due.status_code == 200, due.text
    fila = due.json()
    assert fila, "esperava vocab vencido apos o chat"
    alvo = next((v for v in fila if v["en"] == "went"), fila[0])
    review = client.post(f"/api/vocab/{alvo['id']}/review", json={"grade": 4})
    assert review.status_code == 200, review.text
    assert review.json()["repetitions"] >= 1

    # progresso/plano consumidos pelas paginas
    assert client.get("/api/progress").status_code == 200
    assert client.get("/api/learning/path").status_code == 200
    assert client.get("/api/stt/config").status_code == 200


def test_pages_still_200_after_e2e_flow(client):
    _register(client)
    client.post("/api/learning/placement", json={"answers": _perfect_answers()})
    for path in ("/", "/login", "/conversa", "/onboarding", "/plano"):
        assert client.get(path).status_code == 200, path


# ------------------------------------------------- todo 18: fonte unica + gloss


def test_todo18_js_nao_duplica_as_tarefas_do_placement():
    """(a) O array duplicado `PLACEMENT_TASKS` saiu do app.js.

    A fonte UNICA das 8 tarefas e a API
    (`GET /api/learning/placement/tasks`); o JS nao embute mais
    enunciado/opcao — o que elimina o drift de CONTEUDO com o
    `curriculum.json`.
    """
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "PLACEMENT_TASKS" not in js
    # E o consume a API (nao uma lista local).
    assert "/api/learning/placement/tasks" in js
    assert "carregarTarefasPlacement" in js
    assert "placementTarefas" in js


def test_todo18_api_de_tarefas_devolve_8_itens_com_gloss_e_sem_gabarito(client):
    """(b) A API devolve as 8 tarefas, SEM gabarito, COM gloss PT-BR."""
    _register(client)
    resp = client.get("/api/learning/placement/tasks")
    assert resp.status_code == 200, resp.text
    tarefas = resp.json()
    assert len(tarefas) == 8
    assert [t["id"] for t in tarefas] == [f"p{i}" for i in range(1, 9)]
    for t in tarefas:
        # Sem gabarito no payload publico (regra 19).
        assert "answer" not in t
        assert "keywords" not in t
        # Gloss PT-BR presente, nao vazio.
        assert t["gloss_pt"].strip(), t
        assert t["prompt_en"].strip(), t
        if t["kind"] == "choice":
            assert t["options"], t
        else:
            assert "options" not in t, t


def test_todo18_gloss_explica_o_pedido_sem_revelar_a_resposta(client):
    """(b) O gloss explica O QUE SE PEDE — nunca entrega a resposta.

    Regra 19: nada de traducao curada revelada antes da resposta. O
    gloss nao pode conter a alternativa correta nem a palavra-chave da
    resposta da tarefa correspondente.
    """
    _register(client)
    tarefas = client.get("/api/learning/placement/tasks").json()
    gabarito = {t["id"]: t for t in CURRICULUM["placement"]}

    def contem_palavra(texto, palavra):
        """A palavra aparece como PALAVRA INTEIRA (nao como substring)."""
        return re.search(r"(?<!\w)" + re.escape(palavra.casefold()) + r"(?!\w)", texto) is not None

    for t in tarefas:
        gloss = t["gloss_pt"].casefold()
        task = gabarito[t["id"]]
        if task["kind"] == "choice":
            # A alternativa CORRETA nao pode estar no gloss (e nem as
            # erradas: o gloss explica o comando, nao as opcoes).
            for op in task["options"]:
                assert not contem_palavra(gloss, op), (t["id"], op, t["gloss_pt"])
        # Nenhuma keyword do gabarito escrito e revelada.
        for kw in task.get("keywords") or []:
            assert not contem_palavra(gloss, kw), (t["id"], kw, t["gloss_pt"])


def test_todo18_gloss_renderiza_um_por_tarefa_no_formulario(client):
    """(b) O JS renderiza UM gloss por tarefa (marcado no DOM)."""
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "gloss_pt" in js
    assert "data-gloss-task-id" in js
    assert 'className = "aviso gloss-pt"' in js


def test_todo18_payload_do_placement_continua_sendo_id_value(client):
    """O cliente envia {id, value} e o servidor pontua por id."""
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "return { id: task.id, value: campo ? campo.value : \"\" };" in js
    _register(client)
    # Respostas fora de ordem (por id, nao por indice) pontuam igual.
    answers = list(reversed(_perfect_answers()))
    resp = client.post("/api/learning/placement", json={"answers": answers})
    assert resp.status_code == 200, resp.text
    assert resp.json()["score"] == 8
    # Faltando uma -> 400 com a contagem (o servidor barra).
    parcial = _perfect_answers()[:-1]
    resp = client.post("/api/learning/placement", json={"answers": parcial})
    assert resp.status_code == 400, resp.text


def test_todo18_sem_tarefas_nao_chama_o_backend_de_placement():
    """Sem as tarefas da API, o cliente NAO chama o POST de placement.

    O servidor barraria com 400 "faltam N perguntas"; o cliente mostra o
    erro de carga e nao faz a chamada (sem payload vazio).
    """
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("async function enviarPlacement(")
    # A janela vai ate o FIM da funcao (nao um tamanho fixo): assim a
    # ordem guard -> POST continua sendo verificada, por mais que o
    # corpo da funcao mude de tamanho.
    bloco = js[inicio:js.index("\n}\n", inicio)]
    assert "if (!tarefas || tarefas.length === 0)" in bloco
    # O POST vem DEPOIS do guard.
    assert bloco.index("tarefas.length === 0") < bloco.index(
        '"/api/learning/placement"'
    )


# ------------------------------- todo 18 (polimento): D1 — envio sem rede


_D1_HARNESS_JS = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const APP_JS = process.argv[2];
const CURRICULUM = process.argv[3];
const src = fs.readFileSync(APP_JS, "utf8");
const cur = JSON.parse(fs.readFileSync(CURRICULUM, "utf8"));
const TAREFAS = cur.placement.map(function (t) {
  return {
    id: t.id,
    kind: t.kind === "written" ? "written" : "choice",
    prompt_en: t.prompt_en,
    gloss_pt: "gloss de teste",
    options: t.options || [],
  };
});

function makeEl(id) {
  const el = {
    id: id,
    value: "",
    textContent: "",
    innerText: "",
    className: "",
    attrs: {},
    _classes: new Set(),
    setAttribute: function (k, v) { this.attrs[k] = v; },
    removeAttribute: function (k) { delete this.attrs[k]; },
    getAttribute: function (k) { return this.attrs[k]; },
    addEventListener: function () {},
    appendChild: function (c) { return c; },
    querySelector: function () { return null; },
    querySelectorAll: function () { return []; },
    childNodes: [],
    focus: function () {},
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

function novoContexto() {
  const els = {};
  TAREFAS.forEach(function (t) {
    const c = makeEl("placement-" + t.id);
    c.value = t.kind === "choice" ? t.options[0] : "I wrote a sentence in English";
    els[c.id] = c;
  });
  const form = makeEl("form-placement");
  /* O form ja esta montado na tela (o boot carregou as tarefas). */
  form.childNodes = [makeEl("montado")];
  els["form-placement"] = form;
  ["placement-resumo", "placement-contador", "placement-resultado-painel",
   "placement-resultado", "placement-explicacao", "placement-ajuste-nivel",
   "plano-erro", "progresso-erro"].forEach(function (id) {
    els[id] = makeEl(id);
  });

  const chamadas = [];
  const ctx = {
    console: console,
    document: {
      readyState: "loading",
      addEventListener: function () {},
      getElementById: function (id) { return els[id] || null; },
      createElement: function (tag) { return makeEl(tag); },
    },
    window: {
      location: { hash: "", search: "" },
      localStorage: null,
      isSecureContext: false,
      addEventListener: function () {},
    },
    navigator: {},
    setTimeout: setTimeout,
    clearTimeout: clearTimeout,
    setInterval: setInterval,
    clearInterval: clearInterval,
    fetch: function (caminho, opts) {
      const opcoes = opts || {};
      chamadas.push({
        url: String(caminho),
        method: opcoes.method || "GET",
        body: opcoes.body ? JSON.parse(opcoes.body) : null,
      });
      const url = String(caminho);
      if (url.indexOf("/api/learning/placement/tasks") >= 0) {
        /* Falha TRANSITORIA: a rede das tarefas esta indisponivel. */
        return Promise.resolve({
          ok: false, status: 500,
          json: function () { return Promise.resolve({ detail: "erro transitorio" }); },
        });
      }
      if (url.indexOf("/api/learning/placement") >= 0 && opcoes.method === "POST") {
        return Promise.resolve({
          ok: true, status: 200,
          json: function () { return Promise.resolve({ nivel: "A2", score: 8 }); },
        });
      }
      return Promise.resolve({
        ok: true, status: 200,
        json: function () { return Promise.resolve({}); },
      });
    },
  };
  vm.createContext(ctx);
  vm.runInContext(src, ctx);
  /* Silencia o recarregamento do plano/progresso/perfil apos o POST. */
  ctx.carregarPlano = async function () { return null; };
  ctx.carregarProgresso = async function () { return null; };
  ctx.carregarPerfil = async function () { return null; };
  return { ctx: ctx, els: els, chamadas: chamadas };
}

function postsDe(c) {
  return c.chamadas.filter(function (x) {
    return x.method === "POST" && x.url.indexOf("/api/learning/placement") >= 0;
  });
}

function getsDeTarefas(c) {
  return c.chamadas.filter(function (x) {
    return x.url.indexOf("/api/learning/placement/tasks") >= 0;
  });
}

(async function () {
  /* --- (D1) tarefas JA em memoria: o envio NAO depende da rede --- */
  const c = novoContexto();
  c.ctx.placementTarefas = TAREFAS;
  await c.ctx.enviarPlacement();

  const gets = getsDeTarefas(c);
  assert.strictEqual(gets.length, 0,
    "enviarPlacement nao pode buscar as tarefas de novo (D1): " + JSON.stringify(gets));

  const posts = postsDe(c);
  assert.strictEqual(posts.length, 1,
    "o POST de placement tem que acontecer: " + JSON.stringify(posts));

  const answers = posts[0].body.answers;
  assert.strictEqual(answers.length, 8, JSON.stringify(answers));
  assert.deepStrictEqual(answers.map(function (a) { return a.id; }),
    TAREFAS.map(function (t) { return t.id; }));
  answers.forEach(function (a) {
    assert.deepStrictEqual(Object.keys(a).sort(), ["id", "value"], JSON.stringify(a));
    assert.ok(String(a.value).trim(), JSON.stringify(a));
  });
  assert.strictEqual(c.els["placement-resumo"].textContent, "",
    "nao pode sobrar erro de carga: " + c.els["placement-resumo"].textContent);

  /* --- guarda: sem tarefas em memoria NAO ha POST (nem payload vazio) --- */
  const c2 = novoContexto();
  c2.ctx.placementTarefas = [];
  await c2.ctx.enviarPlacement();
  assert.strictEqual(postsDe(c2).length, 0, "sem tarefas nao pode haver POST");
  assert.ok(/Não foi possível carregar/.test(c2.els["placement-resumo"].textContent),
    "tem que avisar em pt-BR: " + c2.els["placement-resumo"].textContent);

  console.log("NODE_D1_OK");
})().catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""


def test_todo18_envio_do_placement_usa_as_tarefas_em_memoria_sem_refetch():
    """(D1) `enviarPlacement()` NAO pode depender de uma nova ida a rede.

    Regressao introduzida no todo 18: o envio re-buscava as tarefas
    INCONDICIONALMENTE, e uma falha transitoria da API abortava o envio
    mesmo com o formulario preenchido (o POST nem acontecia).

    Aqui o app.js roda de verdade em node (vm) com um DOM e um `fetch`
    falsos: a API das tarefas responde 500 (rede indisponivel), mas as
    tarefas JA estao em memoria (carregadas no boot). O esperado e:
    ZERO GET de tarefas no envio, o POST acontecendo com o payload
    `[{id, value}]` das 8 tarefas, e a guarda de "tarefas vazias"
    barrando o POST quando nao ha nada carregado.
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    with tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / "harness.js"
        harness.write_text(_D1_HARNESS_JS, encoding="utf-8")
        run = subprocess.run(
            [
                node,
                str(harness),
                str(STATIC_DIR / "app.js"),
                str(STATIC_DIR.parent / "curriculum.json"),
            ],
            capture_output=True, text=True, timeout=60,
        )
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_D1_OK" in run.stdout


def test_todo18_envio_do_placement_nao_tem_codigo_morto_de_carregamento():
    """(D2) Nenhuma variavel escrita-e-nunca-lida no caminho do placement.

    O item (f) do briefing e' "remover codigo morto"; o proprio todo 18
    nao pode introduzir nenhum (`placementCarregou` era escrita e nunca
    lida).
    """
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "placementCarregou" not in js
    # `placementCarregando` continua sendo lido (guard do loader).
    assert js.count("placementCarregando") >= 3


# ------------------------------------------------- todo 18: autoplay na voz


def test_todo18_voz_continua_consulta_o_toggle_de_autoplay():
    """(c) A voz continua passa pelo gate do `#autoplay-toggle`.

    Com o autoplay OFF, `falarPayloadVoz` NAO chama `/api/tts/reply`
    (o `tocarTutor` faz a sintese); com ON, o comportamento antigo
    (fala automatica) e' preservado.
    """
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    # O gate existe dentro de `falarPayloadVoz`.
    inicio = js.index("async function falarPayloadVoz(")
    bloco = js[inicio:inicio + 1400]
    assert "registrarDecisaoAutoplay" in bloco
    assert "tocarTutor" in bloco
    # O gate vem ANTES do `tocarTutor` (autoplay OFF nao sintetiza).
    assert bloco.index("registrarDecisaoAutoplay") < bloco.index("tocarTutor")
    # E o `tocarTutor` faz a chamada de TTS.
    assert "/api/tts/reply" in js


def test_todo18_botao_de_ouvir_continua_disponivel_com_autoplay_off():
    """(c) O clique EXPLICITO de ouvir continua disponivel (o gate so
    muda o automatico)."""
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert '"▶ Ouvir tutora"' in js
    assert "avisarToqueParaOuvir" in js


# ------------------------------------------------- todo 18: hashes do boot


def test_todo18_trata_os_hashes_de_placement_revisao_e_pratica():
    """(d) O boot trata #placement, #revisao e #pratica."""
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "function hashDoBoot(" in js
    assert 'hash.indexOf("placement") >= 0' in js
    assert 'hash.indexOf("revisao") >= 0' in js
    assert 'hash.indexOf("pratica") >= 0' in js
    # #revisao abre o painel SRS (a API de vencidas e' chamada).
    assert "await carregarSrs();" in js
    # #pratica abre a pratica (as frases sao carregadas).
    assert "await carregarFrases();" in js


def test_todo18_hash_revisao_e_pratica_abrem_o_painel_certo(client):
    """(d)/(6) A API que o painel SRS usa responde e a de frases tambem.

    O `GET /api/vocab/due` (usado por `#revisao`) e o
    `GET /api/learning/phrases` (usado por `#pratica`) respondem 200 —
    o hash so nao consegue abrir um painel vazio por erro de rota.
    """
    _register(client)
    assert client.get("/api/vocab/due").status_code == 200
    assert client.get("/api/learning/phrases").status_code == 200


# ------------------------------------------------- todo 18: service worker


def test_todo18_service_worker_nao_cacheia_api_e_tem_versao_nova():
    """(g)/(10) `CACHE_NAME` com versao nova e o CacheStorage NUNCA
    recebe resposta de `/api/`."""
    sw = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")
    assert re.search(r'CACHE_NAME = "mia-shell-v\d+"', sw)
    assert 'CACHE_NAME = "mia-shell-v2"' in sw
    # Guarda anti-/api/ (o fetch handler NAO intercepta API).
    assert 'url.pathname.indexOf("/api/") === 0' in sw
    # O precache NUNCA tem /api/.
    precache = sw.split("PRECACHE = [")[1].split("]")[0]
    assert "/api/" not in precache


def test_todo18_manifest_continua_valido_e_sem_mudanca_de_escopo():
    """O bump do SW nao mexeu no manifest (identidade do PWA)."""
    manifest = json.loads(
        (STATIC_DIR / "manifest.webmanifest").read_text(encoding="utf-8")
    )
    assert manifest["name"] == "Inglês com a Mia"
    assert manifest["lang"] == "pt-BR"
    assert manifest["start_url"] == "/"
    assert manifest["scope"] == "/"
    assert manifest["display"] == "standalone"
    assert manifest["theme_color"] == "#1f3a5f"
    assert len(manifest["icons"]) >= 3
# ---------------------------------------------------------------------------
# Todo 13 — o CTA PRIMARIO do plano de hoje na home
# ---------------------------------------------------------------------------

PLANO_HOJE_MOCK = {
    "plan_id": "plano-de-teste-123",
    "plan_date": "2026-12-15",
    "meta_dia_min": 15,
    "meta_efetiva": 15,
    "total_min": 15,
    "reason": "hoje: 3 palavras para revisar; mínimo do dia: 9 min",
    "unidade_alvo": "A1-U1",
    "itens": [
        {
            "kind": "repeat",
            "item_id": "A1-U1-s3-1",
            "unit_id": "A1-U1",
            "step_id": "A1-U1-s3",
            "reason": "repetir: Cumprimentar pessoas e me apresentar em inglês",
            "can_do": "Cumprimentar pessoas e me apresentar em inglês",
        },
        {
            "kind": "new",
            "item_id": "A1-U1-s1-1",
            "unit_id": "A1-U1",
            "step_id": "A1-U1-s1",
            "reason": "nova: viagem",
            "can_do": "Cumprimentar pessoas e me apresentar em inglês",
        },
        {
            "kind": "srs",
            "item_id": 42,
            "unit_id": "A1-U1",
            "step_id": "srs",
            "reason": "revisar: palavra vencida",
        },
    ],
}


def test_home_cta_expoe_o_id_do_cta_e_os_marcadores_do_plano():
    """O CTA e UNICO e a home expoe os marcadores do plano de hoje."""
    home = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert 'id="home-recomendado-link"' in home
    assert home.count('id="home-recomendado-link"') == 1
    assert 'id="home-recomendado-texto"' in home
    assert 'id="home-plano-retry-btn"' in home
    # O titulo do bloco continua INTACTO ("O que faço agora" e exigido
    # pelo teste de paginas — todo 13 (a2)).
    assert '<h2 id="titulo-recomendado">O que hago agora</h2>' not in home
    assert '<h2 id="titulo-recomendado">O que faço agora</h2>' in home
    # A link para o plano completo mantem o hash de retorno (todo 13 (c)).
    assert 'id="home-plano-completo"' in home
    assert "/plano#" in home


def test_home_cta_um_unico_cta_e_sem_os_dois_ramos_antigos():
    """Nao sobrou nenhum dos DOIS ramos antigos (removidos, nao renomeados)."""
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    home = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for arquivo, texto in (("app.js", js), ("index.html", home)):
        for rotulo in ("Revisar frases de hoje", "Fazer uma conversa curta",
                       "frases para revisar"):
            assert rotulo not in texto, f"{rotulo!r} ainda em {arquivo}"
    # O "frases" (plural) nao aparece como rotulo de contagem do SRS.
    assert "para revisar hoje" not in js
    # A contagem de palavras vencidas tem lugar PROPRIO (rotulo correto).
    assert 'id="home-palavras-vencidas"' in home
    assert "rotuloPalavrasVencidas(due)" in js
    assert 'campo(["vocab_due", "due"], 0)' in js  # o dado e `vocab_due`


def test_home_cta_consome_as_apis_do_plano_e_nao_cria_rota_nova():
    """O CTA consome as APIs EXISTENTES (nenhuma rota nova no backend)."""
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert '"/api/learning/plan/today"' in js
    assert '"/api/learning/plan/current"' in js
    assert '"/api/learning/plan/start"' in js
    assert '"/api/learning/plan/finish"' not in js
    assert '"/api/learning/plan/skip"' not in js


def test_home_cta_texto_do_servidor_nao_inventado():
    """O texto do CTA vem do servidor: `reason`/`can_do`/meta sao lidos."""
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    for marcador in ("meta_dia_min", "meta_efetiva", "item.reason", "item.can_do",
                     '"/api/learning/plan/today"'):
        assert marcador in js, marcador


def test_home_cta_node_helpers_do_plano():
    """Os helpers puros do CTA (node, sem DOM)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
const plano = {
  plan_id: "p1", meta_dia_min: 15, meta_efetiva: 15, total_min: 15,
  reason: "hoje: 3 palavras para revisar",
  itens: [
    {kind: "repeat", reason: "repetir: apresentar-se", can_do: "Apresentar-se"},
    {kind: "new", reason: "nova: viagem", can_do: "Falar de viagem"},
    {kind: "srs", reason: "revisar: palavra vencida"},
  ],
};
// Titulo do plano: a meta vem da API.
assert.strictEqual(m.tituloDoPlano(plano), "Sessão de hoje · ~15 min");
assert.strictEqual(m.tituloDoPlano({}), "Sessão de hoje");
assert.strictEqual(m.metaDoPlano(plano), 15);
assert.strictEqual(m.metaDoPlano(null), 0);
// Can-do ALVO: a tarefa `new` ganha; sem ela, a primeira com can-do.
assert.strictEqual(m.canDoDoPlano(plano), "Falar de viagem");
assert.strictEqual(m.canDoDoPlano({itens: [{kind: "srs"}]}), "");
// A RAZAO de cada item, sem retoque.
assert.deepStrictEqual(m.razoesDoPlano(plano), [
  "repetir: apresentar-se", "nova: viagem", "revisar: palavra vencida"]);
assert.deepStrictEqual(m.razoesDoPlano({itens: []}), []);
// Rótulo CORRETO da contagem: PALAVRAS, nunca FRASES.
assert.strictEqual(m.rotuloPalavrasVencidas(5), "5 palavras a revisar");
assert.strictEqual(m.rotuloPalavrasVencidas(1), "1 palavra a revisar");
assert.strictEqual(m.rotuloPalavrasVencidas(0), "Nenhuma palavra a revisar hoje.");
assert.ok(!m.rotuloPalavrasVencidas(5).includes("frase"));
// Sessao ATIVA (a que o CTA retoma): em_andamento e nao stale.
assert.ok(m.sessaoAtivaDoPlano({sessao: {status: "em_andamento", stale: false}}));
assert.strictEqual(m.sessaoAtivaDoPlano({sessao: {status: "em_andamento", stale: true}}), null);
assert.strictEqual(m.sessaoAtivaDoPlano({sessao: {status: "encerrada"}}), null);
assert.strictEqual(m.sessaoAtivaDoPlano({sessao: null}), null);
// O `reason` do 409 do servidor.
assert.strictEqual(
  m.motivoDoConflito({dados: {detail: {reason: "plano_desatualizado", message: "x"}}}),
  "plano_desatualizado");
assert.strictEqual(m.motivoDoConflito({dados: {detail: "texto"}}), "");
assert.strictEqual(m.motivoDoConflito(null), "");
// O detail do servidor vira texto legivel (nunca "[object Object]").
assert.strictEqual(
  m.textoDoDetalhe({reason: "plano_desatualizado", message: "o plano mudou"}),
  "o plano mudou (plano_desatualizado)");
assert.strictEqual(m.textoDoDetalhe("erro simples"), "erro simples");
console.log("NODE_HOME_CTA_OK");
"""
    run = subprocess.run(
        [node, "-e", script, app_js], capture_output=True, text=True, timeout=60
    )
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_HOME_CTA_OK" in run.stdout


def test_home_cta_rota_do_plano_responde_para_o_aluno(client):
    """O `plan/today` do servidor devolve meta, `reason` e `can_do` — o
    que o CTA da home mostra (fonte publica do plano)."""
    _register(client)
    resp = client.get("/api/learning/plan/today")
    assert resp.status_code == 200, resp.text
    plano = resp.json()
    assert plano["plan_id"]
    assert plano["meta_dia_min"] >= 1
    assert isinstance(plano["itens"], list)
    for item in plano["itens"]:
        assert "answer_key" not in item and "keywords" not in item
        if item.get("kind") == "new":
            assert item.get("can_do")
            assert item.get("reason")
    # A sessao do dia NAO existe ainda: o CTA tem de chamar o plan/start.
    atual = client.get("/api/learning/plan/current").json()
    assert atual["sessao"] is None


def test_home_cta_html_renderizado_nao_diz_frases_para_revisar(client):
    """(5) O HTML RENDERIZADO da home nunca diz "frases para revisar"."""
    _register(client)
    resp = client.get("/")
    assert resp.status_code == 200, resp.text
    html = resp.text
    assert "frases para revisar" not in html
    assert "Revisar frases de hoje" not in html
    assert "Fazer uma conversa curta" not in html


def test_home_cta_rotulo_da_contagem_de_palavras_vencidas():
    """(d) A contagem do SRS usa PALAVRAS (o dado e `vocab_due`)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
assert.strictEqual(m.rotuloPalavrasVencidas(5), "5 palavras a revisar");
assert.strictEqual(m.rotuloPalavrasVencidas(1), "1 palavra a revisar");
assert.strictEqual(m.rotuloPalavrasVencidas(0), "Nenhuma palavra a revisar hoje.");
for (const n of [0, 1, 2, 5, 17]) {
  assert.ok(!m.rotuloPalavrasVencidas(n).includes("frase"), "rotulo com 'frase'");
}
console.log("NODE_HOME_ROTULO_OK");
"""
    run = subprocess.run(
        [node, "-e", script, app_js], capture_output=True, text=True, timeout=60
    )
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_HOME_ROTULO_OK" in run.stdout


def test_home_cta_o_botao_nunca_fica_travado():
    """O CTA nao trava: um segundo clique nao duplica start e a falha
    reabilita o botao."""
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    # A trava de reentrada (um start por vez).
    assert "var ctaEmAndamento = false;" in js
    assert "if (ctaEmAndamento) return;" in js
    # A falha REABILITA o botao (o `finally` libera a trava).
    assert "finally {" in js
    assert "ctaEmAndamento = false;" in js
    # O estado "sem plano" NAO desabilita o botao para sempre.
    assert 'btn.textContent = "Sem plano para hoje"' not in js
    assert 'btn.textContent = "Tentar de novo"' in js


# ---------------------------------------------------------------------------
# Todo 13 — POLIMENTO pos-verificacao: D1 (detail lista), D2/D3 (estado
# "sem plano" coerente) e D5 (o 409 discrimina o motivo da retentativa).
# ---------------------------------------------------------------------------


def _node_home_cta(script: str, marcador: str = "NODE_HOME_CTA_OK"):
    """Roda um script node contra o app.js e exige o marcador de saida."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    run = subprocess.run(
        [node, "-e", _NODE_DOM_STUB + script, app_js],
        capture_output=True, text=True, timeout=60,
    )
    assert run.returncode == 0, run.stderr + run.stdout
    assert marcador in run.stdout


def test_home_cta_detalhe_lista_vira_motivo_legivel():
    """D1: o `detail` LISTA do FastAPI (422) vira texto legivel — nunca
    vazio e nunca "[object Object]"."""
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
// O 422 do FastAPI: `detail` e uma LISTA de `{loc, msg, type}`.
const lista422 = [{
  type: "less_than_equal", loc: ["body", "grade"], msg: "Input should be less than or equal to 5",
  input: 99, ctx: {ge: 0},
}];
const t = m.textoDoDetalhe(lista422);
assert.ok(t && t.trim().length > 0, "detail lista nao pode virar texto vazio");
assert.ok(!t.includes("[object Object]"), "detail lista nao pode virar [object Object]");
assert.ok(t.includes("Input should be less than or equal to 5"), "o `msg` aparece: " + t);
assert.ok(t.includes("grade"), "o campo (`loc`) aparece: " + t);
// Varias entradas: os `msg`s sao juntos.
const multi = [
  {loc: ["body", "a"], msg: "primeiro erro"},
  {loc: ["body", "b"], msg: "segundo erro"},
];
const tm = m.textoDoDetalhe(multi);
assert.ok(tm.includes("primeiro erro") && tm.includes("segundo erro"), "os msgs sao juntos: " + tm);
// Uma LISTA de STRINGS tambem vira texto.
assert.strictEqual(m.textoDoDetalhe(["erro um", "erro dois"]), "erro um; erro dois");
// Um objeto `{loc, msg}` (o 422 de um item so).
const um = m.textoDoDetalhe({loc: ["body", "grade"], msg: "valor invalido"});
assert.ok(um.includes("grade") && um.includes("valor invalido"), "objeto 422: " + um);
// O 409 do plano (objeto `{reason, message}`) continua igual.
assert.strictEqual(
  m.textoDoDetalhe({reason: "plano_desatualizado", message: "o plano mudou"}),
  "o plano mudou (plano_desatualizado)");
// A string simples continua igual.
assert.strictEqual(m.textoDoDetalhe("erro simples"), "erro simples");
// O `apiFetch` NUNCA devolve uma mensagem VAZIA (cai no status HTTP).
assert.strictEqual(m.textoDoErroHttp({detail: lista422}, 422),
  "grade: Input should be less than or equal to 5");
assert.strictEqual(m.textoDoErroHttp({}, 500), "HTTP 500");
assert.strictEqual(m.textoDoErroHttp({detail: []}, 500), "HTTP 500");
// NUNCA stack trace nem HTML bruto na tela.
assert.strictEqual(m.textoDoErroHttp({detail: "Traceback (most recent call last): File x"}, 500), "HTTP 500");
assert.ok(!m.textoDoErroHttp({detail: "<b>erro</b>"}, 500).includes("<b>"));
console.log("NODE_HOME_CTA_OK");
"""
    _node_home_cta(script)


def test_home_cta_todas_as_mensagens_da_ui_tem_motivo():
    """D1: NENHUMA mensagem da UI que embute `e.message` fica sem motivo
    (o `apiFetch` nunca lanca um erro de mensagem vazia)."""
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
// O `apiFetch` real: um 422 com `detail` LISTA -> a mensagem do erro
// tem de ter MOTIVO (o antigo regressao devolvia "").
global.fetch = async function (caminho, opcoes) {
  return {
    ok: false, status: 422,
    json: async () => ({detail: [
      {type: "less_than_equal", loc: ["body", "grade"],
       msg: "Input should be less than or equal to 5", input: 99},
    ]}),
  };
};
(async () => {
  let erro = null;
  try { await m.apiFetch("/api/vocab/1/review", {method: "POST"}); }
  catch (e) { erro = e; }
  assert.ok(erro, "o apiFetch lancou o erro");
  assert.ok(erro.message && erro.message.trim().length > 0,
    "a mensagem do erro nao pode ser vazia: " + JSON.stringify(erro.message));
  assert.ok(!erro.message.includes("[object Object]"),
    "a mensagem nao pode ser [object Object]");
  assert.ok(erro.message.includes("Input should be less than or equal to 5"),
    "a mensagem traz o motivo: " + erro.message);
  assert.strictEqual(erro.status, 422, "o `status` continua exposto");
  console.log("NODE_HOME_CTA_OK");
})();
"""
    _node_home_cta(script)


def test_home_cta_rotulo_coerente_com_o_estado():
    """D3: o rotulo exibido e SEMPRE o do estado atual — o de erro nao e
    sobrescrito pelo padrao, e o "sem plano" nao vira "Comecar a sessao"."""
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
// Estado "sem plano" (0 itens): o rotulo NAO promete iniciar uma sessao.
assert.strictEqual(m.rotuloDoCta("sem-plano", false), "Tentar de novo");
assert.strictEqual(m.rotuloDoCta("sem-plano", true), "Continuar a sessão de hoje");
// Estado normal: o rotulo do plano.
assert.strictEqual(m.rotuloDoCta("plano", false), "Começar a sessão de hoje");
assert.strictEqual(m.rotuloDoCta("plano", true), "Continuar a sessão de hoje");
// Estado de ERRO: o rotulo e o de erro (nunca o padrao sobrescreve).
assert.strictEqual(m.rotuloDoCta("erro", false), "Plano indisponível");
assert.strictEqual(m.rotuloDoCta("erro", true), "Plano indisponível");
assert.strictEqual(m.rotuloDoCta("erro-inicio", false), "Tentar de novo");
// O estado "sem plano" e reconhecido pelo plano (0 itens).
assert.strictEqual(m.temItensDoPlano({itens: []}), false);
assert.strictEqual(m.temItensDoPlano({itens: [{kind: "srs"}]}), true);
assert.strictEqual(m.temItensDoPlano(null), false);
console.log("NODE_HOME_CTA_OK");
"""
    _node_home_cta(script)


def test_home_cta_o_rotulo_assentado_e_o_do_estado():
    """D3: o ROTULO ASSENTADO na tela e o do estado atual — o
    `atualizarRotuloDoCta` nao pode sobrescrever o rotulo do estado
    "sem plano" (nem o de erro) pelo rotulo padrao."""
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
const PLANO_VAZIO = {
  plan_id: "plano-vazio", plan_date: "2026-12-15",
  meta_dia_min: 15, meta_efetiva: 15, total_min: 0,
  reason: "hoje: 0 palavras para revisar", unidade_alvo: "A1-U1",
  itens: [],
};
const PLANO_COM_ITENS = {
  plan_id: "plano-cheio", plan_date: "2026-12-15",
  meta_dia_min: 15, meta_efetiva: 15, total_min: 15,
  reason: "hoje: 3 palavras para revisar", unidade_alvo: "A1-U1",
  itens: [{kind: "new", item_id: "A1-U1-s1-1", unit_id: "A1-U1",
           step_id: "A1-U1-s1", reason: "nova: viagem",
           can_do: "Cumprimentar pessoas"}],
};
// O estado "sem plano": o rotulo assentado e o do estado.
m.renderPlanoNaHome(PLANO_VAZIO);
let rotulo = slots["home-recomendado-link"].textContent;
assert.ok(rotulo && rotulo.trim().length > 0, "o rotulo nao pode ser vazio");
assert.ok(!rotulo.includes("Começar a sessão de hoje"),
  "o estado 'sem plano' NAO pode anunciar 'Começar a sessão de hoje': " + rotulo);
assert.ok(!rotulo.includes("undefined") && !rotulo.includes("NaN"), rotulo);
// O `atualizarRotuloDoCta` (o que roda DEPOIS do render, quando a
// sessao aberta e consultada) NAO pode sobrescrever o rotulo.
m.atualizarRotuloDoCta();
rotulo = slots["home-recomendado-link"].textContent;
assert.ok(!rotulo.includes("Começar a sessão de hoje"),
  "o rotulo do estado 'sem plano' nao pode ser sobrescrito: " + rotulo);
// O estado NORMAL: o rotulo e o do plano.
m.renderPlanoNaHome(PLANO_COM_ITENS);
m.atualizarRotuloDoCta();
rotulo = slots["home-recomendado-link"].textContent;
assert.ok(rotulo.includes("Começar a sessão de hoje"),
  "o estado normal anuncia 'Começar a sessão de hoje': " + rotulo);
console.log("NODE_HOME_CTA_OK");
"""
    _node_home_cta(script, marcador="NODE_HOME_CTA_OK")


# O harness do 409: um `fetch` falso que conta as chamadas e devolve o
# 409 com o `reason` pedido. Serve para PROVAR que o cliente so
# retenta no `plano_desatualizado` (o `unidade_conflitante` NAO tem
# retentativa automatica — o briefing do todo 13).
_NODE_DOM_STUB = """
const slots = {};
function slot(id) {
  if (!slots[id]) slots[id] = {textContent: "", disabled: false,
    classList: {toggle: () => {}, add: () => {}, remove: () => {}},
    appendChild: () => {}};
  return slots[id];
}
global.document = {
  getElementById: (id) => slot(id),
  createElement: () => ({textContent: "", className: "", appendChild: () => {}}),
  querySelectorAll: () => [],
  /* "loading": o `init()` do app.js NAO roda (so o que o teste chama). */
  readyState: "loading",
  addEventListener: () => {},
};
global.window = {localStorage: null, location: {href: ""}};
"""

_HARNESS_409 = """
const m = require(process.argv[1]);
const assert = require("assert");
const REASON = process.argv[2];
const chamadas = {today: 0, start: 0};
global.fetch = async function (caminho, opcoes) {
  const metodo = (opcoes && opcoes.method) || "GET";
  if (caminho.endsWith("/plan/today")) {
    chamadas.today += 1;
    return {ok: true, status: 200, json: async () => ({
      plan_id: "plano-" + chamadas.today, plan_date: "2026-12-15",
      meta_dia_min: 15, meta_efetiva: 15, total_min: 15,
      reason: "hoje: 3 palavras para revisar", unidade_alvo: "A1-U1",
      itens: [{kind: "new", item_id: "A1-U1-s1-1", unit_id: "A1-U1",
               step_id: "A1-U1-s1", reason: "nova: viagem",
               can_do: "Cumprimentar pessoas"}],
    })};
  }
  if (caminho.endsWith("/plan/start")) {
    chamadas.start += 1;
    if (chamadas.start === 1) {
      return {ok: false, status: 409, json: async () => ({detail: {
        reason: REASON,
        message: "o servidor recusou: " + REASON,
      }})};
    }
    return {ok: true, status: 200, json: async () => ({
      session_id: 91, step_id: "A1-U1-s1", plan_id: "plano-novo",
      sessao: {session_id: 91, status: "em_andamento",
               unit_id: "A1-U1", step_id: "A1-U1-s1"},
      itens: [], item_ativo: {unit_id: "A1-U1", step_id: "A1-U1-s1"},
    })};
  }
  return {ok: true, status: 200, json: async () => ({})};
};
(async () => {
  const plano = await m.apiFetch("/api/learning/plan/today");
  let erro = null;
  let saida = null;
  try { saida = await m.iniciarPlanoDoDia(plano); }
  catch (e) { erro = e; }
  console.log("RESULTADO " + JSON.stringify({
    starts: chamadas.start, today: chamadas.today,
    erro: erro ? erro.message : null,
    erroStatus: erro ? erro.status : null,
    erroReason: erro ? m.motivoDoConflito(erro) : null,
    sessao: saida ? (saida.session_id || null) : null,
  }));
})();
"""


def _roda_harness_409(reason: str) -> dict:
    """Roda o harness node do 409 e devolve o resultado (JSON)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    run = subprocess.run(
        [node, "-e", _NODE_DOM_STUB + _HARNESS_409, app_js, reason],
        capture_output=True, text=True, timeout=60,
    )
    assert run.returncode == 0, run.stderr + run.stdout
    linha = next(
        (l for l in run.stdout.splitlines() if l.startswith("RESULTADO ")), None
    )
    assert linha, run.stdout
    return json.loads(linha[len("RESULTADO "):])


def test_home_cta_409_plano_desatualizado_retenta_uma_vez():
    """D5: o 409 `plano_desatualizado` RECARREGA o `today` e REFAZ o
    `plan/start` — 2 `plan/start` e 1 sessao."""
    resultado = _roda_harness_409("plano_desatualizado")
    assert resultado["starts"] == 2, resultado
    assert resultado["today"] == 2, resultado  # a carga + a recarga
    assert resultado["sessao"] == 91, resultado
    assert resultado["erro"] is None, resultado


def test_home_cta_409_unidade_conflitante_nao_retenta():
    """D5: o 409 `unidade_conflitante` NAO tem retentativa — 1
    `plan/start` e o `today` NAO recarregado."""
    resultado = _roda_harness_409("unidade_conflitante")
    assert resultado["starts"] == 1, resultado
    assert resultado["today"] == 1, resultado  # so a carga: sem recarga
    assert resultado["sessao"] is None, resultado
    assert resultado["erroStatus"] == 409, resultado
    assert resultado["erroReason"] == "unidade_conflitante", resultado
    assert resultado["erro"] and resultado["erro"].strip(), resultado


def test_home_cta_retentativa_so_no_motivo_certa():
    """D5: o cliente so retenta no motivo CERTO — a mutacao que faz o
    CTA retentar em QUALQUER 409 tem de FALHAR aqui."""
    resultado = _roda_harness_409("outro_motivo")
    assert resultado["starts"] == 1, resultado
    assert resultado["today"] == 1, resultado
    assert resultado["erroReason"] == "outro_motivo", resultado


def test_home_cta_estado_sem_plano_nao_chama_plan_start():
    """D2: no estado "sem plano" (0 itens) o CLIQUE do CTA NAO chama o
    `plan/start` — o `plan/start` responderia 409 `plano_desatualizado`
    cru — e o `today` e recarregado (a acao prometida pelo rotulo
    "Tentar de novo")."""
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
const chamadas = {today: 0, start: 0};
global.fetch = async function (caminho, opcoes) {
  const metodo = (opcoes && opcoes.method) || "GET";
  if (caminho.endsWith("/plan/today")) {
    chamadas.today += 1;
    return {ok: true, status: 200, json: async () => ({
      plan_id: "plano-vazio", plan_date: "2026-12-15",
      meta_dia_min: 15, meta_efetiva: 15, total_min: 0,
      reason: "hoje: 0 palavras para revisar", unidade_alvo: "A1-U1",
      itens: [],
    })};
  }
  if (caminho.endsWith("/plan/current")) {
    return {ok: true, status: 200, json: async () => ({sessao: null})};
  }
  if (caminho.endsWith("/plan/start")) {
    chamadas.start += 1;
    return {ok: true, status: 200, json: async () => ({session_id: 1})};
  }
  return {ok: true, status: 200, json: async () => ({})};
};
// Um DOM minimo: os slots da home que o CTA toca.
(async () => {
  // O HOME carrega o plano VAZIO (o estado "sem plano"): o `render`
  // do estado "sem plano" e o que assenta o rotulo do CTA.
  const plano = await m.apiFetch("/api/learning/plan/today");
  m.renderPlanoNaHome(plano);
  const rotulo = slots["home-recomendado-link"].textContent;
  // O CLIQUE do CTA no estado "sem plano".
  await m.iniciarSessaoDoPlano();
  console.log("RESULTADO " + JSON.stringify({
    starts: chamadas.start,
    today: chamadas.today,
    rotulo: rotulo,
    erro: slots["home-plano-erro"].textContent,
  }));
})();
"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    run = subprocess.run(
        [node, "-e", _NODE_DOM_STUB + script, app_js],
        capture_output=True, text=True, timeout=60,
    )
    assert run.returncode == 0, run.stderr + run.stdout
    linha = next(
        (l for l in run.stdout.splitlines() if l.startswith("RESULTADO ")), None
    )
    assert linha, run.stdout
    resultado = json.loads(linha[len("RESULTADO "):])
    # NENHUM `plan/start` no estado "sem plano" (era o 409 cru).
    assert resultado["starts"] == 0, resultado
    # O `today` foi recarregado (a acao "Tentar de novo" = recarregar).
    assert resultado["today"] >= 2, resultado
    # NENHUM erro cru na tela.
    assert not resultado["erro"], resultado


# ===========================================================================
# todo 16 — UI do ladder de reparo e cartao de correcao tolerante
# ===========================================================================
#
# Os testes deste bloco casam com o `-k "correcao or ladder"` do QA do
# briefing. Eles provam:
# - (a) o cartao de correcao TOLERANTE: `correction` com `corrected` e
#   SEM `explanation_pt` vira texto em pt-BR (nunca JSON cru, "{}",
#   "null" ou a string crua do objeto);
# - (b) os 4 degraus do ladder com rotulo em pt-BR e o degrau ATUAL
#   visivel;
# - (c) UMA intervencao por turno (2 erros -> 1 cartao);
# - (d) UMA familia por sessao (2 familias -> a 1a);
# - (e) o cartao e ENSINAVEL: original + corrigido + razao + o que
#   fazer a seguir;
# - (f) o reparo chega como SUGESTAO (aceitar / tentar de novo) e o
#   degrau EXIBIDO e o DO SERVIDOR (`ladder_state` / `plan/current`), nao
#   a sugestao do LLM (`correction.rung_achieved`);
# - (g) audio/transcricao nao duplicado no DOM (nem vazando dentro do
#   cartao de correcao);
# - (7) o `textContent` do `#chat-messages` nao contem chaves internas.


# -------------------------------------------------------------------------
# O harness de DOM: um DOM minimo em node (o app.js roda de verdade).
# -------------------------------------------------------------------------

_LADDER_DOM_JS = r"""
/* Um DOM minimo que registra a ARVORE (para o `textContent` do
 * `#chat-messages` e para contar os cartoes). */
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
  };
  Object.defineProperty(el, "className", {
    get() { return Array.from(el._classes).join(" "); },
    set(v) { el._classes = new Set(String(v).split(/\s+/).filter(Boolean)); },
  });
  Object.defineProperty(el, "textContent", {
    get() {
      /* DOM real: o `textContent` e a concatenacao do texto proprio com
       * o texto dos descendentes. */
      return el._text + el._children.map((c) => c.textContent).join("");
    },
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
  el.appendChild = (c) => {
    c.parentNode = el;
    el._children.push(c);
    return c;
  };
  el.removeChild = (c) => {
    const i = el._children.indexOf(c);
    if (i >= 0) el._children.splice(i, 1);
    return c;
  };
  el.addEventListener = () => {};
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

global.document = {
  readyState: "loading",
  addEventListener: () => {},
  getElementById: (id) => (id in slots ? slots[id] : null),
  createElement: (tag) => criaEl(tag),
  querySelectorAll: () => [],
  activeElement: null,
  hidden: false,
};
global.window = {
  location: { href: "", hash: "", search: "" },
  localStorage: null,
  isSecureContext: false,
  addEventListener: () => {},
};
global.navigator = {};
global.setTimeout = setTimeout;
global.clearTimeout = clearTimeout;
global.setInterval = setInterval;
global.clearInterval = clearInterval;
"""


def _roda_ladder(script: str, marcador: str = "NODE_LADDER_OK"):
    """Roda um script node contra o app.js com o DOM do harness."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    run = subprocess.run(
        [node, "-e", _LADDER_DOM_JS + script, app_js],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert run.returncode == 0, run.stderr + run.stdout
    assert marcador in run.stdout, run.stdout


def test_ladder_correcao_tolerante_renderiza_explicacao_pt_br_sem_json_cru():
    """(a) `correction` com `corrected` e SEM `explanation_pt` vira um
    cartao ENSINAVEL em pt-BR — nunca JSON cru, "{}", "null" ou a
    string crua do objeto."""
    script = r"""
const m = require(process.argv[1]);
const assert = require("assert");

/* O caso do briefing: `correction` com `corrected` e SEM
 * `explanation_pt` (o payload que hoje derrubava o turno inteiro). */
const payload = {
  reply_en: "I went yesterday.",
  correction: {corrected: "I went yesterday."},
};

slots["chat-messages"] = criaEl("div");
m.renderizarTurno("I go yesterday.", payload, "text");

const texto = slots["chat-messages"].textContent;
assert.ok(texto.length > 0, "o cartao tem que aparecer");
/* NUNCA JSON cru, "{}", "null", "undefined" ou "[object Object]". */
for (const proibido of ["{", "}", "null", "undefined", "[object Object]",
                        "corrected", "explanation_pt"]) {
  assert.ok(!texto.includes(proibido), "o texto nao pode conter " + proibido + ": " + texto);
}
/* O conteudo ENSINAVEL: o original, o corrigido, a razao e o proximo
 * passo. */
assert.ok(texto.includes("I go yesterday."), "o original do aluno: " + texto);
assert.ok(texto.includes("I went yesterday."), "o corrigido: " + texto);
assert.ok(texto.includes("Por quê:"), "a razao em pt-BR: " + texto);
assert.ok(texto.includes("O que fazer agora:"), "o que fazer a seguir: " + texto);
/* A explicacao de fallback e em PORTUGUES (nao uma string vazia). */
const cartoes = slots["chat-messages"].querySelectorAll("cartao-correcao");
assert.strictEqual(cartoes.length, 1, "tem que haver UM cartao de correcao");
const cartao = cartoes[0];
const razao = cartao.querySelectorAll("correcao-razao")[0];
assert.ok(razao && razao.textContent.trim().length > 0, "a razao nao pode ser vazia");
assert.ok(/[a-zA-Zà-ÿ]/.test(razao.textContent), "a razao e texto: " + razao.textContent);
console.log("NODE_LADDER_OK");
"""
    _roda_ladder(script)


def test_ladder_correcao_com_explicacao_do_servidor_e_preservada():
    """(a) A explicacao que o SERVIDOR mandou (todo 10) e preservada
    como veio — a UI nao reescreve a explicacao do servidor."""
    script = r"""
const m = require(process.argv[1]);
const assert = require("assert");
const explicacao = "Quando falamos de ontem, o verbo go vira went.";
slots["chat-messages"] = criaEl("div");
m.renderizarTurno("I go yesterday.", {
  reply_en: "I went yesterday.",
  correction: {original: "I go yesterday.", corrected: "I went yesterday.",
               explanation_pt: explicacao},
}, "text");
const texto = slots["chat-messages"].textContent;
assert.ok(texto.includes(explicacao), "a explicacao do servidor: " + texto);
assert.ok(!texto.includes("{"), "sem JSON cru: " + texto);
console.log("NODE_LADDER_OK");
"""
    _roda_ladder(script)


def test_ladder_sem_correcao_a_conversa_segue_sem_cartao_e_sem_erro():
    """(6) A resposta do mock SEM `correction`: a conversa segue, sem
    cartao de correcao e sem erro na tela."""
    script = r"""
const m = require(process.argv[1]);
const assert = require("assert");
slots["chat-messages"] = criaEl("div");
m.renderizarTurno("Hello there", {
  reply_en: "Hi! What did you do today?",
  correction: null,
}, "text");
const cartoes = slots["chat-messages"].querySelectorAll("cartao-correcao");
assert.strictEqual(cartoes.length, 0, "sem correcao, sem cartao");
const bolhas = slots["chat-messages"].querySelectorAll("balao-tutor");
assert.strictEqual(bolhas.length, 1, "a conversa continua (a bolha da tutora)");
assert.ok(slots["chat-messages"].textContent.includes("Hi!"), "a resposta aparece");
console.log("NODE_LADDER_OK");
"""
    _roda_ladder(script)


def test_ladder_os_quatro_degraus_tem_rotulo_pt_br_e_o_atual_e_visivel():
    """(b) Os 4 degraus (`recast` -> `clarification_request` ->
    `metalinguistic_clue` -> `explicit`) tem rotulo em pt-BR e o degrau
    ATUAL (do servidor) fica visivel."""
    script = r"""
const m = require(process.argv[1]);
const assert = require("assert");
assert.deepStrictEqual(m.DEGRAUS_LADDER,
  ["recast", "clarification_request", "metalinguistic_clue", "explicit"]);
/* Os 4 rotulos em pt-BR (nenhum nome tecnico vazando). */
for (const degrau of m.DEGRAUS_LADDER) {
  const rotulo = m.ROTULOS_DEGRAU[degrau];
  assert.ok(rotulo && rotulo.trim().length > 0, "rotulo de " + degrau);
  assert.ok(!rotulo.includes("_"), "o rotulo e em portugues: " + rotulo);
  assert.notStrictEqual(rotulo, degrau, "o rotulo nao e o nome tecnico");
}
slots["ladder-degraus"] = criaEl("ol");
slots["ladder-estado"] = criaEl("p");
/* O degrau ATUAL (o do SERVIDOR: `plan/current.item_ativo.rung`). */
m.aplicarEstadoLadder({item_ativo: {rung: 2, repair_state: "pendente"}});
const itens = slots["ladder-degraus"]._children;
assert.strictEqual(itens.length, 4, "os 4 degraus na tela");
assert.strictEqual(itens[2].getAttribute("aria-current"), "step",
  "o degrau atual (2) e o marcado");
assert.ok(itens[2]._classes.has("degrau-atual"), "o degrau atual tem a classe");
assert.ok(!itens[0]._classes.has("degrau-atual"), "o degrau 0 nao e o atual");
/* O texto do estado mostra o rotulo em pt-BR do degrau atual. */
const estado = slots["ladder-estado"].textContent;
assert.ok(estado.includes(m.ROTULOS_DEGRAU.metalinguistic_clue), estado);
assert.ok(estado.includes("3 de 4"), "o degrau e a contagem: " + estado);
assert.ok(estado.includes("reparo"), "o estado de reparo e visivel: " + estado);
/* Os nomes tecnicos NAO aparecem na tela. */
for (const degrau of m.DEGRAUS_LADDER) {
  assert.ok(!estado.includes(degrau), "o nome tecnico nao vaza: " + estado);
}
console.log("NODE_LADDER_OK");
"""
    _roda_ladder(script)


def test_ladder_uma_intervencao_por_turno_com_dois_erros():
    """(c) Um turno com 2 erros detectaveis mostra SO UMA
    intervencao — e a conversa NAO fica bloqueada."""
    script = r"""
const m = require(process.argv[1]);
const assert = require("assert");
slots["chat-messages"] = criaEl("div");
/* DOIS erros no mesmo turno: o payload traz as duas correcoes. */
m.renderizarTurno("I go yesterday with furnitures.", {
  reply_en: "I went yesterday with furniture.",
  correction: [
    {original: "I go yesterday.", corrected: "I went yesterday.", explanation_pt: "passado"},
    {original: "furnitures", corrected: "furniture", explanation_pt: "plural"},
  ],
}, "text");
const cartoes = slots["chat-messages"].querySelectorAll("cartao-correcao");
assert.strictEqual(cartoes.length, 1,
  "um turno = UMA intervencao (o segundo erro nao gera outra): " + cartoes.length);
/* A conversa NAO bloqueou: a bolha da tutora existe. */
assert.strictEqual(slots["chat-messages"].querySelectorAll("balao-tutor").length, 1,
  "a conversa segue");
console.log("NODE_LADDER_OK");
"""
    _roda_ladder(script)


def test_ladder_uma_familia_por_sessao_a_primeira_vence():
    """(d) Duas familias no mesmo turno: SO A PRIMEIRA e aplicada —
    as outras nao substituem a mensagem ativa da sessao."""
    script = r"""
const m = require(process.argv[1]);
const assert = require("assert");
m.resetarEstadoLadder();
assert.strictEqual(m.ativaFamiliaDaSessao("tempo_verbal"), "tempo_verbal");
/* A segunda familia NAO substitui a ativa. */
assert.strictEqual(m.ativaFamiliaDaSessao("preposicao"), "tempo_verbal");
assert.strictEqual(m.ativaFamiliaDaSessao("vocabulario"), "tempo_verbal");
/* A correcao de uma familia que nao e a ativa usa a ativa. */
const correcao = m.normalizaCorrecao(
  {corrected: "I went.", family: "preposicao"}, null, true);
assert.strictEqual(correcao.familia, "tempo_verbal",
  "a familia ativa da sessao nao e trocada");
assert.ok(correcao.explicacao.includes("tempo verbal"),
  "a explicacao usa a familia ATIVA: " + correcao.explicacao);
console.log("NODE_LADDER_OK");
"""
    _roda_ladder(script)


def test_ladder_o_reparo_chega_como_sugestao_e_o_degrau_e_o_do_servidor():
    """(f) O reparo chega como SUGESTAO (o aluno aceita ou tenta de
    novo) e o DEGRAU EXIBIDO e o DO SERVIDOR — a sugestao do LLM
    (`correction.rung_achieved`) e IGNORADA."""
    script = r"""
const m = require(process.argv[1]);
const assert = require("assert");
slots["ladder-degraus"] = criaEl("ol");
slots["ladder-estado"] = criaEl("p");
slots["chat-messages"] = criaEl("div");
slots["message-input"] = criaEl("textarea");

/* O SERVIDOR diz que o degrau e 1 (recast); o LLM SUGERE 3 (explicit). */
m.aplicarEstadoLadder({item_ativo: {rung: 1, repair_state: "pendente"}});
m.renderizarTurno("I go yesterday.", {
  reply_en: "I went yesterday.",
  correction: {
    original: "I go yesterday.", corrected: "I went yesterday.",
    explanation_pt: "passado", family: "tempo_verbal", rung_achieved: 3,
  },
}, "text");

const cartoes = slots["chat-messages"].querySelectorAll("cartao-correcao");
assert.strictEqual(cartoes.length, 1, "um cartao");
const cartao = cartoes[0];
/* O DEGRAU EXIBIDO e o do servidor (1), nao a sugestao do LLM (3). */
assert.strictEqual(cartao.getAttribute("data-ladder-rung"), "1",
  "o degrau exibido e o do servidor");
const texto = cartao.textContent;
assert.ok(texto.includes(m.ROTULOS_DEGRAU.clarification_request),
  "o rotulo do degrau 1 (do servidor): " + texto);
assert.ok(!texto.includes(m.ROTULOS_DEGRAU.explicit),
  "a sugestao do LLM (degrau 3) NAO aparece: " + texto);
assert.ok(!texto.includes("rung_achieved"), "a chave interna nao vaza: " + texto);
/* As DUAS saidas do reparo: aceitar a sugestao ou tentar de novo. */
const botoes = cartao.querySelectorAll("button");
const acoes = botoes.map((b) => b.getAttribute("data-reparo"));
assert.ok(acoes.includes("aceitar"), "o aluno pode aceitar a sugestao: " + acoes);
assert.ok(acoes.includes("tentar-de-novo"), "o aluno pode tentar de novo: " + acoes);
console.log("NODE_LADDER_OK");
"""
    _roda_ladder(script)


def test_ladder_a_correcao_ensinavel_mostra_original_corrigido_razao_e_proximo():
    """(e) O cartao e ENSINAVEL: original + corrigido + razao em pt-BR
    + o que fazer a seguir (o proximo degrau) — e nao um bloco de erro."""
    script = r"""
const m = require(process.argv[1]);
const assert = require("assert");
slots["ladder-degraus"] = criaEl("ol");
slots["ladder-estado"] = criaEl("p");
slots["chat-messages"] = criaEl("div");
m.aplicarEstadoLadder({item_ativo: {rung: 0, repair_state: "nenhum"}});
m.renderizarTurno("I go yesterday.", {
  reply_en: "I went yesterday.",
  correction: {original: "I go yesterday.", corrected: "I went yesterday.",
               explanation_pt: "o verbo no passado"},
}, "text");
const cartao = slots["chat-messages"].querySelectorAll("cartao-correcao")[0];
const original = cartao.querySelectorAll("correcao-original")[0];
const corrigido = cartao.querySelectorAll("correcao-corrigido")[0];
const razao = cartao.querySelectorAll("correcao-razao")[0];
const proximo = cartao.querySelectorAll("correcao-proximo")[0];
assert.ok(original && original.textContent.includes("I go yesterday."), "o original");
assert.ok(corrigido && corrigido.textContent.includes("I went yesterday."), "o corrigido");
assert.ok(razao && razao.textContent.includes("o verbo no passado"), "a razao");
assert.ok(proximo && proximo.textContent.includes("O que fazer agora"), "o proximo passo");
assert.ok(proximo.textContent.includes(m.ROTULOS_DEGRAU.clarification_request),
  "o proximo degrau (do servidor) e nomeado: " + proximo.textContent);
/* Nao e um bloco de erro: o titulo e "Correcao". */
assert.ok(cartao.textContent.includes("Correção"), "o titulo do cartao");
console.log("NODE_LADDER_OK");
"""
    _roda_ladder(script)


def test_ladder_a_transcricao_nao_vaza_nem_duplica_no_cartao_de_correcao():
    """(g) O texto da transcricao NAO vaza dentro do cartao de
    correcao e a transcricao nao aparece duplicada no DOM."""
    script = r"""
const m = require(process.argv[1]);
const assert = require("assert");
slots["ladder-degraus"] = criaEl("ol");
slots["ladder-estado"] = criaEl("p");
slots["chat-messages"] = criaEl("div");
m.aplicarEstadoLadder({item_ativo: {rung: 0, repair_state: "nenhum"}});
const transcricao = "I go yesterday to school";
m.renderizarTurno(transcricao, {
  reply_en: "I went yesterday to school.",
  correction: {original: transcricao, corrected: "I went yesterday to school.",
               explanation_pt: "passado"},
}, "voice");
const cartao = slots["chat-messages"].querySelectorAll("cartao-correcao")[0];
assert.ok(cartao, "o cartao existe");
/* A transcricao NAO esta dentro do cartao (ela ja esta na bolha). */
assert.ok(!cartao.textContent.includes(transcricao),
  "a transcricao nao vaza no cartao: " + cartao.textContent);
assert.strictEqual(cartao.querySelectorAll("correcao-original").length, 0,
  "o original (a transcricao) nao e repetido no cartao");
/* E a transcricao aparece UMA vez no chat (a bolha do aluno). */
const texto = slots["chat-messages"].textContent;
const ocorrencias = texto.split(transcricao).length - 1;
assert.strictEqual(ocorrencias, 1,
  "a transcricao aparece uma vez (nao duplicada): " + ocorrencias);
console.log("NODE_LADDER_OK");
"""
    _roda_ladder(script)


def test_ladder_o_text_content_do_chat_nao_contem_chaves_internas():
    """(7) O `textContent` do `#chat-messages` nao contem a string
    `corrected` nem outras chaves internas — fora do contexto de dado."""
    script = r"""
const m = require(process.argv[1]);
const assert = require("assert");
slots["ladder-degraus"] = criaEl("ol");
slots["ladder-estado"] = criaEl("p");
slots["chat-messages"] = criaEl("div");
m.aplicarEstadoLadder({item_ativo: {rung: 1, repair_state: "pendente"}});
m.renderizarTurno("I go yesterday.", {
  reply_en: "I went yesterday.",
  correction: {original: "I go yesterday.", corrected: "I went yesterday.",
               explanation_pt: "passado", family: "tempo_verbal",
               rung_achieved: 3},
  new_vocab: [{en: "went", pt: "foi"}],
}, "text");
const texto = slots["chat-messages"].textContent;
for (const interna of ["corrected", "explanation_pt", "rung_achieved", "original",
                       "reply_en", "new_vocab", "correction"]) {
  assert.ok(!texto.includes(interna), "a chave interna " + interna + " nao pode aparecer: " + texto);
}
console.log("NODE_LADDER_OK");
"""
    _roda_ladder(script)


# -------------------------------------------------------------------------
# todo 16 (3b)/(3c)/(3d): o degrau EXIBIDO e o do SERVIDOR, no fluxo
# INTEGRADO (o todo 8 grava o degrau, o todo 6 o persiste, o todo 7 o
# expoe no `plan/current`).
# -------------------------------------------------------------------------


def _ladder_aluno(client, email="ana@example.com", nome="Ana"):
    """Aluno com perfil de trabalho (faixa A1 + goal) — o `plan/today`
    precisa dele para montar o plano."""
    resp = client.post(
        "/api/auth/register",
        json={"nome": nome, "email": email, "senha": "senha-forte-1"},
    )
    assert resp.status_code == 201, resp.text
    user = resp.json()
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_learning (user_id, nivel, criado_em,"
                " atualizado_em, level_source, placement_taken_at)"
                " VALUES (?, 'A1', ?, ?, 'placement', ?)",
                (
                    int(user["id"]),
                    _ladder_iso(T0),
                    _ladder_iso(T0),
                    _ladder_iso(T0),
                ),
            )
            conn.execute(
                "INSERT INTO user_prefs (user_id, goal) VALUES (?, 'viagem')",
                (int(user["id"]),),
            )
    finally:
        conn.close()
    return user


def _ladder_chave_de(item_id):
    """A resposta CERTA de um item fechado (a chave curada)."""
    item = curriculum.get_item(item_id)
    assert item is not None, item_id
    if item["item_type"] == "multiple_choice":
        return str(item["answer_key"])
    if item["item_type"] == "keyword_set":
        return " ".join(str(k) for k in item["keywords"])
    return str(item["answer_key"])


def _ladder_submeter(client, session_id, item, resposta, *, submission_id,
                     repair=False):
    corpo = {
        "session_id": int(session_id),
        "occurrence_id": item["occurrence_id"],
        "item_id": str(item["item_id"]),
        "response": resposta,
        "submission_id": submission_id,
        "action": "texto",
    }
    if repair:
        corpo["repair"] = True
    return client.post("/api/learning/attempts/v2", json=corpo)


def test_ladder_no_fluxo_integrado_o_degrau_exibido_e_o_do_servidor(cliente_ladder):
    """(3b)/(3c)/(3d) O DEGRAU EXIBIDO pela UI (o `rung` do
    `plan/current`) e o do SERVIDOR: um reparo FALHO avanca o degrau
    exibido em 1 e o REPLAY (mesma `submission_id`, mesmo payload) NAO o
    altera.

    Este e o teste do FLUXO INTEGRADO do todo 16: ele reune o todo 8
    (que grava o degrau) e o todo 6 (que o persiste) — e e o que a UI
    le para exibir.
    """
    user = _ladder_aluno(cliente_ladder)
    plano = cliente_ladder.get("/api/learning/plan/today").json()
    inicio = cliente_ladder.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    session_id = int(inicio["session_id"])
    ativo = cliente_ladder.get("/api/learning/plan/current").json()["item_ativo"]
    occurrence = ativo["occurrence_id"]
    item_id = str(ativo["item_id"])

    # O degrau inicial (do servidor) e 0.
    assert ativo["rung"] == 0
    assert ativo["repair_state"] == "nenhum"

    # Um ERRO na ocorrencia ativa: a evidencia `verificada` errada fica
    # gravada e o item continua ativo (o cursor nao avanca).
    resp = _ladder_submeter(
        cliente_ladder, session_id, ativo, "resposta-errada", submission_id="sub-erro"
    )
    assert resp.status_code == 200, resp.text
    atual = cliente_ladder.get("/api/learning/plan/current").json()["item_ativo"]
    assert atual["occurrence_id"] == occurrence, "o item continua ativo"
    assert atual["repair_state"] == "pendente", atual
    assert atual["rung"] == 0, "o erro NAO move o degrau"

    # O REPARO FALHO (`repair: true` sobre a MESMA occurrence): o
    # degrau AVANCA 1 — e o valor exibido muda.
    resp = _ladder_submeter(
        cliente_ladder, session_id, ativo, "ainda-errada", submission_id="sub-reparo",
        repair=True,
    )
    assert resp.status_code == 200, resp.text
    atual = cliente_ladder.get("/api/learning/plan/current").json()["item_ativo"]
    assert atual["rung"] == 1, "o reparo falho avanca o degrau exibido: " + str(atual)
    assert atual["repair_state"] == "pendente", atual

    # O REPLAY (mesma `submission_id`, mesmo payload): idempotente e o
    # degrau NAO se move (o replay nao e um resultado observavel novo).
    resp = _ladder_submeter(
        cliente_ladder, session_id, ativo, "ainda-errada", submission_id="sub-reparo",
        repair=True,
    )
    assert resp.status_code == 200, resp.text
    atual = cliente_ladder.get("/api/learning/plan/current").json()["item_ativo"]
    assert atual["rung"] == 1, "o replay NAO move o degrau: " + str(atual)

    # O REPARO VALIDO zera o degrau (o resultado observavel e o acerto).
    resp = _ladder_submeter(
        cliente_ladder, session_id, ativo, _ladder_chave_de(item_id),
        submission_id="sub-reparo-certo", repair=True,
    )
    assert resp.status_code == 200, resp.text
    atual = cliente_ladder.get("/api/learning/plan/current").json()["item_ativo"]
    assert atual["rung"] == 0, "o reparo valido zera o degrau: " + str(atual)
    assert atual["repair_state"] == "resolvido", atual


def test_ladder_o_degrau_do_servidor_ignora_a_sugestao_do_llm(cliente_ladder, monkeypatch):
    """(3c) Com um mock LLM que SUGERE um degrau diferente, o valor
    EXIBIDO continua sendo o do SERVIDOR.

    O LLM so sugere (`correction.rung_achieved`): a autoridade e do
    servidor (regra 11). O `plan/current` expoe o `rung` do servidor e
    NUNCA o valor sugerido pelo LLM.
    """
    # O mock LLM passa a SUGERIR o degrau 3 (o maximo) — um mock que
    # "quer" um degrau diferente do que o servidor gravou.
    original = mock_llm_server.valid_payload

    def com_sugestao(messages):
        payload = original(messages)
        if isinstance(payload, dict) and isinstance(payload.get("correction"), dict):
            payload["correction"]["rung_achieved"] = 3
        return payload

    monkeypatch.setattr(mock_llm_server, "valid_payload", com_sugestao)

    user = _ladder_aluno(cliente_ladder)
    plano = cliente_ladder.get("/api/learning/plan/today").json()
    inicio = cliente_ladder.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    session_id = int(inicio["session_id"])
    ativo = cliente_ladder.get("/api/learning/plan/current").json()["item_ativo"]

    # O erro + o reparo falho: o servidor grava o degrau 1.
    assert _ladder_submeter(
        cliente_ladder, session_id, ativo, "resposta-errada", submission_id="sub-erro"
    ).status_code == 200
    assert _ladder_submeter(
        cliente_ladder, session_id, ativo, "ainda-errada", submission_id="sub-reparo",
        repair=True,
    ).status_code == 200

    # O chat com o mock LLM: a `correction` do LLM traz o
    # `rung_achieved` (a SUGESTAO) — o degrau do servidor segue 1.
    resp = cliente_ladder.post(
        "/api/chat",
        json={"message_en": "I go yesterday", "session_id": session_id},
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    correcao = corpo.get("correction")
    assert isinstance(correcao, dict), corpo
    # A correcao do LLM chega TOLERANTE (o `explanation_pt` nunca falta:
    # o todo 10 completa com o fallback da familia ativa).
    assert correcao.get("corrected"), correcao
    assert correcao.get("explanation_pt"), correcao
    assert correcao.get("rung_achieved") == 3, "o mock sugere o degrau 3: " + str(correcao)
    # O `rung_achieved` e SUGESTAO: o valor EXIBIDO e o do servidor.
    exibido = cliente_ladder.get("/api/learning/plan/current").json()["item_ativo"]
    assert exibido["rung"] == 1, "o valor exibido e o do servidor: " + str(exibido)
    assert corpo.get("rung") is None, "o chat nao devolve degrau proprio"




def test_ladder_a_ordem_do_degrau_e_travada_pelo_caminho_real():
    """(3)/(D3) A ORDEM do degrau e travada pelo caminho REAL.

    O `plan/current` e lido **ANTES** do render do cartao: se a ordem
    for revertida (ler **depois**), o cartao do 2o turno mostraria o
    degrau VELHO e este teste **FALHA**.

    O teste passa por `enviarParaChat` (o caminho real do chat de
    texto) com um `fetch` falso que muda o degrau do servidor entre os
    turnos — nunca chama `renderizarTurno` direto (foi exatamente ai que
    a cobertura anterior nao mordia).
    """
    script = r"""
const m = require(process.argv[1]);
const assert = require("assert");

/* O SERVIDOR: o degrau sobe de 0 para 1 entre o 1o e o 2o turno (e o
 * LLM sugere SEMPRE 3 — a sugestao nunca define o degrau). */
let rungServidor = 0;
global.fetch = async function (caminho, opcoes) {
  const metodo = (opcoes && opcoes.method) || "GET";
  const url = String(caminho);
  if (url.indexOf("/api/learning/plan/current") >= 0) {
    return {
      ok: true, status: 200,
      json: async () => ({item_ativo: {rung: rungServidor, repair_state: "nenhum"}}),
    };
  }
  if (url.indexOf("/api/chat") >= 0) {
    return {
      ok: true, status: 200,
      json: async () => ({
        session_id: 7,
        reply_en: "I went yesterday.",
        reply_pt: null,
        correction: {
          original: "I go yesterday.", corrected: "I went yesterday.",
          explanation_pt: "passado", rung_achieved: 3,
        },
        repeat_en: null, new_vocab: [], conversation_mode: "aprender",
        main_lang: "en", main_text: "I went yesterday.",
      }),
    };
  }
  /* As demais rotas (sessoes, perfil, TTS) respondem vazio. */
  return {ok: true, status: 200, json: async () => ({})};
};

(async function () {
  slots["ladder-degraus"] = criaEl("ol");
  slots["ladder-estado"] = criaEl("p");
  slots["chat-messages"] = criaEl("div");
  slots["message-input"] = criaEl("textarea");
  slots["lista-sessoes"] = criaEl("select");
  slots["chat-erro"] = criaEl("p");

  /* O 1o turno: o servidor esta no degrau 0. */
  await m.enviarParaChat("I go yesterday.", "text");
  const cartoes1 = slots["chat-messages"].querySelectorAll("cartao-correcao");
  assert.strictEqual(cartoes1.length, 1, "o 1o turno mostra o cartao");
  assert.strictEqual(cartoes1[0].getAttribute("data-ladder-rung"), "0",
    "o 1o cartao carrega o degrau 0 do servidor");

  /* O SERVIDOR avanca o degrau (o reparo falho do todo 8). */
  rungServidor = 1;

  /* O 2o turno: o cartao tem que carregar o degrau 1 (o VIGENTE). */
  await m.enviarParaChat("I go yesterday too.", "text");
  const cartoes2 = slots["chat-messages"].querySelectorAll("cartao-correcao");
  assert.strictEqual(cartoes2.length, 2, "o 2o turno mostra o 2o cartao");
  assert.strictEqual(cartoes2[1].getAttribute("data-ladder-rung"), "1",
    "o 2o cartao carrega o degrau VIGENTE do servidor (1) — a ordem "
    + "ler-antes-de-render e o que garante isto");
  assert.ok(cartoes2[1].textContent.includes(m.ROTULOS_DEGRAU.clarification_request),
    "o rotulo do degrau 1: " + cartoes2[1].textContent);
  assert.ok(!cartoes2[1].textContent.includes(m.ROTULOS_DEGRAU.explicit),
    "a sugestao do LLM (degrau 3) NAO aparece: " + cartoes2[1].textContent);

  console.log("NODE_LADDER_OK");
})().catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""
    _roda_ladder(script)


def test_ladder_o_texto_do_aluno_aparece_uma_vez_no_dom_em_cada_caminho():
    """(g)/(D1) O texto do ALUNO (o `original` / a transcricao) aparece
    **UMA vez** no DOM em CADA caminho: historico, texto e voz.

    O MUST NOT (g) proibe a duplicacao de audio/transcricao no DOM — e
    o texto do aluno **nao** pode aparecer 2x (a bolha E o cartao). No
    historico, o `original` era renderizado SEMPRE (a duplicacao nascia
    no reload); no turno por texto, o cartao carrega o original e a
    bolha o repetia.
    """
    script = r"""
const m = require(process.argv[1]);
const assert = require("assert");

const TEXTO = "I go yesterday to school";
const payload = {
  reply_en: "I went yesterday to school.",
  correction: {original: TEXTO, corrected: "I went yesterday to school.",
               explanation_pt: "passado"},
};

/* (1) O HISTORICO (o reload): o turno antigo ja esta renderizado. */
slots["chat-messages"] = criaEl("div");
m.renderizarHistorico([
  {role: "user", text_en: TEXTO, client_turn_id: "turn-voz-1"},
  {role: "assistant", text_en: "I went yesterday to school.",
   correction_json: {original: TEXTO, corrected: "I went yesterday to school.",
                     explanation_pt: "passado"}},
]);
let texto = slots["chat-messages"].textContent;
assert.strictEqual(texto.split(TEXTO).length - 1, 1,
  "no historico o texto do aluno aparece 1x: " + texto);
const cartoesHist = slots["chat-messages"].querySelectorAll("cartao-correcao");
assert.strictEqual(cartoesHist.length, 1, "o historico mostra o cartao");
assert.strictEqual(cartoesHist[0].querySelectorAll("correcao-original").length, 0,
  "no historico o cartao NAO repete o texto do aluno (a bolha ja tem)");

/* (2) O TURNO POR TEXTO: o cartao carrega o original (criterio (e)) e
 * a bolha NAO o repete. */
slots["chat-messages"] = criaEl("div");
m.renderizarTurno(TEXTO, payload, "text");
texto = slots["chat-messages"].textContent;
assert.strictEqual(texto.split(TEXTO).length - 1, 1,
  "no turno por texto o texto do aluno aparece 1x: " + texto);
const cartoesTxt = slots["chat-messages"].querySelectorAll("cartao-correcao");
assert.strictEqual(cartoesTxt[0].querySelectorAll("correcao-original").length, 1,
  "no turno por texto o cartao mostra o original (criterio (e))");

/* (3) O TURNO POR VOZ: a transcricao NAO entra no cartao. */
slots["chat-messages"] = criaEl("div");
m.renderizarTurno(TEXTO, payload, "voice");
texto = slots["chat-messages"].textContent;
assert.strictEqual(texto.split(TEXTO).length - 1, 1,
  "no turno por voz a transcricao aparece 1x: " + texto);
const cartoesVoz = slots["chat-messages"].querySelectorAll("cartao-correcao");
assert.strictEqual(cartoesVoz[0].querySelectorAll("correcao-original").length, 0,
  "no turno por voz o cartao NAO traz a transcricao (MUST NOT (g))");

console.log("NODE_LADDER_OK");
"""
    _roda_ladder(script)


def test_ladder_o_original_do_aluno_e_ensinavel_em_todos_os_caminhos():
    """(e)/(D2) O cartao e ENSINAVEL (original + corrigido + razao + o
    que fazer a seguir) em TODOS os caminhos em que o original NAO esta
    duplicado: o `correction` como LISTA, a ABERTURA e o historico com
    um `original` diferente do texto da bolha."""
    script = r"""
const m = require(process.argv[1]);
const assert = require("assert");

const TEXTO = "I go yesterday to school";
function cartaoComOriginal(pagina) {
  const cartoes = slots["chat-messages"].querySelectorAll("cartao-correcao");
  assert.ok(cartoes.length >= 1, "ha um cartao de correcao");
  return cartoes[pagina === undefined ? 0 : pagina];
}

/* (D2a) O `correction` como LISTA (o caminho que torna (c)/(d) testaveis):
 * o cartao carrega o ORIGINAL da PRIMEIRA correcao. */
slots["chat-messages"] = criaEl("div");
m.renderizarTurno(TEXTO, {
  reply_en: "I went yesterday to school.",
  correction: [
    {original: TEXTO, corrected: "I went yesterday to school.",
     explanation_pt: "passado"},
    {original: "furnitures", corrected: "furniture", explanation_pt: "plural"},
  ],
}, "text");
let cartao = cartaoComOriginal();
assert.strictEqual(cartao.querySelectorAll("correcao-original").length, 1,
  "o caminho de LISTA mostra o original (criterio (e))");
assert.ok(cartao.textContent.includes(TEXTO), "o original esta no cartao");

/* (D2b) A ABERTURA (`renderizarRespostaTutora` sem o 2o argumento): o
 * cartao e ensinavel por completo. */
slots["chat-messages"] = criaEl("div");
m.renderizarRespostaTutora({
  reply_en: "I went yesterday to school.",
  correction: {original: TEXTO, corrected: "I went yesterday to school.",
               explanation_pt: "passado"},
});
cartao = cartaoComOriginal();
assert.strictEqual(cartao.querySelectorAll("correcao-original").length, 1,
  "a abertura mostra o original (criterio (e))");
assert.ok(cartao.querySelectorAll("correcao-corrigido").length, "o corrigido");
assert.ok(cartao.querySelectorAll("correcao-razao").length, "a razao");
assert.ok(cartao.querySelectorAll("correcao-proximo").length, "o que fazer a seguir");

/* (D2c) O HISTORICO com um `original` que NAO e o texto da bolha: ele
 * entra (o criterio (e) continua vivo no historico). */
slots["chat-messages"] = criaEl("div");
m.renderizarHistorico([
  {role: "user", text_en: "um texto diferente do aluno", client_turn_id: "turn-1"},
  {role: "assistant", text_en: "ok",
   correction_json: {original: TEXTO, corrected: "I went yesterday to school.",
                     explanation_pt: "passado"}},
]);
cartao = cartaoComOriginal();
assert.strictEqual(cartao.querySelectorAll("correcao-original").length, 1,
  "no historico o original entra quando ele NAO esta na bolha");

console.log("NODE_LADDER_OK");
"""
    _roda_ladder(script)


def test_ladder_a_ordem_do_degrau_e_travada_no_caminho_real_da_voz():
    """(3)/(D3) A ORDEM do degrau tambem e travada no caminho REAL da
    VOZ (`enviarFalaAoChat`).

    Com a ordem revertida (ler o `plan/current` **depois** do render),
    o cartao do 2o turno mostraria o degrau VELHO e este teste
    **FALHA**.
    """
    script = r"""
const m = require(process.argv[1]);
const assert = require("assert");

let rungServidor = 0;
global.fetch = async function (caminho, opcoes) {
  const url = String(caminho);
  if (url.indexOf("/api/learning/plan/current") >= 0) {
    return {
      ok: true, status: 200,
      json: async () => ({item_ativo: {rung: rungServidor, repair_state: "nenhum"}}),
    };
  }
  if (url.indexOf("/api/chat") >= 0) {
    return {
      ok: true, status: 200,
      json: async () => ({
        session_id: 7,
        reply_en: "I went yesterday.",
        reply_pt: null,
        correction: {
          original: "I go yesterday.", corrected: "I went yesterday.",
          explanation_pt: "passado", rung_achieved: 3,
        },
        repeat_en: null, new_vocab: [], conversation_mode: "aprender",
        main_lang: "en", main_text: "I went yesterday.",
      }),
    };
  }
  return {ok: true, status: 200, json: async () => ({})};
};

(async function () {
  slots["ladder-degraus"] = criaEl("ol");
  slots["ladder-estado"] = criaEl("p");
  slots["chat-messages"] = criaEl("div");
  slots["message-input"] = criaEl("textarea");
  slots["lista-sessoes"] = criaEl("select");
  slots["chat-erro"] = criaEl("p");
  slots["voz-historico-compacto"] = criaEl("ol");

  /* O 1o turno de voz: o servidor esta no degrau 0. */
  await m.enviarFalaAoChat("I go yesterday.", "turno-1");
  const cartoes1 = slots["chat-messages"].querySelectorAll("cartao-correcao");
  assert.strictEqual(cartoes1.length, 1, "o 1o turno de voz mostra o cartao");
  assert.strictEqual(cartoes1[0].getAttribute("data-ladder-rung"), "0",
    "o 1o cartao carrega o degrau 0 do servidor");

  /* O SERVIDOR avanca o degrau (o reparo falho do todo 8). */
  rungServidor = 1;

  /* O 2o turno de voz: o cartao tem que carregar o degrau 1 (o VIGENTE). */
  await m.enviarFalaAoChat("I go yesterday too.", "turno-2");
  const cartoes2 = slots["chat-messages"].querySelectorAll("cartao-correcao");
  assert.strictEqual(cartoes2.length, 2, "o 2o turno de voz mostra o 2o cartao");
  assert.strictEqual(cartoes2[1].getAttribute("data-ladder-rung"), "1",
    "o 2o cartao de VOZ carrega o degrau VIGENTE do servidor (1) — a ordem "
    + "ler-antes-de-render e o que garante isto");

  console.log("NODE_LADDER_OK");
})().catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""
    _roda_ladder(script)


def test_ladder_a_ordem_do_degrau_e_travada_no_caminho_real_da_abertura():
    """(3)/(D3) A ORDEM do degrau tambem e travada no caminho REAL da
    ABERTURA (`comecarConversa`).

    Com a ordem revertida (renderizar **antes** de ler o
    `plan/current`), o cartao da abertura mostraria o degrau VELHO e
    este teste **FALHA**.
    """
    script = r"""
const m = require(process.argv[1]);
const assert = require("assert");

let rungServidor = 0;
global.fetch = async function (caminho, opcoes) {
  const url = String(caminho);
  if (url.indexOf("/api/learning/plan/current") >= 0) {
    return {
      ok: true, status: 200,
      json: async () => ({item_ativo: {rung: rungServidor, repair_state: "nenhum"}}),
    };
  }
  if (url.indexOf("/api/chat") >= 0) {
    return {
      ok: true, status: 200,
      json: async () => ({
        session_id: 7,
        reply_en: "I went yesterday.",
        reply_pt: null,
        correction: {
          original: "I go yesterday.", corrected: "I went yesterday.",
          explanation_pt: "passado", rung_achieved: 3,
        },
        repeat_en: null, new_vocab: [], conversation_mode: "aprender",
        main_lang: "en", main_text: "I went yesterday.",
      }),
    };
  }
  return {ok: true, status: 200, json: async () => ({})};
};

(async function () {
  slots["ladder-degraus"] = criaEl("ol");
  slots["ladder-estado"] = criaEl("p");
  slots["chat-messages"] = criaEl("div");
  slots["message-input"] = criaEl("textarea");
  slots["lista-sessoes"] = criaEl("select");
  slots["chat-erro"] = criaEl("p");
  slots["pre-chat-erro"] = criaEl("p");
  slots["topico-personalizado"] = criaEl("input");
  slots["topico-personalizado"].value = "Viagem";
  /* O autoplay OFF: o QA nao quer audio (so o DOM). */
  slots["autoplay-toggle"] = criaEl("input");
  slots["autoplay-toggle"].checked = false;

  /* O SERVIDOR ja esta no degrau 1 (o reparo falho do todo 8). */
  rungServidor = 1;

  await m.comecarConversa();
  const cartoes = slots["chat-messages"].querySelectorAll("cartao-correcao");
  assert.strictEqual(cartoes.length, 1, "a abertura mostra o cartao");
  assert.strictEqual(cartoes[0].getAttribute("data-ladder-rung"), "1",
    "o cartao da ABERTURA carrega o degrau VIGENTE do servidor (1) — a ordem "
    + "ler-antes-de-render e o que garante isto");
  assert.ok(cartoes[0].textContent.includes(m.ROTULOS_DEGRAU.clarification_request),
    "o rotulo do degrau 1: " + cartoes[0].textContent);
  assert.ok(!cartoes[0].textContent.includes(m.ROTULOS_DEGRAU.explicit),
    "a sugestao do LLM (degrau 3) NAO aparece: " + cartoes[0].textContent);

  console.log("NODE_LADDER_OK");
})().catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""
    _roda_ladder(script)
