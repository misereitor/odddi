# Issues / gotchas (append-only)

## Todo 7 (STT API adapter) — 2026-12-11
- `tests/test_learning.py` fixa `PRAGMA user_version == 4` em 2 lugares
  (`test_init_db_idempotent_preserves_data_version*` e a migracao v2->v3):
  qualquer bump de SCHEMA_USER_VERSION em app/db.py quebra esses asserts
  ate atualiza-los p/ a nova versao (feito p/ 5 no Todo 7). Grep por
  `user_version.*==` antes de assumir regressao de migracao.

## Todo 13 (CTA do plano de hoje na home) — 2026-12-15
- O `detail` de um 409 do `plan/start` e um OBJETO
  (`{reason, message}`), nao uma string: `String(dados.detail)` no
  `apiFetch` produzia "[object Object]" na tela do aluno. O `apiFetch`
  agora expoe o corpo no erro (`erro.dados`) e traduz o `detail` com
  `textoDoDetalhe`.
- O `plan/today` do servidor NAO devolve a "meta" como um campo `meta`:
  sao `meta_dia_min` (alvo do aluno), `meta_efetiva` e `total_min`. O
  titulo do CTA usa `meta_dia_min` (fallback: `meta_efetiva`/`total_min`).
- A "razao" do dia (`reason` do plano) e a "razao" de cada item (`reason`
  do item) sao campos DIFERENTES: a do dia diz quantas palavras e por que
  o alvo cedeu; a do item diz por que o item esta ali.
- O `plan/current` so devolve a sessao ABERTA (`status='em_andamento'`);
  uma sessao `stale=true` (de ontem) NAO pode ser retomada — o CTA tem de
  chamar o `plan/start` (o rollover e do servidor, todo 7 (i)).
- O Playwright `page.route` NAO substitui a rota ja registrada: a
  segunda chamada com o MESMO padrao `**/api/learning/plan/**` nao
  intercepta. O QA usa UM interceptor com estado mutavel + valores
  callable (para a resposta que depende da contagem de chamadas).

