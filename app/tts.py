"""TTS dual nativo: voz EN p/ tutor, voz PT-BR p/ explicacoes (Todo 8).

Decisao completa em docs/tts-decision.md (inspecao read-only de
/opt/tts/kokoro: venv+scripts sem pesos; reuso via volume descartado;
kokoro==0.9.4 pinado na imagem, CPU-only, pesos no volume modelos_voz).

Contrato:
- 1 KModel Kokoro-82M compartilhado em CPU + 2 KPipeline: lang_code "a"
  (en-US) com voz feminina US `af_heart`, lang_code "p" (pt-br) com voz
  feminina BR `pf_dora`. Ids exatos em DEFAULT_VOICE_EN/DEFAULT_VOICE_PT
  (sobrescreviveis por TTS_VOICE_EN/TTS_VOICE_PT). Nunca voz de um idioma
  lendo o outro; sem fallback Piper (ver doc).
- POST /api/tts (auth) {text, lang:"en"|"pt"} -> wav 24 kHz
  (headers X-TTS-Voice/X-TTS-Lang). Texto vazio = 400; >1000 chars =
  400. Cache em volume por sha256(lang|voz|texto); 2a chamada igual
  reutiliza o arquivo sem regenerar. Teto de cache default 500 MB
  (TTS_CACHE_MAX_MB): limpeza dos mais antigos no startup e apos cada
  escrita nova.
- POST /api/tts/reply (auth) {reply_en, explanation_pt|null} ->
  {en_audio_url, pt_audio_url|null, tts_off, en_voice, pt_voice}.
- GET /api/tts/audio/{file} (auth) serve o wav do cache (404 se nao
  existir).
- TTS_ENABLED=0: /api/tts = 503 gracioso; /api/tts/reply = 200 com urls
  null + tts_off=true. O chat (Todo 4) nao depende daqui e segue
  funcionando. Falha de engine idem: 503 / url null, nunca 500 cru.
- Pesos SOMENTE no volume modelos_voz: HF_HOME/TTS_MODEL_DIR default
  /models/voice/hf; download so apos scripts/check-budget.sh (operador).
"""

import contextlib
import hashlib
import inspect
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.auth import get_current_user

logger = logging.getLogger(__name__)
if not logger.handlers:  # uvicorn nao expoe INFO da app por padrao
    _handler = logging.StreamHandler()
    _handler.setLevel(logging.INFO)
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)

router = APIRouter(prefix="/api", tags=["tts"])

REPO_ID = "hexgrad/Kokoro-82M"
# Ids EXATOS escolhidos (enumerados em runtime; ver docs/tts-decision.md).
DEFAULT_VOICE_EN = "af_heart"
DEFAULT_VOICE_PT = "pf_dora"

# R3: allowlist de vozes selecionaveis pelo aluno. SOMENTE ids que o
# provider (Kokoro-82M) produz de fato — enumerados em runtime na
# decisao do Todo 8 (docs/tts-decision.md secao 5/8): as 11 femininas
# US af_* do pipeline en-US e a unica feminina PT-BR pf_dora do
# pipeline pt-BR. Rotulos factuais da familia verificada no doc (af =
# feminina US, pf = feminina BR); nenhum nome/persona inventado.
VOICES_EN = [
    ("af_heart", "Inglês US, voz feminina — af_heart"),
    ("af_alloy", "Inglês US, voz feminina — af_alloy"),
    ("af_aoede", "Inglês US, voz feminina — af_aoede"),
    ("af_bella", "Inglês US, voz feminina — af_bella"),
    ("af_jessica", "Inglês US, voz feminina — af_jessica"),
    ("af_kore", "Inglês US, voz feminina — af_kore"),
    ("af_nicole", "Inglês US, voz feminina — af_nicole"),
    ("af_nova", "Inglês US, voz feminina — af_nova"),
    ("af_river", "Inglês US, voz feminina — af_river"),
    ("af_sarah", "Inglês US, voz feminina — af_sarah"),
    ("af_sky", "Inglês US, voz feminina — af_sky"),
]
VOICES_PT = [
    ("pf_dora", "Português do Brasil, voz feminina — pf_dora"),
]
VOICE_IDS_EN = {vid for vid, _rotulo in VOICES_EN}
VOICE_IDS_PT = {vid for vid, _rotulo in VOICES_PT}

# Catálogo de vozes não-VIP verificadas para xkiro-voice e OpenAI TTS.
XKIRO_DEFAULT_VOICE_EN = "american-female"
XKIRO_DEFAULT_VOICE_PT = "robust-male-portuguese"
XKIRO_VOICES_EN = [
    ("american-female", "Inglês US, voz feminina — american-female"),
    ("british-female", "Inglês UK, voz feminina — british-female"),
    ("charming-female", "Inglês, voz feminina acolhedora — charming-female"),
    ("calm-girl", "Inglês, voz feminina calma — calm-girl"),
    ("american-male", "Inglês US, voz masculina — american-male"),
    ("british-male", "Inglês UK, voz masculina — british-male"),
]
XKIRO_VOICES_PT = [
    ("robust-male-portuguese", "Português, voz masculina — robust-male-portuguese"),
    ("mexican-female", "Latina/Multilíngue, voz feminina — mexican-female"),
    ("american-female", "Inglês/Multilíngue, voz feminina — american-female"),
]

OPENAI_DEFAULT_VOICE_EN = "nova"
OPENAI_DEFAULT_VOICE_PT = "nova"
OPENAI_VOICES_EN = [
    ("nova", "Inglês, voz feminina — nova"),
    ("alloy", "Inglês, voz neutra — alloy"),
    ("echo", "Inglês, voz masculina — echo"),
    ("shimmer", "Inglês, voz feminina suave — shimmer"),
    ("onyx", "Inglês, voz masculina grave — onyx"),
]
OPENAI_VOICES_PT = [
    ("nova", "Português, voz feminina — nova"),
    ("alloy", "Português, voz neutra — alloy"),
    ("shimmer", "Português, voz feminina suave — shimmer"),
]

VOICES_DIR = Path(__file__).resolve().parent.parent / "voices"
OMNIVOICE_DEFAULT_MODEL = "k2-fsa/OmniVoice"
OMNIVOICE_DEFAULT_STEPS = 16
OMNIVOICE_DEFAULT_PROMPT_PATH = str(VOICES_DIR / "mia_clone.pt")
OMNIVOICE_DEFAULT_REF_AUDIO = str(VOICES_DIR / "mia_ref_pt.wav")
OMNIVOICE_DEFAULT_VOICE_EN = "mia-clone"
OMNIVOICE_DEFAULT_VOICE_PT = "mia-clone"
# Ritmo padrao mais lento para iniciantes (speed nativo do OmniVoice:
# <1.0 deixa a fala mais devagar). Sobrescrevivel por TTS_DEFAULT_SPEED_EN/PT
# ou OMNIVOICE_DEFAULT_SPEED_EN/PT.
OMNIVOICE_DEFAULT_SPEED_EN = 1.0
OMNIVOICE_DEFAULT_SPEED_PT = 1.0
OMNIVOICE_VOICES_EN = [
    ("mia-clone", "Mia (voz clonada bilíngue) — mia-clone"),
    ("mia-us-female", "Inglês US, voz feminina — mia-us-female"),
    ("mia-uk-female", "Inglês UK, voz feminina — mia-uk-female"),
    ("mia-us-male", "Inglês US, voz masculina — mia-us-male"),
]
OMNIVOICE_VOICES_PT = [
    ("mia-clone", "Mia (voz clonada brasileira) — mia-clone"),
    ("mia-pt-female", "Português, voz feminina — mia-pt-female"),
    ("mia-pt-male", "Português, voz masculina — mia-pt-male"),
]
OMNIVOICE_DESIGN_INSTRUCTS = {
    "mia-us-female": "female, young adult, american accent",
    "mia-uk-female": "female, young adult, british accent",
    "mia-us-male": "male, young adult, american accent",
    "mia-pt-female": "female, young adult, portuguese accent",
    "mia-pt-male": "male, young adult, portuguese accent",
}
_OMNIVOICE_LOCAL_VOICE_IDS = {
    vid for vid, _rotulo in (OMNIVOICE_VOICES_EN + OMNIVOICE_VOICES_PT)
}

# Boson / Higgs TTS (API cloud). Mantemos apenas as 7 vozes brasileiras
# selecionadas para o sistema; nunca logar/armazenar a API key.
BOSON_DEFAULT_MODEL = "higgs-tts-3.1"
BOSON_DEFAULT_BASE_URL = "https://api.boson.ai/v1"
BOSON_DEFAULT_VOICE_EN = "alex"
BOSON_DEFAULT_VOICE_PT = "alex"
BOSON_VOICE_CATALOG = [
    ("alex", "Alex", "feminina", "Português do Brasil", "Feminina, jovem e expressiva — voz brasileira natural.", True),
    ("becky", "Becky", "feminina", "Português do Brasil", "Feminina, calorosa e amigável — voz brasileira natural.", True),
    ("celine", "Celine", "feminina", "Português do Brasil", "Feminina, composta e envolvente — voz brasileira natural.", True),
    ("claire", "Claire", "feminina", "Português do Brasil", "Feminina, clara e natural — voz brasileira.", True),
    ("lindsey", "Lindsey", "feminina", "Português do Brasil", "Feminina, brilhante e animada — voz brasileira natural.", True),
    ("mary", "Mary", "feminina", "Português do Brasil", "Feminina, suave e acolhedora — voz brasileira natural.", True),
    ("thai", "Thai", "feminina", "Português do Brasil", "Voz brasileira natural para conversação e ensino.", True),
]
_BOSON_CATALOG_BY_ID = {row[0]: row for row in BOSON_VOICE_CATALOG}


def _boson_label(row, lang: str) -> str:
    vid, nome, genero, _sotaque, _desc, _rec = row
    idioma = "voz brasileira" if lang == "en" else "Português do Brasil"
    return f"{nome} ({vid}) — {genero}, {idioma}"


BOSON_VOICES_EN = [(row[0], _boson_label(row, "en")) for row in BOSON_VOICE_CATALOG]
BOSON_VOICES_PT = [(row[0], _boson_label(row, "pt")) for row in BOSON_VOICE_CATALOG]
BOSON_VOICE_IDS = {row[0] for row in BOSON_VOICE_CATALOG}

# ElevenLabs (TTS neural via API). Chave SEMPRE em ELEVENLABS_API_KEY
# (nunca no browser/codigo). eleven_v4 (default) suporta audio tags ricas em
# linguagem natural entre colchetes (entrega, emocao e ritmo/pacing gerados
# NATIVAMENTE na API); nesse modelo nao existe slider nativo de speed, entao
# a velocidade vira instrucao de pacing na propria audio tag (nunca
# playbackRate no cliente). Modelos v2/flash/turbo usam voice_settings.speed
# nativo 0.7..1.2 (via ELEVENLABS_MODEL) e nao recebem audio tags.
ELEVENLABS_DEFAULT_MODEL = "eleven_v4"
ELEVENLABS_DEFAULT_BASE_URL = "https://api.elevenlabs.io/v1"
# IDs disponiveis na conta ElevenLabs (vozes premade; todas falam EN/PT-BR
# pelo modelo multilingual). Os IDs antigos de biblioteca (Rachel/Charlotte)
# retornam 402 paid_plan_required em contas free.
ELEVENLABS_DEFAULT_VOICE_EN = "EXAVITQu4vr4xnSDxMaL"  # Sarah (US, female, warm)
ELEVENLABS_DEFAULT_VOICE_PT = "EXAVITQu4vr4xnSDxMaL"  # Sarah (multilingual)

# Catalogo rico: (voice_id, nome, genero, sotaque EN, descricao curta, recomendada)
ELEVENLABS_VOICE_CATALOG = [
    ("EXAVITQu4vr4xnSDxMaL", "Sarah", "feminina", "Inglês EUA", "Madura, tranquilizadora e confiante — ótima para ensinar.", True),
    ("Xb7hH8MSUJpSbSDYk0k2", "Alice", "feminina", "Inglês Reino Unido", "Clara e envolvente, educadora com sotaque britânico.", True),
    ("cgSgspJ2msm6clMCkdW9", "Jessica", "feminina", "Inglês EUA", "Brincalhona, brilhante e calorosa.", True),
    ("pFZP5JQG7iQjIQuC4Bku", "Lily", "feminina", "Inglês Reino Unido", "Atriz de voz britânica, suave e clara.", True),
    ("hpp4J3VqNfWAUOO0d1Us", "Bella", "feminina", "Inglês EUA", "Profissional, alegre e calorosa.", True),
    ("FGY2WhTYpPnrIDTdsKH5", "Laura", "feminina", "Inglês EUA", "Entusiasmada, energética e com atitude peculiar.", False),
    ("XrExE9yKIg1WjnnlVkGX", "Matilda", "feminina", "Inglês EUA", "Profissional, conhecida e clara.", False),
    ("SAz9YHcvj6GT2YYXdXww", "River", "neutra", "Inglês EUA", "Calma, neutra e informativa.", False),
    ("JBFqnCBsd6RMkjVDRZzb", "George", "masculina", "Inglês Reino Unido", "Narrador caloroso e cativante.", False),
    ("CwhRBWXzGAHq8TQ4Fs17", "Roger", "masculina", "Inglês EUA", "Relaxada, casual e ressonante.", False),
    ("IKne3meq5aSn9XLyUdCD", "Charlie", "masculina", "Inglês Austrália", "Profunda, confiante e energética.", False),
    ("N2lVS1w4EtoT3dr4eOWO", "Callum", "masculina", "Inglês EUA", "Rouca e brincalhona.", False),
    ("bIHbv24MWmeRgasZH58o", "Will", "masculina", "Inglês EUA", "Relaxada e otimista.", False),
    ("cjVigY5qzO86Huf0OWal", "Eric", "masculina", "Inglês EUA", "Suave e confiável.", False),
    ("iP95p4xoKVk53GoZ742B", "Chris", "masculina", "Inglês EUA", "Charmosa e pé no chão.", False),
    ("nPczCjzI2devNBz1zQrb", "Brian", "masculina", "Inglês EUA", "Profunda, ressonante e acolhedora.", False),
    ("onwK4e9ZLuTAKqWW03F9", "Daniel", "masculina", "Inglês Reino Unido", "Locutor firme e profissional.", False),
    ("TX3LPaxmHKxFdv7VOQHJ", "Liam", "masculina", "Inglês EUA", "Jovem, energética e calorosa.", False),
    ("pNInz6obpgDQGcFmaJgB", "Adam", "masculina", "Inglês EUA", "Firme e dominante.", False),
    ("pqHfZKP75CvOlQylNhV4", "Bill", "masculina", "Inglês EUA", "Sábia, madura e equilibrada.", False),
    ("SOYHLrjzK2X1ezoPC6cr", "Harry", "masculina", "Inglês EUA", "Intensa, para personagens.", False),
]
_ELEVENLABS_CATALOG_BY_ID = {row[0]: row for row in ELEVENLABS_VOICE_CATALOG}


def _elevenlabs_label(row, lang: str) -> str:
    vid, nome, genero, sotaque, _desc, _rec = row
    idioma = sotaque if lang == "en" else "multilíngue PT-BR"
    return f"{nome} — {genero}, {idioma}"


ELEVENLABS_VOICES_EN = [
    (row[0], _elevenlabs_label(row, "en")) for row in ELEVENLABS_VOICE_CATALOG
]
ELEVENLABS_VOICES_PT = [
    (row[0], _elevenlabs_label(row, "pt")) for row in ELEVENLABS_VOICE_CATALOG
]
ELEVENLABS_VOICE_IDS = {row[0] for row in ELEVENLABS_VOICE_CATALOG} | {
    ELEVENLABS_DEFAULT_VOICE_EN,
    ELEVENLABS_DEFAULT_VOICE_PT,
}

# Estilos vocais escolhidos pelo LLM para o ElevenLabs v3/v4 (audio tags).
ELEVENLABS_VOICE_STYLES = (
    "neutral",
    "warm",
    "encouraging",
    "excited",
    "curious",
    "gentle",
    "calm",
    "playful",
)
ELEVENLABS_MOOD_TO_STYLE = {
    "happy": "warm",
    "love": "encouraging",
    "sad": "gentle",
    "neutral": "neutral",
}
# Audio tags ricas do ElevenLabs v3/v4: instrucoes em linguagem natural
# (sem colchetes aqui; os colchetes entram so no texto enviado a API).
ELEVENLABS_STYLE_CUES = {
    "neutral": "Clear, calm teaching tone",
    "warm": "Warm, friendly teacher, conversational pace",
    "encouraging": "Warm, encouraging and proud, upbeat",
    "excited": "Excited, bright, energetic celebration",
    "curious": "Curious, lightly rising tone",
    "gentle": "Gentle, reassuring, patient teacher",
    "calm": "Quiet, measured narration",
    "playful": "Playful, light, with dry amusement",
}
# Compatibilidade com o nome antigo (valor agora em linguagem natural).
_ELEVENLABS_STYLE_TAGS = ELEVENLABS_STYLE_CUES

# Audio tags nativas do Higgs TTS 3 (Boson): sintaxe <|category:tag|>.
BOSON_STYLE_TAGS = {
    "neutral": "",
    "warm": "<|emotion:affection|>",
    "encouraging": "<|emotion:enthusiasm|><|prosody:expressive_high|>",
    "excited": "<|emotion:elation|><|prosody:expressive_high|>",
    "curious": "<|emotion:contemplation|>",
    "gentle": "<|emotion:contentment|><|prosody:expressive_low|>",
    "calm": "<|prosody:expressive_low|>",
    "playful": "<|emotion:amusement|><|prosody:expressive_high|>",
}
_ELEVENLABS_DIRECTION_CUES_MAX = 3
_ELEVENLABS_DIRECTION_CUE_MAX_CHARS = 80
_ELEVENLABS_DIRECTION_MAX_CHARS = 300
_ELEVENLABS_CUE_ALLOWED_RE = re.compile(
    r"^[\w\s,.'’\-!?À-ÖØ-öø-ÿ]+$", re.UNICODE
)
_ELEVENLABS_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")

SAMPLE_RATE = 24000
MAX_TEXT_CHARS = 1000
DEFAULT_CACHE_DIR = "/models/voice/tts-cache"
DEFAULT_MODEL_DIR = "/models/voice/hf"  # volume modelos_voz:/models/voice
DEFAULT_CACHE_MAX_MB = 500
TTS_API_TIMEOUT_SECONDS = 30
_DISABLED_VALUES = {"0", "false", "no", "off"}
_TTS_PROVIDERS = {"kokoro", "omnivoice", "xkiro", "openai", "api", "elevenlabs", "boson", "openrouter"}
_SPEED_AWARE_PROVIDERS = {"omnivoice", "xkiro", "openai", "api", "elevenlabs", "boson", "openrouter"}
_KEPT_PROVIDERS = ("elevenlabs", "boson", "omnivoice", "openrouter")
OPENROUTER_DEFAULT_VOICE = "fish-default"
_ALLOWED_AUDIO_EXTS = {".wav", ".mp3"}


class TTSEngineError(Exception):
    """Engine indisponivel/falha de sintese -> rota responde 503 gracioso."""


def is_enabled() -> bool:
    """TTS_ENABLED: default ligado; so 0/false/no/off (case-insens.) desliga."""
    raw = (os.environ.get("TTS_ENABLED") or "1").strip().lower()
    return raw not in _DISABLED_VALUES


def configured_provider() -> str:
    """Provedor TTS ativo: kokoro (default) | xkiro | openai | api."""
    raw = (os.environ.get("TTS_PROVIDER") or "kokoro").strip().lower()
    if raw == "openai_compat":
        raw = "api"
    return raw if raw in _TTS_PROVIDERS else "kokoro"


def provider_for_lang(lang: str | None = None) -> str:
    """Provedor TTS efetivo para o idioma (`TTS_PROVIDER_EN`/`TTS_PROVIDER_PT` > `TTS_PROVIDER`)."""
    if lang in ("en", "pt"):
        env_name = "TTS_PROVIDER_EN" if lang == "en" else "TTS_PROVIDER_PT"
        raw = (os.environ.get(env_name) or "").strip().lower()
        if raw == "openai_compat":
            raw = "api"
        if raw in _TTS_PROVIDERS:
            return raw
    return configured_provider()


def provider_for_voice(voice: str | None, lang: str | None = None) -> str | None:
    """Provedor dono da voz explicita (Boson/ElevenLabs/OmniVoice) ou None."""
    vid = str(voice).strip() if voice is not None else ""
    if not vid:
        return None
    if vid in BOSON_VOICE_IDS:
        return "boson"
    if vid in ELEVENLABS_VOICE_IDS:
        return "elevenlabs"
    if vid in _OMNIVOICE_LOCAL_VOICE_IDS:
        return "omnivoice"
    if vid == OPENROUTER_DEFAULT_VOICE:
        return "openrouter"
    return None


def effective_provider_for_voice(lang: str, voice: str | None) -> str:
    """Provedor usado para sintetizar a voz escolhida (fallback do ambiente)."""
    return provider_for_voice(voice, lang) or provider_for_lang(lang)


def is_api_provider() -> bool:
    """True quando TTS usa API externa em vez de motor local (Kokoro/OmniVoice)."""
    return configured_provider() not in ("kokoro", "omnivoice")


def omnivoice_steps() -> int:
    raw = (os.environ.get("OMNIVOICE_STEPS") or "").strip()
    try:
        steps = int(raw) if raw else OMNIVOICE_DEFAULT_STEPS
    except ValueError:
        steps = OMNIVOICE_DEFAULT_STEPS
    return max(8, min(64, steps))


def audio_format_for_provider(provider: str | None = None) -> str:
    """Formato de saída do áudio para o provedor ativo ('wav' ou 'mp3')."""
    prov = provider or configured_provider()
    if prov in ("kokoro", "omnivoice"):
        return "wav"
    if prov == "boson":
        fmt = (os.environ.get("BOSON_OUTPUT_FORMAT") or "mp3").strip().lower()
        return fmt if fmt in ("mp3", "wav") else "mp3"
    if prov in ("xkiro", "elevenlabs"):
        return "mp3"
    fmt = (os.environ.get("TTS_API_FORMAT") or "mp3").strip().lower()
    return fmt if fmt in ("mp3", "wav") else "mp3"


def media_type_for_ext(ext: str) -> str:
    return "audio/mpeg" if ext.lower() == ".mp3" else "audio/wav"


def cache_dir() -> Path:
    return Path(os.environ.get("TTS_CACHE_DIR") or DEFAULT_CACHE_DIR)


def model_dir() -> str:
    return os.environ.get("TTS_MODEL_DIR") or DEFAULT_MODEL_DIR


def voices_for_lang(lang: str, provider: str | None = None) -> list[tuple[str, str]]:
    """Lista [(id, label)] para o idioma e provedor."""
    if lang not in ("en", "pt"):
        raise ValueError(f"lang inválido p/ TTS: {lang!r} (use en|pt)")
    prov = provider or provider_for_lang(lang)
    if prov == "openrouter":
        return [(OPENROUTER_DEFAULT_VOICE, "Padrão (Fish Audio)")]
    if lang == "en":
        if prov == "boson":
            return list(BOSON_VOICES_EN)
        if prov == "omnivoice":
            return list(OMNIVOICE_VOICES_EN)
        if prov == "xkiro":
            return list(XKIRO_VOICES_EN)
        if prov == "elevenlabs":
            return list(ELEVENLABS_VOICES_EN)
        if prov in ("openai", "api"):
            return list(OPENAI_VOICES_EN)
        return list(VOICES_EN)
    if prov == "boson":
        return list(BOSON_VOICES_PT)
    if prov == "omnivoice":
        return list(OMNIVOICE_VOICES_PT)
    if prov == "xkiro":
        return list(XKIRO_VOICES_PT)
    if prov == "elevenlabs":
        return list(ELEVENLABS_VOICES_PT)
    if prov in ("openai", "api"):
        return list(OPENAI_VOICES_PT)
    return list(VOICES_PT)


def voice_for_lang(lang: str, provider: str | None = None) -> str:
    """Id exato da voz do idioma (env sobrescreve o default do provedor)."""
    if lang not in ("en", "pt"):
        raise ValueError(f"lang inválido p/ TTS: {lang!r} (use en|pt)")
    prov = provider or provider_for_lang(lang)
    if prov == "openrouter":
        return (os.environ.get(f"OPENROUTER_TTS_VOICE_{lang.upper()}") or OPENROUTER_DEFAULT_VOICE).strip()
    if lang == "en":
        if prov == "elevenlabs":
            env_v = (os.environ.get("ELEVENLABS_VOICE_EN") or "").strip()
            if not env_v:
                tts_v = (os.environ.get("TTS_VOICE_EN") or "").strip()
                if tts_v and tts_v not in _OMNIVOICE_LOCAL_VOICE_IDS:
                    env_v = tts_v
            return env_v or ELEVENLABS_DEFAULT_VOICE_EN
        if prov == "boson":
            env_v = (os.environ.get("BOSON_VOICE_EN") or "").strip()
            return env_v or BOSON_DEFAULT_VOICE_EN
        env_v = (os.environ.get("TTS_VOICE_EN") or "").strip()
        if env_v:
            return env_v
        if prov == "omnivoice":
            return OMNIVOICE_DEFAULT_VOICE_EN
        if prov == "xkiro":
            return XKIRO_DEFAULT_VOICE_EN
        if prov in ("openai", "api"):
            return OPENAI_DEFAULT_VOICE_EN
        return DEFAULT_VOICE_EN
    if prov == "elevenlabs":
        env_v = (os.environ.get("ELEVENLABS_VOICE_PT") or "").strip()
        if not env_v:
            tts_v = (os.environ.get("TTS_VOICE_PT") or "").strip()
            if tts_v and tts_v not in _OMNIVOICE_LOCAL_VOICE_IDS:
                env_v = tts_v
        return env_v or ELEVENLABS_DEFAULT_VOICE_PT
    if prov == "boson":
        env_v = (os.environ.get("BOSON_VOICE_PT") or "").strip()
        return env_v or BOSON_DEFAULT_VOICE_PT
    env_v = (os.environ.get("TTS_VOICE_PT") or "").strip()
    if env_v:
        return env_v
    if prov == "omnivoice":
        return OMNIVOICE_DEFAULT_VOICE_PT
    if prov == "xkiro":
        return XKIRO_DEFAULT_VOICE_PT
    if prov in ("openai", "api"):
        return OPENAI_DEFAULT_VOICE_PT
    return DEFAULT_VOICE_PT


def _provider_voice_ids(lang: str, prov: str) -> set:
    ids = {vid for vid, _rotulo in voices_for_lang(lang, provider=prov)}
    ids.add(voice_for_lang(lang, provider=prov))
    return ids


def valid_voice_ids(lang: str) -> set:
    """Allowlist selecionavel do idioma para o provedor ativo/catalogo."""
    if configured_provider() in _KEPT_PROVIDERS:
        ids: set = set()
        for prov in _KEPT_PROVIDERS:
            ids |= _provider_voice_ids(lang, prov)
        return ids
    ids = {vid for vid, _rotulo in voices_for_lang(lang)}
    # Inclui a voz configurada explicitamente via env caso o operador use outro ID do catálogo.
    ids.add(voice_for_lang(lang))
    return ids


def validate_explicit_voice(lang: str, voice) -> str | None:
    """Valida voz EXPLICITA do payload: fora da allowlist = 400 PT.

    None/vazia = None (sem override). Nunca cai silenciosamente para
    outra voz: o aluno pediu aquela id e ela precisa ser entregavel."""
    if voice is None or not str(voice).strip():
        return None
    escolhida = str(voice).strip()
    if escolhida not in valid_voice_ids(lang):
        idioma = "inglês" if lang == "en" else "português"
        raise HTTPException(
            status_code=400,
            detail=(
                f"Voz '{escolhida}' não está disponível para {idioma}. "
                "Escolha uma voz da lista de vozes disponíveis."
            ),
        )
    return escolhida


def _prefs_voice_valid(lang: str, voice) -> str | None:
    """Voz salva nas prefs so vale se estiver na allowlist atual."""
    if voice and str(voice).strip() in valid_voice_ids(lang):
        return str(voice).strip()
    return None


def resolve_voice(lang: str, explicit, user_id=None) -> str:
    """Ordem R3: voz explicita (validada) > prefs do aluno (se valida)
    > default/env atual (voice_for_lang)."""
    escolhida = validate_explicit_voice(lang, explicit)
    if escolhida:
        return escolhida
    if user_id is not None:
        try:
            from app import db as _db

            prefs = _db.get_user_prefs(user_id)
        except Exception:  # prefs indisponiveis nunca quebram o audio
            prefs = None
        if prefs is not None:
            salva = _prefs_voice_valid(lang, dict(prefs).get(f"voice_{lang}"))
            if salva:
                return salva
    return voice_for_lang(lang)


def cache_max_bytes() -> int:
    raw = (os.environ.get("TTS_CACHE_MAX_MB") or "").strip()
    try:
        mb = int(raw) if raw else DEFAULT_CACHE_MAX_MB
    except ValueError:
        mb = DEFAULT_CACHE_MAX_MB
    return max(0, mb) * 1024 * 1024


def _api_model_name(provider: str | None = None) -> str:
    prov = provider or configured_provider()
    if prov == "elevenlabs":
        return (os.environ.get("ELEVENLABS_MODEL") or ELEVENLABS_DEFAULT_MODEL).strip()
    if prov == "boson":
        return (os.environ.get("BOSON_MODEL") or BOSON_DEFAULT_MODEL).strip()
    if prov == "openrouter":
        return (os.environ.get("OPENROUTER_TTS_MODEL") or "fish-audio/s3-pro:free").strip()
    env_m = (os.environ.get("TTS_API_MODEL") or "").strip()
    if env_m:
        return env_m
    if prov == "xkiro":
        return "xkiro-voice"
    return "gpt-4o-mini-tts"


def elevenlabs_model_supports_tags(model: str | None = None) -> bool:
    """Audio tags (emocoes/entrega) sao suportados no Eleven v3 e v4."""
    mid = (model or _api_model_name("elevenlabs")).strip().lower()
    return mid == "eleven_v3" or mid.startswith("eleven_v4")


def elevenlabs_model_supports_native_speed(model: str | None = None) -> bool:
    """v2/flash/turbo tem speed nativo na API; v3/v4 nao tem slider de speed."""
    return not elevenlabs_model_supports_tags(model)


def _speed_applied_for_lang(lang: str, provider: str | None = None) -> bool:
    """True quando o speed e' aplicado no engine/API (nunca playbackRate)."""
    prov = provider or provider_for_lang(lang)
    if prov == "elevenlabs":
        return True
    return prov in _SPEED_AWARE_PROVIDERS


def resolve_voice_style(voice_style: str | None = None, mood: str | None = None) -> str:
    """Normaliza estilo vocal do LLM; cai no tom do mood se ausente/invalido."""
    estilo = (voice_style or "").strip().lower()
    if estilo in ELEVENLABS_VOICE_STYLES:
        return estilo
    humor = (mood or "").strip().lower()
    if humor in ELEVENLABS_MOOD_TO_STYLE:
        return ELEVENLABS_MOOD_TO_STYLE[humor]
    return "neutral"


def sanitize_voice_direction(value) -> str | None:
    """Sanitiza direcao vocal rica do LLM (1-3 cues em linguagem natural).

    O LLM devolve `voice_direction` como meta-dado (ex.: "Quiet, measured
    narration | Pause, dry amusement | Gradually building energy"). Aqui
    removemos colchetes/aspas externos perigosos e aceitamos apenas cues
    seguros; o backend os transforma em `[cue]` somente no texto enviado a
    API ElevenLabs v3/v4, nunca no chat.
    """
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw or len(raw) > _ELEVENLABS_DIRECTION_MAX_CHARS:
        return None
    parts = re.split(r"[|\n\r]+", raw)
    cues: list[str] = []
    seen: set[str] = set()
    for part in parts:
        cue = part.strip()
        # Remove colchetes externos (ex.: "[Quiet, measured narration]").
        while len(cue) >= 2 and cue[0] == "[" and cue[-1] == "]":
            cue = cue[1:-1].strip()
        cue = re.sub(r"\s+", " ", cue).strip()
        if not cue or len(cue) > _ELEVENLABS_DIRECTION_CUE_MAX_CHARS:
            continue
        if any(ch in cue for ch in "[]{}<>\"'`;:"):
            continue
        if not _ELEVENLABS_CUE_ALLOWED_RE.match(cue):
            continue
        chave = cue.lower()
        if chave in seen:
            continue
        seen.add(chave)
        cues.append(cue)
        if len(cues) >= _ELEVENLABS_DIRECTION_CUES_MAX:
            break
    if not cues:
        return None
    return " | ".join(cues)


def _elevenlabs_pace_cue(speed: float) -> str:
    """Converte speed (0.5..2.0) em instrucao natural de ritmo p/ v3/v4."""
    try:
        sp = float(speed)
    except (TypeError, ValueError):
        return ""
    if sp <= 0.72:
        return "Very slow, deliberate, drawn-out pace"
    if sp <= 0.86:
        return "Slow, clear, measured pace"
    if sp >= 1.28:
        return "Very fast, brisk, energetic pace"
    if sp >= 1.14:
        return "Quick, lively, upbeat pace"
    return ""


def _elevenlabs_cues(
    voice_style: str | None,
    mood: str | None,
    voice_direction: str | None,
    speed: float,
) -> list[str]:
    direcao = sanitize_voice_direction(voice_direction)
    if direcao:
        cues = [parte.strip() for parte in direcao.split(" | ") if parte.strip()]
    else:
        estilo = resolve_voice_style(voice_style, mood)
        base = ELEVENLABS_STYLE_CUES.get(estilo, "")
        cues = [base] if base else []
    pace = _elevenlabs_pace_cue(speed)
    if pace:
        if not cues:
            cues = [pace]
        else:
            cues = [
                c if pace.lower() in c.lower() else f"{c}, {pace}"
                for c in cues
            ]
    return cues[: _ELEVENLABS_DIRECTION_CUES_MAX]


def _apply_elevenlabs_audio_tags(text: str, cues: list[str]) -> str:
    """Insere `[cue]` no inicio de 1+ frases, preservando o texto visivel."""
    corpo = (text or "").strip()
    if not corpo or not cues:
        return corpo
    unidades = [u for u in _ELEVENLABS_SENTENCE_SPLIT_RE.split(corpo) if u]
    if len(unidades) <= 1:
        tags = " ".join(f"[{cue}]" for cue in cues)
        return f"{tags} {corpo}"
    n = len(unidades)
    k = len(cues)
    posicoes: dict[int, list[str]] = {}
    for i, cue in enumerate(cues):
        if k == 1:
            pos = 0
        else:
            pos = int(round(i * (n - 1) / (k - 1)))
        pos = max(0, min(n - 1, pos))
        posicoes.setdefault(pos, []).append(cue)
    partes: list[str] = []
    for idx, unidade in enumerate(unidades):
        if idx in posicoes:
            tags = " ".join(f"[{cue}]" for cue in posicoes[idx])
            partes.append(f"{tags} {unidade}")
        else:
            partes.append(unidade)
    return " ".join(partes)


# Boson: quando o LLM nao mandou um estilo explicito, o humor manda a
# emocao mais fiel do vocabulario documentado. `sad` virava `gentle`
# (contentment) pelo mapeamento do ElevenLabs; aqui a tristeza e' tristeza.
_BOSON_MOOD_TAGS = {
    "sad": "<|emotion:sadness|><|prosody:expressive_low|>",
}


def _boson_tags_for_style(voice_style, mood, speed: float = 1.0) -> str:
    estilo = resolve_voice_style(voice_style, mood)
    humor = (mood or "").strip().lower()
    estilo_explicito = (voice_style or "").strip().lower() in ELEVENLABS_VOICE_STYLES
    if not estilo_explicito and humor in _BOSON_MOOD_TAGS:
        tags = _BOSON_MOOD_TAGS[humor]
    else:
        tags = BOSON_STYLE_TAGS.get(estilo, "")
    sp = float(speed or 1.0)
    if sp <= 0.85:
        tags += "<|prosody:speed_slow|>"
    elif sp >= 1.15:
        tags += "<|prosody:speed_fast|>"
    return tags


def _apply_boson_audio_tags(text: str, tags: str) -> str:
    if not tags:
        return text
    unidades = [u for u in _ELEVENLABS_SENTENCE_SPLIT_RE.split(text) if u]
    if len(unidades) <= 1:
        return f"{tags} {text}"
    return " ".join(f"{tags} {u}" for u in unidades)


# Tags posicionais aceitas do LLM. Boson (Higgs) so aceita o vocabulario
# documentado — uma tag inventada derruba a requisicao inteira (400), entao
# a allowlist e' fechada de proposito.
BOSON_POSITIONAL_TAGS = {
    "<|prosody:speed_very_slow|>",
    "<|prosody:speed_slow|>",
    "<|prosody:speed_fast|>",
    "<|prosody:speed_very_fast|>",
    "<|prosody:pitch_low|>",
    "<|prosody:pitch_high|>",
    "<|prosody:pause|>",
    "<|prosody:long_pause|>",
    "<|prosody:expressive_high|>",
    "<|prosody:expressive_low|>",
}
_ELEVENLABS_POSITIONAL_CUE_MAX = 40


def _indice_do_trecho(texto: str, trecho: str) -> int:
    """Indice do trecho no texto (exato; se nao, ignorando caixa)."""
    idx = texto.find(trecho)
    if idx >= 0:
        return idx
    m = re.search(re.escape(trecho), texto, re.IGNORECASE)
    return m.start() if m else -1


def _inicio_da_frase(texto: str, idx: int) -> int:
    """Inicio da frase que contem a posicao `idx`."""
    anterior = texto[:idx]
    fim = 0
    for m in _ELEVENLABS_SENTENCE_SPLIT_RE.finditer(anterior):
        fim = m.end()
    return fim


def apply_llm_voice_tags(text: str, voice_tags, provider: str | None) -> str:
    """Insere as tags posicionais do LLM no texto, so do provedor ativo.

    O LLM devolve `{provider: [{trecho, tag}]}`; cada tag entra ANTES do
    trecho pedido. Tags fora da allowlist do provedor sao descartadas:
    nunca quebram a sintese nem sao lidas em voz alta.
    """
    if not text or not isinstance(voice_tags, dict):
        return text
    prov = (provider or "").strip().lower()
    if prov == "boson":
        chave = "boson"
    elif prov.startswith("elevenlabs") or prov == "openrouter":
        chave = "elevenlabs"
    else:
        return text
    itens = voice_tags.get(chave)
    if not isinstance(itens, list):
        return text
    saida = text
    # Fish Audio aceita mais tags e no ponto exato; ElevenLabs segue com 3.
    maximo = 6 if prov == "openrouter" else 3
    for item in itens[:maximo]:
        if not isinstance(item, dict):
            continue
        trecho = item.get("trecho")
        tag = item.get("tag")
        if not isinstance(trecho, str) or not trecho.strip():
            continue
        if not isinstance(tag, str) or not tag.strip():
            continue
        trecho = trecho.strip()
        tag = tag.strip()
        idx = _indice_do_trecho(saida, trecho)
        if idx < 0:
            continue
        if chave == "boson":
            if tag not in BOSON_POSITIONAL_TAGS:
                continue
            saida = saida[:idx] + tag + " " + saida[idx:]
        else:
            m = re.match(r"^\[([^\[\]]{1,%d})\]$" % _ELEVENLABS_POSITIONAL_CUE_MAX, tag)
            if not m:
                continue
            cue = m.group(1).strip()
            if not cue or not _ELEVENLABS_CUE_ALLOWED_RE.match(cue):
                continue
            # Cues do ElevenLabs valem no inicio da frase.
            if prov == "openrouter":
                saida = saida[:idx] + f"[{cue}] " + saida[idx:]
            else:
                inicio = _inicio_da_frase(saida, idx)
                saida = saida[:inicio] + f"[{cue}] " + saida[inicio:]
    return saida


def apply_voice_style_to_text(
    text: str,
    lang: str,
    voice_style: str | None = None,
    mood: str | None = None,
    voice_direction: str | None = None,
    speed: float = 1.0,
    provider: str | None = None,
) -> str:
    """Aplica audio tags ricas (entrega + pacing) so no texto enviado a API."""
    corpo = (text or "").strip()
    if not corpo:
        return corpo
    prov = provider or provider_for_lang(lang)
    if prov == "boson":
        tags = _boson_tags_for_style(voice_style, mood, speed)
        return _apply_boson_audio_tags(corpo, tags)
    if prov != "elevenlabs":
        return corpo
    if not elevenlabs_model_supports_tags():
        return corpo
    cues = _elevenlabs_cues(voice_style, mood, voice_direction, speed)
    if not cues:
        return corpo
    return _apply_elevenlabs_audio_tags(corpo, cues)


def _elevenlabs_voice_metadata(lang: str) -> list[dict]:
    out = []
    for row in ELEVENLABS_VOICE_CATALOG:
        vid, nome, genero, sotaque, descricao, recomendada = row
        idioma = sotaque if lang == "en" else "Multilíngue (fala PT-BR)"
        out.append({
            "id": vid,
            "label": _elevenlabs_label(row, lang),
            "name": nome,
            "gender": genero,
            "accent": sotaque,
            "language_label": idioma,
            "description": descricao,
            "recommended": bool(recomendada),
            "provider": "elevenlabs",
            "provider_label": "ElevenLabs",
        })
    return out


def _boson_voice_metadata(lang: str) -> list[dict]:
    out = []
    for row in BOSON_VOICE_CATALOG:
        vid, nome, genero, sotaque, descricao, recomendada = row
        out.append({
            "id": vid,
            "label": _boson_label(row, lang),
            "name": nome,
            "gender": genero,
            "accent": sotaque,
            "language_label": "Português do Brasil",
            "description": descricao,
            "recommended": bool(recomendada),
            "provider": "boson",
            "provider_label": "Boson",
        })
    return out


def _omnivoice_voice_metadata(lang: str) -> list[dict]:
    out = []
    for vid, rotulo in voices_for_lang(lang, provider="omnivoice"):
        out.append({
            "id": vid,
            "label": rotulo,
            "name": rotulo,
            "provider": "omnivoice",
            "provider_label": "OmniVoice",
        })
    return out


def _openrouter_voice_metadata(lang: str) -> list[dict]:
    out = []
    for vid, rotulo in voices_for_lang(lang, provider="openrouter"):
        out.append({
            "id": vid,
            "label": rotulo,
            "name": rotulo,
            "provider": "openrouter",
            "provider_label": "Fish Audio",
        })
    return out


def voices_with_metadata_for_lang(lang: str) -> list[dict]:
    if configured_provider() in _KEPT_PROVIDERS:
        out: list[dict] = []
        out.extend(_elevenlabs_voice_metadata(lang))
        out.extend(_boson_voice_metadata(lang))
        out.extend(_omnivoice_voice_metadata(lang))
        out.extend(_openrouter_voice_metadata(lang))
        return out
    prov = provider_for_lang(lang)
    if prov != "elevenlabs":
        return [{"id": vid, "label": rotulo} for vid, rotulo in voices_for_lang(lang)]
    return _elevenlabs_voice_metadata(lang)


def cache_key(text: str, lang: str, voice: str, speed: float = 1.0, provider: str | None = None) -> str:
    prov = provider or effective_provider_for_voice(lang, voice)
    if prov == "kokoro":
        raw = f"{lang}|{voice}|{text}"
    elif prov == "omnivoice":
        raw = f"omnivoice|steps={omnivoice_steps()}|{lang}|{voice}|{text}"
    else:
        fmt = audio_format_for_provider(prov)
        model = _api_model_name(prov)
        raw = f"{prov}|{model}|{fmt}|{lang}|{voice}|{text}"
    if _speed_applied_for_lang(lang, provider=prov) and abs(float(speed) - 1.0) >= 0.01:
        raw += f"|s={float(speed):.2f}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return digest[:32]


def cache_path_for(text: str, lang: str, voice: str, speed: float = 1.0, provider: str | None = None) -> Path:
    prov = provider or effective_provider_for_voice(lang, voice)
    ext = "." + audio_format_for_provider(prov)
    return cache_dir() / f"{cache_key(text, lang, voice, speed=speed, provider=prov)}{ext}"


def cleanup_cache(max_bytes: int | None = None) -> int:
    """Apaga os arquivos de áudio mais antigos ate caber no teto. Best-effort: falha de
    limpeza e logada, nunca derruba o startup. Devolve qtd apagada."""
    limit = cache_max_bytes() if max_bytes is None else max_bytes
    folder = cache_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        files = [
            p for p in folder.iterdir()
            if p.is_file() and p.suffix.lower() in _ALLOWED_AUDIO_EXTS
        ]
        files.sort(key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
        removed = 0
        for path in files:
            if total <= limit:
                break
            try:
                size = path.stat().st_size
                path.unlink()
                total -= size
                removed += 1
            except OSError as exc:
                logger.warning("TTS: falha ao limpar cache (%s): %s", path, exc)
        if removed:
            logger.info(
                "TTS: limpeza do cache apagou %d arquivo(s); restam %d bytes (teto %d)",
                removed, total, limit,
            )
        return removed
    except OSError as exc:
        logger.warning("TTS: limpeza do cache falhou: %s", exc)
        return 0


def _write_wav_int16(out_path: str, samples, rate: int = SAMPLE_RATE) -> None:
    """float32 mono -> wav PCM16 24 kHz via stdlib wave com padding anti-corte."""
    import numpy as np

    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    pad_start = np.zeros(int(rate * 0.08), dtype=np.float32)
    pad_end = np.zeros(int(rate * 0.30), dtype=np.float32)
    padded = np.concatenate([pad_start, arr, pad_end])
    pcm = (np.clip(padded, -1.0, 1.0) * 32767).astype(np.int16)
    with wave.open(out_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm.tobytes())


def wav_duration_seconds(path) -> float | None:
    """Duracao em segundos de um wav (wave stdlib); None se nao der."""
    try:
        with wave.open(str(path), "rb") as wf:
            rate = wf.getframerate()
            if not rate:
                return None
            return wf.getnframes() / float(rate)
    except (wave.Error, EOFError, OSError):
        return None


class KokoroEngine:
    """Kokoro CPU: 1 KModel compartilhado + pipelines en-US/pt-BR.

    synthesize(text, lang, voice, out_path) escreve o wav em out_path.
    Carga lazy com lock: a 1a sintese baixa pesos p/ HF_HOME (volume
    modelos_voz) e monta os 2 pipelines; qualquer falha vira
    TTSEngineError (rota -> 503), nunca stacktrace p/ o cliente.
    Serializa as sintetese (pipeline/G2P nao sao thread-safe)."""

    def __init__(self):
        self._pipelines: dict[str, object] = {}
        # RLock (nao Lock): synthesize() segura o lock e _ensure_pipelines()
        # pega o MESMO lock de novo na 1a chamada — com Lock era deadlock.
        self._lock = threading.RLock()
        self.voices_available: dict[str, list] | None = None

    def _enumerate_voices(self) -> None:
        """Lista as vozes do repo no HF (best-effort, so log): confirma que
        os ids escolhidos existem nas familias af_*/pf_* do doc. Falha de
        rede (offline apos o 1o download) nao derruba a sintese."""
        try:
            from huggingface_hub import list_repo_files

            files = list_repo_files(REPO_ID, repo_type="model")
            voices = {}
            for lang, prefix in (("en", "af_"), ("pt", "pf_")):
                voices[lang] = sorted(
                    f[len("voices/"):-len(".pt")]
                    for f in files
                    if f.startswith(f"voices/{prefix}") and f.endswith(".pt")
                )
            self.voices_available = voices
            logger.info("TTS: vozes disponiveis no repo: %s", voices)
        except Exception as exc:  # offline/cache frio: segue com os ids do doc
            logger.warning("TTS: nao foi possivel enumerar vozes no HF (%s)", exc)

    def _ensure_pipelines(self) -> dict:
        if self._pipelines:
            return self._pipelines
        with self._lock:
            if self._pipelines:
                return self._pipelines
            # Pesos SOMENTE no volume: HF_HOME precisa estar setado ANTES do
            # 1o import do huggingface_hub pelos loaders do kokoro. O compose
            # fixa HF_HOME; aqui e a rede de seguranca p/ rodar fora dele.
            os.environ.setdefault("HF_HOME", model_dir())
            try:
                import torch
                from kokoro import KPipeline
                from kokoro.model import KModel

                logger.info(
                    "TTS: carregando KModel repo=%s device=cpu dir=%s (1a vez)",
                    REPO_ID, model_dir(),
                )
                model = KModel(repo_id=REPO_ID).to("cpu").eval()
                pipelines = {
                    "en": KPipeline(
                        lang_code="a", repo_id=REPO_ID, model=model, device="cpu"
                    ),
                    "pt": KPipeline(
                        lang_code="p", repo_id=REPO_ID, model=model, device="cpu"
                    ),
                }
            except Exception as exc:
                raise TTSEngineError(f"nao foi possivel carregar o Kokoro: {exc}") from exc
            self._pipelines = pipelines
            logger.info("TTS: pipelines en/pt prontos (modelo CPU compartilhado)")
            self._enumerate_voices()
            return pipelines

    def synthesize(self, text: str, lang: str, voice: str, out_path: str) -> None:
        with self._lock:
            pipelines = self._ensure_pipelines()
            pipeline = pipelines.get(lang)
            if pipeline is None:
                raise TTSEngineError(f"pipeline TTS ausente p/ lang={lang!r}")
            try:
                chunks = []
                for _gs, _ps, audio in pipeline(text, voice=voice, speed=1.0):
                    if audio is not None:
                        chunks.append(audio)
            except Exception as exc:
                raise TTSEngineError(f"sintese TTS falhou: {exc}") from exc
            if not chunks:
                raise TTSEngineError("sintese TTS nao gerou audio")
            import numpy as np

            samples = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            _write_wav_int16(out_path, samples)
            logger.info(
                "TTS: sintetizado lang=%s voice=%s chars=%d -> %s",
                lang, voice, len(text), out_path,
            )


class ApiTTSEngine:
    """Engine TTS externo compatível com /v1/audio/speech (xkiro-voice, OpenAI, etc.)."""

    def __init__(self, provider: str | None = None):
        self.provider = provider or configured_provider()

    def _resolve_base_url(self) -> str:
        env_url = (os.environ.get("TTS_API_BASE_URL") or "").strip()
        if self.provider == "openrouter":
            # URL própria: TTS_API_BASE_URL pode apontar para outro provedor.
            base = (os.environ.get("OPENROUTER_TTS_BASE_URL") or "https://openrouter.ai/api/v1").rstrip("/")
        elif env_url:
            base = env_url.rstrip("/")
        elif self.provider == "xkiro":
            base = "https://api.xkiro.com/v1"
        elif self.provider == "openai":
            base = "https://api.openai.com/v1"
        else:
            base = ""
        parsed = urllib.parse.urlparse(base)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise TTSEngineError("URL da API TTS inválida ou ausente")
        return base

    def _resolve_api_key(self) -> str:
        candidates = ["TTS_API_KEY"]
        if self.provider == "xkiro":
            candidates.append("XKIRO_API_KEY")
        elif self.provider == "openai":
            candidates.append("OPENAI_API_KEY")
        elif self.provider == "openrouter":
            candidates.append("OPENROUTER_API_KEY")
        else:
            candidates.extend(["OPENAI_API_KEY", "XKIRO_API_KEY"])
        for env_name in candidates:
            val = (os.environ.get(env_name) or "").strip()
            if val:
                return val
        raise TTSEngineError(f"Chave de API ausente para TTS '{self.provider}'")

    def synthesize(self, text: str, lang: str, voice: str, out_path: str, speed: float = 1.0) -> None:
        base = self._resolve_base_url()
        api_key = self._resolve_api_key()
        model = _api_model_name(self.provider)
        fmt = audio_format_for_provider(self.provider)
        endpoint = (
            base
            if base.endswith("/audio/speech")
            else base + "/audio/speech"
        )
        payload: dict = {
            "model": model,
            "input": text,
            "voice": voice,
            "response_format": fmt,
        }
        if self.provider == "openrouter" and (
            not voice or voice in ("default", OPENROUTER_DEFAULT_VOICE)
        ):
            payload.pop("voice", None)
        if abs(float(speed) - 1.0) >= 0.01:
            payload["speed"] = round(float(speed), 2)
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "odddi-tutor/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=TTS_API_TIMEOUT_SECONDS) as resp:
                audio_bytes = resp.read()
        except urllib.error.HTTPError as exc:
            raise TTSEngineError(f"TTS API retornou HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TTSEngineError(f"falha de rede no TTS API: {exc}") from exc
        if not audio_bytes:
            raise TTSEngineError("TTS API retornou áudio vazio")
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_bytes(audio_bytes)
        logger.info(
            "TTS: sintetizado provider=%s model=%s lang=%s voice=%s fmt=%s chars=%d",
            self.provider, model, lang, voice, fmt, len(text),
        )


class OmniVoiceEngine:
    """Engine local multilíngue OmniVoice (GPU CUDA ou CPU) com voz clonada e speed nativo."""

    def __init__(self):
        self._model = None
        self._clone_prompt = None
        self._lock = threading.RLock()

    def _ensure_model(self):
        with self._lock:
            if self._model is not None:
                return self._model
            try:
                import torch
                from omnivoice import OmniVoice, VoiceClonePrompt
            except Exception as exc:
                raise TTSEngineError(f"OmniVoice indisponível neste ambiente: {exc}") from exc

            device_env = (os.environ.get("OMNIVOICE_DEVICE") or "").strip()
            if device_env:
                device = device_env
            else:
                device = "cuda:0" if torch.cuda.is_available() else "cpu"

            if device.startswith("cuda") and torch.cuda.is_available():
                dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
            else:
                device = "cpu"
                dtype = torch.float32

            model_id = (os.environ.get("OMNIVOICE_MODEL") or OMNIVOICE_DEFAULT_MODEL).strip()
            try:
                model = OmniVoice.from_pretrained(model_id, device_map=device, dtype=dtype)
            except Exception as exc:
                raise TTSEngineError(f"falha ao carregar OmniVoice: {exc}") from exc

            prompt = None
            prompt_path = Path(
                (os.environ.get("OMNIVOICE_PROMPT_PATH") or OMNIVOICE_DEFAULT_PROMPT_PATH).strip()
            )
            ref_audio = Path(
                (os.environ.get("OMNIVOICE_REF_AUDIO") or OMNIVOICE_DEFAULT_REF_AUDIO).strip()
            )
            if prompt_path.is_file():
                try:
                    prompt = VoiceClonePrompt.load(str(prompt_path))
                except Exception as exc:
                    logger.warning("OmniVoice: falha ao ler prompt salvo (%s)", exc)
            if prompt is None and ref_audio.is_file():
                ref_text = (os.environ.get("OMNIVOICE_REF_TEXT") or "").strip()
                if not ref_text:
                    txt_sidecar = ref_audio.with_suffix(".txt")
                    if txt_sidecar.is_file():
                        ref_text = txt_sidecar.read_text(encoding="utf-8").strip()
                try:
                    prompt = model.create_voice_clone_prompt(
                        ref_audio=str(ref_audio),
                        ref_text=ref_text or None,
                    )
                    prompt_path.parent.mkdir(parents=True, exist_ok=True)
                    prompt.save(str(prompt_path))
                except Exception as exc:
                    logger.warning("OmniVoice: falha ao criar prompt de clonagem (%s)", exc)
                    prompt = None

            self._model = model
            self._clone_prompt = prompt
            logger.info(
                "TTS: OmniVoice pronto device=%s dtype=%s clone_prompt=%s",
                device, dtype, bool(prompt is not None),
            )
            return self._model

    def synthesize(self, text: str, lang: str, voice: str, out_path: str, speed: float = 1.0) -> None:
        with self._lock:
            model = self._ensure_model()
            steps = omnivoice_steps()
            spd = round(max(0.6, min(1.5, float(speed))), 2)
            kwargs = {
                "text": text,
                "language": lang,
                "num_step": steps,
                "speed": spd,
            }
            if voice == "mia-clone" and self._clone_prompt is not None:
                kwargs["voice_clone_prompt"] = self._clone_prompt
            else:
                default_instruct = (
                    "female, young adult, american accent"
                    if lang == "en"
                    else "female, young adult, portuguese accent"
                )
                kwargs["instruct"] = OMNIVOICE_DESIGN_INSTRUCTS.get(voice, default_instruct)
            try:
                audio = model.generate(**kwargs)
            except Exception as exc:
                raise TTSEngineError(f"sintese OmniVoice falhou: {exc}") from exc
            if not audio or len(audio) == 0:
                raise TTSEngineError("OmniVoice nao gerou audio")
            wav = audio[0]
            if hasattr(wav, "detach"):
                wav = wav.detach().cpu().numpy()
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            _write_wav_int16(out_path, wav)
            logger.info(
                "TTS: OmniVoice sintetizado lang=%s voice=%s steps=%d speed=%.2f chars=%d",
                lang, voice, steps, spd, len(text),
            )


class ElevenLabsEngine:
    """TTS neural ElevenLabs: /v1/text-to-speech/{voice_id} -> MP3."""

    def __init__(self):
        pass

    def _resolve_api_key(self) -> str:
        for env_name in ("ELEVENLABS_API_KEY", "TTS_API_KEY"):
            val = (os.environ.get(env_name) or "").strip()
            if val:
                return val
        raise TTSEngineError("Chave de API ausente para TTS 'elevenlabs' (ELEVENLABS_API_KEY)")

    def _resolve_base_url(self) -> str:
        base = (
            os.environ.get("ELEVENLABS_API_BASE_URL")
            or os.environ.get("ELEVENLABS_BASE_URL")
            or ELEVENLABS_DEFAULT_BASE_URL
        ).strip().rstrip("/")
        parsed = urllib.parse.urlparse(base)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise TTSEngineError("URL da API ElevenLabs inválida")
        return base

    def synthesize(self, text: str, lang: str, voice: str, out_path: str, speed: float = 1.0) -> None:
        api_key = self._resolve_api_key()
        base = self._resolve_base_url()
        voice_id = urllib.parse.quote(str(voice), safe="")
        output_format = (os.environ.get("ELEVENLABS_OUTPUT_FORMAT") or "mp3_44100_128").strip()
        endpoint = (
            f"{base}/text-to-speech/{voice_id}"
            f"?output_format={urllib.parse.quote(output_format)}"
        )
        # voz_velocidade precisa ficar na faixa aceita pelo ElevenLabs (0.7..1.2).
        speed_clamped = round(max(0.7, min(1.2, float(speed))), 2)
        model = _api_model_name("elevenlabs")
        if elevenlabs_model_supports_tags(model):
            # v3/v4 controlam emocao/direcao por audio tags + pontuacao no texto;
            # nao expor Style/Speed (v4) ou Similarity (v3) no voice_settings.
            if model.strip().lower() == "eleven_v3":
                settings: dict = {"stability": 0.5}
            else:
                settings = {"stability": 0.5, "similarity_boost": 0.75}
        else:
            # Modelos legados (multilingual_v2 / flash_v2_5 / turbo_v2_5):
            # speed nativo 0.7..1.2 + estilo/estabilidade.
            settings = {
                "stability": 0.5,
                "similarity_boost": 0.75,
                "style": 0.0,
                "use_speaker_boost": True,
                "speed": speed_clamped,
            }
        payload = {
            "text": text,
            "model_id": model,
            "voice_settings": settings,
        }
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "xi-api-key": api_key,
                "Accept": "audio/mpeg",
                "User-Agent": "odddi-tutor/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=TTS_API_TIMEOUT_SECONDS) as resp:
                audio_bytes = resp.read()
        except urllib.error.HTTPError as exc:
            raise TTSEngineError(f"ElevenLabs retornou HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TTSEngineError(f"falha de rede no ElevenLabs: {exc}") from exc
        if not audio_bytes:
            raise TTSEngineError("ElevenLabs retornou áudio vazio")
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_bytes(audio_bytes)
        logger.info(
            "TTS: sintetizado provider=elevenlabs model=%s lang=%s voice=%s speed=%.2f chars=%d",
            model, lang, voice, speed_clamped, len(text),
        )


class BosonEngine:
    """TTS cloud Boson/Higgs TTS 3.1: POST /v1/audio/speech -> audio."""

    def __init__(self):
        pass

    @staticmethod
    def _resolve_api_key() -> str:
        key = (os.environ.get("BOSON_API_KEY") or "").strip()
        if not key:
            raise TTSEngineError("Chave de API ausente para TTS 'boson' (BOSON_API_KEY)")
        return key

    @staticmethod
    def _resolve_base_url() -> str:
        raw = (
            os.environ.get("BOSON_API_BASE_URL")
            or os.environ.get("BOSON_BASE_URL")
            or BOSON_DEFAULT_BASE_URL
        ).strip().rstrip("/")
        parsed = urllib.parse.urlparse(raw)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise TTSEngineError("BOSON_API_BASE_URL inválida")
        return raw

    def synthesize(
        self,
        text: str,
        lang: str,
        voice: str,
        out_path: str,
        speed: float = 1.0,
    ) -> None:
        api_key = self._resolve_api_key()
        base_url = self._resolve_base_url()
        model = _api_model_name("boson")
        fmt = audio_format_for_provider("boson")
        if lang == "pt":
            language = (os.environ.get("BOSON_LANGUAGE_PT") or "por").strip()
        else:
            language = (os.environ.get("BOSON_LANGUAGE_EN") or "eng").strip()
        endpoint = f"{base_url}/audio/speech"
        payload = {
            "model": model,
            "input": text,
            "voice": voice,
            "language": language,
            "response_format": fmt,
            "normalize": True,
        }
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "Accept": media_type_for_ext("." + fmt),
                "User-Agent": "odddi-tutor/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=TTS_API_TIMEOUT_SECONDS) as resp:
                audio_bytes = resp.read()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                raw = exc.read().decode("utf-8", "replace")
                parsed = json.loads(raw)
                err = parsed.get("error") if isinstance(parsed, dict) else None
                if isinstance(err, dict):
                    detail = str(err.get("message") or err.get("code") or "")[:200]
            except Exception:
                detail = ""
            msg = f"Boson TTS HTTP {exc.code}"
            if detail:
                msg += f": {detail}"
            raise TTSEngineError(msg) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TTSEngineError(f"falha de rede no Boson TTS: {exc}") from exc
        if not audio_bytes:
            raise TTSEngineError("Boson TTS retornou áudio vazio")
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_bytes(audio_bytes)
        logger.info(
            "TTS: sintetizado provider=boson model=%s lang=%s voice=%s fmt=%s speed=%.2f chars=%d",
            model, lang, voice, fmt, float(speed), len(text),
        )


_engine = None
_omnivoice_engine = None
_engine_lock = threading.Lock()


def get_engine(lang: str | None = None, provider: str | None = None):
    """Retorna o engine ativo para o idioma (testes podem substituir app.tts._engine)."""
    global _engine, _omnivoice_engine
    if _engine is not None:
        return _engine
    prov = provider or provider_for_lang(lang)
    if prov == "boson":
        return BosonEngine()
    if prov == "omnivoice":
        with _engine_lock:
            if _omnivoice_engine is None:
                _omnivoice_engine = OmniVoiceEngine()
        return _omnivoice_engine
    if prov == "elevenlabs":
        return ElevenLabsEngine()
    if prov != "kokoro":
        return ApiTTSEngine(provider=prov)
    with _engine_lock:
        if _engine is None:
            _engine = KokoroEngine()
    return _engine


def _call_engine_synthesize(engine, text: str, lang: str, voice: str, out_path: str, speed: float) -> None:
    """Chama engine.synthesize passando `speed` apenas se o engine declarar esse parâmetro."""
    if abs(float(speed) - 1.0) >= 0.01:
        try:
            sig = inspect.signature(engine.synthesize)
            if "speed" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                engine.synthesize(text, lang, voice, out_path, speed=speed)
                return
        except (ValueError, TypeError):
            pass
    engine.synthesize(text, lang, voice, out_path)


def _fallback_provider(provider: str) -> str | None:
    """Provedor de reserva quando o principal falha (TTS_FALLBACK_PROVIDER)."""
    fallback = (os.environ.get("TTS_FALLBACK_PROVIDER") or "").strip().lower()
    if not fallback or fallback == provider or fallback not in _TTS_PROVIDERS:
        return None
    return fallback


def synthesize_cached(
    text: str,
    lang: str,
    voice: str,
    speed: float = 1.0,
    provider: str | None = None,
) -> Path:
    """Devove o audio do cache; sintetiza (tmp + rename atomico) so se faltar.

    A 2a chamada com o mesmo (texto, lang, voz) reutiliza o arquivo:
    mtime/hash estaveis, zero regeneracao. Apos escrever, aplica o teto."""
    prov = provider or effective_provider_for_voice(lang, voice)

    def _sintetizar(provedor: str, voz: str) -> Path:
        destino = cache_path_for(text, lang, voz, speed=speed, provider=provedor)
        if destino.is_file() and destino.stat().st_size > 0:
            return destino
        destino.parent.mkdir(parents=True, exist_ok=True)
        tmp = destino.with_name(destino.stem + ".tmp" + destino.suffix)
        try:
            _call_engine_synthesize(
                get_engine(lang, provider=provedor), text, lang, voz, str(tmp), speed
            )
            if not tmp.is_file() or tmp.stat().st_size == 0:
                raise TTSEngineError("engine nao escreveu audio valido")
            os.replace(tmp, destino)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
            raise
        return destino

    try:
        dest = _sintetizar(prov, voice)
    except TTSEngineError:
        fallback = _fallback_provider(prov)
        if not fallback:
            raise
        # A voz do provedor principal pode nao existir no de reserva: usa a
        # voz padrão do provedor de reserva.
        voz_fallback = "default" if fallback == "openrouter" else voice_for_lang(lang, fallback)
        logger.warning("TTS: provider %s falhou; tentando fallback %s", prov, fallback)
        dest = _sintetizar(fallback, voz_fallback)
    cleanup_cache()
    return dest


def _validate_speed(speed: float | None) -> float:
    if speed is None:
        return 1.0
    val = float(speed)
    if val < 0.5 or val > 2.0:
        raise HTTPException(
            status_code=400,
            detail="A velocidade da fala não é válida (use entre 0.5 e 2.0).",
        )
    return round(val, 2)


def default_speed_for_lang(lang: str, provider: str | None = None) -> float:
    """Velocidade padrao do provedor para o idioma (OmniVoice fala mais devagar)."""
    if (provider or provider_for_lang(lang)) != "omnivoice":
        return 1.0
    env_names = (
        ("TTS_DEFAULT_SPEED_EN", "OMNIVOICE_DEFAULT_SPEED_EN")
        if lang == "en"
        else ("TTS_DEFAULT_SPEED_PT", "OMNIVOICE_DEFAULT_SPEED_PT")
    )
    for name in env_names:
        raw = (os.environ.get(name) or "").strip()
        if not raw:
            continue
        try:
            val = float(raw)
        except ValueError:
            continue
        if 0.5 <= val <= 2.0:
            return round(val, 2)
    return (
        OMNIVOICE_DEFAULT_SPEED_EN
        if lang == "en"
        else OMNIVOICE_DEFAULT_SPEED_PT
    )


def _validate_text(text: str) -> str:
    """Normaliza e aplica os limites do plano: vazio=400, >1000=400."""
    stripped = (text or "").strip()
    if not stripped:
        raise HTTPException(status_code=400, detail="texto está vazio")
    if len(stripped) > MAX_TEXT_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"texto acima do máximo de {MAX_TEXT_CHARS} caracteres; quebre por frase",
        )
    return stripped


class TTSRequest(BaseModel):
    text: str
    lang: Literal["en", "pt"]
    # R3 (aditivo): voz escolhida pelo aluno; validada na allowlist.
    voice_en: str | None = None
    voice_pt: str | None = None
    # R6 (aditivo): alias generico {voice} p/ o idioma pedido.
    voice: str | None = None
    speed: float | None = None
    # Tom emocional escolhido pelo LLM (audio tags no ElevenLabs v3/v4).
    voice_style: str | None = None
    mood: str | None = None
    # Direcao vocal rica (1-3 cues) escolhida pelo LLM p/ audio tags v3/v4.
    voice_direction: str | None = None
    # Tags posicionais por provedor: {"boson": [{trecho, tag}], "elevenlabs": [...]}.
    voice_tags: dict | None = None


class ReplyRequest(BaseModel):
    reply_en: str = ""
    explanation_pt: str | None = None
    # R3 (aditivo): vozes escolhidas pelo aluno; validadas na allowlist.
    voice_en: str | None = None
    voice_pt: str | None = None
    # R6 (aditivo): alias generico (EN aqui; PT segue voice_pt/prefs).
    voice: str | None = None
    speed: float | None = None
    voice_style: str | None = None
    mood: str | None = None
    voice_direction: str | None = None


@router.get("/tts/voices")
def tts_voices_endpoint(current_user: dict = Depends(get_current_user)):
    """R3: vozes selecionaveis para o provedor ativo (com metadata p/ UI)."""
    return {
        "en": voices_with_metadata_for_lang("en"),
        "pt": voices_with_metadata_for_lang("pt"),
    }


def _registrar_uso_tts(provider, outcome, status, duracao):
    """1 linha em api_usage por sintese; falha de log nunca derruba o TTS."""
    try:
        from app import db

        db.record_api_usage(
            duration_sec=duracao,
            provider=f"tts:{provider}",
            outcome=outcome,
            status=status,
        )
    except Exception:
        pass


@router.post("/tts")
def tts_endpoint(
    payload: TTSRequest,
    current_user: dict = Depends(get_current_user),
):
    """Sintetiza 1 texto no idioma pedido -> audio (cache em volume)."""
    # R3/R6: voz explicita invalida = 400 antes de qualquer sintese.
    explicit = payload.voice_en if payload.lang == "en" else payload.voice_pt
    if not explicit and payload.voice:
        explicit = payload.voice
    validate_explicit_voice(payload.lang, explicit)
    text = _validate_text(payload.text)
    voice = resolve_voice(payload.lang, explicit, current_user.get("id"))
    provider_name = effective_provider_for_voice(payload.lang, voice)
    speed = (
        _validate_speed(payload.speed)
        if payload.speed is not None
        else default_speed_for_lang(payload.lang, provider=provider_name)
    )
    style = resolve_voice_style(payload.voice_style, payload.mood)
    # Audio tags ricas (estilo + pacing) so entram no texto do engine.
    styled_text = apply_voice_style_to_text(
        text,
        payload.lang,
        style,
        payload.mood,
        payload.voice_direction,
        speed,
        provider=provider_name,
    )
    # Tags posicionais do LLM (ex.: <|prosody:speed_slow|> antes da frase
    # que deve ficar mais lenta) entram depois do estilo do turno.
    styled_text = apply_llm_voice_tags(styled_text, payload.voice_tags, provider_name)
    tags_finais = re.findall(r"<\|[^|]+\|>|\[[^\[\]]{1,40}\]", styled_text)
    logger.info(
        "TTS: provider=%s voice=%s lang=%s speed=%.2f voice_tags=%s tags_no_texto=%s",
        provider_name, voice, payload.lang, speed,
        payload.voice_tags or {}, tags_finais[:8],
    )
    if not is_enabled():
        raise HTTPException(
            status_code=503,
            detail="O TTS está desativado (TTS_ENABLED=0); o chat continua por texto",
        )
    try:
        inicio_sintese = time.monotonic()
        path = synthesize_cached(
            styled_text, payload.lang, voice, speed=speed, provider=provider_name
        )
    except TTSEngineError as exc:
        _registrar_uso_tts(
            provider_name, "fallback", 503, time.monotonic() - inicio_sintese
        )
        logger.warning("TTS: indisponivel p/ user=%s (%s)", current_user.get("id"), exc)
        raise HTTPException(
            status_code=503,
            detail="voz indisponível no momento; tente de novo em instantes",
        )
    _registrar_uso_tts(provider_name, "ok", 200, time.monotonic() - inicio_sintese)
    speed_applied = (
        "1" if _speed_applied_for_lang(payload.lang, provider=provider_name) else "0"
    )
    return FileResponse(
        path,
        media_type=media_type_for_ext(path.suffix),
        headers={
            "X-TTS-Voice": voice,
            "X-TTS-Lang": payload.lang,
            "X-TTS-Speed-Applied": speed_applied,
            "X-TTS-Provider": provider_name,
            "X-TTS-Model": _api_model_name(provider_name),
        },
    )


def _reply_side_url(
    text: str | None,
    lang: str,
    voice: str,
    speed: float = 1.0,
    voice_style: str | None = None,
    voice_direction: str | None = None,
    provider: str | None = None,
) -> str | None:
    """Sintetiza 1 lado do reply; vazio/falha -> None (nunca quebra o chat)."""
    if not (text or "").strip():
        return None
    prov = provider or effective_provider_for_voice(lang, voice)
    try:
        styled = apply_voice_style_to_text(
            text.strip(),
            lang,
            voice_style,
            None,
            voice_direction,
            speed,
            provider=prov,
        )
        path = synthesize_cached(styled, lang, voice, speed=speed, provider=prov)
    except Exception as exc:  # engine indisponivel: lado fica mudo, sem 500
        logger.warning("TTS: reply lang=%s falhou (%s); url null", lang, exc)
        return None
    return f"/api/tts/audio/{path.name}"


@router.post("/tts/reply")
def tts_reply_endpoint(
    payload: ReplyRequest,
    current_user: dict = Depends(get_current_user),
):
    """Composto p/ a UI: 2 urls tocaveis separadamente (EN + PT, em paralelo)."""
    # R3/R6: explicitas validadas (400) mesmo com o TTS desligado.
    voice_en_explicita = payload.voice_en or payload.voice
    validate_explicit_voice("en", voice_en_explicita)
    validate_explicit_voice("pt", payload.voice_pt)
    en_voice = resolve_voice("en", voice_en_explicita, current_user.get("id"))
    pt_voice = resolve_voice("pt", payload.voice_pt, current_user.get("id"))
    en_provider = effective_provider_for_voice("en", en_voice)
    pt_provider = effective_provider_for_voice("pt", pt_voice)
    if payload.speed is None:
        en_speed = default_speed_for_lang("en", provider=en_provider)
        pt_speed = default_speed_for_lang("pt", provider=pt_provider)
    else:
        en_speed = pt_speed = _validate_speed(payload.speed)
    if not is_enabled():
        return {
            "en_audio_url": None,
            "pt_audio_url": None,
            "tts_off": True,
            "en_voice": en_voice,
            "pt_voice": pt_voice,
        }
    for value in (payload.reply_en, payload.explanation_pt):
        if (value or "").strip() and len(value.strip()) > MAX_TEXT_CHARS:
            raise HTTPException(
                status_code=400,
                detail=f"texto acima do máximo de {MAX_TEXT_CHARS} caracteres; quebre por frase",
            )
    has_en = bool((payload.reply_en or "").strip())
    has_pt = bool((payload.explanation_pt or "").strip())
    style = resolve_voice_style(payload.voice_style, payload.mood)
    direcao = sanitize_voice_direction(payload.voice_direction)
    if has_en and has_pt:
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_en = pool.submit(
                _reply_side_url,
                payload.reply_en,
                "en",
                en_voice,
                en_speed,
                style,
                direcao,
                provider=en_provider,
            )
            fut_pt = pool.submit(
                _reply_side_url,
                payload.explanation_pt,
                "pt",
                pt_voice,
                pt_speed,
                style,
                direcao,
                provider=pt_provider,
            )
            en_url = fut_en.result()
            pt_url = fut_pt.result()
    else:
        en_url = (
            _reply_side_url(
                payload.reply_en,
                "en",
                en_voice,
                en_speed,
                style,
                direcao,
                provider=en_provider,
            )
            if has_en
            else None
        )
        pt_url = (
            _reply_side_url(
                payload.explanation_pt,
                "pt",
                pt_voice,
                pt_speed,
                style,
                direcao,
                provider=pt_provider,
            )
            if has_pt
            else None
        )
    return {
        "en_audio_url": en_url,
        "pt_audio_url": pt_url,
        "tts_off": False,
        "en_voice": en_voice,
        "pt_voice": pt_voice,
        "en_speed_applied": _speed_applied_for_lang("en", provider=en_provider),
        "pt_speed_applied": _speed_applied_for_lang("pt", provider=pt_provider),
    }


@router.get("/tts/audio/{filename}")
def tts_audio_endpoint(
    filename: str,
    current_user: dict = Depends(get_current_user),
):
    """Serve o áudio sintetizado (url devolvida pelo /api/tts/reply)."""
    suffix = Path(filename).suffix.lower()
    if Path(filename).name != filename or suffix not in _ALLOWED_AUDIO_EXTS:
        raise HTTPException(status_code=404, detail="áudio não encontrado")
    base = cache_dir().resolve()
    path = (base / filename).resolve()
    if path.parent != base or not path.is_file():
        raise HTTPException(status_code=404, detail="áudio não encontrado")
    return FileResponse(path, media_type=media_type_for_ext(suffix))
