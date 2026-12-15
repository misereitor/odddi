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
