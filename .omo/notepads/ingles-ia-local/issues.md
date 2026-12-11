# issues — ingles-ia-local

## Todo 6 (STT local) — achados
- av 19.x quebra faster-whisper 1.2.1 (`metadata_errors` removido do av.open): pinado `av==18.1.1` em requirements.txt. QA live pegou (TypeError em toda transcricao).
- Excecao no retry de fallback cuda->cpu virava 500 cru do framework; agora embrulhada em STTEngineError -> 503. Regressao coberta em tests/test_stt.py.
- CUDA em imagem slim: wheels nvidia-cublas/cudnn-cu12 instalam mas ctranslate2 nao acha `libcublas.so.12` sem LD_LIBRARY_PATH apontando p/ site-packages/nvidia/{cublas,cudnn}/lib (ENV no Dockerfile). Sem isso o fallback cpu/int8 funciona (logado), mas GPU e preferencial.
- edge-tts do host (7.2.8) -> 403 do servico Bing; 7.4.2 funciona. Fixtures sinteticas geradas so no venv descartavel; wavs versionados (limitacao: sintetico != sotaque real; WER EN sintetico=0.0).
- Campo multipart do POST /api/stt: `file` (alias `audio` aceito). Contrato definido aqui p/ o Todo 9.
- venv ad-hoc em /tmp mostrou falha espuria de cookie em test_auth (deriva starlette); suite no python do sistema: 70/70.
