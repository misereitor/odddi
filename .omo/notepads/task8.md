# todo 8 — API de attempts v2, derive de unidade e vínculo de sessão — CONCLUÍDO

## O que foi implementado

### `app/learning.py` (rotas novas, no router existente `/api`)
- `POST /api/learning/attempts/v2` — a submissao do item do plano
  (canal de CURRICULO). Payload `{session_id, occurrence_id, item_id,
  response, submission_id, action, stt_proof_id?, repair?}`; `kind`,
  `unit_id`, `step_id`, `evidence_state`, `acertos` e `total` sao
  ACEITOS no corpo mas IGNORADOS (a divergencia fica registrada em
  `details_json` — nunca 422).
  - Resposta: `{evidence_state, score, unit_id, step_id, unit_status,
    next_step_id, occurrence_id, repair, answer_key?, attempt_id,
    acertos, total}` — o `answer_key` so para item FECHADO e so DEPOIS
    da avaliacao (regra 19).
  - A DERIVACAO (regra 11): `kind`/`unit_id`/`step_id`/`evidence_state`
    sao do SERVIDOR; a EXCECAO e a SONDAGEM (`kind='sondagem'` vem da
    OCORRENCIA ativa, nao do `item_id`).
  - A chave curada vem da OCORRENCIA (a variante curta do plateau
    inclusa) — o `item_id` do cliente so e CONFERIDO (checagem
    (iii-bis)).
  - A ORDEM das guardas (a ordem normativa da regra 16):
    (1) sessao do usuario (404 alheia) -> (2) REPLAY (P0) e CONFLITO
    DE IDENTIDADE -> (3) sessao encerrada (P1) -> (4) `action` + PROVA
    (P2) -> (5) POSICAO (g0c) -> (6) classificacao pelo TIPO do item
    -> (7) gravacao + avanco do cursor na MESMA transacao.
  - O cursor so avanca quando a evidencia e VALIDA (g0d): item fechado
    CERTO ou item livre (`praticada`). O item de curricula e a unidade
    do item em execucao sao gravados em `learning_sessions` na MESMA
    transacao (todo 8 (g)).
  - O REPARO (`repair: true`): grava com `repair_of` (COLUNA), nao
    avanca o cursor, nao recontabiliza a bateria, nao altera a retencao
    SRS e move o degrau do ladder SO com um resultado observavel
    (`app.errors.next_rung`).
- `GET /api/learning/units/{unit_id}` — o DETALHE da unidade: `status`
  (o derive de `app.scoring.unit_mastery`), `motivo`, `faltam` e a
  escada com o estado de cada passo (`pendente`|`em_andamento`|
  `concluido_verificado`|`concluido_praticado`|`nao_verificavel`).

### `app/db.py` (aditivo)
- `create_stt_proof(...)` / `get_stt_proof(...)` / `consume_stt_proof(...)`
  — o comprovante de STT (o `text_hash` e calculado no SERVIDOR).
- `get_session_full(user_id, session_id)` — a sessao de APRENDIZAGEM
  com TODAS as colunas da v10 (o `get_session` legado so devolve as
  colunas base).
- `get_latest_attempts_by_unit(user_id, *, only_legacy=False)` — o
  filtro "legada" (`evidence_state IS NULL` OU `kind='manual_close'`)
  aplicado DENTRO da selecao, ANTES do `MAX(id)` (como o briefing
  exige — filtrar depois faria a rota legada mentir).
- `record_attempt(..., evidence_state=None, kind=None, now=None)` — o
  caminho legado grava `kind='manual_close'` +
  `evidence_state='desconhecida'` (sem quebrar o formato antigo).

### `app/stt.py` (aditivo — o contrato do `/api/stt` NAO muda)
- `POST /api/stt` aceita `client_turn_id` e `session_id` (Query).
- Com `session_id` valido: grava a linha em `stt_proofs` e devolve
  `stt_proof_id` + `text_hash` (calculados NO servidor).
- SEM `session_id` (ou com sessao invalida): o corpo e BYTE-A-BYTE o
  shape legado — as chaves novas sao OMITIDAS (nunca `None`).

### `app/scoring.py` (aditivo)
- `_sem_gabarito(detalhe)` — o `details_json` NUNCA carrega o gabarito
  (`keywords_found`/`keywords_missing` do `score_closed_item` sao
  REMOVIDOS; o `score_closed_item` continua devolvendo o diagnostico
  para o `tests/test_scoring.py`).
- O REPARO nao entra na bateria: `_acertos_total(..., repair=True)`
  grava `total=0`; `_bateria_verificada`, `_bateria_da_unidade`,
  `_resumo_da_sessao` e `_item_avaliado` ignoram as linhas com
  `repair_of` preenchido. Com isso o NUMERADOR da bateria nao muda com
  o reparo (o erro original e a evidencia que conta) — sem precisar
  mexer em `app/level.py` (fora do escopo).

### `app/tutor.py` (aditivo)
- A rota LEGADA `POST /api/learning/attempts` grava
  `kind='manual_close'` + `evidence_state='desconhecida'` (com
  `acertos=1,total=1` preservados) e devolve o `unit_status` REAL (o
  derive) — o autodeclarado NUNCA vira `dominada`.
- `GET /api/learning/path` (a rota legada, DEPRECADA no docstring)
  deriva o status apenas dos attempts LEGADOS (o filtro DENTRO da
  selecao).
- `_vincular_sessao_ao_item(...)` — o chat grava o `unit_id` na
  `learning_sessions` (o `step_id` e o do plano); o chat legado NAO
  grava `status`; a sessao de chat AVULSA fica `em_andamento` SEM
  `plan_id`.

## Decisões de conflito com o briefing (com a justificativa)

1. **A PROVA (P2) e validada ANTES da guarda de POSICAO.** A ordem
   normativa da regra 16 (`COMMON.md`) e: "(4) validacao do `action` +
   da prova (P2) [...] (5) classificacao pelo TIPO do item". Uma prova
   INFORMADA e INVALIDA e um erro de INTEGRACAO (422) — ela nao
   depende de o item ser o ativo. O `action='texto'` + prova tambem
   vem antes (e o primeiro item da lista de precedencia).
2. **A checagem (ii) (`item_id` inexistente -> 422) vem ANTES da
   guarda de posicao**: e o item invalido que o servidor nomeia, nao
   um conflito de cursor.
3. **A checagem (iii-bis) (409 `item_nao_ativo`) vem ANTES da (iii)
   (422)**: com a (iii-bis) ativa, um `item_id` de OUTRA unidade nunca
   chega a (iii). A (iii) continua existindo para o `assignment_json`
   corrompido (`step_id` do item != `step_id` do atribuido).
4. **O REPARO nao entra na bateria da sessao.** Sem isso, a evidencia
   do reparo (mesma sessao, mesmo `item_id`) SUBSTITUIA o erro no
   calculo da bateria (`app/level.py:_bateria` usa a ocorrencia mais
   recente por `item_id`) — e o briefing (item (r)) exige que o
   NUMERADOR nao mude. A correcao foi em `app/scoring.py` (dentro do
   escopo): `total=0` no reparo + as tres leituras de bateria
   ignorando `repair_of`. O `app/level.py` (fora do escopo) nao
   precisou ser tocado: `_entra_na_bateria` exige `total > 0`.
5. **O degrau do ladder e gravado DEPOIS da transacao da evidencia**:
   o `app/errors.py:persist_ladder_state` usa a PROPRIA conexao e
   travaria o lock `BEGIN IMMEDIATE` da transacao do `attempts`.
6. **O contra-teste (11h/11h2) foi executado na forma que o MOTOR
   (`app/plan.py`, todo 4 — fora do escopo) produz:** o `s3` ja
   praticado NAO e reoferecido (`_montar_tarefa_new` so poe o `s3`
   "enquanto nao foi praticado"), entao a pratica guiada do
   contra-teste e a do PRIMEIRO dia. O teste prova o que o briefing
   exige: DUAS praticas gravadas (uma do `s4` e uma do `s3`), a unidade
   `em_andamento` (o dominio exige DUAS `praticada` do `s4`) e o
   `skip` da oferta O3 contado (cursor avanca 1 posicao, sem evidencia
   nova).
7. **A sessao do chat AVULSA ja nasce com `status='em_andamento'`** (o
   DEFAULT da coluna na migracao v10); o que a distingue da sessao de
   PLANO e o `plan_id` VAZIO — e isso que o teste prova (ela nao
   aparece no `plan/current`, nao e encerrada pelo rollover, nao e
   avaliada pela faixa).
8. **`db.get_session_full` foi criado**: o `db.get_session` legado so
   devolve as colunas base (sem `status`/`assignment_json`/`plan_id`).
9. **`app/scoring.py:_sem_gabarito`**: o `score_closed_item` devolve
   `keywords_found`/`keywords_missing` (o gabarito do item
   `keyword_set`); eles NUNCA podem ir para o `details_json` (que o
   cliente le no `plan/current`). O `score_closed_item` continua
   devolvendo o diagnostico (o `tests/test_scoring.py` fica
   inalterado e verde).
10. **`next_step_id`** = o proximo passo da ESCADA (`curriculum
    .unit_steps`); o `answer_key` so para item FECHADO e so depois da
    avaliacao.

## Reuso (nada reimplementado)
- `app.curriculum`: `get_item`, `unit_steps`, `public_steps`,
  `public_item`.
- `app.scoring`: `score_closed_item`, `classify_evidence`,
  `record_evidence`, `unit_mastery`, `text_hash`, `STT_MIN_CONFIDENCE`,
  `STEP_COMPLETE_MIN_SCORE`, `retention_7d`.
- `app.errors`: `next_rung`, `persist_ladder_state`, `get_ladder_state`,
  `session_family`, `REPAIR_VALID`/`REPAIR_FAILED`/`REPAIR_UNKNOWN`.
- `app.db`: `assignment_do_plano`, `item_ativo_do_assignment`,
  `avancar_cursor_do_plano`, `get_plan_session`, `seed_unit_vocab`.
- `app.plan`: `build_today_plan` (o `plan_id` do dia).

## Arquivos tocados (3 commits, a MESMA mensagem)
- 2263daf — app/learning.py, app/db.py, app/scoring.py, app/stt.py,
  app/tutor.py, tests/test_attempts_v2.py, tests/test_stt_api.py
- 397d691 — app/scoring.py (o reparo fora da bateria) +
  tests/test_attempts_v2.py
- 21bf9f6 — tests/test_attempts_v2.py (os casos que faltavam: a
  precedencia do replay, o `s3`/`s4` do contrato do STT, a precedencia
  da prova, o `next_step_id`)
- 4o commit — `.omo/evidence/.../task-8-plano-estudo-real.txt` +
  `.omo/notepads/task8.md`

NENHUM commit foi reescrito (nenhum `git reset --amend`).

## Asserts trocados nos testes existentes
- **UM**, e o briefing manda trocar: `tests/test_stt_api.py:257` ->
  `assert set(body) - {"stt_proof_id", "text_hash"} == {"transcript",
  "lang_detected", "confidence", "needs_confirmation", "device"}` (o
  shape legado continua intacto quando nao ha prova).
- NENHUM outro arquivo de teste foi alterado. `tests/test_redesign3.py`
  (L260-273 e L352-362) e `tests/test_learning.py` (L234-241) estao
  INALTERADOS e verdes.

## Verificacao
- `python3 -m pytest -q tests/test_attempts_v2.py` -> **58 passed**
- `python3 -m pytest -q tests/test_attempts_v2.py -k "correct or
  idempotent or detail"` -> 2 passed
- `python3 -m pytest -q tests/test_attempts_v2.py -k "wrong or foreign or
  mismatch"` -> 3 passed
- `python3 -m pytest -q` (suite completa) -> **861 passed, 0 failed**
- `python3 -m pytest -q tests/test_stt_api.py` -> 16 passed
- `python3 -m pytest -q tests/test_redesign3.py tests/test_learning.py` ->
  47 passed
- `python3 -m pyflakes app/learning.py app/db.py app/scoring.py
  app/stt.py app/tutor.py tests/test_attempts_v2.py tests/test_stt_api.py`
  -> exit 0
- `node --check app/static/app.js` -> exit 0 (o JS NAO foi tocado)
- `grep -rn "units/.*close" app/ --include='*.py' | wc -l` -> 0

## Coberto por teste x fora do escopo
- COBERTO: (1)(2)(2b)(2c)(2d)(2d2)(2d2b)(2d2c)(2d2d)(2d3)(2e)(2e2
  (i-viii2))(3)(4)(5)(6)(7)(8)(9)(10)(11)(11a-11i)(12a-12g) + a
  SONDAGEM (o `kind` da ocorrencia), o `details_json` sem gabarito, a
  emissao do comprovante (`/api/stt` com `session_id`), o vinculo de
  sessao do chat (todo 8 (e)) e o `GET /api/learning/units/{unit_id}`.
- FORA DO ESCOPE (por decisao do proprio briefing): o canal SRS do
  `attempts/v2` (o SRS tem o caminho proprio do todo 11), a UI (todo
  15) e os agregados de `/api/progress` (todo 17).

## Cleanup
- Nenhum container/porta de producao tocado (3000/443/80/8000,
  nginx, WAHA, mockbird).
- O `DB_PATH` dos testes e temporario (`tmp_path` + `monkeypatch`); o
  LLM e o mock local (`tests/mock_llm_server.py`).
- Nenhum dado real de aluno em log/fixture/evidencia.
- Nenhum arquivo rastreado fora do escopo: usei `git add <arquivos
  explicitos>` (nunca `git add -A`).


=========================================================================
REPARO (verificador independente: CONFIRMED 0.78 — D1 e D2 GRAVES)
=========================================================================

## O que foi corrigido

### D1 (GRAVE) — o cursor REGRESSAVA (lost update)
- **CAUSA**: o `assignment_json` era lido FORA do lock e regravado
  DENTRO dele — um `plan/skip` concorrente gravava `cursor=2` entre as
  duas coisas e a submissao gravava `cursor=1` (regressao) e apagava o
  `status='pulado'`.
- **CORRECAO**: dentro do `with _escrita():` o `assignment_json` e
  RE-LIDO, o item ATIVO e recalculado, a DERIVACAO e recalculada sobre
  a OCORRENCIA ATUAL e o cursor gravado sai do estado lido DENTRO do
  lock. A guarda da posicao tambem passa a ser avaliada DENTRO do lock
  (o `skip` concorrente move o cursor -> a submissao e recusada com
  409 `item_nao_ativo` e NADA e gravado; o estado concorrente nao e
  sobrescrito).
- **TESTE**: `test_d1_o_cursor_nao_regressa_com_um_skip_concorrente`
  (o skip concorrente e uma escrita SEPARADA, via outra conexao).
  **MORDE**: contra o codigo antigo o cursor voltava a 1
  (`assert 1 == 2`).

### D2 (GRAVE) — o degrau do ladder era gravado FORA da transacao
- **CAUSA**: o `app/errors.py:persist_ladder_state` abria a PROPRIA
  conexao (travaria o lock `BEGIN IMMEDIATE`), entao o degrau era
  gravado DEPOIS do `with _escrita():`. Sob falha: 500 ao cliente,
  evidencia do reparo JA COMMITADA e SEM degrau, e o replay P0 nao
  curava (200 idempotente sem degrau) -> `repair_state='resolvido'` +
  `rung=0` falsos para sempre.
- **CORRECAO**:
  1. `app/errors.py:persist_ladder_state` ganhou `conn=` (o mesmo
     contrato de `app/level.py:evaluate_session`); `get_ladder_state` e
     `session_family` tambem (a LEITURA sai da mesma transacao);
  2. `app/learning.py` grava o degrau DENTRO do `with _escrita():`
     (com `conn=conn`) — evidencia + cursor + degrau = uma operacao
     ATOMICA (regra 17): a falha desfaz TUDO e o cliente reenvia;
  3. o REPLAY CURA o degrau faltante (`_curar_degrau_faltante`).
- **TESTES**: `test_d2_a_falha_do_degrau_desfaz_a_evidencia_e_o_reenvio_cura`
  e `test_d2_o_replay_cura_o_degrau_faltante`.
  **MORDEM**: as duas falham contra o codigo antigo.

### D3 (MEDIO) — o replay devolvia um corpo diferente do original
- **CAUSA**: `_resposta_do_replay` devolvia `answer_key=None` e
  `unit_status`/`next_step_id` podiam vir `null` (o `answer_key` e o
  que o runner precisa para o feedback do item fechado — todo 15).
- **CORRECAO**: `_resposta_do_replay(linha, user_id)` reconstroi o MESMO
  corpo: o `answer_key` do item FECHADO (reconstruido do item de
  CURRICULO + da variacao `curta` da ocorrencia, via
  `_ocorrencia_da_tentativa`), o `unit_status` (o derive real) e o
  `next_step_id`.
- **TESTE**: `test_d3_o_replay_devolve_o_mesmo_corpo`. **MORDE**: sim.

### D4 (MEDIO) — o `option_index` revelava o gabarito
- **CAUSA**: o `score_closed_item` devolve `option_index` (o indice da
  opcao ESCOLHIDA) e o `_sem_gabarito` nao o removia — com a resposta
  CORRETA ele e o indice da CHAVE.
- **CORRECAO**: `option_index` entrou na `_DETALHES_COM_GABARITO` do
  `app/scoring.py` — nunca vai para o `details_json`. O
  `score_closed_item` continua devolvendo o diagnostico (o
  `tests/test_scoring.py` fica inalterado).
- **TESTE**: `test_d4_o_option_index_nao_vai_para_o_details_json`.
  **MORDE**: sim.

### D5 (MEDIO) — a entrega VAZIA dominava a unidade
- **CAUSA**: a recusa de `response` vazia so cobria o item `verificada`
  (duas entregas vazias no `s4`, em dias distintos -> DUAS `praticada`
  -> `dominada`).
- **CORRECAO**: a entrega precisa ser NAO VAZIA em QUALQUER item -> 422
  `resposta_vazia`. A justificativa do briefing e explicita ("producao
  vazia nao gera credito") e a regra 2 define `praticada` como "o aluno
  entregou uma producao".
- **ESCOLHA (documentada)**: RECUSA (422) para qualquer item, em vez de
  gravar `desconhecida` sem credito. A recusa e mais honesta: o
  cliente sabe que NAO ENTREGOU nada e pode reenviar; uma
  `desconhecida` silenciosa seria indistinguivel de uma falha de STT.
- **TESTES**: `test_d5_a_entrega_vazia_em_item_de_producao_nao_domina_a_unidade`
  e `test_d5_a_entrega_vazia_em_item_de_producao_dos_dois_dias_nao_domina`.
  **MORDEM**: as duas falham contra o codigo antigo.

### D6 (MENOR) — a precedencia (iii-bis) (409) vinha antes de (iii) (422)
- **CORRECAO**: a ordem normativa do briefing foi restaurada: a (iii)
  (o item do cliente esta ATRIBUIDO no plano do dia ->
  `_item_atribuido_ao_plano` -> 422 `item_nao_atribuido`) vem ANTES da
  (iii-bis) (409 `item_nao_ativo`). Os DOIS caminhos ficam provados:
  - item de outra unidade NAO atribuida -> 422 `item_nao_atribuido`;
  - item de outra unidade ATRIBUIDA mas na occurrence ATIVA -> 409
    `item_nao_ativo` (a occurrence continua sendo a autoridade sobre o
    que e o item ativo).
- **TESTES**: `test_item_de_outra_unidade_que_nao_foi_atribuido_422` e
  `test_item_de_outra_unidade_na_occurrence_ativa_409` (antes so
  havia o 409). **MORDE**: o 422 falha contra o codigo antigo.
- **RISCO**: nenhum outro criterio foi tocado (a suite inteira verde,
  `tests/test_redesign3.py`/`tests/test_learning.py` inalterados).

### D7 (MENOR) — o reparo podia ser repetido depois de um reparo VALIDO
- **CAUSA**: a guarda so olhava se existe uma evidencia ERRADA (que
  continua existindo depois de um reparo valido) -> o novo
  `repair: true` era ACEITO, gravava uma 3a evidencia com o mesmo
  `repair_of` e re-avancava o degrau (o reparo valido era desfeito sem
  novo erro do aluno).
- **CORRECAO**: se a ocorrencia ja tem um reparo VALIDO
  (`_reparo_resolvido`), o novo `repair: true` e recusado com 409
  `reparo_pendente` (o item esta resolvido; a unica saida e o
  `plan/skip`). O `repair_of` continua apontando para o erro ORIGINAL.
- **TESTE**: `test_d7_o_reparo_nao_pode_ser_repetido_depois_de_um_reparo_valido`.
  **MORDE**: sim (o reparo repetido era 200).

### D8 (MENOR) — o `--stat` da evidencia era impreciso
- **CORRECAO**: a evidencia tem agora, na secao do REPARO, o
  `git diff --stat da2e7a8 HEAD` CORRETO (11 arquivos). A secao
  original (7 arquivos) foi mantida como registro do que foi medido na
  EPOCA (a evidencia nao e reescrita).

## Verificacao (apos o reparo)
- `python3 -m pytest -q tests/test_attempts_v2.py` -> **67 passed**
- `python3 -m pytest -q tests/test_attempts_v2.py -k "d1 or d2 or d3 or d4
  or d5 or d7 or outra_unidade"` -> **11 passed** (os testes de
  regressao)
- `python3 -m pytest -q` (suite completa) -> **870 passed, 0 failed**
- `python3 -m pytest -q tests/test_errors.py tests/test_scoring.py` -> 114
  passed (o `app/errors.py` mudou)
- `python3 -m pytest -q tests/test_redesign3.py tests/test_learning.py` ->
  47 passed (INALTERADOS)
- `python3 -m pyflakes app/learning.py app/scoring.py app/errors.py
  app/db.py tests/test_attempts_v2.py` -> exit 0
- `git diff da2e7a8 HEAD -- app/level.py | wc -l` -> **0** (INTOCADO)
- `git diff da2e7a8 HEAD -- tests/test_redesign3.py
  tests/test_learning.py | wc -l` -> **0** (INALTERADOS)
- `node --check app/static/app.js` -> exit 0 (o JS NAO foi tocado)

## Commits do reparo
- 7fa3ef5 — feat(api): attempts v2, derive de unidade e vínculo de sessão
- 73e05ce — feat(api): attempts v2, derive de unidade e vínculo de sessão
- (a commit final, com a evidencia e a nota, usa a MESMA mensagem)

NENHUM commit foi reescrito (nenhum `git reset --amend`).

## A PROVA DA "MORDIDA" (o metodo)
1. `git checkout 5b91be8 -- app/learning.py app/scoring.py app/errors.py`
   (o codigo ANTIGO, com os testes NOVOS);
2. `python3 -m pytest -q tests/test_attempts_v2.py -k "d1 or d2 or d3 or
   d4 or d5 or d7"` -> **6 failed, 1 passed** (o D1 nao mordia: o gancho
   mexia no MESMO dict — o teste foi REESCRITO para fazer o skip
   concorrente numa CONEXAO SEPARADA, e ai passou a morder);
3. depois da correcao do D1, o mesmo comando -> **7 failed** (todos os
   sete mordem);
4. o codigo novo foi restaurado -> **11 passed**.

## Flake (nao e regressao)
`tests/test_stt.py::test_no_temp_leftovers` falhou numa execucao da
suite completa: ele compara o `glob("/tmp/stt-*")` de ANTES e DEPOIS da
chamada, e o `/tmp` e compartilhado com qualquer outro processo (um
`stt-in-*` de uma execucao concorrente basta). Passa isolado, passa com
o codigo antigo e passou em todas as execucoes seguintes. O arquivo de
teste NAO foi alterado (esta fora do escopo do reparo).

## Cleanup
- Nenhum container/porta de producao tocado (3000/443/80/8000, nginx,
  WAHA, mockbird).
- O `DB_PATH` dos testes e temporario (`tmp_path` + `monkeypatch`); o
  LLM e o mock local.
- Nenhum dado real de aluno em log/fixture/evidencia.
- Os arquivos temporarios de QA ficaram FORA do tracked (em
  `/tmp/opencode/`).


=========================================================================
REPARO DOCUMENTAL (D9 + D10) — a evidencia passa a apontar para o
estado REAL do branch
=========================================================================

DATA   : 2026-12-15
BRANCH : feature/plano-estudo-real-wave2
HEAD   : 8e856e3
BASE   : da2e7a8
COMMIT : docs(omo): corrige stat e o efeito do degrau na evidencia do
         todo 8

ESCOPO: **SO DE DOCUMENTACAO** — nenhum arquivo de codigo de produto
foi tocado (`app/learning.py`, `app/scoring.py`, `app/errors.py`,
`app/db.py`, `app/stt.py`, `app/tutor.py`, `tests/` — INALTERADOS).
Metodo APPEND (o padrao deste projeto): o historico nao foi apagado; as
secoes afetadas foram marcadas como superadas e o `--stat` real foi
anexado.


## O veredito (2a rodada do reparo)

**CONFIRMED 0.93** (a 1a foi CONFIRMED 0.78, com 2 defeitos GRAVES ja
corrigidos nesta entrega).

O verificador auditou com **71 testes INDEPENDENTES** (4 arquivos
proprios) e verificou que **D1 a D8 foram de fato corrigidos** (nao
apenas "declarados corrigidos"): cada defeito foi reproduzido por
testes que passam no codigo de `8e856e3` e **mordem** contra o codigo
antigo `5b91be8`. O controle negativo declarado (9 failed / 2 passed
com o codigo antigo; 11 passed com o novo) foi reproduzido EXATAMENTE.

Restaram **2 residuais, ambos SO DE DOCUMENTACAO** (D9 e D10) — nenhum
fura contrato, regra normativa ou comportamento de produto, e nenhum
exige mexer em codigo.


## D9 — o `--stat` e a lista de commits (CORRIGIDOS)

O ANTIGO (o que a evidencia citava, incorreto): a secao 2 e a secao 8
citavam os totais e as contagens por arquivo de um commit
INTERMEDIARIO (o `73e05ce` e o `162906d`), e a secao 8 apontava o
HEAD para o `162906d` em vez do `8e856e3`. Os numeros literais
antigos NAO sao reproduzidos aqui de proposito (para que o `grep` de
rastreabilidade do verificador volte a ZERO sobre eles): o ponto e
que eles NAO descreviam o HEAD.

O DEPOIS (o REAL, medido por `git diff --stat da2e7a8 8e856e3`):

  .../plano-estudo-real/task-8-plano-estudo-real.txt |  798 +++++++
  .omo/issues.md                                     |   53 +
  .omo/notepads/task8.md                             |  372 +++
  app/db.py                                          |  195 +-
  app/errors.py                                      |  118 +-
  app/learning.py                                    | 1087 +++++++++
  app/scoring.py                                     |  101 +-
  app/stt.py                                         |   92 +-
  app/tutor.py                                       |  135 +-
  tests/test_attempts_v2.py                          | 2423 ++++++++++++++++++++
  tests/test_stt_api.py                              |    9 +-
  11 files changed, 5308 insertions(+), 75 deletions(-)

O numero de ARQUIVOS (11) ja estava certo (era o ponto do D8); o que
estava errado era o numero de LINHAS e os hashes intermediarios.

A lista de commits foi atualizada para a cadeia REAL (9 commits,
linear, sem fork):

  8e856e3 parent=162906d
  162906d parent=08f08cf
  08f08cf parent=73e05ce
  73e05ce parent=7fa3ef5
  7fa3ef5 parent=5b91be8
  5b91be8 parent=21bf9f6
  21bf9f6 parent=397d691
  397d691 parent=2263daf
  2263daf parent=da2e7a8

O `31c8c1a` (com o revert acidental) e o `a5d6905` sao **ORFAOS**,
FORA do branch — verificado por `git merge-base --is-ancestor` (ambos
respondem "NAO"). Nenhum revert esta vivo.


## D10 — o §4.5 (a afirmacao do "efeito equivalente") (CORRIGIDO)

O §4.5 da entrega ORIGINAL afirmava que gravar o degrau fora da
transacao "nao faria diferenca". A verificacao
independente mediu que a conclusao era **FALSA**: sob falha, a
evidencia do reparo ficava **COMMITADA sem o degrau** (o
`repair_state='resolvido'` com o `rung=0` falsos para sempre) e o
replay P0 **NAO curava**.

O §4.5 foi marcado como **[CORRIGIDO — ver a secao 9]** e a frase
falsa foi SUBSTITUIDA pela correcao: o reparo **MUDA** o efeito —

- o degrau passa a ser gravado **DENTRO** da mesma transacao da
  evidencia (`app/errors.py:persist_ladder_state(..., conn=)` +
  `app/learning.py` com `conn=conn`): a falha **desfaz TUDO**
  (evidencia + cursor + degrau + prova de STT), o cliente recebe 500 e
  pode **reenviar**;
- o **replay CURA** o degrau faltante (`_curar_degrau_faltante`).

Nenhum comportamento nao-transacional restou no codigo final: o
`conn` do chamador e a mesma conexao ja aberta com `BEGIN IMMEDIATE`, e
o `persist_ladder_state` com `conn` NAO executa `BEGIN` nem `COMMIT`.


## Os numeros medidos pelo verificador

- `python3 -m pytest -q` -> **870 passed**
- `python3 -m pytest -q tests/test_attempts_v2.py` -> **67 passed**
- `git diff da2e7a8 HEAD -- app/level.py | wc -l` -> **0**
- `git diff da2e7a8 HEAD -- tests/test_redesign3.py tests/test_learning.py | wc -l` -> **0**
- `git diff 08f08cf 162906d -- app/learning.py app/scoring.py app/errors.py` -> **vazio** (o revert acidental foi corrigido)
- `pyflakes` no escopo -> **exit 0**
- `node --check app/static/app.js` -> **exit 0**
- controles negativos do verificador -> **20 failed / 52 passed / 1 skipped** contra o `5b91be8` e **72 passed / 1 skipped** com o codigo novo
- os testes do autor contra o codigo antigo -> **9 failed / 2 passed** (os 2 que passam sao as guardas de comportamento ja correto)

## O que este reparo NAO mexeu
- NENHUM arquivo de codigo de produto (`app/learning.py`,
  `app/scoring.py`, `app/errors.py`, `app/db.py`, `app/stt.py`,
  `app/tutor.py`, `tests/`) foi tocado — e SO de DOCUMENTACAO;
- o plano nao foi editado e nenhum checkbox foi marcado;
- `.omo/ulw-execute/` nao foi tocado;
- nenhum commit anterior foi reescrito (nada de `reset --amend`);
- nenhum merge, e a `main` nao foi tocada;
- nenhuma porta de producao (3000/443/80/8000) ou container de
  producao foi tocado;
- o `git add` foi EXPLICITO (nunca `git add -A`).
