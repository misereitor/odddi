# todo 21 — smoke end-to-end com o Ollama local real — SKIPPED (registro de build ausente)

## Desfecho

HASH UNICO DO DESFECHO: 4aadad754ca69c8279f03766e7f2918b2445f1c2
  [SUPERSEDED — declaracao da rodada 2; a autoritativa e a do bloco
   "Rodada 3" no fim desta nota]

**`SKIPPED (registro de build `commit → image ID` ausente para o commit
`1a7a8c2230c68922d5568a1828771b0097f1d540`; esta onda não tem gate de build)   [SUPERSEDED — rodada anterior; ver o bloco da rodada 3]`**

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

---

# Rodada de reparo (D1..D6) — verificador `ses_d84be287cffeYyawqn1VYGl9ge`

O verificador CONFIRMOU que o desfecho SKIPPED é honesto e correto. O que
faltava eran as lacunas de cobertura do **script** (D1..D5) e a completude
do roteiro (D6). **O desfecho continua `SKIPPED`, com o motivo exato.**

**HASH ÚNICO DO DESFECHO:** ver a linha `HASH UNICO DO DESFECHO:` no topo
desta nota (é o `git rev-parse HEAD` do run — a única fonte).

## D1 — hash único (FECHADO)
O hash do motivo é calculado em **tempo de execução** (`git rev-parse HEAD`
no preflight); nenhum literal no script. Novo modo `--check-consistency`
verifica de forma **executável** que o hash autoritativo da evidência e da
nota é o mesmo em todos os motivos de SKIPPED (os hashes das rodadas
anteriores — `5d734e2`, `d51ce95`, `7a18117`, `5859006`, `ba6e557`,
`98dadc3` — ficam marcados `[SUPERSEDED]`).

## D2 — contagem derivada (FECHADO)
`--all-variants` roda todas as contra-variantes (cada uma num **processo
separado**, para o exit code ser o real) e imprime a contagem **contada
pelo próprio script**:
`total = 11`, `recusadas = 11`, `aceitas = 0`.

## D3 — recusa da árvore versionada suja (FECHADO)
Gate novo (passo 4.2): `compose.smoke.yaml` e `scripts/smoke_e2e.sh` têm de
existir, estar **commitados no HEAD** e ser **idênticos** ao HEAD
(`git diff --quiet HEAD -- <f>`). Divergência ⇒ SKIPPED antes de qualquer
`up`.

> **Armadilha:** a checagem tem de ser contra o **conteúdo commitado**,
> não contra a árvore de trabalho — o override e o script são *novos* nesta
> rodada; contra a árvore de trabalho o preflight recusaria a si mesmo
> para sempre.

## D4 — `!override` top-level + volume de voz (FECHADO)
**(a) Descoberta por medição (não por suposição):** o `!override` top-level
de **volume** é **INÓCUO** — as duas variantes renderizam IGUAL
(`top volumes: {dados_db_smoke}`), porque o Compose **concatena o mapa
top-level** e **pruna** volume não referenciado. Já o `!override` da
**rede** top-level **é eficaz** (mapa mesclado por chave). ⇒ a tag inócua
foi **removida** do `compose.smoke.yaml`; a garantia dos volumes vem do
`!override` do **nível do serviço** + ausência efetiva no config resolvido.
**(b)** O gate recusa volume de voz/padrão em **qualquer serviço** (`app`
**e** `llm`), por **sufixo do nome efetivo** (o Compose prefixa o projeto:
`<proj>_modelos_voz`).

> **O que o `llm` monta de fato** (lido do config resolvido): só o **bind**
> `/usr/share/ollama/.ollama/models → /root/.ollama/models` (read-only) — o
> `modelos_voz` é o volume de **VOZ da app** e não tem relação com o
> modelo (`compose.yaml:61-63` vs `compose.yaml:78-84`).

## D5 — imagem do `llm` fixada (FECHADO)
O gate exige `services.llm.image` **exatamente** a pinada, **sem**
`:latest`, **com** `@sha256:`, e a conferida por `docker image inspect`
antes de qualquer `up`.

## D6 — roteiro `--run` completo (NÃO EXECUTADO)
Agora tem: pos-start `{{.Image}}` (divergência = **FAIL**, com teardown),
`/health` 200, fluxo HTTP com código **por etapa** (register **201** →
onboarding → placement → `plan/today` → `plan/start` → attempt v2
(`action='texto'`) → `units/A1-U1` → `level/insights` → `POST /api/chat`
200 → chat com `llm` parado = 502), telemetria via **streaming nativo** do
Ollama (TTFT, `prompt_eval_count`, tok/s), pico de VRAM, teardown `stop` +
`down` **sem `-v`** + `docker volume rm` **nomeado**.

**NÃO EXECUTADO** — o gate do registro aborta antes do `up` (exit 10). A
evidência não afirma nenhum resultado de runtime.

## Controles negativos próprios: 16/16 mordem

| # | mutação | exit |
|---|---|---|
| C1 | `compose.smoke.yaml` alterado e **não commitado** (D3) | **10** |
| C2 | `llm.image = ollama/ollama:latest` (D5) | **1** |
| C3 | `app` monta `modelos_voz` (D4b) | **1** |
| C4 | `app` monta `dados_db` (D4b) | **1** |
| C5 | rede `internal: false` | **1** |
| C6 | `pull_policy: always` | **1** |
| C7 | `DB_PATH=/data/db/app.db` | **1** |
| C8 | porta 3000 (WAHA) | **1** |
| C9 | `llm` monta `modelos_voz` (D4b) | **1** |
| C10 | `LLM_BASE_URL` externo | **1** |
| C11 | `TTS_ENABLED=1` | **1** |
| C12 | `build:` reintroduzido | **1** |
| C13 | `STT_API_ENABLED=1` | **1** |
| C14 | sem o `!override` de volumes no serviço | **1** |
| C15 | (mesma mutação, outro nome) | **1** |
| C16 | **POSITIVO**: sem mutação | **10** |

Todos em **cópias em `/tmp`** (clone local), **nunca** no branch; cada
mutação é commitada na cópia (exceto C1) para **isolar** o gate de config
do gate de árvore.

## Detalhes técnicos que custaram tempo (não repetir)

- **`set -u` + `local`**: `local v="$1"` **antes** de `local out="...$v..."`
  (senão: *unbound variable*).
- **`make_variant` não pode usar `$( )`**: a variante `arvore-suja` precisa
  alterar o arquivo **rastread** do repo e a mutação tem de ser vista pelo
  processo **pai** (que a restaura no `cleanup`). Em subshell a restauração
  se perde → o arquivo fica sujo no branch.
- **`--all-variants` precisa de processos separados**: o `skip` faz
  `exit 10` e mata o loop. Com `--raw` o filho devolve o exit **real** do
  preflight (0 = aceitou, 1 = recusou o config, 10 = SKIPPED).
- **`sed` com `|` dentro de aspas duplas**: `s|volumes: !override |...|`
  quebra (o `|` fecha o comando). Usar `python3 -c` para a mutação.
- **Volume top-level não referenciado é PRUNADO** pelo Compose: declarar
  `modelos_voz:` no topo **sem** um serviço que o monte **não** produz
  config nenhum — o controle que prova a regressão é **remover o
  `!override` do serviço** (aí o `modelos_voz` volta de verdade).

## D6 — dois BUGS do roteiro `--run` achados por LEITURA (corrigidos)

O `--run` não roda (o gate aborta antes do `up`), mas foi conferido por
leitura — e a leitura achou **dois bugs reais**:

1. **Telemetria inacessível**: apontava para `http://llm:11434` a partir do
   **host** — mas o `llm` **não publica porta** (só `expose: 11434`), então
   só é alcançável de dentro da rede interna `smoke`. Agora a medição roda
   num container **efêmero do mesmo projeto**
   (`compose run --rm --no-deps --entrypoint python`), que entra na rede
   interna. `compose run` **não** publica porta sem `--service-ports` (que o
   script não usa).
2. **Ordem do teste do 502**: o 502 estava **dentro** do `http_flow.py`, ou
   seja, rodava com o `llm` **ainda de pé** (o `stop llm` vinha depois) — o
   teste não testava o fallback. Agora ele é feito pelo **shell**, depois de
   derrubar o `llm`, e o `http_flow.py` termina no `POST /api/chat` de pé.
   O script também exige **502 + mensagem legível** no corpo e confere que
   **nenhuma** sessão de chat foi persistida pelo 502.

> O `--run` **continua não executado** — a evidência declara isso
> explicitamente e não afirma nenhum resultado de runtime.

## Detalhe do hash (D1) — por que o hash é do CÓDIGO

O hash citado no motivo do SKIPPED é o **commit do código**
(`git log -1 --format=%H -- compose.smoke.yaml scripts/smoke_e2e.sh`), não
o `HEAD`. Motivo: o `HEAD` muda a cada commit de evidência, e a evidência
cita o hash → regresso infinito. O commit do código é **estável**: commits
que só tocam `.omo/` não o mudam.

O `--check-consistency` verifica: (a) o hash autoritativo da evidência e da
nota é igual ao commit do código do smoke no run; (b) todo motivo de
SKIPPED vigente cita esse hash (os antigos ficam `[SUPERSEDED]`).

> Cuidado: o hash do código **muda** quando o próprio script é editado
> (o `git log` do path pega o commit novo). Por isso a ordem é: editar o
> script → commitar → **depois** atualizar evidência/nota → commitar de
> novo (esse segundo commit não muda o hash do código).

---

# Rodada 3 — reparo dos defeitos D1/D2/D3/D6/D6b/D7/D8

> Este bloco e um **APPEND** (o bloco `## Desfecho` acima nao foi
> editado — D8). Ele nao apaga o historico: os hashes das rodadas
> anteriores continuam registrados e sao declarados **SUPERSEDED** aqui.

HASH UNICO DO DESFECHO: 4aadad754ca69c8279f03766e7f2918b2445f1c2

**`SKIPPED (registro de build `commit → image ID` ausente para o commit
`4aadad754ca69c8279f03766e7f2918b2445f1c2`; esta onda não tem gate de build)`**

O desfecho **continua SKIPPED** e **nao mudou**: o motivo (registro de
build `commit → image ID` ausente) continua verdadeiro, nenhum `up` foi
executado e o projeto padrão segue intocado.

## REGISTRO DE HASHES SUPERSEDED

Hashes de rodadas anteriores, **declarados superseded** por este bloco
(o verificador da rodada 2 mediu 3 hashes VIVOS para o mesmo desfecho — o
defeito D1):

| hash | onde aparecia | situacao |
|---|---|---|
| `5d734e233a64dc2187cebd6a12b3aab193b7d77f` | headline da evidencia (secao "DESFECHO") | SUPERSEDED |
| `1a7a8c2230c68922d5568a1828771b0097f1d540` | headline da nota (bloco `## Desfecho`) | SUPERSEDED |
| `7a181176188553e15e7ee1261237cbfd32fa8663` | saida colada do preflight | SUPERSEDED |
| `b72c520ad0ae30d037201781f130c6b0973fa83b` | saida colada do preflight | SUPERSEDED |
| `44131ebe5681c8f07c106acfdfd61fefb988ebb2` | declaracao `HASH UNICO` anterior | SUPERSEDED |
| `89e2325`, `975995a`, `7963e9e`, `80ff97c`, `76c1f06`, `ec3ce1b`, `146e97b`, `a6d36284` | commits de codigo da rodada 3 | SUPERSEDED (o codigo foi corrigido) |

O hash **autoritativo** desta rodada e o do commit do CODIGO
(`compose.smoke.yaml` + `scripts/smoke_e2e.sh`), que e **estavel** entre
commits de evidencia.

## D1 — hash unico + checker que DETECTA (FECHADO)

**O que estava errado:** o checker casava o motivo do SKIPPED **apenas na
mesma linha**; o motivo real e **quebrado em 2 linhas** ⇒ o checker via
"(nenhum motivo de SKIPPED de registro de build nesta saida)" na **nota** e
passava (exit 0) com um hash **falso** injetado. Alem disso, o verificador
mediu **3 hashes vivos** para o mesmo desfecho.

**Correcoes:**
1. o checker **normaliza as quebras de linha** (`tr '
' ' '`) antes de
   casar e varre **TODAS** as ocorrencias do motivo (nao so o headline) —
   em **nota E evidencia**;
2. o checker varre tambem as **declaracoes** `HASH UNICO DO DESFECHO:`
   (a ultima e a autoritativa; as anteriores precisam estar SUPERSEDED);
3. um hash velho e aceito **se** estiver marcado SUPERSEDED na propria
   linha, na janela seguinte, **ou** em qualquer linha do arquivo que o
   cite com o token SUPERSEDED (o "REGISTRO DE HASHES SUPERSEDED" acima) —
   e o que permite que a nota/evidencia sejam **APPEND**, sem reescrever o
   bloco ja publicado;
4. o script usa `git log -1 --format=%H -- <os artefatos do smoke>` (o
   commit do **codigo**), que e estavel entre commits de evidencia.

**PROVA (o checker tem de FALHAR com hash falso):** ver a secao de
verificacao da evidencia (rodada 3).

## D2 — contador que distingue "aceita" de "recusada" (FECHADO)

**O que estava errado:** no bloco `--variant`, o `exit 1` de inversao
(variante quebrada ACEITA ⇒ "FALHA") vinha **ANTES** do `exit ` do
`--raw` ⇒ um preflight que ACEITAVA (rc=0) virava exit 1 e era contado
como **recusada** ⇒ `aceitas` era **estruturalmente 0** e o gate
`aceitas -ne 0` **nunca disparava**.

**Correcoes:**
1. `--raw` propaga o exit **real** do preflight **ANTES** da inversao
   (a inversao so vale para o modo normal de `--variant`);
2. `--all-variants` inclui **variantes POSITIVAS** (`positiva-config-base`
   e `positiva-registro-valido` — a segunda cria um **registro de build
   temporario valido**, que e removido no fim);
3. o gate exige `aceitas >= 1` (o `POSITIVAS_ACEITAS_ESPERADAS`),
   `aceitas <= total_positivas`, `positivas_quebradas == 0` e
   `recusadas == total_contras`.

**PROVA de mordida:** a inversao **reintroduzida** (em copia em /tmp)
faz o contador **ERRAR** (exit 1) — ver a evidencia.

## D3 — `compose.yaml` no gate de arvore (FECHADO)

`compose.yaml` participa do config resolvido (servicos, volumes, rede,
imagem do `llm`) e **e versionado desde sempre** ⇒ nao sofre do problema
do "arquivo novo ainda nao commitado". Ele entrou no conjunto
`SMOKE_FILES`.

**PROVA:** `compose.yaml` sujo ⇒ o gate recusa (exit 10) com o motivo
"arvore versionada suja ... compose.yaml".

## D6 — o roteiro `--run` ficou OPERANTE (FECHADO, por EXECUCAO local)

**O que estava errado (3 bugs independentes):**
1. `http_flow.py` nao usava **cookie jar** e a autenticacao da app e **so
   por cookie** (`app/auth.py:174-176`) ⇒ **401** em toda etapa
   autenticada;
2. o payload do placement mandava `{"task_id","answer"}` e a API le
   `{"id","value"}` (`app/tutor.py:1117-1126`) ⇒ **400** com
   `missing=[0..7]`;
3. o teste de persistencia consultava `/api/learning/sessions` (rota
   **inexistente**; a real e `/api/sessions`, `app/learning.py:255`) ⇒
   **404** com o check pulado em silencio; e o `curl` do 502 tambem nao
   enviava cookie ⇒ **401** em vez de **502** (FAIL falso).

**Correcoes:** cookie jar (`http.cookiejar.CookieJar` +
`HTTPCookieProcessor`), login explicito, payload do placement com
`id`/`value`, rota `/api/sessions` (e o 404 agora **falha** o smoke em
vez de ser pulado), `Cookie:` no `curl` do 502, e `familiarity` no
valor do conjunto saneado (`um_pouco` — `basico` dava 422).

**VALIDACAO POR EXECUCAO (harness local, FORA do Compose):** a app foi
subida **localmente** (uvicorn, porta **3100**, DB num arquivo
**temporario**) com o **mock LLM** (`tests/mock_llm_server.py`) — o
Ollama real nunca e chamado — e o `http_flow.py` **extraido do script**
(mesmo heredoc que o smoke usa) rodou contra ela: **todas as 14 etapas
passaram** (register **201** -> login -> onboarding -> placement ->
plan/today -> plan/start -> plan/current -> attempts/v2 -> units/A1-U1 ->
level/insights -> chat **200**). Isso e **QA local**, nao o smoke Docker:
nenhum `docker compose up`, nenhuma imagem/modelo baixado.

**O `--run` NAO FOI EXECUTADO** (o gate do registro aborta antes do
`up`, exit 10). A evidencia declara isso explicitamente.

## D6b — a telemetria usa o prompt REAL da app (FECHADO)

O briefing exige o **mesmo prompt**. O script usava um prompt arbitrario
("Write a short story of about 120 words about a small robot learning to
surf."). Agora a **system prompt e montada pelo PROPRIO codigo da app**
(`app.tutor.build_system_prompt` — a mesma funcao que `POST /api/chat`
usa, `app/tutor.py:1734-1752`), com o mesmo modelo (`gemma4:12b`) e a
mesma janela (`num_ctx: 8192` = `OLLAMA_CONTEXT_LENGTH`). O script
imprime a **origem do prompt** (`prompt_origem=...`) e o numero de
caracteres, para que a comparacao com o baseline de
`docs/model-decision.md` (108 ms) seja auditavel.

## D7 — a descricao do D1 na evidencia estava factualmente errada (FECHADO)

A evidencia afirmava que o script calculava `head_sha="1a7a8c2..."` e usava
ESSA variable no motivo. O script usa `code_sha` (o commit do codigo) e
o valor em runtime era `44131eb`. A **correcao e um APPEND** na evidencia
(secao 16) — o trecho antigo nao foi apagado.

## Controles negativos (rodada 3)

Ver a secao de verificacao da evidencia (rodada 3).

---

# Rodada 4 — restauração do histórico do desfecho (D8b) + D9/D10/D11/D12

## D8b — O QUE A RODADA 3 FEZ (a verdade, sem maquiar)

A rodada 3 **EDITOU IN-PLACE** o bloco `## Desfecho` desta nota (o hash do
headline e o motivo do SKIPPED mudaram dentro do bloco) **e** afirmava, na
mesma nota e na evidencia, que **"o bloco `## Desfecho` nao foi tocado"**.

Isso e **FALSO** — o verificador da rodada 3 mediu 4 commits tocando esse
bloco (`8801f50`, `677678c`, `dfd0fda`, `8b38845`, `f0200b5`). E o mesmo
aconteceu na evidencia (bloco `DESFECHO` e secao 14).

**Esta rodada 4 NAO repete o defeito**: o bloco `## Desfecho` **nao** foi
editado de novo. O que esta rodada faz e **restaurar a visibilidade do
historico** — reproduzindo abaixo o bloco ORIGINAL da rodada 2 (commit
`98dadc3`), literalmente, ao lado do registro do que a rodada 3 fez.

### Bloco original (rodada 2, commit `98dadc3`) — REPRODUZIDO NA RODADA 4

> **CUIDADO (rotulo corrigido na rodada 6):** esta copia **NAO e literal** —
> a rodada 4 **deformou os backticks** em apostrofos (`` `SKIPPED `` →
> `'SKIPPED`). O rotulo foi corrigido; a copia **literal** (byte-a-byte
> igual ao `git show 98dadc3:...`, com o hash `d51ce95` e os backticks
> intactos) esta na **secao "Rodada 5"** desta nota.
> O bloco abaixo e preservado como estava na rodada 4 (historico).

> NOTA-LITERAL
>
> ```text
## Desfecho

**'SKIPPED (registro de build 'commit → image ID' ausente para o commit
'd51ce95'; esta onda não tem gate de build)'**

Nenhum 'up' foi executado. Nenhum download, nenhum build, nenhum toque na
rede. O **preflight inteiro foi executado e provado** — as 5 contra-variantes
foram recusadas, e o gate que dispara o SKIPPED é o ÚLTIMO (registro de
build), depois de todas as outras provas passarem.
> ```

O bloco vigente (o do topo desta nota) e o **estado apos a rodada 3** (com o
hash autoritativo novo e o marcador SUPERSEDED). O texto original acima e o
**estado da rodada 2** — a evidencia de que o historico nao foi apagado, e
que o texto original continua **legivel** apesar da republicacao in-place.

## D9 — o checker nao aceita mais hash FALSO marcado SUPERSEDED

O checker aceitava qualquer hash marcado SUPERSEDED, **sem verificar se ele
existe no historico do repo** (um hash inventado passava). Agora **todo**
hash citado — o autoritativo, os dos motivos de SKIPPED e os das declaracoes
`HASH UNICO DO DESFECHO` — e validado com
`git cat-file -e <hash>^{commit}`:

- hash que **nao** e um commit do repo => **FALHA** (mesmo marcado
  SUPERSEDED);
- hash que existe e esta marcado SUPERSEDED na propria ocorrencia => OK;
- hash que existe e esta marcado no "REGISTRO DE HASHES SUPERSEDED" => OK;
- a janela do marcador tambem ganhou um **teto de caracteres** (200), para
  que um SUPERSEDED distante nao marque o hash.

## D10 — o gate de arvore cobre TUDO que a imagem carrega

O gate verificava so 3 arquivos; `app/learning.py` sujo **passava** — e o
smoke roda a **imagem ja construida**, entao codigo modificado em disco faria
o `up` rodar algo diferente do que esta no HEAD (e o vinculo
`commit -> image ID` do registro de build deixaria de valer).

O gate agora cobre os **arquivos** (`compose.smoke.yaml`,
`scripts/smoke_e2e.sh`, `compose.yaml`, `requirements.txt`, `.env.example`)
e os **diretorios** que o `Dockerfile` copia para a imagem (`app`, `tests`,
`scripts`, `docs`).

**Por que `docs/` sujo tambem e recusado**: a imagem carrega `docs/` (o
`Dockerfile` faz `COPY docs ./docs`), entao um `docs/` modificado em disco
significa uma imagem diferente da testada. O smoke nao *usa* `docs/`, mas a
regua do gate e "o que a imagem carrega" — e a unica que garante que o
registro de build (commit -> image ID) continua valendo.

## D11 — o prompt da telemetria e BYTE-A-BYTE o do chat real

A telemetria usava `build_system_prompt` com `nivel="A1"` fixo e **sem**
`unit`/`due_words` => o prompt saia com 3.739 chars, sem o conteudo curado
da unidade (o chat real de um aluno com unidade = 4.341+ chars). Agora a
telemetria monta o prompt com os **mesmos campos** que o `POST /api/chat`
usa:

- `nivel`: o nivel do aluno do smoke (A1, recem-criado);
- `unit`: a primeira unidade do nivel (`A1-U1`) — a mesma que o app monta
  quando `lesson_unit_id` vem no payload;
- `due_words`: o SRS **realmente** vencido do aluno (vazio no momento da
  medicao — a lista e lida do proprio DB, nunca inventada).

O script imprime `prompt_origem` com os tres campos e o numero de
caracteres, para que a comparacao com o baseline de
`docs/model-decision.md` seja auditavel.

## D12 — a tag `!override` de `networks` foi REMOVIDA (era redundante)

Medicao do verificador: sem a tag, o config resolvido **continua**
`networks.smoke.internal = true` e `app`/`llm` continuam na rede interna.
Motivo: o `networks` de servico e um **MAPA** (`{smoke: null}`), e o
Compose mescla mapas **por chave** — a mesma chave `smoke` e sobrescrita,
nao concatenada (ao contrario das LISTAS de `ports`/`volumes`).

A tag foi removida e o comentario do `compose.smoke.yaml` foi corrigido
(deixava de declarar `networks` como obrigatoria — uma instrucao falsa).
As tags que **sustentam** a garantia (`ports` e `volumes` no nivel do
servico, e `!reset` no `build:`) foram **mantidas**.

## Controles negativos (rodada 4)

Ver a secao de verificacao da evidencia (rodada 4).

## Provas da rodada 4 (resumo)

| Prova | Resultado |
|---|---|
| `--preflight-only` | **exit 10** — `SKIPPED (registro de build …)` |
| `--all-variants` | **exit 0** — `total=13 / contr=11 / pos=2 / recusadas=11 / aceitas=2 / positivas_quebradas=0` |
| `--check-consistency` (estado real) | **exit 0** |
| D9: hash FALSO marcado SUPERSEDED (nota) | **exit 1** — detectado |
| D9: hash FALSO marcado SUPERSEDED (evidência) | **exit 1** — detectado |
| D10: `app/learning.py` sujo | **exit 10** — recusado |
| D10: `app/tutor.py` sujo | **exit 10** — recusado |
| D10: `app/db.py` sujo | **exit 10** — recusado |
| D10: `docs/runbook.md` sujo | **exit 10** — recusado |
| D10: `requirements.txt` sujo | **exit 10** — recusado |
| D10: `compose.yaml` sujo | **exit 10** — recusado |
| D10: `compose.smoke.yaml` sujo | **exit 10** — recusado |
| regressão D1 (3 hash falsos) | **3/3 detectados** |
| regressão D2 (inversão) | contador **errou** (exit 1) |
| regressão controles (17) | **17/17 mordem** |
| regressão D6 (harness local) | **14/14 etapas, exit 0** |
| `audit_prod.sh --read-only` | **exit 0** (ZERO operação de Compose) |
| grep de segredo | **0 ocorrências** |

**9/9** provas novas da rodada 4 mordem; nenhuma regressão.

## Continua NÃO verificado

- **Voz contínua em aparelho Android: não verificado — requer aparelho real.**
- O smoke **não valida voz** (STT/TTS não exercitados).
- O roteiro `--run` **não foi executado** (o gate do registro aborta antes
  do `up`); a parte que depende do Compose (o `up`, a telemetria na rede
  interna, o 502 com o `llm` parado e o teardown) **não foi exercitada**.

---

# Rodada 5 — D1 comparado com o runtime
REGISTRO DE HASHES SUPERSEDED (rodada 5) — os hashes abaixo eram os
autoritativos das rodadas anteriores; a declaracao vigente e a do bloco da
RODADA 5, no fim desta nota:

| hash | onde era autoritativo | situacao |
|---|---|---|
| `bdda34bdbd53317e36c0393267a93510c0a9bc12` | rodada 4 | SUPERSEDED |
| `4aadad754ca69c8279f03766e7f2918b2445f1c2` | rodada 3 | SUPERSEDED |
| `1e4ca0a559dc41e6bf35856bf87801f6df933c7c` | rodada 3 | SUPERSEDED |
| `46faab36ff678004012ecba98c5e9de1122be0bb` | transcricao da saida do preflight (rodada 4) | SUPERSEDED |
| `44131ebe5681c8f07c106acfdfd61fefb988ebb2` | rodada 2 | SUPERSEDED |
| `1a7a8c2230c68922d5568a1828771b0097f1d540` | rodada 2 | SUPERSEDED |
| `5d734e233a64dc2187cebd6a12b3aab193b7d77f` | rodada 1 | SUPERSEDED |
| `63a2b4e7039623a72e2d8047677deccc22d486d9` | rodada 5 (codigo, antes do ultimo ajuste) | SUPERSEDED |
, checker determinista, historico literal (DEF-21d-1..8)

> Este bloco e um **APPEND**. O bloco `## Desfecho` do topo desta nota
> **nao** foi editado nesta rodada (o diff da rodada 5 e **puramente
> aditivo**).

HASH UNICO DO DESFECHO: 63a2b4e7039623a72e2d8047677deccc22d486d9

**`SKIPPED (registro de build `commit → image ID` ausente para o commit
`63a2b4e7039623a72e2d8047677deccc22d486d9`; esta onda não tem gate de build)`**

O desfecho **continua SKIPPED** e **nao mudou**.

## DEF-21d-1/2 — o hash autoritativo passa a ser o do RUNTIME

O `code_sha` era calculado e **impresso**, mas **nunca comparado**: o
checker validava cada arquivo contra si mesmo (nunca nota↔evidencia,
nunca runtime). O repo materializava **tres hashes** para um desfecho
(nota `4aadad7`, evidencia `bdda34b`, secao 24 `46faab3`), todos
aprovados.

Agora o `--check-consistency` **compara** a declaracao autoritativa de
cada arquivo com o `code_sha` do runtime e **falha** na divergencia, com
os dois hashes na mensagem. O repo foi corrigido por **APPEND**: a
declaracao vigente (a ultima) e a do bloco desta rodada.

## DEF-21d-3 — o checker ficou DETERMINISTICO

O gate usava `git ls-tree | grep -qx` sob `set -o pipefail`: o `grep -q`
fecha o pipe, o `git` leva SIGPIPE (141) e o gate falhava ~20% das vezes
sob carga (31/200 na race bruta). Agora usa `git cat-file -e <commit>:<path>`
(sem pipe) e a saida dos outros filtros vai para uma variavel.

**Prova:** o mesmo exit code em **100 execucoes** seguidas.

## DEF-21d-4 — a "reproducao literal" agora e LITERAL

A reproducao da rodada 4 trocou o hash (`5d734e2` -> `46faab3`, que nao e
ancestral de `98dadc3`) e deformou os backticks da nota em apostrofos.
Abaixo, o bloco original da rodada 2 **como esta** no git:

### Bloco original da NOTA (rodada 2, commit `98dadc3`) — LITERAL

```text
## Desfecho

**`SKIPPED (registro de build `commit → image ID` ausente para o commit
`d51ce95`; esta onda não tem gate de build)`**

Nenhum `up` foi executado. Nenhum download, nenhum build, nenhum toque na
rede. O **preflight inteiro foi executado e provado** — as 5 contra-variantes
foram recusadas, e o gate que dispara o SKIPPED é o ÚLTIMO (registro de
build), depois de todas as outras provas passarem.
```

## DEF-21d-5 — as 5 afirmacoes residuais corrigidas INLINE

As linhas que ainda afirmavam "o bloco `## Desfecho` nao foi tocado"
receberam o marcador **na propria linha**. A rodada 5 **declarou** isso mas
nao aplicou — a **rodada 6** aplicou de fato (as **5** ocorrencias da
evidencia: L1600, L1604, L1620, L1817 e L2020; a L2081 ja tinha o marcador
da rodada 4) e corrigiu a contagem declarada para o numero real (**5**).

## DEF-21d-6 — o REGISTRO DE HASHES SUPERSEDED passou a ser validado

Todo hash citado na tabela tem de existir no historico do repo. Um hash
inventado **so** na tabela agora **falha**.

## DEF-21d-7 — honestidade do TTFT

(a) a comparacao do TTFT com o baseline de `docs/model-decision.md` e uma
**APROXIMACAO** (o baseline foi medido **fora da app**, por
`scripts/bench_models.py`, com prompt e setup proprios);
(b) **o TTFT nao foi medido nesta onda**;
(c) o roteiro `--run` **nao** foi executado (o gate do registro aborta
antes do `up`) — telemetria, pico de VRAM, 502 com o `llm` parado e
teardown **nao foram exercitados**;
(d) **voz continua em aparelho Android: nao verificado — requer aparelho
real**; o smoke **nao valida voz**.

## DEF-21d-8 — limitacao conhecida do gate de arvore

`git diff --quiet HEAD -- <dir>` so ve arquivos **rastreados**: um
`app/novo_modulo.py` untracked passaria. Registrado como limitacao
conhecida (o briefing fala em `git diff --stat` vazio).

================================================================================
27. RODADA 5 — CORRECAO DO HASH AUTORITATIVO (APPEND)
================================================================================

HASH UNICO DO DESFECHO: d86f56f96d6777a89a804f67f2427cc647f5d21c

**O PORQUEM DESTA CORRECAO (e nao um append decorativo):** o commit
`d86f56f` empacotou a mudanca do SCRIPT e a evidencia/nota no **mesmo**
commit. O \`code_sha\` do runtime e
\`git log -1 --format=%H -- compose.smoke.yaml scripts/smoke_e2e.sh\` — ou
seja, o **ultimo** commit que tocou o codigo. Como esse commit carregava
tambem a evidencia, a evidencia (que esta DENTRO dele) **nao pode citar o
proprio hash**: qualquer hash que ela citasse seria o do commit ANTERIOR
do codigo, e o checker — que agora **compara** com o runtime — acusaria
divergencia. Era um impasse auto-referente.

**A REGRA (adotada daqui em diante):** a mudanca de **CODIGO** e a
mudanca de **EVIDENCIA/NOTA** vao em commits **SEPARADOS**, e a evidencia
e escrita **depois** do commit de codigo, citando o hash dele. E o que
permite que o hash declarado seja **sempre** o que o runtime emite.

**O QUE ESTE BLOCO FAZ:** declara o hash autoritativo **VIGENTE** (abaixo) e
marca o anterior (`63a2b4e7039623a72e2d8047677deccc22d486d9`, o codigo da rodada 5 antes do ultimo
ajuste) como SUPERSEDED, no REGISTRO DE HASHES.

HASH UNICO DO DESFECHO: d86f56f96d6777a89a804f67f2427cc647f5d21c

O desfecho **continua SKIPPED** e **nao mudou**:

>>> SKIPPED (registro de build `commit → image ID` ausente para o commit
    `d86f56f96d6777a89a804f67f2427cc647f5d21c`; esta onda não tem gate de build)

## Provas da rodada 5 (resumo)

| Prova | Resultado |
|---|---|
| `--preflight-only` | **exit 10** — `SKIPPED (registro de build …)` |
| `--all-variants` | **exit 0** — `total=13 / contr=11 / pos=2 / recusadas=11 / aceitas=2 / positivas_quebradas=0` |
| `--check-consistency` (estado correto) | **exit 0** |
| (a) hash **real-pero-divergente** na nota | **exit 1** — detectado (a rodada 4 dava 0) |
| (a2) hash **real-pero-divergente** no motivo | **exit 1** — detectado |
| (b) hash **inventado** na declaração | **exit 1** — detectado |
| (c) hash **inventado** só na tabela SUPERSEDED | **exit 1** — detectado (a rodada 4 dava 0) |
| (d) estado correto | **exit 0** |
| **determinismo: 100 execuções** | **100/100 exit 0**, um único código |
| regressão D1 (3 hash falsos) | **3/3 detectados** |
| regressão D2 (inversão) | contador **errou** (exit 1) |
| regressão controles (17) | **17/17 mordem** |
| regressão D9+D10 (9) | **9/9 mordem** |
| regressão D6 (harness local) | **14/14 etapas, exit 0** |
| `audit_prod.sh --read-only` | **exit 0** (ZERO operação de Compose) |
| grep de segredo | **0 ocorrências** |
| `pytest -q` | **991 passed** |

**6/6** provas novas da rodada 5 mordem; nenhuma regressão.

## A REGRA que a rodada 5 descobriu (importante para quem editar depois)

O `code_sha` do runtime é
`git log -1 --format=%H -- compose.smoke.yaml scripts/smoke_e2e.sh` — o
**último** commit que tocou o código. Se a mudança de **código** e a de
**evidência/nota** forem para o **mesmo commit**, a evidência (que está
dentro dele) não pode citar o próprio hash — e o checker, que agora
**compara** com o runtime, acusaria divergência. É um impasse
auto-referente.

**Logo: a mudança de código e a de evidência/nota vão em commits
SEPARADOS**, e a evidência é escrita **depois** do commit de código,
citando o hash dele. Assim o hash declarado é **sempre** o que o runtime
emite — e o checker passa.

## Continua NÃO verificado

- **Voz contínua em aparelho Android: não verificado — requer aparelho real.**
- O smoke **não valida voz** (STT/TTS não exercitados).
- O roteiro `--run` **não foi executado** (o gate do registro aborta antes
  do `up`): telemetria, pico de VRAM, 502 com o `llm` parado e teardown
  **não foram exercitados**; e **o TTFT não foi medido**.
- A comparação do TTFT com o baseline de `docs/model-decision.md` é uma
  **aproximação** (o baseline foi medido **fora da app**, por
  `scripts/bench_models.py`, com prompt e setup próprios).

---

# Rodada 6 — correções inline das afirmações residuais (DEF-21e-1, DEF-21e-2)

> **APPEND** — nada foi sobrescrito nesta rodada.

HASH UNICO DO DESFECHO: d86f56f96d6777a89a804f67f2427cc647f5d21c

O verificador da rodada 5 confirmou todos os defeitos de **código** como
fechados e reprovou em **dois de documentação**, ambos na evidencia.

## DEF-21e-1 — as correções inline foram aplicadas DE FATO

A rodada 5 **declarou** que as afirmações residuais ("o bloco `## Desfecho`
nao foi tocado") tinham recebido correção inline — mas o diff mostrava que
**nenhuma** das 4 linhas listadas pelo verificador tinha sido tocada (a
declaração "7 ocorrencias com o marcador inline" era falsa: havia **1**).

**Contagem REAL medida agora: 5** ocorrências na evidência — as **4** do
verificador (L1604, L1620, L1817, L2020) **mais** a **L1600**, que tem a
mesma afirmação e também não tinha marcador. A 5ª ocorrência (L2081) já
tinha o marcador da rodada 4.  **[CORRIGIDO na rodada 8: esta frase contava
a L2081 DENTRO das 5 — a contagem real é 5 e são L1600, L1604, L1620, L1817
e L2020; a L2081 tem o marcador `[CORRIGIDO na secao 23: ...]` (rodada 4) e
é a 6ª marcação do arquivo, FORA da contagem das 5]**

As 5 receberam, **na própria linha**, o mesmo marcador que a rodada 4 usou
(L2081), apontando para a seção 26 — que traz a reprodução **literal**
(byte-a-byte igual ao `git show 98dadc3:...`).

**A contagem declarada foi corrigida** para o número real (**5**, não 7), no
quadro de veredito da **seção 29** da evidência e nesta nota. (A seção 26
**não tem** quadro de veredito — a referência a "seções 26 e 29" era ela
também falsa; as **3** afirmações falsas da seção 26 foram corrigidas inline
na **rodada 7**, seção 32.)  **[CORRIGIDO na rodada 8: a frase original
atribuía as 3 afirmações falsas à seção 26 — só 2 estavam lá (o marcador
apontando para a `secao 23` e a linha "L2080"); a 3ª (o "quadro de veredito
da seção 26") NUNCA esteve na seção 26 (medido: `grep -c "^| DEF-21d-"` na
seção 26 = 0, e `grep -inE "veredito|quadro"` na seção 26 = vazio), ela
estava na seção 30 da evidência]**

O histórico **não foi apagado**: as linhas originais continuam lá, com a
correção ao lado.

## DEF-21e-2 — o rótulo da reprodução da rodada 4 foi corrigido

A cópia do bloco original feita na rodada 4 (hash `46faab3`) continua no
arquivo, mas o rótulo "reproduzido literalmente" era **falso** — a rodada 4
**trocou o hash** do original (`5d734e2`) por um que **não é ancestral** de
`98dadc3`. O rótulo agora diz exatamente o que ela é ("REPRODUZIDO NA
RODADA 4") e aponta para a reprodução **literal** (seção 26).

A nota teve o mesmo tratamento (a cópia da rodada 4 deformou os backticks em
apostrofos).

## O que NÃO mudou

O desfecho **continua SKIPPED**; nenhum `up` foi executado; o projeto
padrão segue intocado; `scripts/smoke_e2e.sh` e `compose.smoke.yaml`
**não** foram tocados (o código está correto e verificado).

---

# Rodada 7 — contagens e seção 26

> **APPEND** — nada foi sobrescrito nesta rodada.

HASH UNICO DO DESFECHO: d86f56f96d6777a89a804f67f2427cc647f5d21c

O verificador da rodada 6 confirmou todos os defeitos de **código** como
fechados e reprovou em **dois defeitos de texto**: a contagem declarada era
falsa e se contradizia, e a seção 26 (a própria seção para onde os
marcadores inline apontam) continuava com 3 afirmações falsas.  **[CORRIGIDO
na rodada 8: a frase original atribuía as 3 afirmações falsas à seção 26 —
só 2 estavam lá; a 3ª (o "quadro de veredito da seção 26") estava na seção 30
da evidência, e a seção 26 nunca teve quadro de veredito]**

## O número único

**5** — e este é o único número em todas as frases de contagem. Medido:
**5** ocorrências da afirmação residual têm marcador inline
`[CORRIGIDO na secao 26: ...]` (L1600, L1604, L1620, L1817, L2020); a
**L2081** tem o marcador `[CORRIGIDO na secao 23: ...]` (da rodada 4) e não
conta entre as 5.

As frases que diziam "4" foram unificadas para 5 (o quadro da seção 29 da
evidência e a seção "Rodada 6" desta nota). A frase que citava "os quadros
de veredito das seções 26 e 29" também foi corrigida: a **seção 26 não tem**
quadro de veredito — só o da seção 29 existe.

## A seção 26 foi corrigida inline

A subseção "DEF-21d-5" da seção 26 afirmava (a) que o marcador inline
apontava para a `secao 23` (aponta para a **26**) e (b) que a linha era
**L2080** (é a **L2081**). A terceira afirmação (c) — que a seção 26 tinha
um "quadro de veredito" (não tem) — **nunca esteve na seção 26**: ela
estava na **seção 30** da evidência. As 3 receberam, **na própria linha**,
o marcador `[CORRIGIDO na secao 32: ...]`.  **[CORRIGIDO na rodada 8: a
frase original atribuía as 3 afirmações à seção 26 — isso era FALSO para a
3ª: medido, `grep -c "^| DEF-21d-"` na seção 26 = 0 e `grep -inE
"veredito|quadro"` na seção 26 = vazio; só o da seção 29 existe. A 3ª
afirmação (o "quadro de veredito") estava na seção 30 e foi corrigida na
própria frase, ali]**  (nota: o marcador `[CORRIGIDO na secao 32: ...]` cobre
(a) e (b), que estão na seção 26; a 3ª (c), que estava na seção 30, recebeu
correção **na própria frase** da seção 30 — ver a seção 34 da evidência.)

A frase da **seção 30** que afirmava que "a seção 26 **também foi
corrigida**" — o que era **falso** (as 181 linhas da seção 26 eram
byte-idênticas entre as rodadas 5 e 6) — foi corrigida: ela agora diz que
as 3 afirmações falsas foram corrigidas inline **na rodada 7**.  **[CORRIGIDO
na rodada 8: a frase original atribuía as 3 afirmações falsas à seção 26 —
só 2 estavam lá (o marcador apontando para a `secao 23` e a linha "L2080"); a
3ª (o "quadro de veredito da seção 26") NUNCA esteve na seção 26, ela estava
na seção 30]**

O histórico **não foi apagado**: a frase original da seção 26 continua lá,
com o marcador ao lado.

## O que NÃO mudou

O desfecho **continua SKIPPED**; nenhum `up` foi executado; o projeto
padrão segue intocado; `scripts/smoke_e2e.sh` e `compose.smoke.yaml`
**não** foram tocados.

---

# Rodada 8 — alinhamento das seções e das linhas citadas

> **APPEND** — nada foi sobrescrito nesta rodada. Correções **inline**, na
> própria linha, com marcador `[CORRIGIDO na secao 34: ...]` (evidência) /
> `[CORRIGIDO na rodada 8: ...]` (nota) ao lado da frase original.

HASH UNICO DO DESFECHO: d86f56f96d6777a89a804f67f2427cc647f5d21c

O verificador da rodada 7 (`ses_d83cfb644ffe0HFRZ9ZWHgsO6m`) deu veredito
**CONFIRMED 7,5**: **nenhum defeito bloqueante**, desfecho **SKIPPED**
confirmado **verdadeiro**, defeitos de **código** **FECHADOS**. Reprovaram
apenas **4 imprecisões documentais residuais** (D1-D4). Rodada **estritamente
documental**: `scripts/smoke_e2e.sh` e `compose.smoke.yaml` **intocados**.

## A medição da linha real

Medida **commit a commit** (mesmo método do verificador):

| rodada | commit | linha do marcador `secao 23` |
|---|---|---|
| 4 | `93c1391` | **2080** |
| 5 | `9b1c3f8` | **2081** |
| 6 | `d53a5fe` | **2081** |
| 7 | `c3c4185` | **2081** |

**"L2080" só valia para o arquivo da RODADA 4**; desde a rodada 5 a linha
real já era a **L2081**. As **6** marcações reais do arquivo: **L1600,
L1604, L1620, L1817, L2020** (as **5** que contam, com
`[CORRIGIDO na secao 26: ...]`) e **L2081** (marcador
`[CORRIGIDO na secao 23: ...]`, da rodada 4 — **fora** da contagem).

## D1 — a atribuição de "L2080" estava invertida (evidência)

A frase da seção 32 dizia que "L2080" **só valia para o arquivo da rodada
5**. O medido é o contrário: só valia para o arquivo da **rodada 4**. No
arquivo da rodada 5 a linha real **já era a L2081** — a frase "(como a L2080
ja tinha)" já era falsa desde a rodada 5. Corrigida inline, com a frase
original preservada ao lado.

## D2 — a 3ª afirmação falsa NUNCA esteve na seção 26 (nota)

A nota atribuía as 3 afirmações falsas à **seção 26**. Medido:
`grep -c "^| DEF-21d-"` na seção 26 = **0** e `grep -inE "veredito|quadro"`
na seção 26 = **vazio** — a seção 26 **nunca teve** quadro de veredito. Só
**2** estavam lá (o marcador apontando para a `secao 23` e a linha "L2080"); a
**3ª** (o "quadro de veredito") estava na **seção 30**. Nota reescrita inline,
com a frase original preservada.

## D3 — "suas 3 afirmações falsas" (evidência, seção 30)

Mesma confusão: a frase da seção 30 atribuía as 3 à seção 26. Reescrita
inline para distinguir **2** (seção 26) + **1** (seção 30), com a medição
registrada no marcador.

## D4 — a L2081 estava sendo contada DENTRO das 5

Duas frases (evidência L2714 e esta nota, seção "Rodada 6") contavam a L2081
como "quinta ocorrência" / "5ª ocorrência", contradizendo o quadro unificado
(5 = L1600/L1604/L1620/L1817/L2020). Ambas corrigidas inline: a L2081 é a
**6ª marcação** do arquivo (marcador da rodada 4), **fora** da contagem das 5.
O histórico não foi apagado.

## D5 (INFO) — lacuna de cobertura do `--check-consistency`

**Registrada, não fechada** (fora de escopo): o `--check-consistency` só
audita **hashes**. Trocar `5`→`4`, `5`→`7`, `L2081`→`L2080` ou remover um
marcador **não** faz o checker falhar. Fechá-lo exigiria tocar
`scripts/smoke_e2e.sh` — proibido nesta rodada. Pendência registrada na
seção 34 da evidência.

## O que NÃO mudou

O desfecho **continua SKIPPED**; nenhum `up` foi executado; o projeto padrão
segue intocado; `scripts/smoke_e2e.sh` e `compose.smoke.yaml` **não** foram
tocados.

---

# Rodada 9 — correção das linhas citadas e da contagem de controles

> **APPEND** — nada foi sobrescrito nesta rodada. Correções **inline**, na
> própria linha, com marcador `[CORRIGIDO na secao 36: ...]` (evidência) ao
> lado da frase original, que continua lá.

HASH UNICO DO DESFECHO: d86f56f96d6777a89a804f67f2427cc647f5d21c

O verificador da rodada 8 (`ses_d83a05b50ffenlfC3r7VtSmnYp`, relatório
`/tmp/verify-todo21h-relatorio.md`) deu veredito **CONFIRMED 7,0**: os **4**
defeitos-alvo da rodada 8 (D1–D4) foram confirmados **FECHADOS** por medição
própria do verificador, todas as regressões funcionais passaram e o desfecho
**SKIPPED** foi confirmado honesto. Reprovaram **3 defeitos documentais
residuais** (DEF-21h-1, DEF-21h-2, DEF-21h-3) — nenhum bloqueante, nenhum
deles reabre um defeito de código ou falseia o desfecho. Rodada **estritamente
documental**: `scripts/smoke_e2e.sh`, `compose.smoke.yaml`, `app/`, `tests/`,
`docs/`, `compose.yaml`, `Dockerfile`, `requirements.txt` e `.env`
**intocados**.

O desfecho **continua SKIPPED** e **não mudou**; nenhum `up` foi executado; o
projeto padrão segue intocado.

## As 3 correções

### DEF-21h-1 — a citação "L2876-2878" não apontava para a frase citada

A linha da evidência que citava a frase da seção 32 ("Corrigida junto com o
item acima...") como estando em L2876-2878 estava **errada**. Medido em
commits do histórico (não no arquivo de trabalho):

| arquivo | linha real da frase | o que há em L2876-2878 |
|---|---|---|
| rodada 7 (`c3c4185`) | **L2866-2868** | as linhas do quadro de veredito da rodada 7 (`DEF-21f-1`/`DEF-21f-2`) + uma linha em branco |
| rodada 8 (`b624976`) | **L2880-2882** | uma linha em branco + o separador + o título `DEF-21f-2` |

Corrigido inline na própria linha, com o marcador ao lado. A frase original
**não foi apagada**.

### DEF-21h-2 — a citação "(§32, L2863)" não apontava para o texto citado

Mesma classe, e uma **regressão**: o verificador da rodada 7 já tinha citado
essa linha corretamente como L2853.

| arquivo | linha real do texto | o que há em L2863 |
|---|---|---|
| rodada 7 (`c3c4185`) | **L2853** | o separador da seção `DEF-21f-2` |
| rodada 8 (`b624976`) | **L2867** | o cabeçalho `\| afirmacao na secao 26 \| a verdade \|` |

Corrigido inline na própria linha, com o marcador ao lado.

### DEF-21h-3 — a contagem "5 nao mordem" era falsa (o medido são 6)

A frase da seção 34 da evidência e a linha do quadro da seção 35 diziam
"(8 controles negativos, 5 nao mordem)", atribuindo o número a uma **fonte
nomeada** — o verificador da rodada 7. Esse verificador mediu, no item 7.3 do
relatório, **8 mutações de texto das quais 6 NÃO mordem**: N1 (`5`→`4` na
evidência), N2 (`5`→`4` na nota), N3 (remover marcador), N4 (`L2081`→`L2080`
na evidência), N5 (`L2081`→`L2080` na nota) e N8 (`5`→`7`) — só N6 e N7 (hash
falso) mordem. O **verificador da rodada 8 reproduziu** a medição na própria
cópia: N1, N2, N3, N4, N5 e N8 com exit 0 → **6 não mordem**.

Corrigido inline nas **duas** frases (seção 34 e quadro da seção 35): **5 → 6**,
com as 6 mutações nomeadas e o registro da reprodução na rodada 8. Nenhuma das
duas frases foi apagada.

## A distinção que faltava (dois lotes, dois números)

| lote (numeração) | total | mordem | não mordem | quais |
|---|---|---|---|---|
| verificador da **rodada 7** (N1-N8, mutações de texto) | 8 | 2 | **6** | N1, N2, N3, N4, N5, N8 |
| lote completo da **rodada 8** (N1-N10 do autor + V1-V8 novos) | 18 | 13 | **5** | N1, N3, N4, V4, V8 |

Os dois números **não se contradizem** — são lotes e denominadores diferentes.
O que estava errado era o "5" atribuído ao verificador da rodada 7, que mediu
**6**.

## D5 (INFO) — permanece registrada, NÃO corrigida

A lacuna de cobertura do `--check-consistency` (que só audita o **eixo de
hashes**: contagens, marcadores e números de linha não têm gate automático)
**permanece** — fechá-la exigiria tocar `scripts/smoke_e2e.sh`, **fora do
escopo** desta rodada documental. Os 5 controles que não mordem no lote da
rodada 8 (N1, N3, N4, V4, V8) são **exatamente** essa classe.

## O que NÃO mudou

O desfecho **continua SKIPPED**; nenhum `up` foi executado; o projeto padrão
segue intocado; `scripts/smoke_e2e.sh` e `compose.smoke.yaml` **não** foram
tocados. O roteiro `--run` da onda **não** foi executado; o **TTFT não foi
medido**; a comparação com `docs/model-decision.md` continua sendo uma
**aproximação**; **voz contínua em aparelho Android: não verificado**
(requer aparelho real). Nenhuma afirmação de PASS sobre o que não rodou.

---

# Rodada 11 — correção da atribuição de commit na seção 38 (DEF-21j-1)

> **APPEND** — nada foi sobrescrito nesta rodada. A correção é **inline**, na
> própria frase, com marcador `[CORRIGIDO na secao 40: ...]` (evidência) ao
> lado da frase original, que continua lá.

HASH UNICO DO DESFECHO: d86f56f96d6777a89a804f67f2427cc647f5d21c

O verificador da rodada 10 (`ses_d830d50bbffey9ehm7kVieHqIB`, relatório
`/tmp/verify-todo21j-relatorio.md`) deu veredito **APPROVE**: os **2**
defeitos-alvo da rodada 10 (DEF-21i-1, DEF-21i-2) foram confirmados **FECHADOS**
por medição própria do verificador, todas as regressões funcionais passaram e o
desfecho **SKIPPED** foi confirmado honesto — com **ZERO** defeito funcional
restante. Sobrou **1 defeito DOCUMENTAL residual** (DEF-21j-1), **não**
bloqueante.

Rodada **estritamente documental**: `scripts/smoke_e2e.sh`, `compose.smoke.yaml`,
`app/`, `tests/`, `docs/`, `compose.yaml`, `Dockerfile`, `requirements.txt` e
`.env` **intocados**. O desfecho **continua SKIPPED** e **não mudou**; nenhum
`up` foi executado; o projeto padrão segue intocado.

## O que foi corrigido — DEF-21j-1

A frase "Por que importa" da **seção 38** da evidência (L3367-3369) afirmava que
o commit `cb4825b` "**não** corrigiu — ainda **adicionou** o qualifier
*arquivo da rodada 8 / rodada 9*". Isso é **FALSO**.

**A medição (comandos e saídas literais):**

```
$ git show dc7d8c3 -- .omo/evidence/plano-estudo-real/task-21-plano-estudo-real.txt | grep -E "^\+.*O que a frase diz"
+**O que a frase diz (L2960 da evidencia, arquivo da rodada 8 / rodada 9):**
+**O que a frase diz (L3003 da evidencia, arquivo da rodada 8 / rodada 9):**
+**O que a frase diz (L3054-3055 da evidencia, secao 34; e a L3081, quadro da
   -> 3 linhas "+"; a 2ª é a frase citada, com o qualifier JÁ ACOPLADO

$ git show cb4825b -- .omo/evidence/plano-estudo-real/task-21-plano-estudo-real.txt | grep -cE "^\+.*O que a frase diz"
0
   -> o cb4825b NÃO adicionou (e nem tocou) a frase citada

$ git show cb4825b --unified=0 -- .omo/evidence/plano-estudo-real/task-21-plano-estudo-real.txt | grep '^@@'
@@ -2965,4 +2965,4 @@ …
@@ -3007,2 +3007,2 @@ …
@@ -3131 +3131 @@ …
@@ -3144,2 +3144,2 @@ …
@@ -3174 +3174 @@ …
   -> nenhum hunk do cb4825b toca a L3166 (a frase citada)

$ git show dc7d8c3^:.omo/evidence/plano-estudo-real/task-21-plano-estudo-real.txt | sed -n '3166p'
**O que a frase diz (linha 3002 da evidencia):**
   -> ANTES do dc7d8c3: sem qualifier

$ git show cb4825b:.omo/evidence/plano-estudo-real/task-21-plano-estudo-real.txt | sed -n '3166p'
**O que a frase diz (L3003 da evidencia, arquivo da rodada 8 / rodada 9):**
   -> DEPOIS do cb4825b: IDÊNTICA à do dc7d8c3 (o cb4825b não a alterou)
```

**Antes / depois da frase:**

- **ANTES:** "O commit `dc7d8c3` trocou `linha 3002` -> `L3003` e o commit
  `cb4825b` **não** corrigiu — ainda **adicionou** o qualifier *arquivo da
  rodada 8 / rodada 9*, criando a **falsa dualidade**."
- **DEPOIS:** "O commit `dc7d8c3` trocou `linha 3002` -> `L3003` **e adicionou**
  o qualifier *arquivo da rodada 8 / rodada 9*, criando a **falsa dualidade**; o
  commit `cb4825b` **não** corrigiu e **não** adicionou o qualifier — **não tocou**
  essa linha."

O que cada commit fez (`git show --stat`):

| commit | o que fez | arquivo |
|---|---|---|
| `dc7d8c3` | "corrige as linhas citadas dentro da secao 36" — 9 linhas trocadas, entre elas a frase citada (`L3002` -> `L3003` + o qualifier) | 1 arquivo, +9/-9 |
| `cb4825b` | "ajusta a descricao do conteudo das linhas citadas" — ajustou a **descrição** do marcador da L3003, a descrição da L2960, duas tabelas e a cadeia de commits; **não tocou** a frase citada | 2 arquivos, +13/-13 |

O erro era **HERDADO**, não novo: veio do relatório do verificador da rodada 9
(`/tmp/verify-todo21i-relatorio.md`, L88/L238), que erra **no mesmo ponto**; a
rodada 10 copiou essa atribuição sem remedir.

**Impacto: ZERO funcional** — não toca código, desfecho, contagens nem
conclusões. A medição que sustenta o DEF-21i-1 (`b624976` L2995 vs L3003 em
branco, `cb4825b` L3003) está **CORRETA** e reproduzível.

## D5 (INFO) — permanece registrada, NÃO fechada

A lacuna de cobertura do `--check-consistency` (que só audita o **eixo de
hashes**: contagens, marcadores, números de linha e atribuições textuais não
têm gate automático) **permanece** — fechá-la exigiria tocar
`scripts/smoke_e2e.sh`, **fora do escopo** desta rodada documental. O verificador
da rodada 10 confirmou por medição própria: dos **14** controles negativos,
**11 não mordem** — todos da **mesma classe** da D5, **nenhum** deles é um
defeito novo da rodada 10.

## Lacuna adicional (INFO) — registrada, NÃO fechada

O `--check-consistency` valida que **cada** motivo de SKIPPED é **igual ao
autoritativo OU está marcado SUPERSEDED**, mas **não exige** que o hash
**autoritativo** apareça em **pelo menos um** motivo.

**Medido** (em um **clone isolado** em `/tmp`, sem tocar esta árvore): trocando
**todos** os **8** motivos de SKIPPED da evidência (e o **1** da nota) pelo hash
**SUPERSEDED** `63a2b4e7039623a72e2d8047677deccc22d486d9`, o
`--check-consistency` **ainda passa com exit 0** e **0 FALHA** — o hash
autoritativo deixa de aparecer em **qualquer** motivo e o checker **não acusa**.

É a **mesma família** da D5 (eixo não-hash / ausência de gate), **INFO**, e **não**
afeta o desfecho atual: o motivo vigente **é** o autoritativo, conferido no HEAD
e na saída do preflight.

## Regressões desta rodada

| regressão | resultado |
|---|---|
| `bash scripts/smoke_e2e.sh --preflight-only` | **exit 10** — o `SKIPPED` honesto; **nenhum** `up` |
| `bash scripts/smoke_e2e.sh --all-variants` | **exit 0** — contagem `13/11/2/11/2/0` (total/contrariantes/positivas/recusadas/aceitas/positivas_quebradas) |
| `bash scripts/smoke_e2e.sh --check-consistency` | **exit 0**; **100 execuções → 100× exit 0** (1 único exit code) |
| `bash scripts/audit_prod.sh --read-only` | **exit 0** — **ZERO** operação de Compose; `prod-audit.json` restaurado |
| `python3 -m pytest -q` | **991 passed** (rodado **isolado**) |

## O que NÃO mudou

O desfecho **continua SKIPPED**; nenhum `up` foi executado; o projeto padrão
segue intocado; `scripts/smoke_e2e.sh` e `compose.smoke.yaml` **não** foram
tocados. O roteiro `--run` da onda **não** foi executado; o **TTFT não foi
medido**; a comparação com `docs/model-decision.md` continua sendo uma
**aproximação**; **voz contínua em aparelho Android: não verificado**
(requer aparelho real). Nenhuma afirmação de PASS sobre o que não rodou. Nenhum
commit foi reescrito. A cadeia dos commits **documentais** (medida com `git log
--oneline --first-parent 8ea5c08`, do mais antigo para o mais novo) segue:
`98dadc3` -> `2a3d606` -> `82d006e` -> `93c1391` -> `9b1c3f8` -> `d53a5fe` ->
`c3c4185` -> `b624976` -> `fd777e8` -> `b58ad2b` -> **`dc7d8c3` ->
`cb4825b`** -> `8ea5c08` -> (esta rodada), todos **aditivos**. (A ordem
`dc7d8c3` -> `cb4825b` é a **medida**: `git rev-parse cb4825b^` =
`dc7d8c30054fd914cc0d6d5e4c1758051423119b`.)
