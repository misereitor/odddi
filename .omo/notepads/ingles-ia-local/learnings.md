# learnings — ingles-ia-local

## Todo 8 (TTS dual, 2026-12-11)
- KokoroEngine: `synthesize()` segurando `threading.Lock` e chamando
  `_ensure_pipelines()` que pega o MESMO lock = deadlock silencioso na 1a
  sintese (processo em futex_wait, zero download, 20min). Sempre RLock
  quando um metodo publico chama outro que locka; o fake de teste nao pega
  isso — so a QA com engine real pega.
- `misaki[en]` baixa `en_core_web_sm` (spacy) EM RUNTIME p/ site-packages se
  ausente: furou o offline-LAN explodindo na 1a sintese. Bake na imagem
  (`python -m spacy download en_core_web_sm` no Dockerfile). Pesos do
  Kokoro continuam no volume modelos_voz (HF_HOME).
- torch no Dockerfile ANTES do requirements, da index CPU
  (`--index-url https://download.pytorch.org/whl/cpu torch==2.13.0+cpu`):
  sem isso o kokoro puxa torch PyPI com wheels CUDA (GBs). Gate de imagem
  ficou em 13.93/15 GiB — margem de ~1.1 GiB p/ builds futuros.
- Vozes HF (hexgrad/Kokoro-82M): af_* sao 11 femininas US (af_heart ok);
  pf_dora e a UNICA feminina PT-BR. Enumeracao em runtime via
  list_repo_files bateu com a API publica — ids do doc estao certos.
- PRE-EXISTENTE (nao e do Todo 8): tests/test_auth.py::test_tampered_token_401
  falha porque httpx 0.28.1 `cookies.set` sem domain cria segunda cookie e
  o header sai duplicado; servidor usa a valida (ultima) -> 200. auth.py
  intocado. Corrigir com domain="testserver" no set do teste.
- Chat 502 na 1a chamada com Ollama frio e o timeout de 60s do tutor no
  cold-load do gemma4 (pre-existente Todo 4): p/ QA de chat, aquecer o
  modelo antes ou aceitar ~21s quente. TTS nao participa disso.
