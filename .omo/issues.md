# Issues / gotchas (append-only)

## Todo 7 (STT API adapter) — 2026-12-11
- `tests/test_learning.py` fixa `PRAGMA user_version == 4` em 2 lugares
  (`test_init_db_idempotent_preserves_data_version*` e a migracao v2->v3):
  qualquer bump de SCHEMA_USER_VERSION em app/db.py quebra esses asserts
  ate atualiza-los p/ a nova versao (feito p/ 5 no Todo 7). Grep por
  `user_version.*==` antes de assumir regressao de migracao.

## Todo 8 (attempts v2) — 2026-12-15
- O `details_json` da evidencia carregava o GABARITO: o
  `app/scoring.py:score_closed_item` devolve `keywords_found`/
  `keywords_missing` (o item `keyword_set` = as palavras-chave da
  chave) e o `record_evidence` gravava o `detail` inteiro. Como o
  `details_json` e lido pelo cliente no `plan/current`, isso vazava a
  chave (regra 19). Corrigido em `app/scoring.py` (`_sem_gabarito`) — o
  `score_closed_item` CONTINUA devolvendo o diagnostico (o
  `tests/test_scoring.py` que o consome fica inalterado).
- O `db.get_session` legado so devolve as colunas BASE da
  `learning_sessions` (sem `status`/`assignment_json`/`plan_id`): a
  rota do `attempts/v2` precisa da sessao COMPLETA — `db.get_session_full`
  (novo).
- O `app/errors.py:persist_ladder_state` usa a PROPRIA conexao: grava-
  lo DENTRO da transacao do `attempts` (`BEGIN IMMEDIATE`) trava o
  lock. O degrau do ladder e gravado DEPOIS da transacao.
- O `app/plan.py` (todo 4) NAO reoferece um `s3` ja praticado
  (`_montar_tarefa_new` so poe o `s3` "enquanto nao foi praticado"): o
  contra-teste (11h/11h2) do todo 8 tem de usar a pratica guiada do
  PRIMEIRO dia (duas praticas gravadas: uma do `s4` e uma do `s3`).
