# Issues / gotchas (append-only)

## Todo 7 (STT API adapter) — 2026-12-11
- `tests/test_learning.py` fixa `PRAGMA user_version == 4` em 2 lugares
  (`test_init_db_idempotent_preserves_data_version*` e a migracao v2->v3):
  qualquer bump de SCHEMA_USER_VERSION em app/db.py quebra esses asserts
  ate atualiza-los p/ a nova versao (feito p/ 5 no Todo 7). Grep por
  `user_version.*==` antes de assumir regressao de migracao.
