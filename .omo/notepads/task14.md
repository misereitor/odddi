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
