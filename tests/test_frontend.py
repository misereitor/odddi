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
import shutil
import struct
import subprocess
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db, tts
from app.main import app

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "app" / "static"
CURRICULUM = json.loads((STATIC_DIR.parent / "curriculum.json").read_text(encoding="utf-8"))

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
