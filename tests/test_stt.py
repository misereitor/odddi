"""Testes do Todo 6 (plano l.149-157): STT local faster-whisper.

Engine MOCKADO (sem download de modelo, sem GPU): o ffmpeg roda de
verdade (conversao/corrompido/duracao), so o faster-whisper e fake via
app.stt._engine. Cada teste usa DB temporario via DB_PATH.
"""

import glob
import io
import math
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db, stt
from app.main import app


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
        self.calls = []

    def transcribe(self, wav_path, language=None, beam_size=5):
        self.calls.append({"path": wav_path, "language": language})
        return iter(list(self._segments)), FakeInfo(self._language)


class FakeEngine:
    """Mesma superficie do LocalWhisperEngine.transcribe (dict cru)."""

    def __init__(self, transcript="Hello, how are you today?", avg_logprob=None,
                 language="en"):
        self.avg_logprob = math.log(0.9) if avg_logprob is None else avg_logprob
        self.transcript = transcript
        self.language = language
        self.calls = []
        self.model = _FakeModel(
            [FakeSegment(transcript, self.avg_logprob)], language
        )

    def transcribe(self, wav_path, language=None):
        self.calls.append({"path": wav_path, "language": language})
        return stt.LocalWhisperEngine._transcribe_once(
            self, self.model, wav_path, language
        )


def _wav_bytes(seconds=1.0, rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * int(seconds * rate))
    return buf.getvalue()


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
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


def _post_stt(client, data, filename="clip.webm", lang=None, field="file"):
    params = {"lang": lang} if lang else {}
    return client.post(
        "/api/stt", params=params,
        files={field: (filename, data, "audio/webm")},
    )


# ---------------------------------------------------------------------------
# Happy path + contrato de confianca
# ---------------------------------------------------------------------------


def test_happy_path_response_contract(logged_client, fake_engine):
    resp = _post_stt(logged_client, _wav_bytes(), lang="en")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["transcript"] == "Hello, how are you today?"
    assert body["lang_detected"] == "en"
    assert body["confidence"] == pytest.approx(0.9, abs=1e-6)
    assert 0.0 <= body["confidence"] <= 1.0
    assert body["needs_confirmation"] is False  # 0.9 >= 0.75
    assert fake_engine.calls and fake_engine.calls[0]["language"] == "en"


def test_lang_auto_passes_none_to_engine(logged_client, fake_engine):
    resp = _post_stt(logged_client, _wav_bytes())
    assert resp.status_code == 200, resp.text
    assert fake_engine.calls[0]["language"] is None


def test_low_confidence_needs_confirmation(logged_client, fake_engine):
    fake_engine.avg_logprob = math.log(0.5)
    fake_engine.model = _FakeModel(
        [FakeSegment("Hello there", math.log(0.5))], "en"
    )
    resp = _post_stt(logged_client, _wav_bytes(), lang="en")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["confidence"] == pytest.approx(0.5, abs=1e-6)
    assert body["needs_confirmation"] is True  # 0.5 < 0.75


@pytest.mark.parametrize(
    "conf,expected_flag",
    [(0.74, True), (0.76, False)],
)
def test_needs_confirmation_threshold_075(logged_client, fake_engine, conf, expected_flag):
    fake_engine.model = _FakeModel(
        [FakeSegment("Some words here", math.log(conf))], "en"
    )
    resp = _post_stt(logged_client, _wav_bytes(), lang="en")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["confidence"] == pytest.approx(conf, abs=1e-6)
    assert body["needs_confirmation"] is expected_flag


def test_confidence_clamp_unit():
    assert stt.confidence_from_avg_logprob(0.0) == pytest.approx(1.0)
    assert stt.confidence_from_avg_logprob(10.0) == 1.0  # clamp superior
    assert stt.confidence_from_avg_logprob(-100.0) == pytest.approx(0.0, abs=1e-9)
    assert stt.confidence_from_avg_logprob(math.log(0.75)) == pytest.approx(0.75)


class _BadModel:
    def transcribe(self, wav_path, language=None, beam_size=5):
        raise RuntimeError("OOM")


class _GoodModel:
    def transcribe(self, wav_path, language=None, beam_size=5):
        return iter([FakeSegment("fallback ok", math.log(0.8))]), FakeInfo("en")


def test_cuda_failure_falls_back_to_cpu(monkeypatch):
    monkeypatch.setenv("STT_DEVICE", "cuda")
    calls = []

    def fake_load(device):
        calls.append(device)
        return _BadModel() if device == "cuda" else _GoodModel()

    monkeypatch.setattr(stt, "_load_model", fake_load)
    raw = stt.LocalWhisperEngine().transcribe("x.wav", language="en")
    assert calls == ["cuda", "cpu"]
    assert raw["device"] == "cpu"
    assert raw["transcript"] == "fallback ok"


def test_all_devices_fail_raises_engine_error_not_raw(monkeypatch):
    # Regressao do QA live: falha no retry cpu NAO pode virar 500 cru.
    monkeypatch.setenv("STT_DEVICE", "cuda")
    monkeypatch.setattr(stt, "_load_model", lambda device: _BadModel())
    with pytest.raises(stt.STTEngineError):
        stt.LocalWhisperEngine().transcribe("x.wav", language="en")


def test_candidate_devices_env_cpu(monkeypatch):
    monkeypatch.setenv("STT_DEVICE", "cpu")
    assert stt._candidate_devices() == ["cpu"]
    monkeypatch.setenv("STT_DEVICE", "cuda")
    assert stt._candidate_devices() == ["cuda", "cpu"]


def test_audio_alias_field_works(logged_client, fake_engine):
    resp = _post_stt(logged_client, _wav_bytes(), field="audio")
    assert resp.status_code == 200, resp.text


# ---------------------------------------------------------------------------
# Erros: corrupcao, formato, tamanho, duracao, auth
# ---------------------------------------------------------------------------


def test_corrupted_audio_400_no_stacktrace(logged_client, fake_engine):
    resp = _post_stt(logged_client, b"this is not audio at all", filename="clip.mp3")
    assert resp.status_code == 400, resp.text
    assert "Traceback" not in resp.text
    assert fake_engine.calls == []  # nem chegou ao engine


def test_txt_renamed_400(logged_client, fake_engine):
    # bytes de wav validos, mas extensao .txt -> rejeitado antes do ffmpeg
    resp = _post_stt(logged_client, _wav_bytes(), filename="clip.txt")
    assert resp.status_code == 400, resp.text
    assert fake_engine.calls == []


def test_oversized_413(logged_client, fake_engine):
    big = b"\x00" * (stt.MAX_AUDIO_BYTES + 1)
    resp = _post_stt(logged_client, big, filename="clip.webm")
    assert resp.status_code == 413, resp.text
    assert fake_engine.calls == []


def test_unauth_401(client, fake_engine):
    resp = _post_stt(client, _wav_bytes())
    assert resp.status_code == 401, resp.text


def test_invalid_lang_422(logged_client, fake_engine):
    resp = _post_stt(logged_client, _wav_bytes(), lang="es")
    assert resp.status_code == 422, resp.text


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="sem ffmpeg")
def test_over_120s_400(logged_client, fake_engine, tmp_path):
    long_wav = tmp_path / "long.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", "sine=frequency=440:sample_rate=16000:duration=121",
         "-ac", "1", str(long_wav)],
        check=True, capture_output=True, timeout=120,
    )
    resp = _post_stt(logged_client, long_wav.read_bytes(), filename="long.wav")
    assert resp.status_code == 400, resp.text
    assert "120" in resp.text
    assert fake_engine.calls == []


def test_no_temp_leftovers(logged_client, fake_engine):
    tmpdir = tempfile.gettempdir()
    before = set(glob.glob(str(Path(tmpdir) / "stt-*")))
    assert _post_stt(logged_client, _wav_bytes()).status_code == 200
    assert _post_stt(logged_client, b"corrompido", filename="x.mp3").status_code == 400
    after = set(glob.glob(str(Path(tmpdir) / "stt-*")))
    assert after == before


# ---------------------------------------------------------------------------
# QwenASREngine + selecao de engine + parametro opcional context
# ---------------------------------------------------------------------------


def test_configured_engine_selection(monkeypatch):
    monkeypatch.delenv("STT_ENGINE", raising=False)
    assert stt.configured_engine() == "whisper"
    monkeypatch.setenv("STT_ENGINE", "whisper")
    assert stt.configured_engine() == "whisper"
    monkeypatch.setenv("STT_ENGINE", "qwen_asr")
    assert stt.configured_engine() == "qwen_asr"
    monkeypatch.setenv("STT_ENGINE", "qwen")
    assert stt.configured_engine() == "qwen_asr"


def test_qwen_engine_mock_worker_handshake_context_empty_and_restart(tmp_path):
    flag_file = tmp_path / "crashed_once.flag"
    worker = tmp_path / "mock_worker.py"
    worker.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        f"FLAG = Path({str(flag_file)!r})\n"
        "sys.stdout.write(json.dumps({'ready': True, 'device': 'cuda', 'model': 'mock-qwen'}) + '\\n')\n"
        "sys.stdout.flush()\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    if req.get('context') == 'CRASH_ONCE' and not FLAG.exists():\n"
        "        FLAG.write_text('1')\n"
        "        sys.exit(1)\n"
        "    if req.get('context') == 'EMPTY':\n"
        "        out = {'ok': True, 'transcript': '', 'lang_detected': None, 'device': 'cuda'}\n"
        "    else:\n"
        "        out = {\n"
        "            'ok': True,\n"
        "            'transcript': 'I am fine, and you? [' + req.get('context', '') + ']',\n"
        "            'lang_detected': req.get('language') or 'en',\n"
        "            'device': 'cuda',\n"
        "        }\n"
        "    sys.stdout.write(json.dumps(out) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )
    engine = stt.QwenASREngine(
        python_bin=sys.executable,
        worker_script=str(worker),
        startup_timeout=10,
        request_timeout=10,
    )
    try:
        raw = engine.transcribe("dummy.wav", language="en", context="Hello!")
        resp = stt.build_response(raw)
        assert resp["device"] == "cuda"
        assert resp["transcript"] == "I am fine, and you? [Hello!]"
        assert resp["confidence"] >= 0.75
        assert resp["needs_confirmation"] is False

        empty_raw = engine.transcribe("dummy.wav", language=None, context="EMPTY")
        empty_resp = stt.build_response(empty_raw)
        assert empty_resp["confidence"] == 0.0
        assert empty_resp["needs_confirmation"] is True

        recovered_raw = engine.transcribe("dummy.wav", language="en", context="CRASH_ONCE")
        assert recovered_raw["transcript"] == "I am fine, and you? [CRASH_ONCE]"
        assert flag_file.exists()
    finally:
        engine.close()


def test_qwen_engine_missing_worker_raises_stt_engine_error(tmp_path):
    engine = stt.QwenASREngine(
        python_bin=str(tmp_path / "missing-python"),
        worker_script=str(tmp_path / "missing-worker.py"),
    )
    with pytest.raises(stt.STTEngineError):
        engine.transcribe("dummy.wav", language="en")


class _ContextAwareFakeEngine:
    supports_context = True

    def __init__(self):
        self.calls = []

    def transcribe(self, wav_path, language=None, context=None):
        self.calls.append({"path": wav_path, "language": language, "context": context})
        return {
            "transcript": "I am fine.",
            "lang_detected": "en",
            "avg_logprob": -0.1,
            "device": "cuda",
        }


def test_endpoint_context_param_passes_when_supported_and_ignores_legacy(
    logged_client, monkeypatch
):
    ctx_engine = _ContextAwareFakeEngine()
    monkeypatch.setattr(stt, "_engine", ctx_engine)
    resp = logged_client.post(
        "/api/stt",
        params={"lang": "auto", "context": "How are you"},
        files={"file": ("clip.webm", _wav_bytes(), "audio/webm")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {
        "transcript", "lang_detected", "confidence", "needs_confirmation", "device",
    }
    assert ctx_engine.calls[0]["context"] == "How are you"

    legacy_engine = FakeEngine()
    monkeypatch.setattr(stt, "_engine", legacy_engine)
    resp2 = logged_client.post(
        "/api/stt",
        params={"lang": "auto", "context": "How are you"},
        files={"file": ("clip.webm", _wav_bytes(), "audio/webm")},
    )
    assert resp2.status_code == 200, resp2.text
    assert len(legacy_engine.calls) == 1
