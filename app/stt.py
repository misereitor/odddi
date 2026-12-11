"""STT local com faster-whisper: transcricao editavel + confianca (Todo 6).

Contrato (plano l.150, governado pelo plano):
- Modelo large-v3-turbo (env STT_MODEL, default esse; nunca medium/small
  como principal). Cache SOMENTE no volume modelos_voz do compose
  (/models/voice/hf via STT_MODEL_DIR). Download so apos o gate
  scripts/check-budget.sh (>=25 GiB livres) rodado pelo operador/QA.
- Device: cuda/float16 preferencial; fallback automatico p/ cpu/int8 se
  CUDA indisponivel OU se carregar/transcrever falhar (OOM com o LLM
  residente incluso). Falha de engine vira 503 claro, nunca 500 cru;
  o device que rodou e logado (logging), nunca exposto como stacktrace.
  Env STT_DEVICE=cpu forca CPU; STT_DEVICE=cuda tenta CUDA e cai p/ CPU.
- POST /api/stt (auth via app.auth.get_current_user): multipart `file`
  (alias `audio` aceito) webm/ogg/wav/mp3 -> ffmpeg converte p/ wav
  16 kHz mono -> faster-whisper. lang=auto|en|pt (auto detecta; aluno
  falando EN com sotaque BR deve usar lang=en). Resposta:
  {transcript, lang_detected, confidence, needs_confirmation}.
- confidence = clamp(exp(avg_logprob), 0, 1) com avg_logprob = media
  ponderada pela duracao dos segmentos. ATENCAO: isto NAO e uma
  probabilidade calibrada do Whisper (media de log-probs de tokens
  exponenciada); e so um sinal heuristico. needs_confirmation =
  confidence < 0.75: a UI (Todo 9) SEMPRE mostra a transcricao
  editavel e so envia ao chat apos confirmacao/edicao do aluno.
- Limites: max 25 MB (413) e 120 s de audio apos conversao (400);
  formato nao suportado/audio corrompido -> 400 sem stacktrace p/
  cliente. Arquivos temporarios sao apagados apos cada request.
- NAO: enviar audio p/ nuvem (provider API e o Todo 7, desligado).
"""

import contextlib
import logging
import math
import os
import subprocess
import tempfile
import threading
import wave
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile

from app.auth import get_current_user

logger = logging.getLogger(__name__)
if not logger.handlers:  # uvicorn nao expoe INFO da app por padrao
    _handler = logging.StreamHandler()
    _handler.setLevel(logging.INFO)
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)

router = APIRouter(prefix="/api", tags=["stt"])

DEFAULT_MODEL = "large-v3-turbo"
DEFAULT_MODEL_DIR = "/models/voice/hf"  # volume modelos_voz:/models/voice
MAX_AUDIO_BYTES = 25 * 1024 * 1024
MAX_AUDIO_SECONDS = 120
CONFIDENCE_THRESHOLD = 0.75
ALLOWED_EXTENSIONS = {".webm", ".ogg", ".wav", ".mp3"}
FFMPEG_TIMEOUT_SECONDS = 180


class AudioConversionError(Exception):
    """Audio nao decodificavel pelo ffmpeg -> rota responde 400."""


class STTEngineError(Exception):
    """Engine indisponivel nas 2 tentativas -> rota responde 503."""


def model_dir() -> str:
    return os.environ.get("STT_MODEL_DIR") or DEFAULT_MODEL_DIR


def model_name() -> str:
    return os.environ.get("STT_MODEL") or DEFAULT_MODEL


def confidence_from_avg_logprob(avg_logprob: float) -> float:
    """confidence 0..1 = clamp(exp(avg_logprob)). NAO e probabilidade
    calibrada: e exp(media dos log-probs medios dos segmentos)."""
    try:
        value = math.exp(float(avg_logprob))
    except (OverflowError, TypeError, ValueError):
        return 0.0
    return min(1.0, max(0.0, value))


def build_response(raw: dict) -> dict:
    """Monta a resposta publica a partir do resultado cru do engine."""
    confidence = confidence_from_avg_logprob(raw.get("avg_logprob", -99))
    if not (raw.get("transcript") or "").strip():
        confidence = 0.0
    return {
        "transcript": raw.get("transcript", ""),
        "lang_detected": raw.get("lang_detected"),
        "confidence": confidence,
        "needs_confirmation": confidence < CONFIDENCE_THRESHOLD,
    }


def _cuda_available() -> bool:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def _candidate_devices() -> list:
    """Ordem de tentativa por STT_DEVICE (default auto)."""
    requested = (os.environ.get("STT_DEVICE") or "auto").strip().lower()
    if requested == "cpu":
        return ["cpu"]
    if requested == "cuda":
        return ["cuda", "cpu"]
    if requested == "auto":
        return ["cuda", "cpu"] if _cuda_available() else ["cpu"]
    logger.warning("STT_DEVICE=%r invalido; usando auto", requested)
    return ["cuda", "cpu"] if _cuda_available() else ["cpu"]


def _load_model(device: str):
    from faster_whisper import WhisperModel

    compute_type = "float16" if device == "cuda" else "int8"
    Path(model_dir()).mkdir(parents=True, exist_ok=True)
    logger.info(
        "Carregando STT modelo=%s device=%s compute=%s dir=%s",
        model_name(), device, compute_type, model_dir(),
    )
    return WhisperModel(
        model_name(),
        device=device,
        compute_type=compute_type,
        download_root=model_dir(),
    )


class LocalWhisperEngine:
    """faster-whisper lazy com fallback cuda -> cpu (posse do modelo).

    transcribe(wav_path, language) devolve o dict CRU
    {transcript, lang_detected, avg_logprob, device}; a conversao p/
    resposta publica (confidence/needs_confirmation) e de
    build_response. Erros de carga/transcricao tentam o proximo device
    da lista; esgotada a lista, STTEngineError (rota -> 503)."""

    def __init__(self):
        self._model = None
        self._device = None
        self._load_lock = threading.Lock()
        self._transcribe_lock = threading.Lock()

    def _ensure_model(self):
        if self._model is not None:
            return self._model, self._device
        with self._load_lock:
            if self._model is not None:
                return self._model, self._device
            last_error = None
            for device in _candidate_devices():
                try:
                    model = _load_model(device)
                except Exception as exc:  # cuda sem libs, download, OOM...
                    last_error = exc
                    logger.warning(
                        "STT: falha ao carregar modelo device=%s (%s); tentando proximo",
                        device, exc,
                    )
                    continue
                self._model, self._device = model, device
                logger.info("STT: modelo carregado device=%s", device)
                return model, device
            raise STTEngineError(
                f"nao foi possivel carregar o modelo STT: {last_error}"
            )

    def _reset(self) -> None:
        self._model = None
        self._device = None

    def _transcribe_once(self, model, wav_path, language):
        segments, info = model.transcribe(
            wav_path, language=language, beam_size=5
        )
        seg_list = list(segments)  # forca geracao: OOM acontece aqui
        parts, weighted_sum, total_weight = [], 0.0, 0.0
        for seg in seg_list:
            text = (getattr(seg, "text", "") or "").strip()
            if text:
                parts.append(text)
            weight = float(getattr(seg, "end", 0) or 0) - float(
                getattr(seg, "start", 0) or 0
            )
            if weight <= 0:
                weight = 1.0
            weighted_sum += float(getattr(seg, "avg_logprob", 0) or 0) * weight
            total_weight += weight
        avg_logprob = weighted_sum / total_weight if total_weight else 0.0
        return {
            "transcript": " ".join(parts).strip(),
            "lang_detected": getattr(info, "language", None),
            "avg_logprob": avg_logprob,
        }

    def transcribe(self, wav_path, language=None) -> dict:
        with self._transcribe_lock:
            model, device = self._ensure_model()
            try:
                raw = self._transcribe_once(model, wav_path, language)
                logger.info("STT: transcrito device=%s lang=%s", device, language)
                return {**raw, "device": device}
            except STTEngineError:
                raise
            except Exception as exc:
                if device != "cuda":
                    logger.exception("STT: transcricao falhou device=%s", device)
                    raise STTEngineError(str(exc)) from exc
                logger.warning(
                    "STT: transcricao cuda falhou (%s); fallback p/ cpu/int8", exc
                )
            self._reset()
            try:
                model = _load_model("cpu")
                self._model, self._device = model, "cpu"
                raw = self._transcribe_once(model, wav_path, language)
            except Exception as exc:
                self._reset()
                logger.exception("STT: fallback cpu falhou")
                raise STTEngineError(str(exc)) from exc
            logger.info("STT: transcrito device=cpu (fallback) lang=%s", language)
            return {**raw, "device": "cpu"}


_engine = None
_engine_lock = threading.Lock()


def get_engine():
    """Singleton do engine local (testes substituem app.stt._engine)."""
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                _engine = LocalWhisperEngine()
    return _engine


def convert_to_wav16k(src_path: str) -> str:
    """ffmpeg: qualquer formato aceito -> wav 16 kHz mono temporario.

    Devolve o path do wav (caller apaga). AudioConversionError se o
    ffmpeg nao decodificar a entrada (corrompido/renomeado)."""
    fd, dst = tempfile.mkstemp(prefix="stt-", suffix=".wav")
    os.close(fd)
    try:
        proc = subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error", "-i", src_path,
                "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", dst,
            ],
            capture_output=True,
            text=True,
            timeout=FFMPEG_TIMEOUT_SECONDS,
        )
    except FileNotFoundError as exc:
        with contextlib.suppress(OSError):
            os.unlink(dst)
        raise STTEngineError("ffmpeg nao encontrado no container") from exc
    except subprocess.TimeoutExpired as exc:
        with contextlib.suppress(OSError):
            os.unlink(dst)
        raise AudioConversionError("conversao de audio expirou") from exc
    if proc.returncode != 0 or not os.path.getsize(dst):
        with contextlib.suppress(OSError):
            os.unlink(dst)
        raise AudioConversionError("nao foi possivel decodificar o audio")
    return dst


def wav_duration_seconds(path: str):
    """Duracao em segundos de um wav (wave stdlib); None se nao der."""
    try:
        with wave.open(path, "rb") as wf:
            rate = wf.getframerate()
            if not rate:
                return None
            return wf.getnframes() / float(rate)
    except (wave.Error, EOFError, OSError):
        return None


def _lang_param_to_engine(lang: str):
    return None if lang == "auto" else lang


def transcribe_file(path, lang: str = "auto") -> dict:
    """Transcreve um arquivo de audio (eval/scripts): converte p/ wav
    16k, respeita o limite de 120s, apaga os temporarios e devolve a
    resposta publica de build_response. Usado por scripts/eval_stt.py."""
    wav_path = convert_to_wav16k(str(path))
    try:
        duration = wav_duration_seconds(wav_path)
        if duration is not None and duration > MAX_AUDIO_SECONDS:
            raise AudioConversionError(
                f"audio excede {MAX_AUDIO_SECONDS}s (tem {duration:.1f}s)"
            )
        raw = get_engine().transcribe(wav_path, _lang_param_to_engine(lang))
        return build_response(raw)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(wav_path)


@router.post("/stt")
def stt_endpoint(
    current_user: dict = Depends(get_current_user),
    file: UploadFile | None = File(default=None, description="audio webm/ogg/wav/mp3"),
    audio: UploadFile | None = File(default=None, description="alias de 'file'"),
    lang: str = Query(default="auto", pattern="^(auto|en|pt)$"),
):
    upload = file if file is not None else audio
    if upload is None:
        raise HTTPException(status_code=422, detail="campo 'file' (multipart) e obrigatorio")
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="formato nao suportado: envie audio webm, ogg, wav ou mp3",
        )

    data = upload.file.read(MAX_AUDIO_BYTES + 1)
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="audio excede o limite de 25MB")
    if not data:
        raise HTTPException(status_code=400, detail="audio vazio")

    fd, src_path = tempfile.mkstemp(prefix="stt-in-", suffix=suffix)
    wav_path = None
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        try:
            wav_path = convert_to_wav16k(src_path)
        except AudioConversionError:
            raise HTTPException(
                status_code=400,
                detail="nao foi possivel decodificar o audio (arquivo invalido ou corrompido)",
            )
        except STTEngineError:
            raise HTTPException(
                status_code=503,
                detail="transcricao indisponivel no momento; tente de novo em instantes",
            )
        duration = wav_duration_seconds(wav_path)
        if duration is not None and duration > MAX_AUDIO_SECONDS:
            raise HTTPException(
                status_code=400,
                detail=f"audio excede o limite de {MAX_AUDIO_SECONDS}s",
            )
        try:
            raw = get_engine().transcribe(wav_path, _lang_param_to_engine(lang))
        except STTEngineError:
            logger.exception("STT: engine indisponivel para user=%s", current_user.get("id"))
            raise HTTPException(
                status_code=503,
                detail="transcricao indisponivel no momento; tente de novo em instantes",
            )
        return build_response(raw)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(src_path)
        if wav_path:
            with contextlib.suppress(OSError):
                os.unlink(wav_path)
