"""Cliente LLM multi-provedor via HTTP stdlib (Ollama + APIs OpenAI-compatíveis).

Provedores suportados via `LLM_PROVIDER`:
- `ollama` (padrão retrocompatível): `/api/chat` no Ollama local.
- `xkiro`: `https://api.xkiro.com/v1/chat/completions` (default `z-ai/glm-5.3-flash-free`).
- `openai`: `https://api.openai.com/v1/chat/completions` (default `gpt-4o-mini`).
- `google` / `gemini`: `https://generativelanguage.googleapis.com/v1beta/openai/chat/completions` (default `gemini-2.5-flash`).
- `deepseek`: `https://api.deepseek.com/v1/chat/completions` (default `deepseek-chat`).
- `groq`: `https://api.groq.com/openai/v1/chat/completions` (default `llama-3.3-70b-versatile`).
- `openrouter`: `https://openrouter.ai/api/v1/chat/completions` (default `google/gemini-2.5-flash`).
- `openai_compat` / `api`: endpoint genérico compatível com OpenAI (`LLM_BASE_URL` + `LLM_API_KEY`).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_TIMEOUT_SECONDS = 60
DEFAULT_MAX_TOKENS = 1024
DEFAULT_REASONING_MAX_TOKENS = 2048
DEFAULT_TEMPERATURE = 0.4
DEFAULT_MODEL_COOLDOWN_SECONDS = 60
DEFAULT_MODEL_TIMEOUT_SECONDS = 20
DEFAULT_FALLBACK_BUDGET_SECONDS = 45
USER_AGENT = "odddi-tutor/1.0"

# Cadeia de reserva dos modelos gratuitos do xKiro, do mais rapido/estavel
# para os demais (medidos com uma chamada curta no mesmo endpoint). O
# `TUTOR_MODEL`/`LLM_MODEL` continua sendo o primario; estes so entram
# quando o primario falha (503, timeout, resposta vazia etc.). Dá para
# sobrescrever/desligar com `LLM_FALLBACK_MODELS` (lista separada por virgula).
DEFAULT_XKIRO_FALLBACK_MODELS = (
    "qwen/qwen3.5-omni-flash:free",
    "qwen/qwen3-omni-flash:free",
    "qwen/qwen3.7-max:free",
    "qwen/qwen3.7-flash:free",
    "qwen/qwen3.6-plus:free",
    "qwen/qwen3.8-max-preview:free",
    "qwen/qwen3.7-plus:free",
    "qwen/qwen3.8-max:free",
    "qwen/qwen-plus-2025-07-28:free",
    "qwen/qwen3.6-27b:free",
    "qwen/qwen3.6-35b-a3b:free",
    "qwen/qwen3.8-omni-flash:free",
    "qwen/qwen3.5-flash:free",
    "qwen/qwen3.5-omni-plus:free",
    "qwen/qwen3-vl-plus:free",
    "qwen/qwen3-max:free",
    "qwen/qwen3.6-max-preview:free",
    "qwen/qwen3.5-397b-a17b:free",
    "qwen/qwen3.5-plus:free",
    "qwen/qwen3-coder-plus:free",
    "subquadratic/subq-savant-1.4:free",
    "stealth/iceman:free",
)

# Modelos que falharam recentemente por (provider, base_url, modelo). Evita
# pagar a latencia do 503 em toda mensagem enquanto o modelo segue fora.
_MODEL_FAILURES: dict[tuple[str, str, str], float] = {}
_MODEL_FAILURES_LOCK = threading.Lock()

PROVIDERS: dict[str, dict] = {
    "ollama": {
        "kind": "ollama",
        "default_base_url": "http://llm:11434",
        "default_model": "gemma4:12b",
        "key_envs": (),
    },
    "xkiro": {
        "kind": "openai_compat",
        "default_base_url": "https://api.xkiro.com/v1",
        "default_model": "z-ai/glm-5.3-flash-free",
        "key_envs": ("LLM_API_KEY", "XKIRO_API_KEY"),
    },
    "openai": {
        "kind": "openai_compat",
        "default_base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "key_envs": ("LLM_API_KEY", "OPENAI_API_KEY"),
    },
    "google": {
        "kind": "openai_compat",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-2.5-flash",
        "key_envs": ("LLM_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"),
    },
    "deepseek": {
        "kind": "openai_compat",
        "default_base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "key_envs": ("LLM_API_KEY", "DEEPSEEK_API_KEY"),
    },
    "groq": {
        "kind": "openai_compat",
        "default_base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
        "key_envs": ("LLM_API_KEY", "GROQ_API_KEY"),
    },
    "openrouter": {
        "kind": "openai_compat",
        "default_base_url": "https://openrouter.ai/api/v1",
        "default_model": "google/gemini-2.5-flash",
        "key_envs": ("LLM_API_KEY", "OPENROUTER_API_KEY"),
    },
    "openai_compat": {
        "kind": "openai_compat",
        "default_base_url": "",
        "default_model": "",
        "key_envs": ("LLM_API_KEY", "OPENAI_API_KEY"),
    },
}

PROVIDER_ALIASES: dict[str, str] = {
    "gemini": "google",
    "api": "openai_compat",
}


class LLMConnectionError(Exception):
    """LLM fora do ar/timeout/configuração inválida -> rota responde 502."""

    def __init__(self, message: str = "", *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def _raw_provider() -> str:
    raw = (os.environ.get("LLM_PROVIDER") or "ollama").strip().lower()
    return PROVIDER_ALIASES.get(raw, raw or "ollama")


def configured_provider() -> str:
    """Retorna o nome normalizado do provedor de LLM (desconhecido cai em ollama)."""
    prov = _raw_provider()
    return prov if prov in PROVIDERS else "ollama"


def is_api_provider() -> bool:
    """True quando o LLM usa uma API externa em vez do Ollama local."""
    return configured_provider() != "ollama"


def resolve_base_url(provider: str | None = None) -> str:
    """Retorna a URL base resolvida sem barra final."""
    prov = provider or configured_provider()
    spec = PROVIDERS.get(prov, PROVIDERS["ollama"])
    env_url = (os.environ.get("LLM_BASE_URL") or "").strip()
    url = env_url or spec["default_base_url"]
    return url.rstrip("/")


def resolve_model(provider: str | None = None) -> str:
    """Retorna o ID do modelo configurado ou o padrão do provedor."""
    prov = provider or configured_provider()
    spec = PROVIDERS.get(prov, PROVIDERS["ollama"])
    model = (
        (os.environ.get("TUTOR_MODEL") or "").strip()
        or (os.environ.get("LLM_MODEL") or "").strip()
        or spec["default_model"]
    )
    return model


def resolve_model_candidates(provider: str | None = None) -> list[str]:
    """Lista ordenada de modelos para tentar: primario + fallbacks.

    `LLM_FALLBACK_MODELS` (variavel de ambiente) sobrescreve os fallbacks:
    valores separados por virgula/ponto-e-virgula/quebra de linha. Lista
    vazia explicita (`LLM_FALLBACK_MODELS=`) desliga a cadeia; ausente usa
    `DEFAULT_XKIRO_FALLBACK_MODELS` para o provedor xkiro.
    """
    prov = provider or configured_provider()
    ordered: list[str] = []
    primary = resolve_model(prov)
    if primary:
        ordered.append(primary)
    if "LLM_FALLBACK_MODELS" in os.environ:
        raw = os.environ.get("LLM_FALLBACK_MODELS") or ""
        extras = [m.strip() for m in re.split(r"[,;\n]+", raw) if m.strip()]
    elif prov == "xkiro":
        extras = list(DEFAULT_XKIRO_FALLBACK_MODELS)
    else:
        extras = []
    for model in extras:
        if model and model not in ordered:
            ordered.append(model)
    return ordered


def _env_seconds(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    try:
        value = float(raw) if raw else float(default)
    except (TypeError, ValueError):
        value = float(default)
    return max(0.0, value)


def _model_cooldown_seconds() -> float:
    return _env_seconds("LLM_MODEL_COOLDOWN_SECONDS", DEFAULT_MODEL_COOLDOWN_SECONDS)


def _model_timeout_seconds() -> float:
    return max(1.0, _env_seconds("LLM_MODEL_TIMEOUT_SECONDS", DEFAULT_MODEL_TIMEOUT_SECONDS))


def _fallback_budget_seconds() -> float:
    return max(1.0, _env_seconds("LLM_FALLBACK_BUDGET_SECONDS", DEFAULT_FALLBACK_BUDGET_SECONDS))


def _model_failure_key(provider: str, base_url: str, model: str) -> tuple[str, str, str]:
    return (provider, (base_url or "").rstrip("/"), model)


def reset_model_failures() -> None:
    """Limpa o cache de cooldown (util em testes/administracao)."""
    with _MODEL_FAILURES_LOCK:
        _MODEL_FAILURES.clear()


def _order_candidates(provider: str, base_url: str, candidates: list[str]) -> list[str]:
    cooldown = _model_cooldown_seconds()
    if cooldown <= 0 or not candidates:
        return list(candidates)
    now = time.monotonic()
    with _MODEL_FAILURES_LOCK:
        active = [
            model
            for model in candidates
            if _MODEL_FAILURES.get(_model_failure_key(provider, base_url, model), 0.0) <= now
        ]
    # Se TODOS estao em cooldown, tenta a ordem original mesmo assim para
    # nunca deixar a Mia sem resposta quando o cooldown expirar em breve.
    return active or list(candidates)


def _mark_model_failure(provider: str, base_url: str, model: str, exc: LLMConnectionError) -> None:
    status = getattr(exc, "status_code", None)
    # 400/401/403 costumam ser erro de requisicao/chave: nao adianta insistir
    # nem colocar o modelo em cooldown por isso.
    if status in (400, 401, 403):
        return
    cooldown = _model_cooldown_seconds()
    if cooldown <= 0:
        return
    key = _model_failure_key(provider, base_url, model)
    with _MODEL_FAILURES_LOCK:
        _MODEL_FAILURES[key] = time.monotonic() + cooldown


def _mark_model_success(provider: str, base_url: str, model: str) -> None:
    key = _model_failure_key(provider, base_url, model)
    with _MODEL_FAILURES_LOCK:
        _MODEL_FAILURES.pop(key, None)


def resolve_api_key(provider: str | None = None) -> str:
    """Busca a primeira chave de API não vazia para o provedor."""
    prov = provider or configured_provider()
    spec = PROVIDERS.get(prov, PROVIDERS["ollama"])
    for env_name in spec.get("key_envs", ()):
        val = (os.environ.get(env_name) or "").strip()
        if val:
            return val
    return ""


def _validate_http_url(url: str) -> str:
    """Garante esquema http/https e host válido para evitar SSRF via esquemas locais."""
    cleaned = (url or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise LLMConnectionError("URL do LLM inválida: use http:// ou https://")
    return cleaned


def _extract_content(body) -> str:
    """Extrai o texto de resposta no formato Ollama ou OpenAI Chat Completions."""
    if not isinstance(body, dict):
        raise LLMConnectionError("resposta do LLM em formato inesperado")

    choices = body.get("choices") or []
    if choices and isinstance(choices[0], dict):
        msg = choices[0].get("message") or {}
        content = msg.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            partes = [
                p.get("text", "")
                for p in content
                if isinstance(p, dict) and isinstance(p.get("text"), str)
            ]
            joined = "".join(partes)
            if joined:
                return joined

    msg = body.get("message")
    if isinstance(msg, dict) and isinstance(msg.get("content"), str):
        return msg["content"]

    if isinstance(body.get("content"), str):
        return body["content"]

    raise LLMConnectionError("resposta do LLM em formato inesperado")


def _post_json(url: str, payload: dict, headers: dict, timeout: float) -> dict:
    """Executa 1 POST JSON e retorna o corpo decodificado, tratando erros HTTP/rede."""
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise LLMConnectionError(
            f"HTTP {exc.code} do provedor LLM", status_code=exc.code
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise LLMConnectionError(str(exc)) from exc


def _call_ollama(base_url: str, model: str, messages, max_tokens: int, timeout: float) -> str:
    url = _validate_http_url(base_url) + "/api/chat"
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {"num_predict": max_tokens},
    }
    body = _post_json(
        url,
        payload,
        {"Content-Type": "application/json", "User-Agent": USER_AGENT},
        timeout,
    )
    return _extract_content(body)


def _call_openai_compat(
    provider: str,
    base_url: str,
    model: str,
    api_key: str,
    messages,
    max_tokens: int,
    timeout: float,
    temperature: float,
    json_mode: bool = False,
) -> str:
    validated_base = _validate_http_url(base_url)
    if not api_key:
        raise LLMConnectionError(
            f"Chave de API ausente para o provedor LLM '{provider}'"
        )
    if not model:
        raise LLMConnectionError(
            f"Modelo não configurado para o provedor LLM '{provider}'"
        )

    endpoint = (
        validated_base
        if validated_base.endswith("/chat/completions")
        else validated_base + "/chat/completions"
    )
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "User-Agent": USER_AGENT,
    }
    effort = (os.environ.get("LLM_REASONING_EFFORT") or "").strip().lower()
    if not effort and provider == "xkiro" and model.endswith("-free"):
        effort = "low"

    effective_max_tokens = int(max_tokens)
    if effort:
        try:
            reasoning_floor = int(
                os.environ.get("LLM_REASONING_MAX_TOKENS") or DEFAULT_REASONING_MAX_TOKENS
            )
        except (TypeError, ValueError):
            reasoning_floor = DEFAULT_REASONING_MAX_TOKENS
        effective_max_tokens = max(effective_max_tokens, reasoning_floor)

    payload: dict = {
        "model": model,
        "messages": messages,
        "max_tokens": effective_max_tokens,
        "temperature": temperature,
    }
    if effort:
        payload["reasoning_effort"] = effort
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    body = None
    for _ in range(3):
        try:
            body = _post_json(endpoint, payload, headers, timeout)
            break
        except LLMConnectionError as exc:
            if not (getattr(exc, "status_code", None) == 400 or "HTTP 400" in str(exc)):
                raise
            # Alguns endpoints rejeitam reasoning_effort ou response_format com HTTP 400.
            if "reasoning_effort" in payload:
                payload.pop("reasoning_effort", None)
                continue
            if "response_format" in payload:
                payload.pop("response_format", None)
                continue
            raise
    if body is None:
        raise LLMConnectionError("HTTP 400 do provedor LLM", status_code=400)
    content = _extract_content(body)
    if not isinstance(content, str) or not content.strip():
        raise LLMConnectionError("resposta vazia do provedor LLM")
    return content


def _registrar_uso_llm(provider, model, outcome, status, duracao):
    """1 linha em api_usage por tentativa de modelo; nunca derruba o chat."""
    try:
        from . import db

        db.record_api_usage(
            duration_sec=duracao,
            provider=f"llm:{provider}:{model}",
            outcome=outcome,
            status=status,
        )
    except Exception:
        pass


def call_llm_chat(
    messages,
    *,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    temperature: float = DEFAULT_TEMPERATURE,
    json_mode: bool = False,
) -> str:
    """Envia mensagens ao provedor LLM configurado e retorna o texto da resposta.

    Em provedores OpenAI-compatíveis tenta o modelo primário e, se ele falhar
    (HTTP 5xx/429/timeout/resposta vazia/etc.), percorre os fallbacks em ordem.
    Modelos que falharam ficam em cooldown curto para as próximas mensagens
    irem direto ao primeiro que estiver funcionando.
    """
    raw_prov = _raw_provider()
    if raw_prov not in PROVIDERS:
        raise LLMConnectionError(f"Provedor LLM não suportado: '{raw_prov}'")

    spec = PROVIDERS[raw_prov]
    base_url = resolve_base_url(raw_prov)

    if spec["kind"] == "ollama":
        model = resolve_model(raw_prov)
        return _call_ollama(base_url, model, messages, max_tokens, timeout)

    api_key = resolve_api_key(raw_prov)
    if not api_key:
        raise LLMConnectionError(
            f"Chave de API ausente para o provedor LLM '{raw_prov}'"
        )
    candidates = resolve_model_candidates(raw_prov)
    if not candidates:
        raise LLMConnectionError(
            f"Modelo não configurado para o provedor LLM '{raw_prov}'"
        )

    ordered = _order_candidates(raw_prov, base_url, candidates)
    usar_orcamento = len(ordered) > 1
    deadline = time.monotonic() + _fallback_budget_seconds() if usar_orcamento else None
    ultimo_erro: LLMConnectionError | None = None
    for model in ordered:
        inicio_tentativa = time.monotonic()
        attempt_timeout = timeout
        if usar_orcamento and deadline is not None:
            restante = deadline - time.monotonic()
            if restante <= 0:
                break
            attempt_timeout = min(timeout, _model_timeout_seconds(), restante)
        try:
            content = _call_openai_compat(
                raw_prov,
                base_url,
                model,
                api_key,
                messages,
                max_tokens,
                attempt_timeout,
                temperature,
                json_mode=json_mode,
            )
        except LLMConnectionError as exc:
            ultimo_erro = exc
            _mark_model_failure(raw_prov, base_url, model, exc)
            _registrar_uso_llm(
                raw_prov, model, "fallback",
                getattr(exc, "status_code", None),
                time.monotonic() - inicio_tentativa,
            )
            # Chave invalida/sem permissao: trocar de modelo nao resolve.
            if getattr(exc, "status_code", None) in (401, 403):
                raise
            continue
        _mark_model_success(raw_prov, base_url, model)
        _registrar_uso_llm(
            raw_prov, model, "ok", 200, time.monotonic() - inicio_tentativa
        )
        return content
    if ultimo_erro is not None:
        raise ultimo_erro
    raise LLMConnectionError("nenhum modelo LLM disponível")


def health_status() -> str:
    """Retorna 'reachable' ou 'down' sem gastar créditos em provedores externos."""
    raw_prov = _raw_provider()
    if raw_prov not in PROVIDERS:
        return "down"
    base_url = resolve_base_url(raw_prov)
    if raw_prov == "ollama":
        try:
            validated = _validate_http_url(base_url)
            with urllib.request.urlopen(validated + "/api/tags", timeout=2) as resp:
                if resp.status == 200:
                    return "reachable"
        except Exception:
            return "down"
        return "down"

    try:
        _validate_http_url(base_url)
    except LLMConnectionError:
        return "down"
    if not resolve_api_key(raw_prov) or not resolve_model(raw_prov):
        return "down"
    return "reachable"
