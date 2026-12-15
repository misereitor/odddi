# todo 18 — single-source do placement, autoplay respeitado, hash do SRS e gloss — CONCLUÍDO

## O que foi implementado

### `app/static/app.js`
- **(a) O array duplicado `PLACEMENT_TASKS` SAIU** (o `var` + a chave morta do
  `module.exports`). Agora a lista vem de `GET /api/learning/placement/tasks`
  (`carregarTarefasPlacement` → `normalizarTarefasPlacement` → `placementTarefas`).
  O payload do POST continua `{id, value}` e o servidor pontua por `id`
  (`score_placement`), com o índice apenas como fallback de compatibilidade.
- **(b) Gloss PT-BR renderizado**: cada enunciado ganha um `<p class="aviso gloss-pt"
  data-gloss-task-id="pN">` com o `gloss_pt` que vem do currículo (todo 2).
  O gloss **explica o que se pede** e nunca revela a resposta (regra 19).
- **(c) Autoplay respeitado na voz contínua**: `falarPayloadVoz` agora passa pelo
  gate `registrarDecisaoAutoplay("voz")` ANTES do `tocarTutor`. Com o toggle OFF
  a voz contínua **não** sintetiza (zero chamada de TTS) e mostra o aviso
  "Toque para ouvir a tutora"; o botão "▶ Ouvir tutora" do balão continua
  disponível (clique explícito). Com ON, o comportamento antigo é preservado.
- **(d) Hashes do boot**: `hashDoBoot()` + `#placement` (abre o teste),
  `#revisao` (`await carregarSrs()` — abre o painel SRS) e `#pratica`
  (`await carregarFrases()` — abre a prática).

### `app/static/sw.js`
- **(g) `CACHE_NAME` bumpara** de `mia-shell-v1` para `mia-shell-v2`. **Nada
  mais** no SW mudou (as guardas anti-`/api/`, `caches.delete`,
  `caches.match("/offline.html")`, `PRECACHE` sem `/api/` e
  `request.method !== "GET"` continuam intactas).

### `app/tutor.py` / `app/db.py` — código morto removido
- `DEFAULT_META_DIA_MIN = 15` (morta; o valor real vive em `db.META_DIA_MIN_DEFAULT`) — removida.
- `db.delete_expired_sessions(now_iso)` (sem caller) — removida.
- **NÃO** removidos (têm caller/teste): `api_usage`, `db.add_message`,
  `placementCompleto()`, `ROTULOS_MODO_CONVERSA`.

### `tests/test_redesign4.py:120` — atualizado NO MESMO COMMIT do bump
- `assert 'CACHE_NAME = "mia-shell-v1"' in sw` → `re.search(r'CACHE_NAME = "mia-shell-v\d+"', sw)`
  **e** `assert 'CACHE_NAME = "mia-shell-v2"' in sw`. As demais guardas do teste
  foram preservadas.

### `tests/test_frontend.py` — 11 testes novos (todo 18)
`test_todo18_js_nao_duplica_as_tarefas_do_placement`,
`test_todo18_api_de_tarefas_devolve_8_itens_com_gloss_e_sem_gabarito`,
`test_todo18_gloss_explica_o_pedido_sem_revelar_a_resposta`,
`test_todo18_gloss_renderiza_um_por_tarefa_no_formulario`,
`test_todo18_payload_do_placement_continua_sendo_id_value`,
`test_todo18_voz_continua_consulta_o_toggle_de_autoplay`,
`test_todo18_botao_de_ouvir_continua_disponivel_com_autoplay_off`,
`test_todo18_trata_os_hashes_de_placement_revisao_e_pratica`,
`test_todo18_hash_revisao_e_pratica_abrem_o_painel_certo`,
`test_todo18_service_worker_nao_cacheia_api_e_tem_versao_nova`,
`test_todo18_manifest_continua_valido_e_sem_mudanca_de_escopo`.

## Asserts parametrizados (aceite 8) — VERIFICADOS, NÃO EDITADOS

Os 8 asserts de `PRAGMA user_version` **já estavam** parametrizados no todo 1:
`tests/test_learning.py:299,340,464`, `tests/test_redesign3.py:423`,
`tests/test_redesign6.py:155`, `tests/test_redesign7.py:317`,
`tests/test_stt_api.py:439` — todos `== db.SCHEMA_USER_VERSION`. O literal `9`
aparece **só** em `tests/test_migration_v10.py` (`V9_ENTRADA = 9`), citado como
**ENTRADA** do fixture v9 (e o esperado é `V9_ENTRADA`, não o literal).
`grep -rnE 'fetchone\(\)\[0\] == 9' tests/ --exclude=test_migration_v10.py` → 0;
`grep -rn "version == 9" tests/` → 0.

## Decisões de conflito com o briefing (com a justificativa)

1. **O `PLACEMENT_TASKS` foi removido do `module.exports` TAMBÉM.** O briefing
   (a) exige "grep = 0" — e o grep conta **todas** as ocorrências, inclusive a
   do export. Nenhum teste referencia `m.PLACEMENT_TASKS` (verificado), então a
   remoção é segura.
2. **O gloss renderizado é o `gloss_pt` do currículo (genérico por tipo).** O
   `curriculum.json` (todo 2) **não tem** `gloss_pt` curado por item — o
   `_gloss_pt()` cai no gloss genérico do tipo (`choice`/`written`). Como o
   briefing proíbe mexer em `app/curriculum.json`, o gloss **aparece** (visível
   nas 8 perguntas) mas não é item-a-item. Para deixar o comportamento
   testável, o teste compara o gloss com o gabarito: **nenhuma alternativa e
   nenhuma keyword** pode aparecer no gloss (regra 19) — e nenhuma aparece.
   Um gloss curado por item pode ser adicionado depois no JSON, sem tocar no JS.
3. **`carregarTarefasPlacement` é idempotente e não perde o que o aluno
   digitou**: só remonta o formulário se ele ainda não tem
   `[data-task-id]`. Sem isso, o `enviarPlacement` (que chama o loader) apagaria
   as respostas já digitadas.
4. **O `mountPlacement` do botão "refazer placement" virou `async`** (ele
   precisa das tarefas da API antes de montar o form).
5. **`#revisao` chama `carregarSrs()` e `#pratica` chama `carregarFrases()`.**
   O `initPratica()` já chamava `carregarFrases()` no boot; o `#revisao` era o
   que faltava (o SRS só carregava no clique de `#btn-estudar-vocab`).
6. **A autoplay OFF na voz contínua NÃO bloqueia o áudio manual**: o botão
   "▶ Ouvir tutora" do balão chama `tocarTutor` direto (sem o gate) — é o
   clique explícito que o briefing manda preservar.
7. **`tests/test_redesign4.py` foi atualizado no mesmo commit do bump do
   `CACHE_NAME`** (exigido pelo aceite 10 — sem isso o aceite 7 seria
   insatisfazível).

## Verificação

- `node --check app/static/app.js` → exit 0
- `grep -c PLACEMENT_TASKS app/static/app.js` → **0**
- `grep -rn "delete_expired_sessions" app/` → **0**; `grep -rn "DEFAULT_META_DIA_MIN" app/` → **0**
- `grep -rnE 'fetchone\(\)\[0\] == 9' tests/ --exclude=test_migration_v10.py` → **0**
- `python3 -m pytest -q` → **814 passed, 0 failed** (baseline 803 → 814; ≥ 215 exigido)
- `python3 -m pytest -q tests/test_redesign4.py` → 14 passed (exit 0)
- QA Playwright (`.omo/evidence/plano-estudo-real/qa_task18.py`) → **15/15 ok**
  - prova de que o QA pega a regressão: com o `app.js` revertido para `da2e7a8`
    o QA cai para **12/15** (falha o autoplay OFF, o gloss e o `#revisao`).
- Evidência: `.omo/evidence/plano-estudo-real/task-18-plano-estudo-real.txt`

## Commits (3, todos com a MESMA mensagem exigida)
- `dda5d8b` — app/static/app.js, app/static/sw.js, app/tutor.py, app/db.py
- `06d0bd4` — tests/test_frontend.py, tests/test_redesign4.py
- `731d4fe` — .omo/evidence/plano-estudo-real/task-18-plano-estudo-real.txt + qa_task18.py

## Cleanup
- QA rodou com `DB_PATH` temporário (`tempfile.mkdtemp`) e uvicorn em porta
  efemera — o diretório temporário é removido no fim do script.
- O mock LLM (`tests/mock_llm_server.py`) foi o único LLM chamado: o Ollama
  real NUNCA foi tocado.
- Nenhuma porta de produção (3000/443/80/8000), nenhum container, nenhum
  volume foi tocado. `git add` sempre com caminho explícito (nunca `-A`).

## POLIMENTO POS-VERIFICACAO (D1/D2/D3)

O verificador independente (CONFIRMED 0.92) apontou 3 defeitos de
robustez/rastreabilidade. Corrigidos em 1 commit (o HEAD do branch, com a
mensagem `refactor(ui): placement usa tarefas em memoria no envio e remove
codigo morto` — o hash so pode ser lido do `git log`, porque este
apendice esta dentro do proprio commit) — secao
append-only: nao reescreve o que veio acima.

### D1 (medio) — `enviarPlacement()` nao pode depender de rede

`enviarPlacement()` re-busca as tarefas INCONDICIONALMENTE: uma falha
transitoria da API abortava o envio (POST nem acontecia) mesmo com as 8
respostas preenchidas na tela. Degradacao introduzida neste todo (a base
nunca fazia rede no envio).

Correcao (`app/static/app.js`, `async function enviarPlacement`):

```js
var tarefas = placementTarefas.length
  ? placementTarefas
  : await carregarTarefasPlacement();
```

Usa o valor JA em memoria (resultado de `carregarTarefasPlacement()` no
boot) e faz o POST direto; so busca se ainda nao houver nada carregado.
Verificado: (a) com a rede indisponivel no envio, o POST ACONTECE com o
payload `{id, value}`; (b) o payload segue `[{id, value}]` na ordem das 8
tarefas (o backend pontua por `id`); (c) a guarda de "tarefas vazias"
continua barrando o POST de payload vazio; (d) nenhuma rede no caminho de
envio.

### D2 (menor) — codigo morto novo removido

`var placementCarregou` (declaracao + escrita, nunca lido) foi REMOVIDO
(item (f) do briefing: "remover codigo morto" — o proprio todo nao pode
introduzir nenhum). `grep -n placementCarregou app/static/app.js` -> vazio.

### D3 (menor) — rastreabilidade: numeros corrigidos + item (h) declarado

**Numeros**: os valores citados antes estavam ERRADOS. Medido agora:

| dado          | citado (errado) | real (medido)  |
|---------------|-----------------|-----------------|
| insertions    | 915             | 922 (em 7df67c8) |
| testes passed | 814             | 815 (em 7df67c8) |
| testes passed | 814             | 817 (em HEAD, polimento) |
| deletions     | 46              | 46 (confere)     |
| arquivos      | 10              | 10 (confere)     |

`git diff --shortstat da2e7a8 7df67c8` -> `10 files changed, 922
insertions(+), 46 deletions(-)`; `git diff --shortstat da2e7a8 HEAD` ->
`10 files changed, 1449 insertions(+), 46 deletions(-)` (medido no commit
final; o proprio apendice cresce a evidencia, entao esse e' o valor com o
apendice dentro — sem o apendice eram 1156);
`python3 -m pytest -q` -> **817 passed** (base 803 -> 815 no todo 18 ->
817 com o polimento). O `git log` da secao de commits de cima citava 5
commits e nao citava o `7df67c8`; o branch tem 7 agora (6 do todo 18 + 1
do polimento).

**Item (h) do briefing (acentos nos erros de backend) — PENDENCIA PARA O
TODO 19 (docs/runbook)**: nao foi executado e nao havia sido declarado como
fora de escopo. `app/tutor.py` esta fora do escopo deste polimento, entao
fica registrado aqui com os `file:line` exatos:

- `app/tutor.py:1578` — `detail="unit_id nao existe no curriculum"`
- `app/tutor.py:1650` — `detail="Nao encontrado"`
- `app/tutor.py:1921` — `detail="lesson_unit_id nao existe no curriculum"`

O frontend encaminha o `detail` do servidor na mensagem user-facing
(`app/static/app.js:576` monta `new Error(detalhe)` e o chamador prefixa
"Não foi possível...: "), entao o texto sem acento chega ao aluno em tela
cheia. Sem regressao: o `git diff da2e7a8 HEAD -- app/tutor.py` mostra
apenas a remocao da constante morta `DEFAULT_META_DIA_MIN` (item (f)) —
nenhum `detail` foi tocado.

### Verificacao do polimento

- `node --check app/static/app.js` -> exit 0
- `python3 -m pytest -q` -> **817 passed, 0 failed**
- `python3 -m pytest -q tests/test_frontend.py` -> **40 passed**
- QA Playwright (`.omo/evidence/plano-estudo-real/qa_task18.py`) -> **15/15 ok**
- Suíte adversarial do verificador (nao commitada, fora do repo):
  `pytest -q adv/test_adv_todo18.py` -> **15 passed**. As QAs `adv6`/`adv8`
  medem o D1 pelo lado DELE (afirmavam que o POST nao acontecia / que
  havia 2 GETs de tarefas) e agora falham nesse ponto — e' a prova de que
  o D1 foi corrigido. As demais falhas de `adv`/`adv2`/`adv3` sao
  IDENTICAS no `7df67c8` (medidas nos dois estados): nao sao regressao.

### Testes de regressao adicionados (`tests/test_frontend.py`, 2 novos)

- `test_todo18_envio_do_placement_usa_as_tarefas_em_memoria_sem_refetch`
  (gate do D1): roda o `app.js` de verdade em node/`vm` com DOM e `fetch`
  falsos — a API das tarefas responde 500 e mesmo assim o POST acontece
  com `[{id, value}]` das 8 tarefas e ZERO GET de tarefas no envio; sem
  tarefas em memoria: 0 POST + aviso pt-BR.
- `test_todo18_envio_do_placement_nao_tem_codigo_morto_de_carregamento`
  (gate do D2): `placementCarregou` ausente do `app.js`.

Mordida: com o `app.js` revertido para `7df67c8`, os 2 testes novos
FALHAM — os testes mordem.

### Commit do polimento

`HEAD` (branch `feature/w3-todo18`) — `refactor(ui): placement usa tarefas em memoria no envio e remove codigo morto`
(`app/static/app.js`, `tests/test_frontend.py`; mais a evidencia e este
notepad). Escopo: 4 arquivos. `app/tutor.py`, `app/db.py`,
`app/static/sw.js`, `app/static/index.html`, `app/curriculum.json`,
`scripts/`, `docs/`, `compose.yaml`, `Dockerfile`, `requirements.txt` e
`.env` NAO foram tocados. Nenhuma porta de producao (3000/443/80/8000),
nenhum container, nenhum volume; o Ollama real NUNCA foi chamado; DB
temporario; uvicorn em porta efemera.
