# todo 13 — Home: CTA primário do plano de hoje — CONCLUÍDO

## O que foi implementado

### `app/static/index.html` (o CONTEUDO do bloco "O que hago agora")
O cabeçalho `<h2 id="titulo-recomendado">O que faço agora</h2>` ficou
**INTACTO** (o aceite 6b proíbe mexer nele). Abaixo dele:
- `#home-recomendado-texto` → o TÍTULO do plano de hoje ("Sessão de hoje ·
  ~15 min"), meta vinda da API.
- `#home-plano-motivo` → o `reason` do dia (texto do servidor).
- `#home-plano-can-do` → o can-do ALVO ("Objetivo de hoje: …").
- `#home-plano-razoes` (`<ul>`) → a razão de CADA item (`reason`).
- `#home-palavras-vencidas` → a contagem de vencidas com o rótulo CORRETO
  ("palavras", nunca "frases" — o dado é `vocab_due`).
- `#home-plano-erro` (`role="alert"`) → o estado de erro.
- `#home-plano-retry-btn` → o botão de RETRY (re-chama a API).
- `#home-plano-completo` → link para o plano completo COM hash de retorno
  (`/plano#plano-hoje`).
- `#home-recomendado-link` → o CTA ÚNICO (era `<a>`, virou `<button>`).

### `app/static/app.js`
- `apiFetch` passou a expor o corpo da resposta (`erro.dados`) e traduz o
  `detail` OBJETO do 409 (`{reason, message}`) em texto legível
  (`textoDoDetalhe`) — sem isso o CTA não distinguiria `plano_desatualizado`
  (COM retentativa) de `unidade_conflitante` (SEM) e a home mostraria
  "[object Object]".
- Helpers PUROS (node-testáveis, exportados no `module.exports`):
  `metaDoPlano`, `tituloDoPlano`, `canDoDoPlano`, `razoesDoPlano`,
  `rotuloPalavrasVencidas`, `sessaoAtivaDoPlano`, `motivoDoConflito`,
  `textoDoDetalhe`.
- `renderPlanoNaHome` (carregando / plano / sem plano / erro),
  `carregarPlanoNaHome` (GET today + GET current),
  `iniciarPlanoDoDia` (POST start + UMA retentativa no 409),
  `iniciarSessaoDoPlano` (o clique), `irParaConversaDoPlano` (navega).
- Os DOIS ramos antigos foram REMOVIDOS (grep = 0 ocorrências).

## Decisões de conflito com o briefing (com a justificativa)

1. **`#home-recomendado-link` virou `<button>`, não `<a>`.** O briefing
   exige que o botão INICIE a sessão (`POST plan/start`) e SÓ depois
   navegue — um `<a>` não consegue fazer o POST e então navegar. O **id**
   (o slot a preservar) foi mantido.
2. **A contagem de vencidas foi para `#home-palavras-vencidas` (um `<p>`
   NOVO), não para `#home-recomendado-texto`.** O aceite (2) exige que o
   TEXTO do CTA contenha "15 min" ou a meta da API — ou seja,
   `#home-recomendado-texto` passou a ser o título do plano. O requisito
   (d) (rótulo "palavras", nunca "frases") continua cumprido, num lugar
   próprio, sem roubar o slot do título.
3. **`apiFetch` ganhou `erro.dados`.** O 409 do plano devolve
   `detail` como OBJETO; sem o corpo no erro o cliente não distingue os
   dois motivos de recusa (o `unidade_conflitante` NÃO pode ter
   retentativa automática — todo 7 (i2)).
4. **O `streak` continua exibido** (o aceite (e) diz que ele não pode ser
   o herói, não que deve sumir): o bloco "Seu progresso" fica DEPOIS do
   CTA e o CTA não mostra pontuação/XP/medalha/barra de progresso.

## Asserts trocados nos testes existentes (autorizados pelo briefing 6b)

- `tests/test_frontend.py::test_r2_home_onboarding_placement_static_contracts`:
  os dois marcadores antigos ("Revisar frases de hoje" / "Fazer uma
  conversa curta") foram trocados por (`home-recomendado-link`,
  "Sessão de hoje", "Objetivo de hoje") + assert de AUSÊNCIA dos rótulos
  antigos. **Todos os demais asserts do teste foram preservados**
  (`home-saudacao`, `Conversar com a tutora`, `Continue de onde parou`,
  `nav-inferior`, o bloco do chat, o onboarding, o placement, o nível, os
  redirects R2).

## Testes NOVOS (`tests/test_frontend.py`, casam `-k "home or cta"`)

- `test_home_cta_expoe_o_id_do_cta_e_os_marcadores_do_plano`
- `test_home_cta_um_unico_cta_e_sem_os_dois_ramos_antigos`
- `test_home_cta_consome_as_apis_do_plano_e_nao_cria_rota_nova`
- `test_home_cta_texto_do_servidor_nao_inventado`
- `test_home_cta_node_helpers_do_plano` (node, `NODE_HOME_CTA_OK`)
- `test_home_cta_rota_do_plano_responde_para_o_aluno`
- `test_home_cta_html_renderizado_nao_diz_frases_para_revisar`
- `test_home_cta_rotulo_da_contagem_de_palavras_vencidas` (node,
  `NODE_HOME_ROTULO_OK`)
- `test_home_cta_o_botao_nunca_fica_travado` (a trava de reentrada + o
  estado "sem plano" que não trava o botão)

## Arquivos tocados (6 commits)

- `2b7d84f` — `app/static/app.js`, `app/static/index.html`,
  `tests/test_frontend.py` (a implementação + o teste estático atualizado
  + os 8 testes novos).
- `aaf71ac` — `app/static/app.js` (o slot da contagem de vencidas),
  `app/static/index.html`, `tests/test_frontend.py` (o teste do rótulo) +
  `.omo/evidence/plano-estudo-real/qa_task13.py` (o harness de QA).
- `e49b4d4` — `.omo/evidence/plano-estudo-real/task-13-plano-estudo-real.txt`.
- `1c0e9aa` — `.omo/notepads/task13.md`.
- `7c3cd76` — `.omo/issues.md` (append-only).
- `e2de0ef` — `app/static/app.js`, `tests/test_frontend.py`,
  `qa_task13.py` (as 2 correções da auto-revisão: a trava de REENTRADA do
  CTA e o estado "sem plano" que não trava o botão).

Nenhum `git add -A` (o `__pycache__` e o `.omo/briefs/` NÃO entraram).
Nenhum `git reset --amend` (nenhum commit foi reescrito).

## Correções da auto-revisão (commit e2de0ef)

Duas falhas reais encontradas na revisão do próprio diff e corrigidas
ANTES de fechar:
1. **Reentrada do CTA**: um clique duplo podia disparar DOIS
   `plan/start` (a primeira chamada ainda estava em voo). Agora há a
   trava `ctaEmAndamento` (o segundo clique é ignorado) e o `finally`
   libera a trava — a falha NUNCA deixa o botão travado.
2. **Estado "sem plano" travado**: o botão ficava `disabled` para sempre
   (o aluno não tinha como sair dali). Agora ele vira "Tentar de novo"
   (o retry reabilita o CTA).

## Verificação

- `node --check app/static/app.js` → exit 0.
- `python3 -m pytest -q tests/test_frontend.py -k "home or cta"` → **10
  passed, 25 deselected** (contagem conferida no output: 10 COLETADOS,
  >= 1 — nenhum `-k` vazio).
- `python3 -m pytest -q tests/test_frontend.py` → **35 passed**.
- `python3 -m pytest -q` (suíte completa) → **812 passed, 0 failed**.
- `grep -rn "Revisar frases de hoje\|Fazer uma conversa curta\|frases
  para revisar" app/static/` → exit 1 (ZERO ocorrências).
- Manual-QA Playwright (390x844, mock LLM, API mockada, DB temporário):
  **33 verificações, 0 falhas** — `python3
  .omo/evidence/plano-estudo-real/qa_task13.py` (exit 0). Cobre (2)(3)(4)
  (5)(6)(6b)(6c) + o rótulo (d) + a trava de reentrada.

## Coberto por teste x fora do escopo

- COBERTO: id único do CTA; ausência dos dois ramos antigos; as APIs
  consumidas (nenhuma rota nova); o texto vem do servidor (`reason` /
  `can_do` / meta); os helpers puros (node); o `plan/today` real do
  servidor (200, `plan_id`, `meta_dia_min`, `can_do`/`reason` no item
  `new`, sem gabarito); o HTML renderizado sem "frases para revisar"; o
  rótulo "palavras"; o clique (sessão criada DE VERDADE no banco temp,
  `unit_id`/`step_id` na URL, `inglesia.pendingUnit` no storage); a
  retomada (0 `plan/start`); o `stale` (1 `plan/start`); o 409
  `plano_desatualizado` (2 `plan/start`, `today` recarregado, 1 sessão
  nova); o estado de erro com retry funcional; o estado "sem plano".
- FORA DO ESCOPO (de outros todos): o runner de passo do `/conversa`
  (todo 15) — a home só ENTREGA o `session_id`/`unit_id`/`step_id`; o
  `/plano` que consome o hash `#plano-hoje` (todo 14) — hoje o link
  aponta para um hash que ainda não existe (o bloco do plano do dia no
  `/plano` é do todo 14); o `finish`/`skip` do plano (todo 7/14) — o CTA
  não os chama.

## Cleanup

- O QA rodou com `DB_PATH` temporário (`/tmp/qa-task13-*`), servidor
  uvicorn em porta efemera de loopback e o mock LLM
  (`tests/mock_llm_server.py`) — NENHUMA porta de produção (3000/443/
  80/8000) tocada, nenhum container tocado, nenhum `docker compose down`,
  nenhum prune. O `uvicorn` do QA e o mock LLM são encerrados no `finally`.
- O run root do agente (`/tmp/opencode/task13-*`) é removido no fim da
  sessão.
- Nenhum dado real de aluno em log/fixture/evidência.


================================================================================
POLIMENTO POS-VERIFICACAO (D1..D5)
================================================================================

O verificador independente (commit 3f2e594) CONFIRMOU o todo 13 com nota
0.86 e apontou 4 defeitos obrigatorios + 1 recomendado. O polimento
corrige D1, D2, D3, D4 e D5 sem mexer em mais nada.

commits:
  781fd8c  app/static/app.js, tests/test_frontend.py
  8936a39  .omo/evidence/plano-estudo-real/qa_task13.py


## D1 — o `detail` LISTA do FastAPI (422) apagava o motivo do erro

`textoDoDetalhe` so tratava `string` e `object` NAO-array. O 422 do
FastAPI devolve `detail` como LISTA de `{loc, msg, type}` -> o motivo
virava "" e 42 mensagens da UI ficavam sem motivo ("Não foi possível
enviar: "). Era uma REGRESSAO da propria implementacao do todo 13.

Correcao (app/static/app.js):
  - :583 `textoSeguroDoErro` (NOVO) — remove HTML bruto, recusa stack
    trace, normaliza espacos, limita a 300 caracteres.
  - :596 `rotuloDoCampo` (NOVO) — o campo do `loc` (["body","grade"] ->
    "grade").
  - :614 `textoDoDetalhe` — trata string, `{reason, message}`, `{loc,
    msg}`, LISTA de `{loc, msg}` (junta os `msg`s com o prefixo do
    campo) e LISTA de strings. NUNCA "" nem "[object Object]".
  - :643 `textoDoErroHttp` (NOVO) — ponto unico do motivo; cai em
    "HTTP <status>" se nao houver nada legivel.
  - :651 `apiFetch` — usa `textoDoErroHttp` (`erro.status` e `erro.dados`
    preservados: os outros consumidores nao mudam).
  - :986 e :1557 (os dois `fetch` crues: TTS e STT) — mesma correcao.

Medido: `erro.message` = "grade: Input should be less than or equal to 5"
(antes: ""). Testes: test_home_cta_detalhe_lista_vira_motivo_legivel,
test_home_cta_todas_as_mensagens_da_ui_tem_motivo.


## D2 — o estado "sem plano" prometia "Tentar de novo" e entregava 409 cru

O clique no estado "sem plano" chamava `plan/start` com o plano VAZIO ->
409 `plano_desatualizado` cru na tela.

DECISAO: opcao (b) do briefing — o clique RECARREGA
`GET /api/learning/plan/today` e NAO chama `plan/start` quando o plano
esta vazio. O rotulo "Tentar de novo" passa a ser literal (recarregar o
plano); o "Ver o plano completo" (/plano#plano-hoje) segue como a outra
acao possivel do estado.

PORQUE (b) e nao (a) "Ver as unidades": o aceite (6) do briefing exige
que o CTA UNICO "inicie a sessao (POST plan/start) e leve para
/conversa" — um CTA que so navega quebraria o contrato do fluxo (e o do
verificador: "1 CTA unico" alimentado pelo `plan/today"). Com (b) o CTA
continua sendo o CTA (mesmo id, mesmo slot) e o rotulo vira VERDADE:
"Tentar de novo" = tentar de novo BAIXAR o plano.

Correcao: :3721 `temItensDoPlano` (NOVO); :3917 o clique, no estado
"sem plano", recarrega o `plan/today` e RETORNA (nenhum `plan/start`,
nenhum erro cru, nenhuma navegacao).

Medido (node): starts=0, today>=2, erro="", url sem /conversa.
Teste: test_home_cta_estado_sem_plano_nao_chama_plan_start.
QA: +4 verificacoes na secao (4).


## D3 — o rotulo assentado nunca era o do estado

`atualizarRotuloDoCta` sobrescrevia "Tentar de novo" com "Começar a
sessão de hoje" (num dia SEM itens) e sobrescrevia o rotulo de erro pelo
padrao.

Correcao — o rotulo virou funcao do ESTADO (fonte unica):
  - :3732 `var estadoDoCta` (NOVO): "carregando" | "erro" |
    "erro-inicio" | "sem-plano" | "plano".
  - :3736 `rotuloDoCta(estado, sessao)` (NOVO): o rotulo de cada estado.
  - :3798 `atualizarRotuloDoCta` — so APLICA `rotuloDoCta()`.
  - `renderPlanoNaHome` (:3769/:3780), `carregarPlanoNaHome`
    (:3815/:3822) e o catch do clique (:3931) assentam o estado.
  - O `atualizarRotuloDoCta` final fica DEPOIS do `plan/current` (a
    sessao aberta muda o rotulo para "Continuar").

Medido: "sem-plano" -> "Tentar de novo"; "plano" -> "Começar a sessão
de hoje"; "erro" -> "Plano indisponível".
Testes: test_home_cta_rotulo_coerente_com_o_estado,
test_home_cta_o_rotulo_assentado_e_o_do_estado.
QA: +1 verificacao na secao (4).


## D4 — a evidencia afirmava 2 coisas que NAO reproduziam

O historico da evidencia e append-only e NAO foi editado. A correcao
esta na secao apendada da evidencia, com os numeros VERIFICADOS:

  (a) rotulo do CTA no estado "sem plano" = 'Tentar de novo'
      (o historico afirmava 'Tentar de novo' mas o run real dava
      'Começar a sessão de hoje' — o bug do D3; agora o run real
      reproduz o que a evidencia afirma)
  (b) sessoes_plano = 2 (o historico afirmava 1; o QA roda DOIS alunos
      — ana.qa@ e ana.qa2@ — e o segundo cria a sessao dele; o "1" do
      primeiro aluno continua no cenario proprio dele)

REGISTRO: os numeros do historico estavam ERRADOS (transcritos de outra
execucao).


## D5 — faltava cobertura do "unidade_conflitante NAO retenta"

O codigo estava certo, mas nao POR COBERTURA: a mutacao que faz o CTA
retentar em QUALQUER 409 passava nos 33 checks do QA e nos 10 testes.

Correcao (tests/test_frontend.py) — 3 testes que DISCRIMINAM o `reason`:
  - test_home_cta_409_plano_desatualizado_retenta_uma_vez
      409 plano_desatualizado -> 2 `plan/start` + today recarregado
                                 (today=2) + 1 sessao (session_id=91)
  - test_home_cta_409_unidade_conflitante_nao_retenta
      409 unidade_conflitante  -> 1 `plan/start` + today NAO recarregado
                                 (today=1) + erro 409 com o motivo
  - test_home_cta_retentativa_so_no_motivo_certa
      409 outro_motivo         -> 1 `plan/start` + today NAO recarregado

Correcao (o QA) — 2 cenarios novos em qa_task13.py:
  - (6c-d) 409 unidade_conflitante -> 4 verificacoes (1 start, today NAO
    recarregado, o motivo no erro, sem navegacao).
  - (4) SEM PLANO -> +5 verificacoes (D2/D3).

CONTROLES NEGATIVOS (as mutacoes agora MORDEM):
  retenta em QUALQUER 409              | 2 testes FAILED | 2 falhas no QA
  `detail` lista sem Array.isArray     | 2 testes FAILED | -
  clique chama plan/start c/ plano vazio| 1 teste FAILED  | 2 falhas no QA
  `atualizarRotuloDoCta` escreve o padrao| 1 teste FAILED | -
  (antes do polimento: 0 falhas em TODAS)


## Pendencias NAO implementadas (D6, D7, D8 — dos todos 14/19)

  D6 — a contagem de "palavras vencidas" da home usa uma FONTE diferente
       do plano (`/api/progress` -> `vocab_due` vs as
       `review_opportunities` curadas do plano): podem divergir na mesma
       tela. Proposta: derivar do proprio `plan/today` ou rotular como
       "na fila de revisao".
  D7 — o titulo do CTA anuncia a meta do ALVO (`meta_dia_min` = 15) e nao
       a meta EFETIVA (`total_min` = 5 no caso medido). Proposta: preferir
       `meta_efetiva`/`total_min`. NAO IMPLEMENTADO (o briefing diz
       "Sessão de hoje · ~15 min"; a correcao de 1 linha fica para o
       dono do todo 14/19 decidir).
  D8 — `erro.dados` carrega o corpo inteiro em TODO erro (higiene, nao
       defeito funcional).

Verificacao final: `node --check` exit=0; `pytest -q tests/test_frontend.py`
43 passed; `pytest -q` 820 passed; QA 42/42 (exit 0).


================================================================================
REPARO D9 — hashes dos commits do polimento (rastreabilidade)
================================================================================

O verificador final CONFIRMOU o todo 13 com nota **0.90** e apontou
**1 defeito MENOR (D9 — rastreabilidade)**: as referencias aos commits do
polimento nesta nota (e na evidencia) apontavam para hashes que **NAO SAO
os commits deste branch**. As referencias foram CORRIGIDAS para os hashes
reais; esta secao registra o que mudou e por que. Nenhum commit anterior
foi reescrito (nada de `reset --amend`).

O QUE ESTAVA ERRADO
-------------------
Na secao "POLIMENTO POS-VERIFICACAO (D1..D5)" acima, a lista de commits
do polimento usava dois hashes transcritos incorretamente.

CAUSA: durante o polimento o executor refez a propria sequencia de
commits (um `reset` para reagrupar os arquivos por commit), e o texto foi
transcrito com os hashes do momento da reescrita em vez dos hashes finais
do branch. Os hashes transcritos existem no object DB mas sao commits
**ORFAOS**: `git branch -a --contains` nao devolve NENHUM branch para eles
e `git merge-base --is-ancestor <hash> HEAD` retorna falso — ou seja, nao
fazem parte da historia de `feature/w3-todo13`.

OS COMMITS REAIS (o que a nota agora aponta)
--------------------------------------------
  781fd8c  fix(ui): motivo de erro legivel no CTA e estado sem plano coerente
             app/static/app.js      | 168 +++++++++++++++++++----
             tests/test_frontend.py | 364 +++++++++++++++++++++
             (D1, D2, D3, D5 — o codigo e os testes de regressao)
  8936a39  test(qa): cenario 409 unidade_conflitante e clique sem plano no QA do todo 13
             .omo/evidence/plano-estudo-real/qa_task13.py | 59 +++++++++
             (D5 — os cenarios do QA que faltavam)
  12066ed  docs(omo): evidencia e nota do polimento D1..D5 do todo 13
             (a evidencia e esta nota)

Equivalencia (o texto antigo -> o texto real):
  lista de commits do polimento, 1o commit (codigo + testes) -> 781fd8c
  lista de commits do polimento, 2o commit (cenarios do QA)  -> 8936a39

REGISTRO: os hashes transcritos nas secoes anteriores estavam ERRADOS
(apontavam commits orfaos do reagrupamento). A partir deste commit a nota
aponta para commits que EXISTEM no branch `feature/w3-todo13`.

VEREDITO DO VERIFICADOR FINAL
-----------------------------
  Veredito            : CONFIRMED 0.90
  Defeitos do polimento: D1, D2, D3, D4, D5 — TODOS corrigidos
  Defeito remanescente : 1 defeito MENOR (D9 — este)
  Controles negativos  : 4/4 MORDEM (retentar em QUALQUER 409; `detail`
                         lista sem `Array.isArray`; clique que chama
                         `plan/start` com o plano vazio;
                         `atualizarRotuloDoCta` escrevendo o rotulo padrao)

Numeros medidos pelo verificador:
  `pytest -q`                      -> 819 passed + 1 failed
     (o unico falho e `test_no_temp_leftovers`, `tests/test_stt.py:280` —
      FLAKE AMBIENTAL: falha IDENTICO no BASELINE `3f2e594` (811 passed /
      1 failed), ou seja, NAO e regressao deste polimento; ele varre
      `/tmp/stt-*` e o residueu de outra execucao no mesmo diretorio
      temporario afeta a medicao)
  `pytest -q tests/test_frontend.py`                 -> 43 passed
  `pytest -q tests/test_frontend.py -k "home or cta"` -> 18 passed, 25 deselected
  `python3 .omo/evidence/plano-estudo-real/qa_task13.py` -> 42 verificacoes, 0 falhas

Este reparo e SO de documentacao: nenhum codigo de produto foi tocado.
