"""Provedor TTS OpenRouter (Fish Audio) integrado ao caminho de voz."""

import json

import pytest

from app import tts


class _Resposta:
    def __init__(self, dados: bytes):
        self.dados = dados

    def read(self) -> bytes:
        return self.dados

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _capturar_pedido(monkeypatch):
    capturado = {}

    def urlopen_falso(req, timeout=None):
        capturado["url"] = req.full_url
        capturado["headers"] = dict(req.header_items())
        capturado["payload"] = json.loads(req.data.decode("utf-8"))
        return _Resposta(b"ID3audio")

    monkeypatch.setattr(tts.urllib.request, "urlopen", urlopen_falso)
    return capturado


def _limpar_env(monkeypatch):
    for nome in ("TTS_API_KEY", "TTS_API_BASE_URL", "OPENROUTER_TTS_MODEL",
                 "OPENROUTER_TTS_VOICE_EN", "OPENROUTER_TTS_VOICE_PT",
                 "TTS_VOICE_EN", "TTS_VOICE_PT", "TTS_API_MODEL"):
        monkeypatch.delenv(nome, raising=False)


def test_modelo_padrao_e_o_fish_audio(monkeypatch):
    _limpar_env(monkeypatch)
    assert tts._api_model_name("openrouter") == "fish-audio/s3-pro:free"
    monkeypatch.setenv("OPENROUTER_TTS_MODEL", "fish-audio/s2.1-pro-free:free")
    assert tts._api_model_name("openrouter") == "fish-audio/s2.1-pro-free:free"


def test_voz_padrao_e_default_e_env_sobrescreve(monkeypatch):
    _limpar_env(monkeypatch)
    assert tts.voice_for_lang("en", "openrouter") == "fish-default"
    assert tts.voice_for_lang("pt", "openrouter") == "fish-default"
    assert tts.voices_for_lang("en", "openrouter") == [("fish-default", "Padrão (Fish Audio)")]
    monkeypatch.setenv("OPENROUTER_TTS_VOICE_EN", "minha-voz")
    assert tts.voice_for_lang("en", "openrouter") == "minha-voz"


def test_sintese_usa_openrouter_sem_voz_padrao(monkeypatch, tmp_path):
    _limpar_env(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "chave-de-teste")
    capturado = _capturar_pedido(monkeypatch)
    saida = tmp_path / "voz.mp3"

    tts.ApiTTSEngine("openrouter").synthesize(
        "Hello!", "en", "default", str(saida), speed=1.0
    )

    assert capturado["url"] == "https://openrouter.ai/api/v1/audio/speech"
    assert capturado["payload"] == {
        "model": "fish-audio/s3-pro:free",
        "input": "Hello!",
        "response_format": "mp3",
    }
    assert "voice" not in capturado["payload"]
    assert capturado["headers"]["Authorization"] == "Bearer chave-de-teste"
    assert saida.read_bytes() == b"ID3audio"


def test_sintese_envia_voz_explicita_e_velocidade(monkeypatch, tmp_path):
    _limpar_env(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "chave-de-teste")
    capturado = _capturar_pedido(monkeypatch)

    tts.ApiTTSEngine("openrouter").synthesize(
        "Hello!", "en", "voz-explicita", str(tmp_path / "v.mp3"), speed=1.2
    )

    assert capturado["payload"]["voice"] == "voz-explicita"
    assert capturado["payload"]["speed"] == 1.2


def test_tags_posicionais_do_openrouter_usam_o_vocabulario_de_colchetes():
    texto = tts.apply_llm_voice_tags(
        "Hello there. I take a shower in the morning.",
        {"elevenlabs": [{"trecho": "I take a shower", "tag": "[slowly]"}]},
        "openrouter",
    )
    assert texto == "Hello there. [slowly] I take a shower in the morning."


def test_tag_invalida_do_openrouter_e_descartada():
    texto = tts.apply_llm_voice_tags(
        "Hello there. I take a shower.",
        {"elevenlabs": [
            {"trecho": "I take a shower", "tag": "<|prosody:speed_slow|>"},
            {"trecho": "Hello", "tag": "[slowly]"},
        ]},
        "openrouter",
    )
    assert texto == "[slowly] Hello there. I take a shower."


def test_chave_ausente_do_openrouter_falha_com_erro_claro(monkeypatch):
    _limpar_env(monkeypatch)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(tts.TTSEngineError):
        tts.ApiTTSEngine("openrouter")._resolve_api_key()


def _motores_falsos(monkeypatch, falhar_principal=True):
    chamadas = []

    class _Principal:
        def synthesize(self, text, lang, voice, out_path):
            chamadas.append(("principal", voice))
            if falhar_principal:
                raise tts.TTSEngineError("provedor principal caiu")
            with open(out_path, "wb") as fh:
                fh.write(b"audio-principal")

    class _Reserva:
        def synthesize(self, text, lang, voice, out_path):
            chamadas.append(("reserva", voice))
            with open(out_path, "wb") as fh:
                fh.write(b"audio-reserva")

    def get_engine_falso(lang, provider=None):
        return _Reserva() if provider == "openrouter" else _Principal()

    monkeypatch.setattr(tts, "get_engine", get_engine_falso)
    return chamadas


def test_fallback_sintetiza_no_openrouter_quando_o_principal_falha(monkeypatch, tmp_path):
    _limpar_env(monkeypatch)
    monkeypatch.setenv("TTS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("TTS_FALLBACK_PROVIDER", "openrouter")
    chamadas = _motores_falsos(monkeypatch)

    destino = tts.synthesize_cached("Hello!", "en", "mia-clone", provider="omnivoice")

    assert chamadas == [("principal", "mia-clone"), ("reserva", "default")]
    assert destino.read_bytes() == b"audio-reserva"


def test_sem_fallback_o_erro_do_principal_propaga(monkeypatch, tmp_path):
    _limpar_env(monkeypatch)
    monkeypatch.setenv("TTS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("TTS_FALLBACK_PROVIDER", raising=False)
    _motores_falsos(monkeypatch)

    with pytest.raises(tts.TTSEngineError):
        tts.synthesize_cached("Hello!", "en", "mia-clone", provider="omnivoice")


def test_base_url_do_openrouter_ignora_a_tts_api_base_url_generica(monkeypatch):
    _limpar_env(monkeypatch)
    monkeypatch.setenv("TTS_API_BASE_URL", "https://api.xkiro.com/v1")
    assert tts.ApiTTSEngine("openrouter")._resolve_base_url() == "https://openrouter.ai/api/v1"
