"""Testes do Todo 7 (plano l.159-167): adapter STT via API desligado.

Mock HTTP LOCAL de verdade (http.server em 127.0.0.1, porta efemera)
fingindo POST /audio/transcriptions, com contador de requests. Nenhuma
chamada externa, nenhuma chave real: a "chave" e um segredo falso de
teste so p/ provar que o valor nunca vaza nas respostas.

Cobre: (a) flags completas -> roteia p/ mock, mesmo formato do local,
api_usage gravado; (b) sem chave -> 503 e mock com ZERO requests;
(c) /api/stt/config anonimo 401, logado reflete flags sem vazar chave;
(d) mock 500 -> fallback local exatamente 1x + logado, nunca 500.
"""

import io
import json
import math
import sqlite3
import sys
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db, stt
from app.main import app

FAKE_KEY = "sk-test-secret-not-a-real-key-12345"


# ---------------------------------------------------------------------------
# Mock do provider API (OpenAI-compativel) com contador
# ---------------------------------------------------------------------------


class _MockState:
    def __init__(self):
        self.mode = "ok"  # "ok" | "500"
        self.requests = 0
        self.last_path = None
        self.last_auth = None
        self.lock = threading.Lock()

    def reset(self):
        with self.lock:
            self.mode = "ok"
            self.requests = 0
            self.last_path = None
            self.last_auth = None

    def snapshot_requests(self):
        with self.lock:
            return self.requests


MOCK = _MockState()


class _MockHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        with MOCK.lock:
            MOCK.requests += 1
            MOCK.last_path = self.path
            MOCK.last_auth = self.headers.get("Authorization")
            mode = MOCK.mode
        if self.path != "/audio/transcriptions":
            body = json.dumps({"error": "not found"}).encode()
            self.send_response(404)
        elif mode == "500":
            body = json.dumps({"error": "mock boom"}).encode()
            self.send_response(500)
        else:
            body = json.dumps(
                {
                    "text": "Hello from the API mock.",
                    "language": "en",
                    "segments": [
                        {
                            "start": 0.0,
                            "end": 1.0,
                            "avg_logprob": math.log(0.9),
                            "text": "Hello from the API mock.",
                        }
                    ],
                }
            ).encode()
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # silencio nos testes
        pass


@pytest.fixture(scope="module")
def mock_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture()
def mock_url(mock_server):
    MOCK.reset()
    host, port = mock_server.server_address[:2]
    return f"http://127.0.0.1:{port}"


# ---------------------------------------------------------------------------
# Engine local fake (mesma superficie do Todo 6, sem modelo/GPU)
# ---------------------------------------------------------------------------


class FakeSegment:
    def __init__(self, text, avg_logprob=0.0, start=0.0, end=1.0):
        self.text = text
        self.avg_logprob = avg_logprob
        self.start = start
        self.end = end


class FakeInfo:
    def __init__(self, language="en"):
        self.language = language


class _FakeModel:
    def __init__(self, segments, language="en"):
        self._segments = segments
        self._language = language

    def transcribe(self, wav_path, language=None, beam_size=5):
        return iter(list(self._segments)), FakeInfo(self._language)


class FakeEngine:
    def __init__(self, transcript="Hello, how are you today?"):
        self.transcript = transcript
        self.calls = []
        self.model = _FakeModel(
            [FakeSegment(transcript, math.log(0.9))], "en"
        )

    def transcribe(self, wav_path, language=None):
        self.calls.append({"path": wav_path, "language": language})
        return stt.LocalWhisperEngine._transcribe_once(
            self, self.model, wav_path, language
        )


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    # Estado base LIMPO de API (nenhum teste herda flag do ambiente).
    for var in (
        "STT_PROVIDER", "STT_API_ENABLED", "STT_API_KEY", "STT_API_BASE_URL",
        "STT_API_MODEL", "STT_API_MONTHLY_BUDGET_BRL",
    ):
        monkeypatch.delenv(var, raising=False)
    db.init_db()
    auth.reset_rate_limits()
    yield path


@pytest.fixture()
def fake_engine(monkeypatch):
    fake = FakeEngine()
    monkeypatch.setattr(stt, "_engine", fake)
    return fake


@pytest.fixture()
def client(db_file):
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


def _enable_api(monkeypatch, mock_url):
    """TODAS as flags (plano l.160) apontando p/ o mock local."""
    monkeypatch.setenv("STT_PROVIDER", "api")
    monkeypatch.setenv("STT_API_ENABLED", "1")
    monkeypatch.setenv("STT_API_KEY", FAKE_KEY)
    monkeypatch.setenv("STT_API_BASE_URL", mock_url)
    monkeypatch.setenv("STT_API_MONTHLY_BUDGET_BRL", "25")


def _wav_bytes(seconds=1.0, rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * int(seconds * rate))
    return buf.getvalue()


def _post_stt(client, params=None):
    return client.post(
        "/api/stt", params=params or {},
        files={"file": ("clip.webm", _wav_bytes(), "audio/webm")},
    )


def _api_usage_rows(db_path):
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT date, duration_sec, provider, outcome, status"
            " FROM api_usage ORDER BY id"
        ).fetchall()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# (a) Flags completas: roteia p/ mock, mesmo formato, api_usage gravado
# ---------------------------------------------------------------------------


def test_full_flags_routes_to_mock_and_logs(logged_client, fake_engine, mock_url, monkeypatch, db_file):
    _enable_api(monkeypatch, mock_url)
    resp = _post_stt(logged_client, params={"lang": "en", "provider": "api"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Mesmo formato de resposta do provider local (Todo 6) + campo aditivo
    # `device` do Todo 10 (contrato antigo intacto, chave nova permitida).
    # O todo 8 (g3) adiciona `stt_proof_id`/`text_hash` — as chaves sao
    # OMITIDAS (nunca `None`) quando NAO ha comprovante emitido (sem
    # `session_id`), entao o shape legado continua byte-a-byte igual.
    assert set(body) - {"stt_proof_id", "text_hash"} == {
        "transcript", "lang_detected", "confidence", "needs_confirmation", "device",
    }
    assert "stt_proof_id" not in body
    assert "text_hash" not in body
    assert body["device"] == "api"
    assert body["transcript"] == "Hello from the API mock."
    assert body["lang_detected"] == "en"
    assert body["confidence"] == pytest.approx(0.9, abs=1e-6)
    assert body["needs_confirmation"] is False
    # Foi p/ o mock (path+auth certos), local NAO foi chamado.
    assert MOCK.snapshot_requests() == 1
    assert MOCK.last_path == "/audio/transcriptions"
    assert MOCK.last_auth == f"Bearer {FAKE_KEY}"
    assert fake_engine.calls == []
    # api_usage: 1 linha ok/200, sem conteudo.
    rows = _api_usage_rows(db_file)
    assert len(rows) == 1
    assert rows[0]["provider"] == "api"
    assert rows[0]["outcome"] == "ok"
    assert rows[0]["status"] == 200
    assert rows[0]["duration_sec"] == pytest.approx(1.0, abs=0.1)
    assert rows[0]["date"]


def test_env_provider_api_without_query_routes_to_mock(logged_client, fake_engine, mock_url, monkeypatch):
    _enable_api(monkeypatch, mock_url)  # STT_PROVIDER=api, sem ?provider=
    resp = _post_stt(logged_client, params={"lang": "en"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["transcript"] == "Hello from the API mock."
    assert MOCK.snapshot_requests() == 1
    assert fake_engine.calls == []


# ---------------------------------------------------------------------------
# (b) Sem chave (ou qualquer flag): 503, ZERO rede, zero engine
# ---------------------------------------------------------------------------


def test_missing_key_503_and_zero_network(logged_client, fake_engine, mock_url, monkeypatch, db_file):
    _enable_api(monkeypatch, mock_url)
    monkeypatch.delenv("STT_API_KEY")  # <-- a flag que falta
    resp = _post_stt(logged_client, params={"lang": "en", "provider": "api"})
    assert resp.status_code == 503, resp.text
    assert "STT_API_KEY" in resp.text  # explicativo: nomeia a env faltante
    assert MOCK.snapshot_requests() == 0
    assert fake_engine.calls == []
    assert _api_usage_rows(db_file) == []  # nenhuma chamada API aconteceu


@pytest.mark.parametrize(
    "missing_var",
    ["STT_API_ENABLED", "STT_API_BASE_URL", "STT_API_MONTHLY_BUDGET_BRL"],
)
def test_missing_any_flag_503_zero_network(logged_client, fake_engine, mock_url, monkeypatch, missing_var):
    _enable_api(monkeypatch, mock_url)
    if missing_var == "STT_API_MONTHLY_BUDGET_BRL":
        monkeypatch.setenv(missing_var, "0")
    elif missing_var == "STT_API_ENABLED":
        monkeypatch.setenv(missing_var, "0")
    else:
        monkeypatch.delenv(missing_var)
    resp = _post_stt(logged_client, params={"provider": "api"})
    assert resp.status_code == 503, resp.text
    assert MOCK.snapshot_requests() == 0
    assert fake_engine.calls == []


def test_no_explicit_provider_and_api_unavailable_falls_back_local(logged_client, fake_engine, mock_url, monkeypatch):
    # STT_PROVIDER=api sem chave e SEM ?provider=api: contrato = local.
    _enable_api(monkeypatch, mock_url)
    monkeypatch.delenv("STT_API_KEY")
    resp = _post_stt(logged_client, params={"lang": "en"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["transcript"] == fake_engine.transcript
    assert MOCK.snapshot_requests() == 0
    assert len(fake_engine.calls) == 1


# ---------------------------------------------------------------------------
# (c) /api/stt/config: anon 401; logado reflete flags sem vazar a chave
# ---------------------------------------------------------------------------


def test_config_anon_401(client, mock_url, monkeypatch):
    _enable_api(monkeypatch, mock_url)
    resp = client.get("/api/stt/config")
    assert resp.status_code == 401, resp.text


def test_config_reflects_flags_without_leaking_key(logged_client, mock_url, monkeypatch):
    _enable_api(monkeypatch, mock_url)
    resp = logged_client.get("/api/stt/config")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["provider_api_available"] is True
    assert body["effective_provider"] == "api"
    assert body["api_enabled"] is True
    assert body["api_key_configured"] is True
    assert body["api_base_url_configured"] is True
    assert body["api_budget_declared"] is True
    assert body["api_model"] == "whisper-1"
    assert FAKE_KEY not in resp.text
    assert mock_url not in resp.text


def test_config_missing_key_reflects_unavailable(logged_client, mock_url, monkeypatch):
    _enable_api(monkeypatch, mock_url)
    monkeypatch.delenv("STT_API_KEY")
    resp = logged_client.get("/api/stt/config")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["provider_api_available"] is False
    assert body["effective_provider"] == "local"
    assert body["api_key_configured"] is False
    assert "STT_API_KEY" in body["missing"]


# ---------------------------------------------------------------------------
# (d) Mock 500 -> fallback local exatamente 1x + log, nunca 500 p/ aluno
# ---------------------------------------------------------------------------


def test_mock_500_falls_back_local_once_and_logs(logged_client, fake_engine, mock_url, monkeypatch, db_file):
    _enable_api(monkeypatch, mock_url)
    MOCK.mode = "500"
    resp = _post_stt(logged_client, params={"lang": "en", "provider": "api"})
    assert resp.status_code == 200, resp.text  # nunca 500 vindo do mock
    body = resp.json()
    assert body["transcript"] == fake_engine.transcript  # veio do LOCAL
    assert len(fake_engine.calls) == 1  # fallback exatamente 1x
    assert MOCK.snapshot_requests() == 1  # API tentada 1x, sem retry
    rows = _api_usage_rows(db_file)
    assert len(rows) == 1
    assert rows[0]["provider"] == "api"
    assert rows[0]["outcome"] == "fallback"
    assert rows[0]["status"] == 500


# ---------------------------------------------------------------------------
# /health sinaliza o fallback local (campos antigos preservados)
# ---------------------------------------------------------------------------


def test_health_signals_local_fallback_without_flags(client, monkeypatch):
    monkeypatch.setenv("STT_PROVIDER", "api")  # pede api, mas sem as flags
    resp = client.get("/health")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ok" and "llm" in body  # contrato antigo intacto
    assert body["stt_provider"] == "local"
    assert body["provider"] == "local"
    assert body["provider_api_available"] is False


def test_health_signals_api_when_enabled(client, mock_url, monkeypatch):
    _enable_api(monkeypatch, mock_url)
    body = client.get("/health").json()
    assert body["stt_provider"] == "api"
    assert body["provider_api_available"] is True


def test_default_is_local_no_flags(logged_client, fake_engine, monkeypatch):
    # Sem env nenhuma (fixture limpa): comportamento Todo 6 intacto.
    resp = _post_stt(logged_client, params={"lang": "en"})
    assert resp.status_code == 200, resp.text
    assert len(fake_engine.calls) == 1


def test_api_usage_schema_v5(db_file):
    conn = sqlite3.connect(str(db_file))
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        cols = [r[1] for r in conn.execute("PRAGMA table_info(api_usage)")]
    finally:
        conn.close()
    assert version == db.SCHEMA_USER_VERSION  # versao CORRENTE do schema
    assert cols == ["id", "date", "duration_sec", "provider", "outcome", "status"]


def test_init_db_idempotent_v5(db_file, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(db_file))
    db.init_db()
    db.init_db()  # 2a vez: CREATE IF NOT EXISTS, sem erro nem duplicar
    conn = sqlite3.connect(str(db_file))
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_USER_VERSION
    finally:
        conn.close()
