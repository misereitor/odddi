"""Testes R7: conversa por voz continua (VAD no cliente) + dedupe v9.

Backend: mesmo client_turn_id na mesma sessao devolve o desfecho
salvo SEM chamar o LLM de novo (contador do mock), client_turn_id
gravado, >64 = 422, migracao v8->v9 idempotente com indice parcial.
Frontend: helpers puros de VAD (computeRMS/VadEndpointing/
decideEndpoint/config) via node, contratos estaticos da conversa.
"""

import importlib.util
import json
import math
import shutil
import sqlite3
import struct
import subprocess
import sys
import threading
import wave
from concurrent.futures import ThreadPoolExecutor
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
    def synthesize(self, text, lang, voice, out_path):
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


# --------------------------------------------------------------- dedupe


def test_dedupe_same_turn_id_llm_called_once(client, mock_llm):
    _register(client)
    antes = mock_llm.request_count
    r1 = client.post(
        "/api/chat",
        json={"message_en": "Ola, quero aprender", "client_turn_id": "turno-r7-1"},
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert mock_llm.request_count == antes + 1
    assert not b1.get("deduplicated")
    sid = b1["session_id"]

    r2 = client.post(
        "/api/chat",
        json={
            "message_en": "Ola, quero aprender",
            "session_id": sid,
            "client_turn_id": "turno-r7-1",
        },
    )
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert b2.get("deduplicated") is True
    assert mock_llm.request_count == antes + 1, "reenvio nao pode chamar o LLM"
    assert b2["reply_pt"] == b1["reply_pt"]
    assert b2["main_text"] == b1["main_text"]
    assert b2["user_message_id"] == b1["user_message_id"]
    assert b2["assistant_message_id"] == b1["assistant_message_id"]

    msgs = client.get(f"/api/sessions/{sid}/messages").json()
    assert len(msgs) == 2
    assert msgs[0]["client_turn_id"] == "turno-r7-1"
    assert msgs[1]["client_turn_id"] is None


def test_dedupe_different_turn_id_calls_llm_again(client, mock_llm):
    _register(client)
    r1 = client.post(
        "/api/chat",
        json={"message_en": "oi", "client_turn_id": "turno-a"},
    )
    b1 = r1.json()
    sid = b1["session_id"]
    antes = mock_llm.request_count
    r2 = client.post(
        "/api/chat",
        json={"message_en": "oi de novo", "session_id": sid, "client_turn_id": "turno-b"},
    )
    assert r2.status_code == 200, r2.text
    assert not r2.json().get("deduplicated")
    assert mock_llm.request_count == antes + 1
    assert len(client.get(f"/api/sessions/{sid}/messages").json()) == 4


def test_dedupe_scoped_to_session_and_opening_ignored(client, mock_llm):
    _register(client)
    r1 = client.post(
        "/api/chat", json={"message_en": "oi", "client_turn_id": "turno-x"}
    )
    sid1 = r1.json()["session_id"]
    # Mesmo turno em OUTRA sessao: chave e por sessao -> fluxo normal.
    r2 = client.post(
        "/api/chat", json={"message_en": "oi em outra", "client_turn_id": "turno-x"}
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["session_id"] != sid1
    assert not r2.json().get("deduplicated")


def test_client_turn_id_too_long_422_no_llm_call(client, mock_llm):
    _register(client)
    antes = mock_llm.request_count
    resp = client.post(
        "/api/chat",
        json={"message_en": "oi", "client_turn_id": "x" * 65},
    )
    assert resp.status_code == 422, resp.text
    assert mock_llm.request_count == antes
    # Limite exato (64) passa.
    ok = client.post(
        "/api/chat", json={"message_en": "oi", "client_turn_id": "y" * 64}
    )
    assert ok.status_code == 200, ok.text


def test_chat_without_client_turn_id_unchanged(client, mock_llm):
    _register(client)
    resp = client.post("/api/chat", json={"message_en": "hello there"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert not body.get("deduplicated")
    msgs = client.get(f"/api/sessions/{body['session_id']}/messages").json()
    assert msgs[0]["client_turn_id"] is None


def test_concurrent_same_turn_both_200_llm_once(client, mock_llm):
    """R7-fix: 2 POSTs simultaneos (clientes separados, barreira) com o
    mesmo (session_id, client_turn_id) burlando o lock da UI: ambos
    200, exatamente UM deduplicado, LLM chamado 1x no turno, e o banco
    fica com um par so (setup + turno = 4 msgs)."""
    _register(client)
    setup = client.post("/api/chat", json={"message_en": "setup inicial"})
    sid = setup.json()["session_id"]
    antes = mock_llm.request_count
    barreira = threading.Barrier(2)

    def post_turno(c):
        login = c.post(
            "/api/auth/login",
            json={"email": "ana@example.com", "senha": "senha-forte-1"},
        )
        assert login.status_code == 200, login.text
        barreira.wait(timeout=15)
        return c.post(
            "/api/chat",
            json={
                "message_en": "quero correr junto",
                "session_id": sid,
                "client_turn_id": "corrida-1",
            },
        )

    with TestClient(app) as c1, TestClient(app) as c2:
        with ThreadPoolExecutor(max_workers=2) as ex:
            futuros = [ex.submit(post_turno, c) for c in (c1, c2)]
            respostas = [f.result(timeout=90) for f in futuros]
    assert [r.status_code for r in respostas] == [200, 200], [r.text for r in respostas]
    corpos = [r.json() for r in respostas]
    assert len([b for b in corpos if b.get("deduplicated")]) == 1
    assert corpos[0]["user_message_id"] == corpos[1]["user_message_id"]
    assert corpos[0]["assistant_message_id"] == corpos[1]["assistant_message_id"]
    assert corpos[0]["main_text"] == corpos[1]["main_text"]
    assert mock_llm.request_count == antes + 1, "corrida nao pode repetir o LLM"
    msgs = client.get(f"/api/sessions/{sid}/messages").json()
    assert len(msgs) == 4
    do_turno = [m for m in msgs if m.get("client_turn_id") == "corrida-1"]
    assert len(do_turno) == 1 and do_turno[0]["role"] == "user"


def test_fresh_save_race_integrityerror_returns_dedupe(client, mock_llm):
    """R7-fix (rede do catch): chamando _process_chat_fresh direto
    (sem o lock do wrapper), o 2o save estoura o UNIQUE parcial no
    insert atomico do par e devolve o desfecho deduplicado — sem
    IntegrityError, sem linha nova."""
    user = _register(client)
    r1 = client.post(
        "/api/chat",
        json={"message_en": "oi corrida", "client_turn_id": "corrida-direta"},
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    sid = b1["session_id"]
    antes = mock_llm.request_count
    payload = tutor.ChatRequest(
        message_en="oi corrida", session_id=sid,
        client_turn_id="corrida-direta",
    )
    out = tutor._process_chat_fresh(user["id"], payload, sid)
    assert out.get("deduplicated") is True
    assert out["user_message_id"] == b1["user_message_id"]
    assert out["assistant_message_id"] == b1["assistant_message_id"]
    assert mock_llm.request_count == antes + 1  # fresh chamou o LLM antes do save
    msgs = client.get(f"/api/sessions/{sid}/messages").json()
    assert len(msgs) == 2


# -------------------------------------------------------------- migracao


def test_migration_v8_to_v9_idempotent_partial_unique(tmp_path, monkeypatch):
    path = tmp_path / "v8.db"
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL
                UNIQUE COLLATE NOCASE, nome TEXT NOT NULL,
                senha_hash TEXT NOT NULL, criado_em TEXT NOT NULL);
            CREATE TABLE sessions (token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id)
                ON DELETE CASCADE, criado_em TEXT NOT NULL,
                expira_em TEXT NOT NULL);
            CREATE TABLE learning_sessions (id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id)
                ON DELETE CASCADE, titulo TEXT, criado_em TEXT NOT NULL,
                atualizado_em TEXT NOT NULL);
            CREATE TABLE messages (id INTEGER PRIMARY KEY,
                session_id INTEGER NOT NULL REFERENCES learning_sessions(id)
                ON DELETE CASCADE, user_id INTEGER NOT NULL
                REFERENCES users(id) ON DELETE CASCADE, role TEXT NOT NULL
                CHECK (role IN ('user','assistant')), text_en TEXT NOT NULL,
                text_pt_explicacao TEXT, correction_json TEXT,
                criado_em TEXT NOT NULL);
            INSERT INTO users VALUES (1, 'velha@example.com', 'Velha', 'h',
                '2026-01-01T00:00:00+00:00');
            INSERT INTO learning_sessions VALUES (1, 1, 'Antiga',
                '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
            INSERT INTO messages VALUES (1, 1, 1, 'user', 'hello',
                NULL, NULL, '2026-01-01T00:00:00+00:00');
            PRAGMA user_version = 8;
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
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(messages)")}
        assert "client_turn_id" in cols
        assert conn.execute(
            "SELECT text_en, client_turn_id FROM messages WHERE id = 1"
        ).fetchone()["client_turn_id"] is None
        idx = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index'"
            " AND name='idx_messages_client_turn'"
        ).fetchone()
        assert idx is not None and "WHERE" in idx["sql"]
        # Duplicado na mesma sessao: barra. NULL repetido: passa.
        conn.execute(
            "INSERT INTO messages (session_id,user_id,role,text_en,client_turn_id,criado_em)"
            " VALUES (1,1,'user','a','t1','2026-01-01T00:00:00+00:00')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO messages (session_id,user_id,role,text_en,client_turn_id,criado_em)"
                " VALUES (1,1,'user','b','t1','2026-01-01T00:00:00+00:00')"
            )
        conn.execute(
            "INSERT INTO messages (session_id,user_id,role,text_en,client_turn_id,criado_em)"
            " VALUES (1,1,'user','c',NULL,'2026-01-01T00:00:00+00:00')"
        )
        conn.commit()
    finally:
        conn.close()


# --------------------------------------------------------------- node VAD


def _run_node(script):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    run = subprocess.run(
        [node, "-e", script, app_js], capture_output=True, text=True, timeout=60
    )
    assert run.returncode == 0, run.stderr + run.stdout
    return run.stdout


def test_node_vad_helpers():
    out = _run_node(
        """
const m = require(process.argv[1]);
const assert = require("assert");
// computeRMS
assert.strictEqual(m.computeRMS([]), 0);
assert.strictEqual(m.computeRMS([0, 0, 0]), 0);
assert.ok(Math.abs(m.computeRMS([0.5, -0.5]) - 0.5) < 1e-9);
assert.ok(Math.abs(m.computeRMS([1]) - 1) < 1e-9);
// silencio puro: nenhum evento.
let vad = new m.VadEndpointing({silenceMs: 1400, sensitivity: "normal"});
let evs = [];
for (let t = 0; t <= 3000; t += 100) evs.push(...vad.feed(0, t));
assert.deepStrictEqual(evs, []);
// fala (>=400ms) + gap menor que o silencio: sem fim; gap >= silencio: fim.
vad = new m.VadEndpointing({silenceMs: 1400, sensitivity: "normal"});
let inicio = null, fim = null;
for (let t = 0; t <= 500; t += 100) {
  for (const e of vad.feed(0.2, t)) if (e.type === "speech-start") inicio = e;
}
assert.ok(inicio, "speech-start esperado");
for (const e of vad.feed(0, 1000)) assert.notStrictEqual(e.type, "speech-end");
assert.strictEqual(vad.feed(0, 1500).length, 0, "gap 1000ms < 1400 nao encerra");
const ultimos = vad.feed(0, 1900);
assert.strictEqual(ultimos.length, 1);
assert.strictEqual(ultimos[0].type, "speech-end");
assert.ok(ultimos[0].durationMs >= 400);
// blip curto (<400ms) rejeitado -> silence-reject, nunca speech-end.
vad = new m.VadEndpointing({silenceMs: 900, sensitivity: "normal"});
vad.feed(0.3, 0); vad.feed(0.3, 100); vad.feed(0.3, 200);
const rej = vad.feed(0, 1200);
assert.strictEqual(rej.length, 1);
assert.strictEqual(rej[0].type, "silence-reject");
// RMS baixo (acima do inicio, abaixo do pico exigido) rejeitado.
vad = new m.VadEndpointing({silenceMs: 900, sensitivity: "normal"});
let pico = m.limiaresSensibilidade("normal");
for (let t = 0; t <= 600; t += 100) vad.feed((pico.thresholdStart + pico.thresholdHigh) / 2, t);
const rej2 = vad.feed(0, 1600);
assert.strictEqual(rej2[0].type, "silence-reject");
// decideEndpoint avulso espelha a maquina.
let cfg = m.normalizarConfigVoz({silenceMs: 1400, sensitivity: "normal"});
let d1 = m.decideEndpoint({rms: 0.2, speechActive: false, lastSpeechAt: null,
  speechStartedAt: null, peakRms: 0, now: 100, config: cfg});
assert.strictEqual(d1.event || d1.type, "speech-start");
let d2 = m.decideEndpoint({rms: 0, speechActive: true, lastSpeechAt: 600,
  speechStartedAt: 0, peakRms: 0.2, now: 2500, config: cfg});
assert.strictEqual(d2.event || d2.type, "speech-end");
console.log("NODE_VAD_OK");
"""
    )
    assert "NODE_VAD_OK" in out


def test_node_voice_config_persistence_and_states():
    out = _run_node(
        """
const m = require(process.argv[1]);
const assert = require("assert");
assert.strictEqual(m.VOZ_CONFIG_CHAVE, "inglesia.voiceConfig.v1");
function fakeStorage() {
  const d = {};
  return { getItem: (k) => (k in d ? d[k] : null),
    setItem: (k, v) => { d[k] = String(v); },
    removeItem: (k) => { delete d[k]; } };
}
const s = fakeStorage();
assert.deepStrictEqual(m.lerConfigVozEm(s),
  {silenceMs: 1400, sensitivity: "normal", thresholdStart: 0.02, thresholdHigh: 0.035});
m.salvarConfigVozEm(s, {silenceMs: 900, sensitivity: "alta"});
assert.strictEqual(m.lerConfigVozEm(s).silenceMs, 900);
assert.strictEqual(m.lerConfigVozEm(s).sensitivity, "alta");
assert.ok(m.limiaresSensibilidade("alta").thresholdStart
  < m.limiaresSensibilidade("normal").thresholdStart);
assert.ok(m.limiaresSensibilidade("baixa").thresholdStart
  > m.limiaresSensibilidade("normal").thresholdStart);
// valores invalidos voltam ao padrao documentado.
assert.strictEqual(m.normalizarConfigVoz({silenceMs: 123, sensitivity: "x"}).silenceMs, 1400);
assert.strictEqual(m.normalizarConfigVoz({silenceMs: 2000, sensitivity: "baixa"}).silenceMs, 2000);
// textos EXATOS do pill continuo.
assert.strictEqual(m.textoEstadoPill("vozPodeFalar"), "Pode falar");
assert.strictEqual(m.textoEstadoPill("vozOuvindo"), "Ouvindo você");
assert.strictEqual(m.textoEstadoPill("vozEntendendo"), "Entendendo sua fala");
assert.strictEqual(m.textoEstadoPill("vozPensando"), "Mia está pensando");
assert.strictEqual(m.textoEstadoPill("vozFalando"), "Mia está falando");
assert.strictEqual(m.textoEstadoPill("vozPausado"), "Pausado");
assert.strictEqual(m.textoEstadoPill("vozNaoOuvi"), "Não consegui ouvir");
// gate manual intacto (R7 nao afrouxa a confirmacao do manual).
assert.strictEqual(m.canSendTranscript({transcript: "oi", confidence: 0.5,
  needs_confirmation: true, confirmed: false}), false);
console.log("NODE_VOICE_CFG_OK");
"""
    )
    assert "NODE_VOICE_CFG_OK" in out


# -------------------------------------------------------- contratos static


def test_r7_conversa_static_contracts():
    html = (STATIC_DIR / "conversa.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    for marcador in (
        "Iniciar conversa por voz",
        "A Mia vai ouvir você",
        'aria-label="Mia, sua tutora"',
        'id="voz-estado"',
        'aria-live="polite"',
        "<details",
        'id="voz-silencio-select"',
        'value="900"', 'value="1400"', 'value="2000"',
        'id="voz-sensibilidade-select"',
        ">Baixa<", ">Normal<", ">Alta<",
        "ou digite",
        "ver conversa completa",
        'id="btn-voz-pausar"', 'id="btn-voz-retomar"', 'id="btn-voz-encerrar"',
        'id="btn-voz-retry"', "Tentar novamente", "Falar de novo",
        "Microfone desligado",
    ):
        assert marcador in html, marcador
    for marcador in (
        "echoCancellation: true",
        "visibilitychange",
        "client_turn_id",
        "Novo turno da conversa continua envia SEM a confirmacao manual",
        "Continuando nossa conversa. Pode falar.",
        "Não consegui ouvir",
        "VadEndpointing",
        "computeRMS",
        "decideEndpoint",
        "inglesia.voiceConfig.v1",
        "getTracks().forEach",
        "Pausar",
        "Retomar",
        "Encerrar",
        "Interromper",
        "Mia está pensando",
        "Mia está falando",
        "Ouvindo você",
        "Entendendo sua fala",
        "Pode falar",
        "Escuta pausada — toque em Retomar",
    ):
        assert marcador in js, marcador
    # animacao atrelada ao estado real (nao so cor): classes CSS por estado.
    for marcador in (".voz-avatar", "estado-falando", "estado-ouvindo",
                     "estado-pensando", "pulso-voz", "giro-voz"):
        assert marcador in css, marcador


def test_r7_privacy_note_continuous_mic():
    html = (STATIC_DIR / "privacidade.html").read_text(encoding="utf-8")
    assert "conversa por voz contínua" in html
    assert "só fica ligado enquanto" in html
    assert "Pausar" in html and "encerrar" in html
