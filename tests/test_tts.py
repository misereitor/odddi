"""Testes do Todo 8 (plano l.169-177): TTS dual nativo EN/PT-BR.

Engine MOCKADO (sem download de pesos, sem GPU): o wav fake e real
(24 kHz, tom senoidal) e o caminho HTTP/cache roda de verdade. Cada
teste usa DB temporario via DB_PATH e cache TTS em diretorio tmp.
Os ids de voz assertados sao os EXATOS de docs/tts-decision.md.
"""

import hashlib
import io
import math
import os
import struct
import sys
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db, tts
from app.main import app

REPO_ROOT = Path(__file__).resolve().parent.parent
DECISION_DOC = REPO_ROOT / "docs" / "tts-decision.md"


class FakeKokoroEngine:
    """Mesma superficie do KokoroEngine.synthesize: escreve wav real
    (0,5 s de seno a 24 kHz) e registra chamadas (lang, voice, text)."""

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
    db.init_db()
    auth.reset_rate_limits()
    yield path


@pytest.fixture()
def cache_dir(tmp_path, monkeypatch):
    folder = tmp_path / "tts-cache"
    monkeypatch.setenv("TTS_CACHE_DIR", str(folder))
    # Defaults do doc: sem override de env dos testes do host.
    monkeypatch.delenv("TTS_ENABLED", raising=False)
    monkeypatch.delenv("TTS_VOICE_EN", raising=False)
    monkeypatch.delenv("TTS_VOICE_PT", raising=False)
    monkeypatch.delenv("TTS_CACHE_MAX_MB", raising=False)
    return folder


@pytest.fixture()
def fake_engine(monkeypatch):
    fake = FakeKokoroEngine()
    monkeypatch.setattr(tts, "_engine", fake)
    return fake


@pytest.fixture()
def client(db_file, cache_dir):
    with TestClient(app) as c:
        yield c


def _register(client, email="ana@example.com"):
    resp = client.post(
        "/api/auth/register",
        json={"nome": "Ana", "email": email, "senha": "senha-forte-1"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.fixture()
def logged_client(client):
    _register(client)
    return client


def _duration(wav_bytes: bytes) -> float:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate())


def _post_tts(client, text, lang):
    return client.post("/api/tts", json={"text": text, "lang": lang})


# ---------------------------------------------------------------------------
# Happy path: EN gera wav com voz EN do doc; PT com voz PT-BR; ids diferem
# ---------------------------------------------------------------------------


def test_en_generates_wav_with_voice_from_doc(logged_client, fake_engine):
    resp = _post_tts(logged_client, "Hello, how are you today?", "en")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("audio/wav")
    assert resp.content[:4] == b"RIFF"
    assert _duration(resp.content) > 0
    assert resp.headers["x-tts-voice"] == tts.DEFAULT_VOICE_EN == "af_heart"
    assert fake_engine.calls[-1]["lang"] == "en"
    assert fake_engine.calls[-1]["voice"] == "af_heart"


def test_pt_generates_wav_with_ptbr_voice_from_doc(logged_client, fake_engine):
    resp = _post_tts(logged_client, "Ola, tudo bem com voce?", "pt")
    assert resp.status_code == 200, resp.text
    assert resp.content[:4] == b"RIFF"
    assert _duration(resp.content) > 0
    assert resp.headers["x-tts-voice"] == tts.DEFAULT_VOICE_PT == "pf_dora"
    assert fake_engine.calls[-1]["lang"] == "pt"
    assert fake_engine.calls[-1]["voice"] == "pf_dora"


def test_voice_ids_differ_and_match_decision_doc():
    assert tts.DEFAULT_VOICE_EN != tts.DEFAULT_VOICE_PT
    assert tts.DEFAULT_VOICE_EN.startswith("af_")
    assert tts.DEFAULT_VOICE_PT.startswith("pf_")
    doc = DECISION_DOC.read_text(encoding="utf-8")
    assert tts.DEFAULT_VOICE_EN in doc
    assert tts.DEFAULT_VOICE_PT in doc


# ---------------------------------------------------------------------------
# Limites: vazio = 400; >1000 chars = 400; lang invalido = 422
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["", "   ", "\n\t "])
def test_empty_text_is_400(logged_client, fake_engine, text):
    resp = _post_tts(logged_client, text, "en")
    assert resp.status_code == 400, resp.text
    assert fake_engine.calls == []


def test_text_over_1000_chars_is_400(logged_client, fake_engine):
    resp = _post_tts(logged_client, "a" * 1001, "en")
    assert resp.status_code == 400, resp.text
    assert fake_engine.calls == []


def test_exactly_1000_chars_is_ok(logged_client, fake_engine):
    resp = _post_tts(logged_client, "a" * 1000, "pt")
    assert resp.status_code == 200, resp.text


def test_invalid_lang_is_422(logged_client, fake_engine):
    resp = _post_tts(logged_client, "Bonjour", "fr")
    assert resp.status_code == 422, resp.text
    assert fake_engine.calls == []


# ---------------------------------------------------------------------------
# Cache: 2a chamada igual nao regenera (mtime/hash estaveis)
# ---------------------------------------------------------------------------


def test_cache_second_identical_call_does_not_regenerate(
    logged_client, fake_engine, cache_dir
):
    text = "Cache me, please."
    first = _post_tts(logged_client, text, "en")
    assert first.status_code == 200, first.text
    assert len(fake_engine.calls) == 1

    cached = list(cache_dir.glob("*.wav"))
    assert len(cached) == 1
    path = cached[0]
    expected_name = hashlib.sha256(
        f"en|{tts.DEFAULT_VOICE_EN}|{text}".encode("utf-8")
    ).hexdigest()[:32] + ".wav"
    assert path.name == expected_name
    digest_before = hashlib.sha256(path.read_bytes()).hexdigest()
    old_mtime = time.time() - 3600
    os.utime(path, (old_mtime, old_mtime))

    second = _post_tts(logged_client, text, "en")
    assert second.status_code == 200, second.text
    assert second.content == first.content
    assert len(fake_engine.calls) == 1  # nao regenerou
    assert path.stat().st_mtime == old_mtime
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest_before

    # Texto diferente OU outro idioma = arquivo novo (1 regeneracao).
    _post_tts(logged_client, "Another sentence.", "en")
    _post_tts(logged_client, text, "pt")
    assert len(fake_engine.calls) == 3


def test_cleanup_cache_deletes_oldest_above_ceiling(cache_dir):
    cache_dir.mkdir(parents=True, exist_ok=True)
    now = time.time()
    paths = []
    for i in range(3):
        p = cache_dir / f"f{i}.wav"
        p.write_bytes(b"\x00" * 100)
        os.utime(p, (now - i * 100, now - i * 100))  # f2 mais antigo
        paths.append(p)
    removed = tts.cleanup_cache(max_bytes=150)
    assert removed == 2
    assert not paths[2].exists() and not paths[1].exists()
    assert paths[0].exists()


# ---------------------------------------------------------------------------
# Composto /api/tts/reply + download das urls (RIFF, >0s)
# ---------------------------------------------------------------------------


def test_reply_returns_two_playable_urls(logged_client, fake_engine):
    resp = logged_client.post(
        "/api/tts/reply",
        json={
            "reply_en": "Hello! How are you today?",
            "explanation_pt": "Ola! Tudo bem com voce?",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["tts_off"] is False
    assert body["en_voice"] == "af_heart"
    assert body["pt_voice"] == "pf_dora"
    assert body["en_audio_url"] and body["pt_audio_url"]
    assert body["en_audio_url"] != body["pt_audio_url"]
    for url in (body["en_audio_url"], body["pt_audio_url"]):
        audio = logged_client.get(url)
        assert audio.status_code == 200, audio.text
        assert audio.content[:4] == b"RIFF"
        assert _duration(audio.content) > 0
    langs = {c["lang"] for c in fake_engine.calls}
    assert langs == {"en", "pt"}


def test_reply_without_explanation_has_null_pt(logged_client, fake_engine):
    resp = logged_client.post(
        "/api/tts/reply", json={"reply_en": "Good morning!"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["en_audio_url"]
    assert body["pt_audio_url"] is None


# ---------------------------------------------------------------------------
# Falha graciosa: TTS_ENABLED=0 -> reply nulls + tts_off; chat/health vivos
# ---------------------------------------------------------------------------


def test_tts_disabled_reply_graceful_and_health_ok(
    logged_client, fake_engine, monkeypatch
):
    monkeypatch.setenv("TTS_ENABLED", "0")
    resp = logged_client.post(
        "/api/tts/reply",
        json={"reply_en": "Hello!", "explanation_pt": "Ola!"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["en_audio_url"] is None
    assert body["pt_audio_url"] is None
    assert body["tts_off"] is True
    assert fake_engine.calls == []

    direct = _post_tts(logged_client, "Hello!", "en")
    assert direct.status_code == 503, direct.text

    health = logged_client.get("/health")
    assert health.status_code == 200, health.text
    data = health.json()
    assert data["status"] == "ok"
    assert data["tts_enabled"] is False
    assert data["tts_voices"] == {"en": "af_heart", "pt": "pf_dora"}


def test_engine_failure_is_503_never_500(logged_client, monkeypatch):
    class BrokenEngine:
        def synthesize(self, text, lang, voice, out_path):
            raise tts.TTSEngineError("modelo indisponivel")

    monkeypatch.setattr(tts, "_engine", BrokenEngine())
    resp = _post_tts(logged_client, "Hello!", "en")
    assert resp.status_code == 503, resp.text
    # No composto, o lado falho fica null sem derrubar a resposta.
    reply = logged_client.post(
        "/api/tts/reply", json={"reply_en": "Hello!"}
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["en_audio_url"] is None


# ---------------------------------------------------------------------------
# Auth: anonimo = 401 em tudo; audio desconhecido = 404
# ---------------------------------------------------------------------------


def test_anonymous_is_401(client, fake_engine):
    assert _post_tts(client, "Hello!", "en").status_code == 401
    reply = client.post("/api/tts/reply", json={"reply_en": "Hello!"})
    assert reply.status_code == 401
    assert client.get("/api/tts/audio/qualquer.wav").status_code == 401


def test_unknown_audio_is_404(logged_client, fake_engine):
    assert logged_client.get("/api/tts/audio/inexistente.wav").status_code == 404
