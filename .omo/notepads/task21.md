# todo 21 — smoke end-to-end com o Ollama local real — SKIPPED (registro de build ausente)

## Desfecho

**`SKIPPED (registro de build `commit → image ID` ausente para o commit
`d51ce95`; esta onda não tem gate de build)`**

Nenhum `up` foi executado. Nenhum download, nenhum build, nenhum toque na
rede. O **preflight inteiro foi executado e provado** — as 5 contra-variantes
foram recusadas, e o gate que dispara o SKIPPED é o ÚLTIMO (registro de
build), depois de todas as outras provas passarem.

## Por que SKIPPED e não PASS

Esta onda **não tem gate de build**: o `Dockerfile` roda `apt-get`, `pip` e
baixa o modelo spaCy ⇒ `docker build` = download de rede (proibido). O
vínculo `commit → image ID` só é verificável por um **registro pré-existente**
no repo, criado quando a imagem foi construída.

Varredura rigorosa (todo JSON do repo, exigindo um arquivo com UM commit E
um image ID):
- `ls .omo/evidence/build*` → **inexistente**;
- `grep -rn '"commit"|"git_commit"|commit_sha' .omo --include='*.json'` →
  **zero** (nenhum JSON do repo tem sequer um campo `commit`);
- o único JSON que cita uma imagem (`bench-todo1.json`) é o bench do
  **llama.cpp** (`llama_cpp.docker_run.image = ghcr.io/ggml-org/llama.cpp:...`),
  **não** é a imagem da app e **não** tem commit.

`Created`/`Id` + HEAD limpo **não bastam** (o `Dockerfile` copia `app/`).
Fabricar o registro seria uma mentira → PASS falso. Daí o SKIPPED honesto.

## O que o preflight provou (tudo PASS)

| Prova | Resultado |
|---|---|
| Gate de disco (bytes exatos) | 43.891.277.824 B ≥ 26.843.545.600 B → **PASS** |
| Recusa com 25 GiB − 1 byte | `SKIPPED (disco insuficiente: …)` — **aborta antes do `up`** |
| Auto-teste do gate | RECUSA 26.843.545.599 / ACEITA 26.843.545.600 / ACEITA +1 |
| Perfil `ollama` ativo (`config --profiles`) | `ollama` presente → OK |
| Config resolvido (sanitizado) | 1 publicação de porta, `127.0.0.1:3199`, ≠ 3100/3000/443/80/8000 |
| Outros serviços publicando porta | **nenhum** (`llm` só `expose: 11434`) |
| Volume do banco | `dados_db_smoke_20261215t200000` (novo); `dados_db`/`modelos_voz` **ausentes** |
| Mount de voz | **ausente** (smoke de TEXTO) |
| `pull_policy` | `never` em **todos** os serviços |
| `DB_PATH` | `/data/db/smoke-20261215t200000.db` (sem `app.db`) |
| Rede | `smoke` com `internal: true`; `app` e `llm` nela; nenhuma não-interna |
| Perfil `llama` | `llm-llama` **ausente** do config resolvido |
| `services.app.image` | `ingles-ia-local-app:latest` (fixada), sem `build:` |
| Provedores | `STT_PROVIDER=local`, `STT_API_ENABLED=0`, `STT_API_KEY` redigido, `TTS_ENABLED=0`, `LLM_BASE_URL=http://llm:11434`, `TUTOR_MODEL=gemma4:12b` |
| Imagem ollama pinada | `sha256:f20f6fefe882b1a162f5a0fb1db92d0709b21fa7ba82efbf86405dcb7d6d1c1b`, created `2026-08-28T20:08:42` |
| Imagem da app | `sha256:3b13627ffeeacdda95cee939fd388b6c9167032cc58afd13fa4f127d4f8d4dcd`, created `2026-12-11T22:36:05`, 4.175 GB |
| Manifest + blobs `gemma4:12b` | OK no source efetivo `/usr/share/ollama/.ollama/models`: `config` + **4 layers**, sha256 RECALCULADO de cada blob |
| `git rev-parse HEAD` / `git diff --stat` | commit + checkout limpo |
| `audit_prod.sh --read-only` | **exit 0** (PASS) |
| Grep de segredo na evidência | **0 ocorrências** (grep real do shell) |

## Contra-testes de recusa (todos recusaram; `up` NÃO executado)

| Variante | Recusa | exit |
|---|---|---|
| (a) bridge comum (sem `internal: true`), **mesmas** variáveis e **mesmo** `pull_policy: never` | 4 divergências: nenhuma rede internal, `app` e `llm` em rede não-interna | **1** |
| (b) `LLM_BASE_URL=https://api.openai.com` | `env LLM_BASE_URL = 'https://api.openai.com'` | **1** |
| (c) `TTS_ENABLED=1` | `env TTS_ENABLED = '1'` | **1** |
| (d) porta não isolável (3000 = WAHA) | `porta publicada = 3000 (porta PROIBIDA)` | **1** |
| (e) imagem local ausente | `SKIPPED (imagem local da app ausente: …)` | **10** |
| (f) disco com 25 GiB − 1 byte | `SKIPPED (disco insuficiente: 26843545599 bytes livres < 26843545600 …)` | **10** |

O contra-teste (a) é o que **prova** que a checagem não passa só porque as
variáveis de provedor estão fixadas: com as **mesmas** variáveis e o **mesmo**
`pull_policy: never`, a rede bridge comum é recusada.

## As três tags `!override` — prova empírica

Mesmos conteúdo, **sem** as tags → o Compose **concatena**:

```
app.ports   = [3100 (do compose.yaml), 3199 (do smoke)]   # 2 publicações
app.volumes = [dados_db_smoke, modelos_voz]                 # voz MONTADA
```

Com as três tags juntas → **1** publicação (`127.0.0.1:3199`) e **zero**
mount de voz. Sem `!override` o preflight reprovaria sempre.

## Detalhes técnicos que custaram tempo (não repetir)

- **Nome do projeto Compose**: precisa ser minúsculo — `smoke-estudo-<ts>` com
  `ts` em minúsculas (`20261215t200000`). Com `T` maiúsculo o Docker
  recusa: *"must consist only of lowercase alphanumeric characters…"*.
- **`!reset` vs `!override`**: `!reset` **apaga** a chave herdada (serve para
  `build:` e para as chaves de topo); `!override` **substitui** a lista.
  Para o volume do banco: `dados_db_smoke: !override {name: "${SMOKE_DB_VOLUME}"}`
  — sem o `!override`, `dados_db` e `modelos_voz` do projeto padrão ficam.
- **`networks` no serviço**: precisa ser `!override {smoke: null}` para o
  serviço **sair** da rede bridge padrão (que tem egress).
- **`llm-llama`**: `profiles: !override ["smoke-perfil-inativo"]` — trocar o
  *nome* do perfil garante que ele nunca entre no config resolvido, mesmo se
  alguém mexer no `COMPOSE_PROFILES`.
- **O grep de segredo do briefing tem falso-positivo estrutural**:
  `sk-[A-Za-z0-9]` casa com o **nome do próprio arquivo de evidência**
  ("ta-sk-21" contém "sk-2") e `api[_-]?key['"]? *[:=] *[^<]` casa com
  `STT_API_KEY: ""` e com `STT_API_KEY: <redacted>` (o ` *` casa o espaço).
  ⇒ o valor redigido **sem espaço depois do `:`** (`STT_API_KEY:<redacted>`)
  **e** o nome do arquivo **não transcrito** no corpo. Resultado: 0 ocorrências.
  (O `[^<]` do grep é line-based; o `re` do Python é diferente — espelhar o
  grep linha a linha ao verificar.)
- **`local` dentro de função**: `local v="$1"` seguido de `local out="...$v..."`
  dá *"unbound variable"* com `set -u` — declare `v` **antes** de `out`.

## Estado do projeto padrão (intocado, provado)

- Nenhum container de `ingles-ia-local` antes nem depois;
  `docker compose -p ingles-ia-local ps` vazio nos dois momentos.
- `app.db` do volume `ingles-ia-local_dados_db`: **mesmo sha256**
  (`be91c21ef822…`), mesmo tamanho, mesmo mtime.
- `ingles-ia-local_dados_db` e `ingles-ia-local_modelos_voz`: **mesmo**
  `CreatedAt`.
- `docker images --digests` **idêntico** antes/depois (nenhum pull/build).
- Smoke não deixou container, volume nem rede para trás.

## Não verificado

- **Voz contínua em aparelho Android: não verificado — requer aparelho real.**
- O smoke **não valida voz**: `TTS_ENABLED=0`, `STT_API_ENABLED=0`,
  `STT_PROVIDER=local`. STT e TTS não são exercitados (Kokoro baixa pesos e
  chama `list_repo_files` na HF na 1ª síntese — `app/tts.py:249`/`:265`;
  mount `:ro` impede gravação, **não** impede rede).
- O roteiro HTTP completo (health 200 → register **201** → onboarding →
  placement → `plan/today` → `plan/start` → attempt v2 → `units/A1-U1` →
  `level/insights` → `POST /api/chat` 200), a telemetria via **streaming
  nativo do Ollama** (TTFT, tok/s, `prompt_eval_count`), o pico de VRAM, o
  fallback 502 com o `llm` parado e o teardown **não foram executados** — o
  gate do registro de build aborta antes do `up`. Estão documentados no
  `scripts/smoke_e2e.sh` (caminho `--run`).

## Arquivos (commits)

Mensagem em TODOS: `chore(smoke): verificação end-to-end com o Ollama local`

- `9d708aa` — `compose.smoke.yaml` + `scripts/smoke_e2e.sh`
- `d51ce95` — motivo EXATO do SKIPPED (`commit → image ID`) e sanitização do segredo
- `7a18117` — evidência + nota de execução
- `5d734e2` — defaults seguros no override (`config` standalone funciona)
- `5859006`, `ba6e557` — evidência final (commit do código citado corretamente)

**Commit do código testado** (o que a evidência cita): `5d734e2` — é o commit
que contém `compose.smoke.yaml` + `scripts/smoke_e2e.sh` (verificado com
`git diff 5d734e2 -- compose.smoke.yaml scripts/smoke_e2e.sh` → vazio).

## Pendência para o PASS (quando houver gate de build)

1. Construir a imagem **fora** desta onda (com rede) e gravar
   `.omo/evidence/build-<commit>.json` com `commit` e `image_id`.
2. `bash scripts/smoke_e2e.sh --run` — o preflight passa e o roteiro roda
   inteiro; o teardown é `stop` + `down` **sem `-v`** + `docker volume rm
   dados_db_smoke_<ts>` **nomeado**.
3. Conferir o **ID da imagem do container iniciado**
   (`docker inspect --format '{{.Image}}' <container>`) contra o registro —
   divergência aí é **FAIL** (pós-start), não SKIPPED.
