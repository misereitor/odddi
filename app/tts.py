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
import logging
import os
import threading
import wave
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
SAMPLE_RATE = 24000
MAX_TEXT_CHARS = 1000
DEFAULT_CACHE_DIR = "/models/voice/tts-cache"
DEFAULT_MODEL_DIR = "/models/voice/hf"  # volume modelos_voz:/models/voice
DEFAULT_CACHE_MAX_MB = 500
_DISABLED_VALUES = {"0", "false", "no", "off"}


class TTSEngineError(Exception):
    """Engine indisponivel/falha de sintese -> rota responde 503 gracioso."""


def is_enabled() -> bool:
    """TTS_ENABLED: default ligado; so 0/false/no/off (case-insens.) desliga."""
    raw = (os.environ.get("TTS_ENABLED") or "1").strip().lower()
    return raw not in _DISABLED_VALUES


def cache_dir() -> Path:
    return Path(os.environ.get("TTS_CACHE_DIR") or DEFAULT_CACHE_DIR)


def model_dir() -> str:
    return os.environ.get("TTS_MODEL_DIR") or DEFAULT_MODEL_DIR


def voice_for_lang(lang: str) -> str:
    """Id exato da voz do idioma (env sobrescreve o default do doc)."""
    if lang == "en":
        return (os.environ.get("TTS_VOICE_EN") or "").strip() or DEFAULT_VOICE_EN
    if lang == "pt":
        return (os.environ.get("TTS_VOICE_PT") or "").strip() or DEFAULT_VOICE_PT
    raise ValueError(f"lang inválido p/ TTS: {lang!r} (use en|pt)")


def valid_voice_ids(lang: str) -> set:
    """Allowlist selecionavel do idioma (so ids que o Kokoro produz)."""
    if lang == "en":
        return set(VOICE_IDS_EN)
    if lang == "pt":
        return set(VOICE_IDS_PT)
    raise ValueError(f"lang inválido p/ TTS: {lang!r} (use en|pt)")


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


def cache_key(text: str, lang: str, voice: str) -> str:
    digest = hashlib.sha256(f"{lang}|{voice}|{text}".encode("utf-8")).hexdigest()
    return digest[:32]


def cache_path_for(text: str, lang: str, voice: str) -> Path:
    return cache_dir() / f"{cache_key(text, lang, voice)}.wav"


def cleanup_cache(max_bytes: int | None = None) -> int:
    """Apaga os .wav mais antigos ate caber no teto. Best-effort: falha de
    limpeza e logada, nunca derruba o startup. Devolve qtd apagada."""
    limit = cache_max_bytes() if max_bytes is None else max_bytes
    folder = cache_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        files = [p for p in folder.glob("*.wav") if p.is_file()]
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
    """float32 mono do Kokoro -> wav PCM16 24 kHz via stdlib wave."""
    import numpy as np

    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    pcm = (np.clip(arr, -1.0, 1.0) * 32767).astype(np.int16)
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


_engine = None
_engine_lock = threading.Lock()


def get_engine():
    """Singleton do engine (testes substituem app.tts._engine)."""
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                _engine = KokoroEngine()
    return _engine


def synthesize_cached(text: str, lang: str, voice: str) -> Path:
    """Devove o wav do cache; sintetiza (tmp + rename atomico) so se faltar.

    A 2a chamada com o mesmo (texto, lang, voz) reutiliza o arquivo:
    mtime/hash estaveis, zero regeneracao. Apos escrever, aplica o teto."""
    dest = cache_path_for(text, lang, voice)
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp.wav")
    try:
        get_engine().synthesize(text, lang, voice, str(tmp))
        if not tmp.is_file() or tmp.stat().st_size == 0:
            raise TTSEngineError("engine nao escreveu audio valido")
        os.replace(tmp, dest)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise
    cleanup_cache()
    return dest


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


class ReplyRequest(BaseModel):
    reply_en: str = ""
    explanation_pt: str | None = None
    # R3 (aditivo): vozes escolhidas pelo aluno; validadas na allowlist.
    voice_en: str | None = None
    voice_pt: str | None = None
    # R6 (aditivo): alias generico (EN aqui; PT segue voice_pt/prefs).
    voice: str | None = None


@router.get("/tts/voices")
def tts_voices_endpoint(current_user: dict = Depends(get_current_user)):
    """R3: vozes selecionaveis (somente ids entregaveis do Kokoro)."""
    return {
        "en": [{"id": vid, "label": rotulo} for vid, rotulo in VOICES_EN],
        "pt": [{"id": vid, "label": rotulo} for vid, rotulo in VOICES_PT],
    }


@router.post("/tts")
def tts_endpoint(
    payload: TTSRequest,
    current_user: dict = Depends(get_current_user),
):
    """Sintetiza 1 texto no idioma pedido -> wav (cache em volume)."""
    # R3/R6: voz explicita invalida = 400 antes de qualquer sintese.
    explicit = payload.voice_en if payload.lang == "en" else payload.voice_pt
    if not explicit and payload.voice:
        explicit = payload.voice
    validate_explicit_voice(payload.lang, explicit)
    text = _validate_text(payload.text)
    if not is_enabled():
        raise HTTPException(
            status_code=503,
            detail="O TTS está desativado (TTS_ENABLED=0); o chat continua por texto",
        )
    voice = resolve_voice(payload.lang, explicit, current_user.get("id"))
    try:
        path = synthesize_cached(text, payload.lang, voice)
    except TTSEngineError as exc:
        logger.warning("TTS: indisponivel p/ user=%s (%s)", current_user.get("id"), exc)
        raise HTTPException(
            status_code=503,
            detail="voz indisponível no momento; tente de novo em instantes",
        )
    return FileResponse(
        path,
        media_type="audio/wav",
        headers={"X-TTS-Voice": voice, "X-TTS-Lang": payload.lang},
    )


def _reply_side_url(text: str | None, lang: str, voice: str) -> str | None:
    """Sintetiza 1 lado do reply; vazio/falha -> None (nunca quebra o chat)."""
    if not (text or "").strip():
        return None
    try:
        path = synthesize_cached(text.strip(), lang, voice)
    except Exception as exc:  # engine indisponivel: lado fica mudo, sem 500
        logger.warning("TTS: reply lang=%s falhou (%s); url null", lang, exc)
        return None
    return f"/api/tts/audio/{path.name}"


@router.post("/tts/reply")
def tts_reply_endpoint(
    payload: ReplyRequest,
    current_user: dict = Depends(get_current_user),
):
    """Composto p/ a UI: 2 urls tocaveis separadamente (EN + PT)."""
    # R3/R6: explicitas validadas (400) mesmo com o TTS desligado.
    voice_en_explicita = payload.voice_en or payload.voice
    validate_explicit_voice("en", voice_en_explicita)
    validate_explicit_voice("pt", payload.voice_pt)
    en_voice = resolve_voice("en", voice_en_explicita, current_user.get("id"))
    pt_voice = resolve_voice("pt", payload.voice_pt, current_user.get("id"))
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
    return {
        "en_audio_url": _reply_side_url(payload.reply_en, "en", en_voice),
        "pt_audio_url": _reply_side_url(payload.explanation_pt, "pt", pt_voice),
        "tts_off": False,
        "en_voice": en_voice,
        "pt_voice": pt_voice,
    }


@router.get("/tts/audio/{filename}")
def tts_audio_endpoint(
    filename: str,
    current_user: dict = Depends(get_current_user),
):
    """Serve o wav sintetizado (url devolvida pelo /api/tts/reply)."""
    if Path(filename).name != filename or not filename.endswith(".wav"):
        raise HTTPException(status_code=404, detail="áudio não encontrado")
    path = cache_dir() / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="áudio não encontrado")
    return FileResponse(path, media_type="audio/wav")
