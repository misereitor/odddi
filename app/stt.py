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
  {transcript, lang_detected, confidence, needs_confirmation, device}
  (device = cuda|cpu|api que rodou; aditivo no Todo 10 p/ o bench de
  co-residencia provar qual device respondeu sem parsear log).
- confidence = clamp(exp(avg_logprob), 0, 1) com avg_logprob = media
  ponderada pela duracao dos segmentos. ATENCAO: isto NAO e uma
  probabilidade calibrada do Whisper (media de log-probs de tokens
  exponenciada); e so um sinal heuristico. needs_confirmation =
  confidence < 0.75: a UI (Todo 9) SEMPRE mostra a transcricao
  editavel e so envia ao chat apos confirmacao/edicao do aluno.
- Limites: max 25 MB (413) e 120 s de audio apos conversao (400);
  formato nao suportado/audio corrompido -> 400 sem stacktrace p/
  cliente. Arquivos temporarios sao apagados apos cada request.
- NAO: enviar audio p/ nuvem por padrao (provider API e o Todo 7,
  DESLIGADO por padrao — ver abaixo).

Adapter API (Todo 7, desligado por padrao):
- Interface unica transcribe(audio_path, language) com duas
  implementacoes: LocalWhisper (faster-whisper local, Todo 6) e
  ApiWhisper (POST {STT_API_BASE_URL}/audio/transcriptions compativel
  OpenAI, modelo STT_API_MODEL, default "whisper-1").
- Selecao: STT_PROVIDER=local (DEFAULT) | api, ou ?provider=local|api
  no POST (o query vence). Provider api SO ativa com TODAS as flags:
  STT_API_ENABLED=1, STT_API_KEY nao-vazia, STT_API_BASE_URL presente e
  STT_API_MONTHLY_BUDGET_BRL>0. Faltando qualquer uma: sem provider
  explicito o endpoint cai p/ local; ?provider=api -> 503 explicativo
  com ZERO chamadas de rede; /health sinaliza stt_provider=local.
- GET /api/stt/config (auth) expoe so booleanos dos flags + modelo
  (nunca o valor da chave/base/budget); anonimo -> 401.
- Falha da API (500/rede/parse): fallback p/ local EXATAMENTE 1x, aluno
  nunca ve 500 por esse caminho (falha local preserva o 503 do Todo 6).
- Toda chamada API grava 1 linha em api_usage (data, duracao, provider,
  ok|fallback, status HTTP) SEM conteudo (nunca transcript/audio).
"""

import atexit
import contextlib
import json
import logging
import math
import os
import select
import struct
import subprocess
import tempfile
import threading
import wave
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse

from app import db, scoring
from app.auth import get_current_user

logger = logging.getLogger(__name__)
if not logger.handlers:  # uvicorn nao expoe INFO da app por padrao
    _handler = logging.StreamHandler()
    _handler.setLevel(logging.INFO)
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)

router = APIRouter(prefix="/api", tags=["stt"])

DEFAULT_MODEL = "large-v3-turbo"
DEFAULT_LOCAL_ENGINE = "whisper"
DEFAULT_QWEN_ASR_MODEL = "Qwen/Qwen3-ASR-1.7B"
DEFAULT_QWEN_ASR_PYTHON = str(
    Path(__file__).resolve().parent.parent / ".venv-qwen-asr" / "bin" / "python"
)
QWEN_ASR_WORKER_SCRIPT = str(Path(__file__).resolve().parent / "qwen_asr_worker.py")
QWEN_ASR_STARTUP_TIMEOUT_SECONDS = 180
QWEN_ASR_REQUEST_TIMEOUT_SECONDS = 90
# Modelo default do provider API (compativel OpenAI). Documentado em
# .env.example; sobrescrevivel por STT_API_MODEL (ex.: gpt-4o-mini-transcribe
# num endpoint compativel que aceite esse id).
DEFAULT_API_MODEL = "whisper-1"
API_TIMEOUT_SECONDS = 60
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


class STTApiError(Exception):
    """Chamada ao provider API falhou (HTTP/rede/parse) -> fallback local 1x.

    `status` = HTTP retornado pela API, ou None se falhou antes disso
    (rede/parse). Nunca carrega transcript/audio (o log em api_usage e
    sem conteudo por construcao)."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def model_dir() -> str:
    return os.environ.get("STT_MODEL_DIR") or DEFAULT_MODEL_DIR


def model_name() -> str:
    return os.environ.get("STT_MODEL") or DEFAULT_MODEL


def configured_engine() -> str:
    """Motor local de STT: 'qwen_asr' ou 'whisper' (default)."""
    raw = (os.environ.get("STT_ENGINE") or DEFAULT_LOCAL_ENGINE).strip().lower()
    if raw in {"qwen_asr", "qwen3_asr", "qwen"}:
        return "qwen_asr"
    return "whisper"


def qwen_asr_model_name() -> str:
    return (os.environ.get("QWEN_ASR_MODEL") or DEFAULT_QWEN_ASR_MODEL).strip()


def qwen_asr_python() -> str:
    return (os.environ.get("QWEN_ASR_PYTHON") or DEFAULT_QWEN_ASR_PYTHON).strip()


def api_model_name() -> str:
    return os.environ.get("STT_API_MODEL") or DEFAULT_API_MODEL


def _budget_declared() -> bool:
    raw = (os.environ.get("STT_API_MONTHLY_BUDGET_BRL") or "").strip()
    if not raw:
        return False
    try:
        return float(raw) > 0
    except ValueError:
        return False


def configured_provider() -> str:
    """STT_PROVIDER normalizado: 'api' so com o valor exato; resto='local'."""
    raw = (os.environ.get("STT_PROVIDER") or "local").strip().lower()
    return "api" if raw == "api" else "local"


def api_provider_config() -> dict:
    """Estado PUBLICO dos flags do provider API (sem valores secretos).

    provider_api_available = TODAS as condicoes do plano: enabled=1,
    chave presente, base_url presente, budget>0. `missing` lista so os
    NOMES das envs faltantes (nunca valores) p/ o 503 explicativo.
    effective_provider = 'api' apenas se STT_PROVIDER=api E disponivel;
    em qualquer outro caso 'local' (fallback sinalizado no /health).
    """
    enabled = (os.environ.get("STT_API_ENABLED") or "").strip() == "1"
    has_key = bool((os.environ.get("STT_API_KEY") or "").strip())
    has_base = bool((os.environ.get("STT_API_BASE_URL") or "").strip())
    budget = _budget_declared()
    missing = []
    if not enabled:
        missing.append("STT_API_ENABLED=1")
    if not has_key:
        missing.append("STT_API_KEY")
    if not has_base:
        missing.append("STT_API_BASE_URL")
    if not budget:
        missing.append("STT_API_MONTHLY_BUDGET_BRL>0")
    available = enabled and has_key and has_base and budget
    provider = configured_provider()
    effective = "api" if (provider == "api" and available) else "local"
    return {
        "provider": provider,
        "effective_provider": effective,
        "stt_provider": effective,
        "provider_api_available": available,
        "api_enabled": enabled,
        "api_key_configured": has_key,
        "api_base_url_configured": has_base,
        "api_budget_declared": budget,
        "api_model": api_model_name(),
        "missing": missing,
    }


def provider_api_available() -> bool:
    return bool(api_provider_config()["provider_api_available"])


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
        # Todo 10 (aditivo): device que rodou (cuda/cpu/api); None nos
        # fakes de teste antigos que nao devolvem o campo.
        "device": raw.get("device"),
    }


def com_prova(resposta: dict, proof_id: str | None, text_hash: str | None) -> dict:
    """Adiciona as chaves do COMPROVANTE a resposta do `/api/stt`.

    As chaves sao **OMITIDAS (nunca `None`)**: sem comprovante emitido
    (sem `session_id`, ou `session_id` invalido) o corpo e byte-a-byte o
    SHAPE LEGADO (`transcript`, `lang_detected`, `confidence`,
    `needs_confirmation`, `device`) — porque
    `tests/test_stt_api.py` fixa o conjunto exato de chaves e o plano
    exige a suite verde em CADA commit.
    """
    saida = dict(resposta)
    if proof_id:
        saida["stt_proof_id"] = str(proof_id)
    if text_hash:
        saida["text_hash"] = str(text_hash)
    return saida


def emitir_prova(
    user_id: int,
    transcript: str,
    confidence: float | None,
    *,
    client_turn_id: str | None = None,
    session_id: int | None = None,
    now=None,
) -> tuple[str | None, str | None]:
    """Emite o COMPROVANTE de STT (todo 8 (g3)) e devolve
    `(stt_proof_id, text_hash)`.

    O `text_hash` e calculado NO SERVIDOR, no momento do STT, sobre o
    texto reconhecido normalizado (a MESMA normalizacao do
    `app.scoring.text_hash` — sem ela, um texto legitimo seria
    classificado como editado). O cliente NUNCA informa o hash.

    SEM `session_id` (ou com uma sessao que nao pertence ao usuario)
    NAO ha comprovante: a resposta fica no shape legado.
    """
    if session_id is None:
        return None, None
    sessao = db.get_session(int(user_id), int(session_id))
    if sessao is None:
        # Sessao inexistente OU alheia: sem prova (e sem 404 — o
        # `session_id` aqui e ADITIVO e opcional).
        return None, None
    hash_texto = scoring.text_hash(transcript)
    proof_id = db.create_stt_proof(
        user_id,
        hash_texto,
        confidence,
        client_turn_id=client_turn_id,
        session_id=int(session_id),
        now=now,
    )
    return proof_id, hash_texto


def _resposta_com_prova(
    raw: dict,
    current_user: dict,
    client_turn_id: str | None,
    session_id: int | None,
) -> dict:
    """A resposta publica do `/api/stt` COM o comprovante (quando ha).

    Sem `session_id` (ou com sessao invalida) o corpo e o SHAPE LEGADO
    byte-a-byte — as chaves `stt_proof_id`/`text_hash` sao OMITIDAS
    (nunca `None`).
    """
    resposta = build_response(raw)
    try:
        proof_id, hash_texto = emitir_prova(
            int(current_user["id"]),
            str(resposta.get("transcript") or ""),
            resposta.get("confidence"),
            client_turn_id=client_turn_id,
            session_id=session_id,
        )
    except Exception:
        logger.exception("STT: falha ao emitir o comprovante (a resposta volta sem prova)")
        return resposta
    return com_prova(resposta, proof_id, hash_texto)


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


# Nome da interface unica (Todo 7): LocalWhisper e o engine do Todo 6.
LocalWhisper = LocalWhisperEngine


class QwenASREngine:
    """STT local via Qwen3-ASR em worker residente num venv isolado.

    Evita conflito de versoes de `transformers` com OmniVoice mantendo o
    modelo residente na GPU/CPU em subprocesso persistente sobre JSON lines.
    """

    supports_context = True

    def __init__(
        self,
        python_bin: str | None = None,
        worker_script: str | None = None,
        startup_timeout: float | None = None,
        request_timeout: float | None = None,
    ):
        self._python_bin = python_bin
        self._worker_script = worker_script
        self._startup_timeout = (
            QWEN_ASR_STARTUP_TIMEOUT_SECONDS
            if startup_timeout is None
            else float(startup_timeout)
        )
        self._request_timeout = (
            QWEN_ASR_REQUEST_TIMEOUT_SECONDS
            if request_timeout is None
            else float(request_timeout)
        )
        self._proc = None
        self._device = None
        self._lock = threading.Lock()
        atexit.register(self.close)

    def _resolve_paths(self) -> tuple[str, str]:
        py = self._python_bin or qwen_asr_python()
        script = self._worker_script or QWEN_ASR_WORKER_SCRIPT
        return py, script

    @staticmethod
    def _readline_with_timeout(proc, timeout: float) -> str:
        stdout = proc.stdout
        if stdout is None:
            return ""
        ready, _, _ = select.select([stdout], [], [], timeout)
        if not ready:
            raise TimeoutError("tempo esgotado aguardando worker Qwen-ASR")
        return stdout.readline()

    def _kill_proc_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self._device = None
        if proc is None:
            return
        with contextlib.suppress(Exception):
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        if proc.poll() is None:
            with contextlib.suppress(Exception):
                proc.wait(timeout=2)
        if proc.poll() is None:
            with contextlib.suppress(Exception):
                proc.terminate()
                proc.wait(timeout=2)
        if proc.poll() is None:
            with contextlib.suppress(Exception):
                proc.kill()
                proc.wait(timeout=1)

    def close(self) -> None:
        with self._lock:
            self._kill_proc_locked()

    def _build_worker_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env.setdefault("QWEN_ASR_MODEL", qwen_asr_model_name())
        # Evita HF_HOME=/root/.cache/huggingface/hub (que causaria .../hub/hub/).
        hf_home = (env.get("HF_HOME") or "").strip()
        if hf_home:
            hf_path = Path(hf_home)
            if hf_path.name == "hub" or any(hf_path.glob("models--*")):
                env.pop("HF_HOME", None)
                env.setdefault("HF_HUB_CACHE", str(hf_path))
        return env

    def _ensure_worker_locked(self):
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        self._kill_proc_locked()
        py_bin, script_path = self._resolve_paths()
        if not Path(py_bin).is_file():
            raise STTEngineError(
                f"interpretador Qwen-ASR nao encontrado: {py_bin}"
            )
        if not Path(script_path).is_file():
            raise STTEngineError(
                f"worker Qwen-ASR nao encontrado: {script_path}"
            )
        logger.info(
            "Iniciando worker Qwen-ASR modelo=%s python=%s",
            qwen_asr_model_name(),
            py_bin,
        )
        try:
            proc = subprocess.Popen(
                [py_bin, script_path],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=None,
                text=True,
                bufsize=1,
                env=self._build_worker_env(),
            )
        except OSError as exc:
            raise STTEngineError(f"falha ao iniciar worker Qwen-ASR: {exc}") from exc
        self._proc = proc
        try:
            line = self._readline_with_timeout(proc, self._startup_timeout)
            if not line:
                raise STTEngineError("worker Qwen-ASR encerrou durante a inicializacao")
            hello = json.loads(line)
        except STTEngineError:
            self._kill_proc_locked()
            raise
        except Exception as exc:
            self._kill_proc_locked()
            raise STTEngineError(f"falha no handshake Qwen-ASR: {exc}") from exc
        if not isinstance(hello, dict) or not hello.get("ready"):
            err = hello.get("error") if isinstance(hello, dict) else "resposta invalida"
            self._kill_proc_locked()
            raise STTEngineError(f"worker Qwen-ASR nao ficou pronto: {err}")
        self._device = str(hello.get("device") or "cpu")
        logger.info(
            "STT: worker Qwen-ASR pronto device=%s model=%s",
            self._device,
            hello.get("model") or qwen_asr_model_name(),
        )
        return proc

    def _request_once_locked(
        self, wav_path: str, language: str | None, context: str | None
    ) -> dict:
        proc = self._ensure_worker_locked()
        req = {
            "wav_path": str(wav_path),
            "language": language,
            "context": (context or "").strip()[:300],
            # Fidelidade: a transcricao e' a fala LITERAL do aluno (com
            # gagueira, repeticoes e erros). O worker usa isso como
            # instrucao ao modelo, independente de QWEN_ASR_ALLOW_CONTEXT.
            "verbatim": True,
        }
        try:
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            line = self._readline_with_timeout(proc, self._request_timeout)
        except (BrokenPipeError, OSError, TimeoutError) as exc:
            self._kill_proc_locked()
            raise _WorkerPipeError(str(exc)) from exc
        if not line:
            self._kill_proc_locked()
            raise _WorkerPipeError("worker Qwen-ASR fechou stdout inesperadamente")
        try:
            payload = json.loads(line)
        except ValueError as exc:
            self._kill_proc_locked()
            raise STTEngineError(f"resposta invalida do Qwen-ASR: {exc}") from exc
        if not isinstance(payload, dict) or not payload.get("ok"):
            err = payload.get("error") if isinstance(payload, dict) else "erro desconhecido"
            raise STTEngineError(f"Qwen-ASR falhou: {err}")
        transcript = str(payload.get("transcript") or "").strip()
        return {
            "transcript": transcript,
            "lang_detected": payload.get("lang_detected"),
            "avg_logprob": -0.10 if transcript else -99.0,
            "device": payload.get("device") or self._device or "cpu",
        }

    def transcribe(
        self, wav_path, language=None, context: str | None = None
    ) -> dict:
        with self._lock:
            for attempt in range(2):
                try:
                    raw = self._request_once_locked(wav_path, language, context)
                    logger.info(
                        "STT: transcrito engine=qwen_asr device=%s lang=%s",
                        raw.get("device"),
                        language,
                    )
                    return raw
                except _WorkerPipeError as exc:
                    if attempt == 0:
                        logger.warning(
                            "STT: worker Qwen-ASR caiu (%s); reiniciando 1x", exc
                        )
                        continue
                    raise STTEngineError(
                        f"worker Qwen-ASR indisponivel apos retry: {exc}"
                    ) from exc


class _WorkerPipeError(Exception):
    """Falha de comunicacao/EOF com worker Qwen-ASR (elegivel a restart 1x)."""


class ApiWhisper:
    """Whisper via API compativel OpenAI (Todo 7, desligado por padrao).

    Mesma superficie de LocalWhisper.transcribe(wav_path, language):
    devolve o dict cru {transcript, lang_detected, avg_logprob, device}
    p/ build_response montar a MESMA resposta publica do local.

    POST {STT_API_BASE_URL}/audio/transcriptions (multipart: file wav,
    model=STT_API_MODEL|whisper-1, response_format=verbose_json,
    language quando nao-auto) com Authorization: Bearer $STT_API_KEY.
    Pede verbose_json p/ ter segments[].avg_logprob (confidence no mesmo
    padrao do local); sem segments, avg_logprob=0.0 (confidence 1.0 —
    heuristica do contrato, nao probabilidade calibrada). Qualquer
    falha (HTTP nao-200, rede, JSON invalido) -> STTApiError(status) e
    a rota cai p/ local 1x. Este metodo NAO loga transcript/audio.
    """

    def transcribe(self, wav_path, language=None) -> dict:
        base = (os.environ.get("STT_API_BASE_URL") or "").strip().rstrip("/")
        key = (os.environ.get("STT_API_KEY") or "").strip()
        if not base or not key:
            # Defesa em profundidade: a rota so chama com flags completas;
            # aqui tambem nunca sai p/ rede sem base+chave.
            raise STTApiError("provider API nao configurado (base/chave ausentes)")
        import httpx

        try:
            audio_bytes = Path(wav_path).read_bytes()
        except OSError as exc:
            raise STTApiError(f"nao foi possivel ler o audio convertido: {exc}") from exc
        form = {"model": api_model_name(), "response_format": "verbose_json"}
        if language:
            form["language"] = language
        try:
            with httpx.Client(timeout=API_TIMEOUT_SECONDS) as client:
                resp = client.post(
                    f"{base}/audio/transcriptions",
                    headers={"Authorization": f"Bearer {key}"},
                    files={"file": ("audio.wav", audio_bytes, "audio/wav")},
                    data=form,
                )
                if resp.status_code == 400 and "response_format" in resp.text:
                    # Nem todo provedor aceita verbose_json: json simples
                    # ainda devolve o texto (sem segments/idioma).
                    form["response_format"] = "json"
                    resp = client.post(
                        f"{base}/audio/transcriptions",
                        headers={"Authorization": f"Bearer {key}"},
                        files={"file": ("audio.wav", audio_bytes, "audio/wav")},
                        data=form,
                    )
        except httpx.HTTPError as exc:
            raise STTApiError(f"falha de rede p/ provider API: {exc}") from exc
        if resp.status_code != 200:
            raise STTApiError(
                f"provider API respondeu {resp.status_code}",
                status=int(resp.status_code),
            )
        try:
            payload = resp.json()
        except ValueError as exc:
            raise STTApiError(
                "provider API respondeu JSON invalido", status=int(resp.status_code)
            ) from exc
        if not isinstance(payload, dict) or "text" not in payload:
            raise STTApiError(
                "provider API respondeu sem campo 'text'", status=int(resp.status_code)
            )
        return {
            "transcript": str(payload.get("text") or ""),
            "lang_detected": payload.get("language") or language,
            "avg_logprob": _avg_logprob_from_segments(payload.get("segments")),
            "device": "api",
        }


def _avg_logprob_from_segments(segments) -> float:
    """Media ponderada de avg_logprob dos segments (0.0 se nao houver)."""
    if not isinstance(segments, list) or not segments:
        return 0.0
    weighted_sum, total_weight = 0.0, 0.0
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        try:
            weight = float(seg.get("end", 0) or 0) - float(seg.get("start", 0) or 0)
            value = float(seg.get("avg_logprob", 0) or 0)
        except (TypeError, ValueError):
            continue
        if weight <= 0:
            weight = 1.0
        weighted_sum += value * weight
        total_weight += weight
    return weighted_sum / total_weight if total_weight else 0.0


def _record_api_usage_safely(duration, outcome, status, provider="api") -> None:
    """1 linha em api_usage por chamada API; falha de log nao derruba o STT
    (transcript ja obtido/fallback em curso), mas e logada como warning."""
    try:
        db.record_api_usage(
            duration_sec=duration, provider=provider, outcome=outcome, status=status
        )
    except Exception as exc:  # tabela ausente/banco travado: nunca 500 p/ aluno
        logger.warning("STT: falha ao gravar api_usage (%s)", exc)


_engine = None
_engine_lock = threading.Lock()


def get_engine():
    """Singleton do engine local (testes substituem app.stt._engine)."""
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                if configured_engine() == "qwen_asr":
                    _engine = QwenASREngine()
                else:
                    _engine = LocalWhisperEngine()
    return _engine


def _transcribe_local(engine, wav_path: str, engine_lang, context: str | None = None) -> dict:
    if getattr(engine, "supports_context", False):
        return engine.transcribe(wav_path, engine_lang, context=context)
    return engine.transcribe(wav_path, engine_lang)


def convert_to_wav16k(src_path: str) -> str:
    """ffmpeg: qualquer formato aceito -> wav 16 kHz mono temporario.

    Devolve o path do wav (caller apaga). AudioConversionError se o
    ffmpeg nao decodificar a entrada (corrompido/renomeado)."""
    fd, dst = tempfile.mkstemp(prefix="stt-", suffix=".wav")
    os.close(fd)
    # O audio ORIGINAL nunca e' alterado: so a copia enviada ao ASR passa
    # por um filtro leve. `STT_DENOISE=0` devolve o wav cru (fidelidade
    # maxima para depurar); o padrao remove ruido de fundo sem mexer na
    # fala do aluno.
    denoise = (os.environ.get("STT_DENOISE") or "1").strip().lower() not in (
        "0", "false", "off", "nao", "não",
    )
    filtros = ["highpass=f=80,afftdn=nf=-30"] if denoise else []
    args = [
        "ffmpeg", "-y", "-v", "error", "-i", src_path,
        "-vn", "-ac", "1", "-ar", "16000",
    ]
    if filtros:
        args += ["-af", filtros[0]]
    args += ["-f", "wav", dst]
    try:
        proc = subprocess.run(
            args,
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


def measure_speech_metrics(wav_path: str, transcript: str) -> dict:
    """Mede duracao total, trecho ativo de fala (inicio->fim sem silencio) e ritmo."""
    total_sec = wav_duration_seconds(wav_path) or 0.0
    active_sec = total_sec
    try:
        with wave.open(wav_path, "rb") as wf:
            rate = wf.getframerate() or 16000
            sampwidth = wf.getsampwidth()
            nchannels = wf.getnchannels() or 1
            raw_frames = wf.readframes(wf.getnframes())
        if sampwidth == 2 and nchannels == 1 and raw_frames:
            n_samples = len(raw_frames) // 2
            samples = struct.unpack(f"<{n_samples}h", raw_frames[: n_samples * 2])
            win = max(160, int(rate * 0.02))  # janelas de 20 ms
            rms_list = []
            for i in range(0, len(samples), win):
                chunk = samples[i : i + win]
                if not chunk:
                    continue
                sq = sum(s * s for s in chunk) / len(chunk)
                rms_list.append(math.sqrt(sq))
            if rms_list:
                peak = max(rms_list)
                thresh = max(250.0, peak * 0.08)
                voiced = [idx for idx, val in enumerate(rms_list) if val >= thresh]
                if voiced:
                    active_sec = max(
                        0.15, (voiced[-1] - voiced[0] + 1) * (win / float(rate))
                    )
    except (wave.Error, EOFError, OSError, struct.error):
        active_sec = total_sec

    words = [w for w in str(transcript or "").strip().split() if w]
    word_count = len(words)
    wps = round(word_count / active_sec, 2) if active_sec >= 0.15 and word_count else 0.0
    if word_count >= 2 and wps >= 3.2:
        pace = "fast"
    elif word_count >= 2 and wps <= 1.2:
        pace = "slow"
    else:
        pace = "steady"

    return {
        "duration_sec": round(float(total_sec), 2),
        "active_sec": round(float(active_sec), 2),
        "word_count": word_count,
        "words_per_sec": wps,
        "pace": pace,
    }


def _stt_json_response(payload: dict, wav_path: str) -> JSONResponse:
    metrics = measure_speech_metrics(wav_path, str(payload.get("transcript") or ""))
    headers = {
        "X-Speech-Duration-Sec": str(metrics["duration_sec"]),
        "X-Speech-Active-Sec": str(metrics["active_sec"]),
        "X-Speech-Word-Count": str(metrics["word_count"]),
        "X-Speech-Wps": str(metrics["words_per_sec"]),
        "X-Speech-Pace": str(metrics["pace"]),
    }
    return JSONResponse(content=payload, headers=headers)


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


@router.get("/stt/config")
def stt_config_endpoint(current_user: dict = Depends(get_current_user)):
    """Flags do provider API p/ a UI (Todo 9): so booleanos + modelo.

    provider_api_available=true e a unica condicao p/ mostrar o seletor
    "API (teste)". Nunca expoe valor de STT_API_KEY/STT_API_BASE_URL/
    budget — apenas estado configurado/sim-nao. Anonimo -> 401 via
    get_current_user.
    """
    return api_provider_config()


@router.post("/stt")
def stt_endpoint(
    current_user: dict = Depends(get_current_user),
    file: UploadFile | None = File(default=None, description="audio webm/ogg/wav/mp3"),
    audio: UploadFile | None = File(default=None, description="alias de 'file'"),
    lang: str = Query(default="auto", pattern="^(auto|en|pt)$"),
    provider: str | None = Query(default=None, pattern="^(local|api)$"),
    client_turn_id: str | None = Query(default=None, max_length=64),
    session_id: int | None = Query(default=None),
    context: str | None = Query(default=None, max_length=300),
):
    upload = file if file is not None else audio
    if upload is None:
        raise HTTPException(status_code=422, detail="campo 'file' (multipart) é obrigatório")
    # Todo 7: selecao do provider. ?provider= explicito vence o env.
    # ?provider=api sem TODAS as flags -> 503 explicativo ANTES de ler/
    # converter o arquivo: ZERO chamadas de rede (e zero engine local).
    cfg = api_provider_config()
    requested = provider if provider is not None else cfg["provider"]
    if provider == "api" and not cfg["provider_api_available"]:
        raise HTTPException(
            status_code=503,
            detail=(
                "provider API não disponível: faltam "
                + ", ".join(cfg["missing"])
                + "; configure as envs do STT via API ou use ?provider=local"
            ),
        )
    use_api = requested == "api" and cfg["provider_api_available"]
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="formato não suportado: envie áudio webm, ogg, wav ou mp3",
        )

    data = upload.file.read(MAX_AUDIO_BYTES + 1)
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="áudio excede o limite de 25MB")
    if not data:
        raise HTTPException(status_code=400, detail="áudio vazio")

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
                detail="não foi possível decodificar o áudio (arquivo inválido ou corrompido)",
            )
        except STTEngineError:
            raise HTTPException(
                status_code=503,
                detail="transcrição indisponível no momento; tente de novo em instantes",
            )
        duration = wav_duration_seconds(wav_path)
        if duration is not None and duration > MAX_AUDIO_SECONDS:
            raise HTTPException(
                status_code=400,
                detail=f"áudio excede o limite de {MAX_AUDIO_SECONDS}s",
            )
        engine_lang = _lang_param_to_engine(lang)
        if use_api:
            try:
                raw = ApiWhisper().transcribe(wav_path, engine_lang)
            except STTApiError as exc:
                _record_api_usage_safely(duration, "fallback", exc.status)
                logger.warning(
                    "STT: provider API falhou (status=%s); fallback p/ local 1x (user=%s)",
                    exc.status, current_user.get("id"),
                )
                try:
                    raw = _transcribe_local(
                        get_engine(), wav_path, engine_lang, context=context
                    )
                except STTEngineError:
                    logger.exception(
                        "STT: fallback local apos falha da API indisponivel user=%s",
                        current_user.get("id"),
                    )
                    raise HTTPException(
                        status_code=503,
                        detail="transcrição indisponível no momento; tente de novo em instantes",
                    )
            except Exception as exc:  # inesperado: mesmo fallback 1x, nunca 500 cru
                _record_api_usage_safely(duration, "fallback", None)
                logger.warning(
                    "STT: provider API erro inesperado (%s); fallback p/ local 1x",
                    exc,
                )
                try:
                    raw = _transcribe_local(
                        get_engine(), wav_path, engine_lang, context=context
                    )
                except STTEngineError:
                    raise HTTPException(
                        status_code=503,
                        detail="transcrição indisponível no momento; tente de novo em instantes",
                    )
            else:
                _record_api_usage_safely(duration, "ok", 200)
            return _stt_json_response(
                _resposta_com_prova(raw, current_user, client_turn_id, session_id),
                wav_path,
            )
        try:
            raw = _transcribe_local(
                get_engine(), wav_path, engine_lang, context=context
            )
        except STTEngineError:
            logger.exception("STT: engine indisponivel para user=%s", current_user.get("id"))
            raise HTTPException(
                status_code=503,
                detail="transcrição indisponível no momento; tente de novo em instantes",
            )
        _record_api_usage_safely(duration, "ok", 200, provider="stt:local")
        return _stt_json_response(
            _resposta_com_prova(raw, current_user, client_turn_id, session_id),
            wav_path,
        )
    finally:
        with contextlib.suppress(OSError):
            os.unlink(src_path)
        if wav_path:
            with contextlib.suppress(OSError):
                os.unlink(wav_path)
