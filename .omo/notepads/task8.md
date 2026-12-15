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
