# Decisao de modelo + runtime — benchmark local (Todo 1)

Gerado por `python3 scripts/bench_models.py --out .omo/evidence/bench-todo1.json` em 2026-12-11T15:23:10.671296+00:00. Numeros LOCAIS desta maquina (nunca blog/corpus).

## Host

- GPU: NVIDIA GeForce RTX 3060 | Ollama: 0.33.2 @ http://127.0.0.1:11434 (options.num_ctx=8192 em toda chamada; servico do host tem default 16384, MAX_LOADED=3, NUM_PARALLEL=2, flash-attention + KV q8_0 ja ligados)
- Disco antes: 93.5 GiB livres em `/` (gate: so baixar/puxar se projetado apos >= 25 GiB)
- Dir. real de modelos do servico Ollama: `/usr/share/ollama/.ollama/models` (systemctl show ollama User=ollama home=/usr/share/ollama -> $HOME/.ollama/models); GGUF resolvido via manifest `manifests/registry.ollama.ai/library/<modelo>/<tag>` -> layer `model` -> `blobs/sha256-<digest>`.

## Regra aplicada (literal)

- **Elegivel** = `rubric>=16/20` E `>=2/4` acertos em CADA categoria E `vram<=9000MiB` (ctx 8192, sozinho — reserva >=3GB p/ faster-whisper CUDA co-residir) E `ttft<=2000ms`.
- **Vencedor** = maior tok/s entre elegiveis (desempate: menor TTFT).
- **llama.cpp vira default SOMENTE se** no mesmo modelo/quant tiver tok/s >=15% maior que Ollama E TTFT nao pior que +10%; senao default = Ollama.
- Rubrica: 20 casos (categorias: cognato_falso, ordem_pergunta, preposicao, tempo_verbal, vocabulario), score = mediana de 3 rodadas; passa so com similaridade de tokens normalizados >=0.8 E todos os keywords E explanation_pt com >=2 stopwords PT e menos palavras EN que PT.

## Candidatos (Ollama, um por vez, 1 warmup descartado + 3 medicoes)

| modelo | quant | TTFT med (ms) | tok/s med | VRAM (MiB) | rubrica/20 (med 3) | por categoria (med) | elegivel |
|---|---|---|---|---|---|---|---|
| qwen2.5:14b | Q4_K_M | 46 | 34.4 | 10049 | 2 | cognato_falso:0/4, ordem_pergunta:0/4, preposicao:0/4, tempo_verbal:1/4, vocabulario:1/4 | NAO |
| gemma4:12b | Q4_K_M | 108 | 38.0 | 8601 | 16 | cognato_falso:2/4, ordem_pergunta:4/4, preposicao:4/4, tempo_verbal:3/4, vocabulario:3/4 | SIM |
| gemma4:e4b | Q4_K_M | 41 | 75.0 | 4455 | 11 | cognato_falso:1/4, ordem_pergunta:3/4, preposicao:2/4, tempo_verbal:3/4, vocabulario:2/4 | NAO |
| ministral-3:14b | Q4_K_M | 37 | 35.7 | 10009 | 1 | cognato_falso:0/4, ordem_pergunta:0/4, preposicao:0/4, tempo_verbal:0/4, vocabulario:1/4 | NAO |
| gemma3:12b | Q4_K_M | 108 | 38.8 | 9265 | 14 | cognato_falso:1/4, ordem_pergunta:4/4, preposicao:3/4, tempo_verbal:3/4, vocabulario:3/4 | NAO |

Detalhe por candidato (checks de elegibilidade, runs de TTFT/tok-s/rubrica, VRAM base antes/depois do unload): `.omo/evidence/bench-todo1.json`.

## Vencedor (modelo): `gemma4:12b`

Maior tok/s (38.0) entre elegiveis; rubrica 16/20; VRAM 8601 MiB; TTFT 108 ms. Checks: rubric>=16=ok, >=2/4 em cada categoria=ok, vram<=9000MiB=ok, ttft<=2000ms=ok

## Mesmo modelo/quant nos 2 runtimes (ctx 8192)

| runtime | fonte | TTFT med (ms) | tok/s med | VRAM (MiB) | rubrica/20 |
|---|---|---|---|---|---|
| Ollama | ollama-host | 108 | 38.0 | 8601 | 16 |
| llama.cpp docker-run | docker-run | 93 | 37.9 | 8185 | 16 |

## Decisao de runtime (regra 15% / +10% aplicada aos numeros acima)

- docker_run (docker-run): tok/s -0.5% vs Ollama (exige >=+15%); TTFT -14.5% vs Ollama (exige nao pior que +10%) -> nao qualifica
- **DEFAULT: `ollama`**

## Pins / proveniencia

- llama.cpp docker-run: `ghcr.io/ggml-org/llama.cpp:server-cuda@sha256:5bb779a449a18d8f4333e9814e887746342fe555c528f5eabc92b2093e32673a` (digest pinado; args: `-m <GGUF> -c 8192 -fa on --cache-type-k q8_0 --cache-type-v q8_0 -ngl 99`, porta 127.0.0.1:18080, mmproj=nao) — ROTULADO docker-run, nunca nativo.
- GGUF do vencedor: `/usr/share/ollama/.ollama/models/blobs/sha256-1278394b693672ac2799eadc9a83fd98259a6a88a40acfb1dcaa6c6fc895a606` (sha256:1278394b693672ac2799eadc9a83fd98259a6a88a40acfb1dcaa6c6fc895a606, 7381382048 bytes), montado read-only.
- llama.cpp NATIVO: DESVIO — binario oficial linux-x64 CUDA (release b13171, ubuntu) INCOMPATIVEL com o host: exige GLIBC_2.38/GLIBCXX_3.4.32, host tem GLIBC 2.35 (Ubuntu 22.04); ver version_probe_stderr. Por isso os timings llama.cpp deste bench sao docker-run (rotulados), nao nativos.
- Gate de disco: livres antes=93.5 GiB; imagem docker ja presente localmente (sem pull novo) = True; nenhum download deixou livres projetados <25 GiB.

## Reproducao / QA

- Happy: rodar o comando 2x seguidas — a 2a reproduz o mesmo vencedor neste doc.
- Failure: matar o container/processo de TESTE llama.cpp (nunca o servico Ollama de producao) e re-rodar (`--llama-mode external`) — exit !=0 com erro claro e este doc com hash inalterado (`scripts/bench_models.py` so escreve o doc no sucesso total).
- Cleanup: container de teste removido, modelos Ollama descarregados (VRAM volta a base ~9MiB), porta 18080 livre.

