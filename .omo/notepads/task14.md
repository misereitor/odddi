# todo 14 — `/plano`: escada de passos, status derivados e links — CONCLUÍDO

## O que foi implementado

### `app/static/plano.html` (reescrito)
- **Nível**: `#nivel-motivo` (a razão) + `#nivel-ajuste` (o ajuste de
  apoio) ao lado do `#nivel-atual`; o seletor manual `#select-nivel` /
  `#btn-salvar-nivel` **continua** (é o override explícito do aluno).
- **Editor de meta**: `#meta-dia-min` (input number, `value="15"` por
  default) + `#btn-salvar-meta` + `#meta-status`.
- **Sessão de hoje** (seção nova): `#plano-motivo` (o `reason` do dia),
  `#plano-resumo`, `#plano-itens` (a lista do plano), o botão NOVO
  `#btn-encerrar-sessao` e o `#sessao-status`.
- **Unidade atual**: `#unidade-atual-objetivo` +
  `#unidade-atual-passo` (o **passo ativo** real) + `#unidade-atual-status`.
- **Escada de passos** (seção nova): `#escada-unidade`, `#escada-status`,
  `#escada-motivo`, `#escada-passos` (a `<ol>` dos 4 passos),
  `#btn-iniciar-passo`, `#btn-encerrar-tarefa`, `#escada-erro`.
- **Painel SRS**: o card ganha o container `#srs-cartao`; os DOIS modos
  são explícitos (`#btn-modo-autoteste` / `#btn-modo-auto-relato` com
  `aria-pressed`), o campo de resposta do autoteste (`#srs-resposta` +
  `#btn-enviar-autoteste`, dentro de `#srs-resposta-linha`) e o painel de
  notas (`#srs-notas`, que so aparece no auto-relato).
- O texto do painel explica a diferença entre os dois canais (regra 4/19).
- O "Marcar unidade como concluída" da tela de **conversa** NÃO foi
  tocado (é do todo 15).

### `app/static/app.js`
- **A trilha** (`renderTrilha`) consome `GET /api/learning/units` (as
  **34** unidades) e **não** mais `GET /api/learning/path`. Cada
  unidade é um `<button data-unit-id>` clicável, com o `can_do`
  (`.trilha-can-do`), o **status do servidor** (`.status status-*`) e o
  **MOTIVO** (`.trilha-motivo`, texto visível). Agrupamento por nível
  (`li[data-nivel]`).
- **`renderEscada(unitId, escada)`** renderiza os 4 passos com
  `data-step-id`, `data-step-kind`, `data-step-estado`, o `tipo`
  rotulado, o `can_do` e o `prompt_pt`.
- **O estado do passo é do servidor**: `carregarEscadaDaUnidade` chama
  `GET /api/learning/units/{unit_id}` (o detalhe, com `status`, `motivo`
  e o estado por passo) e cai para
  `GET /api/learning/units/{unit_id}/steps` quando essa rota ainda não
  existe (o todo 8 não está no base deste lane). **O JS nunca
  recalcula status** — quando o detalhe não traz o estado, a tela diz
  "Estado não informado" em vez de inventar `pendente`.
- **`passoAtivoDaEscada`**: o passo ativo é o primeiro que ainda não
  está completo (`pendente`/`em_andamento`/`nao_verificavel`); o card
  da unidade atual mostra "Passo ativo: …".
- **"Encerrar sessão"** (`encerrarSessao`) chama
  `POST /api/learning/plan/finish` com **só** `{session_id}` (lido do
  `GET /api/learning/plan/current`). **Não** chama
  `POST /api/learning/attempts` e **não** marca `dominada`.
- **"Encerrar esta tarefa"** (`encerrarTarefaDaUnidade`) usa a rota
  **legada** `POST /api/learning/attempts` com `{unit_id, status:"completed"}`
  (a que o todo 8 mantém). **Nenhuma rota `/units/{id}/close` foi
  inventada** (teste que garante).
- **Nível** (`carregarInsightsNivel`/`renderInsightsNivel`) vem de
  `GET /api/learning/level/insights`, com a `reason` e o
  `support_adjustment` visíveis. O perfil só preenche o nível quando os
  insights ainda não chegaram (`insightsNivel`).
- **Meta** (`salvarMetaDia`) faz `PATCH /api/learning/meta` com
  **só** `{meta_dia_min}` e recarrega os insights (prova visual de que
  a meta **não** mexe no nível).
- **Plano do dia** (`carregarPlanoDoDia`/`renderPlanoDoDia`) renderiza o
  `reason` do dia **verbatim** em `#plano-motivo` (número real + motivo
  do desvio; nunca promete 3) e a lista de itens em `#plano-itens`.
- **Painel SRS com DOIS modos**:
  - `MODO_AUTOTESTE` (j1): o card mostra **só a palavra em inglês**
    (`#srs-pt` fica `oculto`); o request leva
    `{response, opportunity_id}` e **nunca** `grade`.
  - `MODO_AUTO_RELATO` (j2): o card mostra a palavra **e** a tradução;
    o request leva **só** `{grade}` e **nunca** `response`.
  - A **tradução do (j2)** vem de `GET /api/vocab/due` (casada por
    `vocab_id`) — a única forma de alcançar os itens `source='llm'`.
  - O **modo (j1) nunca consome** esse endpoint para o card (a
    tradução não entra no DOM do autoteste).
  - "Tem chave curada" = **tem oportunidade** (a regra é do servidor:
    o autoteste só aceita `source='curated'`), então um item `llm`
    (sem oportunidade) **só oferece o auto-relato** (o botão fica
    desabilitado e o modo troca sozinho).
- `ROTULOS_STATUS_UNIDADE` / `ROTULOS_ESTADO_PASSO` / `rotuloTipoPasso`
  exportados para o node (testes puros).

## Asserts trocados nos testes existentes (autorizados pelo briefing)
- `tests/test_frontend.py` (`test_confirmation_and_stt_flow_present_in_js`):
  o marcador `"/api/learning/path"` → `"/api/learning/units"`.
  **Todas** as demais asserções daquele teste ficaram intactas
  (`MediaRecorder`, `"/api/stt"`, `needs_confirmation`,
  `transcript-confirm-btn`, `canSendTranscript`, `sttNeedsConfirmation`,
  `"/api/tts/reply"`, `"/api/vocab/due"`, `"/review"`, `"/api/progress"`,
  `"/api/learning/placement"`, `"/api/auth/logout"`, `"/api/auth/me"`,
  `provider_api_available`) — conferido por `git diff` (1 linha de
  marcador trocada + o comentário que a explica).

## Testes novos (todos casam com `-k "trilha or steps or nivel"`)
27 testes novos em `tests/test_frontend.py`:
- `test_todo14_trilha_*` (4): a fonte da API, as 34 unidades clicáveis
  com `can_do`, o agrupamento por nível, o JS não inventa `dominada`.
- `test_todo14_steps_*` (11): a escada de 4 passos com `step_id`/`kind`/
  estado, a renderização no JS, o estado vem do servidor, o passo
  ativo, o motivo visível, o SRS nos 2 modos (harness node/vm), a
  evidência `verificada` do autoteste, o auto-relato sem evidência, a
  tradução do `vocab/due`, as oportunidades sem tradução, o desvio do
  piso de SRS (0 e 2 palavras), o `node --check`, o
  `PLACEMENT_TASKS` ausente e os ids novos do HTML.
- `test_todo14_nivel_*` (5): o nível vem do insights, a razão com o
  auto-apply pausado, a meta em 15 por default, salvar a meta não muda
  o nível (UI e servidor), o seletor manual intacto.
- `test_todo14_encerrar_*` (3): o `plan/finish` (sem `attempts`), o
  status ≠ `dominada` depois do finish, a rota legada da tarefa e a
  entrega sem nota, e nenhuma rota `/close` inventada.
- `test_todo14_status_*` (2): o motivo como texto e o motivo na API.

## Conflitos resolvidos (briefing vs código existente)
1. **`GET /api/learning/units/{unit_id}` (o detalhe com o estado por
   passo) NÃO está no base deste lane** — é do todo 8 (`5b91be8`,
   branch wave2, que o briefing proíbe mesclar aqui). O JS **consome
   essa rota** (é o contrato do briefing) e **cai** para
   `GET /api/learning/units/{unit_id}/steps` quando ela não existe; o
   estado nunca é recalculado no cliente (sem estado, a tela diz
   "Estado não informado"). O QA (Playwright) **intercepta** a rota de
   detalhe com o payload do todo 8 (como o aceite (2) pede: "a API de
   unidades mockada") para exercitar o contrato completo.
2. **A rota legada `POST /api/learning/attempts` neste base ainda é a
   do R3** (grava `acertos=1/total=1`, sem `evidence_state`/
   `kind='manual_close'` e sem `unit_status` no body) — o contrato
   completo é do todo 8. O teste do todo 14 **não presume** o
   `unit_status`: ele verifica o **comportamento** (a entrega não marca
   `dominada` — o derive do servidor continua `nao_iniciada`).
3. **`GET /api/vocab/due` não devolve a coluna `source`** (a forma da
   lista é um contrato de `tests/test_learning.py`). Em vez de adivinhar
   o `source`, o cliente usa a **regra do servidor**: tem
   `opportunity_id` ⇒ tem chave curada (o autoteste só aceita
   `source='curated'`); sem oportunidade ⇒ só auto-relato.
4. **`GET /api/learning/path` continua no backend** (não foi removido:
   o todo 8 e o `tests/test_redesign3.py` ainda o usam). Só o
   **frontend** parou de consumi-lo.

## Verificação
- `node --check app/static/app.js` → **OK**
- `python3 -m pytest -q tests/test_frontend.py -k "trilha or steps or nivel"`
  → **27 passed** (antes coletava 0 — agora coleta 27 ≥ 1).
- `python3 -m pytest -q` (suíte completa) → **ver evidência**.
- QA manual (Playwright 390x844, `.omo/evidence/plano-estudo-real/qa_task14.py`)
  → **35/35 ok** (trilha, motivo, escada, nível, meta, Encerrar sessão,
  os dois canais do SRS, o item `llm`, o desvio do piso de SRS).

## Commits
- `825e20b` — `feat(ui): escada de passos e status derivados no plano`
  (`app/static/plano.html` + `app/static/app.js`)
- (commit final com os testes, a evidência e esta nota) —
  `feat(ui): escada de passos e status derivados no plano`

## Cleanup
- QA rodou com `DB_PATH` temporário (`/tmp/qa-task14-*/qa.db`), removido
  no fim; porta efemera do uvicorn; o Ollama de produção **nunca** foi
  chamado (mock LLM de `tests/mock_llm_server.py`).
- Nenhum container/porta de produção tocado (3000/443/80/8000).
- Nenhum dado real de aluno em log/fixture/evidência (só `ana@qa.local`).

================================================================================
REPARO (2a rodada) — o verificador REJEITOU a entrega `37aba4c` (6,5/10)
================================================================================
Commits do reparo (5, msg unica `fix(ui): kind real da escada e cobertura que morde`):
  c6a0935 — `app/static/app.js` + `tests/test_frontend.py` (D1, D3, D4)
  0be0486 — `.omo/evidence/plano-estudo-real/qa_task14.py` (mock com o payload REAL)
  c927c11 — `app/static/app.js` (guarda de resposta obsoleta + card coherente)
  9e4a763 — `tests/test_frontend.py` (harness modular por cenario)
  53e9548 — `tests/test_frontend.py` (kind/estado do DOM comparados com o PAYLOAD)
  (+ commit final com a evidencia e esta nota)

## Decisoes de reparo

### D1 (GRAVE) — o `kind` vem do `/steps`, o `estado` vem do DETALHE
O verificadordiscovery: a rota REAL `GET /api/learning/units/{unit_id}` (todo 8,
`app/learning.py:3052-3100`) devolve por passo so
`step_id`/`tipo`/`ordem`/`prompt_pt`/`itens`/`estado` — **sem `kind`**. O `kind`
(`verificada`/`praticada`) so existe em
`GET /api/learning/units/{unit_id}/steps` (todo 7, `app/learning.py:1254`).

**Decisao**: o `/plano` passa a consumir as **DUAS** rotas e a **combina**
(`combinarEscada`):
  - `kind`/`can_do`/`prompt_pt`/`items` vem do `/steps` (todo 7);
  - `estado` + `status`/`motivo` da unidade vem do DETALHE (todo 8).
O `estado` **NUNCA** e recalculado no JS: e' copiado do servidor (e' o mesmo
`estado: d.estado || ""` de antes — so mudou de bloco). O fallback (detalhe
em 404) continua sendo o `/steps`, e nesse caso o estado fica VAZIO ("Estado
nao informado"), nunca inventado.

`kindDoPasso(passo)` devolve a etiqueta do servidor: o `kind` do passo; se o
passo nao o trouxer, o `kind` do PRIMEIRO ITEM (que tambem e' etiqueta do
servidor). **NUNCA** se deduz a etiqueta pelo `tipo` (isso seria o cliente
decidindo) e **NUNCA** se escreve um texto chumbado no JS.

O `can_do` do passo **nao** tem fallback para o `can_do` da UNIDADE: o `s3` nao
o traz de proposito (`app/curriculum.py:781-785` — para nao vazar a traducao da
palavra em branco). O JS nao escreve nenhum `can_do` proprio.

Guarda nova: se o aluno trocou de unidade no meio da carga, a resposta antiga
nao pinta a escada (`carregarEscadaDaUnidade` compara com
`unidadeSelecionadaId`).

### D3 (MEDIO) — cobertura que MORDE (comportamento, nao presenca de string)
O verificador showed que 2 mutacoes nao mordiam: inventar `estado="pendente"`
no JS e inventar a rota `/units/{id}/close` (esta ultima so era coberta em UM
bloco do JS).

**Decisao**: um harness node/vm PROPRIO (`_T14_HARNESS_ESCADA_JS`) com cenarios
ISOLADOS, alimentado pelo payload REAL das duas rotas:
  - `"kind-real"`  -> o `data-step-kind` do DOM tem que ser IGUAL ao `kind` do
    payload do `/steps`; o `data-step-estado` tem que ser IGUAL ao `estado` do
    payload do DETALHE.
  - `"estado"`     -> com um passo SEM `estado`, o DOM tem que dizer "Estado nao
    informado" e NUNCA "Pendente" (e o atributo fica vazio).
  - `"close"`      -> NENHUMA URL chamada pode conter `/close` (e nenhum POST
    em `/api/learning/units/...`).
  - `"cartao"`     -> o cartao "Unidade atual" fala da unidade ESCOLHIDA.
  - `"plan-finish"`-> o "Encerrar sessao" faz POST em `/api/learning/plan/finish`
    e NUNCA em `/api/learning/attempts`.
O caminho exercitado e o do ALUNO (`abrirUnidade` -> `carregarEscadaDaUnidade`
-> `renderEscada`), nao uma chamada interna — por isso a mutacao da rota
`/close` em QUALQUER bloco morde.

O gate `-k "trilha or steps or nivel"` passou a coletar **36** testes (antes
27): os 3 testes do `plan/finish`/da rota legada foram RENOMEADOS para
`test_todo14_steps_encerrar_*` (para casar com o `-k` do briefing) e o
`plan/finish` ganhou um assert DE COMPORTAMENTO no harness (antes so havia
presenca de string, e o verificador mostrou que a mutacao M2 mordia FORA do
gate).

**Resultado dos controles negativos** (mutacoes em copia temporaria
`/tmp/opencode/t14/mutwork`, nunca no branch) — todas mordem DENTRO do gate:
  M-D3-a (recalcula o estado)        -> 2 failed (o estado + o fallback)
  M-D3-b (`/close` em carregarEscada) -> 1 failed (nao_chama_rota_de_close)
  M-D3-c (`/close` em abrirUnidade)   -> 1 failed (nao_chama_rota_de_close)
  M-D1   (para de consumir o /steps)  -> 2 failed (kind real + fallback)
  M-D4   (cartao volta a unidade antiga) -> 1 failed (cartao_unidade_atual)
  M-plan (plan/finish -> attempts)    -> 2 failed (harness + assert estatico)

### D4 (INFO) — o cartao "Unidade atual" segue a unidade escolhida
`renderUnidadeAtual` (o boot) e a NOVA `atualizarCartaoUnidadeAtual(unitId,
escada)` (chamada por `renderEscada`) fazem `#unidade-atual-objetivo`,
`#unidade-atual-status` e `#btn-unidade-atual` falarem da unidade SELECIONADA
na trilha. O objetivo/status/motivo sao os do SERVIDOR para aquela unidade
(`unidadeDaTrilha` le a MESMA lista de `GET /api/learning/units`).
`abrirUnidade` marca a unidade escolhida ANTES da carga (a resposta antiga nao
sobrescreve a escolha).

### D2 (GRAVE) — FORA DO ESCOPO, NAO CORRIGIDO AQUI
O `app.js` do todo 14 chama `POST /api/learning/plan/finish` (exigido pelo
briefing do 14, aceite (f)), o que torna obsoleto o assert do todo 13
(`assert '"/api/learning/plan/finish"' not in js`). Esse teste **nao esta' nesta
branch** (e' do branch do root, `feature/w3-integration`) e **nao foi editado
aqui** — a correcao do assert e do root. O mesmo vale para o conflito de merge
do `tests/test_frontend.py` (resolvido por concatenacao).

## Como o D1 foi provado (honestamente)
1. O payload REAL das 2 rotas foi capturado do backend do **wave3**
   (`16a7a03`, que tem o todo 8) e conferido:
   `detalhe step keys: [step_id, tipo, ordem, prompt_pt, itens, estado]`
   (SEM `kind`) x `steps step keys: [..., kind, ...]` (COM `kind`).
2. O harness novo rodou com ESSE payload real: `exit 0 / NODE_TODO14_ESCADA_OK`.
3. O MESMO harness, com o app.js ANTIGO (`37aba4c`) e o MESMO payload real:
   `exit 1` — `o kind do servidor tem que aparecer no DOM: ["","","",""]`
   (o "Tipo: " vazio do D1, reproduzido).
4. O QA (Playwright) passou a interceptar as DUAS rotas com o contrato REAL
   (detalhe SEM `kind`, `/steps` COM `kind`): 40/40 ok. Contra o app.js
   pre-fix, o MESMO QA falha em (3) e (3b): 35/40.

## Comandos (depois do reparo)
- `node --check app/static/app.js` -> exit 0
- `python3 -m pytest -q tests/test_frontend.py -k "trilha or steps or nivel"`
  -> **36 passed**, 42 deselected (antes: 27 passed) — coleta 36 (>= 1)
- `python3 -m pytest -q` -> **855 passed** (antes: 849) — exit 0
- `python3 .omo/evidence/plano-estudo-real/qa_task14.py` -> **40/40 ok**
  (antes: 35/35, mas com o payload FABRICADO)
- AST-diff `4fa6481 -> 53e9548`: 0 funcoes removidas, 0 asserts removidos
  (139 -> 272 asserts, 40 -> 89 funcoes)

## Nada de `app/*.py` foi tocado
`git diff --name-status 4fa6481 53e9548`:
  A .omo/evidence/plano-estudo-real/qa_task14.py
  A .omo/evidence/plano-estudo-real/task-14-plano-estudo-real.txt
  A .omo/notepads/task14.md
  M app/static/app.js
  M app/static/plano.html
  M tests/test_frontend.py

## Merge com a branch de integracao do root (verificacao extra)
- `git merge --no-commit --no-ff 3be3c7d` em `feature/w3-integration`
  (`9e84599`): **0 CONFLITOS**.
- No merge: `36 passed` no gate `-k` e **949 passed** na suite completa.
- O root ja tinha mesclado a entrega PRE-FIX (`37aba4c`) e corrigiu la os 2
  testes do D2 (`46cac87`); o reparo (3be3c7d) AINDA NAO esta' na branch de
  integracao — o root tem de fazer o merge.
- O meu reparo renomeia 3 testes (`test_todo14_encerrar_*` ->
  `test_todo14_steps_encerrar_*`) e adiciona 7; nao toca em nenhum dos 2
  testes que o root esta' corrigindo.

================================================================================
REPARO (3a rodada) — o verificador REJEITOU a entrega `ff6b930` (7,5/10)
================================================================================
Commits do reparo (msg unica `fix(ui): feedback do srs permanece visivel depois da submissao`):
  b7e05a7 — `app/static/app.js` (a correcao do D5) + `tests/test_frontend.py`
            (harness SRS com a fila real) + `qa_task14.py` (checks do #srs-feedback)
  0b32bd5 — `tests/test_frontend.py` (harness proprio de feedback + 3 testes)
  fdf3e6a — `app/static/app.js` (o estado do modulo `srsFeedback`)
  (+ commit final com a evidencia e esta nota)

O verificador CONFIRMOU como SANADOS os 4 defeitos anteriores (D1: `kind` do
servidor + `app/learning.py` intocado; D2: conflito do todo 13; D3: 7/7
controles negativos mordem no gate; D4: o cartao fala da unidade escolhida).
O unico defeito novo era o **D5** (GRAVE) + o **D6** (INFO).

## Decisoes de reparo

### D5 (GRAVE) — o feedback do SRS era apagado depois de cada submissao
**Causa raiz**: `renderSrsAtual()` fazia `feedback.textContent = ""`
INCONDICIONAL, e `enviarAutoteste`/`avaliarSrs` escreviam o feedback ANTES
de chamar `renderSrsAtual()`. Com 1 item na fila o `renderSrsAtual()` saia
cedo no `if (!item) { ...; return; }` e o clear NUNCA executava — o
feedback sobrevivia POR ACASO (a mascara do D6). Com 2+ itens (a fila real
tem 12) o clear apagava o texto.

**Decisao (correcao na CAUSA RAIZ, nao no sintoma)**: o feedback da ultima
submissao passa a viver no **estado do modulo** (`var srsFeedback = "";`):
  * `enviarAutoteste()` grava `srsFeedback` (acerto OU erro) e escreve no DOM;
  * `avaliarSrs()` grava `srsFeedback` ("Nota registrada (auto-relato: nao
    vira evidencia verificada).") e escreve no DOM;
  * `renderSrsAtual()` faz `feedback.textContent = srsFeedback || ""` — a
    re-renderizacao do card PRESERVA o feedback;
  * `carregarSrs()` zera `srsFeedback` — uma NOVA carga da fila comeca um
    painel novo (o feedback da sessao anterior nao pode sobrar).

Nao usei `setTimeout` (frágil) nem repintar o feedback depois do render
(sintoma). Nao ha rotulo "hardcoded" novo: os textos do feedback sao os de
antes, so deixaram de ser apagados.

### D6 (INFO) — o harness SRS usava fila de 1 item
O harness SRS (`_T14_HARNESS_JS`) passou a usar a **fila real** (12
palavras: `filaReal()` / `dueReal()`) e agora verifica o `#srs-feedback`
**DEPOIS** da submissao:
  * o texto do acerto ("Acertou!...") e o texto do erro ("Nao e essa a
    traducao...");
  * o aviso do auto-relato ("...nao vira evidencia verificada");
  * que o item avancou ("Palavra 2 de 12");
  * que o feedback SOBREVIVE a uma re-renderizacao (trocar de modo).
Alem disso, um harness NOVO (`_T14_HARNESS_FEEDBACK_JS`) com a fila
parametrizada (N itens) e 3 testes: fila real (12), 2 itens e 1 item.

## Medicao do `#srs-feedback` (node/vm + Chromium real)

ANTES (ff6b930): fila 1 -> VISIVEL; fila 2/3/12 -> `""` (APAGADO, o bug).
DEPOIS (fdf3e6a), os 4 cenarios:
  autoteste CERTO  -> "Acertou! A evidência verificada foi gravada."        VISIVEL
  autoteste ERRADO -> "Nao e essa a traducao. A evidencia verificada foi
                      gravada como errada — ela conta no denominador."      VISIVEL
  auto-relato      -> "Nota registrada (auto-relato: nao vira evidencia
                      verificada)."                                         VISIVEL
  fila de 1 item   -> os tres textos, VISIVEL (o caso que nunca manifesto
                      o bug continua igual)
Chromium real (QA Playwright, backend real, fila real de 13): 45/45 ok.
O MESMO QA contra o app.js de ff6b930: 41/45 (4 FALHAS = o D5 reproduzido).

## Controles negativos (9/9 mordem, dentro do gate `-k`)
  D5-a  `feedback.textContent = ""` incondicional (o bug)          -> 3 failed
  D5-b  o JS apaga o feedback DEPOIS da re-renderizacao           -> 4 failed
  D5-c  o auto-relato apaga o feedback DEPOIS da re-renderizacao   -> 4 failed
  D5-d  o autoteste manda `session_id` no payload                  -> 1 failed
  D5-e  o autoteste troca a rota por `/learning/attempts/v2`       -> 4 failed
  D5-f  o auto-relato troca a rota por `/learning/attempts/v2`      -> 1 failed
  D5-g  o auto-relato manda `response` junto com o `grade`         -> 1 failed
  D1-a  a rota `/units/{id}/close` volta                           -> 1 failed
  D1-b  o `kind` vira constante no JS                              -> 2 failed
Todas as mutacoes ficaram em `/tmp/opencode/t14c/mutwork` (copia
temporaria) e foram removidas; o branch NUNCA teve codigo mutado.

## O que ficou de fora
- **D2**: ja' resolvido pelo root na integracao (`46cac87`); nenhum teste do
  root foi editado aqui.
- **`session_id` no item SRS**: neste codebase o payload do item SRS **NAO**
  tem `session_id` (o painel do `/plano` e' o canal EXTRA —
  `app/learning.py:601`: "Revisao EXTRA (o request NAO traz `session_id`)").
  O controle foi feito na direcao INVERSA e equivalente: **adicionar** um
  `session_id` faz o teste FALHAR (mutacao D5-d). O `session_id` do
  `POST /api/learning/plan/finish` (o "Encerrar sessao") foi preservado e
  continua coberto pelo gate.
- **`attempts/v2`**: nao existe no `app/` deste branch (base `4fa6481`); e' a
  rota do item do PLANO (todo 8, no wave3) — um canal diferente do painel
  SRS extra. As mutacoes D5-e/D5-f trocam a rota do SRS por ela e o teste
  MORDE.
- Nenhum `app/*.py` foi tocado (`git diff 4fa6481 fdf3e6a -- app/learning.py`
  e' VAZIO).

## Comandos (depois do reparo)
- `node --check app/static/app.js` -> exit 0
- `python3 -m pytest -q tests/test_frontend.py -k "trilha or steps or nivel"`
  -> **39 passed**, 42 deselected (antes: 36 passed) — coleta 39 (>= 36)
- `python3 -m pytest -q` -> **858 passed** (antes: 855) — exit 0
- `python3 .omo/evidence/plano-estudo-real/qa_task14.py` -> **45/45 ok**
  (antes: 40/40, sem checar o #srs-feedback)
- AST-diff `4fa6481 -> fdf3e6a`: 0 funcoes removidas, 0 asserts removidos
  (139 -> 278 asserts, 40 -> 93 funcoes)

## Fecho do D8 (MENOR) — a sobrevivencia do aviso do auto-relato — 2026-12-15

O verificador (`ses_d84f98fd7ffez43gQZndpYEPa4`, relatorio
`/tmp/verify-todo14c-relatorio.md`) deixou **1 defeito MENOR de
COBERTURA** (D8): o harness do **auto-relato** nao tinha a checagem de
**sobrevivencia** que o harness do **autoteste** tinha. Uma mutacao que
zera o `srsFeedback` **depois** da render no auto-relato fazia o aviso
sumir na render seguinte e **passava** nos testes (o M7 do verificador:
"0 failed *** NAO MORDE ***").

### O que foi feito (reparo SO DE TESTE)
- **`tests/test_frontend.py`** (+275 linhas, **0 removidas**):
  - harness NOVO `_T14_HARNESS_RELATO_JS` (node/vm, fila REAL
    parametrizada N=12/2/1) que mede **SO** o auto-relato: o request leva
    SO `{grade}`, o aviso fica VISIVEL depois da submissao, o aviso
    **sobrevive a uma re-renderizacao** (trocar de modo duas vezes — a
    MESMA mecanica do autoteste) e o aviso **nunca** e' o feedback do
    autoteste ("Acertou" / "Não é essa a tradução");
  - `test_todo14_steps_srs_auto_relato_sobrevive_a_re_renderizacao`
    parametrizado em **[12, 2, 1]** (3 testes novos);
  - o harness principal (`_T14_HARNESS_JS`) e o parametrizado
    (`_T14_HARNESS_FEEDBACK_JS`) ganharam a checagem de sobrevivencia
    no caminho do auto-relato + os controles de separacao dos canais
    (nos DOIS sentidos).
- **`app/static/app.js`**: **NAO TOCADO** — o comportamento ja' estava
  correto (o `srsFeedback` e' gravado nos dois canais e preservado na
  re-renderizacao). O D8 era lacuna de cobertura, nao bug.
- **`.omo/evidence/plano-estudo-real/qa_task14.py`** (+42 linhas): 6
  checagens novas no Chromium real (a sobrevivencia do auto-relato e a
  separacao dos dois canais, nos dois sentidos).

### A prova da mordida
Mutacao M7 (em `/tmp/todo14-d8-mut`, worktree temporaria): dentro de
`avaliarSrs()`, `srsFeedback = "";` **depois** de `renderSrsAtual()`.

| cenario | resultado |
|---|---|
| testes de HEAD (2d0932c) + M7 | **39 passed** (a mutacao e' INVISIVEL — a lacuna era real) |
| cobertura nova + M7 | **5 failed, 37 passed** (o novo falha + os 3 de SRS existentes continuam falhando) |
| so o teste novo (`-k auto_relato_sobrevive`) + M7 | **2 failed, 1 passed** (o de 1 item passa: a mascara do D5) |
| QA (Chromium real) + M7 | **49/51** — 2 FALHAS na sobrevivencia do auto-relato |

### Numeros
- `node --check app/static/app.js` -> **EXIT=0**
- `pytest -q tests/test_frontend.py -k "trilha or steps or nivel"` ->
  **42 passed**, 42 deselected (baseline 39)
- `pytest -q` -> **861 passed** (baseline 858)
- `python3 .omo/evidence/plano-estudo-real/qa_task14.py` -> **51/51 ok**
  (baseline 45/45)
- AST-diff `2d0932c -> aqui`: asserts 278 -> 280, funcoes 93 -> 95,
  **0 removido**; asserts dos harnesses: 29->34, 9->17, 0->11.

### Medicao no Chromium real (fila de 12+ itens)
`#srs-feedback` no auto-relato: "Nota registrada (auto-relato: não vira
evidência verificada)." — **VISIVEL** depois da submissao **e** depois
de trocar de modo duas vezes (re-render do card). O texto do autoteste
("Acertou! ...") nunca aparece no caminho do auto-relato, e vice-versa.

### O que ficou de fora
- `app/static/app.js` (comportamento ja' correto), `D7` (merge — ja'
  feito pelo root em `8fe5b72`), `D9`/`D10` (INFO do relatorio, itens
  separados), e todo arquivo fora do escopo (nenhum `app/*.py`,
  `app/curriculum.json`, `app/static/*.html`, `app/static/style.css`,
  `scripts/`, `docs/`, `compose.yaml`, `Dockerfile`, `requirements.txt`,
  `.env`).
