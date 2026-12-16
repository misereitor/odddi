"""Runner da app local do QA com o motor STT de mentira.

O motor real (faster-whisper) nao esta instalado no host e o modelo nao
pode ser baixado (gate de disco + proibicao de download no QA). O QA
precisa EXERCITAR o CAMINHO DE VOZ (a prova do `/api/stt` e a regra 16),
entao este runner substitui `app.stt.LocalWhisperEngine` por uma classe
que devolve um transcript fixo com um `avg_logprob` controlavel
(env QA_STT_TRANSCRIPT / QA_STT_AVG_LOGPROB).

NAO altera o produto: o runner vive fora do repo e so troca o motor
local em tempo de execucao.
"""
import os
import sys

sys.path.insert(0, "/opt/odddi-wt/fv-F3")

TRANSCRIT = os.environ.get(
    "QA_STT_TRANSCRIPT",
    "Hello, my name is Ana and I am fine, thank you.")
AVG_LOGPROB = float(os.environ.get("QA_STT_AVG_LOGPROB", "-0.05"))

import app.stt as stt  # noqa: E402


class FakeEngine:
    def transcribe(self, wav_path, language=None):
        return {
            "transcript": TRANSCRIT,
            "lang_detected": language or "en",
            "avg_logprob": AVG_LOGPROB,
            "device": "qa-mock",
        }


stt.LocalWhisperEngine = FakeEngine
stt._engine = FakeEngine()

import uvicorn  # noqa: E402
from app.main import app  # noqa: E402

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("QA_PORT", "3100")),
                log_level="info")
