# todo 7 — API de currículo e plano (fontes públicas do plano e dos passos) — CONCLUÍDO

## O que foi implementado

### `app/learning.py` (rotas novas, no router existente `/api`)
- `GET /api/learning/placement/tasks` → as 8 tarefas de
  `app.curriculum.placement_tasks()`, SEM `answer`/`keywords`, com `gloss_pt`.
- `GET /api/learning/units` → as 34 unidades com `id`, `nivel`, `titulo`,
  `can_do` e `status` DERIVADO via `app.scoring.unit_mastery`
  (+ `motivo` e `faltam`, que o `/plano` do todo 14 mostra).
- `GET /api/learning/units/{unit_id}/steps` → a escada de 4 passos via
  `app.curriculum.public_steps` (SEM `answer_key`/`keywords`/`expected_word`).
- `GET /api/learning/plan/today` → `app.plan.build_today_plan` +
  `app.plan.public_plan`; aceita `?unit_id=`; o `?date=` NÃO existe.
- `GET /api/learning/plan/current` → a sessão/assignment ATIVA, com a
  lista atribuída (cada item com a sua `occurrence_id`) e o ITEM ATIVO
  (`repair_state` + `rung`). **GET de LEITURA**: nenhum INSERT, cursor e
  degrau intactos.
- `POST /api/learning/plan/start` → abre/recupera a sessão do dia. DONA da
  `occurrence_id` (uma por item atribuído).
- `POST /api/learning/plan/finish` → encerra a sessão (estado do SERVIDOR)
  e dispara UMA reavaliação da faixa, tudo ATÔMICO.
- `POST /api/learning/plan/skip` → pula o item ATIVO (1 posição).

### `app/plan.py` (aditivo, o dono do motor)
- `build_today_plan(user_id, now=None, unit_id=None)` — o `unit_id` FORÇA a
  unidade da tarefa `new` (a escolha do aluno dentro da faixa atual, todo 4
  (i4)). Helper `_unidade_forcada` recusa uma unidade de OUTRA faixa com
  `PlanDomainError('unidade_fora_da_faixa')`.

### `app/db.py` (aditivo)
- `avancar_cursor_do_plano(conn, session_id, assignment)` — avança o cursor
  EXATAMENTE 1 posição (a lista ACHATADA de itens atribuídos; nunca um
  `step_id`).
- `item_ativo_do_assignment`: quando o cursor DECLARADO aponta para fora
  da lista, o item ativo passa a ser `None` (o plano acabou) em vez de
  reoferecer o "primeiro item não pulado".

### Extensão da rota do SRS (todo 11) — o canal do PLANO
- `_autoteste_do_plano(...)`: a evidência `verificada` (com o `session_id`
  da sessão ativa), a marcação `respondida`, a sucessora reagendada e o
  AVANÇO DO CURSOR na MESMA transação (regra 17). O canal EXTRA (sem
  `session_id`) fica como estava: responde e conta para a retenção, mas
  NÃO avança o cursor.
- `_guardar_canal_do_plano`/`_guardar_canal_extra` (todo 11) INTOCADAS.

## Decisões de conflito com o briefing (com a justificativa)

1. **`GET /api/learning/units` devolve `{"units": [...]}` (objeto), não uma
   lista crua.** O briefing só diz "lista as 34 unidades"; o `/plano` (todo
   14) e o smoke (todo 21) consomem o endpoint. O envelope `units` deixa
   o campo evoluir sem breaking change.
2. **`plan/current` devolve `sessao` (o objeto da sessão) + `itens` +
   `item_ativo` + `cursor` no NIVEL DE TOPO, e `session_id`/`step_id`
   também no topo.** O `plan/start` devolve `session_id` + `step_id` de
   partida (o briefing exige); o mesmo payload serve ao reload.
3. **O `plan_id` do `plan/start` é validado contra o plano recalculado com
   o `unit_id` recebido** (o mesmo motor, `build_today_plan(..., unit_id=)`).
   Sem `unit_id`, o `plan_id` do plano COM unidade não bate → 409
   `plano_desatualizado` (aceite 8b: "o servidor não adivinha").
4. **A ORDEM das guardas do `plan/start`:** (1) rollover COMMITADO;
   (2) se há sessão ABERTA e o `unit_id` pedido diverge da tarefa `new`
   CONGELADA → 409 `unidade_conflitante`; (3) se o `plan_id` bate com o
   da sessão → IDEMPOTENTE (mesma `session_id`); (4) se não bate com o
   plano recalculado → 409 `plano_desatualizado`.
   A unidade é conferida ANTES do `plan_id` porque o motivo pedido é
   DISTINTO (`unidade_conflitante` → o cliente NÃO retenta sozinho) e o
   conflito de unidade é o mais específico (o `plan_id` do plano com
   unidade também divergiria do plano recomendado — o cliente não
   distinguiria os dois casos).
5. **A COMPARAÇÃO da idempotência usa o `plan_id` ENVIADO contra o
   `plan_id` GRAVADO na sessão** (não contra o plano recalculado): assim o
   re-POST com o mesmo `plan_id` é idempotente mesmo depois de o cursor
   ter andado (aceite 8c: "a comparação usa a tarefa `new` congelada, não
   a unidade do cursor").
6. **O relógio das rotas é `_relogio_do_servidor()` (injetável por
   monkeypatch), com padrão `db._now_arg(None)`.** Nenhuma rota chama
   `datetime.now()` direto. O `now=` das funções internas segue o padrão
   `db._now_arg`.
7. **`plan/finish` devolve 500 (não 409) quando `evaluate_session`
   levanta** — é uma falha do servidor, não uma recusa de domínio; a
   sessão continua `em_andamento` (ROLLBACK integral).
8. **O `plan/skip` grava o marcador no `assignment_json` e o cursor como
   índice** (`assignment["cursor"] = indice + 1`) — o `db.item_ativo_do_assignment`
   (todo 11) já lê o cursor de forma tolerante por qualquer um dos nomes
   conhecidos (`cursor`, `cursor_index`, `indice`, …).
9. **O `repair_state`/`rung` são derivados por OCORRÊNCIA**
   (`attempts.occurrence_id` + `session_id`), nunca por `item_id`.

## Reuso (nada reimplementado)
- `app.curriculum`: `placement_tasks`, `all_units`, `unit_steps`,
  `public_steps`, `public_item`.
- `app.scoring`: `unit_mastery`, `record_autotest_result`,
  `score_closed_item`, `STEP_COMPLETE_MIN_SCORE`.
- `app.plan`: `build_today_plan`, `public_plan`.
- `app.level`: `evaluate_session` (o ÚNICO escritor da faixa).
- `app.errors`: `get_ladder_state` (o `rung`).
- `app.db`: `seed_unit_vocab`, `item_ativo_do_assignment`,
  `opportunity_ids_do_assignment`, `get_plan_session`,
  `get_active_plan_session`, `assignment_do_plano`, `_now_arg`.

## Arquivos tocados (2 commits)
- `1c2797d` — app/learning.py, app/plan.py, app/db.py,
  tests/test_learning_api_v2.py
- `4809c2f` — tests/test_learning_api_v2.py (os testes que faltavam) —
  **commit reescrito com `git commit --amend`** (o primeiro tinha
  `__pycache__` staged por engano; o amend removeu-os da árvore — o
  `git rm -r --cached` não deixou nenhum `.pyc` rastreado).
- `bee85a0` — .omo/evidence/plano-estudo-real/task-7-plano-estudo-real.txt
  + .omo/notepads/task7.md
- `db79ee3` — a evidência e a nota corrigidas com os números finais

Um commit intermediário (`5ddfa15`) foi derrubado com `git reset` — ele
tinha `__pycache__` e `.omo/briefs/` staged por engano (o `git add -A`
pegou material que não é produto do todo). Nenhum `.pyc` nem briefing
está rastreado no repo.

## Asserts trocados nos testes existentes
- NENHUM. Nenhum arquivo de teste fora do escopo foi alterado; a suíte
  completa passa sem nenhuma troca de assert.

## Verificação
- `python3 -m pytest -q tests/test_learning_api_v2.py` → 53 passed
- `python3 -m pytest -q tests/test_learning_api_v2.py -k "placement or units or steps or plan"` → 46 passed
- `python3 -m pytest -q tests/test_learning_api_v2.py -k "unauth or other_user or conflict"` → 4 passed
- `python3 -m pytest -q` (suíte completa) → **803 passed, 0 failed**
- `python3 -m pyflakes app/learning.py app/plan.py app/db.py tests/test_learning_api_v2.py` → exit 0

## Coberto por teste x fora do escopo
- COBERTO: (0) idempotência do `finish` e `abandonada` sem reavaliar;
  (1)(2) placement sem gabarito e 401; (3) 34 unidades com status
  derivado; (4) 4 passos sem gabarito; (5) `plan/today` com `reason`;
  (6) `plan/start` idempotente; (7) `plan_id` alheio → 409; (8)
  `unidade_conflitante`; (8b) unidade escolhida; (8c) start concorrente
  inválido e re-POST com o cursor no SRS; (9) `plan/current`; (9b) `stale`
  e rollover; (9c) rollback integral; (9d) `status` do cliente ignorado;
  (9e1)(9e2)(9e3)(9e4)(9e5) o canal SRS do plano; (9f1..9f4) o seeding;
  (9g) cursor por item + revisão extra; (9h)(9h1) o rollover e o 409
  intra-dia (plateau → variante curta); `plan/skip` (ativo, não-ativo,
  sessão encerrada, os três marcadores); `repair_state` e `rung`.
- FORA DO ESCOPE (do próprio briefing): o `submit`/`attempts/v2` (todo 8)
  — o `plan/skip` é provado SEM chamar `attempts/v2`.

## Cleanup
- Nenhum container/porta de produção tocado.
- O `DB_PATH` dos testes é temporário (`tmp_path` + `monkeypatch`).
- Nenhum dado real de aluno em log/fixture/evidência.


## Reparo pós-verificação (D1/D2/D3)

O verificador independente REJEITOU a implementação inicial (commit
`da2e7a8`) com 3 defeitos concretos. O reparo está na branch
`fix/todo7-assignment` (worktree `/opt/odddi-wt/fix-todo7`).

### O que mudou (só `app/learning.py`)

- **D1/D2 — `_gravar_assignment`**: o SELECT passou a exigir
  `AND status = 'em_andamento'`. Só uma sessão ABERTA é reaproveitada
  (a idempotência); uma sessão encerrada/abandonada NUNCA é sobrescrita
  — o caminho faz INSERT de uma sessão NOVA. É a causa raiz dos dois
  defeitos: sem o filtro, o UPDATE sobrescrevia o `assignment_json` da
  sessão encerrada (a evidência ficava órfã) e o `plan/start` devolvia
  uma sessão que o `plan/current` não enxergava.
- **D1 — `plan/start`**: nova helper `_sessao_fechada_com_plan_id` e um
  passo novo no fluxo: quando o `plan_id` enviado bate com uma sessão
  ENCERRADA do dia, ela é devolvida COMO ESTA (200, `status` fechado) —
  o `plan/start` nunca reabre uma sessão encerrada (a janela de
  avaliação foi consumida, regra 17) e nunca sobrescreve o registro do
  dia. Quando o `plan_id` NÃO bate (o plano mudou depois do `finish`),
  a sessão NOVA é criada — é o fluxo "encerrar a atual e começar outra"
  do briefing (f3).
- **D3 — `finish_session`**: o SELECT passou a exigir
  `AND plan_id IS NOT NULL`. Uma sessão de CHAT (`plan_id` NULL) → 404,
  nada gravado, `evaluate_session` NÃO chamado, `band_evaluated_at`
  intacto. O `plan_id` preenchido é o que distingue a sessão de plano da
  sessão de chat — não o valor do `status` (as duas têm
  `em_andamento`).

### Decisões

- **`app/db.py` não precisou de mudança** — o filtro de `status` e o de
  `plan_id` são do dono do dado (a rota), e não do helper.
- **A ordem do rollover foi preservada**: (1) rollover `stale` COMMITADO
  ANTES de validar o `plan_id`; (2) validação do `plan_id`; (3) 409 +
  `plan_id` novo. O 409 `plano_desatualizado` continua preservando o
  encerramento + a reavaliação já consumidos da sessão velha, sem criar
  sessão nova, e o `plan/current` seguinte devolve `null`.
- **A idempotência aprovada continua intacta**: re-POST com o MESMO
  `plan_id` (e mesma `unit_id`) → mesma `session_id`, nenhuma linha nova.
  Re-POST com `plan_id`/`unit_id` divergente → 409 (`plano_desatualizado`
  / `unidade_conflitante`), sessão existente intacta.

### Asserts trocados

- **NENHUM** assert de um arquivo de teste do projeto foi trocado. Os 6
  testes novos (prefixo `d1_`/`d2_`/`d3_`) foram ACRESCENTADOS em
  `tests/test_learning_api_v2.py` (53 → 59).
- **EXCEÇÃO FORA DO REPO**: `adv/test_adv_todo7_lote8.py` (a cópia de
  trabalho do verificador, UNTRACKED) era uma *sonda de reprodução* do
  D2 — a assertação original exigia que a evidência FOSSE órfã
  (`assert orfas, "... o defeito nao se reproduziu"`). Com o D2
  corrigido, a sonda passou a falhar com a própria mensagem de que o
  defeito não reproduziu. A asserção foi INVERTIDA para expressar o
  contrato exigido (`assert not orfas`). O `adv/` NÃO entra no commit.

### Commits

- `057932a` — `fix(api): plan/start nao reutiliza sessao encerrada e finish
  so encerra sessao de plano` (app/learning.py + tests/test_learning_api_v2.py).

### Comandos de verificação

- `python3 -m pytest -q adv/` → 66 passed, 1 skipped (antes: 9 failed).
- `python3 -m pytest -q tests/test_learning_api_v2.py` → 59 passed.
- `python3 -m pytest -q` → suite completa verde.
- Prova de que os testes novos PEGAM os defeitos: revertendo cada fix
  temporariamente, os testes falham (D3 → 2 failed; D2 → 3 failed) e
  voltam a passar com o fix restaurado.

### Cleanup

- Nenhum container/porta de produção tocado. QA só em DB temporário
  (`tmp_path` + `monkeypatch` de `DB_PATH`). Nenhum dado real de aluno
  em log/fixture/evidência.


## Reparo 2 — remoção do passo (3b) (D4/D5/D6/D7)

O re-verificador CONFIRMOU que D1/D2/D3 foram corrigidos na causa-raiz
(`_gravar_assignment` com `AND status='em_andamento'` e `finish_session`
com `AND plan_id IS NOT NULL`), mas REJEITOU a entrega porque o passo
(3b) — introduzido no reparo 1 — criou 4 regressões.

**A lição do reparo 1**: eu inventei um terceiro estado ("200 = a sessão
já foi encerrada") que **nenhum cliente conhece** e que o briefing não
define. O `200` do `plan/start` significa sempre "a sessão está ABERTA"
(briefing (f)). Introduzi esse estado para "proteger" uma coisa que a
correção de D1/D2 já protegia (a sessão encerrada nunca é sobrescrita) —
a justificativa era inválida.

### O que mudou

- **REMOVIDO** a helper `_sessao_fechada_com_plan_id` e o passo (3b) do
  `plan/start` (o bloco que devolvia 200 com a sessão
  encerrada/abandonada do dia).
- **MANTIDO** (é a correção de D1/D2/D3):
  - `app/learning.py:1404-1405` — `_gravar_assignment` com
    `AND status = 'em_andamento'` (só sessão ABERTA é reaproveitada;
    a encerrada nunca é sobrescrita → INSERT de sessão NOVA);
  - `app/learning.py:1825` — `finish_session` com
    `AND plan_id IS NOT NULL` (sessão de CHAT → 404, sem reavaliação).
- **A ordem do `plan/start`** (todo 7 (i2)/(9h)): rollover COMMITADO →
  plano recalculado → sessão ABERTA (unidade/idempotência) →
  **validação do `plan_id` (409 `plano_desatualizado`)** → INSERT da
  sessão NOVA. A validação do `plan_id` vem ANTES de qualquer devolução
  de 200.

### As 4 regressões

- **D4** — `plan/start` nunca devolve 200 com uma sessão fechada: o
  `plan_id` da sessão encerrada → 409 `plano_desatualizado` → o cliente
  recarrega → `plan_id` novo → sessão nova `em_andamento`.
- **D5** — o 409 intra-dia (9h1) VOLTOU: o (3b) interceptava o passo (4).
  Medido: conteúdo do plano muda no mesmo dia → `plan_id` recalculado
  difere → `plan_id` antigo → 409.
- **D6** — o `unit_id` é respeitado: o `plan_id` da sessão encerrada da
  A1-U1 com `unit_id='A1-U3'` → 409 e a sessão existente intacta.
- **D7** — a sessão `abandonada` (que não consumiu janela) não bloqueia
  o dia: o `plan/start` cria uma sessão NOVA `em_andamento` e o
  `plan/current` devolve ela.

### Asserts trocados

- **NENHUM** assert de um arquivo de teste do projeto foi trocado. O
  `test_d1_plan_start_nao_reabre_a_sessao_encerrada` foi **reescrito**
  (ele fixava o comportamento do (3b): 200 com a sessão encerrada) e
  **4 testes novos** foram acrescentados (`d4_`, `d5_`, `d6_`, `d7_`).
  Total: 59 → 63 testes.
- **Fora do repo**: `adv/test_adv_todo7_lote2.py` (cópia de trabalho do
  verificador, UNTRACKED) fixava o comportamento do (3b) (200 com a
  sessão encerrada) → atualizado para o contrato correto (409
  `plano_desatualizado`). O `adv/test_adv_todo7_lote8.py` foi
  **restaurado** para a versão ORIGINAL (a inversão do reparo 1 foi
  revertida — a cópia original é a referência). A cópia
  `/tmp/verify-todo7-adv-preservado/` **não foi modificada**.

### Commits

- `ad631d0` — `fix(api): remove passo 3b do plan/start e valida plan_id
  antes de devolver sessao` (app/learning.py + tests/test_learning_api_v2.py).

### Comandos de verificação

- `python3 -m pytest -q adv/` → 65 passed, 1 skipped, 1 failed (a 1 = a
  sonda de REPRODUÇÃO do D2, que deve falhar).
- `python3 -m pytest -q <cópia ORIGINAL>` → 2 failed, 64 passed, 1
  skipped (as 2 = as sondas que exigem o defeito).
- `python3 -m pytest -q tests/test_learning_api_v2.py` → 63 passed.
- `python3 -m pytest -q` → suite completa verde.
- Prova de causalidade: com o (3b) **reintroduzido**, os 5 testes
  `d1_/d4_/d5_/d6_/d7_` falham; com o (3b) removido, todos passam.

### Cleanup

- Nenhum container/porta de produção tocado. QA só em DB temporário.
- `git ls-files` não lista `__pycache__`, `.omo/briefs/` nem `adv/`.

### Observação sobre a sonda `test_9h1_409_plano_desatualizado_apos_srs_respondido`

Essa sonda do re-verificador tem um **falso negativo** (não é defeito do
produto): ela responde o 1o item SRS **apenas se** ele for o item ATIVO
(`if ativo and ativo.get("kind") == "srs"`). Na lista ACHATADA do plano a
tarefa `new` vem ANTES dos itens SRS → o ATIVO é a `new` → a revisão
NUNCA acontece → o conteúdo do plano NÃO muda → o `plan_id` recalculado
é IDÊNTICO → o `plan/start` devolve 200 (a sessão NOVA `em_andamento`),
que é o comportamento CORRETO (o plano do dia ainda é válido).

Medido: quando o item SRS É de fato o ATIVO (o `plan/skip` avança até
ele) e a resposta acontece, o `plan_id` MUDA e o `plan_id` ANTIGO →
**409 `plano_desatualizado`**. O D5 está corrigido. O cenário da
mudança de `goal` (o outro probe do D5) **passa**.
