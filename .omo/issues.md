# Issues / gotchas (append-only)

## Todo 7 (STT API adapter) — 2026-12-11
- `tests/test_learning.py` fixa `PRAGMA user_version == 4` em 2 lugares
  (`test_init_db_idempotent_preserves_data_version*` e a migracao v2->v3):
  qualquer bump de SCHEMA_USER_VERSION em app/db.py quebra esses asserts
  ate atualiza-los p/ a nova versao (feito p/ 5 no Todo 7). Grep por
  `user_version.*==` antes de assumir regressao de migracao.

## Todo 18 (single-source do placement) — 2026-12-15
- O `grep -c PLACEMENT_TASKS app/static/app.js` do aceite (2) conta **TODAS** as
  ocorrencias, inclusive a do `module.exports` — por isso a chave morta do
  export tambem precisou sair (nenhum teste referencia `m.PLACEMENT_TASKS`).
- `app/static/app.js` nao tem mais nenhuma lista local do placement: a lista vem
  de `GET /api/learning/placement/tasks`. Se alguem reintroduzir enunciado/opcao
  no JS, o drift de CONTEUDO com `app/curriculum.json` volta (o teste
  `test_todo18_js_nao_duplica_as_tarefas_do_placement` trava isso).
- O gloss do placement vem do `curriculum.json` (todo 2), mas o JSON **nao tem**
  `gloss_pt` curado por item: `_gloss_pt()` cai no gloss GENERICO por tipo
  (`choice`/`written`). O gloss aparece visivel nas 8 perguntas, mas nao e
  item-a-item ate o JSON ganhar `gloss_pt` (fora do escopo do todo 18).
- O `CACHE_NAME` do service worker foi bumpara de `mia-shell-v1` para
  `mia-shell-v2`: o assert `tests/test_redesign4.py` fixava a tag LITERAL e
  foi trocado por um regex tolerante a versao **no mesmo commit** — sem isso a
  suite inteira quebraria a cada bump.
- O autoplay OFF na voz continua e' decidido em `falarPayloadVoz` (gate
  `registrarDecisaoAutoplay` ANTES do `tocarTutor`): com OFF nao ha sintese
  nenhuma, mas o botao "Ouvir tutora" do balao continua chamando TTS (clique
  explicito). Contar requisicoes em `/api/tts` (e nao so `/api/tts/reply`): o
  `tocarTutor` usa `/api/tts` (audio direto), e `fetchTtsReply` usa
  `/api/tts/reply`.
