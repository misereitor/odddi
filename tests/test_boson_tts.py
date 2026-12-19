"""Testes do provedor TTS Boson/Higgs (mock HTTP local, sem chamadas externas)."""

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db, tts
from app.main import app

BOSON_VOICES = {"alex", "becky", "celine", "claire", "lindsey", "mary", "thai"}

ALL_BOSON_ENVS = (
    "TTS_PROVIDER",
    "TTS_PROVIDER_EN",
    "TTS_PROVIDER_PT",
    "TTS_ENABLED",
    "TTS_VOICE_EN",
    "TTS_VOICE_PT",
    "TTS_API_TIMEOUT_SECONDS",
    "ELEVENLABS_API_KEY",
    "ELEVENLABS_API_BASE_URL",
    "ELEVENLABS_MODEL",
    "ELEVENLABS_VOICE_EN",
    "ELEVENLABS_VOICE_PT",
    "BOSON_API_KEY",
    "BOSON_API_BASE_URL",
    "BOSON_BASE_URL",
    "BOSON_MODEL",
    "BOSON_OUTPUT_FORMAT",
    "BOSON_LANGUAGE_EN",
    "BOSON_LANGUAGE_PT",
    "BOSON_VOICE_EN",
    "BOSON_VOICE_PT",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in ALL_BOSON_ENVS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(tts, "_engine", None)
    monkeypatch.setattr(tts, "_omnivoice_engine", None)
    yield
    monkeypatch.setattr(tts, "_engine", None)
    monkeypatch.setattr(tts, "_omnivoice_engine", None)


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "boson.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    monkeypatch.setenv("LLM_WARMUP", "0")
    monkeypatch.setenv("TTS_CACHE_DIR", str(tmp_path / "tts-cache"))
    monkeypatch.setenv("TTS_CACHE_MAX_MB", "50")
    db.init_db()
    auth.reset_rate_limits()
    yield path
    auth.reset_rate_limits()


@pytest.fixture()
def boson_gateway():
    class Handler(BaseHTTPRequestHandler):
        requests = []

        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            payload = json.loads(raw.decode("utf-8"))
            type(self).requests.append(
                {
                    "path": self.path,
                    "authorization": self.headers.get("Authorization"),
                    "content_type": self.headers.get("Content-Type"),
                    "payload": payload,
                }
            )
            fake_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00\xff\xf3\xe4\xc4" + b"\x00" * 64
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(fake_mp3)))
            self.end_headers()
            self.wfile.write(fake_mp3)

    Handler.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    gateway = {
        "base_url": f"http://{host}:{port}/v1",
        "requests": Handler.requests,
    }
    try:
        yield gateway
    finally:
        server.shutdown()
        server.server_close()


def _register(client):
    resp = client.post(
        "/api/auth/register",
        json={"nome": "Ana", "email": "ana@example.com", "senha": "senha-forte-1"},
    )
    assert resp.status_code == 201, resp.text


def test_boson_catalog_metadata_and_voice_routing(db_file, boson_gateway, monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "elevenlabs")
    monkeypatch.setenv("BOSON_API_KEY", "xi-boson-test")
    monkeypatch.setenv("BOSON_API_BASE_URL", boson_gateway["base_url"])

    with TestClient(app) as client:
        _register(client)
        cats = client.get("/api/tts/voices").json()
        boson_pt = [v for v in cats["pt"] if v.get("provider") == "boson"]
        boson_en = [v for v in cats["en"] if v.get("provider") == "boson"]
        assert {v["id"] for v in boson_pt} == BOSON_VOICES
        assert {v["id"] for v in boson_en} == BOSON_VOICES
        assert all("Português do Brasil" in v["language_label"] for v in boson_pt)
        assert all(v["provider_label"] == "Boson" for v in boson_pt)
        assert all(v["id"] in v["label"] for v in boson_pt)
        assert any(v.get("provider") == "elevenlabs" for v in cats["pt"])
        assert any(v.get("provider") == "omnivoice" for v in cats["pt"])

        r = client.post(
            "/api/tts",
            json={
                "text": "Oi, tudo bem?",
                "lang": "pt",
                "voice_pt": "mary",
                "voice_style": "warm",
            },
        )
        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("audio/mpeg")
        assert r.headers["x-tts-voice"] == "mary"
        assert r.headers["x-tts-speed-applied"] == "1"
        assert r.content.startswith(b"ID3")
        assert len(boson_gateway["requests"]) == 1

        req = boson_gateway["requests"][0]
        assert req["path"] == "/v1/audio/speech"
        assert req["authorization"] == "Bearer xi-boson-test"
        assert req["content_type"] == "application/json"
        payload = req["payload"]
        assert payload["model"] == "higgs-tts-3.1"
        assert payload["voice"] == "mary"
        assert payload["language"] == "por"
        assert payload["response_format"] == "mp3"
        assert payload["normalize"] is True
        assert payload["input"] == "<|emotion:affection|> Oi, tudo bem?"

        # Cache: mesma chamada reutiliza o arquivo sem nova request.
        r2 = client.post(
            "/api/tts",
            json={
                "text": "Oi, tudo bem?",
                "lang": "pt",
                "voice_pt": "mary",
                "voice_style": "warm",
            },
        )
        assert r2.status_code == 200
        assert len(boson_gateway["requests"]) == 1

        # Speed diferente gera tag de pacing e nova request.
        r3 = client.post(
            "/api/tts",
            json={
                "text": "Oi, tudo bem?",
                "lang": "pt",
                "voice_pt": "mary",
                "voice_style": "warm",
                "speed": 0.8,
            },
        )
        assert r3.status_code == 200, r3.text
        assert len(boson_gateway["requests"]) == 2
        assert boson_gateway["requests"][1]["payload"]["input"] == (
            "<|emotion:affection|><|prosody:speed_slow|> Oi, tudo bem?"
        )


def test_boson_onboarding_prefs_and_reply_endpoint(db_file, boson_gateway, monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "elevenlabs")
    monkeypatch.setenv("BOSON_API_KEY", "xi-boson-test")
    monkeypatch.setenv("BOSON_API_BASE_URL", boson_gateway["base_url"])

    with TestClient(app) as client:
        _register(client)
        saved = client.post(
            "/api/learning/onboarding",
            json={"voice_en": "alex", "voice_pt": "thai"},
        )
        assert saved.status_code == 200, saved.text
        prefs = saved.json()["prefs"]
        assert prefs["voice_en"] == "alex" and prefs["voice_pt"] == "thai"

        reply = client.post(
            "/api/tts/reply",
            json={
                "reply_en": "Hello there!",
                "explanation_pt": "Oi, tudo bem?",
                "voice_style": "excited",
                "speed": 1.2,
            },
        )
        assert reply.status_code == 200, reply.text
        body = reply.json()
        assert body["en_audio_url"].endswith(".mp3")
        assert body["pt_audio_url"].endswith(".mp3")
        assert body["en_voice"] == "alex" and body["pt_voice"] == "thai"
        assert body["en_speed_applied"] is True
        assert body["pt_speed_applied"] is True

        by_voice = {req["payload"]["voice"]: req["payload"] for req in boson_gateway["requests"]}
        assert set(by_voice) == {"alex", "thai"}
        assert by_voice["alex"]["language"] == "eng"
        assert by_voice["alex"]["input"].startswith(
            "<|emotion:elation|><|prosody:expressive_high|><|prosody:speed_fast|> "
        )
        assert by_voice["thai"]["language"] == "por"
        assert by_voice["thai"]["input"].startswith(
            "<|emotion:elation|><|prosody:expressive_high|><|prosody:speed_fast|> "
        )


def test_boson_missing_key_is_graceful(db_file, boson_gateway, monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "elevenlabs")
    monkeypatch.setenv("BOSON_API_BASE_URL", boson_gateway["base_url"])

    with TestClient(app) as client:
        _register(client)
        resp = client.post(
            "/api/tts",
            json={"text": "Oi!", "lang": "pt", "voice_pt": "alex"},
        )
        assert resp.status_code == 503
        assert "voz indisponível" in resp.json()["detail"]
        assert boson_gateway["requests"] == []


def test_boson_style_tags_per_sentence_and_speed():
    text = tts.apply_voice_style_to_text(
        "First one. Second one.", "pt", "encouraging", speed=1.2, provider="boson"
    )
    tag = "<|emotion:enthusiasm|><|prosody:expressive_high|><|prosody:speed_fast|>"
    assert text == f"{tag} First one. {tag} Second one."
