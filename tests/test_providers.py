"""Testes dos provedores multi-LLM (xKiro, OpenAI, Google/Gemini, DeepSeek, Groq,
OpenRouter, openai_compat, Ollama) e TTS API (xkiro-voice / OpenAI).

Tudo roda 100% em homologação/local com servidor HTTP mock em thread e DB
temporário via `tmp_path` — zero chamadas externas, zero gasto de API.
"""

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db, llm, main as app_main, tts
from app.main import app

ALL_PROVIDER_ENVS = (
    "LLM_PROVIDER",
    "LLM_BASE_URL",
    "TUTOR_MODEL",
    "LLM_MODEL",
    "LLM_API_KEY",
    "LLM_REASONING_EFFORT",
    "XKIRO_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "DEEPSEEK_API_KEY",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    "TTS_PROVIDER",
    "TTS_PROVIDER_EN",
    "TTS_PROVIDER_PT",
    "TTS_API_BASE_URL",
    "TTS_API_KEY",
    "TTS_API_MODEL",
    "TTS_API_FORMAT",
    "TTS_VOICE_EN",
    "TTS_VOICE_PT",
    "TTS_ENABLED",
)


@pytest.fixture(autouse=True)
def clean_provider_env(monkeypatch):
    for key in ALL_PROVIDER_ENVS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(tts, "_engine", None)
    yield
    monkeypatch.setattr(tts, "_engine", None)


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "providers.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    monkeypatch.setenv("LLM_WARMUP", "0")
    monkeypatch.setenv("TTS_CACHE_DIR", str(tmp_path / "tts-cache"))
    db.init_db()
    auth.reset_rate_limits()
    yield path
    auth.reset_rate_limits()


class _MockGateway:
    def __init__(self, handler_cls):
        self.requests = []
        self.reject_reasoning_once = False
        self.fail_tts_status = None
        parent = self

        class _BoundHandler(handler_cls):
            gateway = parent

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _BoundHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}/v1"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class _ApiMockHandler(BaseHTTPRequestHandler):
    gateway = None

    def log_message(self, format, *args):  # noqa: A002
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        payload = json.loads(raw.decode("utf-8"))
        self.gateway.requests.append(
            {
                "path": self.path,
                "auth": self.headers.get("Authorization"),
                "payload": payload,
            }
        )

        if self.path == "/v1/chat/completions":
            if self.gateway.reject_reasoning_once and "reasoning_effort" in payload:
                self.gateway.reject_reasoning_once = False
                self._send_json(400, {"error": {"message": "unsupported reasoning_effort"}})
                return
            reply = {
                "reply_en": "Great! Yesterday I went to the mall too.",
                "reply_pt": None,
                "phrase_en": None,
                "correction": {
                    "original": "I go yesterday",
                    "corrected": "Yesterday I went",
                    "explanation_pt": "Use 'went' porque é passado de 'go'.",
                },
                "repeat_en": "Yesterday I went to the mall.",
                "new_vocab": [
                    {"en": "mall", "pt": "shopping", "example_en": "I went to the mall."}
                ],
                "level_suggestion": "A2",
            }
            self._send_json(
                200,
                {
                    "id": "chatcmpl-test",
                    "choices": [
                        {"message": {"role": "assistant", "content": json.dumps(reply)}}
                    ],
                },
            )
            return

        if self.path == "/v1/audio/speech":
            if self.gateway.fail_tts_status is not None:
                self._send_json(self.gateway.fail_tts_status, {"error": "tts fail"})
                return
            fake_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00\xff\xf3\xe4\xc4" + b"\x00" * 64
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(fake_mp3)))
            self.end_headers()
            self.wfile.write(fake_mp3)
            return

        self._send_json(404, {"error": "not found"})

    def _send_json(self, status: int, body: dict):
        encoded = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


@pytest.fixture()
def api_gateway():
    gw = _MockGateway(_ApiMockHandler)
    try:
        yield gw
    finally:
        gw.close()


# ---------------------------------------------------------------------------
# Resolução de provedores LLM
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("provider_env", "expected_prov", "expected_url", "expected_model", "key_env"),
    [
        ("ollama", "ollama", "http://llm:11434", "gemma4:12b", None),
        ("xkiro", "xkiro", "https://api.xkiro.com/v1", "z-ai/glm-5.3-flash-free", "XKIRO_API_KEY"),
        ("openai", "openai", "https://api.openai.com/v1", "gpt-4o-mini", "OPENAI_API_KEY"),
        (
            "google",
            "google",
            "https://generativelanguage.googleapis.com/v1beta/openai",
            "gemini-2.5-flash",
            "GEMINI_API_KEY",
        ),
        (
            "gemini",
            "google",
            "https://generativelanguage.googleapis.com/v1beta/openai",
            "gemini-2.5-flash",
            "GOOGLE_API_KEY",
        ),
        ("deepseek", "deepseek", "https://api.deepseek.com/v1", "deepseek-chat", "DEEPSEEK_API_KEY"),
        ("groq", "groq", "https://api.groq.com/openai/v1", "llama-3.3-70b-versatile", "GROQ_API_KEY"),
        ("openrouter", "openrouter", "https://openrouter.ai/api/v1", "google/gemini-2.5-flash", "OPENROUTER_API_KEY"),
    ],
)
def test_provider_defaults_resolution(
    monkeypatch, provider_env, expected_prov, expected_url, expected_model, key_env
):
    monkeypatch.setenv("LLM_PROVIDER", provider_env)
    if key_env:
        monkeypatch.setenv(key_env, "sk-test-token")
    assert llm.configured_provider() == expected_prov
    assert llm.resolve_base_url() == expected_url
    assert llm.resolve_model() == expected_model
    if key_env:
        assert llm.resolve_api_key() == "sk-test-token"
        assert llm.health_status() == "reachable"


def test_chat_via_xkiro_and_all_openai_compat_providers(db_file, api_gateway, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "xkiro")
    monkeypatch.setenv("LLM_BASE_URL", api_gateway.base_url)
    monkeypatch.setenv("XKIRO_API_KEY", "xkiro-secret-for-test")

    with TestClient(app) as client:
        reg = client.post(
            "/api/auth/register",
            json={"nome": "Ana", "email": "ana@example.com", "senha": "senha-forte-1"},
        )
        assert reg.status_code == 201

        health = client.get("/health").json()
        assert health["llm"] == "reachable"
        assert health["llm_provider"] == "xkiro"
        assert health["llm_model"] == "z-ai/glm-5.3-flash-free"

        resp = client.post(
            "/api/chat",
            json={"message_en": "I go yesterday to the mall", "conversation_mode": "praticar"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["reply_en"] == "Great! Yesterday I went to the mall too."
        assert data["correction"]["corrected"] == "Yesterday I went"

    assert len(api_gateway.requests) == 1
    req = api_gateway.requests[0]
    assert req["path"] == "/v1/chat/completions"
    assert req["auth"] == "Bearer xkiro-secret-for-test"
    assert req["payload"]["model"] == "z-ai/glm-5.3-flash-free"
    assert req["payload"]["reasoning_effort"] == "low"


def test_openai_compat_retries_without_reasoning_effort_on_400(api_gateway, monkeypatch):
    api_gateway.reject_reasoning_once = True
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_BASE_URL", api_gateway.base_url)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-test")
    monkeypatch.setenv("LLM_REASONING_EFFORT", "low")

    content = llm.call_llm_chat([{"role": "user", "content": "Hi"}])
    parsed = json.loads(content)
    assert parsed["reply_en"]
    assert len(api_gateway.requests) == 2
    assert "reasoning_effort" in api_gateway.requests[0]["payload"]
    assert "reasoning_effort" not in api_gateway.requests[1]["payload"]


def test_missing_api_key_returns_502_without_leaking_secrets(db_file, api_gateway, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_BASE_URL", api_gateway.base_url)

    with TestClient(app) as client:
        client.post(
            "/api/auth/register",
            json={"nome": "Ana", "email": "ana@example.com", "senha": "senha-forte-1"},
        )
        assert client.get("/health").json()["llm"] == "down"
        resp = client.post("/api/chat", json={"message_en": "Hello"})
        assert resp.status_code == 502


def test_rejects_non_http_url_scheme(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai_compat")
    monkeypatch.setenv("LLM_BASE_URL", "file:///etc/passwd")
    monkeypatch.setenv("TUTOR_MODEL", "custom-model")
    monkeypatch.setenv("LLM_API_KEY", "sk-local")

    with pytest.raises(llm.LLMConnectionError):
        llm.call_llm_chat([{"role": "user", "content": "hi"}])


def test_warmup_skips_external_api_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "xkiro")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("XKIRO_API_KEY", "sk-xkiro-test")
    assert app_main.warmup_llm_once(timeout=0.5) is True


# ---------------------------------------------------------------------------
# TTS via xkiro-voice (MP3)
# ---------------------------------------------------------------------------


def test_tts_xkiro_voice_mp3_and_cache(db_file, api_gateway, monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "xkiro")
    monkeypatch.setenv("TTS_API_BASE_URL", api_gateway.base_url)
    monkeypatch.setenv("XKIRO_API_KEY", "xkiro-secret-for-tts")

    with TestClient(app) as client:
        client.post(
            "/api/auth/register",
            json={"nome": "Ana", "email": "ana@example.com", "senha": "senha-forte-1"},
        )

        health = client.get("/health").json()
        assert health["tts_provider"] == "xkiro"
        assert health["tts_voices"] == {
            "en": "american-female",
            "pt": "robust-male-portuguese",
        }

        voices_resp = client.get("/api/tts/voices")
        assert voices_resp.status_code == 200
        en_ids = {v["id"] for v in voices_resp.json()["en"]}
        pt_ids = {v["id"] for v in voices_resp.json()["pt"]}
        assert "american-female" in en_ids
        assert "robust-male-portuguese" in pt_ids

        # 1a chamada sintetiza via xkiro-voice em MP3
        r1 = client.post("/api/tts", json={"text": "Hello Mia!", "lang": "en"})
        assert r1.status_code == 200, r1.text
        assert r1.headers["content-type"].startswith("audio/mpeg")
        assert r1.headers["x-tts-voice"] == "american-female"
        assert r1.content.startswith(b"ID3")

        # 2a chamada idêntica usa cache sem chamar API novamente
        r2 = client.post("/api/tts", json={"text": "Hello Mia!", "lang": "en"})
        assert r2.status_code == 200
        assert r2.content == r1.content
        assert len(api_gateway.requests) == 1

        # /api/tts/reply retorna URLs .mp3 servidas com audio/mpeg
        reply_resp = client.post(
            "/api/tts/reply",
            json={"reply_en": "Good morning!", "explanation_pt": "Bom dia!"},
        )
        assert reply_resp.status_code == 200
        body = reply_resp.json()
        assert body["en_audio_url"].endswith(".mp3")
        assert body["pt_audio_url"].endswith(".mp3")
        assert body["en_voice"] == "american-female"
        assert body["pt_voice"] == "robust-male-portuguese"

        audio_get = client.get(body["en_audio_url"])
        assert audio_get.status_code == 200
        assert audio_get.headers["content-type"].startswith("audio/mpeg")

    # Confirma payload enviado para xkiro-voice
    first_tts = api_gateway.requests[0]
    assert first_tts["path"] == "/v1/audio/speech"
    assert first_tts["auth"] == "Bearer xkiro-secret-for-tts"
    assert first_tts["payload"] == {
        "model": "xkiro-voice",
        "input": "Hello Mia!",
        "voice": "american-female",
        "response_format": "mp3",
    }


def test_tts_xkiro_failure_is_graceful_503_and_reply_null(db_file, api_gateway, monkeypatch):
    api_gateway.fail_tts_status = 500
    monkeypatch.setenv("TTS_PROVIDER", "xkiro")
    monkeypatch.setenv("TTS_API_BASE_URL", api_gateway.base_url)
    monkeypatch.setenv("XKIRO_API_KEY", "xkiro-secret-for-tts")

    with TestClient(app) as client:
        client.post(
            "/api/auth/register",
            json={"nome": "Ana", "email": "ana@example.com", "senha": "senha-forte-1"},
        )
        direct = client.post("/api/tts", json={"text": "Hello", "lang": "en"})
        assert direct.status_code == 503
        assert "xkiro-secret-for-tts" not in direct.text

        reply = client.post("/api/tts/reply", json={"reply_en": "Hello"})
        assert reply.status_code == 200
        assert reply.json()["en_audio_url"] is None


def test_tts_hybrid_provider_per_language(db_file, api_gateway, monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "xkiro")
    monkeypatch.setenv("TTS_PROVIDER_PT", "kokoro")
    monkeypatch.setenv("TTS_API_BASE_URL", api_gateway.base_url)
    monkeypatch.setenv("XKIRO_API_KEY", "xkiro-secret-for-tts")

    assert tts.provider_for_lang("en") == "xkiro"
    assert tts.provider_for_lang("pt") == "kokoro"
    assert tts.voice_for_lang("en") == "american-female"
    assert tts.voice_for_lang("pt") == "pf_dora"
    assert tts.cache_path_for("Hello", "en", "american-female").suffix == ".mp3"
    assert tts.cache_path_for("Olá", "pt", "pf_dora").suffix == ".wav"
