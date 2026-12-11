import os
import urllib.request
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import auth, db, learning, stt, tts, tutor


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    # Todo 8: teto do cache de TTS (default 500 MB) aplicado no startup,
    # best-effort — falha de limpeza nunca derruba a app.
    tts.cleanup_cache()
    yield


app = FastAPI(lifespan=lifespan)
app.include_router(auth.router)
app.include_router(learning.router)
app.include_router(tutor.router)
app.include_router(stt.router)
app.include_router(tts.router)


@app.get("/health")
def health():
    base = os.environ.get("LLM_BASE_URL", "http://llm:11434").rstrip("/")
    llm = "down"
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=2) as resp:
            if resp.status == 200:
                llm = "reachable"
    except Exception:
        llm = "down"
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
        "llm": llm,
        "stt_provider": effective,
        "provider": effective,
        "provider_api_available": stt_cfg["provider_api_available"],
        "tts_enabled": tts.is_enabled(),
        "tts_voices": {
            "en": tts.voice_for_lang("en"),
            "pt": tts.voice_for_lang("pt"),
        },
    }
