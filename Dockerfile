FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
# TTS (Todo 8): torch CPU-only ANTES do requirements — sem isto o kokoro
# puxaria o torch do PyPI (wheels CUDA, varios GB + VRAM). Ver
# docs/tts-decision.md (torch==2.13.0+cpu, mesma serie provada em /opt/tts).
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.13.0+cpu
RUN pip install --no-cache-dir -r requirements.txt
# G2P EN do misaki baixa o modelo spacy en_core_web_sm EM RUNTIME p/ os
# site-packages se nao estiver na imagem: bake aqui p/ o TTS funcionar
# offline na LAN (os pesos do Kokoro seguem no volume, ver abaixo).
RUN python -m spacy download en_core_web_sm

# ctranslate2 (faster-whisper) carrega cuBLAS/cuDNN por dlopen pelo nome
# da lib; nas wheels pip nvidia-* elas vivem em site-packages/nvidia/*/lib.
# Sem este LD_LIBRARY_PATH o CUDA falha e o engine cai p/ CPU (fallback
# existe, mas a GPU e o caminho preferencial do plano).
ENV LD_LIBRARY_PATH="/usr/local/lib/python3.12/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.12/site-packages/nvidia/cudnn/lib"

# TTS (Todo 8): pesos/vozes do Kokoro SOMENTE no volume modelos_voz
# (/models/voice/hf), nunca na imagem. Download so apos o gate de disco.
ENV HF_HOME="/models/voice/hf"

COPY app ./app
COPY tests ./tests
COPY scripts ./scripts
COPY docs ./docs
# R4: testes leem .env.example/compose.yaml (bind padrao + LLM_WARMUP).
COPY .env.example compose.yaml ./

EXPOSE 3100

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "3100"]
