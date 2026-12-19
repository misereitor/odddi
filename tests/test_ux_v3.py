"""Testes das melhorias UX v3 (TTS paralelo + speed, novos cenários,
quick-save de vocabulário, abas, tema claro/escuro e privacidade dinâmica).
"""

import importlib.util
import math
import struct
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db, tts, tutor
from app.main import app

STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "static"

_mock_path = Path(__file__).resolve().parent / "mock_llm_server.py"
_spec = importlib.util.spec_from_file_location("mock_llm_server", _mock_path)
mock_llm_server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_llm_server)


class _SpyTtsEngine:
    def __init__(self):
        self.calls = []

    def synthesize(self, text, lang, voice, out_path, speed=1.0):
        self.calls.append({"text": text, "lang": lang, "voice": voice, "speed": speed})
        rate = 24000
        frames = b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
            for i in range(rate // 4)
        )
        with wave.open(out_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(frames)


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "ux_v3.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    monkeypatch.setenv("LLM_WARMUP", "0")
    monkeypatch.setenv("TTS_CACHE_DIR", str(tmp_path / "tts-cache"))
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("TTS_PROVIDER", raising=False)
    monkeypatch.setattr(tts, "_engine", None)
    db.init_db()
    auth.reset_rate_limits()
    yield path
    monkeypatch.setattr(tts, "_engine", None)
    auth.reset_rate_limits()


@pytest.fixture()
def mock_llm(tmp_path, monkeypatch):
    log_path = tmp_path / "mock_llm_ux3.json"
    server, base_url = mock_llm_server.start_mock_llm(
        mode="valid", log_path=str(log_path)
    )
    monkeypatch.setenv("LLM_BASE_URL", base_url)
    monkeypatch.setenv("TUTOR_MODEL", "mock-model")
    yield server
    server.shutdown()
    server.server_close()


def _register(client, email="ux3@example.com"):
    resp = client.post(
        "/api/auth/register",
        json={"nome": "Carlos", "email": email, "senha": "senha-forte-1"},
    )
    assert resp.status_code == 201
    return resp.json()


def test_tts_parallel_reply_and_speed_validation(db_file, monkeypatch):
    spy = _SpyTtsEngine()
    monkeypatch.setattr(tts, "_engine", spy)

    with TestClient(app) as client:
        _register(client)

        resp = client.post(
            "/api/tts/reply",
            json={
                "reply_en": "Hello there!",
                "explanation_pt": "Olá! Tudo certo?",
                "speed": 0.8,
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["en_audio_url"]
        assert data["pt_audio_url"]
        assert len(spy.calls) == 2
        assert {c["lang"] for c in spy.calls} == {"en", "pt"}
        assert all(c["speed"] == 0.8 for c in spy.calls)

        bad_speed = client.post(
            "/api/tts",
            json={"text": "Hi", "lang": "en", "speed": 5.0},
        )
        assert bad_speed.status_code == 400


def test_tts_omnivoice_default_speed_is_slower_for_beginners(db_file, monkeypatch):
    spy = _SpyTtsEngine()
    monkeypatch.setattr(tts, "_engine", spy)
    monkeypatch.setenv("TTS_PROVIDER", "omnivoice")

    with TestClient(app) as client:
        _register(client, email="omni-speed@example.com")

        en = client.post("/api/tts", json={"text": "Hello", "lang": "en"})
        assert en.status_code == 200, en.text
        assert spy.calls[-1]["speed"] == tts.OMNIVOICE_DEFAULT_SPEED_EN
        assert en.headers.get("X-TTS-Speed-Applied") == "1"

        pt = client.post("/api/tts", json={"text": "Olá", "lang": "pt"})
        assert pt.status_code == 200, pt.text
        assert spy.calls[-1]["speed"] == tts.OMNIVOICE_DEFAULT_SPEED_PT

        spy.calls.clear()
        reply = client.post(
            "/api/tts/reply",
            json={"reply_en": "Good morning!", "explanation_pt": "Bom dia!"},
        )
        assert reply.status_code == 200, reply.text
        by_lang = {c["lang"]: c["speed"] for c in spy.calls}
        assert by_lang["en"] == tts.OMNIVOICE_DEFAULT_SPEED_EN
        assert by_lang["pt"] == tts.OMNIVOICE_DEFAULT_SPEED_PT

        # Pedido explicito (ex.: "fala mais devagar") continua mandando.
        spy.calls.clear()
        explicit = client.post(
            "/api/tts/reply",
            json={
                "reply_en": "Good morning!",
                "explanation_pt": "Bom dia!",
                "speed": 0.75,
            },
        )
        assert explicit.status_code == 200, explicit.text
        assert all(c["speed"] == 0.75 for c in spy.calls)


@pytest.mark.parametrize("scenario_id", ["cafe", "amigos", "imigracao", "reclamacao", "medico"])
def test_new_casual_scenarios_accepted_in_chat(db_file, mock_llm, scenario_id):
    with TestClient(app) as client:
        _register(client, email=f"{scenario_id}@example.com")
        resp = client.post(
            "/api/chat",
            json={
                "mode": "guided",
                "scenario": scenario_id,
                "opening": True,
                "message_en": "",
            },
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["session_id"]


def test_vocab_quick_save_endpoint(db_file):
    with TestClient(app) as client:
        assert client.post("/api/vocab/quick-save", json={"en": "coffee"}).status_code == 401
        _register(client)

        bad = client.post("/api/vocab/quick-save", json={"en": "   "})
        assert bad.status_code == 400

        ok = client.post(
            "/api/vocab/quick-save",
            json={"en": "takeaway", "pt": "para viagem", "example_en": "One coffee takeaway, please."},
        )
        assert ok.status_code == 200, ok.text
        body = ok.json()
        assert body["saved"] is True
        assert body["vocab"]["en"] == "takeaway"

        due = client.get("/api/vocab/due").json()
        assert any(item["en"] == "takeaway" for item in due)


def test_ux_v3_static_contracts_and_no_external_urls():
    for path in STATIC_DIR.iterdir():
        if path.is_dir():
            continue
        text = path.read_text(encoding="utf-8")
        assert "http://" not in text, path.name
        assert "https://" not in text, path.name

    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert '[data-theme="dark"]' in css
    assert ".palavra-clicavel" in css
    assert ".chips-resgate" in css

    conversa = (STATIC_DIR / "conversa.html").read_text(encoding="utf-8")
    assert 'id="btn-foco-voz"' in conversa
    assert 'id="btn-foco-chat"' in conversa
    assert 'id="btn-velocidade-voz"' in conversa
    assert 'class="chip-resgate"' in conversa
    assert 'value="cafe"' in conversa

    plano = (STATIC_DIR / "plano.html").read_text(encoding="utf-8")
    assert 'data-plano-tab="hoje"' in plano
    assert 'data-plano-tab="vocab"' in plano
    assert 'id="btn-srs-ouvir"' in plano

    progresso = (STATIC_DIR / "progresso.html").read_text(encoding="utf-8")
    assert 'id="kpi-nivel"' in progresso
    assert 'id="btn-testar-voz-en"' in progresso
    assert 'id="btn-testar-voz-pt"' in progresso
    assert 'id="catalogo-vozes"' in progresso
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "renderCatalogoVozes" in app_js
    assert "data-testar-voz" in app_js
    assert "voice_style" in app_js
    assert "voice_direction" in app_js


def test_parse_tutor_payload_voice_style_allowlist():
    raw_valid = (
        '{"reply_en": "Great job!", "reply_pt": "Muito bem!", '
        '"correction": null, "new_vocab": [], "level_suggestion": "A1", '
        '"voice_style": "EXCITED"}'
    )
    parsed = tutor.parse_tutor_payload(raw_valid)
    assert parsed is not None
    assert parsed["voice_style"] == "excited"

    raw_invalid = (
        '{"reply_en": "Ok!", "reply_pt": null, '
        '"correction": null, "new_vocab": [], "level_suggestion": "A1", '
        '"voice_style": "<script>"}'
    )
    parsed_bad = tutor.parse_tutor_payload(raw_invalid)
    assert parsed_bad is not None
    assert parsed_bad["voice_style"] is None

    raw_absent = '{"reply_en": "Hi there!", "reply_pt": null, "correction": null, "new_vocab": [], "level_suggestion": "A1"}'
    parsed_min = tutor.parse_tutor_payload(raw_absent)
    assert parsed_min is not None
    assert parsed_min["voice_style"] is None


def test_parse_tutor_payload_voice_direction_allowlist():
    raw_valid = (
        '{"reply_en": "Great job! You did it. Keep going!", "reply_pt": null, '
        '"correction": null, "new_vocab": [], "level_suggestion": "A1", '
        '"voice_direction": "[Quiet, measured narration] | Pause, dry amusement | '
        'Gradually building energy"}'
    )
    parsed = tutor.parse_tutor_payload(raw_valid)
    assert parsed is not None
    assert parsed["voice_direction"] == (
        "Quiet, measured narration | Pause, dry amusement | Gradually building energy"
    )

    # Mais de 3 cues e' cortado em 3 (nunca vaza lista arbitraria).
    raw_many = (
        '{"reply_en": "Hi!", "reply_pt": null, "correction": null, '
        '"new_vocab": [], "level_suggestion": "A1", '
        '"voice_direction": "One cue | Two cue | Three cue | Four cue"}'
    )
    parsed_many = tutor.parse_tutor_payload(raw_many)
    assert parsed_many is not None
    assert parsed_many["voice_direction"] == "One cue | Two cue | Three cue"

    raw_invalid = (
        '{"reply_en": "Ok!", "reply_pt": null, "correction": null, '
        '"new_vocab": [], "level_suggestion": "A1", '
        '"voice_direction": "<script>alert(1)</script>"}'
    )
    parsed_bad = tutor.parse_tutor_payload(raw_invalid)
    assert parsed_bad is not None
    assert parsed_bad["voice_direction"] is None

    raw_absent = (
        '{"reply_en": "Hi there!", "reply_pt": null, "correction": null, '
        '"new_vocab": [], "level_suggestion": "A1"}'
    )
    parsed_min = tutor.parse_tutor_payload(raw_absent)
    assert parsed_min is not None
    assert parsed_min["voice_direction"] is None


def test_parse_tutor_payload_mood_and_gesture_allowlist():
    raw_valid = (
        '{"reply_en": "Great job!", "reply_pt": "Muito bem!", '
        '"correction": null, "new_vocab": [], "level_suggestion": "A1", '
        '"mood": "HAPPY", "gesture": "ThumbUp"}'
    )
    parsed = tutor.parse_tutor_payload(raw_valid)
    assert parsed is not None
    assert parsed["mood"] == "happy"
    assert parsed["gesture"] == "thumbup"

    raw_invalid = (
        '{"reply_en": "Ok!", "reply_pt": null, '
        '"correction": null, "new_vocab": [], "level_suggestion": "A1", '
        '"mood": "<script>", "gesture": "drop_table"}'
    )
    parsed_bad = tutor.parse_tutor_payload(raw_invalid)
    assert parsed_bad is not None
    assert parsed_bad["mood"] is None
    assert parsed_bad["gesture"] is None

    raw_absent = '{"reply_en": "Hi there!", "reply_pt": null, "correction": null, "new_vocab": [], "level_suggestion": "A1"}'
    parsed_min = tutor.parse_tutor_payload(raw_absent)
    assert parsed_min is not None
    assert parsed_min["mood"] is None
    assert parsed_min["gesture"] is None


def test_avatar3d_assets_and_static_contracts():
    conversa = (STATIC_DIR / "conversa.html").read_text(encoding="utf-8")
    assert 'id="mia-3d-stage"' in conversa
    assert 'id="btn-avatar-modo"' in conversa
    assert "/static/avatar3d/mia-bridge.mjs" in conversa
    assert "http://" not in conversa and "https://" not in conversa

    bridge = (STATIC_DIR / "avatar3d" / "mia-bridge.mjs").read_text(encoding="utf-8")
    assert '"/static/avatar3d/' not in bridge
    assert 'new URL("./model-en-mixed.bin", import.meta.url)' in bridge
    assert "http://" not in bridge and "https://" not in bridge
    assert "innerHTML" not in bridge and "outerHTML" not in bridge and "insertAdjacentHTML" not in bridge

    avatar_dir = STATIC_DIR / "avatar3d"
    for fname in (
        "talkinghead.bundle.mjs",
        "playback-worklet.js",
        "headaudio.min.mjs",
        "headworklet.min.mjs",
        "model-en-mixed.bin",
        "julia.glb",
        "vroid.glb",
        "mia-custom.glb",
        "mia-bridge.mjs",
    ):
        fpath = avatar_dir / fname
        assert fpath.is_file(), f"Arquivo 3D ausente: {fname}"
        assert fpath.stat().st_size > 0, f"Arquivo 3D vazio: {fname}"

    assert (avatar_dir / "julia.glb").read_bytes()[:4] == b"glTF"
    assert (avatar_dir / "vroid.glb").read_bytes()[:4] == b"glTF"
    assert (avatar_dir / "mia-custom.glb").read_bytes()[:4] == b"glTF"


def test_parse_tutor_payload_speech_speed_allowlist():
    raw_slow = '{"reply_en": "Sure, I will speak slower now.", "reply_pt": null, "correction": null, "new_vocab": [], "level_suggestion": "A1", "speech_speed": 0.78}'
    p_slow = tutor.parse_tutor_payload(raw_slow)
    assert p_slow is not None
    assert p_slow["speech_speed"] == 0.78

    raw_clamp_lo = '{"reply_en": "Ok.", "reply_pt": null, "correction": null, "new_vocab": [], "level_suggestion": "A1", "speech_speed": 0.55}'
    assert tutor.parse_tutor_payload(raw_clamp_lo)["speech_speed"] == 0.65

    raw_clamp_hi = '{"reply_en": "Ok.", "reply_pt": null, "correction": null, "new_vocab": [], "level_suggestion": "A1", "speech_speed": 1.8}'
    assert tutor.parse_tutor_payload(raw_clamp_hi)["speech_speed"] == 1.35

    raw_bad = '{"reply_en": "Ok.", "reply_pt": null, "correction": null, "new_vocab": [], "level_suggestion": "A1", "speech_speed": "fast"}'
    assert tutor.parse_tutor_payload(raw_bad)["speech_speed"] is None

    raw_bool = '{"reply_en": "Ok.", "reply_pt": null, "correction": null, "new_vocab": [], "level_suggestion": "A1", "speech_speed": true}'
    assert tutor.parse_tutor_payload(raw_bool)["speech_speed"] is None

    raw_absent = '{"reply_en": "Ok.", "reply_pt": null, "correction": null, "new_vocab": [], "level_suggestion": "A1"}'
    assert tutor.parse_tutor_payload(raw_absent)["speech_speed"] is None


def test_omnivoice_provider_metadata_and_routing(monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "omnivoice")
    monkeypatch.delenv("TTS_PROVIDER_EN", raising=False)
    monkeypatch.delenv("TTS_PROVIDER_PT", raising=False)
    monkeypatch.delenv("TTS_VOICE_EN", raising=False)
    monkeypatch.delenv("TTS_VOICE_PT", raising=False)

    assert tts.configured_provider() == "omnivoice"
    assert tts.is_api_provider() is False
    assert tts.audio_format_for_provider("omnivoice") == "wav"
    assert tts.voice_for_lang("en") == "mia-clone"
    assert tts.voice_for_lang("pt") == "mia-clone"
    en_ids = [vid for vid, _ in tts.voices_for_lang("en")]
    pt_ids = [vid for vid, _ in tts.voices_for_lang("pt")]
    assert "mia-clone" in en_ids and "mia-clone" in pt_ids
    assert tts.cache_key("Hi", "en", "mia-clone", speed=0.78) != tts.cache_key("Hi", "en", "mia-clone", speed=1.0)




def test_velocidade_e_nativa_na_api_sem_playbackrate_no_cliente():
    """A velocidade do TTS vem da API; o cliente nunca altera playbackRate."""
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "audio.playbackRate =" not in app_js
    assert "audioRateFallbackPorUrl" not in app_js
    assert "audioSpeedServidorPorUrl" not in app_js
    assert "var rateReproducao = 1.0;" in app_js
    bridge = (STATIC_DIR / "avatar3d" / "mia-bridge.mjs").read_text(encoding="utf-8")
    assert "src.playbackRate.value = 1.0;" in bridge
    assert "Number(playbackRate)" not in bridge
