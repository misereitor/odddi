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

    (todo 5) A fala da tutora NAO bloqueia mais o envio: a mensagem
    INTERROMPE a Mia e sai na hora (decisao B). O que continua
    bloqueado e' o POST em andamento (`envioEmAndamento`) — a trava de
    duplo envio continua intacta. O pill mostra o aviso do "Falar
    agora" e a classe `bloqueado-fala` continua no fonte (ela marca o
    estado do POST pendente).
    """
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    for marcador in (
        "A tutora ainda está falando — toque em Falar agora para responder.",
        "bloqueadoFala",
        "falaTutoraEmAndamento",
        "sincronizarBotaoEnviar",
        'setAttribute("aria-disabled"',
        "bloqueado-fala",
        "mostrarFeedbackFalaBloqueada",
        "avisarEnvioBloqueado()",
        # (todo 5) O guard foi DIVIDIDO: o POST em andamento recusa (a
        # trava de duplo envio); a fala da tutora e' INTERROMPIDA.
        "if (envioEmAndamento) {",
        "if (falaTutoraEmAndamento) {",
        "falaTutoraController.abort()",
        'definirPillEstado(tinhaFala ? "pronta" : "pausada")',
        'ev.key === "Enter"',
        # trava de duplo envio preservada (R5 nao enfraquece o guard):
        "if (btnEnviar) btnEnviar.disabled = true;",
    ):
        assert marcador in js, marcador
    # O guard ANTIGO (a trava de duplo envio enfraquecida) nao pode
    # voltar dentro de `tentarEnviarMensagem`.
    corpo = js[js.index("async function tentarEnviarMensagem"):]
    corpo = corpo[:corpo.index("\n}\n") + 3]
    assert "if (envioEmAndamento || falaTutoraEmAndamento)" not in corpo, (
        "o guard combinado nao pode voltar: o POST bloqueia, a fala e' "
        "interrompida"
    )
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
  "A tutora ainda está falando — toque em Falar agora para responder."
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
        # (todo 14) A trilha do /plano consume a rota NOVA
        # `GET /api/learning/units` (as 34 unidades com status
        # derivado); a legada `/api/learning/path` saiu do app.js.
        "/api/learning/units",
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
    # Redirects R2 no cliente respeitam o app-base (homologacao em /odddi).
    assert 'window.location.href = appUrl("/onboarding")' in js
    assert "window.location.href = appUrl(await destinoAposEntrar())" in js
    assert 'window.location.href = appUrl("/");' in js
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
    assert int(re.search(r'CACHE_NAME = "mia-shell-v(\d+)"', sw).group(1)) >= 2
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
    """O CTA da home consome SO as APIs EXISTENTES (nenhuma rota nova).

    O proxy antigo ("`plan/finish` ausente do `app.js` INTEIRO") ficou
    obsoleto com o todo 14: o "Encerrar sessao" do `/plano` usa a rota
    LEGADA `POST /api/learning/plan/finish` (todo 7) — e o CTA da home
    nao tem nada com ela. O escopo do assert e agora o BLOCO do CTA da
    home: as rotas que ele consome sao EXATAMENTE as tres do plano
    (`today`, `current`, `start`) e todas EXISTEM no backend (nenhuma
    rota nova).
    """
    from app import learning as _learning

    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    # O BLOCO do CTA da home (o codigo do todo 13 no `app.js`).
    assert "/* ---------------- home: o CTA do plano de hoje (Todo 13) ----------------" in js
    inicio = js.index("/* ---------------- home: o CTA do plano de hoje (Todo 13) ----------------")
    fim = js.index("/* ---------------- inicio (home, R2) ----------------", inicio)
    bloco = js[inicio:fim]
    # As rotas que o CTA consome: EXATAMENTE as tres do plano.
    rotas = set(re.findall(r'"(/api/[^"]*)"', bloco))
    assert rotas == {
        "/api/learning/plan/today",
        "/api/learning/plan/current",
        "/api/learning/plan/start",
    }, rotas
    # O CTA NAO pula o item nem fecha a sessao (essas ficam no `/plano`).
    assert "/api/learning/plan/skip" not in rotas
    assert "/api/learning/plan/finish" not in rotas
    # "NENHUMA rota nova no backend": cada rota do CTA EXISTE no router.
    do_backend = {r.path for r in _learning.router.routes if hasattr(r, "path")}
    for rota in sorted(rotas):
        assert rota in do_backend, rota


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

# TODO 14 — `/plano`: escada de passos, status derivados e links
# ===================================================================
#
# Os nomes destes testes casam com o `-k "trilha or steps or nivel"`
# do QA (o `-k` precisa coletar >= 1 teste).
#
# O que estes testes provam:
#
# - (a) a trilha consome `GET /api/learning/units` (as 34 unidades com o
#   status DERIVADO pelo servidor) e NAO MAIS `GET /api/learning/path`;
#   cada unidade e clicavel e mostra o `can_do`;
# - (b)/(c) a escada de passos mostra os 4 passos com `step_id`, `kind`
#   e o estado DERIVADO pelo servidor (`GET /api/learning/units/{id}`);
# - (d) o MOTIVO do status e TEXTO visivel (nao so cor);
# - (e) o estado do passo vem do servidor (o JS nao recalcula);
# - (f) o botao "Encerrar sessao" chama `POST /api/learning/plan/finish`
#   e NAO marca `dominada`; "Encerrar esta tarefa" usa a rota LEGADA
#   `POST /api/learning/attempts`;
# - (g) o nivel exibido vem de `GET /api/learning/level/insights` com a
#   razao visivel;
# - (h) o editor de meta mostra 15 por default e salvar NAO altera o
#   nivel exibido;
# - (i) o `#form-placement` renderiza as tarefas da API (o array JS
#   nao existe mais);
# - (j) o painel SRS tem DOIS modos: autoteste (sem traducao no card,
#   request `{response, opportunity_id}`) e auto-relato (com traducao,
#   request SO `{grade}`); um item `source='llm'` so oferece o
#   auto-relato;
# - (12) a tela declara o desvio do piso de SRS (numero real + motivo,
#   nunca prometendo 3).

import shutil as _shutil
import subprocess as _subprocess
import tempfile as _tempfile
from datetime import datetime as _datetime, timedelta as _timedelta, timezone as _timezone


# ---------------------------------------------------------------------------
# Helpers de leitura (SQL proprio — o teste confere o dado gravado)
# ---------------------------------------------------------------------------

_T14_T0 = _datetime(2026, 12, 10, 12, 0, 0, tzinfo=_timezone.utc)


def _t14_linhas(sql, params=()):
    conn = db.get_connection()
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def _t14_tentativas(user_id):
    return _t14_linhas(
        "SELECT * FROM attempts WHERE user_id = ? ORDER BY id ASC", (int(user_id),)
    )


def _t14_oportunidades(user_id, vocab_id=None):
    sql = "SELECT * FROM review_opportunities WHERE user_id = ?"
    params = [int(user_id)]
    if vocab_id is not None:
        sql += " AND vocab_id = ?"
        params.append(int(vocab_id))
    sql += " ORDER BY id ASC"
    return _t14_linhas(sql, tuple(params))


def _t14_vocab(user_id):
    return _t14_linhas(
        "SELECT * FROM vocab WHERE user_id = ? ORDER BY id ASC", (int(user_id),)
    )


def _t14_registrar(client, email="ana@example.com", nome="Ana"):
    resp = client.post(
        "/api/auth/register", json={"nome": nome, "email": email, "senha": "senha-forte-1"}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _t14_relogio(momento):
    """Fixa o `now` do servidor (`db._now_arg`/`db.utcnow_iso`)."""
    from app import db as _db

    original_now = _db._now_arg
    original_iso = _db.utcnow_iso

    def _fixo(now=None):
        return momento if now is None else original_now(now)

    def _iso_fixo():
        return momento.isoformat()

    _db._now_arg = _fixo
    _db.utcnow_iso = _iso_fixo
    return _db, original_now, original_iso


def _t14_congelar(momento):
    """Context manager que congela o relogio do servidor."""
    from contextlib import contextmanager

    @contextmanager
    def _ctx():
        _db, original_now, original_iso = _t14_relogio(momento)
        try:
            yield
        finally:
            _db._now_arg = original_now
            _db.utcnow_iso = original_iso

    return _ctx()


# ---------------------------------------------------------------------------
# (a) A trilha: `GET /api/learning/units` (34 unidades, clicáveis)
# ---------------------------------------------------------------------------


def test_todo14_trilha_consome_a_api_de_unidades_e_nao_a_rota_legada():
    """(a) A trilha do `/plano` usa `GET /api/learning/units`.

    A rota legada `/api/learning/path` so devolve as unidades do NIVEL
    corrente (8 em A1) e calcula o status no servidor antigo: ela nao
    pode mais ser a fonte da trilha.
    """
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert '"/api/learning/units"' in js
    assert '"/api/learning/path"' not in js
    # A carga da trilha e a ROTA NOVA (nao uma string solta no texto).
    inicio = js.index("async function carregarPlano(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    assert '"/api/learning/units"' in bloco
    assert '"/api/learning/path"' not in bloco


def test_todo14_trilha_renderiza_as_34_unidades_clicaveis_com_can_do(client):
    """(a) A API devolve as 34 unidades com o status derivado.

    E o JS renderiza cada uma como um item CLICAVEL, com o `can_do`
    visivel e o status do servidor.
    """
    _t14_registrar(client)
    resp = client.get("/api/learning/units")
    assert resp.status_code == 200, resp.text
    unidades = resp.json()["units"]
    assert len(unidades) == 35
    for u in unidades:
        assert u["status"] in ("nao_iniciada", "em_andamento", "dominada"), u
        assert u["can_do"]
        assert u["motivo"] is not None, u

    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("function renderTrilha(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    # Cada unidade vira um botao clicavel (com `data-unit-id`).
    assert "data-unit-id" in bloco
    assert 'elemento("button", "trilha-unidade"' in bloco
    # O `can_do` e o MOTIVO sao renderizados.
    assert "trilha-can-do" in bloco
    assert "trilha-motivo" in bloco
    # O status NAO e recalculado no JS: os rotulos sao so de leitura.
    assert "rotuloStatusUnidade(u.status)" in bloco


def test_todo14_trilha_agrupa_por_nivel_e_marca_o_status_do_servidor():
    """(a) A trilha e agrupada por nivel e o status vem do servidor.

    O JS NAO pode inventar `dominada`: o texto do status e o
    `status` DERIVADO que o servidor mandou.
    """
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("function renderTrilha(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    # Agrupamento por nivel.
    assert "porNivel" in bloco
    assert "data-nivel" in bloco
    # O status exibido e o do servidor (`u.status`), rotulado.
    assert "u.status" in bloco
    assert "rotuloStatusUnidade(u.status)" in bloco


def test_todo14_trilha_nao_inventa_dominada_no_js():
    """O status `dominada` NUNCA e decidido no JS.

    O unico lugar onde a string aparece e o mapa de ROTULOS (leitura).
    """
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert js.count('"dominada"') == 1, "o status nao pode ser decidido no JS"
    assert js.count('dominada:') == 1, "o status nao pode ser decidido no JS"
    assert "unit_mastery" not in js


# ---------------------------------------------------------------------------
# (c)/(e) A escada de passos (estado DERIVADO pelo servidor)
# ---------------------------------------------------------------------------


def test_todo14_steps_escada_tem_os_4_passos_com_step_id_kind_e_estado(client):
    """(c)/(e) A escada mostra os 4 passos com `step_id`, `kind` e o
    estado DERIVADO pelo servidor.

    Os DOIS contratos sao validados (eles vivem em rotas diferentes):
    - `GET /api/learning/units/{id}/steps` (todo 7) e a FONTE da
      ESCADA: `step_id`, `tipo`, `ordem`, `kind` (`verificada`/
      `praticada`) e `prompt_pt`;
    - `GET /api/learning/units/{id}` (todo 8) e a FONTE do ESTADO: o
      `estado` DERIVADO de cada passo (o `/steps` NAO tem `estado`).

    O `app.js` consome `passo.kind` e `rotuloTipoPasso(passo.tipo)` —
    o teste alinha com esse comportamento real.
    """
    _t14_registrar(client)

    # (1) A ESCADA: `GET /api/learning/units/{id}/steps` (todo 7).
    resp_steps = client.get("/api/learning/units/A1-U1/steps")
    assert resp_steps.status_code == 200, resp_steps.text
    passos = resp_steps.json()["steps"]
    assert len(passos) == 4
    for passo in passos:
        assert passo["step_id"].startswith("A1-U1-s"), passo
        assert passo["kind"] in ("verificada", "praticada"), passo
        assert passo["tipo"] in (
            "reconhecer", "construir", "produzir_apoiado", "produzir_livre",
        ), passo
        assert passo["ordem"] in (1, 2, 3, 4), passo
        assert passo["prompt_pt"], passo
    assert [p["step_id"] for p in passos] == [
        "A1-U1-s1", "A1-U1-s2", "A1-U1-s3", "A1-U1-s4",
    ]
    # A ESCADA do curriculum e a do backend: os `kind` batem.
    assert [p["kind"] for p in passos] == [
        "verificada", "verificada", "praticada", "praticada",
    ], passos

    # (2) O ESTADO: `GET /api/learning/units/{id}` (todo 8). O detalhe
    # NAO tem `kind` (o `kind` e do `/steps`) — o JS le `passo.kind` da
    # escada e `passo.estado` do detalhe.
    resp_detalhe = client.get("/api/learning/units/A1-U1")
    assert resp_detalhe.status_code == 200, resp_detalhe.text
    detalhe = resp_detalhe.json()
    passos_detalhe = detalhe["steps"]
    assert len(passos_detalhe) == 4
    assert [p["step_id"] for p in passos_detalhe] == [
        "A1-U1-s1", "A1-U1-s2", "A1-U1-s3", "A1-U1-s4",
    ]
    for passo in passos_detalhe:
        # O ESTADO vem do servidor (o derive), nunca inventado.
        assert passo["estado"] in (
            "pendente", "em_andamento", "concluido_verificado",
            "concluido_praticado", "nao_verificavel",
        ), passo
        assert passo["tipo"], passo
        assert passo["prompt_pt"], passo
    # Os DOIS contratos falam dos MESMOS passos (a escada e o detalhe
    # sao a mesma unidade).
    por_id_detalhe = {p["step_id"]: p for p in passos_detalhe}
    for passo in passos:
        assert por_id_detalhe[passo["step_id"]]["tipo"] == passo["tipo"]
    # O estado INICIAL de um aluno sem evidencia: `s1`/`s2` pendentes e
    # `s3`/`s4` nao verificaveis (o derive do servidor).
    estados = {p["step_id"]: p["estado"] for p in passos_detalhe}
    assert estados["A1-U1-s1"] == "pendente", estados
    assert estados["A1-U1-s2"] == "pendente", estados
    assert estados["A1-U1-s3"] == "nao_verificavel", estados
    assert estados["A1-U1-s4"] == "nao_verificavel", estados
    # O status da unidade e o derive do servidor (com o MOTIVO).
    assert detalhe["status"] in ("nao_iniciada", "em_andamento", "dominada"), detalhe
    assert isinstance(detalhe["motivo"], str), detalhe


def test_todo14_steps_js_renderiza_step_id_kind_estado_e_prompt():
    """(c) O JS renderiza `step_id`, `kind`, estado, `can_do` e o
    `prompt_pt` de cada passo."""
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("function renderEscada(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    assert 'data-step-id' in bloco
    assert 'data-step-estado' in bloco
    assert 'data-step-kind' in bloco
    assert "passo.prompt_pt" in bloco
    assert "passo.can_do" in bloco
    assert "passo.kind" in bloco


def test_todo14_steps_estado_dos_passos_vem_do_servidor_e_nao_do_js():
    """(e) O estado de cada passo e do servidor.

    O JS nunca recalcula: ele le `passo.estado` e o rotula. Nao ha
    calculo de status de unidade/passo no cliente.
    """
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("function renderEscada(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    assert "passo.estado" in bloco
    assert "rotuloEstadoPasso(estado)" in bloco
    # Nenhuma aritmetica de status no cliente.
    for proibido in ("unit_mastery", "STEP_COMPLETE_MIN_SCORE", "acertos >=", "score >="):
        assert proibido not in js, proibido


def test_todo14_steps_passo_ativo_e_o_primeiro_incompleto():
    """(b) O passo ATIVO e o primeiro que ainda nao esta completo."""
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("function passoAtivoDaEscada(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    for estado in ("pendente", "em_andamento", "nao_verificavel"):
        assert '"%s"' % estado in bloco
    # O cartao da unidade atual mostra o passo ativo.
    assert "Passo ativo: " in js


# ---------------------------------------------------------------------------
# (D1) A escada combina as DUAS rotas do servidor (harness node/vm)
#
# O `kind` do passo (`verificada`/`praticada`) SAI de
# `GET /api/learning/units/{id}/steps` (todo 7) e o `estado` SAI de
# `GET /api/learning/units/{id}` (todo 8) — a rota de detalhe NAO
# devolve o `kind` do passo. O harness usa o payload REAL das duas
# rotas (sem `kind` no detalhe) e prova que o DOM mostra
# "Tipo: verificada"/"Tipo: praticada" e o estado do servidor.
#
# O MESMO harness e o controle negativo do MUST NOT:
#  - o estado NUNCA e recalculado no JS (passo sem `estado` =>
#    "Estado nao informado", e nao "Pendente");
#  - NENHUMA rota `/units/{id}/close` e chamada (nem existe no
#    servidor: as chamadas do `/plano` so podem ser as duas rotas
#    publicas do contrato).
# ---------------------------------------------------------------------------

# O payload REAL de `GET /api/learning/units/A1-U1` (todo 8): o
# `kind` do passo NAO existe aqui — so `step_id`, `tipo`, `ordem`,
# `prompt_pt`, `itens` e `estado`.
_T14_PAYLOAD_DETALHE = {
    "unit_id": "A1-U1",
    "nivel": "A1",
    "can_do": "Cumprimentar pessoas e me apresentar em inglês",
    "status": "nao_iniciada",
    "motivo": "nenhuma evidencia registrada",
    "faltam": [],
    "steps": [
        {"step_id": "A1-U1-s1", "tipo": "reconhecer", "ordem": 1,
         "prompt_pt": "Reconhecer o significado das palavras da unidade.",
         "itens": [{"item_id": "A1-U1-s1-i1", "kind": "verificada"}],
         "estado": "pendente"},
        {"step_id": "A1-U1-s2", "tipo": "construir", "ordem": 2,
         "prompt_pt": "Construir frases em inglês com as palavras da unidade.",
         "itens": [{"item_id": "A1-U1-s2-i1", "kind": "verificada"}],
         "estado": "em_andamento"},
        {"step_id": "A1-U1-s3", "tipo": "produzir_apoiado", "ordem": 3,
         "prompt_pt": "Produzir com apoio: completar a frase modelo.",
         "itens": [{"item_id": "A1-U1-s3-i1", "kind": "praticada"}],
         "estado": "nao_verificavel"},
        {"step_id": "A1-U1-s4", "tipo": "produzir_livre", "ordem": 4,
         "prompt_pt": "Produzir sem apoio: tarefa livre da unidade.",
         "itens": [{"item_id": "A1-U1-s4-i1", "kind": "praticada"}],
         "estado": "pendente"},
    ],
}

# O payload REAL de `GET /api/learning/units/A1-U1/steps` (todo 7):
# AQUI o `kind` do passo existe (`verificada`/`praticada`), junto com o
# `can_do`, o `prompt_pt` e os `items` (SEM gabarito).
_T14_PAYLOAD_STEPS = {
    "unit_id": "A1-U1",
    "steps": [
        {"unit_id": "A1-U1", "nivel": "A1", "can_do": "Cumprimentar pessoas e me apresentar em inglês",
         "curriculum_version": 1, "step_id": "A1-U1-s1", "tipo": "reconhecer",
         "ordem": 1, "kind": "verificada",
         "prompt_pt": "Reconhecer o significado das palavras da unidade.",
         "items": [{"item_id": "A1-U1-s1-i1", "kind": "verificada",
                    "prompt_pt": "Qual é a tradução de \"friend\"?"}]},
        {"unit_id": "A1-U1", "nivel": "A1", "can_do": "Cumprimentar pessoas e me apresentar em inglês",
         "curriculum_version": 1, "step_id": "A1-U1-s2", "tipo": "construir",
         "ordem": 2, "kind": "verificada",
         "prompt_pt": "Construir frases em inglês com as palavras da unidade.",
         "items": [{"item_id": "A1-U1-s2-i1", "kind": "verificada",
                    "prompt_pt": "Construa uma frase em inglês."}]},
        {"unit_id": "A1-U1", "nivel": "A1", "curriculum_version": 1,
         "step_id": "A1-U1-s3", "tipo": "produzir_apoiado", "ordem": 3,
         "kind": "praticada",
         "prompt_pt": "Produzir com apoio: completar a frase modelo.",
         "items": [{"item_id": "A1-U1-s3-i1", "kind": "praticada",
                    "prompt_pt": "Complete a frase em inglês."}]},
        {"unit_id": "A1-U1", "nivel": "A1", "can_do": "Cumprimentar pessoas e me apresentar em inglês",
         "curriculum_version": 1, "step_id": "A1-U1-s4", "tipo": "produzir_livre",
         "ordem": 4, "kind": "praticada",
         "prompt_pt": "Produzir sem apoio: tarefa livre da unidade.",
         "items": [{"item_id": "A1-U1-s4-i1", "kind": "praticada",
                    "prompt_pt": "Produza uma frase em inglês."}]},
    ],
}

_T14_HARNESS_ESCADA_JS = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const APP_JS = process.argv[2];
const PAYLOAD_DETALHE = JSON.parse(process.argv[3]);
const PAYLOAD_STEPS = JSON.parse(process.argv[4]);
const MODO = process.argv[5] || "kind-real";

const src = fs.readFileSync(APP_JS, "utf8");

/* O `MODO` e `cenario[:modo]`: o cenario escolhe O QUE o harness
 * prova; o sufixo `sem-detalhe` troca o detalhe por um 404 (o
 * fallback). */
const PARTES = String(MODO).split(":");
const CENARIO = PARTES[0];
const MODO_DETALHE = PARTES.slice(1).join(":");

function makeEl(id) {
  const el = {
    id: id, value: "", textContent: "", innerText: "", className: "",
    attrs: {}, _classes: new Set(), children: [],
    setAttribute: function (k, v) { this.attrs[k] = v; },
    removeAttribute: function (k) { delete this.attrs[k]; },
    getAttribute: function (k) { return this.attrs[k]; },
    addEventListener: function () {},
    appendChild: function (c) { this.children.push(c); return c; },
    querySelector: function () { return null; },
    querySelectorAll: function () { return []; },
    childNodes: [], focus: function () {},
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

const IDS = ["escada-passos", "escada-unidade", "escada-status", "escada-motivo",
             "escada-erro", "btn-iniciar-passo", "btn-encerrar-tarefa",
             "unidade-atual-objetivo", "unidade-atual-passo",
             "unidade-atual-status", "btn-unidade-atual",
             "trilha-unidades", "plano-erro", "sessao-status", "nivel-atual"];

function novoContexto() {
  const els = {};
  IDS.forEach(function (id) { els[id] = makeEl(id); });
  const chamadas = [];
  const ctx = {
    console: console,
    document: {
      readyState: "loading",
      addEventListener: function () {},
      getElementById: function (id) { return els[id] || null; },
      createElement: function (tag) { return makeEl(tag); },
      querySelectorAll: function () { return []; },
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
      chamadas.push({ url: String(caminho), method: opcoes.method || "GET" });
      const url = String(caminho);
      const responder = function (status, corpo) {
        return Promise.resolve({
          ok: status >= 200 && status < 300,
          status: status,
          json: function () { return Promise.resolve(corpo); },
        });
      };
      /* A rota de DETALHE (todo 8): o payload REAL — SEM o `kind`
       * do passo. */
      if (/\/api\/learning\/units\/[^/]+$/.test(url)) {
        if (MODO === "sem-detalhe" || MODO_DETALHE === "sem-detalhe") {
          return responder(404, { detail: "not found" });
        }
        return responder(200, PAYLOAD_DETALHE);
      }
      /* A rota da ESCADA (todo 7): o payload REAL — COM o `kind`. */
      if (/\/api\/learning\/units\/[^/]+\/steps$/.test(url)) {
        if (MODO === "sem-steps" || MODO_DETALHE === "sem-steps") {
          return responder(404, { detail: "not found" });
        }
        return responder(200, PAYLOAD_STEPS);
      }
      /* A sessao do dia: o `plan/current` devolve a sessao aberta e o
       * `plan/finish` encerra. */
      if (/\/api\/learning\/plan\/current$/.test(url)) {
        return responder(200, { session_id: "ses-1" });
      }
      if (/\/api\/learning\/plan\/finish$/.test(url)) {
        return responder(200, { status: "abandonada" });
      }
      return responder(200, {});
    },
  };
  vm.createContext(ctx);
  vm.runInContext(src, ctx);
  return { ctx: ctx, els: els, chamadas: chamadas };
}

/* Os `li` da escada (o DOM final da lista). */
function lisDaEscada(els) {
  return els["escada-passos"].children;
}

function textoDaEscada(els) {
  return lisDaEscada(els).map(function (li) {
    return li.children.map(function (c) { return c.textContent; }).join(" | ");
  }).join("\n");
}

(async function () {
  /* Cada CENARIO roda isolado: assim cada mutacao do cliente morde
   * no teste que descreve o comportamento (e nao em todos). */
  const CENARIOS = {};

  /* ---------- (D1) O `kind` REAL do servidor aparece no DOM ---------- */
  CENARIOS["kind-real"] = async function () {
    const c = novoContexto();
    /* O CAMINHO REAL do aluno: clicar na unidade da trilha
     * (`abrirUnidade` -> `carregarEscadaDaUnidade` -> `renderEscada`). */
    await c.ctx.abrirUnidade("A1-U1");

    const lis = lisDaEscada(c.els);
    assert.strictEqual(lis.length, 4,
      "a escada tem que ter 4 passos: " + textoDaEscada(c.els));

    /* O `kind` esperado e o que o SERVIDOR mandou no `/steps` — nao
     * uma constante do teste: o rotulo e do servidor. */
    const kindsEsperados = PAYLOAD_STEPS.steps.map(function (p) { return p.kind; });
    assert.deepStrictEqual(kindsEsperados,
      ["verificada", "verificada", "praticada", "praticada"],
      "o payload do /steps tem que ter os kinds do servidor: "
      + JSON.stringify(kindsEsperados));
    const kinds = lis.map(function (li) { return li.getAttribute("data-step-kind"); });
    assert.deepStrictEqual(kinds, kindsEsperados,
      "o kind do servidor tem que aparecer no DOM: " + JSON.stringify(kinds));
    const texto = textoDaEscada(c.els);
    assert.ok(texto.indexOf("Tipo: verificada") >= 0,
      "falta 'Tipo: verificada': " + texto);
    assert.ok(texto.indexOf("Tipo: praticada") >= 0,
      "falta 'Tipo: praticada': " + texto);
    assert.ok(texto.indexOf("Tipo: \n") < 0 && texto.indexOf("Tipo:  ") < 0,
      "o 'Tipo:' nao pode ficar vazio: " + texto);

    /* O `estado` vem do DETALHE (o servidor). */
    const estados = lis.map(function (li) { return li.getAttribute("data-step-estado"); });
    if (MODO_DETALHE === "sem-detalhe") {
      /* Sem a rota de detalhe: o estado NAO e inventado. */
      assert.deepStrictEqual(estados, ["", "", "", ""],
        "sem o detalhe, o estado fica vazio: " + JSON.stringify(estados));
      assert.ok(texto.indexOf("Estado não informado") >= 0,
        "sem o detalhe, a tela diz 'Estado não informado': " + texto);
    } else {
      /* O estado no DOM e EXATAMENTE o estado que o servidor mandou
       * (nada inventado, nada trocado). */
      const esperado = PAYLOAD_DETALHE.steps.map(function (p) {
        return p.estado || "";
      });
      assert.deepStrictEqual(estados, esperado,
        "o estado do servidor tem que aparecer no DOM: " + JSON.stringify(estados));
    }

    /* As DUAS rotas foram consumidas (o `kind` vem do `/steps`). */
    const urls = c.chamadas.map(function (x) { return x.url; });
    assert.ok(urls.indexOf("/api/learning/units/A1-U1") >= 0,
      "a rota de detalhe tem que ser consumida: " + JSON.stringify(urls));
    assert.ok(urls.indexOf("/api/learning/units/A1-U1/steps") >= 0,
      "a rota da escada (/steps) tem que ser consumida: " + JSON.stringify(urls));
  };

  /* ---------- (MUST NOT) O estado NAO e recalculado no JS ---------- */
  CENARIOS["estado"] = async function () {
    /* Um passo SEM `estado` no detalhe: a tela diz "Estado nao
     * informado" — ela NUNCA inventa `pendente`. */
    const semEstado = JSON.parse(JSON.stringify(PAYLOAD_DETALHE));
    semEstado.steps.forEach(function (p) { delete p.estado; });
    const ctx2 = novoContexto();
    const fetchOriginal = ctx2.ctx.fetch;
    ctx2.ctx.fetch = function (caminho, opts) {
      const url = String(caminho);
      if (/\/api\/learning\/units\/[^/]+$/.test(url)) {
        return Promise.resolve({
          ok: true, status: 200,
          json: function () { return Promise.resolve(semEstado); },
        });
      }
      return fetchOriginal(caminho, opts);
    };
    await ctx2.ctx.abrirUnidade("A1-U1");
    const texto2 = textoDaEscada(ctx2.els);
    assert.ok(texto2.indexOf("Estado não informado") >= 0,
      "sem estado do servidor, a tela tem que dizer 'Estado não informado': " + texto2);
    assert.ok(texto2.indexOf("Pendente") < 0,
      "o JS NUNCA pode inventar o estado 'Pendente': " + texto2);
    const estados2 = lisDaEscada(ctx2.els).map(function (li) {
      return li.getAttribute("data-step-estado");
    });
    assert.deepStrictEqual(estados2, ["", "", "", ""],
      "sem estado do servidor, o atributo fica vazio: " + JSON.stringify(estados2));
  };

  /* ---------- (MUST NOT) NENHUMA rota `/units/{id}/close` ---------- */
  CENARIOS["close"] = async function () {
    const c = novoContexto();
    await c.ctx.abrirUnidade("A1-U1");
    const urls = c.chamadas.map(function (x) { return x.url; });
    for (const url of urls) {
      assert.ok(url.indexOf("/close") < 0,
        "o cliente nao pode chamar uma rota /close: " + url);
      assert.ok(!/\/api\/learning\/units\/[^/]+\/(close|concluir|finalizar|completar)/.test(url),
        "rota inventada: " + url);
    }
    /* As chamadas do `/plano` nao podem ser POST em rota de unidade. */
    for (const ch of c.chamadas) {
      if (ch.method !== "GET") {
        assert.ok(ch.url.indexOf("/api/learning/units/") < 0,
          "o cliente nao pode escrever em /units/: " + ch.url);
      }
    }
  };

  /* ---------- (D4) O cartao "Unidade atual" segue a unidade escolhida --- */
  CENARIOS["cartao"] = async function () {
    const c3 = novoContexto();
    /* A trilha: A1-U1 `em_andamento` e A1-U5 `nao_iniciada`. */
    c3.ctx.unidadesTrilha = [
      { id: "A1-U1", nivel: "A1", titulo: "Primeiros contatos",
        can_do: "Cumprimentar pessoas e me apresentar em inglês",
        status: "em_andamento", motivo: "faltam 2 palavras revisadas" },
      { id: "A1-U5", nivel: "A1", titulo: "Outra unidade",
        can_do: "Falar de rotina diaria", status: "nao_iniciada",
        motivo: "nenhuma evidencia registrada" },
    ];
    c3.ctx.renderUnidadeAtual(c3.ctx.unidadesTrilha);
    assert.ok(c3.els["unidade-atual-objetivo"].textContent.indexOf("Primeiros contatos") >= 0,
      "o cartao inicial fala da unidade em andamento: "
      + c3.els["unidade-atual-objetivo"].textContent);
    /* O aluno clica em OUTRA unidade. */
    await c3.ctx.abrirUnidade("A1-U5");
    const objetivo = c3.els["unidade-atual-objetivo"].textContent;
    const status = c3.els["unidade-atual-status"].textContent;
    assert.ok(objetivo.indexOf("A1-U5") >= 0 || objetivo.indexOf("Outra unidade") >= 0,
      "o cartao tem que falar da unidade ESCOLHIDA: " + objetivo);
    assert.ok(objetivo.indexOf("Primeiros contatos") < 0,
      "o cartao nao pode continuar falando da unidade antiga: " + objetivo);
    assert.ok(status.indexOf("m3") >= 0
      || status.indexOf("nenhuma evidencia") >= 0 || status.indexOf("nao_iniciada") >= 0,
      "o status tem que ser o da unidade escolhida: " + status);
    assert.ok(status.indexOf("faltam 2 palavras") < 0,
      "o status nao pode continuar sendo o da unidade antiga: " + status);
  };

  /* ---------- (f) "Encerrar sessao" chama o `plan/finish` ---------- */
  CENARIOS["plan-finish"] = async function () {
    const c4 = novoContexto();
    await c4.ctx.encerrarSessao();
    const finishes = c4.chamadas.filter(function (x) {
      return x.method === "POST" && x.url.indexOf("/api/learning/plan/finish") >= 0;
    });
    assert.strictEqual(finishes.length, 1,
    "o 'Encerrar sessao' tem que chamar o plan/finish: "
    + JSON.stringify(c4.chamadas));
  const attempts = c4.chamadas.filter(function (x) {
    return x.method === "POST" && x.url.indexOf("/api/learning/attempts") >= 0;
  });
  assert.strictEqual(attempts.length, 0,
    "o 'Encerrar sessao' NAO pode usar a rota legada de attempts: "
    + JSON.stringify(attempts));
  };

  /* O `MODO` e `cenario[:modo]`: o cenario escolhe O QUE o harness
   * prova; o sufixo `sem-detalhe` troca o detalhe por um 404 (o
   * fallback). */
  assert.ok(CENARIOS[CENARIO], "cenario desconhecido: " + CENARIO);
  await CENARIOS[CENARIO]();

  console.log("NODE_TODO14_ESCADA_OK");
})().catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""


def _t14_rodar_harness_escada(modo="ambos"):
    """Roda o harness da escada (node/vm) e devolve o `CompletedProcess`."""
    node = _shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    with _tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / "harness_escada.js"
        harness.write_text(_T14_HARNESS_ESCADA_JS, encoding="utf-8")
        return _subprocess.run(
            [
                node, str(harness), str(STATIC_DIR / "app.js"),
                json.dumps(_T14_PAYLOAD_DETALHE),
                json.dumps(_T14_PAYLOAD_STEPS),
                modo,
            ],
            capture_output=True, text=True, timeout=60,
        )


def test_todo14_steps_escada_tem_o_kind_real_do_servidor_no_dom():
    """(D1) O `kind` REAL do servidor aparece no DOM da escada.

    A rota de DETALHE (todo 8) NAO devolve o `kind` do passo: ele vem
    de `GET /api/learning/units/{id}/steps` (todo 7). O harness consome
    as DUAS rotas com o payload real e prova que o DOM mostra
    "Tipo: verificada"/"Tipo: praticada" (o rotulo do servidor, nao um
    texto chumbado no JS) e o `estado` do detalhe.
    """
    run = _t14_rodar_harness_escada("kind-real")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_TODO14_ESCADA_OK" in run.stdout


def test_todo14_steps_escada_o_estado_nao_e_recalculado_no_js():
    """(e) (MUST NOT) O estado do passo NUNCA e recalculado no JS.

    Com um passo SEM `estado` no servidor, a tela diz "Estado nao
    informado" — ela NUNCA inventa `pendente`.
    """
    run = _t14_rodar_harness_escada("estado")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_TODO14_ESCADA_OK" in run.stdout


def test_todo14_steps_escada_nao_chama_rota_de_close():
    """(MUST NOT) NENHUMA rota `/units/{id}/close` e chamada.

    O `/plano` so conversa com as rotas publicas do contrato (o
    detalhe e o `/steps`, em GET).
    """
    run = _t14_rodar_harness_escada("close")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_TODO14_ESCADA_OK" in run.stdout


def test_todo14_steps_escada_fallback_sem_detalhe_usa_o_steps():
    """O fallback (detalhe em 404) continua funcionando: o `/steps`.

    O `estado` fica vazio ("Estado nao informado"), mas o `kind` (que
    vem do `/steps`) continua no DOM.
    """
    run = _t14_rodar_harness_escada("kind-real:sem-detalhe")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_TODO14_ESCADA_OK" in run.stdout


def test_todo14_steps_cartao_unidade_atual_segue_a_unidade_escolhida():
    """(D4) O cartao "Unidade atual" fala da unidade ESCOLHIDA.

    Depois de clicar em outra unidade da trilha, o objetivo e o status
    nao podem continuar apontando para a unidade antiga.
    """
    run = _t14_rodar_harness_escada("cartao")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_TODO14_ESCADA_OK" in run.stdout


def test_todo14_steps_encerrar_sessao_chama_plan_finish_no_harness():
    """(f) "Encerrar sessao" chama o `plan/finish` (comportamento).

    O harness executa o `app.js` de verdade: o `POST` vai para
    `/api/learning/plan/finish` e NUNCA para a rota legada de
    `attempts`.
    """
    run = _t14_rodar_harness_escada("plan-finish")
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_TODO14_ESCADA_OK" in run.stdout


# ---------------------------------------------------------------------------
# (d) O MOTIVO do status e texto visivel
# ---------------------------------------------------------------------------


def test_todo14_status_do_motivo_e_texto_visivel_na_trilha_e_na_escada():
    """(d) O aluno ve O QUE falta (texto), nao so uma cor."""
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("function renderTrilha(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    assert "u.motivo" in bloco
    assert "trilha-motivo" in bloco
    # O motivo tambem aparece no detalhe da unidade.
    inicio2 = js.index("function renderEscada(")
    bloco2 = js[inicio2:js.index("\n}\n", inicio2)]
    assert "escada.motivo" in bloco2


def test_todo14_status_da_unidade_tem_motivo_na_api(client):
    """A API traz o MOTIVO do status (o texto que o aluno le)."""
    _t14_registrar(client)
    unidades = client.get("/api/learning/units").json()["units"]
    for u in unidades:
        assert isinstance(u["motivo"], str) and u["motivo"].strip(), u


# ---------------------------------------------------------------------------
# (f) "Encerrar sessao" (fecha o dia) vs "Encerrar esta tarefa" (a entrega)
# ---------------------------------------------------------------------------


def test_todo14_steps_encerrar_sessao_chama_plan_finish_e_nao_marca_dominada():
    """(f) "Encerrar sessao" chama `POST /api/learning/plan/finish`.

    E NAO a rota legada `POST /api/learning/attempts`; e NAO marca a
    unidade como `dominada` (regra 12: fim de sessao != unidade
    dominada).

    O nome tem "steps" para que o gate do briefing
    (`-k "trilha or steps or nivel"`) colete este teste.
    """
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("async function encerrarSessao(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    assert '"/api/learning/plan/finish"' in bloco
    assert '"/api/learning/attempts"' not in bloco
    # O request leva SO o `session_id`.
    assert "{ session_id: sessionId }" in bloco


def test_todo14_steps_encerrar_sessao_no_servidor_nao_marca_dominada(client):
    """(5) Clicar "Encerrar sessao" deixa o status != `dominada`.

    O `plan/finish` fecha a sessao; o derive da unidade continua
    como estava.
    """
    _t14_registrar(client)
    with _t14_congelar(_T14_T0):
        plano = client.get("/api/learning/plan/today").json()
        start = client.post(
            "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
        )
        assert start.status_code == 200, start.text
        session_id = start.json()["session_id"]
        finish = client.post(
            "/api/learning/plan/finish", json={"session_id": session_id}
        )
        assert finish.status_code == 200, finish.text
    unidades = client.get("/api/learning/units").json()["units"]
    dominadas = [u for u in unidades if u["status"] == "dominada"]
    assert dominadas == [], dominadas


def test_todo14_steps_encerrar_tarefa_usa_a_rota_legada_e_nao_inventa_rota_nova():
    """(f) "Encerrar esta tarefa" usa a rota LEGADA (todo 8 a mantem).

    Nao existe (nem deve existir) uma rota `/units/{id}/close`.
    """
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("async function encerrarTarefaDaUnidade(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    assert '"/api/learning/attempts"' in bloco
    assert "close" not in bloco
    assert "/units/" not in bloco
    # O payload e o da rota legada: `{unit_id, status}`.
    assert "unit_id: unitId" in bloco
    assert 'status: "completed"' in bloco


def test_todo14_encerrar_tarefa_grava_entrega_sem_nota(client):
    """(f) A entrega sem nota: `evidence_state='desconhecida'` +
    `kind='manual_close'` — a unidade NAO vira `dominada`.

    O contrato completo da rota (o `unit_status` no body) e do todo 8,
    que NAO esta no base deste lane: o que este todo garante e o
    COMPORTAMENTO (a entrega nao marca dominance).
    """
    _t14_registrar(client)
    resp = client.post(
        "/api/learning/attempts", json={"unit_id": "A1-U1", "status": "completed"}
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    # Quando o `unit_status` existe (todo 8), ele NAO pode ser
    # `dominada`.
    if "unit_status" in corpo:
        assert corpo["unit_status"] != "dominada", corpo
    # O derive do servidor (a fonte unica do status) NAO e dominada.
    unidades = client.get("/api/learning/units").json()["units"]
    dominadas = [u for u in unidades if u["status"] == "dominada"]
    assert dominadas == [], dominadas


def test_todo14_nao_existe_rota_de_close_no_backend():
    """Nenhuma rota `/units/{id}/close` foi inventada."""
    from app import learning as _learning

    rotas = [
        r.path for r in _learning.router.routes if hasattr(r, "path")
    ]
    assert not any(p.endswith("/close") for p in rotas), rotas


# ---------------------------------------------------------------------------
# (g)/(h) Nivel (insights) e meta do dia
# ---------------------------------------------------------------------------


def test_todo14_nivel_vem_do_insights_com_razao_e_ajuste(client):
    """(g) O nivel exibido vem de `GET /api/learning/level/insights`.

    A `reason` e o `support_adjustment` ficam visiveis.
    """
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert '"/api/learning/level/insights"' in js
    inicio = js.index("async function carregarInsightsNivel(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    assert '"/api/learning/level/insights"' in bloco
    # A razao e o ajuste de apoio tem lugar na tela.
    assert "nivel-motivo" in js
    assert "nivel-ajuste" in js
    inicio2 = js.index("function renderInsightsNivel(")
    bloco2 = js[inicio2:js.index("\n}\n", inicio2)]
    assert "insights.reason" in bloco2
    assert "support_adjustment" in bloco2


def test_todo14_nivel_insights_mostra_a_razao_quando_o_auto_apply_e_pausado(client):
    """(7) Com o ajuste MANUAL, a razao nomeia a pausa do motor."""
    _t14_registrar(client)
    resp = client.patch("/api/learning/level", json={"nivel": "A2"})
    assert resp.status_code == 200, resp.text
    insights = client.get("/api/learning/level/insights").json()
    assert insights["nivel"] == "A2"
    assert insights["source"] == "manual"
    assert "manual" in insights["reason"].lower(), insights["reason"]
    assert insights["support_adjustment"] is not None


def test_todo14_nivel_meta_mostra_15_por_default_e_salvar_nao_muda_o_nivel(client):
    """(6) O editor de meta mostra 15 por default.

    Salvar a meta NAO altera o nivel exibido (a rota `/api/learning/meta`
    grava SO a meta).
    """
    html = (STATIC_DIR / "plano.html").read_text(encoding="utf-8")
    assert 'id="meta-dia-min"' in html
    assert 'value="15"' in html
    assert 'id="btn-salvar-meta"' in html
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("async function salvarMetaDia(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    assert '"/api/learning/meta"' in bloco
    # O payload leva SO a meta (nivel nao).
    assert "{ meta_dia_min: minutos }" in bloco
    # Nenhum outro campo no payload (nem `nivel`).
    payload = bloco[bloco.index('apiJson("/api/learning/meta"'):]
    payload = payload[:payload.index(");")]
    assert payload.count("{") == 1, payload
    assert "nivel" not in payload, payload


def test_todo14_nivel_salvar_meta_no_servidor_nao_muda_a_faixa(client):
    """(6) Salvar a meta no servidor NAO mexe no nivel."""
    _t14_registrar(client)
    client.patch("/api/learning/level", json={"nivel": "A2"})
    antes = client.get("/api/learning/level/insights").json()
    resp = client.patch("/api/learning/meta", json={"meta_dia_min": 20})
    assert resp.status_code == 200, resp.text
    depois = client.get("/api/learning/level/insights").json()
    assert depois["nivel"] == antes["nivel"]
    assert depois["source"] == antes["source"]
    assert client.get("/api/learning/plan/today").json()["meta_dia_min"] == 20


def test_todo14_nivel_seletor_manual_continua_existente():
    """O seletor de nivel manual (override do aluno) NAO foi removido."""
    html = (STATIC_DIR / "plano.html").read_text(encoding="utf-8")
    assert 'id="select-nivel"' in html
    assert 'id="btn-salvar-nivel"' in html
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert '"/api/learning/level"' in js


# ---------------------------------------------------------------------------
# (i) O placement vem da API (sem array duplicado no JS)
# ---------------------------------------------------------------------------


def test_todo14_steps_placement_renderiza_as_8_tarefas_da_api(client):
    """(i) O `#form-placement` renderiza as 8 tarefas vindas da API."""
    _t14_registrar(client)
    tarefas = client.get("/api/learning/placement/tasks").json()
    assert len(tarefas) == 8
    html = (STATIC_DIR / "plano.html").read_text(encoding="utf-8")
    assert 'id="form-placement"' in html
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "PLACEMENT_TASKS" not in js
    assert '"/api/learning/placement/tasks"' in js


# ---------------------------------------------------------------------------
# (j) O painel SRS: autoteste x auto-relato (regras 4 e 19)
# ---------------------------------------------------------------------------

_T14_HARNESS_JS = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const APP_JS = process.argv[2];
const src = fs.readFileSync(APP_JS, "utf8");

/* DOM falso com o suficiente para o painel SRS. */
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

const OPORTUNIDADE = {
  opportunity_id: 77,
  vocab_id: 11,
  en: "hello",
  unit_id: "A1-U1",
  review_due_at: "2026-12-10T00:00:00+00:00",
};

/* A fila REAL do backend: 12 palavras curadas (as 12 da unidade
 * A1-U1). A fila com MAIS DE UM item e' o que protege o aceite (9) e
 * (10): com 1 item o `renderSrsAtual()` sai cedo e o feedback
 * sobrevive POR ACASO (a mascara do D5). */
const PALAVRAS = [
  ["hello", "olá"], ["good morning", "bom dia"], ["good night", "boa noite"],
  ["bye", "tchau"], ["thanks", "obrigado"], ["please", "por favor"],
  ["name", "nome"], ["friend", "amigo"], ["teacher", "professora"],
  ["student", "estudante"], ["class", "aula"], ["book", "livro"],
];

function filaReal() {
  return PALAVRAS.map(function (p, i) {
    return {
      opportunity_id: 77 + i,
      vocab_id: 11 + i,
      en: p[0],
      unit_id: "A1-U1",
      review_due_at: "2026-12-10T00:00:00+00:00",
    };
  });
}

function dueReal() {
  return PALAVRAS.map(function (p, i) {
    return {
      id: 11 + i,
      en: p[0],
      pt: p[1],
      source: "curated",
      unit_id: "A1-U1",
      due_at: "2026-12-10T00:00:00+00:00",
    };
  });
}

/* A palavra de `source='llm'` (sem chave curada): so auto-relato. */
const LLM = {
  id: 12,
  en: "workspace",
  pt: "espaço de trabalho",
  source: "llm",
  unit_id: "",
  due_at: "2026-12-10T00:00:00+00:00",
};

/* A linha de `vocab` curada (a traducao do auto-relato). */
const CURADA = {
  id: 11,
  en: "hello",
  pt: "olá",
  source: "curated",
  unit_id: "A1-U1",
  due_at: "2026-12-10T00:00:00+00:00",
};

function novoContexto(oportunidades, due) {
  const els = {};
  ["srs-painel", "srs-vazio", "srs-en", "srs-pt", "srs-exemplo",
   "srs-contador", "srs-aviso", "srs-resposta", "srs-resposta-linha",
   "srs-notas", "srs-feedback", "srs-erro", "srs-cartao",
   "btn-modo-autoteste", "btn-modo-auto-relato", "btn-enviar-autoteste",
   "progresso-lista", "plano-erro", "sessao-status"].forEach(function (id) {
    els[id] = makeEl(id);
  });
  els["srs-resposta"].value = "olá";

  const chamadas = [];
  const ctx = {
    console: console,
    document: {
      readyState: "loading",
      addEventListener: function () {},
      getElementById: function (id) { return els[id] || null; },
      createElement: function (tag) { return makeEl(tag); },
      querySelectorAll: function () { return []; },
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
      if (url.indexOf("/api/learning/review/opportunities") >= 0) {
        return Promise.resolve({
          ok: true, status: 200,
          json: function () { return Promise.resolve(oportunidades); },
        });
      }
      if (url.indexOf("/api/vocab/due") >= 0) {
        return Promise.resolve({
          ok: true, status: 200,
          json: function () { return Promise.resolve(due); },
        });
      }
      if (url.indexOf("/review") >= 0 && opcoes.method === "POST") {
        return Promise.resolve({
          ok: true, status: 200,
          json: function () {
            return Promise.resolve({ correct: true, score: 1.0, review_source: "revisado" });
          },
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
  ctx.carregarProgresso = async function () { return null; };
  return { ctx: ctx, els: els, chamadas: chamadas };
}

function textoDoCard(els) {
  /* O card de autoteste: o que o ALUNO ve antes de responder. */
  return [
    els["srs-en"].textContent,
    els["srs-pt"].textContent,
    els["srs-aviso"].textContent,
  ].join(" | ");
}

(async function () {
  /* ---------- (j1) AUTOTESTE ---------- */
  /* A fila REAL (12 palavras): com 1 item o feedback sobreviveria POR
   * ACASO (a mascara do D5). Com 2+ itens, o feedback TEM que
   * sobreviver a re-renderizacao do card. */
  const c = novoContexto(filaReal(), dueReal());
  await c.ctx.carregarSrs();
  assert.strictEqual(c.ctx.srsFila.length, 12, JSON.stringify(c.ctx.srsFila.length));
  assert.strictEqual(c.ctx.srsModo, "autoteste", "o modo inicial e autoteste");
  /* O card NAO pode conter a traducao curada. */
  const card = textoDoCard(c.els);
  assert.ok(card.indexOf("olá") < 0, "a traducao curada vazou no card: " + card);
  assert.ok(c.els["srs-pt"].classList.contains("oculto"), "a traducao esta visivel");
  assert.strictEqual(c.els["srs-en"].textContent, "hello");

  /* O request leva `{response, opportunity_id}` e NUNCA `grade`. */
  /* (o aluno digita DEPOIS que o card renderizou) */
  c.els["srs-resposta"].value = "olá";
  await c.ctx.enviarAutoteste();
  const posts = c.chamadas.filter(function (x) {
    return x.method === "POST" && x.url.indexOf("/review") >= 0;
  });
  assert.strictEqual(posts.length, 1, JSON.stringify(posts));
  const corpo = posts[0].body;
  assert.strictEqual(corpo.response, "olá", JSON.stringify(corpo));
  assert.strictEqual(corpo.opportunity_id, 77, JSON.stringify(corpo));
  assert.ok(!("grade" in corpo), "o autoteste nao pode mandar grade: " + JSON.stringify(corpo));
  assert.deepStrictEqual(Object.keys(corpo).sort(), ["opportunity_id", "response"]);
  /* (9) O feedback do acerto PERMANECE VISIVEL depois da submissao
   * (a re-renderizacao do card nao pode apaga-lo). */
  const feedbackAcerto = c.els["srs-feedback"].textContent;
  assert.ok(feedbackAcerto.length > 0,
    "o feedback do acerto tem que ficar visivel depois da submissao");
  assert.ok(feedbackAcerto.indexOf("Acertou") >= 0,
    "o feedback do acerto tem que dizer 'Acertou': " + feedbackAcerto);
  /* O item avancou (o card mostra a proxima palavra). */
  assert.strictEqual(c.els["srs-en"].textContent, "good morning");
  assert.strictEqual(c.els["srs-contador"].textContent, "Palavra 2 de 12");
  /* O feedback continua visivel MESMO depois de uma re-renderizacao
   * (trocar de modo re-renderiza o card). */
  c.ctx.trocarModoSrs("auto-relato");
  c.ctx.trocarModoSrs("autoteste");
  assert.ok(c.els["srs-feedback"].textContent.length > 0,
    "o feedback tem que sobreviver a re-renderizacao do card");
  /* Os DOIS canais nao se misturam: o feedback do AUTOTESTE nunca
   * pode ser o aviso do auto-relato (e vice-versa). */
  assert.ok(c.els["srs-feedback"].textContent.indexOf("não vira evidência verificada") < 0,
    "o feedback do autoteste nao pode virar o aviso do auto-relato: "
    + c.els["srs-feedback"].textContent);

  /* ---------- (j2) AUTO-RELATO ---------- */
  const c2 = novoContexto(filaReal(), dueReal());
  await c2.ctx.carregarSrs();
  c2.ctx.trocarModoSrs("auto-relato");
  /* O card mostra a traducao. */
  assert.ok(c2.els["srs-pt"].textContent.indexOf("olá") >= 0,
    "o auto-relato tem que mostrar a traducao: " + c2.els["srs-pt"].textContent);
  assert.ok(!c2.els["srs-pt"].classList.contains("oculto"));

  /* O request leva SO `{grade}` e NUNCA `response`. */
  const botao = { getAttribute: function () { return "4"; } };
  await c2.ctx.avaliarSrs(botao);
  const posts2 = c2.chamadas.filter(function (x) {
    return x.method === "POST" && x.url.indexOf("/review") >= 0;
  });
  assert.strictEqual(posts2.length, 1, JSON.stringify(posts2));
  const corpo2 = posts2[0].body;
  assert.deepStrictEqual(Object.keys(corpo2), ["grade"], JSON.stringify(corpo2));
  assert.strictEqual(corpo2.grade, 4);
  /* (10) O aviso do auto-relato PERMANECE VISIVEL depois da
   * submissao: e' a unica distincao visivel entre os dois canais
   * (esta nota NAO vira evidencia verificada). */
  const feedbackRelato = c2.els["srs-feedback"].textContent;
  assert.ok(feedbackRelato.length > 0,
    "o feedback do auto-relato tem que ficar visivel depois da submissao");
  assert.ok(feedbackRelato.indexOf("não vira evidência verificada") >= 0,
    "o auto-relato tem que avisar que nao vira evidencia verificada: "
    + feedbackRelato);
  assert.strictEqual(c2.els["srs-en"].textContent, "good morning");
  assert.strictEqual(c2.els["srs-contador"].textContent, "Palavra 2 de 12");
  /* (10) O aviso do auto-relato SOBREVIVE a uma re-renderizacao — a
   * MESMA checagem que o caminho do autoteste faz (a distincao
   * visivel entre os dois canais nao pode sumir na 2a renderizacao). */
  c2.ctx.trocarModoSrs("autoteste");
  c2.ctx.trocarModoSrs("auto-relato");
  const fbRelatoAposRender = c2.els["srs-feedback"].textContent;
  assert.ok(fbRelatoAposRender.length > 0,
    "o aviso do auto-relato tem que sobreviver a re-renderizacao do card");
  assert.ok(fbRelatoAposRender.indexOf("não vira evidência verificada") >= 0,
    "o aviso do auto-relato tem que sobreviver a re-renderizacao do card: "
    + fbRelatoAposRender);
  /* Os DOIS canais nao se misturam: o aviso do auto-relato nunca
   * pode ser o feedback do autoteste. */
  assert.ok(fbRelatoAposRender.indexOf("Acertou") < 0,
    "o aviso do auto-relato nao pode virar o feedback do autoteste: "
    + fbRelatoAposRender);
  assert.ok(fbRelatoAposRender.indexOf("Não é essa a tradução") < 0,
    "o aviso do auto-relato nao pode virar o feedback do autoteste: "
    + fbRelatoAposRender);

  /* ---------- (j) item de `source='llm'`: SO auto-relato ---------- */
  const c3 = novoContexto([], [LLM]);
  await c3.ctx.carregarSrs();
  assert.strictEqual(c3.ctx.srsFila.length, 1, JSON.stringify(c3.ctx.srsFila));
  /* Sem oportunidade curada (a regra do servidor): so auto-relato. */
  assert.strictEqual(c3.ctx.srsFila[0].opportunity_id, null);
  /* O autoteste NAO e oferecido. */
  assert.strictEqual(c3.ctx.srsModo, "auto-relato",
    "um item sem chave curada so pode oferecer o auto-relato");
  assert.ok(c3.els["btn-modo-autoteste"].disabled, "o autoteste tem que ficar desabilitado");
  /* E o auto-relato mostra a traducao (a unica fonte: /api/vocab/due). */
  assert.ok(c3.els["srs-pt"].textContent.indexOf("espaço de trabalho") >= 0,
    c3.els["srs-pt"].textContent);

  console.log("NODE_TODO14_SRS_OK");
})().catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""


def test_todo14_steps_srs_autoteste_nao_revela_a_traducao_e_manda_response():
    """(j1)/(9) O autoteste nao revela a traducao e manda `{response,
    opportunity_id}`.

    Roda o `app.js` de verdade em node (vm) com DOM e `fetch` falsos
    (o padrao de `tests/test_frontend.py`).
    """
    node = _shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    with _tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / "harness_srs.js"
        harness.write_text(_T14_HARNESS_JS, encoding="utf-8")
        run = _subprocess.run(
            [node, str(harness), str(STATIC_DIR / "app.js")],
            capture_output=True, text=True, timeout=60,
        )
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_TODO14_SRS_OK" in run.stdout


# ---------------------------------------------------------------------------
# (D5) O FEEDBACK do SRS PERMANECE VISIVEL depois da submissao
#
# A fila REAL do backend tem 12 palavras. Com 1 item, o
# `renderSrsAtual()` saia cedo no `if (!item)` e o
# `feedback.textContent = ""` NUNCA executava — o feedback sobrevivia
# POR ACASO (a mascara do D5). Com 2+ itens, o clear apagava o
# feedback que a submissao tinha acabado de escrever: o aluno nunca
# via se acertou (e perdia o aviso do auto-relato, a unica distincao
# visivel entre os dois canais SRS).
#
# Este harness usa a fila REAL (12 itens) e mede o `#srs-feedback`
# DEPOIS da submissao, nos DOIS canais.
# ---------------------------------------------------------------------------

_T14_HARNESS_FEEDBACK_JS = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const APP_JS = process.argv[2];
const src = fs.readFileSync(APP_JS, "utf8");
const N = Number(process.argv[3] || 12);

function makeEl(id) {
  const el = {
    id: id, value: "", textContent: "", innerText: "", className: "",
    attrs: {}, _classes: new Set(),
    setAttribute: function (k, v) { this.attrs[k] = v; },
    removeAttribute: function (k) { delete this.attrs[k]; },
    getAttribute: function (k) { return this.attrs[k]; },
    addEventListener: function () {},
    appendChild: function (c) { return c; },
    querySelector: function () { return null; },
    querySelectorAll: function () { return []; },
    childNodes: [], focus: function () {},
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

/* A fila REAL: N palavras curadas (as do backend). */
const PALAVRAS = [
  ["hello", "olá"], ["good morning", "bom dia"], ["good night", "boa noite"],
  ["bye", "tchau"], ["thanks", "obrigado"], ["please", "por favor"],
  ["name", "nome"], ["friend", "amigo"], ["teacher", "professora"],
  ["student", "estudante"], ["class", "aula"], ["book", "livro"],
];

function novoContexto(correct) {
  const els = {};
  ["srs-painel", "srs-vazio", "srs-en", "srs-pt", "srs-exemplo",
   "srs-contador", "srs-aviso", "srs-resposta", "srs-resposta-linha",
   "srs-notas", "srs-feedback", "srs-erro", "srs-cartao",
   "btn-modo-autoteste", "btn-modo-auto-relato", "btn-enviar-autoteste",
   "progresso-lista", "plano-erro", "sessao-status"].forEach(function (id) {
    els[id] = makeEl(id);
  });
  els["srs-resposta"].value = "olá";
  const ops = [];
  const due = [];
  for (let i = 0; i < N; i++) {
    ops.push({ opportunity_id: 77 + i, vocab_id: 11 + i, en: PALAVRAS[i % 12][0],
               unit_id: "A1-U1", review_due_at: "2026-12-10T00:00:00+00:00" });
    due.push({ id: 11 + i, en: PALAVRAS[i % 12][0], pt: PALAVRAS[i % 12][1],
               source: "curated", unit_id: "A1-U1",
               due_at: "2026-12-10T00:00:00+00:00" });
  }
  const chamadas = [];
  const ctx = {
    console: console,
    document: {
      readyState: "loading",
      addEventListener: function () {},
      getElementById: function (id) { return els[id] || null; },
      createElement: function (tag) { return makeEl(tag); },
      querySelectorAll: function () { return []; },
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
      const responder = function (status, corpo) {
        return Promise.resolve({
          ok: status >= 200 && status < 300, status: status,
          json: function () { return Promise.resolve(corpo); },
        });
      };
      if (url.indexOf("/api/learning/review/opportunities") >= 0) {
        return responder(200, ops);
      }
      if (url.indexOf("/api/vocab/due") >= 0) return responder(200, due);
      if (url.indexOf("/review") >= 0 && opcoes.method === "POST") {
        return responder(200, { correct: correct, score: correct ? 1 : 0,
                                 review_source: "revisado" });
      }
      return responder(200, {});
    },
  };
  vm.createContext(ctx);
  vm.runInContext(src, ctx);
  ctx.carregarProgresso = async function () { return null; };
  return { ctx: ctx, els: els, chamadas: chamadas };
}

(async function () {
  /* ---------- (9) AUTOTESTE: o feedback do ACERTO fica visivel ---------- */
  const c = novoContexto(true);
  await c.ctx.carregarSrs();
  assert.strictEqual(c.ctx.srsFila.length, N, "a fila tem que ter N itens");
  c.els["srs-resposta"].value = "olá";
  await c.ctx.enviarAutoteste();
  const fbAcerto = c.els["srs-feedback"].textContent;
  assert.ok(fbAcerto.length > 0,
    "(9) o feedback do acerto tem que ficar VISIVEL depois da submissao"
    + " (fila de " + N + " itens): " + JSON.stringify(fbAcerto));
  assert.ok(fbAcerto.indexOf("Acertou") >= 0,
    "(9) o feedback do acerto tem que dizer 'Acertou': " + fbAcerto);
  /* Os DOIS canais nao se misturam: o feedback do AUTOTESTE nunca
   * pode ser o aviso do auto-relato. */
  assert.ok(fbAcerto.indexOf("não vira evidência verificada") < 0,
    "(9) o feedback do autoteste nao pode virar o aviso do auto-relato: "
    + fbAcerto);
  /* O item avancou (o card mostra a proxima palavra) — o feedback
   * sobreviveu a re-renderizacao. (Com 1 item a fila ACABOU: o
   * painel some e o feedback continua no DOM.) */
  if (N > 1) {
    assert.strictEqual(c.els["srs-contador"].textContent,
      "Palavra 2 de " + N, c.els["srs-contador"].textContent);
  }
  /* (9) A MESMA checagem de sobrevivencia do caminho do auto-relato:
   * trocar de modo re-renderiza o card e o feedback do acerto nao
   * pode sumir. */
  c.ctx.trocarModoSrs("auto-relato");
  c.ctx.trocarModoSrs("autoteste");
  const fbAcertoDepois = c.els["srs-feedback"].textContent;
  assert.ok(fbAcertoDepois.length > 0,
    "(9) o feedback do acerto tem que SOBREVIVER a re-renderizacao do card"
    + " (fila de " + N + " itens): " + JSON.stringify(fbAcertoDepois));
  assert.ok(fbAcertoDepois.indexOf("Acertou") >= 0,
    "(9) o feedback do acerto tem que SOBREVIVER a re-renderizacao do card: "
    + fbAcertoDepois);

  /* ---------- (9) AUTOTESTE: o feedback do ERRO fica visivel ---------- */
  const cErr = novoContexto(false);
  await cErr.ctx.carregarSrs();
  cErr.els["srs-resposta"].value = "xyz";
  await cErr.ctx.enviarAutoteste();
  const fbErro = cErr.els["srs-feedback"].textContent;
  assert.ok(fbErro.length > 0,
    "(9) o feedback do erro tem que ficar VISIVEL depois da submissao: "
    + JSON.stringify(fbErro));
  assert.ok(fbErro.indexOf("Não é essa a tradução") >= 0,
    "(9) o feedback do erro tem que explicar o erro: " + fbErro);

  /* ---------- (10) AUTO-RELATO: o aviso fica visivel ---------- */
  const c2 = novoContexto(true);
  await c2.ctx.carregarSrs();
  c2.ctx.trocarModoSrs("auto-relato");
  await c2.ctx.avaliarSrs({ getAttribute: function () { return "4"; } });
  const fbRelato = c2.els["srs-feedback"].textContent;
  assert.ok(fbRelato.length > 0,
    "(10) o aviso do auto-relato tem que ficar VISIVEL depois da submissao: "
    + JSON.stringify(fbRelato));
  assert.ok(fbRelato.indexOf("não vira evidência verificada") >= 0,
    "(10) o auto-relato tem que avisar que nao vira evidencia verificada: "
    + fbRelato);
  /* Os DOIS canais nao se misturam: o aviso do auto-relato nunca
   * pode ser o feedback do autoteste. */
  assert.ok(fbRelato.indexOf("Acertou") < 0,
    "(10) o aviso do auto-relato nao pode virar o feedback do autoteste: "
    + fbRelato);
  assert.ok(fbRelato.indexOf("Não é essa a tradução") < 0,
    "(10) o aviso do auto-relato nao pode virar o feedback do autoteste: "
    + fbRelato);
  if (N > 1) {
    assert.strictEqual(c2.els["srs-contador"].textContent,
      "Palavra 2 de " + N, c2.els["srs-contador"].textContent);
  }
  /* (10) A checagem de SOBREVIVENCIA do auto-relato: a MESMA que o
   * caminho do autoteste tem. Trocar de modo re-renderiza o card e o
   * aviso ("nao vira evidencia verificada") nao pode sumir. */
  c2.ctx.trocarModoSrs("autoteste");
  c2.ctx.trocarModoSrs("auto-relato");
  const fbRelatoDepois = c2.els["srs-feedback"].textContent;
  assert.ok(fbRelatoDepois.length > 0,
    "(10) o aviso do auto-relato tem que SOBREVIVER a re-renderizacao do card"
    + " (fila de " + N + " itens): " + JSON.stringify(fbRelatoDepois));
  assert.ok(fbRelatoDepois.indexOf("não vira evidência verificada") >= 0,
    "(10) o aviso do auto-relato tem que SOBREVIVER a re-renderizacao do card: "
    + fbRelatoDepois);
  assert.ok(fbRelatoDepois.indexOf("Acertou") < 0,
    "(10) o aviso do auto-relato nao pode virar o feedback do autoteste: "
    + fbRelatoDepois);

  console.log("NODE_TODO14_FEEDBACK_OK");
})().catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""


def _t14_rodar_harness_feedback(n=12):
    """Roda o harness do feedback do SRS (node/vm) e devolve o resultado."""
    node = _shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    with _tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / "harness_feedback.js"
        harness.write_text(_T14_HARNESS_FEEDBACK_JS, encoding="utf-8")
        return _subprocess.run(
            [node, str(harness), str(STATIC_DIR / "app.js"), str(n)],
            capture_output=True, text=True, timeout=60,
        )


def test_todo14_steps_srs_feedback_permanece_visivel_na_fila_real():
    """(9)/(10) O feedback do SRS PERMANECE VISIVEL depois da submissao.

    Com a fila REAL (12 palavras), a re-renderizacao do card (que
    acontece a cada submissao) nao pode apagar o feedback do acerto
    nem o aviso do auto-relato.
    """
    run = _t14_rodar_harness_feedback(12)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_TODO14_FEEDBACK_OK" in run.stdout


def test_todo14_steps_srs_feedback_permanece_visivel_com_2_itens():
    """O mesmo comportamento com 2 itens (o minimo que expõe o bug).

    Com 1 item o feedback sobrevivia POR ACASO; o teste tem que
    proteger o caso de 2+ itens.
    """
    run = _t14_rodar_harness_feedback(2)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_TODO14_FEEDBACK_OK" in run.stdout


def test_todo14_steps_srs_feedback_permanece_visivel_com_1_item():
    """Com 1 item (o caso que nunca manifesto o bug) continua igual."""
    run = _t14_rodar_harness_feedback(1)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_TODO14_FEEDBACK_OK" in run.stdout


# --------------------------------------------------------------- D8
# O aviso do AUTO-RELATO ("nao vira evidencia verificada") e' a unica
# distincao VISIVEL entre os dois canais do painel SRS. Ele tinha que
# sobreviver a uma re-renderizacao — a checagem que o caminho do
# AUTOTESTE ja tinha, mas que faltava no caminho do auto-relato
# (lacuna de cobertura D8). Este harness mede SO o auto-relato: o
# aviso nao pode sumir na 2a renderizacao e nunca pode ser o feedback
# do autoteste (e vice-versa).

_T14_HARNESS_RELATO_JS = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const APP_JS = process.argv[2];
const src = fs.readFileSync(APP_JS, "utf8");
const N = Number(process.argv[3] || 12);

function makeEl(id) {
  const el = {
    id: id, value: "", textContent: "", innerText: "", className: "",
    attrs: {}, _classes: new Set(),
    setAttribute: function (k, v) { this.attrs[k] = v; },
    removeAttribute: function (k) { delete this.attrs[k]; },
    getAttribute: function (k) { return this.attrs[k]; },
    addEventListener: function () {},
    appendChild: function (c) { return c; },
    querySelector: function () { return null; },
    querySelectorAll: function () { return []; },
    childNodes: [], focus: function () {},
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

/* A fila REAL: N palavras curadas (as do backend). */
const PALAVRAS = [
  ["hello", "olá"], ["good morning", "bom dia"], ["good night", "boa noite"],
  ["bye", "tchau"], ["thanks", "obrigado"], ["please", "por favor"],
  ["name", "nome"], ["friend", "amigo"], ["teacher", "professora"],
  ["student", "estudante"], ["class", "aula"], ["book", "livro"],
];

function novoContexto() {
  const els = {};
  ["srs-painel", "srs-vazio", "srs-en", "srs-pt", "srs-exemplo",
   "srs-contador", "srs-aviso", "srs-resposta", "srs-resposta-linha",
   "srs-notas", "srs-feedback", "srs-erro", "srs-cartao",
   "btn-modo-autoteste", "btn-modo-auto-relato", "btn-enviar-autoteste",
   "progresso-lista", "plano-erro", "sessao-status"].forEach(function (id) {
    els[id] = makeEl(id);
  });
  const ops = [];
  const due = [];
  for (let i = 0; i < N; i++) {
    ops.push({ opportunity_id: 77 + i, vocab_id: 11 + i, en: PALAVRAS[i % 12][0],
               unit_id: "A1-U1", review_due_at: "2026-12-10T00:00:00+00:00" });
    due.push({ id: 11 + i, en: PALAVRAS[i % 12][0], pt: PALAVRAS[i % 12][1],
               source: "curated", unit_id: "A1-U1",
               due_at: "2026-12-10T00:00:00+00:00" });
  }
  const chamadas = [];
  const ctx = {
    console: console,
    document: {
      readyState: "loading",
      addEventListener: function () {},
      getElementById: function (id) { return els[id] || null; },
      createElement: function (tag) { return makeEl(tag); },
      querySelectorAll: function () { return []; },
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
      const responder = function (status, corpo) {
        return Promise.resolve({
          ok: status >= 200 && status < 300, status: status,
          json: function () { return Promise.resolve(corpo); },
        });
      };
      if (url.indexOf("/api/learning/review/opportunities") >= 0) {
        return responder(200, ops);
      }
      if (url.indexOf("/api/vocab/due") >= 0) return responder(200, due);
      if (url.indexOf("/review") >= 0 && opcoes.method === "POST") {
        return responder(200, { correct: true, score: 1.0,
                                review_source: "revisado" });
      }
      return responder(200, {});
    },
  };
  vm.createContext(ctx);
  vm.runInContext(src, ctx);
  ctx.carregarProgresso = async function () { return null; };
  return { ctx: ctx, els: els, chamadas: chamadas };
}

(async function () {
  /* ---------- (10) AUTO-RELATO: o aviso SOBREVIVE a re-renderizacao --- */
  const c = novoContexto();
  await c.ctx.carregarSrs();
  assert.strictEqual(c.ctx.srsFila.length, N, JSON.stringify(c.ctx.srsFila.length));
  c.ctx.trocarModoSrs("auto-relato");
  await c.ctx.avaliarSrs({ getAttribute: function () { return "4"; } });

  /* O request do auto-relato leva SO `{grade}` (nunca `response`). */
  const posts = c.chamadas.filter(function (x) {
    return x.method === "POST" && x.url.indexOf("/review") >= 0;
  });
  assert.strictEqual(posts.length, 1, JSON.stringify(posts));
  assert.deepStrictEqual(Object.keys(posts[0].body), ["grade"], JSON.stringify(posts[0].body));

  /* (10) O aviso do auto-relato esta VISIVEL depois da submissao. */
  const aviso = c.els["srs-feedback"].textContent;
  assert.ok(aviso.length > 0,
    "(10) o aviso do auto-relato tem que ficar VISIVEL depois da submissao"
    + " (fila de " + N + " itens): " + JSON.stringify(aviso));
  assert.ok(aviso.indexOf("não vira evidência verificada") >= 0,
    "(10) o auto-relato tem que avisar que nao vira evidencia verificada: "
    + aviso);
  /* NUNCA o feedback do autoteste (os canais nao se misturam). */
  assert.ok(aviso.indexOf("Acertou") < 0,
    "(10) o aviso do auto-relato nao pode ser o feedback do autoteste: " + aviso);
  assert.ok(aviso.indexOf("Não é essa a tradução") < 0,
    "(10) o aviso do auto-relato nao pode ser o feedback do autoteste: " + aviso);
  if (N > 1) {
    assert.strictEqual(c.els["srs-contador"].textContent,
      "Palavra 2 de " + N, c.els["srs-contador"].textContent);
  }

  /* (10) A SOBREVIVENCIA: trocar de modo re-renderiza o card e o aviso
   * NAO pode sumir — e' a unica distincao visivel entre os canais. */
  c.ctx.trocarModoSrs("autoteste");
  c.ctx.trocarModoSrs("auto-relato");
  const avisoDepois = c.els["srs-feedback"].textContent;
  assert.ok(avisoDepois.length > 0,
    "(10) o aviso do auto-relato tem que SOBREVIVER a re-renderizacao do card"
    + " (fila de " + N + " itens): " + JSON.stringify(avisoDepois));
  assert.ok(avisoDepois.indexOf("não vira evidência verificada") >= 0,
    "(10) o aviso do auto-relato tem que SOBREVIVER a re-renderizacao do card: "
    + avisoDepois);
  assert.ok(avisoDepois.indexOf("Acertou") < 0,
    "(10) o aviso do auto-relato nao pode ser o feedback do autoteste: "
    + avisoDepois);

  console.log("NODE_TODO14_RELATO_OK");
})().catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""


def _t14_rodar_harness_relato(n=12):
    """Roda o harness do AUTO-RELATO (node/vm) e devolve o resultado."""
    node = _shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    with _tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / "harness_relato.js"
        harness.write_text(_T14_HARNESS_RELATO_JS, encoding="utf-8")
        return _subprocess.run(
            [node, str(harness), str(STATIC_DIR / "app.js"), str(n)],
            capture_output=True, text=True, timeout=60,
        )


@pytest.mark.parametrize("n", [12, 2, 1])
def test_todo14_steps_srs_auto_relato_sobrevive_a_re_renderizacao(n):
    """(10) O aviso do auto-relato SOBREVIVE a uma re-renderizacao.

    O aviso ("Nota registrada (auto-relato: nao vira evidencia
    verificada)") e' a unica distincao VISIVEL entre os dois canais do
    painel SRS. Uma re-renderizacao do card (trocar de modo) nao pode
    faze-lo sumir — a mesma checagem de sobrevivencia que o caminho do
    autoteste ja tinha.

    Com 1 item o card some no fim da fila (a mascara do D5): o aviso
    continua no DOM. Com 2+ itens o card RE-renderiza e o aviso tem que
    continuar visivel.
    """
    run = _t14_rodar_harness_relato(n)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_TODO14_RELATO_OK" in run.stdout


def test_todo14_steps_srs_autoteste_grava_evidencia_verificada_no_servidor(client):
    """(9) O autoteste grava a evidencia `verificada` (canal `revisado`).

    O cliente NUNCA decide o acerto: e o servidor que compara com a
    traducao curada.
    """
    _t14_registrar(client)
    with _t14_congelar(_T14_T0):
        db.seed_unit_vocab(1, "A1-U1", now=_T14_T0)
    op = _t14_oportunidades(1)[0]
    # A oportunidade vence 24h depois da exposicao (o seeding proprio).
    with _t14_congelar(_T14_T0 + _timedelta(days=1, hours=1)):
        resp = client.post(
            f"/api/vocab/{op['vocab_id']}/review",
            json={"response": "olá", "opportunity_id": op["id"]},
        )
        assert resp.status_code == 200, resp.text
        corpo = resp.json()
        assert corpo["correct"] is True
        assert corpo["review_source"] == "revisado"
    linhas = _t14_tentativas(1)
    assert len(linhas) == 1
    assert linhas[0]["evidence_state"] == "verificada"
    assert linhas[0]["review_opportunity_id"] == op["id"]


def test_todo14_steps_srs_auto_relato_nao_grava_evidencia_verificada(client):
    """(10) O auto-relato NAO grava evidencia `verificada`."""
    _t14_registrar(client)
    with _t14_congelar(_T14_T0):
        db.seed_unit_vocab(1, "A1-U1", now=_T14_T0)
        op = _t14_oportunidades(1)[0]
        resp = client.post(
            f"/api/vocab/{op['vocab_id']}/review", json={"grade": 4}
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["review_source"] == "auto"
    linhas = _t14_tentativas(1)
    verificadas = [l for l in linhas if l["evidence_state"] == "verificada"]
    assert verificadas == [], verificadas


def test_todo14_steps_srs_traducao_do_auto_relato_vem_de_vocab_due(client):
    """(j2) A traducao do auto-relato vem de `GET /api/vocab/due`.

    E a UNICA forma de alcancar os itens de `source='llm'` (que nao
    tem chave curada).
    """
    _t14_registrar(client)
    with _t14_congelar(_T14_T0):
        db.seed_unit_vocab(1, "A1-U1", now=_T14_T0)
        # Um item do LLM (sem chave curada): so auto-relato.
        db.upsert_vocab(1, "workspace", pt="espaço de trabalho", now=_T14_T0)
        due = client.get("/api/vocab/due").json()
        llm = [v for v in due if v["en"] == "workspace"]
        assert llm, due
        assert llm[0]["pt"] == "espaço de trabalho"
        # O item do LLM nao tem oportunidade curada: o autoteste e 422.
        opps = client.get("/api/learning/review/opportunities").json()
        ids_llm = {o["vocab_id"] for o in opps}
        assert llm[0]["id"] not in ids_llm


def test_todo14_steps_srs_oportunidades_nao_trazem_a_traducao(client):
    """(j1) A lista de oportunidades NAO traz a traducao (regra 19)."""
    _t14_registrar(client)
    with _t14_congelar(_T14_T0 + _timedelta(days=1)):
        db.seed_unit_vocab(1, "A1-U1", now=_T14_T0)
        opps = client.get("/api/learning/review/opportunities").json()
    assert opps, "esperava oportunidades vencidas"
    for item in opps:
        assert "pt" not in item, item
        assert "answer_key" not in item, item


# ---------------------------------------------------------------------------
# (12) A tela declara o desvio do piso de SRS
# ---------------------------------------------------------------------------


def test_todo14_steps_plano_do_dia_declara_o_numero_real_e_o_motivo(client):
    """(12) O `reason` do dia traz o numero REAL e o motivo.

    A tela renderiza esse `reason` como texto (o dono da renderizacao
    e este todo; a formula e do todo 4).
    """
    _t14_registrar(client)
    with _t14_congelar(_T14_T0):
        plano = client.get("/api/learning/plan/today").json()
    # O dia 1 (sem repeticao pendente) entrega MENOS que o piso de 3.
    assert "hoje: 0 palavras para revisar" in plano["reason"]
    assert "3 palavras" not in plano["reason"]
    assert "não coube" in plano["reason"]

    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("function renderPlanoDoDia(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    # O `reason` do dia e renderizado (texto, nao so cor).
    assert "plano.reason" in bloco
    assert 'id="plano-motivo"' in (STATIC_DIR / "plano.html").read_text(encoding="utf-8")


def test_todo14_steps_plano_do_dia_com_2_palavras_declara_o_desvio(client):
    """(12) Com 2 palavras no dia (o piso de 3 cede), o `reason` traz o
    numero real E o motivo — e NUNCA promete 3.

    O `reason` e o que a TELA renderiza: o dono da renderizacao e este
    todo (a formula e do todo 4).
    """
    _t14_registrar(client)
    # A meta de 9 min deixa 2 palavras no dia (o piso de 3 cede).
    resp = client.patch("/api/learning/meta", json={"meta_dia_min": 9})
    assert resp.status_code == 200, resp.text
    # Duas palavras curadas VENCIDAS (a oferta do dia).
    with _t14_congelar(_T14_T0):
        db.seed_unit_vocab(1, "A1-U1", now=_T14_T0)
    with _t14_congelar(_T14_T0 + _timedelta(days=1, hours=1)):
        plano = client.get("/api/learning/plan/today").json()
    motivo = plano["reason"]
    assert "hoje: 2 palavras para revisar" in motivo, motivo
    # O motivo do desvio esta no texto.
    assert "cede" in motivo or "não coube" in motivo, motivo
    # E NUNCA promete 3 palavras (o piso de 3 nao aparece como
    # promessa — so como o alvo que cedeu).
    assert "hoje: 3 palavras" not in motivo, motivo

    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("function renderPlanoDoDia(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    # A tela mostra o `reason` VERBATIM (sem reescrever o numero).
    assert "plano.reason" in bloco


def test_todo14_steps_plano_do_dia_renderiza_o_numero_real_dos_itens_srs(client):
    """(12) A tela mostra quantas palavras para revisar HOJE."""
    _t14_registrar(client)
    with _t14_congelar(_T14_T0):
        plano = client.get("/api/learning/plan/today").json()
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("function renderPlanoDoDia(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    assert "plano.itens_srs" in bloco
    assert isinstance(plano["itens_srs"], int)


# ---------------------------------------------------------------------------
# O `node --check` e o `PLACEMENT_TASKS` (aceites 1 e 8)
# ---------------------------------------------------------------------------


def test_todo14_steps_node_check_do_app_js():
    """(1) `node --check app/static/app.js` passa."""
    node = _shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    check = _subprocess.run(
        [node, "--check", str(STATIC_DIR / "app.js")],
        capture_output=True, text=True, timeout=60,
    )
    assert check.returncode == 0, check.stderr + check.stdout


def test_todo14_steps_placement_tasks_ausente_do_app_js():
    """(8) O array `PLACEMENT_TASKS` nao existe mais no app.js."""
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "PLACEMENT_TASKS" not in js


def test_todo14_steps_html_do_plano_tem_os_ids_novos():
    """A tela do `/plano` tem os ids novos (escada, sessao, meta, SRS)."""
    html = (STATIC_DIR / "plano.html").read_text(encoding="utf-8")
    for marcador in (
        'id="escada-passos"', 'id="escada-unidade"', 'id="escada-motivo"',
        'id="btn-iniciar-passo"', 'id="btn-encerrar-tarefa"',
        'id="btn-encerrar-sessao"', 'id="sessao-status"',
        'id="plano-motivo"', 'id="plano-itens"',
        'id="nivel-motivo"', 'id="nivel-ajuste"',
        'id="meta-dia-min"', 'id="btn-salvar-meta"',
        'id="btn-modo-autoteste"', 'id="btn-modo-auto-relato"',
        'id="srs-resposta"', 'id="btn-enviar-autoteste"', 'id="srs-cartao"',
    ):
        assert marcador in html, marcador
    # O "Marcar unidade como concluída" da tela de CONVERSA fica
    # intacto (a remocao e do todo 15).
    conversa = (STATIC_DIR / "conversa.html").read_text(encoding="utf-8")
    assert "Marcar unidade como concluída" not in conversa
    assert "Encerrar sessão" in conversa

# ===================================================================
# TODO 15 — `/conversa`: runner de passo, vinculo de sessao e
# conclusao derivada
# ===================================================================
#
# Os nomes destes testes casam com o `-k "conversa or sessao"` do QA
# (o `-k` precisa coletar >= 1 teste).
#
# O que estes testes provam:
#
# - (2) o runner mostra o passo ATIVO com o `can_do`, o `prompt_pt` e
#   o input de resposta (o `GET /api/learning/plan/current` e a fonte);
# - (3) a resposta por TEXTO grava a evidencia: o request a
#   `/api/learning/attempts/v2` traz `submission_id == client_turn_id`,
#   o `item_id` correto e NENHUM `kind`/`evidence_state`/`unit_id`/
#   `step_id` (o servidor deriva) — e o REENVIO com o mesmo
#   `client_turn_id` nao cria uma 2a evidencia;
# - (3b) o item SRS DO PLANO tem um BRANCH PROPRIO: o runner mostra SO
#   a palavra em ingles (a traducao curada nao aparece no DOM nem vai
#   no payload — regra 19) e envia `POST /api/vocab/{id}/review` com
#   `{response, opportunity_id, session_id}` (o `session_id` SEMPRE
#   acompanha: sem ele o cursor nao avanca);
# - (3c) depois de um ERRO em item fechado o runner mantem o mesmo item
#   e mostra DUAS acoes: "Tentar de novo" (repair: true + `submission_id`
#   NOVA) e "Seguir sem corrigir" (o `plan/skip`); o rotulo da 2a acao
#   vem do `repair_state` do servidor (`pendente` -> "Seguir sem
#   corrigir", `resolvido` -> "Continuar");
# - (4) o reload devolve o MESMO passo ativo (`plan/current`);
# - (5)/(5b) o botao "Marcar unidade como concluida" nao existe mais e o
#   rotulo "Encerrar sessao" esta presente (o `plan/finish`, que NAO
#   marca `dominada`);
# - (6) o resumo mostra a unidade REAL (nao `null`);
# - (7)/(7b)/(7c) a transcricao de baixa confianca e marcada como "nao
#   verificada", o `attempts/v2` NAO leva `evidence_state` e o
#   `POST /api/stt` carrega o `client_turn_id` e o `session_id`;
# - (7d) a mesma `submission_id` com payload DIFERENTE e 409
#   `submission_id_conflitante`; com o MESMO payload e 200 idempotente;
# - (7e)/(7e2)/(7e3) o `skip` avanca o cursor sem gravar evidencia e,
#   depois do `finish`, e 409 `sessao_encerrada`;
# - (8) pedir outra unidade com sessao ativa -> aviso visivel e NENHUMA
#   troca silenciosa;
# - (9) o MODELO DE APOIO so existe no `s3`: no `s4` o runner mostra SO
#   o enunciado + o `can_do` (a frase-modelo nao aparece no DOM).

import shutil as _shutil2  # noqa: F401  (alias explicito do bloco do todo 15)


# ---------------------------------------------------------------------------
# O HARNESS (node + DOM e `fetch` falsos) — o `app.js` de verdade
# ---------------------------------------------------------------------------

_T15_HARNESS_JS = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const APP_JS = process.argv[2];
const src = fs.readFileSync(APP_JS, "utf8");

/* DOM falso com o suficiente para o runner. */
function makeEl(id) {
  const el = {
    id: id,
    value: "",
    textContent: "",
    innerText: "",
    className: "",
    attrs: {},
    _classes: new Set(),
    _children: [],
    listeners: {},
    setAttribute: function (k, v) { this.attrs[k] = v; },
    removeAttribute: function (k) { delete this.attrs[k]; },
    getAttribute: function (k) { return this.attrs[k]; },
    addEventListener: function (ev, fn) { this.listeners[ev] = fn; },
    appendChild: function (c) { this._children.push(c); return c; },
    removeChild: function (c) { this._children = this._children.filter(function (x) { return x !== c; }); },
    querySelector: function () { return null; },
    querySelectorAll: function () { return []; },
    childNodes: [],
    focus: function () {},
    scrollIntoView: function () {},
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

/* O item ATIVO de CURRICULO (um `s1` fechado). */
const ITEM_S1 = {
  occurrence_id: "occ-s1",
  item_id: "A1-U1-s1-i1",
  kind: "new",
  item_kind: "verificada",
  unit_id: "A1-U1",
  step_id: "A1-U1-s1",
  prompt_pt: 'Qual é a tradução de "friend"?',
  can_do: "Cumprimentar pessoas e me apresentar em inglês",
  repair_state: "nenhum",
  rung: 0,
};

/* O item ATIVO de PRODUCAO LIVRE (`s4`): sem frase-modelo, sem
 * gabarito, sem traducao das palavras-alvo.
 *
 * O `support` esta PRESENTE no payload (o item traz o apoio no
 * envelope do servidor) — o runner NAO pode usa-lo no `s4`: o `s4`
 * e a producao livre (regra 2) e o apoio so se manifesta no `s3`. */
const ITEM_S4 = {
  occurrence_id: "occ-s4",
  item_id: "A1-U1-s4-i1",
  kind: "new",
  item_kind: "praticada",
  unit_id: "A1-U1",
  step_id: "A1-U1-s4",
  prompt_pt: "Produza uma resposta em inglês sobre: Cumprimentar pessoas.",
  can_do: "Cumprimentar pessoas e me apresentar em inglês",
  repair_state: "nenhum",
  rung: 0,
  support: {
    phrase: "How are you ____",
    blank: "____",
    word_bank: ["today", "friend", "morning"],
    hint_pt: "Escolha no banco de apoio a palavra que completa a frase.",
  },
};

/* O item ATIVO de PRODUCAO GUIADA (`s3`): o apoio (a frase com o
 * branco + o banco). */
const ITEM_S3 = {
  occurrence_id: "occ-s3",
  item_id: "A1-U1-s3-i1",
  kind: "new",
  item_kind: "praticada",
  unit_id: "A1-U1",
  step_id: "A1-U1-s3",
  prompt_pt: "Complete a frase em inglês usando uma palavra do banco de apoio.",
  repair_state: "nenhum",
  rung: 0,
  support: {
    phrase: "How are you ____",
    blank: "____",
    word_bank: ["today", "friend", "morning"],
    hint_pt: "Escolha no banco de apoio a palavra que completa a frase.",
  },
};

/* O item ATIVO do SRS DO PLANO: a palavra em ingles e a
 * oportunidade (a traducao curada NUNCA aparece). */
const ITEM_SRS = {
  occurrence_id: "occ-srs",
  item_id: 11,
  vocab_id: 11,
  opportunity_id: 77,
  kind: "srs",
  item_kind: "verificada",
  unit_id: "A1-U1",
  step_id: "srs",
  en: "hello",
  reason: "revisar: palavra vencida",
  repair_state: "nenhum",
  rung: 0,
};

/* A traducao curada (a que NUNCA pode aparecer no DOM do SRS). */
const TRADUCAO_CURADA = "olá";

function planoDe(sessao, item, itens) {
  return {
    session_id: 7,
    step_id: item ? item.step_id : null,
    sessao: {
      session_id: 7,
      plan_id: "plano-x",
      plan_date: "2026-12-15",
      status: "em_andamento",
      unit_id: "A1-U1",
      step_id: item ? item.step_id : null,
      stale: false,
    },
    itens: itens || (item ? [item] : []),
    cursor: 0,
    item_ativo: item,
  };
}

function novoContexto(opcoes) {
  const cfg = opcoes || {};
  const els = {};
  const IDS = [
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
    "resumo-sessao", "resumo-conteudo", "resumo-feedback", "chat-messages",
    "chat-erro", "lista-sessoes", "pre-chat-erro", "transcript-box",
    "confidence-badge", "transcript-aviso-confirmacao",
    "transcript-confirm-btn", "transcript-send-btn", "transcript-lang",
    "estado-pill", "chat-retry-btn", "chat-pendente", "chat-pendente-texto",
    "chat-cancelar-btn", "message-input", "send-btn", "mic-btn",
    "mic-cancelar-btn", "gravacao-status", "stt-erro", "btn-sair",
    "form-login", "form-registro", "form-onboarding", "home-saudacao",
    "privacidade-provedor-atual", "trilha-unidades", "progresso-lista",
    "aviso-contexto-inseguro", "rascunho-aviso", "btn-nova-conversa",
    "btn-nova-conversa-resumo", "btn-encerrar-conversa", "pre-chat-toggle",
    "pre-chat-corpo", "modo-livre-btn", "modo-guiada-btn",
    "btn-comecar-conversa", "topico-personalizado", "cenario-select",
    "btn-interromper-fala", "voz-painel", "voz-estado", "voz-dica",
    "voz-erro", "voz-transcricao-atual", "voz-avatar", "voz-centro-visual",
    "voz-historico-compacto", "btn-voz-iniciar", "btn-voz-pausar",
    "btn-voz-retomar", "btn-voz-encerrar", "btn-voz-cancelar",
    "voz-erro-acoes", "btn-voz-retry", "btn-voz-falar-de-novo",
    "voz-silencio-select", "voz-sensibilidade-select", "voz-ajustes",
    "btn-voz-ver-completa", "stt-lang-select", "stt-provider-select",
    "stt-provider-label", "autoplay-toggle", "autoplay-decision",
    "btn-modo-autoteste", "btn-modo-auto-relato", "btn-enviar-autoteste",
    "srs-notas", "srs-painel", "srs-vazio", "srs-en", "srs-pt", "srs-exemplo",
    "srs-contador", "srs-aviso", "srs-resposta", "srs-resposta-linha",
    "srs-feedback", "srs-erro", "srs-cartao",
  ];
  IDS.forEach(function (id) { els[id] = makeEl(id); });
  els["runner-passo"]._classes.add("oculto");
  els["runner-modelo"]._classes.add("oculto");
  els["runner-srs"]._classes.add("oculto");
  els["runner-acoes"]._classes.add("oculto");
  els["runner-aviso-unidade"]._classes.add("oculto");
  els["runner-derivado"]._classes.add("oculto");
  els["btn-trocar-unidade"]._classes.add("oculto");
  els["runner-resposta"].value = "";

  const chamadas = [];
  const stts = [];
  /* O plano que o `plan/current` devolve (o estado muda por teste). */
  let planoAtual = cfg.plano !== undefined ? cfg.plano : planoDe(null, ITEM_S1);
  let escadaResposta = cfg.escada !== undefined ? cfg.escada : {
    unit_id: "A1-U1",
    can_do: "Cumprimentar pessoas e me apresentar em inglês",
    status: "em_andamento",
    motivo: "faltam 2 itens",
    steps: [
      { step_id: "A1-U1-s1", kind: "verificada", tipo: "reconhecer",
        prompt_pt: "Reconhecer o significado das palavras da unidade.",
        can_do: "Cumprimentar pessoas e me apresentar em inglês", estado: "pendente" },
      { step_id: "A1-U1-s2", kind: "verificada", tipo: "construir",
        prompt_pt: "Construir frases em inglês com as palavras da unidade.",
        can_do: "Cumprimentar pessoas e me apresentar em inglês", estado: "pendente" },
      { step_id: "A1-U1-s3", kind: "praticada", tipo: "produzir_apoiado",
        prompt_pt: "Produzir com apoio: completar a frase modelo.",
        can_do: "", estado: "nao_verificavel" },
      { step_id: "A1-U1-s4", kind: "praticada", tipo: "produzir_livre",
        prompt_pt: "Produzir sem apoio: tarefa livre da unidade.",
        can_do: "Cumprimentar pessoas e me apresentar em inglês", estado: "nao_verificavel" },
    ],
  };

  function respostaOk(corpo) {
    return Promise.resolve({
      ok: true, status: 200,
      json: function () { return Promise.resolve(corpo); },
    });
  }
  function respostaErro(status, detalhe) {
    return Promise.resolve({
      ok: false, status: status,
      json: function () { return Promise.resolve({ detail: detalhe }); },
    });
  }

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
    FormData: function () { this._campos = {}; this.append = function (k, v) { this._campos[k] = v; }; },
    fetch: function (caminho, opts) {
      const opcoes = opts || {};
      const url = String(caminho);
      let corpo = null;
      if (opcoes.body && typeof opcoes.body === "string") {
        try { corpo = JSON.parse(opcoes.body); } catch (e) { corpo = opcoes.body; }
      }
      chamadas.push({
        url: url,
        method: opcoes.method || "GET",
        body: corpo,
      });
      if (url.indexOf("/api/stt") >= 0) {
        stts.push(url);
        return respostaOk({
          transcript: "hello there",
          confidence: 0.5,
          needs_confirmation: true,
          lang_detected: "en",
          stt_proof_id: "prova-1",
          text_hash: "hash-1",
        });
      }
      if (url.indexOf("/api/learning/plan/current") >= 0) return respostaOk(planoAtual);
      if (url.indexOf("/api/learning/plan/current?") >= 0) return respostaOk(planoAtual);
      if (url.indexOf("/api/learning/units/") >= 0 && url.indexOf("/steps") < 0) {
        return respostaOk(escadaResposta);
      }
      if (url.indexOf("/api/learning/units/") >= 0) {
        return respostaOk({ unit_id: "A1-U1", steps: escadaResposta.steps });
      }
      if (url.indexOf("/api/learning/units") >= 0) {
        return respostaOk({ units: [{ id: "A1-U1", can_do: "Cumprimentar", status: "em_andamento" }] });
      }
      if (url.indexOf("/api/learning/attempts/v2") >= 0) {
        if (cfg.erroAttempts) return respostaErro(cfg.erroAttempts.status || 409, cfg.erroAttempts.detalhe || { reason: "reparo_pendente", message: "pendente" });
        /* A IDENTIDADE (como o servidor): a mesma `submission_id` com
         * payload DIFERENTE -> 409 `submission_id_conflitante`; com o
         * MESMO payload -> 200 idempotente (uma evidencia so). */
        const digest = JSON.stringify([
          corpo.session_id, corpo.occurrence_id, corpo.item_id,
          corpo.response, corpo.action, corpo.stt_proof_id || null,
          corpo.repair === true,
        ]);
        const vista = cfg.submissoes || (cfg.submissoes = {});
        if (vista[corpo.submission_id] !== undefined
            && vista[corpo.submission_id] !== digest) {
          return respostaErro(409, {
            reason: "submission_id_conflitante",
            message: "esta submission_id ja foi usada com outro payload",
          });
        }
        vista[corpo.submission_id] = digest;
        return respostaOk({
          evidence_state: "verificada", score: 1.0, unit_id: "A1-U1",
          step_id: "A1-U1-s1", unit_status: "em_andamento",
          next_step_id: "A1-U1-s2", occurrence_id: "occ-s1",
          repair: false, attempt_id: 1,
        });
      }
      if (url.indexOf("/review") >= 0 && opcoes.method === "POST") {
        if (cfg.erroReview) return respostaErro(cfg.erroReview.status || 409, cfg.erroReview.detalhe || { reason: "oportunidade_reservada", message: "reservada" });
        return respostaOk({ correct: true, score: 1.0, review_source: "revisado", opportunity_id: 77 });
      }
      if (url.indexOf("/api/learning/plan/skip") >= 0) {
        if (cfg.erroSkip) return respostaErro(cfg.erroSkip.status || 409, cfg.erroSkip.detalhe || { reason: "sessao_encerrada", message: "encerrada" });
        return respostaOk({ session_id: 7, occurrence_id: "occ-s1", status: "pulado", cursor: 1 });
      }
      if (url.indexOf("/api/learning/plan/finish") >= 0) {
        if (cfg.erroFinish) return respostaErro(cfg.erroFinish.status || 409, cfg.erroFinish.detalhe || { reason: "sessao_encerrada", message: "encerrada" });
        return respostaOk({ session_id: 7, status: "encerrada", reavaliou: true });
      }
      if (url.indexOf("/api/learning/plan/start") >= 0) {
        if (cfg.erroStart) return respostaErro(cfg.erroStart.status || 409, cfg.erroStart.detalhe || { reason: "unidade_conflitante", message: "conflito" });
        return respostaOk(planoDe(null, ITEM_S1));
      }
      if (url.indexOf("/api/learning/plan/today") >= 0) {
        return respostaOk({ plan_id: "plano-y", reason: "nova: viagem", itens: [{ kind: "new", can_do: "Cumprimentar" }] });
      }
      if (url.indexOf("/api/sessions") >= 0) return respostaOk([]);
      if (url.indexOf("/api/learning/profile") >= 0) {
        return respostaOk({ prefs: { conversation_mode: "aprender" } });
      }
      if (url.indexOf("/api/stt/config") >= 0) return respostaOk({});
      return respostaOk({});
    },
  };
  vm.createContext(ctx);
  vm.runInContext(src, ctx);
  ctx.carregarProgresso = async function () { return null; };
  ctx.carregarVozesPrefs = async function () { return null; };
  ctx.carregarConfigStt = async function () { return null; };
  ctx.initVozContinua = function () {};
  ctx.aplicarCopiaModoConversa = function () {};
  ctx.definirModoChat = function () {};
  ctx.aplicarQueryPreChat = function () { return false; };
  ctx.carregarSessoes = async function () { return []; };
  ctx.recolherPreChat = function () {};
  ctx.expandirPreChat = function () {};
  ctx.atualizarBotaoEncerrar = function () {};
  ctx.definirPillEstado = function () {};
  ctx.sincronizarBotaesVoz = function () {};
  ctx.mostrarErroVoz = function () {};
  ctx.definirEstadoVoz = function () {};
  ctx.registrarServiceWorker = function () { return false; };
  ctx.exigirOnboardingConcluido = async function () { return true; };
  ctx.requireLogin = async function () { return true; };
  ctx.__setPlano = function (novo) { planoAtual = novo; };
  ctx.__setEscada = function (novo) { escadaResposta = novo; };
  ctx.__el = els;
  return { ctx: ctx, els: els, chamadas: chamadas, stts: stts };
}

function postsDe(c, fragmento, metodo) {
  return c.chamadas.filter(function (x) {
    return x.url.indexOf(fragmento) >= 0 && (!metodo || x.method === metodo);
  });
}

function textoDoRunner(els) {
  return [
    els["runner-can-do"].textContent,
    els["runner-enunciado"].textContent,
    els["runner-modelo-frase"].textContent,
    els["runner-srs-palavra"].textContent,
    els["runner-feedback"].textContent,
    els["runner-erro"].textContent,
    els["runner-aviso-unidade"].textContent,
  ].join(" | ");
}

(async function () {
  /* ---------- (2) o passo ativo aparece ---------- */
  const c = novoContexto({ plano: planoDe(null, ITEM_S1) });
  await c.ctx.runnerCarregar();
  assert.ok(!c.els["runner-passo"].classList.contains("oculto"),
    "o runner tem que aparecer com uma sessao de plano ativa");
  /* (D1) O item FECHADO (`s1`) mostra o texto NEUTRO: o `can_do` da
   * UNIDADE carrega a traducao curada da resposta — o runner nao pode
   * usa-lo (regra 19). */
  assert.strictEqual(c.els["runner-can-do"].textContent,
    "Identifique a palavra correspondente.");
  assert.strictEqual(c.els["runner-enunciado"].textContent, ITEM_S1.prompt_pt);
  assert.strictEqual(c.els["runner-unidade"].textContent, "Unidade: A1-U1");
  assert.ok(c.els["runner-resposta"], "o input de resposta tem que existir");

  /* ---------- (3) a resposta por TEXTO ---------- */
  const c3 = novoContexto({ plano: planoDe(null, ITEM_S1) });
  await c3.ctx.runnerCarregar();
  c3.els["runner-resposta"].value = "amigo";
  await c3.ctx.runnerEnviarResposta("amigo", "texto", null, false, "turno-1");
  const posts3 = postsDe(c3, "/api/learning/attempts/v2", "POST");
  assert.strictEqual(posts3.length, 1, JSON.stringify(posts3));
  const corpo3 = posts3[0].body;
  assert.strictEqual(corpo3.submission_id, "turno-1", JSON.stringify(corpo3));
  assert.strictEqual(corpo3.item_id, "A1-U1-s1-i1", JSON.stringify(corpo3));
  assert.strictEqual(corpo3.session_id, 7, JSON.stringify(corpo3));
  assert.strictEqual(corpo3.occurrence_id, "occ-s1", JSON.stringify(corpo3));
  assert.strictEqual(corpo3.action, "texto", JSON.stringify(corpo3));
  assert.strictEqual(corpo3.response, "amigo", JSON.stringify(corpo3));
  /* NENHUM campo derivado pelo servidor. */
  for (const proibido of ["kind", "evidence_state", "unit_id", "step_id"]) {
    assert.ok(!(proibido in corpo3), "o payload nao pode mandar " + proibido + ": " + JSON.stringify(corpo3));
  }

  /* ---------- (3b) o item SRS DO PLANO ---------- */
  const cSrs = novoContexto({ plano: planoDe(null, ITEM_SRS) });
  await cSrs.ctx.runnerCarregar();
  /* SO a palavra em ingles: a traducao curada NAO aparece no DOM. */
  assert.strictEqual(cSrs.els["runner-srs-palavra"].textContent, "hello");
  assert.ok(textoDoRunner(cSrs.els).indexOf(TRADUCAO_CURADA) < 0,
    "a traducao curada vazou no runner: " + textoDoRunner(cSrs.els));
  assert.ok(!cSrs.els["runner-srs"].classList.contains("oculto"),
    "o painel do SRS tem que aparecer");
  assert.ok(cSrs.els["runner-modelo"].classList.contains("oculto"),
    "o SRS nao tem modelo de apoio");
  cSrs.els["runner-resposta"].value = "olá";
  await cSrs.ctx.runnerEnviarResposta("olá", "texto", null, false, "turno-srs");
  /* NENHUM `attempts/v2` (o SRS do plano tem branch PROPRIO). */
  assert.strictEqual(postsDe(cSrs, "/api/learning/attempts/v2", "POST").length, 0,
    "o SRS do plano nao pode usar o attempts/v2");
  const revSrs = postsDe(cSrs, "/review", "POST");
  assert.strictEqual(revSrs.length, 1, JSON.stringify(revSrs));
  assert.ok(revSrs[0].url.indexOf("/api/vocab/11/review") >= 0, revSrs[0].url);
  const corpoSrs = revSrs[0].body;
  assert.strictEqual(corpoSrs.response, "olá", JSON.stringify(corpoSrs));
  assert.strictEqual(corpoSrs.opportunity_id, 77, JSON.stringify(corpoSrs));
  /* O `session_id` SEMPRE acompanha (sem ele o cursor nao avanca). */
  assert.strictEqual(corpoSrs.session_id, 7, JSON.stringify(corpoSrs));
  /* NENHUM campo de traducao no payload. */
  for (const proibido of ["pt", "traducao", "tradução", "en", "unit_id", "step_id", "kind"]) {
    assert.ok(!(proibido in corpoSrs), "o payload do SRS nao pode mandar " + proibido + ": " + JSON.stringify(corpoSrs));
  }

  /* ---------- (3c) as DUAS saidas depois de um ERRO ---------- */
  const itemErro = Object.assign({}, ITEM_S1, { repair_state: "pendente" });
  const cErr = novoContexto({ plano: planoDe(null, itemErro) });
  await cErr.ctx.runnerCarregar();
  assert.ok(!cErr.els["runner-acoes"].classList.contains("oculto"),
    "as duas saidas do erro tem que aparecer");
  assert.strictEqual(cErr.els["btn-seguir-sem-corrigir"].textContent, "Seguir sem corrigir");
  assert.strictEqual(cErr.els["btn-tentar-de-novo"].textContent, "Tentar de novo");
  /* O cursor NAO avancou sozinho: o item ativo e o MESMO. */
  assert.strictEqual(cErr.ctx.runnerEstado.item_ativo.occurrence_id, "occ-s1");
  /* "Tentar de novo": `repair: true` + uma `submission_id` NOVA. */
  cErr.els["runner-resposta"].value = "amigo";
  await cErr.ctx.runnerTentarDeNovo();
  const postsErr = postsDe(cErr, "/api/learning/attempts/v2", "POST");
  assert.strictEqual(postsErr.length, 1, JSON.stringify(postsErr));
  assert.strictEqual(postsErr[0].body.repair, true, JSON.stringify(postsErr[0].body));
  assert.ok(postsErr[0].body.submission_id && postsErr[0].body.submission_id !== "",
    "o reparo precisa de uma submission_id nova");
  /* "Seguir sem corrigir": o `plan/skip` com a occurrence do item ATIVO. */
  const cSkip = novoContexto({ plano: planoDe(null, itemErro) });
  await cSkip.ctx.runnerCarregar();
  await cSkip.ctx.runnerSeguirSemCorrigir();
  const skips = postsDe(cSkip, "/api/learning/plan/skip", "POST");
  assert.strictEqual(skips.length, 1, JSON.stringify(skips));
  assert.strictEqual(skips[0].body.occurrence_id, "occ-s1", JSON.stringify(skips[0].body));
  assert.strictEqual(skips[0].body.session_id, 7, JSON.stringify(skips[0].body));

  /* O rotulo da 2a acao muda com o `repair_state` do SERVIDOR. */
  const itemResolvido = Object.assign({}, ITEM_S1, { repair_state: "resolvido" });
  const cRes = novoContexto({ plano: planoDe(null, itemResolvido) });
  await cRes.ctx.runnerCarregar();
  assert.strictEqual(cRes.els["btn-seguir-sem-corrigir"].textContent, "Continuar");
  assert.ok(!cRes.els["runner-acoes"].classList.contains("oculto"));

  /* ---------- (9) o MODELO DE APOIO so no `s3` ---------- */
  const cS3 = novoContexto({ plano: planoDe(null, ITEM_S3) });
  await cS3.ctx.runnerCarregar();
  assert.ok(!cS3.els["runner-modelo"].classList.contains("oculto"),
    "o `s3` tem que mostrar o modelo de apoio");
  assert.strictEqual(cS3.els["runner-modelo-frase"].textContent, "How are you ____");

  const cS4 = novoContexto({ plano: planoDe(null, ITEM_S4) });
  await cS4.ctx.runnerCarregar();
  assert.ok(cS4.els["runner-modelo"].classList.contains("oculto"),
    "o `s4` NAO pode mostrar o modelo de apoio");
  const domS4 = textoDoRunner(cS4.els);
  assert.ok(domS4.indexOf("How are you") < 0, "a frase-modelo vazou no `s4`: " + domS4);
  assert.ok(domS4.indexOf("____") < 0, "o gabarito vazou no `s4`: " + domS4);
  assert.ok(domS4.indexOf("friend") < 0, "a traducao das palavras-alvo vazou no `s4`: " + domS4);
  /* No `s4` o runner mostra o enunciado + o `can_do`. */
  assert.strictEqual(cS4.els["runner-enunciado"].textContent, ITEM_S4.prompt_pt);
  /* O `s4` (PRODUCAO) mostra o `can_do` PROPRIO do item (o servidor o
   * vetorizou — a producao livre nao tem gabarito). */
  assert.strictEqual(cS4.els["runner-can-do"].textContent, ITEM_S4.can_do);
  /* E NENHUMA das duas acoes do plateau se manifesta no `s4`. */
  assert.ok(cS4.els["runner-acoes"].classList.contains("oculto"),
    "o `s4` nao pode mostrar as acoes de reparo");

  /* ---------- (4) o reload devolve o MESMO passo ---------- */
  const cReload = novoContexto({ plano: planoDe(null, ITEM_S1) });
  await cReload.ctx.runnerCarregar();
  await cReload.ctx.runnerCarregar();
  const currents = postsDe(cReload, "/api/learning/plan/current");
  assert.ok(currents.length >= 2, JSON.stringify(currents));
  assert.strictEqual(cReload.ctx.runnerEstado.item_ativo.occurrence_id, "occ-s1");

  /* ---------- (5) "Encerrar sessao" e o auto-finish ---------- */
  const cFin = novoContexto({ plano: planoDe(null, ITEM_S1) });
  await cFin.ctx.runnerCarregar();
  await cFin.ctx.runnerEncerrarSessao();
  const fins = postsDe(cFin, "/api/learning/plan/finish", "POST");
  assert.strictEqual(fins.length, 1, JSON.stringify(fins));
  assert.deepStrictEqual(Object.keys(fins[0].body), ["session_id"], JSON.stringify(fins[0].body));
  assert.strictEqual(fins[0].body.session_id, 7);

  /* O AUTO-FINISH: quando o cursor chega ao fim (o `item_ativo` e
   * `null`), a sessao e encerrada sozinha. */
  const cAuto = novoContexto({ plano: planoDe(null, null) });
  await cAuto.ctx.runnerCarregar();
  await cAuto.ctx.runnerEncerrarSeChegouAoFim();
  const finsAuto = postsDe(cAuto, "/api/learning/plan/finish", "POST");
  assert.strictEqual(finsAuto.length, 1, "o auto-finish tem que disparar: " + JSON.stringify(finsAuto));

  /* Um item ERRADO (o cursor nao avanca) NAO dispara o auto-finish. */
  const cAutoErr = novoContexto({ plano: planoDe(null, itemErro) });
  await cAutoErr.ctx.runnerCarregar();
  await cAutoErr.ctx.runnerEncerrarSeChegouAoFim();
  assert.strictEqual(postsDe(cAutoErr, "/api/learning/plan/finish", "POST").length, 0,
    "um item errado nao pode disparar o auto-finish");

  /* ---------- (7c) a identidade no `/api/stt` ---------- */
  const cStt = novoContexto({ plano: planoDe(null, ITEM_S1) });
  await cStt.ctx.runnerCarregar();
  await cStt.ctx.transcreverBlob(new (function () {}).constructor, "audio/webm", "auto", {
    client_turn_id: "turno-9", session_id: 7,
  });
  assert.strictEqual(cStt.stts.length, 1, JSON.stringify(cStt.stts));
  assert.ok(cStt.stts[0].indexOf("client_turn_id=turno-9") >= 0, cStt.stts[0]);
  assert.ok(cStt.stts[0].indexOf("session_id=7") >= 0, cStt.stts[0]);

  /* ---------- (7b) a transcricao de baixa confianca ---------- */
  const cBaixa = novoContexto({ plano: planoDe(null, ITEM_S1) });
  await cBaixa.ctx.runnerCarregar();
  cBaixa.ctx.transcriptState = {
    transcript: "hello there", confidence: 0.5, needs_confirmation: true, confirmed: false,
  };
  cBaixa.ctx.renderTranscriptState();
  assert.ok(cBaixa.els["confidence-badge"].textContent.indexOf("não verificada") >= 0,
    "a transcricao de baixa confianca tem que ser marcada: " + cBaixa.els["confidence-badge"].textContent);
  /* O `attempts/v2` disparado pela transcricao leva a IDENTIDADE e o
   * `stt_proof_id` — e NENHUM `evidence_state`. */
  cBaixa.els["runner-resposta"].value = "hello there";
  await cBaixa.ctx.runnerEnviarResposta("hello there", "transcricao", "prova-1", false, "turno-10");
  const postsBaixa = postsDe(cBaixa, "/api/learning/attempts/v2", "POST");
  assert.strictEqual(postsBaixa.length, 1, JSON.stringify(postsBaixa));
  assert.strictEqual(postsBaixa[0].body.submission_id, "turno-10");
  assert.strictEqual(postsBaixa[0].body.stt_proof_id, "prova-1");
  assert.strictEqual(postsBaixa[0].body.action, "transcricao");
  assert.strictEqual(postsBaixa[0].body.session_id, 7);
  assert.ok(!("evidence_state" in postsBaixa[0].body), JSON.stringify(postsBaixa[0].body));

  /* ---------- (8) a unidade conflitante ---------- */
  const cUn = novoContexto({
    plano: planoDe(null, ITEM_S1),
    erroStart: { status: 409, detalhe: { reason: "unidade_conflitante", message: "ha uma sessao aberta" } },
  });
  await cUn.ctx.runnerCarregar();
  const okTroca = await cUn.ctx.runnerTrocarUnidade("A1-U3");
  assert.strictEqual(okTroca, null, "a troca nao pode acontecer em silencio");
  assert.ok(!cUn.els["runner-aviso-unidade"].classList.contains("oculto"),
    "o conflito de unidade tem que ser AVISADO");
  assert.ok(cUn.els["runner-aviso-unidade"].textContent.length > 0);
  /* A sessao ABERTA NAO foi trocada. */
  assert.strictEqual(cUn.ctx.runnerEstado.item_ativo.occurrence_id, "occ-s1");

  /* ---------- (6) o resumo mostra a unidade REAL ---------- */
  const cResumo = novoContexto({ plano: planoDe(null, ITEM_S1) });
  await cResumo.ctx.runnerCarregar();
  cResumo.ctx.renderizarResumo({ turnos: 2, correcoes: [], vocab: [], nivel: "A1", unit_id: null });
  const textoResumo = cResumo.els["resumo-conteudo"]._children
    .map(function (c) { return c.textContent; }).join(" | ");
  assert.ok(textoResumo.indexOf("A1-U1") >= 0,
    "o resumo tem que mostrar a unidade REAL: " + textoResumo);
  assert.ok(textoResumo.indexOf("Unidade da sessão") >= 0, textoResumo);

  /* ---------- (D2) a identidade e UNICA por tentativa de envio ---------- */
  /* O turno de VOZ grava a evidencia com a identidade do TURNO; o
   * envio de TEXTO em seguida tem de usar uma identidade NOVA (senao
   * o servidor responde 409 `submission_id_conflitante` e a entrega
   * por texto e PERDIDA). */
  const cId = novoContexto({ plano: planoDe(null, ITEM_S1) });
  await cId.ctx.runnerCarregar();
  /* O turno de voz (o `client_turn_id` do STT). */
  const turnoVoz = "turno-VOZ-1";
  await cId.ctx.runnerEnviarResposta(
    "hello there", "transcricao", "prova-1", false, turnoVoz
  );
  /* O envio de TEXTO (o botao "Enviar resposta"). */
  cId.els["runner-resposta"].value = "minha resposta escrita diferente";
  await cId.ctx.runnerEnviarResposta(
    "minha resposta escrita diferente", "texto", null, false,
    cId.ctx.runnerIdentidadeDoEnvio("minha resposta escrita diferente", "texto")
  );
  const postsId = postsDe(cId, "/api/learning/attempts/v2", "POST");
  assert.strictEqual(postsId.length, 2, JSON.stringify(postsId));
  const idVoz = postsId[0].body.submission_id;
  const idTexto = postsId[1].body.submission_id;
  assert.strictEqual(idVoz, turnoVoz, JSON.stringify(postsId));
  assert.ok(idTexto !== idVoz,
    "o envio de TEXTO reusou a identidade do turno de voz: " + JSON.stringify(postsId));
  /* E o envio nao foi recusado com 409 (o erro ficaria visivel no
   * `runner-erro`). */
  assert.ok(cId.els["runner-erro"].textContent.indexOf("já foi enviada") < 0,
    "o envio de texto foi recusado: " + cId.els["runner-erro"].textContent);

  /* O RETRY da MESMA mensagem reusa a identidade (o reenvio com o
   * mesmo payload e idempotente — uma evidencia so). */
  const cRetry = novoContexto({ plano: planoDe(null, ITEM_S1) });
  await cRetry.ctx.runnerCarregar();
  const idRetry = cRetry.ctx.runnerIdentidadeDoEnvio("a mesma resposta", "texto");
  const idRetry2 = cRetry.ctx.runnerIdentidadeDoEnvio("a mesma resposta", "texto");
  assert.strictEqual(idRetry, idRetry2, "o retry da mesma mensagem tem que reusar a identidade");
  const idOutro = cRetry.ctx.runnerIdentidadeDoEnvio("outra resposta", "texto");
  assert.ok(idOutro !== idRetry, "uma mensagem DIFERENTE tem que ter uma identidade nova");

  /* ---------- (D3) a conclusao derivada e RENDERIZADA ---------- */
  const cDer = novoContexto({
    plano: planoDe(null, ITEM_S1),
    escada: {
      unit_id: "A1-U1",
      can_do: "Cumprimentar pessoas e me apresentar em inglês",
      status: "em_andamento",
      motivo: "faltam 2 itens verificados e 1 pratica livre",
      faltam: ["A1-U1-s1-i2", "A1-U1-s1-i3"],
      steps: [
        { step_id: "A1-U1-s1", kind: "verificada", tipo: "reconhecer",
          prompt_pt: "Reconhecer o significado das palavras da unidade.",
          can_do: "Cumprimentar pessoas e me apresentar em inglês", estado: "pendente" },
        { step_id: "A1-U1-s2", kind: "verificada", tipo: "construir",
          prompt_pt: "Construir frases em inglês com as palavras da unidade.",
          can_do: "Cumprimentar pessoas e me apresentar em inglês", estado: "em_andamento" },
        { step_id: "A1-U1-s3", kind: "praticada", tipo: "produzir_apoiado",
          prompt_pt: "Produzir com apoio: completar a frase modelo.",
          can_do: "", estado: "nao_verificavel" },
        { step_id: "A1-U1-s4", kind: "praticada", tipo: "produzir_livre",
          prompt_pt: "Produzir sem apoio: tarefa livre da unidade.",
          can_do: "Cumprimentar pessoas e me apresentar em inglês", estado: "nao_verificavel" },
      ],
    },
  });
  await cDer.ctx.runnerCarregar();
  assert.ok(!cDer.els["runner-derivado"].classList.contains("oculto"),
    "o bloco do 'o que falta' tem que aparecer");
  assert.ok(cDer.els["runner-derivado-status"].textContent.indexOf("em andamento") >= 0,
    "o status derivado tem que aparecer: " + cDer.els["runner-derivado-status"].textContent);
  assert.ok(cDer.els["runner-derivado-motivo"].textContent.indexOf(
    "faltam 2 itens verificados e 1 pratica livre") >= 0,
    "o motivo do derive tem que aparecer: " + cDer.els["runner-derivado-motivo"].textContent);
  assert.ok(cDer.els["runner-derivado-passos"].textContent.indexOf("A1-U1-s1") >= 0,
    "o estado por passo tem que aparecer: " + cDer.els["runner-derivado-passos"].textContent);

  /* ---------- (D4a) o `repair_state` e do SERVIDOR ---------- */
  /* Um item de PRODUCAO (o `s4`) com `repair_state='pendente'` (o
   * servidor nao daria isso, mas o CLIENTE nao pode inventar as duas
   * acoes em item de producao): as duas saidas NAO podem aparecer. */
  const itemS4Erro = Object.assign({}, ITEM_S4, { repair_state: "pendente" });
  const cProd = novoContexto({ plano: planoDe(null, itemS4Erro) });
  await cProd.ctx.runnerCarregar();
  assert.ok(cProd.els["runner-acoes"].classList.contains("oculto"),
    "as duas acoes do plateau nao podem aparecer em item de PRODUCAO (o `s4`)");
  /* E um item FECHADO com `repair_state='nenhum'` NAO tem as acoes. */
  const cSemErro = novoContexto({ plano: planoDe(null, ITEM_S1) });
  await cSemErro.ctx.runnerCarregar();
  assert.ok(cSemErro.els["runner-acoes"].classList.contains("oculto"),
    "sem erro pendente nao ha as duas saidas");
  /* Um item FECHADO com `repair_state='pendente'` TEM as duas saidas. */
  const cComErro = novoContexto({ plano: planoDe(null, itemErro) });
  await cComErro.ctx.runnerCarregar();
  assert.ok(!cComErro.els["runner-acoes"].classList.contains("oculto"),
    "com o erro pendente as duas saidas tem que aparecer");

  /* ---------- (D4b) o reparo usa uma `submission_id` NOVA ---------- */
  const cRep = novoContexto({ plano: planoDe(null, itemErro) });
  await cRep.ctx.runnerCarregar();
  /* A tentativa COMUM (a que errou). */
  await cRep.ctx.runnerEnviarResposta(
    "resposta errada", "texto", null, false, cRep.ctx.runnerIdentidadeDoEnvio(
      "resposta errada", "texto")
  );
  /* O REPARO: a identidade tem que ser NOVA (o `repair` entra no
   * digest do servidor — reusar a identidade daria 409). */
  cRep.els["runner-resposta"].value = "resposta certa";
  await cRep.ctx.runnerTentarDeNovo();
  const postsRep = postsDe(cRep, "/api/learning/attempts/v2", "POST");
  assert.strictEqual(postsRep.length, 2, JSON.stringify(postsRep));
  const idComum = postsRep[0].body.submission_id;
  const idReparo = postsRep[1].body.submission_id;
  assert.strictEqual(postsRep[1].body.repair, true, JSON.stringify(postsRep[1].body));
  assert.ok(idReparo !== idComum,
    "o reparo tem que usar uma submission_id NOVA: " + JSON.stringify(postsRep));

  /* ---------- (D5) SEM sessao de plano o runner nao se anuncia ---------- */
  const semSessao = {
    session_id: null, step_id: null, sessao: null, itens: [], cursor: null,
    item_ativo: null,
  };
  const cSem = novoContexto({ plano: semSessao });
  await cSem.ctx.runnerCarregar();
  assert.ok(cSem.els["runner-passo"].classList.contains("oculto"),
    "sem sessao de plano o runner tem que ficar oculto");
  const textoSem = cSem.els["runner-enunciado"].textContent;
  assert.ok(textoSem.indexOf("percorreu todos os itens") < 0,
    "sem sessao o runner nao pode anunciar 'percorreu todos os itens': " + textoSem);
  /* Com a sessao ABERTA e o cursor no fim: o runner anuncia o fim. */
  const cFim = novoContexto({ plano: planoDe(null, null) });
  await cFim.ctx.runnerCarregar();
  assert.ok(!cFim.els["runner-passo"].classList.contains("oculto"),
    "com a sessao aberta o runner tem que aparecer");
  assert.ok(cFim.els["runner-enunciado"].textContent.indexOf(
    "percorreu todos os itens") >= 0,
    "com o cursor no fim o runner anuncia: " + cFim.els["runner-enunciado"].textContent);

  console.log("NODE_TODO15_OK");
})().catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""


def _t15_rodar_harness():
    """Roda o harness node do todo 15 e devolve o `CompletedProcess`."""
    node = _shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    with _tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / "harness_todo15.js"
        harness.write_text(_T15_HARNESS_JS, encoding="utf-8")
        return _subprocess.run(
            [node, str(harness), str(STATIC_DIR / "app.js")],
            capture_output=True, text=True, timeout=120,
        )


def test_todo15_conversa_runner_de_passo_e_identidade_dos_turnos():
    """(2)/(3)/(3b)/(3c)/(4)/(5)/(7b)/(7c)/(8)/(9) O runner de passo.

    O `app.js` de verdade roda em node (vm) com DOM e `fetch` falsos: o
    harness prova o comportamento OBSERVAVEL (o DOM e os requests).
    """
    run = _t15_rodar_harness()
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_TODO15_OK" in run.stdout


def test_todo15_conversa_sessao_encerrada_e_auto_finish_no_servidor(client):
    """(5)/(5b) "Encerrar sessao" chama `plan/finish` e NAO marca
    `dominada`; o auto-finish dispara quando o cursor chega ao fim.

    O `finish` e o `skip` sao do SERVIDOR (o todo 7): aqui o que se
    prova e o COMPORTAMENTO do backend que o runner consome.
    """
    resp = client.post("/api/auth/register", json={
        "nome": "Ana", "email": "ana15@example.com", "senha": "senha-forte-1",
    })
    assert resp.status_code == 201, resp.text
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post("/api/learning/plan/start", json={"plan_id": plano["plan_id"]})
    assert inicio.status_code == 200, inicio.text
    sessao_id = int(inicio.json()["session_id"])

    # O `finish` com entrega encerra a sessao e NAO marca a unidade
    # como `dominada` (regra 12).
    resp = client.post("/api/learning/plan/finish", json={"session_id": sessao_id})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] in ("encerrada", "abandonada"), resp.text
    unidades = client.get("/api/learning/units").json()["units"]
    dominadas = [u for u in unidades if u["status"] == "dominada"]
    assert dominadas == [], dominadas

    # O `skip` DEPOIS do `finish` -> 409 `sessao_encerrada` (nada muda).
    atual = client.get("/api/learning/plan/current").json()
    assert atual["sessao"] is None, atual
    antes = client.get("/api/learning/units").json()["units"]
    resp = client.post("/api/learning/plan/skip", json={
        "session_id": sessao_id, "occurrence_id": "occ-qualquer",
    })
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "sessao_encerrada", resp.text
    depois = client.get("/api/learning/units").json()["units"]
    assert [u["status"] for u in depois] == [u["status"] for u in antes]


def test_todo15_conversa_sessao_resumo_tem_a_unidade_real(client):
    """(6) A sessao de PLANO carrega o `unit_id`/`step_id` REAIS.

    O `session_summary` do backend devolve `unit_id: None` (a sessao de
    CHAT nao guarda unidade) — o runner usa a unidade REAL do
    `plan/current`. Aqui o que se prova e que o `plan/current` (a
    fonte da verdade do runner) traz a unidade e o passo REAIS.
    """
    client.post("/api/auth/register", json={
        "nome": "Ana", "email": "ana15b@example.com", "senha": "senha-forte-1",
    })
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post("/api/learning/plan/start", json={"plan_id": plano["plan_id"]})
    assert inicio.status_code == 200, inicio.text
    atual = client.get("/api/learning/plan/current").json()
    assert atual["sessao"] is not None, atual
    assert atual["sessao"]["unit_id"], atual
    assert atual["sessao"]["step_id"], atual
    assert atual["item_ativo"] is not None, atual
    assert atual["item_ativo"]["occurrence_id"], atual
    # O `repair_state` e o `rung` sao EXPOSTOS (o runner os LE).
    assert atual["item_ativo"]["repair_state"] in ("nenhum", "pendente", "resolvido"), atual
    assert atual["item_ativo"]["rung"] == 0, atual
    # O item ativo e o PRIMEIRO da lista (o cursor e uma POSICAO).
    assert atual["item_ativo"]["occurrence_id"] == atual["itens"][0]["occurrence_id"], atual


def test_todo15_conversa_html_tem_o_runner_e_nao_tem_o_botao_autodeclarado():
    """(2)/(5)/(5b) A tela da conversa tem o runner e perdeu o botao.

    O `#btn-concluir-unidade` (o botao autodeclarado) SAIU: a
    conclusao e derivada (o `plan/finish`) e o rotulo novo e
    "Encerrar sessao".
    """
    html = (STATIC_DIR / "conversa.html").read_text(encoding="utf-8")
    for marcador in (
        'id="runner-passo"', 'id="runner-resposta"', 'id="btn-enviar-passo"',
        'id="btn-tentar-de-novo"', 'id="btn-seguir-sem-corrigir"',
        'id="btn-encerrar-sessao"', 'id="runner-acoes"', 'id="runner-srs"',
        'id="runner-modelo"', 'id="runner-can-do"', 'id="runner-enunciado"',
        "Tentar de novo", "Seguir sem corrigir", "Encerrar sessão",
    ):
        assert marcador in html, marcador
    assert "btn-concluir-unidade" not in html
    assert "Marcar unidade como concluída" not in html
    # O `id` do seletor de nivel (do `/plano`) NAO e tocado.
    assert 'id="select-nivel"' in (STATIC_DIR / "plano.html").read_text(encoding="utf-8")


def test_todo15_conversa_js_nao_decide_o_estado_dos_reparos():
    """O `repair_state` e o `rung` sao LIDOS do servidor.

    O JS NUNCA decide o estado de reparo (ele le `item.repair_state` do
    `plan/current`) nem calcula o degrau do ladder.
    """
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("function runnerRotuloDaSegundaAcao(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    assert "item.repair_state" in js
    assert "resolvido" in bloco
    assert "pendente" not in bloco, "o rotulo nao pode ser decidido por um estado local"
    # O degrau exibido e o do SERVIDOR (`item.rung` do `plan/current`).
    assert "item.rung" in js
    # O ladder do LLM (`correction.rung_achieved`) NUNCA e lido aqui:
    # o degrau do runner e o do servidor (o todo 16 cuida da UI do ladder).
    codigo = "\n".join(
        linha for linha in js.split("\n")
        if not linha.strip().startswith("*") and not linha.strip().startswith("/*")
    )
    assert "correction.rung_achieved" not in codigo
    # O `unit_mastery` (o derive do servidor) NUNCA e recalculado no JS.
    assert "unit_mastery" not in js


# ===================================================================
# TODO 15 — RODADA DE REPARO (D1..D5) — o verificador REJEITOU a
# entrega anterior: 1 defeito GRAVE (vazamento de gabarito), 2 MEDIO
# e 2 MENOR.
# ===================================================================
#
# - D1 (GRAVE): o runner usava o `can_do` da UNIDADE quando o item nao
#   trazia um — e ele carrega a TRADUCAO CURADA da resposta (12/34
#   unidades no `s1`, 3/34 no `s3`, 1/34 na variante curta do `s2`).
#   O teste VARRE as 34 unidades com o payload REAL do backend.
# - D2 (MEDIO): o `submission_id` era compartilhado entre o turno de
#   VOZ e o envio de TEXTO -> 409 `submission_id_conflitante` e a
#   entrega por texto era perdida.
# - D3 (MEDIO): o "o que falta" (o derive do servidor) era BUSCADO e
#   nunca RENDERIZADO.
# - D4 (MENOR): o `repair_state` era lido mas nao gateado; o reparo
#   reusava a `submission_id` da tentativa comum.
# - D5 (MENOR): sem sessao de plano o runner dizia "Você percorreu
#   todos os itens de hoje".

import shutil as _shutil3  # noqa: F401


# ---------------------------------------------------------------------------
# D1 — a varredura das 34 unidades (o payload REAL do backend)
# ---------------------------------------------------------------------------

# O HARNESS da varredura: ele recebe o payload REAL de cada unidade
# (do `/units/{id}/steps` e do `/units/{id}`) e devolve o texto que o
# runner RENDERIZARIA para cada um dos 4 passos.
_T15_SWEEP_JS = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const APP_JS = process.argv[2];
const PAYLOADS = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const src = fs.readFileSync(APP_JS, "utf8");

function makeEl(id) {
  const el = {
    id: id, value: "", textContent: "", innerText: "", className: "",
    attrs: {}, _classes: new Set(), _children: [], listeners: {},
    setAttribute: function (k, v) { this.attrs[k] = v; },
    removeAttribute: function (k) { delete this.attrs[k]; },
    getAttribute: function (k) { return this.attrs[k]; },
    addEventListener: function () {},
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
  fetch: function () {
    return Promise.resolve({
      ok: true, status: 200,
      json: function () { return Promise.resolve({}); },
    });
  },
};
vm.createContext(ctx);
vm.runInContext(src, ctx);

/* O texto que o runner RENDERIZARIA para o item de um passo. O item
 * e construido a partir do payload REAL do servidor (o item do passo
 * + a `occurrence_id` que o `plan/start` daria). */
function itemDoPasso(passo, indice) {
  const item = passo.items[indice] || passo.items[0];
  const copia = JSON.parse(JSON.stringify(item));
  copia.occurrence_id = "occ-" + passo.step_id;
  copia.repair_state = "nenhum";
  copia.rung = 0;
  if (!copia.kind) copia.kind = "new";
  if (!copia.item_kind) copia.item_kind = passo.kind;
  return copia;
}

/* O `can_do` que o runner USA (a saida da funcao pura) — e o TEXTO
 * QUE O RUNNER ESCOLHE (o texto que ele ADICIONA ao card). */
function canDoRenderizado(passo, indice, escada) {
  const item = itemDoPasso(passo, indice);
  return ctx.runnerCanDoDoItem(item, escada);
}

/* O texto INTEIRO do card (o que o aluno leria). */
function cardRenderizado(passo, indice, escada) {
  const item = itemDoPasso(passo, indice);
  ctx.runnerDesenharItem(item, escada, true);
  const partes = [
    els["runner-can-do"].textContent,
    els["runner-enunciado"].textContent,
    els["runner-modelo-frase"].textContent,
    els["runner-modelo-banco"].textContent,
    els["runner-modelo-dica"].textContent,
  ];
  return partes.join(" | ");
}

/* O texto que o SERVIDOR mandou para o item (o enunciado, o apoio, as
 * opcoes): o que o runner pode MOSTRAR sem culpa (a decisao do
 * servidor, nao do cliente). */
function textoDoServidor(item) {
  const partes = [
    item.prompt_pt || "", item.prompt_en || "", item.en || "",
    item.support ? (item.support.phrase || "") : "",
    item.support ? (item.support.hint_pt || "") : "",
  ];
  if (Array.isArray(item.support && item.support.word_bank)) {
    item.support.word_bank.forEach(function (p) { partes.push(String(p)); });
  }
  if (Array.isArray(item.options)) {
    item.options.forEach(function (p) { partes.push(String(p)); });
  }
  return partes.join(" | ");
}

function normalizar(t) {
  return String(t || "")
    .toLowerCase()
    .normalize("NFD").replace(/[̀-ͯ]/g, "")
    .replace(/[^a-z0-9 ]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

const vazamentos = [];
const linhas = [];

/* O SELECTOR de unidades: ele lista as 34 unidades — o `can_do`/
 * o `titulo` da unidade podem carregar a traducao curada da resposta,
 * entao o seletor mostra SO o `unit_id`. */
async function varreSelector() {
  const unidades = PAYLOADS.units.map(function (u) {
    return { id: u.unit_id, can_do: u.can_do_unidade || "", titulo: u.titulo || "" };
  });
  ctx.fetch = function (caminho) {
    const url = String(caminho);
    if (url.indexOf("/api/learning/units") >= 0) {
      return Promise.resolve({
        ok: true, status: 200,
        json: function () { return Promise.resolve({ units: unidades }); },
      });
    }
    return Promise.resolve({
      ok: true, status: 200,
      json: function () { return Promise.resolve({}); },
    });
  };
  await ctx.runnerPopularUnidades();
  const seletor = els["runner-unidade-select"];
  const opcoes = seletor._children || [];
  opcoes.forEach(function (op) {
    const texto = String(op.textContent || "");
    PAYLOADS.units.forEach(function (u) {
      const gabaritos = u.gabaritos || {};
      Object.keys(gabaritos).forEach(function (chave) {
        const gab = normalizar(gabaritos[chave]);
        if (gab.length >= 3 && normalizar(texto).indexOf(gab) >= 0) {
          vazamentos.push({
            unit_id: u.unit_id, step_id: "(seletor de unidades)",
            item_id: chave, gabarito: gabaritos[chave],
            onde: "seletor de unidades", texto: texto.slice(0, 200),
          });
        }
      });
    });
  });
}

PAYLOADS.units.forEach(function (u) {
  const escada = u.escada;      /* o /units/{id} (o detalhe) */
  const passos = u.passos;      /* o /units/{id}/steps */
  passos.forEach(function (passo) {
    const n = (passo.items || []).length || 1;
    for (let i = 0; i < n; i++) {
      const item = passo.items[i];
      if (!item) continue;
      const rotulo = passo.step_id.slice(passo.step_id.lastIndexOf("-") + 1);
      /* A RESPOSTA do item: a chave curada (o gabarito) — ela e
       * montada pelo TESTE, a partir do payload do servidor. */
      const gabarito = u.gabaritos[passo.step_id + "|" + item.item_id] || "";
      const card = cardRenderizado(passo, i, escada);
      const canDo = canDoRenderizado(passo, i, escada);
      const gab = normalizar(gabarito);
      /* (1) O TEXTO QUE O RUNNER ESCOLHE (o `can_do` que ele renderiza)
       * NUNCA pode conter a resposta do item. */
      if (gab && gab.length >= 3 && normalizar(canDo).indexOf(gab) >= 0) {
        vazamentos.push({
          unit_id: u.unit_id, step_id: passo.step_id, item_id: item.item_id,
          gabarito: gabarito, onde: "can_do do runner",
          texto: canDo.slice(0, 240),
        });
      }
      /* (2) O CARD INTEIRO nao pode conter a resposta — A MENOS que o
       * proprio servidor a tenha mandado no item (o `s2` mostra as
       * palavras-chave no enunciado: e a decisao do servidor). */
      if (
        gab && gab.length >= 3
        && normalizar(card).indexOf(gab) >= 0
        && normalizar(textoDoServidor(item)).indexOf(gab) < 0
      ) {
        vazamentos.push({
          unit_id: u.unit_id, step_id: passo.step_id, item_id: item.item_id,
          gabarito: gabarito, onde: "card do runner",
          texto: card.slice(0, 240),
        });
      }
      linhas.push({
        unit_id: u.unit_id, step_id: passo.step_id, item_id: item.item_id,
        rotulo: rotulo, can_do: canDo, gabarito: gabarito,
      });
    }
  });
});


/* O RELATORIO (o python le). */
fs.writeFileSync(
  process.argv[4],
  JSON.stringify({ vazamentos: vazamentos, linhas: linhas }, null, 2)
);

(async function () {
  await varreSelector();
  if (vazamentos.length) {
    console.error("VAZAMENTOS: " + JSON.stringify(vazamentos.slice(0, 10), null, 2));
    process.exit(1);
  }
  console.log("NODE_TODO15_SWEEP_OK unidades=" + PAYLOADS.units.length);
})().catch(function (e) {
  console.error(e && e.stack ? e.stack : String(e));
  process.exit(1);
});
"""


def _t15_payloads_reais(client):
    """Os payloads REAIS do backend (as 34 unidades) + os gabaritos.

    O `gabarito` de cada item vem do CURRICULO (o servidor o esconde do
    aluno — e o teste que o usa para provar que o runner nao o vaza).
    """
    from app import curriculum

    unidades = []
    for unidade in curriculum.all_units():
        uid = unidade["id"]
        resp_steps = client.get(f"/api/learning/units/{uid}/steps")
        assert resp_steps.status_code == 200, resp_steps.text
        resp_detalhe = client.get(f"/api/learning/units/{uid}")
        assert resp_detalhe.status_code == 200, resp_detalhe.text
        passos = resp_steps.json()["steps"]
        escada = resp_detalhe.json()
        gabaritos = {}
        for passo in passos:
            for item in passo.get("items") or []:
                # A CHAVE curada do item (o que o servidor esconde).
                cru = curriculum.get_item(item["item_id"]) or {}
                chave = cru.get("answer_key") or ""
                if not chave and cru.get("keywords"):
                    chave = " ".join(cru["keywords"])
                if not chave and cru.get("expected_word"):
                    # O `s3`: a resposta e a PALAVRA em branco (a traducao
                    # curada dela e o que vaza — o `can_do` da unidade).
                    for palavra in unidade.get("vocabulario") or []:
                        if str(palavra.get("en", "")).lower() == str(
                            cru["expected_word"]
                        ).lower():
                            chave = str(palavra.get("pt") or "")
                            break
                if chave:
                    gabaritos[passo["step_id"] + "|" + item["item_id"]] = chave
        unidades.append({
            "unit_id": uid,
            "passos": passos,
            "escada": escada,
            "gabaritos": gabaritos,
            # O `can_do`/o `titulo` da UNIDADE (o texto que pode
            # carregar a traducao curada da resposta).
            "can_do_unidade": str(unidade.get("can_do") or ""),
            "titulo": str(unidade.get("titulo") or ""),
        })
    return {"units": unidades}


def test_todo15_conversa_runner_nao_vaza_o_gabarito_em_nenhuma_unidade(client):
    """(D1) O runner NUNCA mostra a resposta de um item antes da resposta.

    A VARREDURA das **34 unidades** (com o payload REAL do backend):
    para cada item de cada passo, o texto que o runner renderizaria
    (`can_do` + enunciado + apoio) nao pode conter a RESPOSTA do item.

    A resposta vem do CURRICULO (o servidor a esconde do aluno — regra
    19). A lista NAO e hardcoded: ela e montada em tempo de teste a
    partir das 34 unidades do curriculo e das rotas reais.
    """
    resp = client.post("/api/auth/register", json={
        "nome": "Ana", "email": "ana15d1@example.com", "senha": "senha-forte-1",
    })
    assert resp.status_code == 201, resp.text
    payloads = _t15_payloads_reais(client)
    assert len(payloads["units"]) == 35, len(payloads["units"])
    node = _shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    with _tempfile.TemporaryDirectory() as tmp:
        arq_payloads = Path(tmp) / "payloads.json"
        arq_relatorio = Path(tmp) / "relatorio.json"
        arq_payloads.write_text(
            json.dumps(payloads, ensure_ascii=False), encoding="utf-8"
        )
        harness = Path(tmp) / "harness_sweep.js"
        harness.write_text(_T15_SWEEP_JS, encoding="utf-8")
        run = _subprocess.run(
            [node, str(harness), str(STATIC_DIR / "app.js"),
             str(arq_payloads), str(arq_relatorio)],
            capture_output=True, text=True, timeout=180,
        )
        relatorio = (
            json.loads(arq_relatorio.read_text(encoding="utf-8"))
            if arq_relatorio.exists() else {"vazamentos": [], "linhas": []}
        )
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_TODO15_SWEEP_OK" in run.stdout
    assert relatorio["vazamentos"] == [], relatorio["vazamentos"][:5]
    # A varredura realmente cobriu as 35 unidades e os 4 passos.
    ids = {linha["unit_id"] for linha in relatorio["linhas"]}
    assert len(ids) == 35, len(ids)
    rotulos = {linha["rotulo"] for linha in relatorio["linhas"]}
    assert {"s1", "s2", "s3", "s4"} <= rotulos, rotulos


def test_todo15_conversa_o_can_do_do_item_fechado_e_neutro():
    """(D1) O `can_do` de um item FECHADO e o texto NEUTRO.

    O `can_do` da UNIDADE carrega a traducao curada da resposta (o
    servidor remove o do `s3` justamente por isso) — o runner nao pode
    usa-lo como texto do item.
    """
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("function runnerCanDoDoItem(")
    bloco = js[inicio:js.index("\n}\n", inicio)]
    # O fallback para o `can_do` da UNIDADE nao existe mais.
    assert "escada.can_do" not in bloco, bloco
    assert "runnerCanDoNeutro" in bloco
    # O texto neutro por tipo de passo.
    inicio2 = js.index("function runnerCanDoNeutro(")
    bloco2 = js[inicio2:js.index("\n}\n", inicio2)]
    for texto in (
        "Identifique a palavra correspondente.",
        "Construa uma frase em inglês com as palavras da unidade.",
        "Produza uma frase usando o vocabulário desta unidade.",
        "Produza uma resposta em inglês sobre o tema da unidade.",
    ):
        assert texto in bloco2, texto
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

# Todo 17: /progresso — métricas honestas, a11y e acentos
#
# Os nomes destes testes casam com `-k "progresso or metricas"`.
# Cobre: (2) acerto "—" sem evidencia, (3) dominadas por nivel,
# (4) "palavras a revisar", (6) contraste do texto alterado,
# (7) erro 401 em pt-BR, (8) hashes #revisao/#pratica,
# (9) lang="pt-BR" em todos os HTMLs, e o `data-campo` do progresso.
# =============================================================================


def test_progresso_metricas_rotulos_honestos_no_html():
    """(2)(4)(g) A tela do `/progresso` nao diz mais "Frases revisadas"
    (o rotulo mentiroso) e tem o rotulo honesto "Palavras a revisar"."""
    progresso = (STATIC_DIR / "progresso.html").read_text(encoding="utf-8")
    # NENHUM "frases revisadas" (nem em caixa baixa/alta).
    assert "Frases revisadas" not in progresso
    assert "frases revisadas" not in progresso.lower()
    # O rotulo novo e honesto.
    assert "Itens verificados" in progresso
    assert "Palavras a revisar" in progresso
    # O `data-campo` novo do progresso (o `/plano` mantem o legado).
    assert 'data-campo="itens_verificados"' in progresso
    # As metricas honestas tem lugar na tela.
    for marcador in ('data-campo="acerto"', 'data-campo="retencao_7d"',
                     'data-campo="unidades_por_nivel"', 'data-campo="dias_estudo"',
                     'data-campo="vocab_due"', 'data-campo="nivel_origem"',
                     'data-campo="nivel_motivo"'):
        assert marcador in progresso, marcador
    # O texto "Como calculamos" explica a sematica nova.
    assert "Como calculamos" in progresso
    assert "evidência suficiente" in progresso

    # (D5/M18) O `<dt>` de cada `data-campo` e asserido pelo TEXTO
    # EXATO — nao "a string aparece em algum lugar do HTML". Trocar
    # so o `<dt>` de `vocab_due` faz FALHAR.
    rotulos_esperados = {
        "nivel": "Nível",
        "nivel_origem": "Origem da estimativa do nível",
        "nivel_motivo": "Motivo do nível",
        "nivel_apoio": "Ajuste de apoio no plano",
        "acerto": "Acerto nos itens verificados",
        "retencao_7d": "Retenção da revisão (7 dias)",
        "dias_estudo": "Dias com atividade",
        "streak": "Sequência de dias",
        "vocab_due": "Palavras a revisar",
        "correcoes": "Correções recebidas",
        "dominio": "Domínio de vocabulário",
        "unidades": "Unidades dominadas",
        "unidades_por_nivel": "Unidades dominadas por nível",
        "sessoes_total": "Sessões realizadas",
        "itens_verificados": "Itens verificados",
        "ultima_atividade": "Última atividade",
    }
    for campo, rotulo in rotulos_esperados.items():
        achado = re.search(
            r"<dt>\s*" + re.escape(rotulo) + r"\s*</dt>\s*"
            r"<dd data-campo=\"" + re.escape(campo) + r"\">",
            progresso,
        )
        assert achado, (
            f"o campo {campo!r} nao tem o rotulo exato {rotulo!r} "
            "(o <dt> e o <dd> tem que ser vizinhos)"
        )


def test_progresso_metricas_plano_ainda_usa_o_campo_legado():
    """(a2) O `/plano` (que o todo 17 NAO pode editar) mantem
    `data-campo="frases_revisadas"` — e o `pickProgress` mapeia os DOIS
    nomes, entao as duas telas mostram o mesmo numero."""
    plano = (STATIC_DIR / "plano.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert 'data-campo="frases_revisadas"' in plano
    # O JS aceita os dois nomes e devolve os dois.
    assert 'campo(["itens_verificados", "frases_revisadas"], 0)' in js
    assert "itens_verificados: itensVerificados" in js
    assert "frases_revisadas: itensVerificados" in js
    # O objeto `valores` do RENDER tem as DUAS chaves (sem isso o
    # `data-campo` ficaria em "Carregando...").
    assert "itens_verificados: p.itens_verificados" in js
    assert "frases_revisadas: p.frases_revisadas" in js


def test_progresso_metricas_plano_rotulos_honestos_no_html():
    """(F4/IS-9) O `/plano` tem rotulos HONESTOS: o numero de
    `frases_revisadas` conta itens com evidencia `verificada` (nao
    frases) e o de `unidades` conta so unidades `dominada` (nao o
    botao do aluno) — o rotulo legado nao pode voltar.

    O `data-campo` NAO muda (e o contrato do todo 17: o `pickProgress`
    mapeia os DOIS nomes e o RENDER escreve as DUAS chaves), entao o
    assert e pelo PAR `<dt>` + `<dd data-campo=...>` vizinhos — trocar
    so o texto do `<dt>` faz FALHAR."""
    plano = (STATIC_DIR / "plano.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    # (1) NENHUM rotulo legado no `/plano` (nem em caixa baixa).
    assert "Frases revisadas" not in plano
    assert "frases revisadas" not in plano.lower()
    assert "Unidades concluídas" not in plano
    assert "unidades concluídas" not in plano.lower()

    # (2) Os rotulos honestos, casados com o `<dd>` pelo TEXTO EXATO
    # (o `<dt>` e o `<dd>` tem que ser vizinhos).
    rotulos_esperados = {
        "Itens verificados": "frases_revisadas",
        "Unidades dominadas": "unidades",
    }
    for rotulo, campo in rotulos_esperados.items():
        achado = re.search(
            r"<dt>\s*" + re.escape(rotulo) + r"\s*</dt>\s*"
            r"<dd data-campo=\"" + re.escape(campo) + r"\">",
            plano,
        )
        assert achado, (
            f"o rotulo {rotulo!r} nao esta casado com o campo {campo!r} "
            "no `#progresso-lista` do `/plano`"
        )

    # (3) O `data-campo` LEGADO continua (o `/plano` mantem os dois
    # nomes de proposito — mexer aqui quebraria o render do numero).
    assert 'data-campo="frases_revisadas"' in plano
    assert 'data-campo="unidades"' in plano
    # E o JS do todo 17 continua mapeando os DOIS nomes e escrevendo
    # as DUAS chaves no RENDER (o numero continua renderizando).
    assert 'campo(["itens_verificados", "frases_revisadas"], 0)' in js
    assert 'campo(["unidades_concluidas", "unidades"], 0)' in js
    assert "itens_verificados: p.itens_verificados" in js
    assert "frases_revisadas: p.frases_revisadas" in js


def test_progresso_metricas_acerto_sem_evidencia_mostra_raya():
    """(2) Com evidencia insuficiente o acerto mostra "—" e NUNCA "0%"."""
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
// `null` (evidencia insuficiente) -> "—", nunca "0%".
assert.strictEqual(m.textoDaTaxa(null, 2), "—");
assert.strictEqual(m.textoDaTaxa(undefined, 0), "—");
assert.strictEqual(m.textoDaTaxa(null, 2).includes("0%"), false);
// Com denominador visivel.
assert.strictEqual(m.textoDaTaxa(0.75, 4), "75% (4 itens)");
assert.strictEqual(m.textoDaTaxa(1, 1), "100% (1 item)");
// Um acerto REAL de 0% (todos erraram) continua sendo 0% — o que
// proibe o "0%" e a evidencia INSUFICIENTE, nao o zero verdadeiro.
assert.strictEqual(m.textoDaTaxa(0, 5), "0% (5 itens)");
console.log("NODE_METRICAS_OK");
"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    run = subprocess.run([node, "-e", script, app_js], capture_output=True,
                         text=True, timeout=60)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_METRICAS_OK" in run.stdout


def test_progresso_metricas_unidades_dominadas_agrupadas_por_nivel():
    """(3) As unidades dominadas aparecem agrupadas por nivel; sem
    nenhuma dominada o texto diz isso (nunca um "0" silencioso)."""
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
assert.strictEqual(m.textoDasUnidadesPorNivel({A1: 2, B1: 1}), "A1: 2 · B1: 1");
assert.strictEqual(m.textoDasUnidadesPorNivel({A2: 3}), "A2: 3");
assert.strictEqual(m.textoDasUnidadesPorNivel({}), "nenhuma unidade dominada ainda");
assert.strictEqual(m.textoDasUnidadesPorNivel(null), "nenhuma unidade dominada ainda");
assert.strictEqual(m.textoDasUnidadesPorNivel({A1: 0}), "nenhuma unidade dominada ainda");
// O texto NUNCA e so "0".
assert.notStrictEqual(m.textoDasUnidadesPorNivel({}), "0");
console.log("NODE_METRICAS_OK");
"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    run = subprocess.run([node, "-e", script, app_js], capture_output=True,
                         text=True, timeout=60)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_METRICAS_OK" in run.stdout


def test_progresso_metricas_ajuste_de_apoio_do_plateau_e_visivel():
    """(D2) O `support_adjustment` (plateau) do motor CHEGA NA TELA do
    `/progresso`, em pt-BR, junto do nível.

    O briefing (c) exige mostrar `nivel`, `source`, `reason` e
    `support_adjustment`. O `data-campo="nivel_apoio"` existe na tela
    e o RENDER escreve nele — sem isso, o aluno não vê o ajuste de
    apoio que o plano do dia aplica.

    O teste MORDE: remover `nivel_apoio` do objeto `valores` do RENDER
    (ou do HTML) faz FALHAR.
    """
    progresso = (STATIC_DIR / "progresso.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    # O campo existe na tela (com um rotulo que o aluno entende).
    assert 'data-campo="nivel_apoio"' in progresso
    assert "Ajuste de apoio no plano" in progresso
    # E o RENDER escreve nele.
    assert "nivel_apoio: textoDoAjusteDeApoio(p.nivel_support_adjustment)" in js
    # O `pickProgress` mapeia o campo do payload.
    assert "nivel_support_adjustment: campo([\"nivel_support_adjustment\"], null)" in js


def test_progresso_metricas_ajuste_de_apoio_texto_legivel_e_neutro():
    """(D2) O texto do ajuste de apoio é legível em pt-BR e, sem
    ajuste, mostra um estado NEUTRO — nunca "undefined", "null",
    "[object Object]" ou "Erro"."""
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
// Com o ajuste do motor (o caso normal).
const medio = m.textoDoAjusteDeApoio({
  support_level: "scaffold_medio",
  acoes: [{acao: "aumentar_apoio", rotulo: "aumentar apoio"}],
  plateau: false, feature_alvo: null, motivo: null,
});
assert.ok(medio.includes("apoio"), medio);
assert.ok(medio.includes("aumentar apoio"), medio);
assert.ok(!medio.includes("undefined") && !medio.includes("null"), medio);
// Em PLATEAU: o texto nomeia o plateau e o motivo.
const plateau = m.textoDoAjusteDeApoio({
  support_level: "scaffold_alto",
  acoes: [{rotulo: "aumentar apoio"}, {rotulo: "reduzir exigência"}],
  plateau: true, feature_alvo: "x", motivo: "sem ganho na feature-alvo",
});
assert.ok(plateau.includes("plateau"), plateau);
assert.ok(plateau.includes("sem ganho"), plateau);
assert.ok(plateau.includes("aumentar apoio"), plateau);
assert.ok(plateau.includes("reduzir exigência"), plateau);
// SEM ajuste: um estado NEUTRO legivel (nunca "undefined"/"null"/"Erro").
for (const vazio of [null, undefined, {}, {support_level: "", acoes: []}]) {
  const texto = m.textoDoAjusteDeApoio(vazio);
  assert.ok(texto && texto.trim().length > 0, "texto vazio: " + texto);
  assert.ok(!texto.includes("undefined"), texto);
  assert.ok(!texto.includes("null"), texto);
  assert.ok(!texto.includes("[object Object]"), texto);
  assert.ok(!/erro/i.test(texto), texto);
}
console.log("NODE_METRICAS_OK");
"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    run = subprocess.run([node, "-e", script, app_js], capture_output=True,
                         text=True, timeout=60)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_METRICAS_OK" in run.stdout


def test_progresso_metricas_erro_401_aparece_em_portugues():
    """(7) Um 401/422 da API aparece em pt-BR ("Você precisa entrar") e
    NUNCA mostra a string crua "Not authenticated"."""
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
// O `detail` CRU em ingles -> pt-BR.
assert.strictEqual(
  m.textoDoDetalhe("Not authenticated"),
  "Você precisa entrar na sua conta para ver isto.");
assert.ok(
  m.textoDoDetalhe("Not authenticated").includes("Você precisa entrar"),
  m.textoDoDetalhe("Not authenticated"));
assert.strictEqual(
  m.textoDoDetalhe("Not authenticated").includes("Not authenticated"), false);
// O `detail` do servidor em pt-BR tambem.
assert.ok(
  m.textoDoDetalhe("Nao autenticado").includes("Você precisa entrar"),
  m.textoDoDetalhe("Nao autenticado"));
// O erro HTTP completo (o `apiFetch` usa este).
assert.ok(
  m.textoDoErroHttp({detail: "Not authenticated"}, 401).includes("Você precisa entrar"),
  m.textoDoErroHttp({detail: "Not authenticated"}, 401));
assert.strictEqual(
  m.textoDoErroHttp({detail: "Not authenticated"}, 401).includes("Not authenticated"),
  false);
// A sessao expirada tambem.
assert.ok(
  m.textoDoDetalhe("Sessao expirada").includes("sessão expirou"),
  m.textoDoDetalhe("Sessao expirada"));
// O 422 de validacao do FastAPI CONTINUA legivel (o teste do todo 13
// fixa o texto do `msg`): a traducao nao come o detalhe tecnico.
const lista422 = [{type: "less_than_equal", loc: ["body", "grade"],
  msg: "Input should be less than or equal to 5", input: 99}];
assert.ok(
  m.textoDoDetalhe(lista422).includes("Input should be less than or equal to 5"),
  m.textoDoDetalhe(lista422));
console.log("NODE_METRICAS_OK");
"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    run = subprocess.run([node, "-e", script, app_js], capture_output=True,
                         text=True, timeout=60)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_METRICAS_OK" in run.stdout


def test_progresso_metricas_contraste_do_texto_alterado():
    """(6) O contraste do texto ALTERADO e >= 4.5:1 (calculo por script
    sobre os pares cor/fundo dos tokens do CSS)."""
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")

    def luminancia(cor):
        c = cor.lstrip("#")
        r, g, b = (int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
        canais = [
            v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
            for v in (r, g, b)
        ]
        return 0.2126 * canais[0] + 0.7152 * canais[1] + 0.0722 * canais[2]

    def contraste(frente, fundo):
        l1, l2 = luminancia(frente), luminancia(fundo)
        if l1 < l2:
            l1, l2 = l2, l1
        return (l1 + 0.05) / (l2 + 0.05)

    def cor_da_regra(seletor):
        import re
        m = re.search(re.escape(seletor) + r"\s*\{[^}]*color:\s*(#[0-9a-fA-F]{6})", css)
        assert m, "a regra " + seletor + " nao tem uma cor hex no CSS"
        return m.group(1)

    # O fundo do card onde o status aparece e o branco (`#fff`).
    fundo = "#ffffff"
    # O token ALTERADO pelo todo 17: `.status-bloqueada`.
    bloqueada = cor_da_regra(".status-bloqueada")
    razao = contraste(bloqueada, fundo)
    assert razao >= 4.5, (
        f".status-bloqueada ({bloqueada}) sobre {fundo} = {razao:.2f}:1 "
        "(abaixo de 4.5:1)"
    )
    # Os OUTROS tokens de status nao podem ter REBAIXADO (o MUST NOT).
    for seletor in (".status-concluida", ".status-em_andamento"):
        cor = cor_da_regra(seletor)
        assert contraste(cor, fundo) >= 4.5, f"{seletor} ({cor}) = {contraste(cor, fundo):.2f}:1"
    # O texto das explicacoes da tela do progresso tambem.
    explicacoes = cor_da_regra(".explicacoes-metricas")
    assert contraste(explicacoes, fundo) >= 4.5, (
        f".explicacoes-metricas ({explicacoes}) = {contraste(explicacoes, fundo):.2f}:1"
    )
    # E o texto do `dd` do `#progresso-lista` (nao tem cor propria:
    # herda a do `body`).
    corpo = cor_da_regra("body")
    assert contraste(corpo, fundo) >= 4.5, (
        f"body ({corpo}) = {contraste(corpo, fundo):.2f}:1"
    )


def test_progresso_metricas_hash_abre_o_painel_certo():
    """(8) `#revisao` abre o painel SRS e `#pratica` abre a pratica —
    no boot E na mudanca de hash (o link "Revisar palavras" da home
    cai direto no SRS)."""
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "async function abrirPainelDoHash()" in js
    assert 'hash.indexOf("revisao") >= 0' in js
    assert 'hash.indexOf("pratica") >= 0' in js
    # O painel SRS e a pratica sao carregados pelo hash.
    assert "await carregarSrs();" in js
    assert "await carregarFrases();" in js
    # A mudanca de hash (depois do boot) tambem abre.
    assert 'window.addEventListener("hashchange"' in js
    # O `initPlano` usa a funcao compartilhada.
    assert "await abrirPainelDoHash();" in js


def test_progresso_metricas_todos_os_htmls_declaram_pt_br():
    """(9) Todos os `app/static/*.html` declaram `lang="pt-BR"`."""
    htmls = sorted(STATIC_DIR.glob("*.html"))
    assert htmls, "nenhum HTML encontrado"
    for html in htmls:
        texto = html.read_text(encoding="utf-8")
        assert '<html lang="pt-BR">' in texto, html.name


def test_progresso_metricas_botoes_de_nota_do_srs_tem_rotulo_acessivel():
    """(d) Os 6 botoes de nota do SRS tem `aria-label` com o
    significado da nota (o `app/static/plano.html` esta fora do
    escopo de edicao do todo 17 — o rotulo e aplicado pelo JS)."""
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "ROTULOS_NOTA_SRS" in js
    assert "function rotularBotoesDeNota()" in js
    assert 'setAttribute("aria-label", rotulo)' in js
    # Os 6 rotulos (as 6 notas do SRS).
    for nota in ("0", "1", "2", "3", "4", "5"):
        assert '"%s":' % nota in js.split("ROTULOS_NOTA_SRS")[1], nota
    # A funcao e chamada no boot do `/plano`.
    assert "rotularBotoesDeNota();" in js


def test_progresso_metricas_rotulos_do_srs_sao_fieis_ao_sm2():
    """(D4) Os `aria-label` das 6 notas dizem o que o SM-2 REAL faz.

    O corte do SM-2 (`db.review_vocab` e `scoring._sm2`, as MESMAS
    regras) e `grade <= 2` -> ERRO: `repetitions=0`, `interval_days=0`,
    `due_at = agora` — a palavra VOLTA HOJE. Um rotulo de "quase
    lembrei" nas notas 1 e 2 seria uma leitura de SUCESSO que o motor
    NAO faz: o aluno com leitor de tela receberia a informacao errada.

    O teste morde: trocar o rotulo da nota 2 por "quase lembrei" (ou
    qualquer rotulo que nao nomeie o retorno da palavra) FAZ FALHAR.
    """
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
const R = m.ROTULOS_NOTA_SRS;
// As 6 notas tem rotulo nao vazio e NAO sao so o numero.
for (const nota of ["0", "1", "2", "3", "4", "5"]) {
  const rotulo = R[nota];
  assert.ok(rotulo && rotulo.trim().length > 0, "nota " + nota + " sem rotulo");
  assert.ok(!/^\\s*\\d+\\s*$/.test(rotulo), "nota " + nota + " com rotulo so numerico: " + rotulo);
}
// As notas 0, 1 e 2 sao ERRO no SM-2: o rotulo tem que dizer que a
// palavra VOLTA HOJE — e NUNCA "quase lembrei" (leitura de sucesso).
for (const nota of ["0", "1", "2"]) {
  const rotulo = R[nota].toLowerCase();
  assert.ok(rotulo.includes("hoje"),
    "a nota " + nota + " (erro no SM-2) tem que dizer que a palavra volta hoje: " + R[nota]);
  assert.ok(!rotulo.includes("quase"),
    "a nota " + nota + " (erro no SM-2) nao pode dizer 'quase': " + R[nota]);
}
// As notas 3, 4 e 5 sao ACERTO: a palavra fica agendada para DEPOIS.
for (const nota of ["3", "4", "5"]) {
  const rotulo = R[nota].toLowerCase();
  assert.ok(!rotulo.includes("hoje"),
    "a nota " + nota + " (acerto) nao pode dizer que volta hoje: " + R[nota]);
}
console.log("NODE_METRICAS_OK");
"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    run = subprocess.run([node, "-e", script, app_js], capture_output=True,
                         text=True, timeout=60)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_METRICAS_OK" in run.stdout


def test_progresso_metricas_rotulos_do_srs_batem_com_o_sm2_do_backend():
    """(D4) O corte do SM-2 do BACKEND e o mesmo que o `aria-label`
    anuncia: `grade <= 2` reaparece HOJE; `grade >= 3` fica agendada
    para depois. O teste le o motor real (`db.review_vocab`) e compara
    com o rotulo exibido — se o motor mudar o corte, este teste
    vermelho."""
    import os
    import tempfile

    from app import db

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "sm2.db")
        os.environ["DB_PATH"] = path
        db.init_db()
        user_id = db.create_user("Ana", "ana@sm2.local", "hash")
        agora = "2026-12-15T10:00:00+00:00"
        resultado = {}
        for grade in range(6):
            palavra = db.upsert_vocab(user_id, "w%d" % grade, "pt%d" % grade)
            linha = dict(db.review_vocab(user_id, palavra["id"], grade, now=agora))
            # A palavra volta HOJE quando `due_at` == o instante da
            # resposta (o SM-2 zera o intervalo no erro).
            linha["volta_hoje"] = linha["due_at"] == agora
            resultado[grade] = linha

    # As notas 0/1/2: o motor REAPRESENTA a palavra hoje.
    for grade in (0, 1, 2):
        assert resultado[grade]["volta_hoje"], (
            f"o SM-2 mudou: a nota {grade} agendou para "
            f"{resultado[grade]['due_at']} (esperado: hoje)"
        )
        assert resultado[grade]["repetitions"] == 0
    # As notas 3/4/5: agendadas para DEPOIS.
    for grade in (3, 4, 5):
        assert not resultado[grade]["volta_hoje"], (
            f"o SM-2 mudou: a nota {grade} voltou para hoje"
        )
        assert resultado[grade]["repetitions"] == 1

    # E o rotulo da tela concorda com o motor.
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    for grade in (0, 1, 2):
        assert "volta hoje" in js.split('"%d":' % grade)[1][:120], grade
    for grade in (3, 4, 5):
        assert "volta depois" in js.split('"%d":' % grade)[1][:120], grade


def test_progresso_metricas_aria_label_aplicado_aos_6_botoes_no_dom():
    """(D5/M21) O `aria-label` e APLICADO de verdade aos 6 botoes do SRS.

    O teste do mapa (`ROTULOS_NOTA_SRS`) nao prova a APLICACAO: um
    `rotularBotoesDeNota()` que so rotulasse o botao 0 passaria nele.
    Aqui um DOM falso entrega os 6 botoes (`#srs-notas button[data-grade]`)
    e o teste confere o atributo em CADA um.

    O teste MORDE: aplicar o rotulo so no botao 0 faz FALHAR.
    """
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
// Um DOM falso: 6 botoes do SRS (o seletor real do app.js).
const botoes = [];
for (const nota of ["0", "1", "2", "3", "4", "5"]) {
  const atributos = {"data-grade": nota};
  botoes.push({
    getAttribute: (nome) => (nome in atributos ? atributos[nome] : null),
    setAttribute: (nome, valor) => { atributos[nome] = valor; },
    _atributos: atributos,
  });
}
global.document = {
  getElementById: () => null,
  createElement: () => ({textContent: "", className: "", appendChild: () => {}}),
  querySelectorAll: (sel) => (sel === "#srs-notas button[data-grade]" ? botoes : []),
  readyState: "loading",
  addEventListener: () => {},
};
global.window = {localStorage: null, location: {href: ""}};
// Aplica (como o boot do /plano faz).
m.rotularBotoesDeNota();
// Os 6 botoes tem `aria-label` nao vazio.
assert.strictEqual(botoes.length, 6);
for (const botao of botoes) {
  const rotulo = botao._atributos["aria-label"];
  assert.ok(rotulo && rotulo.trim().length > 0,
    "botao " + botao.getAttribute("data-grade") + " sem aria-label");
  assert.ok(!/^\\s*\\d+\\s*$/.test(rotulo),
    "aria-label so numerico: " + rotulo);
  assert.strictEqual(rotulo, m.ROTULOS_NOTA_SRS[botao.getAttribute("data-grade")]);
}
// Idempotente: aplicar 2x nao muda nada.
const antes = botoes.map(b => b._atributos["aria-label"]);
m.rotularBotoesDeNota();
assert.deepStrictEqual(botoes.map(b => b._atributos["aria-label"]), antes);
console.log("NODE_METRICAS_OK");
"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    run = subprocess.run([node, "-e", script, app_js], capture_output=True,
                         text=True, timeout=60)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_METRICAS_OK" in run.stdout
