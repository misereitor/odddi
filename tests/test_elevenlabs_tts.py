"""Testes do provedor TTS ElevenLabs (mock HTTP local, sem chamadas externas)."""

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

ALL_ELEVENLABS_ENVS = (
    "TTS_PROVIDER",
    "TTS_PROVIDER_EN",
    "TTS_PROVIDER_PT",
    "TTS_ENABLED",
    "TTS_API_KEY",
    "TTS_API_MODEL",
    "TTS_API_BASE_URL",
    "TTS_VOICE_EN",
    "TTS_VOICE_PT",
    "ELEVENLABS_API_KEY",
    "ELEVENLABS_API_BASE_URL",
    "ELEVENLABS_BASE_URL",
    "ELEVENLABS_MODEL",
    "ELEVENLABS_VOICE_EN",
    "ELEVENLABS_VOICE_PT",
    "ELEVENLABS_OUTPUT_FORMAT",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in ALL_ELEVENLABS_ENVS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(tts, "_engine", None)
    yield
    monkeypatch.setattr(tts, "_engine", None)


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "elevenlabs.db"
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
def elevenlabs_gateway():
    class Handler(BaseHTTPRequestHandler):
        requests = []
        fail_status = None

        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            payload = json.loads(raw.decode("utf-8"))
            type(self).requests.append(
                {
                    "path": self.path,
                    "xi_api_key": self.headers.get("xi-api-key"),
                    "accept": self.headers.get("Accept"),
                    "payload": payload,
                }
            )
            if type(self).fail_status is not None:
                body = b'{"detail":"fail"}'
                self.send_response(type(self).fail_status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            fake_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00\xff\xf3\xe4\xc4" + b"\x00" * 64
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(fake_mp3)))
            self.end_headers()
            self.wfile.write(fake_mp3)

    Handler.requests = []
    Handler.fail_status = None
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    gateway = {
        "handler": Handler,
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


def test_elevenlabs_voices_model_mp3_cache_and_payload(db_file, elevenlabs_gateway, monkeypatch):
    env = monkeypatch
    env.setenv("TTS_PROVIDER", "elevenlabs")
    env.setenv("ELEVENLABS_API_KEY", "xi-secret-test")
    env.setenv("ELEVENLABS_API_BASE_URL", elevenlabs_gateway["base_url"])
    # Valores do .env de OmniVoice/xkiro NAO devem vazar para o ElevenLabs.
    env.setenv("TTS_VOICE_EN", "mia-clone")
    env.setenv("TTS_VOICE_PT", "mia-clone")
    env.setenv("TTS_API_MODEL", "xkiro-voice")

    assert tts.provider_for_lang("en") == "elevenlabs"
    assert tts.provider_for_lang("pt") == "elevenlabs"
    assert tts.voice_for_lang("en") == tts.ELEVENLABS_DEFAULT_VOICE_EN
    assert tts.voice_for_lang("pt") == tts.ELEVENLABS_DEFAULT_VOICE_PT

    with TestClient(app) as client:
        _register(client)
        health = client.get("/health").json()
        assert health["tts_provider"] == "elevenlabs"

        # Catalogo: todas as vozes com idioma/voz + metadata para a UI.
        catalogo = client.get("/api/tts/voices")
        assert catalogo.status_code == 200, catalogo.text
        cats = catalogo.json()
        assert len(cats["en"]) == 33 and len(cats["pt"]) == 32
        sarah = next(v for v in cats["en"] if v["id"] == tts.ELEVENLABS_DEFAULT_VOICE_EN)
        assert sarah["name"] == "Sarah"
        assert sarah["provider"] == "elevenlabs"
        assert sarah["provider_label"] == "ElevenLabs"
        alex = next(v for v in cats["en"] if v["id"] == "alex")
        assert alex["name"] == "Alex"
        assert alex["provider"] == "boson"
        assert alex["provider_label"] == "Boson"
        assert alex["language_label"] == "Português do Brasil"
        assert "alex" in alex["label"]
        assert any(v["id"] == "mia-clone" and v.get("provider") == "omnivoice" for v in cats["pt"])
        assert sarah["gender"] == "feminina"
        assert sarah["language_label"].startswith("Inglês")
        assert sarah["description"]
        assert "Sarah" in sarah["label"]
        assert sarah["recommended"] is True

        r1 = client.post("/api/tts", json={"text": "Hello Mia!", "lang": "en"})
        assert r1.status_code == 200, r1.text
        assert r1.headers["content-type"].startswith("audio/mpeg")
        assert r1.headers["x-tts-voice"] == tts.ELEVENLABS_DEFAULT_VOICE_EN
        # v4 aplica ritmo via audio tag de pacing na API (nunca playbackRate).
        assert r1.headers["x-tts-speed-applied"] == "1"
        assert r1.content.startswith(b"ID3")

        # Cache: mesma chamada reutiliza; speed diferente gera nova tag/pacing
        # no texto enviado a API, logo e' outra sintese (outro cache).
        r2 = client.post("/api/tts", json={"text": "Hello Mia!", "lang": "en"})
        assert r2.status_code == 200
        assert r2.content == r1.content
        assert len(elevenlabs_gateway["requests"]) == 1
        r3 = client.post("/api/tts", json={"text": "Hello Mia!", "lang": "en", "speed": 0.8})
        assert r3.status_code == 200
        assert r3.headers["x-tts-speed-applied"] == "1"
        assert len(elevenlabs_gateway["requests"]) == 2

        req = elevenlabs_gateway["requests"][0]
        assert req["path"] == (
            f"/v1/text-to-speech/{tts.ELEVENLABS_DEFAULT_VOICE_EN}"
            "?output_format=mp3_44100_128"
        )
        assert req["xi_api_key"] == "xi-secret-test"
        assert req["payload"]["model_id"] == tts.ELEVENLABS_DEFAULT_MODEL == "eleven_v4"
        assert req["payload"]["text"] == "[Clear, calm teaching tone] Hello Mia!"
        # v4: apenas stability/similarity_boost (sem speed/style/speaker boost).
        assert req["payload"]["voice_settings"] == {
            "stability": 0.5,
            "similarity_boost": 0.75,
        }
        req_slow = elevenlabs_gateway["requests"][1]
        assert req_slow["payload"]["text"] == (
            "[Clear, calm teaching tone, Slow, clear, measured pace] Hello Mia!"
        )
        assert "speed" not in req_slow["payload"]["voice_settings"]

        cache_files = list(Path(env_get := str(db_file.parent / "tts-cache")).glob("*.mp3"))
        assert env_get and len(cache_files) >= 2


def test_elevenlabs_v4_speed_is_pacing_tag_and_pt_voice(db_file, elevenlabs_gateway, monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "elevenlabs")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "xi-secret-test")
    monkeypatch.setenv("ELEVENLABS_API_BASE_URL", elevenlabs_gateway["base_url"])

    with TestClient(app) as client:
        _register(client)
        slow = client.post(
            "/api/tts",
            json={"text": "Olá, tudo bem?", "lang": "pt", "speed": 0.5},
        )
        assert slow.status_code == 200, slow.text
        assert slow.headers["x-tts-voice"] == tts.ELEVENLABS_DEFAULT_VOICE_PT
        assert slow.headers["x-tts-speed-applied"] == "1"
        fast = client.post(
            "/api/tts",
            json={"text": "Olá, tudo bem?", "lang": "pt", "speed": 2.0},
        )
        assert fast.status_code == 200, fast.text
        assert len(elevenlabs_gateway["requests"]) == 2
        slow_req, fast_req = elevenlabs_gateway["requests"]
        assert slow_req["path"].startswith(
            f"/v1/text-to-speech/{tts.ELEVENLABS_DEFAULT_VOICE_PT}"
        )
        assert slow_req["payload"]["text"] == (
            "[Clear, calm teaching tone, Very slow, deliberate, drawn-out pace] Olá, tudo bem?"
        )
        assert fast_req["payload"]["text"] == (
            "[Clear, calm teaching tone, Very fast, brisk, energetic pace] Olá, tudo bem?"
        )
        assert "speed" not in slow_req["payload"]["voice_settings"]
        assert "speed" not in fast_req["payload"]["voice_settings"]


def test_elevenlabs_voice_direction_rich_cues_and_sanitization(
    db_file, elevenlabs_gateway, monkeypatch
):
    monkeypatch.setenv("TTS_PROVIDER", "elevenlabs")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "xi-secret-test")
    monkeypatch.setenv("ELEVENLABS_API_BASE_URL", elevenlabs_gateway["base_url"])

    assert tts.ELEVENLABS_DEFAULT_MODEL == "eleven_v4"
    direcao = "Quiet, measured narration | Pause, dry amusement | Gradually building energy"
    assert tts.sanitize_voice_direction(direcao) == direcao
    assert tts.sanitize_voice_direction("[Quiet, measured narration]") == (
        "Quiet, measured narration"
    )
    assert tts.sanitize_voice_direction("<script>alert(1)</script>") is None

    texto = "First one. Second one. Third one."
    esperado = (
        "[Quiet, measured narration] First one. "
        "[Pause, dry amusement] Second one. "
        "[Gradually building energy] Third one."
    )
    assert tts.apply_voice_style_to_text(
        texto, "en", "excited", None, direcao
    ) == esperado
    # Uma frase so recebe todas as tags no inicio.
    assert tts.apply_voice_style_to_text(
        "Short.", "en", None, None, direcao
    ) == (
        "[Quiet, measured narration] [Pause, dry amusement] "
        "[Gradually building energy] Short."
    )
    # Speed vira instrucao de pacing dentro da propria audio tag.
    assert tts.apply_voice_style_to_text(
        "Hi there!", "en", None, None,
        "Warm, friendly teacher, conversational pace", 1.2,
    ) == (
        "[Warm, friendly teacher, conversational pace, "
        "Quick, lively, upbeat pace] Hi there!"
    )
    # Direcao invalida cai no voice_style (warm).
    assert tts.apply_voice_style_to_text(
        "Welcome!", "en", "warm", None, "<script>alert(1)</script>"
    ) == "[Warm, friendly teacher, conversational pace] Welcome!"

    with TestClient(app) as client:
        _register(client)
        r1 = client.post(
            "/api/tts",
            json={
                "text": texto,
                "lang": "en",
                "voice_style": "excited",
                "voice_direction": direcao,
            },
        )
        assert r1.status_code == 200, r1.text
        sent = elevenlabs_gateway["requests"][0]["payload"]
        assert sent["model_id"] == "eleven_v4"
        assert sent["text"] == esperado
        assert "speed" not in sent["voice_settings"]

        # v2 legado nao recebe audio tags; o speed dele segue nativo.
        monkeypatch.setenv("ELEVENLABS_MODEL", "eleven_multilingual_v2")
        r2 = client.post(
            "/api/tts",
            json={
                "text": texto,
                "lang": "en",
                "voice_direction": direcao,
                "speed": 0.8,
            },
        )
        assert r2.status_code == 200, r2.text
        legacy = elevenlabs_gateway["requests"][-1]["payload"]
        assert legacy["model_id"] == "eleven_multilingual_v2"
        assert legacy["text"] == texto
        assert legacy["voice_settings"]["speed"] == 0.8


def test_elevenlabs_legacy_model_keeps_native_speed_style_and_clamp(
    db_file, elevenlabs_gateway, monkeypatch
):
    monkeypatch.setenv("TTS_PROVIDER", "elevenlabs")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "xi-secret-test")
    monkeypatch.setenv("ELEVENLABS_API_BASE_URL", elevenlabs_gateway["base_url"])
    monkeypatch.setenv("ELEVENLABS_MODEL", "eleven_multilingual_v2")

    with TestClient(app) as client:
        _register(client)
        slow = client.post(
            "/api/tts",
            json={
                "text": "Olá, tudo bem?",
                "lang": "pt",
                "speed": 0.5,
                "voice_style": "excited",
            },
        )
        assert slow.status_code == 200, slow.text
        assert slow.headers["x-tts-speed-applied"] == "1"
        fast = client.post(
            "/api/tts",
            json={"text": "Olá, tudo bem?", "lang": "pt", "speed": 2.0},
        )
        assert fast.status_code == 200, fast.text
        assert len(elevenlabs_gateway["requests"]) == 2
        slow_req, fast_req = elevenlabs_gateway["requests"]
        assert slow_req["payload"]["model_id"] == "eleven_multilingual_v2"
        # v2 nao suporta audio tags; texto segue limpo, mas speed nativo vale.
        assert slow_req["payload"]["text"] == "Olá, tudo bem?"
        assert slow_req["payload"]["voice_settings"]["speed"] == 0.7
        assert fast_req["payload"]["voice_settings"]["speed"] == 1.2
        assert set(slow_req["payload"]["voice_settings"]) == {
            "stability",
            "similarity_boost",
            "style",
            "use_speaker_boost",
            "speed",
        }

        reply = client.post(
            "/api/tts/reply",
            json={"reply_en": "Good morning!", "explanation_pt": "Bom dia!", "speed": 0.8},
        )
        assert reply.status_code == 200, reply.text
        body = reply.json()
        assert body["en_speed_applied"] is True
        assert body["pt_speed_applied"] is True
        assert all(
            req["payload"]["voice_settings"]["speed"] == 0.8
            for req in elevenlabs_gateway["requests"][2:]
        )


def test_elevenlabs_reply_endpoint_mp3_and_v4_flags(db_file, elevenlabs_gateway, monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "elevenlabs")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "xi-secret-test")
    monkeypatch.setenv("ELEVENLABS_API_BASE_URL", elevenlabs_gateway["base_url"])

    with TestClient(app) as client:
        _register(client)
        reply = client.post(
            "/api/tts/reply",
            json={
                "reply_en": "Good morning!",
                "explanation_pt": "Bom dia!",
                "speed": 0.8,
            },
        )
        assert reply.status_code == 200, reply.text
        body = reply.json()
        assert body["en_audio_url"].endswith(".mp3")
        assert body["pt_audio_url"].endswith(".mp3")
        assert body["en_voice"] == tts.ELEVENLABS_DEFAULT_VOICE_EN
        assert body["pt_voice"] == tts.ELEVENLABS_DEFAULT_VOICE_PT
        # v4 aplica ritmo via pacing tag no texto da API (server-side).
        assert body["en_speed_applied"] is True
        assert body["pt_speed_applied"] is True
        assert len(elevenlabs_gateway["requests"]) == 2
        for req in elevenlabs_gateway["requests"]:
            assert req["payload"]["model_id"] == "eleven_v4"
            assert "speed" not in req["payload"]["voice_settings"]
            assert req["payload"]["text"].startswith(
                "[Clear, calm teaching tone, Slow, clear, measured pace] "
            )
        audio = client.get(body["en_audio_url"])
        assert audio.status_code == 200
        assert audio.headers["content-type"].startswith("audio/mpeg")


def test_elevenlabs_voice_style_tags_and_mood_fallback(
    db_file, elevenlabs_gateway, monkeypatch
):
    monkeypatch.setenv("TTS_PROVIDER", "elevenlabs")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "xi-secret-test")
    monkeypatch.setenv("ELEVENLABS_API_BASE_URL", elevenlabs_gateway["base_url"])

    # Default v4 recebe audio tags ricas em linguagem natural.
    assert tts.apply_voice_style_to_text("Great job!", "en", "excited") == (
        "[Excited, bright, energetic celebration] Great job!"
    )
    assert tts.apply_voice_style_to_text("Calma.", "pt", "gentle") == (
        "[Gentle, reassuring, patient teacher] Calma."
    )
    # Modelo legado v2 nao recebe audio tags (texto fica limpo).
    monkeypatch.setenv("ELEVENLABS_MODEL", "eleven_multilingual_v2")
    assert tts.apply_voice_style_to_text("Great job!", "en", "excited") == "Great job!"
    monkeypatch.setenv("ELEVENLABS_MODEL", "eleven_v4")

    with TestClient(app) as client:
        _register(client)
        r1 = client.post(
            "/api/tts",
            json={"text": "Great job!", "lang": "en", "voice_style": "excited"},
        )
        assert r1.status_code == 200, r1.text
        assert elevenlabs_gateway["requests"][0]["payload"]["text"] == (
            "[Excited, bright, energetic celebration] Great job!"
        )

        # mood e' fallback quando voice_style falta: sad -> gentle.
        r2 = client.post(
            "/api/tts",
            json={"text": "I understand.", "lang": "pt", "mood": "sad"},
        )
        assert r2.status_code == 200, r2.text
        assert elevenlabs_gateway["requests"][1]["payload"]["text"].startswith(
            "[Gentle, reassuring, patient teacher] "
        )

        # estilo invalido nao vaza; cai no mood (happy -> warm).
        r3 = client.post(
            "/api/tts",
            json={
                "text": "Welcome!",
                "lang": "en",
                "voice_style": "angry",
                "mood": "happy",
            },
        )
        assert r3.status_code == 200, r3.text
        assert elevenlabs_gateway["requests"][2]["payload"]["text"].startswith(
            "[Warm, friendly teacher, conversational pace] "
        )

        reply = client.post(
            "/api/tts/reply",
            json={
                "reply_en": "Nice!",
                "explanation_pt": "Muito bem!",
                "voice_style": "encouraging",
            },
        )
        assert reply.status_code == 200, reply.text
        assert len(elevenlabs_gateway["requests"]) == 5
        for req in elevenlabs_gateway["requests"][3:]:
            assert req["payload"]["text"].startswith(
                "[Warm, encouraging and proud, upbeat] "
            )


def test_elevenlabs_missing_key_and_http_error_are_graceful(db_file, elevenlabs_gateway, monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "elevenlabs")
    monkeypatch.setenv("ELEVENLABS_API_BASE_URL", elevenlabs_gateway["base_url"])

    with TestClient(app) as client:
        _register(client)
        direct = client.post("/api/tts", json={"text": "Hello", "lang": "en"})
        assert direct.status_code == 503
        reply = client.post("/api/tts/reply", json={"reply_en": "Hello"})
        assert reply.status_code == 200
        assert reply.json()["en_audio_url"] is None
        assert elevenlabs_gateway["requests"] == []

        monkeypatch.setenv("ELEVENLABS_API_KEY", "xi-secret-test")
        elevenlabs_gateway["handler"].fail_status = 500
        direct_fail = client.post("/api/tts", json={"text": "Hello again", "lang": "en"})
        assert direct_fail.status_code == 503
        assert "xi-secret-test" not in direct_fail.text


def test_elevenlabs_onboarding_saves_catalog_voices(db_file, elevenlabs_gateway, monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "elevenlabs")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "xi-secret-test")
    monkeypatch.setenv("ELEVENLABS_API_BASE_URL", elevenlabs_gateway["base_url"])

    with TestClient(app) as client:
        _register(client)
        voz_en = "Xb7hH8MSUJpSbSDYk0k2"  # Alice
        voz_pt = "cgSgspJ2msm6clMCkdW9"  # Jessica
        saved = client.post(
            "/api/learning/onboarding",
            json={"voice_en": voz_en, "voice_pt": voz_pt},
        )
        assert saved.status_code == 200, saved.text
        prefs = saved.json()["prefs"]
        assert prefs["voice_en"] == voz_en
        assert prefs["voice_pt"] == voz_pt

        perfil = client.get("/api/learning/profile").json()
        assert perfil["prefs"]["voice_en"] == voz_en
        assert perfil["prefs"]["voice_pt"] == voz_pt

        # Voz salva nas prefs vira a voz usada no /api/tts.
        audio_en = client.post("/api/tts", json={"text": "Hello!", "lang": "en"})
        assert audio_en.status_code == 200, audio_en.text
        assert audio_en.headers["x-tts-voice"] == voz_en
        audio_pt = client.post("/api/tts", json={"text": "Olá!", "lang": "pt"})
        assert audio_pt.status_code == 200, audio_pt.text
        assert audio_pt.headers["x-tts-voice"] == voz_pt

        # ID fora do catalogo continua 422.
        bad = client.post(
            "/api/learning/onboarding", json={"voice_pt": "pf_xyz"}
        )
        assert bad.status_code == 422, bad.text


def test_elevenlabs_reply_uses_saved_prefs_without_client_overrides(
    db_file, elevenlabs_gateway, monkeypatch
):
    monkeypatch.setenv("TTS_PROVIDER", "elevenlabs")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "xi-secret-test")
    monkeypatch.setenv("ELEVENLABS_API_BASE_URL", elevenlabs_gateway["base_url"])

    with TestClient(app) as client:
        _register(client)
        voz_en = "Xb7hH8MSUJpSbSDYk0k2"
        voz_pt = "cgSgspJ2msm6clMCkdW9"
        saved = client.post(
            "/api/learning/onboarding",
            json={"voice_en": voz_en, "voice_pt": voz_pt},
        )
        assert saved.status_code == 200, saved.text

        # Sem override explicito no payload: backend usa as prefs salvas.
        reply = client.post(
            "/api/tts/reply",
            json={"reply_en": "Good morning!", "explanation_pt": "Bom dia!"},
        )
        assert reply.status_code == 200, reply.text
        body = reply.json()
        assert body["en_voice"] == voz_en
        assert body["pt_voice"] == voz_pt
        caminhos = [req["path"] for req in elevenlabs_gateway["requests"]]
        assert any(f"/text-to-speech/{voz_en}?" in p for p in caminhos)
        assert any(f"/text-to-speech/{voz_pt}?" in p for p in caminhos)
