import json
import logging
import os
import re
import threading
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from app import admin, auth, career, career_admin, db, learning, llm, stt, tts, tutor

STATIC_DIR = Path(__file__).resolve().parent / "static"
# Logger do uvicorn (INFO visivel no log do container); o logger do
# modulo ficaria preso no WARNING default e o warmup sumiria do log.
logger = logging.getLogger("uvicorn.error")

# R2 (f): warmup do LLM no startup — o 1o chat a frio estourava o
# timeout de 60s do tutor (502). Timeout generoso: o load a frio do
# gemma4:12b do bind :ro ja mediu ~68s (Todo 10).
WARMUP_TIMEOUT_SECONDS = 180


def warmup_model_name() -> str:
    return llm.resolve_model()


def warmup_enabled() -> bool:
    return os.environ.get("LLM_WARMUP", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


def warmup_llm_once(timeout: float = WARMUP_TIMEOUT_SECONDS) -> bool:
    """POST /api/generate 'hi' p/ carregar o modelo Ollama. Nunca levanta:
    LLM fora do ar so vira log (o chat segue respondendo 502 amigavel)."""
    if llm.is_api_provider():
        logger.info("warmup LLM ignorado: provider externo (%s)", llm.configured_provider())
        return True
    model = warmup_model_name()
    base = llm.resolve_base_url()
    payload = {
        "model": model,
        "prompt": "hi",
        "stream": False,
        "keep_alive": "30m",
    }
    req = urllib.request.Request(
        base + "/api/generate",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read()
            status = resp.status
        logger.info("warmup LLM ok: modelo=%s status=%s", model, status)
        return True
    except Exception as exc:  # noqa: BLE001 — warmup nunca derruba a app
        logger.warning("warmup LLM falhou (modelo=%s): %s", model, exc)
        return False


def spawn_llm_warmup() -> None:
    """Thread daemon de warmup: nunca bloqueia o startup."""
    if llm.is_api_provider():
        logger.info("warmup LLM ignorado: provider externo (%s)", llm.configured_provider())
        return
    if not warmup_enabled():
        logger.info("warmup LLM desligado (LLM_WARMUP)")
        return
    threading.Thread(
        target=warmup_llm_once, daemon=True, name="llm-warmup"
    ).start()
    logger.info("warmup LLM iniciado em segundo plano")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    from app import career_expansion, career_pilot, career_sequence
    career_pilot.seed_empty_catalog()
    career_pilot.install_next_levels()
    career_expansion.install()
    career_sequence.install()
    # Todo 8: teto do cache de TTS (default 500 MB) aplicado no startup,
    # best-effort — falha de limpeza nunca derruba a app.
    tts.cleanup_cache()
    # R2 (f): aquece o modelo em background p/ o 1o chat nao estourar.
    spawn_llm_warmup()
    yield


app = FastAPI(lifespan=lifespan)
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(career.router)
app.include_router(career_admin.router)
app.include_router(learning.router)
app.include_router(tutor.router)
app.include_router(stt.router)
app.include_router(tts.router)


# --- Frontend estatico (Todo 9): HTML/CSS/JS puros, zero CDN externo.
# Paginas protegidas exigem a sessao (cookie do Todo 3) NO SERVIDOR:
# sem login, / /plano e /progresso redirecionam p/ /login (302) —
# a guarda no cliente (app.js, via /api/auth/me) e so reforco.


_PREFIX_RE = re.compile(r"^/[a-zA-Z0-9_-]{1,32}$")


def _forwarded_prefix(request: Request) -> str:
    raw = (request.headers.get("x-forwarded-prefix") or "").strip().rstrip("/")
    if not raw or not _PREFIX_RE.match(raw):
        return ""
    return raw


def _serve_html(request: Request, filename: str):
    prefix = _forwarded_prefix(request)
    if not prefix:
        return FileResponse(STATIC_DIR / filename, media_type="text/html")
    html = (STATIC_DIR / filename).read_text(encoding="utf-8")
    meta_tag = f'<meta name="app-base" content="{prefix}">'
    html = html.replace("<head>", f"<head>\n{meta_tag}", 1)
    html = re.sub(
        r'(\b(?:href|src|action)=["\'])(/(?!/))',
        rf"\g<1>{prefix}\2",
        html,
    )
    return HTMLResponse(content=html)


def _pagina_protegida(request: Request, filename: str):
    prefix = _forwarded_prefix(request)
    try:
        auth.get_current_user(request)
    except HTTPException:
        return RedirectResponse(url=f"{prefix}/login", status_code=302)
    return _serve_html(request, filename)


@app.get("/login")
def pagina_login(request: Request):
    return _serve_html(request, "login.html")


@app.get("/")
def pagina_inicio(request: Request):
    return _pagina_protegida(request, "index.html")


@app.get("/conversa")
def pagina_conversa(request: Request):
    return _pagina_protegida(request, "conversa.html")


@app.get("/onboarding")
def pagina_onboarding(request: Request):
    return _pagina_protegida(request, "onboarding.html")


@app.get("/plano")
def pagina_plano(request: Request):
    return _pagina_protegida(request, "plano.html")


@app.get("/progresso")
def pagina_progresso(request: Request):
    return _pagina_protegida(request, "progresso.html")


@app.get("/privacidade")
def pagina_privacidade(request: Request):
    return _pagina_protegida(request, "privacidade.html")


@app.get("/admin")
def pagina_admin(request: Request):
    return _pagina_protegida(request, "admin.html")


# --- PWA (R4): manifesto e service worker na RAIZ (escopo "/"). O mount
# /static nao serve p/ o SW: um SW em /static/sw.js so controlaria
# /static/. Nada de /api/ passa pelo SW (ver app/static/sw.js).

@app.get("/manifest.webmanifest")
def manifesto_pwa(request: Request):
    prefix = _forwarded_prefix(request)
    if not prefix:
        return FileResponse(
            STATIC_DIR / "manifest.webmanifest",
            media_type="application/manifest+json",
        )
    data = json.loads((STATIC_DIR / "manifest.webmanifest").read_text(encoding="utf-8"))
    data["start_url"] = f"{prefix}/"
    data["scope"] = f"{prefix}/"
    for icon in data.get("icons") or []:
        if isinstance(icon, dict) and isinstance(icon.get("src"), str) and icon["src"].startswith("/"):
            icon["src"] = f"{prefix}{icon['src']}"
    return Response(
        content=json.dumps(data, ensure_ascii=False),
        media_type="application/manifest+json",
    )


@app.get("/sw.js")
def service_worker(request: Request):
    prefix = _forwarded_prefix(request)
    if not prefix:
        return FileResponse(
            STATIC_DIR / "sw.js",
            media_type="application/javascript",
            headers={"Service-Worker-Allowed": "/"},
        )
    js = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")
    for p in ("/static/", "/api/", "/sw.js", "/manifest.webmanifest", "/offline.html"):
        js = js.replace(f'"{p}', f'"{prefix}{p}')
    return Response(
        content=js,
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": f"{prefix}/"},
    )


@app.get("/offline.html")
def pagina_offline():
    # Pagina simples do fallback offline do SW (sem dados, sem sessao).
    return FileResponse(STATIC_DIR / "offline.html", media_type="text/html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/health")
def health():
    llm_state = llm.health_status()
    # Todo 7: sinaliza o provider de STT efetivo. Sem TODAS as flags da
    # API (ou com STT_PROVIDER != api) isto e "local" — aliases
    # stt_provider/provider com o mesmo valor, que e o contrato do
    # /api/stt/config. Nenhum valor secreto aqui, so o estado.
    stt_cfg = stt.api_provider_config()
    effective = stt_cfg["effective_provider"]
    # Todo 8 (aditivo, contrato anterior intacto): estado do TTS dual.
    # tts_enabled=false sinaliza o modo gracioso do /api/tts/reply.
    return {
        "status": "ok",
        "llm": llm_state,
        "llm_provider": llm.configured_provider(),
        "llm_model": llm.resolve_model(),
        "stt_provider": effective,
        "stt_engine": stt.configured_engine(),
        "provider": effective,
        "provider_api_available": stt_cfg["provider_api_available"],
        "tts_enabled": tts.is_enabled(),
        "tts_provider": tts.configured_provider(),
        "tts_voices": {
            "en": tts.voice_for_lang("en"),
            "pt": tts.voice_for_lang("pt"),
        },
    }
