import os
import urllib.request
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import auth, db, learning, stt, tutor


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    yield


app = FastAPI(lifespan=lifespan)
app.include_router(auth.router)
app.include_router(learning.router)
app.include_router(tutor.router)
app.include_router(stt.router)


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
    return {
        "status": "ok",
        "llm": llm,
        "stt_provider": effective,
        "provider": effective,
        "provider_api_available": stt_cfg["provider_api_available"],
    }
