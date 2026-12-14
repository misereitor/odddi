"""Testes R6: portugues primeiro por padrao, modos persistidos.

- Backend: captura de prompt via mock LLM (modo aprender default,
  efeito do pt_support, OVERRIDE de pedido em portugues), persistencia
  do modo via chat/onboarding/perfil, 422 em modo invalido, parser
  tolerante e migracao v7->v8 idempotente (default aprender).
- Frontend estatico: strings proibidas ausentes, rotulos/copy dos
  modos, seletores (conversa/onboarding/profil), helper puro
  modeMainText/copyModoConversa via node, STT automatico e TTS
  segmentado por idioma.
"""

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


def _log_text(server):
    if server.log_path and Path(server.log_path).exists():
        return Path(server.log_path).read_text(encoding="utf-8")
    return json.dumps(server.last_request or {})


def _prompt(server):
    data = json.loads(_log_text(server))
    msgs = data.get("messages") or []
    return "\n".join(str(m.get("content", "")) for m in msgs)


# --------------------------------------------------------------- migracao


def test_migration_v7_to_v8_default_aprender_idempotent(tmp_path, monkeypatch):
    path = tmp_path / "v7.db"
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
                onboarding_done INTEGER DEFAULT 0, voice_en TEXT, voice_pt TEXT);
            INSERT INTO users VALUES (1, 'velha@example.com', 'Velha', 'hash',
                '2026-01-01T00:00:00+00:00');
            INSERT INTO user_prefs VALUES (1, 'Velha', 'viagem', 'um_pouco', 1,
                'direta', 1, 'af_bella', 'pf_dora');
            PRAGMA user_version = 7;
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
            "SELECT display_name, voice_en, voice_pt, conversation_mode"
            " FROM user_prefs WHERE user_id = 1"
        ).fetchone()
        assert row["display_name"] == "Velha"
        assert row["voice_en"] == "af_bella" and row["voice_pt"] == "pf_dora"
        assert row["conversation_mode"] == "aprender"
        col = [
            r for r in conn.execute("PRAGMA table_info(user_prefs)")
            if r["name"] == "conversation_mode"
        ][0]
        assert col["type"] == "TEXT" and col["notnull"] == 1
        assert col["dflt_value"] == "'aprender'"
    finally:
        conn.close()
    prefs = db.get_user_prefs(1)
    assert dict(prefs)["conversation_mode"] == "aprender"


# ------------------------------------------------- prefs / perfil / 422


def test_profile_default_aprender_and_onboarding_modes(client):
    _register(client)
    perfil = client.get("/api/learning/profile").json()
    assert perfil["prefs"]["conversation_mode"] == "aprender"
    for modo in ("praticar", "imersao", "aprender"):
        resp = client.post(
            "/api/learning/onboarding", json={"conversation_mode": modo}
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["prefs"]["conversation_mode"] == modo
        assert client.get("/api/learning/profile").json()["prefs"][
            "conversation_mode"
        ] == modo
    # Omitir preserva o salvo (upsert parcial R2/R3).
    resp = client.post("/api/learning/onboarding", json={"goal": "viagem"})
    assert resp.json()["prefs"]["conversation_mode"] == "aprender"
    assert resp.json()["prefs"]["goal"] == "viagem"


def test_invalid_conversation_mode_422_onboarding_and_chat(client):
    _register(client)
    for payload in (
        {"conversation_mode": "xyz"},
        {"conversation_mode": "APRENDER"},
        {"conversation_mode": 42},
    ):
        assert (
            client.post("/api/learning/onboarding", json=payload).status_code == 422
        ), payload
    resp = client.post(
        "/api/chat",
        json={"message_en": "Hello", "conversation_mode": "rapido"},
    )
    assert resp.status_code == 422, resp.text
    assert client.get("/api/sessions").json() == []


# ------------------------------------------------------- prompt por modo


def test_prompt_aprender_default_pt_main_and_pt_support(client, mock_llm):
    _register(client)  # sem onboarding: default aprender + pt_support=1
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    prompt = _prompt(mock_llm)
    assert "CONVERSATION MODE: aprender" in prompt
    assert "MAIN REPLY LANGUAGE: reply_pt" in prompt
    assert "phrase_en" in prompt
    assert "pt_support=1" in prompt
    assert "muito apoio" in prompt
    # Resposta do mock em aprender: reply_pt principal + phrase_en.
    assert body["reply_pt"]
    assert body["main_lang"] == "pt"
    assert body["conversation_mode"] == "aprender"
    assert body["phrase_en"]["en"] and body["phrase_en"]["pt"]


def test_prompt_pt_support_zero_aprender_still_pt_led(client, mock_llm):
    _register(client)
    client.post("/api/learning/onboarding", json={"pt_support": False})
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    prompt = _prompt(mock_llm)
    assert "pt_support=0" in prompt
    assert "CONVERSATION MODE: aprender" in prompt
    assert "ALWAYS led in Portuguese" in prompt


def test_prompt_override_forces_pt_even_in_imersao(client, mock_llm):
    _register(client)
    client.post("/api/learning/onboarding", json={"conversation_mode": "imersao"})
    resp = client.post(
        "/api/chat", json={"message_en": "Não entendi, explique em português"}
    )
    assert resp.status_code == 200, resp.text
    prompt = _prompt(mock_llm)
    assert "CONVERSATION MODE: imersao" in prompt
    assert "OVERRIDE" in prompt
    assert "reply_pt is REQUIRED" in prompt
    body = resp.json()
    assert body["reply_pt"] and body["main_lang"] == "pt"
    # Override NAO muda o modo salvo.
    assert body["conversation_mode"] == "imersao"
    assert client.get("/api/learning/profile").json()["prefs"][
        "conversation_mode"
    ] == "imersao"


def test_pediu_portugues_variants_unit():
    for texto in (
        "Explique em português, por favor",
        "não entendi",
        "Nao entendi nada",
        "me ajuda com isso",
        "em portugues, como se diz?",
        "Como se diz 'obrigado'?",
        "EXPLIQUE EM PORTUGUÊS",
        "traduz isso pra mim",
    ):
        assert tutor.pediu_portugues(texto) is True, texto
    for texto in ("Hello, how are you?", "I go to school", "", "  ", None):
        assert tutor.pediu_portugues(texto) is False, texto


def test_chat_payload_persists_mode_and_next_turn_uses_it(client, mock_llm):
    _register(client)
    r1 = client.post(
        "/api/chat",
        json={"message_en": "Hello there", "conversation_mode": "imersao"},
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["conversation_mode"] == "imersao"
    assert r1.json()["main_lang"] == "en"
    assert client.get("/api/learning/profile").json()["prefs"][
        "conversation_mode"
    ] == "imersao"
    sid = r1.json()["session_id"]
    # Turno seguinte SEM modo no payload: o salvo (imersao) vale.
    r2 = client.post(
        "/api/chat", json={"session_id": sid, "message_en": "Tell me a story"}
    )
    assert r2.status_code == 200, r2.text
    assert "CONVERSATION MODE: imersao" in _prompt(mock_llm)
    assert r2.json()["conversation_mode"] == "imersao"
    # Troca de volta no meio da conversa persiste e vale no mesmo turno.
    r3 = client.post(
        "/api/chat",
        json={
            "session_id": sid,
            "message_en": "Quero aprender a pedir um café",
            "conversation_mode": "aprender",
        },
    )
    assert r3.status_code == 200, r3.text
    assert "CONVERSATION MODE: aprender" in _prompt(mock_llm)
    assert r3.json()["conversation_mode"] == "aprender"
    assert r3.json()["main_lang"] == "pt"
    assert client.get("/api/learning/profile").json()["prefs"][
        "conversation_mode"
    ] == "aprender"


def test_opening_aprender_prompt_pt_greeting(client, mock_llm):
    _register(client)
    resp = client.post(
        "/api/chat", json={"opening": True, "topic": "Dia a dia"}
    )
    assert resp.status_code == 200, resp.text
    prompt = _prompt(mock_llm)
    assert "CONVERSATION MODE: aprender" in prompt
    assert "Do NOT open with an English-only demand" in prompt
    assert "O que você quer aprender ou dizer em inglês?" in prompt
    body = resp.json()
    assert body["reply_pt"] and body["main_lang"] == "pt"
    assert body["user_message_id"] is None


def test_praticar_prompt_en_main_pt_help(client, mock_llm):
    _register(client)
    client.post("/api/learning/onboarding", json={"conversation_mode": "praticar"})
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    prompt = _prompt(mock_llm)
    assert "CONVERSATION MODE: praticar" in prompt
    assert "MAIN REPLY LANGUAGE: reply_en" in prompt
    body = resp.json()
    assert body["reply_en"] and body["main_lang"] == "en"


# ----------------------------------------------------- parser tolerante


def test_parse_tolerante_reply_pt_phrase_en():
    # reply_en null + reply_pt sozinho: valido em aprender.
    p = tutor.parse_tutor_payload(json.dumps({
        "reply_pt": "Olá! Tudo bem?", "reply_en": None, "phrase_en": None,
        "correction": None, "new_vocab": [],
    }))
    assert p["reply_pt"] == "Olá! Tudo bem?"
    assert p["reply_en"] is None and p["phrase_en"] is None
    # Pre-R6 (so reply_en): continua valido, campos novos viram null.
    p2 = tutor.parse_tutor_payload(json.dumps({
        "reply_en": "Hi!", "correction": None, "new_vocab": [],
    }))
    assert p2["reply_en"] == "Hi!" and p2["reply_pt"] is None
    assert p2["phrase_en"] is None
    # phrase_en valida; invalida vira null sem quebrar o resto.
    p3 = tutor.parse_tutor_payload(json.dumps({
        "reply_en": "Hi!", "reply_pt": "Oi!",
        "phrase_en": {"en": "Hello.", "pt": "Olá."},
        "correction": None, "new_vocab": [],
    }))
    assert p3["phrase_en"] == {"en": "Hello.", "pt": "Olá."}
    p4 = tutor.parse_tutor_payload(json.dumps({
        "reply_en": "Hi!", "phrase_en": {"en": "Hello."},
        "correction": None, "new_vocab": [],
    }))
    assert p4["phrase_en"] is None and p4["reply_en"] == "Hi!"
    # Nenhum dos dois replies: invalido (retry/fallback, nunca 500).
    assert tutor.parse_tutor_payload(json.dumps({
        "reply_en": None, "reply_pt": "  ", "correction": None, "new_vocab": [],
    })) is None
    assert tutor.parse_tutor_payload(json.dumps({
        "correction": None, "new_vocab": [],
    })) is None


def test_chat_fallback_tolerant_missing_fields(client, mock_llm):
    _register(client)
    mock_llm.set_mode("invalid_always")
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["reply_pt"] is None
    assert body["phrase_en"] is None
    assert body["correction"] is None
    # Fallback AMIGAVEL (todo 10): texto amigavel, nunca o JSON cru.
    assert body["reply_en"] == tutor.FALLBACK_AMIGAVEL
    assert mock_llm_server.GARBAGE not in body["reply_en"]


def test_correction_in_aprender_keeps_shape_and_pt_main(client):
    _register(client)  # aprender default
    resp = client.post("/api/chat", json={"message_en": "I go yesterday to school"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    corr = body["correction"]
    assert corr is not None
    assert "went" in corr["corrected"]
    assert "passado" in corr["explanation_pt"].lower()
    assert body["reply_pt"] and body["main_lang"] == "pt"
    assert body["phrase_en"]["en"] and body["phrase_en"]["pt"]
    msgs = client.get(f"/api/sessions/{body['session_id']}/messages").json()
    assert msgs[1]["correction_json"] == corr
    assert msgs[1]["text_pt_explicacao"] == corr["explanation_pt"]


# ------------------------------------------------------------------- TTS


def test_tts_lang_routing_voices(client, fake_tts):
    _register(client)
    resp_en = client.post("/api/tts", json={"text": "Hello there", "lang": "en"})
    assert resp_en.status_code == 200, resp_en.text
    assert resp_en.content[:4] == b"RIFF"
    assert resp_en.headers["x-tts-voice"].startswith("af_")
    assert resp_en.headers["x-tts-lang"] == "en"
    resp_pt = client.post(
        "/api/tts", json={"text": "Olá, tudo bem?", "lang": "pt"}
    )
    assert resp_pt.status_code == 200, resp_pt.text
    assert resp_pt.content[:4] == b"RIFF"
    assert resp_pt.headers["x-tts-voice"] == "pf_dora"
    assert resp_pt.headers["x-tts-lang"] == "pt"
    langs = {c["lang"] for c in fake_tts.calls}
    assert langs == {"en", "pt"}


# -------------------------------------------------------------- frontend


def test_r6_forbidden_strings_absent():
    proibidas = (
        "A Mia responde em inglês e explica os erros em português",
        "Sua mensagem em inglês",
        "Escreva em inglês",
        'placeholder="Escreva em inglês…"',
    )
    for path in sorted(STATIC_DIR.rglob("*")):
        if path.is_dir() or path.suffix not in (".html", ".js", ".css"):
            continue
        conteudo = path.read_text(encoding="utf-8")
        for proibida in proibidas:
            assert proibida not in conteudo, f"{proibida!r} em {path.name}"


def test_r6_mode_labels_copies_and_selectors():
    conversa = (STATIC_DIR / "conversa.html").read_text(encoding="utf-8")
    onboarding = (STATIC_DIR / "onboarding.html").read_text(encoding="utf-8")
    progresso = (STATIC_DIR / "progresso.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    for rotulo in (
        "Aprender com ajuda em português",
        "Praticar inglês com ajuda",
        "Imersão em inglês",
    ):
        assert rotulo in conversa and rotulo in onboarding and rotulo in progresso, rotulo
    # Seletor segmentado na conversa: antes e durante (fora do pre-chat).
    assert conversa.index("modo-conversa-btn") < conversa.index('id="pre-chat"')
    assert 'data-conversation-mode="aprender"' in conversa
    assert 'id="conversa-subtitulo"' in conversa
    assert "A Mia conversa em português e ensina as frases em inglês." in conversa
    assert "O que você quer dizer? Fale ou escreva em português ou inglês — sem vergonha." in conversa
    # Onboarding: aprender pre-selecionado.
    assert 'value="aprender" selected' in onboarding
    assert 'id="onboarding-modo-conversa"' in onboarding
    # Perfil: select de modo nas configuracoes.
    assert 'id="config-modo-conversa"' in progresso
    # Copy dinamica + helper + persistencia imediata no JS.
    for marcador in (
        "A Mia conversa mais em inglês, com ajuda em português quando você precisar.",
        "A Mia conversa em inglês.",
        "peça ajuda em português",
        "function modeMainText(payload, mode)",
        "function modeMainLang(payload, mode)",
        '"/api/learning/onboarding", "POST", { conversation_mode: m }',
        "Para dizer em inglês:",
        "Ouvir em inglês",
        "cartaoFrase",
        '"/api/tts"',
    ):
        assert marcador in js, marcador
    # STT automatico por padrao, com seletor visivel.
    assert "Automático (pt/en)" in conversa
    assert 'id="stt-lang-select"' in conversa
    assert '"/api/stt?lang=en"' not in js
    assert '"/api/stt?lang=" + encodeURIComponent(langStt)' in js


def test_r6_node_mode_helpers():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    script = """
const m = require(process.argv[1]);
const assert = require("assert");
assert.deepStrictEqual(m.MODOS_CONVERSA, ["aprender", "praticar", "imersao"]);
assert.strictEqual(m.modoConversaValido("imersao"), "imersao");
assert.strictEqual(m.modoConversaValido("xyz"), "aprender");
assert.strictEqual(m.modoConversaValido(null), "aprender");
const payload = { reply_en: "Tell me more.", reply_pt: "Me conta mais.", phrase_en: null };
assert.strictEqual(m.modeMainText(payload, "aprender"), "Me conta mais.");
assert.strictEqual(m.modeMainText(payload, "praticar"), "Tell me more.");
assert.strictEqual(m.modeMainText(payload, "imersao"), "Tell me more.");
assert.strictEqual(m.modeMainLang(payload, "aprender"), "pt");
assert.strictEqual(m.modeMainLang(payload, "imersao"), "en");
// main_lang do servidor manda (turno de override em imersao fica em PT).
assert.strictEqual(m.modeMainText({...payload, main_lang: "pt"}, "imersao"), "Me conta mais.");
// reply_en null em aprender: cai para o PT (frontend nao depende do EN).
assert.strictEqual(m.modeMainText({reply_en: null, reply_pt: "Só PT."}, "aprender"), "Só PT.");
assert.strictEqual(m.modeMainText(null, "aprender"), "");
const cA = m.copyModoConversa("aprender");
assert.strictEqual(cA.subtitulo, "A Mia conversa em português e ensina as frases em inglês.");
assert.ok(cA.placeholder.includes("português ou inglês"));
const cP = m.copyModoConversa("praticar");
assert.strictEqual(cP.subtitulo, "A Mia conversa mais em inglês, com ajuda em português quando você precisar.");
assert.ok(cP.placeholder.includes("peça ajuda em português"));
const cI = m.copyModoConversa("imersao");
assert.strictEqual(cI.subtitulo, "A Mia conversa em inglês.");
assert.strictEqual(m.ROTULOS_MODO_CONVERSA.aprender, "Aprender com ajuda em português");
console.log("NODE_R6_OK");
"""
    run = subprocess.run(
        [node, "-e", script, app_js], capture_output=True, text=True, timeout=60
    )
    assert run.returncode == 0, run.stderr + run.stdout
    assert "NODE_R6_OK" in run.stdout


def test_r6_css_mode_active_not_color_only():
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert ".modo-conversa-btn[aria-pressed=\"true\"]" in css
    assert "font-weight: 700" in css
    assert ".cartao-frase" in css
