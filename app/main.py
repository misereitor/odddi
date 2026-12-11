import os
import urllib.request

from fastapi import FastAPI

app = FastAPI()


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
    return {"status": "ok", "llm": llm}
