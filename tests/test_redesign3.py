"""Testes R3: conversa guiada, vozes, attempts, frases, resumo, prefs v7."""

import importlib.util
import json
import math
import shutil
import sqlite3
import struct
import subprocess
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db, tutor, tts
from app.main import app

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "app" / "static"

_mock_path = Path(__file__).resolve().parent / "mock_llm_server.py"
_spec = importlib.util.spec_from_file_location("mock_llm_server", _mock_path)
mock_llm_server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_llm_server)


class FakeKokoroEngine:
    def __init__(self):
        self.calls = []

    def synthesize(self, text, lang, voice, out_path):
        self.calls.append({"text": text, "lang": lang, "voice": voice})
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


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    monkeypatch.setenv("LLM_WARMUP", "0")
    monkeypatch.setenv("TTS_CACHE_DIR", str(tmp_path / "tts-cache"))
    monkeypatch.delenv("TTS_ENABLED", raising=False)
    monkeypatch.delenv("TTS_VOICE_EN", raising=False)
    monkeypatch.delenv("TTS_VOICE_PT", raising=False)
    db.init_db()
    auth.reset_rate_limits()
    yield path
    auth.reset_rate_limits()


@pytest.fixture()
def mock_llm(tmp_path, monkeypatch):
    log_path = tmp_path / "mock_llm_last_request.json"
    server, base_url = mock_llm_server.start_mock_llm(mode="valid", log_path=str(log_path))
    monkeypatch.setenv("LLM_BASE_URL", base_url)
    monkeypatch.setenv("TUTOR_MODEL", "mock-model")
    monkeypatch.setenv("MOCK_LLM_LOG", str(log_path))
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
    resp = client.post("/api/auth/register", json={"nome": nome, "email": email, "senha": senha})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _log_text(server):
    if server.log_path and Path(server.log_path).exists():
        return Path(server.log_path).read_text(encoding="utf-8")
    return json.dumps(server.last_request or {})


# ------------------------------------------------------------------ abertura


def test_opening_guided_restaurante(client, mock_llm):
    _register(client)
    resp = client.post(
        "/api/chat",
        json={"message_en": "", "opening": True, "mode": "guided", "scenario": "restaurante"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["reply_en"]
    assert body["user_message_id"] is None
    msgs = client.get(f"/api/sessions/{body['session_id']}/messages").json()
    assert [m["role"] for m in msgs] == ["assistant"]
    assert msgs[0]["text_en"] == body["reply_en"]
    sessoes = client.get("/api/sessions").json()
    assert sessoes[0]["titulo"] == "restaurante"
    prompt = _log_text(mock_llm)
    assert "restaurante" in prompt
    assert "being at a restaurant" in prompt  # goal_en do cenario no prompt


def test_opening_topic_free(client, mock_llm):
    _register(client)
    resp = client.post(
        "/api/chat",
        json={"opening": True, "mode": "free", "topic": "Viagem"},
    )
    assert resp.status_code == 200, resp.text
    msgs = client.get(f"/api/sessions/{resp.json()['session_id']}/messages").json()
    assert len(msgs) == 1 and msgs[0]["role"] == "assistant"
    assert "Viagem" in _log_text(mock_llm)


@pytest.mark.parametrize(
    "payload",
    [
        {"opening": True},  # sem contexto
        {"opening": True, "message_en": "Hello", "topic": "Viagem"},  # com texto
        {"opening": True, "scenario": "espaco"},  # cenario fora do catalogo
        {"opening": True, "topic": "x" * 121},  # topic > 120
        {"message_en": "   "},  # turno normal vazio
        {"message_en": "Hi", "mode": "maluco"},  # mode invalido
    ],
)
def test_opening_validation_422_no_session(client, payload):
    _register(client)
    resp = client.post("/api/chat", json=payload)
    assert resp.status_code == 422, (payload, resp.text)
    assert client.get("/api/sessions").json() == []


def test_prompt_style_direta_and_pt_support(client, mock_llm):
    _register(client)
    resp = client.post(
        "/api/learning/onboarding",
        json={"tutor_style": "direta", "pt_support": False},
    )
    assert resp.status_code == 200, resp.text
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    prompt = _log_text(mock_llm).lower()
    assert "direta" in prompt
    assert "never aggressive" in prompt
    assert "pt_support=0" in prompt
    assert "1-3 sentences" in prompt


def test_repeat_en_tolerant_parse():
    bruto = json.dumps({
        "reply_en": "Good try!",
        "correction": {"original": "I go yesterday", "corrected": "I went yesterday",
                       "explanation_pt": "Passado de go e went."},
        "repeat_en": "I went yesterday.",
        "new_vocab": [],
        "level_suggestion": "A1",
    })
    parsed = tutor.parse_tutor_payload(bruto)
    assert parsed["repeat_en"] == "I went yesterday."
    # Ausente = None tolerante; sem correcao = None mesmo se vier string.
    sem = tutor.parse_tutor_payload(json.dumps(
        {"reply_en": "Hi!", "correction": None, "new_vocab": []}))
    assert sem["repeat_en"] is None
    com_rep_sem_corr = tutor.parse_tutor_payload(json.dumps(
        {"reply_en": "Hi!", "correction": None, "repeat_en": "Repeat me",
         "new_vocab": []}))
    assert com_rep_sem_corr["repeat_en"] is None


def test_chat_repeat_en_in_body_and_saved_correction(client):
    _register(client)
    resp = client.post("/api/chat", json={"message_en": "I go yesterday to school"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["repeat_en"] == "I went yesterday to school."
    msgs = client.get(f"/api/sessions/{body['session_id']}/messages").json()
    assert msgs[1]["correction_json"]["repeat_en"] == "I went yesterday to school."


# --------------------------------------------------------------------- vozes


def test_voices_list_only_deliverable(client):
    _register(client)
    resp = client.get("/api/tts/voices")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert {v["id"] for v in body["en"]} == tts.VOICE_IDS_EN
    assert [v["id"] for v in body["pt"]] == ["pf_dora"]
    for v in body["en"] + body["pt"]:
        assert v["label"] and v["id"] in v["label"]
    assert tts.DEFAULT_VOICE_EN in tts.VOICE_IDS_EN


def test_tts_voice_invalid_400_and_valid_override(client, fake_tts):
    _register(client)
    bad = client.post("/api/tts", json={"text": "Hello", "lang": "en", "voice_en": "am_inexistente"})
    assert bad.status_code == 400, bad.text
    assert "não está disponível" in bad.json()["detail"]
    assert fake_tts.calls == []

    ok = client.post("/api/tts", json={"text": "Hello", "lang": "en", "voice_en": "af_bella"})
    assert ok.status_code == 200, ok.text
    assert ok.headers["x-tts-voice"] == "af_bella"
    assert fake_tts.calls[-1]["voice"] == "af_bella"

    bad_reply = client.post(
        "/api/tts/reply", json={"reply_en": "Hi", "voice_pt": "pf_xyz"})
    assert bad_reply.status_code == 400, bad_reply.text

    ok_reply = client.post(
        "/api/tts/reply",
        json={"reply_en": "Hi", "voice_en": "af_nova", "voice_pt": "pf_dora"},
    )
    assert ok_reply.status_code == 200, ok_reply.text
    assert ok_reply.json()["en_voice"] == "af_nova"
    assert ok_reply.json()["pt_voice"] == "pf_dora"


def test_tts_prefs_voice_is_default(client, fake_tts):
    _register(client)
    resp = client.post("/api/learning/onboarding", json={"voice_en": "af_sky"})
    assert resp.status_code == 200, resp.text
    resp = client.post("/api/tts", json={"text": "Good morning", "lang": "en"})
    assert resp.status_code == 200, resp.text
    assert resp.headers["x-tts-voice"] == "af_sky"


def test_voices_anonymous_401(client):
    assert client.get("/api/tts/voices").status_code == 401


# ------------------------------------------------------- attempts / path


def test_attempts_completed_unlocks_next_and_started_no_downgrade(client):
    _register(client)
    r = client.post("/api/learning/attempts", json={"unit_id": "A1-U1", "status": "started"})
    assert r.status_code == 200, r.text
    st = {u["id"]: u["status"] for u in client.get("/api/learning/path").json()["units"]}
    assert st["A1-U1"] == "em_andamento" and st["A1-U2"] == "bloqueada"

    r = client.post("/api/learning/attempts", json={"unit_id": "A1-U1", "status": "completed"})
    assert r.status_code == 200, r.text
    st = {u["id"]: u["status"] for u in client.get("/api/learning/path").json()["units"]}
    assert st["A1-U1"] == "concluida" and st["A1-U2"] == "em_andamento"

    # started depois de concluida NAO rebaixa a unidade.
    client.post("/api/learning/attempts", json={"unit_id": "A1-U1", "status": "started"})
    st = {u["id"]: u["status"] for u in client.get("/api/learning/path").json()["units"]}
    assert st["A1-U1"] == "concluida"


def test_attempts_invalid_422(client):
    _register(client)
    assert client.post(
        "/api/learning/attempts", json={"unit_id": "XX-U99", "status": "completed"}
    ).status_code == 422
    assert client.post(
        "/api/learning/attempts", json={"unit_id": "A1-U1", "status": "done"}
    ).status_code == 422
    assert client.post("/api/learning/attempts", json={"unit_id": "A1-U1"}).status_code == 422


# --------------------------------------------------------------------- frases


def test_phrases_shape_level_filter_and_determinism(client):
    _register(client)  # A1 default do tutor/path
    itens = client.get("/api/learning/phrases").json()
    assert 8 <= len(itens) <= 20
    for it in itens:
        assert it["expected_en"] and "expected_pt" in it
        assert it["source"] in ("correcao", "banco")
        if it["source"] == "banco":
            assert it["level_tag"] in ("A1", "A2")  # A1 + 1 banda
    assert client.get("/api/learning/phrases").json() == itens  # deterministico


def test_phrases_correction_first_and_c1_sees_b2(client):
    _register(client)
    client.post("/api/chat", json={"message_en": "I go yesterday to school"})
    itens = client.get("/api/learning/phrases").json()
    assert itens[0]["source"] == "correcao"
    assert "went" in itens[0]["expected_en"]
    client.patch("/api/learning/level", json={"nivel": "C1"})
    tags = {it.get("level_tag") for it in client.get("/api/learning/phrases").json()}
    assert "B2" in tags


# --------------------------------------------------------------------- resumo


def test_summary_content_and_cross_user_404(client):
    _register(client)
    client.patch("/api/learning/level", json={"nivel": "A2"})
    r = client.post("/api/chat", json={"message_en": "I go yesterday to school"})
    sid = r.json()["session_id"]
    s = client.get(f"/api/sessions/{sid}/summary")
    assert s.status_code == 200, s.text
    body = s.json()
    assert body["turnos"] == 1
    assert len(body["correcoes"]) == 1
    assert "went" in body["correcoes"][0]["corrected"]
    assert body["correcoes"][0]["explanation_pt"]
    assert "went" in body["vocab"]
    assert body["nivel"] == "A2"
    assert body["unit_id"] is None

    client.post("/api/auth/logout")
    _register(client, email="bia@example.com", nome="Bia")
    assert client.get(f"/api/sessions/{sid}/summary").status_code == 404


def test_summary_opening_turnos_1(client):
    _register(client)
    r = client.post(
        "/api/chat",
        json={"opening": True, "mode": "guided", "scenario": "hotel"},
    )
    assert r.status_code == 200, r.text
    body = client.get(f"/api/sessions/{r.json()['session_id']}/summary").json()
    assert body["turnos"] == 1
    assert body["correcoes"] == []


# ------------------------------------------------------------ progresso/prefs


def test_progress_new_real_fields(client):
    _register(client)
    p = client.get("/api/progress").json()
    assert p["sessoes_total"] == 0
    # Todo 17: `frases_revisadas` = ITENS VERIFICADOS (nao mais
    # `COUNT(attempts)`) — o autodeclarado (`desconhecida`) nao conta.
    assert p["frases_revisadas"] == 0
    assert p["ultima_atividade"] is None
    client.post("/api/chat", json={"message_en": "I go yesterday to school"})
    client.post("/api/learning/attempts", json={"unit_id": "A1-U1", "status": "completed"})
    p = client.get("/api/progress").json()
    assert p["sessoes_total"] == 1
    # A rota LEGADA grava `evidence_state='desconhecida'` (todo 8): nao
    # e um item verificado, logo NAO conta como "item verificado".
    assert p["frases_revisadas"] == 0
    assert p["ultima_atividade"]  # ISO derivada das tabelas


def test_prefs_style_and_voices_validation_and_clear(client):
    _register(client)
    r = client.post(
        "/api/learning/onboarding",
        json={"tutor_style": "direta", "voice_en": "af_bella", "voice_pt": "pf_dora"},
    )
    assert r.status_code == 200, r.text
    prefs = r.json()["prefs"]
    assert prefs["tutor_style"] == "direta"
    assert prefs["voice_en"] == "af_bella" and prefs["voice_pt"] == "pf_dora"
    assert client.get("/api/learning/profile").json()["prefs"]["voice_en"] == "af_bella"
    for payload in (
        {"tutor_style": "agressiva"},
        {"tutor_style": "rude"},
        {"voice_en": "am_adam"},
        {"voice_en": "voz-inventada"},
        {"voice_pt": "pf_xyz"},
    ):
        assert client.post("/api/learning/onboarding", json=payload).status_code == 422, payload
    # null EXPLICITO limpa (settings "Padrao da Mia"); omitir preservaria.
    r = client.post("/api/learning/onboarding", json={"voice_en": None})
    assert r.json()["prefs"]["voice_en"] is None
    assert r.json()["prefs"]["voice_pt"] == "pf_dora"


def test_migration_v6_to_v7_voices_idempotent(tmp_path, monkeypatch):
    path = tmp_path / "v6.db"
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE
                COLLATE NOCASE, nome TEXT NOT NULL, senha_hash TEXT NOT NULL,
                criado_em TEXT NOT NULL);
            CREATE TABLE sessions (token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                criado_em TEXT NOT NULL, expira_em TEXT NOT NULL);
            CREATE TABLE user_prefs (user_id INTEGER PRIMARY KEY
                REFERENCES users(id) ON DELETE CASCADE, display_name TEXT,
                goal TEXT, familiarity TEXT, pt_support INTEGER DEFAULT 1,
                tutor_style TEXT DEFAULT 'acolhedora',
                onboarding_done INTEGER DEFAULT 0);
            INSERT INTO users VALUES (1, 'velha@example.com', 'Velha', 'hash',
                '2026-01-01T00:00:00+00:00');
            INSERT INTO user_prefs VALUES (1, 'Velha', 'viagem', 'um_pouco', 1, 'direta', 1);
            PRAGMA user_version = 6;
            """
        )
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setenv("DB_PATH", str(path))
    db.init_db()
    db.init_db()  # idempotente
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_USER_VERSION
        row = conn.execute(
            "SELECT display_name, goal, tutor_style, voice_en, voice_pt FROM user_prefs WHERE user_id = 1"
        ).fetchone()
        assert (row["display_name"], row["goal"], row["tutor_style"]) == ("Velha", "viagem", "direta")
        assert row["voice_en"] is None and row["voice_pt"] is None
    finally:
        conn.close()


# ------------------------------------------------------------------ frontend


def test_r3_conversa_static_contracts():
    html = (STATIC_DIR / "conversa.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    for marcador in (
        'id="pre-chat"', "Livre", "Guiada", 'data-topic="Viagem"', 'data-topic="Trabalho"',
        'data-topic="Dia a dia"', 'data-topic="Comida"', 'data-topic="Hobbies"',
        "topico-personalizado", "Começar a conversar",
        'id="estado-pill"', "Pronta para ouvir", "Interromper",
        "Encerrar conversa", 'id="resumo-sessao"', "Revisar frases corrigidas",
        # (todo 15 (c)) O botao autodeclarado ("Marcar unidade como
        # concluida") SAIU: a conclusao e derivada (o `plan/finish`) e o
        # rotulo novo e "Encerrar sessao".
        "Encerrar sessão",
    ):
        assert marcador in html, marcador
    # (todo 15 (c)/(5)) O rotulo antigo NAO existe mais na pagina.
    assert "Marcar unidade como concluída" not in html
    for valor in ('value="entrevista"', 'value="restaurante"', 'value="viagem"',
                  'value="apresentacao"', 'value="compras"', 'value="hotel"'):
        assert valor in html, valor
    for marcador in (
        "Gravando ·", "Aguardando permissão…", "Processando…", "Mia falando",
        "Gravação parada — envie ou apague", "Ouvir e repetir",
        "/api/tts/voices", "/api/learning/phrases", "/api/learning/attempts",
        "/summary", "opening: true", "URLSearchParams",
    ):
        assert marcador in js, marcador


def test_r3_plano_progresso_home_static_contracts():
    plano = (STATIC_DIR / "plano.html").read_text(encoding="utf-8")
    progresso = (STATIC_DIR / "progresso.html").read_text(encoding="utf-8")
    home = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert 'id="pratica"' in plano and 'id="revisao"' in plano
    assert "Comparação da transcrição de voz — não é uma nota de pronúncia." in plano
    assert "Comparação da transcrição de voz — não é uma nota de pronúncia." in js
    for marcador in ("pratica-ouvir", "pratica-gravar", "pratica-diff",
                     "pratica-repetir", "pratica-concluir", "Gravar resposta"):
        assert marcador in plano or marcador in js, marcador
    for marcador in ('data-campo="sessoes_total"', 'data-campo="itens_verificados"',
                     'data-campo="ultima_atividade"', "Como calculamos",
                     'id="config-nome"', 'id="config-objetivo"', 'id="config-apoio-pt"',
                     'id="config-estilo"', 'id="config-voz-en"', 'id="config-voz-pt"',
                     "acolhedora", "direta", "Sem opção agressiva", "Salvar",
                     "Configurações salvas"):
        assert marcador in progresso or marcador in js, marcador
    for marcador in ("Conversa livre", "Conversa guiada", "Prática de frases",
                     "Revisão", "scenario=restaurante", "scenario=viagem",
                     "scenario=entrevista", "scenario=hotel", "/plano#pratica",
                     "/plano#revisao"):
        assert marcador in home, marcador


def test_r3_node_pure_helpers():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
assert.strictEqual(m.formatarDuracaoPill(12), "0:12");
assert.strictEqual(m.formatarDuracaoPill(65), "1:05");
assert.strictEqual(m.textoEstadoPill("gravando", 12), "Gravando · 0:12 · toque para parar");
assert.strictEqual(m.textoEstadoPill("processando", 4), "Processando… 4s");
assert.strictEqual(m.textoEstadoPill("pronta"), "Pronta para ouvir");
assert.strictEqual(m.textoEstadoPill("aguardando"), "Aguardando permissão…");
assert.strictEqual(m.textoEstadoPill("falando"), "Mia falando");
assert.strictEqual(m.textoEstadoPill("pausada"), "Pausada");
assert.strictEqual(m.textoEstadoPill("gravacaoParada"), "Gravação parada — envie ou apague");
// diff simples: palavra faltante marcada, nada de nota de pronuncia.
const comp = m.compararFrase("I went to school yesterday.", "I went school yesterday");
assert.deepStrictEqual(comp.esperado.map(w => w.ok), [true, true, false, true, true]);
assert.deepStrictEqual(comp.transcrito.map(w => w.texto), ["i", "went", "school", "yesterday"]);
assert.deepStrictEqual(m.normalizarPalavras("Hello, WORLD!"), ["hello", "world"]);
// pickProgress R3: campos novos reais, ultima null preservada.
// Todo 17: o `pickProgress` aceita os DOIS nomes (`itens_verificados` e
// `frases_revisadas`) e devolve os DOIS com o MESMO numero.
const p = m.pickProgress({sessoes_total: 3, itens_verificados: 5, ultima_atividade: null});
assert.strictEqual(p.sessoes_total, 3);
assert.strictEqual(p.itens_verificados, 5);
assert.strictEqual(p.frases_revisadas, 5);
assert.strictEqual(p.ultima_atividade, null);
// O nome legado (o `/plano` ainda usa `data-campo="frases_revisadas"`)
// continua lido e devolvido com o mesmo numero.
const pLegado = m.pickProgress({frases_revisadas: 7});
assert.strictEqual(pLegado.itens_verificados, 7);
assert.strictEqual(pLegado.frases_revisadas, 7);
console.log("NODE_R3_OK");
"""
    run = subprocess.run([node, "-e", script, app_js], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_R3_OK" in run.stdout
