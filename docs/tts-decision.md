# Decisao de TTS dual nativo — EN (tutor) + PT-BR (explicacoes) (Todo 8)

Data da decisao: 2026-12-11. Plano: `.omo/plans/ingles-ia-local.md` l.169-177 (GAP-5/IS-3).
Regra: nunca voz EN lendo PT nem vice-versa; sem nuvem/edge-tts como padrao.

## 1. Inspecao SOMENTE LEITURA de /opt/tts/kokoro (antes de instalar qualquer coisa)

Inspecionado em 2026-12-11, somente leitura (nenhum arquivo alterado):

- `/opt/tts/kokoro/` contem: `venv/` (5.2G), `benchmark_kokoro.py`,
  `test_kokoro_ptbr.py`, `teste_kokoro_ptbr.wav` (324K) e saidas de teste
  (`kokoro.txt/.srt/.vtt/.tsv/.json`).
- O venv NAO tem pesos: nenhum `.pt`/`.pth`/`.bin`/`.onnx` na arvore fora do
  venv. Os pesos do Kokoro-82M sao baixados em runtime do HF
  (`hexgrad/Kokoro-82M`) para o cache do `huggingface_hub` de quem roda.
- Versoes provadas la (`venv/bin/pip list`): `kokoro 0.9.4`, `misaki 0.9.4`,
  `torch 2.13.0`, `soundfile 0.14.0`, `numpy 2.5.1`, `transformers 5.14.1`.
- `test_kokoro_ptbr.py` (producao deles): `KPipeline(lang_code="p")` +
  `voice="pf_dora"` gera wav PT-BR a 24000 Hz — prova de que o build
  `kokoro==0.9.4` tem voz PT-BR utilizavel neste host.

## 2. Decisao de reuso: NAO reusar /opt/tts via volume

Reusar via volume read-only NAO e o caminho (e o plano ja antecipava):

1. Pesos ausentes: nao ha nada p/ montar alem do venv alheio; montar o venv
   inteiro (5.2G, atado ao Python/libs do host deles) dentro da nossa imagem
   e fragil e exigiria mexer no ambiente/codigo de producao de outro projeto.
2. `/opt/tts` e producao de outro servico: mandato read-only absoluto.
3. O caminho suportado e instalar o pacote pinado na NOSSA imagem e deixar o
   `huggingface_hub` baixar pesos/vozes p/ o volume DESTE projeto
   (`modelos_voz`), sob o gate de disco.

## 3. O que entra na imagem do app (pinado)

- `kokoro==0.9.4` (PyPI, mesma versao provada em `/opt/tts/kokoro`) em
  `requirements.txt`. Puxa `misaki[en]>=0.9.4` (G2P EN via spacy +
  `espeakng-loader`, que embute a lib espeak-ng — sem apt) e `transformers`.
- `torch==2.13.0+cpu` instalado ANTES do `requirements.txt` no `Dockerfile`,
  da index CPU `https://download.pytorch.org/whl/cpu`. Sem isso o pip
  puxaria o torch do PyPI com wheels CUDA (varios GB) — aqui o TTS e
  CPU-only por decisao: 82M parametros nao disputam VRAM com LLM/STT.
- Device fixo `cpu` no `KModel` (nunca `cuda`, mesmo com GPU reservada no
  compose p/ STT/LLM).

## 4. Pipelines, custo de carga e onde ficam os pesos

- 1 `KModel` (Kokoro-82M) compartilhado + 2 `KPipeline`
  (`lang_code="a"` = en-US p/ o tutor; `lang_code="p"` = pt-br p/ as
  explicacoes). Um modelo so: carregar 2 copias dobraria RAM sem ganho.
- Pesos/vozes: `HF_HOME=/models/voice/hf` (volume `modelos_voz` do compose),
  baixados na 1a sintese apos o gate `scripts/check-budget.sh`:
  `kokoro-v1_0.pth` (~330 MB) + `config.json` + packs `voices/<id>.pt`.
  Nada de modelo fora do volume; a imagem nao embute pesos.
- Carga: lazy na 1a chamada (com lock) — latencia da 1a sintese inclui
  download (se cache frio) + init dos 2 pipelines; as seguintes sao so
  inferencia CPU. Tempos medidos na QA do Todo 8: ver secao 8.
- RAM: ~82M params em float32 + pipelines/G2P ficam na casa de ~1–2 GiB;
  sem VRAM. Concorrencia: 1 sintese por vez (lock no engine).

## 5. Vozes enumeradas em runtime e ids EXATOS escolhidos

Enumeradas em 2026-12-11 via API do HF
(`GET https://huggingface.co/api/models/hexgrad/Kokoro-82M/tree/main/voices`),
e reenumeradas em runtime pelo engine a cada carga (best-effort, so log):

- `af_*` (en-US feminino): `af_alloy`, `af_aoede`, `af_bella`, `af_heart`,
  `af_jessica`, `af_kore`, `af_nicole`, `af_nova`, `af_river`, `af_sarah`,
  `af_sky`.
- `pf_*` (pt-BR feminino): `pf_dora` (unica feminina PT-BR do repo).
- Masculinas no repo: `am_*` (en-US), `pm_alex`/`pm_santa` (pt-BR).

Escolhidos (fixos por idioma, sobrescreviveis por env `TTS_VOICE_EN` /
`TTS_VOICE_PT`, nunca cruzados):

| lang | pipeline | voz EXATA | familia |
|---|---|---|---|
| `en` | `a` (en-US) | `af_heart` | `af_*` feminina US |
| `pt` | `p` (pt-BR) | `pf_dora` | `pf_*` feminina BR |

`af_heart` e a voz feminina US padrao do Kokoro 0.9.4; `pf_dora` e a voz
PT-BR ja provada em `/opt/tts/kokoro/test_kokoro_ptbr.py`. Como o Kokoro
0.9.4 TEM voz PT-BR utilizavel, o fallback Piper NAO e necessario (fica
documentado como plano B: comando/venv isolado + voz `pt_BR`, GPL) — e
proibido voz EN lendo PT ou vice-versa em qualquer caminho.

## 6. Contrato de app/tts.py

- `POST /api/tts` (auth cookie) `{text, lang:"en"|"pt"}` -> wav 24 kHz
  (`audio/wav`, headers `X-TTS-Voice`/`X-TTS-Lang` com o id exato usado).
  Texto vazio (so espacos) = 400; >1000 chars = 400 (a UI quebra por frase).
  Lang invalido = 422 (pydantic).
- `POST /api/tts/reply` (auth) `{reply_en, explanation_pt|null}` ->
  `{en_audio_url, pt_audio_url|null, tts_off, en_voice, pt_voice}` p/ a UI
  tocar os dois separadamente. Campo vazio/nulo -> url `null` daquele lado.
- `GET /api/tts/audio/{arquivo}` (auth) serve o wav do cache; desconhecido
  = 404.
- Cache em volume: `<TTS_CACHE_DIR>/<sha256(lang|voz|texto)[:32]>.wav`
  (`TTS_CACHE_DIR` default `/models/voice/tts-cache`). A 2a chamada igual
  reutiliza o arquivo (sem regenerar). Teto default 500 MB
  (`TTS_CACHE_MAX_MB`): limpeza dos mais antigos no startup (lifespan) e
  apos cada escrita nova, ate caber no teto.
- `TTS_ENABLED=0` (qualquer `0/false/no/off`): `/api/tts` = 503 gracioso;
  `/api/tts/reply` = 200 com urls `null` e `tts_off=true`; o chat do Todo 4
  nao depende deste modulo e continua funcionando. Falha de engine vira
  503 no `/api/tts` e url `null` no lado correspondente do `/api/tts/reply`
  — nunca 500 cru, nunca quebra a conversa.

## 7. Gate de disco no momento da decisao

`bash scripts/check-budget.sh` em 2026-12-11 (antes de qualquer download):
espaco livre em `/` = 90122125312 bytes (>= 25 GiB, OK); imagens Docker =
118178041347 bytes, crescimento 10314807485 <= 15 GiB vs baseline (OK).
Exit 0. Os pesos do Kokoro (~380 MB com vozes) entram SOMENTE no volume
`modelos_voz` apos esse gate.

## 8. Medicoes da QA (2026-12-11, execucao do Todo 8)

- Build `ingles-ia-local-app` (torch 2.13.0+cpu + kokoro 0.9.4 +
  misaki[en]/spacy + `en_core_web_sm` 3.8.0 baked p/ operar offline):
  gate pos-build OK — crescimento das imagens de 13,926,097,528 bytes (<= 15 GiB),
  livres em `/` ~86.4 GB (>= 25 GiB). Margem de imagem apertada: builds
  futuros que crescam >1.1 GiB estouram o teto do gate.
- 1a sintese com pesos frios (fixtures): 23.6s no total, incluindo o
  download do `kokoro-v1_0.pth` + vozes p/ o volume (ficam em
  `/models/voice/hf/hub/models--hexgrad--Kokoro-82M`) e a geracao dos
  2 wavs de referencia (EN 3.77s, PT 3.48s de audio).
- 1o `/api/tts/reply` EN+PT com pesos ja no volume (pipelines frios):
  6.72s; 2a chamada identica (cache): 0.00s. Wavs servidos: RIFF,
  24000 Hz, ~1.9s cada. Sem uso de VRAM pelo TTS (CPU-only confirmado
  no log `device=cpu`).
- Enumeracao em runtime no log do app bateu com a secao 5:
  `{'en': [af_alloy, af_aoede, af_bella, af_heart, af_jessica, af_kore,
  af_nicole, af_nova, af_river, af_sarah, af_sky], 'pt': [pf_dora]}`.
- Fixture da QA: 1a chamada ao chat com o Ollama frio estourou o
  timeout de 60s do tutor (502 gracioso do Todo 4, pre-existente, nada
  a ver com TTS); com o modelo quente, chat respondeu 200 em ~21s com
  o TTS ligado E com `TTS_ENABLED=0`.

## 9. Reproducao

1. `bash scripts/check-budget.sh` (exit 0)
2. `docker compose build app && docker compose up -d app`
3. Login, depois:
   `curl -b cookies.txt -X POST localhost:3100/api/tts/reply -H 'content-type: application/json' -d '{"reply_en":"Hello! How are you?","explanation_pt":"Ola! Tudo bem?"}'`
4. `python3 scripts/gen_tts_fixtures.py` (dentro do container, com o volume
   montado) regenera `tests/fixtures/audio/tts_en_ref.wav` e
   `tts_pt_ref.wav`.
