FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# ctranslate2 (faster-whisper) carrega cuBLAS/cuDNN por dlopen pelo nome
# da lib; nas wheels pip nvidia-* elas vivem em site-packages/nvidia/*/lib.
# Sem este LD_LIBRARY_PATH o CUDA falha e o engine cai p/ CPU (fallback
# existe, mas a GPU e o caminho preferencial do plano).
ENV LD_LIBRARY_PATH="/usr/local/lib/python3.12/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.12/site-packages/nvidia/cudnn/lib"

COPY app ./app
COPY tests ./tests
COPY scripts ./scripts

EXPOSE 3100

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "3100"]
