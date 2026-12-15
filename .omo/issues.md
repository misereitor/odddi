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

## Todo 8 (REPARO) — 2026-12-15
- O `attempts/v2` lia o `assignment_json` FORA do lock de escrita e o
  regravava DENTRO dele: um `plan/skip` concorrente era sobrescrito (o
  cursor REGRESSAVA e o `status='pulado'` sumia). O `plan/skip` e o
  canal SRS ja faziam tudo dentro do lock — so o `attempts/v2` lia de
  fora. A leitura/derivacao do assignment tem de ser REFEITA dentro do
  `with _escrita():`.
- O `app/errors.py:persist_ladder_state` abria a PROPRIA conexao (a
  razao tecnica de ele ter sido gravado fora da transacao), mas o
  efeito era o oposto do desejado: sob falha, a evidencia do reparo
  ficava COMMITADA sem o degrau e o replay P0 nao curava (o
  `repair_state='resolvido'` + `rung=0` ficavam falsos para sempre).
  A SOLUCAO: `persist_ladder_state` (e `get_ladder_state`/
  `session_family`) aceitaram `conn=` (o mesmo contrato do
  `app/level.py:evaluate_session`), e o degrau passou a ser gravado
  DENTRO da transacao da evidencia.
- O `score_closed_item` devolve `option_index` (o indice da opcao
  ESCOLHIDA no `multiple_choice`): com a resposta CORRETA ele e o
  indice da CHAVE — o gabarito em forma numerica. Ele entrou na lista
  `_DETALHES_COM_GABARITO` (o `details_json` nao pode carrega-lo; o
  `score_closed_item` continua devolvendo o diagnostico para o
  servidor).
- A recusa de `response` vazia so cobria o item `verificada`: duas
  submissoes com `response=""` no `s4` em dias distintos viravam DUAS
  `praticada` e DOMINAVAM a unidade. Agora a entrega precisa ser nao
  vazia em QUALQUER item (422 `resposta_vazia`).
- `tests/test_stt.py::test_no_temp_leftovers` e um FLAKE: compara o
  `glob("/tmp/stt-*")` de ANTES e DEPOIS da chamada e o `/tmp` e
  compartilhado com qualquer outro processo (um `stt-in-*` de uma
  execucao concorrente basta). Passa isolado. Nao mexer no teste sem
  um pedido explicito.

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


## Todo 15 (runner de passo do `/conversa`) — 2026-12-15
- O `rsplit` do PYTHON **nao existe em JS**: a primeira versao do
  `runnerPassoDoItem` usava `stepId.rsplit("-", 1)[-1]` e o
  `node --check` NAO pegou (o `node --check` so valida a SINTAXE) — o
  QUEBRAOU em runtime (`TypeError: stepId.rsplit is not a function`),
  e foi o HARNESS do node (o `app.js` de verdade rodando com DOM e
  `fetch` falsos) que pegou. O `runnerRotuloDoPasso()` faz o corte no
  ULTIMO `-`.
- O `GET /api/learning/units/{unit_id}` (o detalhe) NAO devolve o
  `kind` do passo (ele vem do `/units/{id}/steps`) e o passo `s3` nao
  carrega o `can_do` (o gabarito esta escondido no branco): o runner
  COMBINA as DUAS rotas (o `kind`/`prompt_pt` do `/steps`, o
  `estado`/`can_do` do detalhe).
- O item SRS do plano NAO tem `item_id` de CURRICULO (o `item_id` dele
  e o `vocab_id`) -> o `attempts/v2` recusaria com 422
  `item_invalido`. Daí o BRANCH PROPRIO (`vocab/{id}/review`), com o
  `session_id` SEMPRE no payload (sem ele o servidor trata como
  revisao EXTRA e o cursor do plano NAO avanca).
- O `POST /api/stt` so emite o COMPROVANTE quando recebe o
  `session_id` (o `app/stt.py` e' o dono): sem ele a prova nao nasce e
  o `attempts/v2` degrada para `desconhecida` — mas com a prova
  INFORMADA e o `client_turn_id` DIVERGENTE o servidor responde 422.
  Por isso o `POST /api/stt` tem de carregar o `client_turn_id` E o
  `session_id` (antes mandava SO o arquivo: a prova nasceria com
  `client_turn_id` NULL -> 422 -> a VOZ QUEBRARIA).
- O `tests/test_frontend.py::test_todo14_steps_html_do_plano_tem_os_ids_novos`
  (do todo 14) afirmava que o "Marcar unidade como concluida" FICAVA
  intacto ("a remocao e do todo 15"): o todo 15 manda remove-lo, entao
  o assert foi invertido. O mesmo vale para o
  `tests/test_redesign3.py::test_r3_conversa_static_contracts` (marcador
  trocado + assert de AUSENCIA) — os dois no MESMO commit da remocao.
- O `git add -A` versionou o `__pycache__` (o `.gitignore` do repo nao
  o lista): teve de ser removido do indice (`git rm -r --cached`) num
  commit a parte.
- Um CONTROLE NEGATIVO que PASSA e um teste que nao prova nada: a
  primeira versao do harness tinha o item `s4` SEM o bloco `support` no
  payload — sem ele a frase-modelo nao tinha de onde "vazar" e a
  mutacao (c) passava. Com o `support` no payload (o servidor o manda
  no envelope) o controle passa a FALHAR como deve.
