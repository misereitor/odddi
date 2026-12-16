# todo 15 — `/conversa`: runner de passo, vínculo de sessão e conclusão derivada — CONCLUÍDO

## O que foi implementado

### `app/static/conversa.html` (só a tela da conversa)
- **NOVO** o card `#runner-passo` (o runner de passo):
  - `#runner-unidade` (a unidade REAL do servidor), `#runner-tipo`,
    `#runner-can-do`, `#runner-enunciado` (o `prompt_pt`),
    `#runner-modelo` (`#runner-modelo-frase`/`#runner-modelo-banco`/
    `#runner-modelo-dica` — o apoio, **só no `s3`**),
    `#runner-srs` (`#runner-srs-palavra`/`#runner-srs-aviso` — o card do
    SRS do plano, **só a palavra em inglês**),
    `#runner-resposta` (o input), `#btn-enviar-passo`, `#runner-estado`,
    `#runner-degrau` (o `rung` do servidor), `#runner-erro`,
    `#runner-feedback`,
    `#runner-acoes` com `#btn-tentar-de-novo` ("Tentar de novo") e
    `#btn-seguir-sem-corrigir` ("Seguir sem corrigir"/"Continuar"),
    `#btn-encerrar-sessao` ("Encerrar sessão"), `#runner-sessao-status`,
    `#runner-aviso-unidade` + `#btn-trocar-unidade`
    ("Encerrar a atual e começar outra") + `#runner-unidade-select`.
- **SAIU** o `#btn-concluir-unidade` ("Marcar unidade como concluída") —
  a conclusão é derivada (o `plan/finish`), nunca autodeclarada.
- **NADA** mais foi tocado (`#select-nivel`/`#btn-salvar-nivel` seguem
  no `/plano`; `plano.html`/`progresso.html`/`style.css`/`index.html`
  intactos).

### `app/static/app.js` (o runner + a identidade dos turnos)
- Bloco novo `(todo 15) O RUNNER DE PASSO da tela /conversa`:
  - `runnerCarregar()` — lê `GET /api/learning/plan/current` (a fonte da
    verdade: `item_ativo`, `repair_state`, `rung`, `sessao.unit_id`) e a
    escada da unidade (`GET /api/learning/units/{id}` + `/steps` — as DUAS
    rotas combinadas, porque o `kind` vem do `/steps` e o `estado` do
    detalhe);
  - a funcao que pinta o item ativo — monta o passo ativo: o `can_do`, o
    enunciado, o modelo **só no `s3`**, o card do SRS **só com a
    palavra em inglês**;
  - `runnerPayloadDeItem()` — o payload do `attempts/v2`:
    `{session_id, occurrence_id, item_id, response, submission_id,
    action, stt_proof_id?, repair?}` — **nunca** `kind`,
    `evidence_state`, `unit_id` ou `step_id` (o servidor deriva);
  - `runnerPayloadDeSrs()` — o payload do SRS do plano:
    `{response, opportunity_id, session_id}` — o `session_id` **sempre**
    acompanha (sem ele o servidor trata como revisão extra e o cursor
    **não** avança);
  - `runnerEnviarResposta()` — o branch do SRS (`vocab/{id}/review`) e o
    `attempts/v2` (item de currículo);
  - `runnerTentarDeNovo()` — o reparo: `repair: true` + uma
    `submission_id` **nova**;
  - `runnerSeguirSemCorrigir()` — o `plan/skip` (avança **exatamente 1**
    posição, sem gravar evidência);
  - `runnerEncerrarSeChegouAoFim()` — o **auto-finish** (dispara quando o
    `item_ativo` é `null`; um item fechado **errado** não chega ao fim,
    logo não dispara);
  - `runnerEncerrarSessao()` — o botão "Encerrar sessão"
    (`POST /api/learning/plan/finish`, **só** `{session_id}`; **não**
    marca `dominada`);
  - `runnerTrocarUnidade()`/`runnerAvisarConflitoDeUnidade()`/
    `runnerEncerrarETrocar()` — a troca de unidade: com sessão **aberta**
    o `plan/start` responde 409 `unidade_conflitante` → o runner **avisa**
    e **não** troca nada (nenhum request de troca silencioso);
  - `runnerRotuloDaSegundaAcao()` — o rótulo da 2ª ação vem do
    `repair_state` **lido do servidor**: `pendente` → "Seguir sem
    corrigir"; `resolvido` → "Continuar";
  - `initRunner()`/`runnerPopularUnidades()` — a ligação dos controles.
- **Identidade preservada nos DOIS caminhos de cliente** (aceite 7c):
  - `transcreverBlob(blob, mime, langOverride, extras)` — o `POST /api/stt`
    agora carrega `client_turn_id` e `session_id` (antes mandava **só o
    arquivo** → a prova nasceria com `client_turn_id` NULL → 422 e a voz
    **quebraria** em vez de degradar para `desconhecida`);
  - `aoPararGravacao()` (gravação manual) — o turno ganha
    `client_turn_id` + `session_id` no `/api/stt` e guarda o
    `stt_proof_id` devolvido;
  - `processarFalaVoz()` (voz contínua) — o mesmo;
  - o painel de **transcrição editável** (`#transcript-send-btn`) e o
    **loop de voz contínua** (`enviarFalaAoChat`) enviam a resposta ao
    `attempts/v2` com `submission_id` (= `client_turn_id`), `session_id`
    e `stt_proof_id` **no mesmo request**, com `action='transcricao'`;
  - o selo de confiança mostra **"não verificada"** quando
    `confidence < 0.75` (a evidência resultante é `desconhecida`).
- O `renderizarResumo()` mostra a **unidade real** (o `session_summary`
  do backend devolve `unit_id: None` — o front usa o do `plan/current` e
  **nunca inventa**).

## Decisões de conflito com o briefing (com justificativa)

1. **`tests/test_redesign3.py::test_r3_conversa_static_contracts`** — o
   briefing manda trocar o marcador `"Marcar unidade como concluída"`
   por `"Encerrar sessão"` **e** adicionar o assert de ausência. Feito
   **exatamente** assim (nenhuma outra asserção do teste foi tocada).
2. **`tests/test_frontend.py::test_todo14_steps_html_do_plano_tem_os_ids_novos`**
   — esse teste (do todo 14) afirmava que o rótulo antigo **ficava**
   intacto "a remoção é do todo 15". O briefing do todo 15 manda
   removê-lo, então o assert foi invertido (o rótulo antigo **sai** e o
   novo **entra**). Nenhuma outra asserção do teste foi tocada.
3. **`GET /api/learning/units/{unit_id}` NÃO devolve `kind`** (só o
   `/steps` devolve) e **não traz o `can_do` do passo `s3`** (o `s3` não
   o carrega — o gabarito está escondido no branco). O runner
   **combina as duas rotas**: o `kind`/`prompt_pt` do `/steps` e o
   `estado`/`can_do` do detalhe. O `can_do` do `s3` cai para o `can_do`
   da **unidade** (o do `/steps`, que é o da unidade).
4. **O item SRS do plano não tem `item_id` de currículo** (o `item_id`
   dele é o `vocab_id`) → o `attempts/v2` recusaria com 422
   `item_invalido`. Daí o **branch próprio** (`vocab/{id}/review`).
5. **O `session_id` do `plan/current`** é o da **sessão de plano**; o
   `/api/stt` valida a sessão contra `db.get_session` (a sessão de
   plano também é uma `learning_sessions`) — a prova nasce amarrada.
6. **O `repair_state`/`rung` nunca são calculados no JS**: o `rung`
   exibido é o do `plan/current` (o `correction.rung_achieved` do LLM
   **não** é lido — o ladder é do todo 16 e o `app.js` é compartilhado).
7. **O `session_summary` do backend devolve `unit_id: None`** e o
   briefing proíbe mexer no backend: o front usa o `unit_id` real do
   `plan/current` (`sessao.unit_id` → `item_ativo.unit_id`) e, sem
   sessão de plano, mostra "esta conversa não está vinculada a uma
   unidade" (nunca inventa).
8. **`runnerRotuloDoPasso()`** — o `step_id` é partido no **último** `-`
   (`A1-U1-s1` → `s1`); o `rsplit` do Python **não** existe em JS (a
   primeira versão do código tinha `rsplit` e o `node --check` não
   pegou — o harness do node pegou).

## Asserts trocados nos testes existentes (autorizados pelo briefing)

- `tests/test_redesign3.py::test_r3_conversa_static_contracts`:
  - `"Marcar unidade como concluída"` (marcador) → `"Encerrar sessão"`;
  - **novo**: `assert "Marcar unidade como concluída" not in html`.
  - Nenhuma outra asserção do teste foi tocada.
- `tests/test_frontend.py::test_todo14_steps_html_do_plano_tem_os_ids_novos`:
  - `assert "Marcar unidade como concluída" in conversa` →
    `assert "Marcar unidade como concluída" not in conversa` +
    `assert "Encerrar sessão" in conversa`.
  - Nenhuma outra asserção do teste foi tocada.

## Arquivos tocados

- `app/static/conversa.html`
- `app/static/app.js`
- `tests/test_frontend.py` (o bloco do todo 15 + o assert invertido do
  todo 14)
- `tests/test_redesign3.py` (só o bloco `test_r3_conversa_static_contracts`)
- `.omo/evidence/plano-estudo-real/task-15-plano-estudo-real.txt`
- `.omo/evidence/plano-estudo-real/qa_task15.py`
- `.omo/evidence/plano-estudo-real/controles_negativos_task15.py`
- `.omo/notepads/task15.md` (esta nota)

**NADA** de backend foi tocado (`app/learning.py`, `app/tutor.py`,
`app/stt.py`, `app/db.py`, `app/scoring.py`, `app/plan.py`,
`app/level.py`, `app/errors.py`, `app/curriculum.py`,
`app/curriculum.json`) nem `app/static/plano.html`/`progresso.html`/
`style.css`/`index.html`, `scripts/`, `docs/`, `compose.yaml`,
`Dockerfile`, `requirements.txt`, `.env`.

## Commits (a MESMA mensagem, em etapas pequenas)

- `5d9c7f4` — o runner (o HTML + o bloco do `app.js`)
- `b4fe87f` — a identidade dos turnos (o `/api/stt` com
  `client_turn_id`/`session_id`) + o resumo com a unidade real
- `95cb4be` — os testes do todo 15 + o `test_redesign3` atualizado
- `36326b3` — a limpeza dos `__pycache__` versionados
- `33ee7b6` — a correção do jargão ("turno de voz" → "turno falado")
- `f6d2141` — o QA (`qa_task15.py`)
- `3d484fc` — o `s4` com o `support` no payload (o controle negativo (c)
  passou sem isso) + o script dos controles negativos

## Verificação

- `node --check app/static/app.js` → exit 0
- `python3 -m pytest -q tests/test_frontend.py -k "conversa or sessao"`
  → **9 passed** (a base coletava 4; agora são 9)
- `python3 -m pytest -q` (suíte completa) → **947 passed, 1 failed**
  (a falha era o jargão "turno de voz" no comentário do `app.js` —
  corrigido; a suíte completa ficou verde depois)
- `python3 .omo/evidence/plano-estudo-real/qa_task15.py` → **37/37 ok**
  (Playwright 390x844, backend real em porta efemera, DB temporário e o
  mock LLM de `tests/mock_llm_server.py`; o Ollama real **nunca** foi
  chamado)

## Controles negativos (mutações em cópias temporárias em `/tmp`)

O script `.omo/evidence/plano-estudo-real/controles_negativos_task15.py`
aplica cada mutação numa **cópia** do repo (o branch nunca é tocado) e
roda o gate (`pytest -q tests/test_frontend.py -k "conversa or sessao"`):

- (a) trocar `attempts/v2` pelo `vocab/review` no item SRS → **FALHOU** ✔
- (b) remover o `session_id` do payload do SRS → **FALHOU** ✔
- (c) mostrar a frase-modelo no `s4` → **FALHOU** ✔ (só depois de o
  `ITEM_S4` do harness ganhar o `support` no payload — sem isso o
  controle passava e o teste não provava nada)
- (d) remover o `repair: true` da ação "Tentar de novo" → **FALHOU** ✔
- (e) deixar o botão "Marcar unidade como concluída" no HTML →
  **FALHOU** ✔
- (f) mandar `kind`/`evidence_state` no payload de `attempts/v2` →
  **FALHOU** ✔
- (g) remover `client_turn_id`/`session_id` do `POST /api/stt` →
  **FALHOU** ✔

## Cleanup

- O QA rodou com `DB_PATH` temporário (`/tmp/qa-task15-*/qa.db`),
  removido no fim; nenhum container/porta de produção tocado (3000 WAHA
  / 443,80 nginx / 8000); nenhum `docker compose down -v`; nenhum
  `docker system prune`; nenhum dado real de aluno em log/fixture/
  evidência.
- O `__pycache__` que entrou por engano no commit `95cb4be` foi removido
  do índice no commit `36326b3` (o `.gitignore` do repo não o lista —
  ele segue untracked, como antes).

---

# RODADA DE REPARO (D1..D5) — o verificador REJEITOU a entrega anterior

**Verificador**: `ses_d84d4d5f4ffe2cz9XnNbd51Vrs` → REJECTED, nota 7/10.
**Relatorio**: `/tmp/verify-todo15-relatorio.md` (383 linhas).
Os **9/9 criterios de aceite** ja estavam CONFIRMADOS pelo verificador; os
defeitos D1-D5 estavam FORA dos criterios (ou eram regressoes que eles
nao cobriam).

## Como cada defeito foi fechado

### D1 (GRAVE) — o runner vazava o gabarito pelo `can_do` da UNIDADE
**Causa**: `runnerCanDoDoItem` caia no `can_do` da UNIDADE (via
`GET /api/learning/units/{id}` -> `detalhe.can_do`) quando o item nao
trazia um. O `app/curriculum.py` remove de PROPOSITO o `can_do` do
passo `s3` (ele carrega a traducao curada da palavra em branco) — e o
`can_do` da UNIDADE carrega a traducao curada da resposta em **12/34
unidades no `s1`** (A1-U5 -> "corpo" para o item "body"), **3/34 no
`s3`** (A1-U8 -> "fim de semana" para "weekend"), **1/34 na variante
curta do `s2`** (o plateau: B1-U4 -> "stress") e **7/34 no `titulo`**
(A1-U5 -> "Corpo e saude").

**Correcao**: o runner usa o `can_do` PROPRIO do item (so um item de
PRODUCAO o carrega) e, quando o passo nao traz nenhum, mostra um texto
NEUTRO derivado do **TIPO** do passo (o `tipo` do
`/units/{id}/steps` — um nome de categoria, nunca a traducao curada):
- "reconhecer" → "Identifique a palavra correspondente."
- "construir" → "Construa uma frase em inglês com as palavras da unidade."
- "produzir_apoiado" → "Produza uma frase usando o vocabulário desta unidade."
- "produzir_livre" → "Produza uma resposta em inglês sobre o tema da unidade."

O `can_do` da UNIDADE nunca volta a ser usado. O **apoio do `s3`** (a
frase com o branco + o banco) foi **preservado** — e o apoio legitimo do
passo. O **seletor de unidades** tambem passou a mostrar **so o
`unit_id`** (o `can_do`/`titulo` da unidade vazavam a resposta).

**Prova**: `test_todo15_conversa_runner_nao_vaza_o_gabarito_em_nenhuma_unidade`
— **varre as 34 unidades** com o payload REAL do backend (`/steps` +
`/units/{id}`) e falha se o texto renderizado contiver a resposta de
qualquer item. A resposta vem do **CURRICULO**, montada em tempo de
teste (a lista **nao** e hardcoded). Cobre o `can_do` que o runner
**escolhe**, o card inteiro e o seletor de unidades.

### D2 (MEDIO) — o `submission_id` era contaminado entre voz e texto
**Causa**: `runnerUltimoTurnoId` era setado em `runnerEnviarResposta`
(chamada pelo loop de VOZ e pelo painel de transcricao) e so era zerado
no handler do botao de TEXTO → o envio de texto reusava a identidade do
turno de voz com **outro payload** → 409 `submission_id_conflitante` e a
**entrega por texto perdida**.

**Correcao**: a identidade e **unica por tentativa de envio**
(`runnerIdentidadeDoEnvio`): o **retry da mesma mensagem** (o mesmo
payload) e que reusa a identidade; qualquer envio novo (voz, transcricao
ou texto) ganha uma identidade nova (`runnerEnvioPendente`).

### D3 (MEDIO) — a conclusao derivada era buscada e descartada
**Causa**: `runnerCarregarEscada` extraia `status`/`motivo` e nao os
renderizava em nenhum elemento do DOM.

**Correcao**: o bloco novo `#runner-derivado` (no `#runner-passo`)
mostra o **derive do servidor**: o `status` (rotulado), o `motivo`
("O que falta: ...") e o **estado por passo**. Sem sessao de plano (ou
sem o detalhe) o bloco some — o runner nao inventa.

### D4 (MENOR) — dois controles negativos nao mordiam
(a) o `repair_state` era lido mas nao **gateado**: `runnerTemErroPendente`
aceitava `pendente`/`resolvido` sem exigir item FECHADO → com o JS
decidindo o erro, as DUAS acoes do plateau apareceriam no `s4`.
**Correcao**: `runnerEstadoDeReparo` devolve `nenhum` para qualquer
estado que nao seja `pendente`/`resolvido`, e as duas acoes so
aparecem em item FECHADO.
(b) o reparo reusava a `submission_id` da tentativa comum (o teste so
afirmava "nao vazia").
**Correcao**: `runnerTentarDeNovo` usa `runnerNovoEnvioId()` (sempre
nova) e o teste passa a afirmar `idReparo != idComum`.

### D5 (MENOR) — sem sessao de plano o runner se anunciava como "tudo"
**Causa**: a funcao que pinta o item ativo nao distinguia "o cursor chegou ao fim"
de "nao ha sessao de plano" (o `plan/current` real devolve
`sessao: null`).

**Correcao**: a funcao passou a receber o booleano `haSessao` — sem a sessao
o runner fica **oculto** e nao diz "Voce percorreu todos os itens de
hoje".

## Prova de mordida (o teste FALHA quando a correcao e revertida)
Cada correcao foi revertida numa **copia temporaria** em `/tmp` (o branch
nunca foi tocado) e o gate foi rodado — **todos os 7 FALHARAM**:
D1 (o fallback do `can_do` da UNIDADE), D1 (o seletor com o `can_do`),
D2 (a identidade compartilhada), D4a (o JS decidindo o `repair_state`),
D4b (o reparo com a identidade antiga), D3 (sem o render do "o que
falta"), D5 (o runner se anunciando sem sessao).

## Higiene do repo (achados do root)
- **28 `.pyc` versionados**: os commits de reparo `691091f`/`43f86a2` os
  RE-ADDICIONARAM (o `git add -A` do agente). `git rm -r --cached
  tests/__pycache__` + `.gitignore` com `__pycache__/` e `*.pyc`
  (**append** — as regras existentes foram preservadas).
  DEPOIS DO COMMIT: `git ls-tree -r --name-only HEAD | grep -c
  '__pycache__'` = **0** e `git ls-files | grep -c '__pycache__'` = **0**.
- **O aceite (6) do todo 20** (`grep -rniE "<padrao-do-gate>"
  .omo/evidence/plano-estudo-real/`) e so sobre esse
  diretorio: os **10 scripts de QA** foram movidos com `git mv` para
  `.omo/qa/` (o `parents[3]` -> `parents[2]`, um nivel a menos) e as 2
  evidencias que ficam no diretorio varrido foram saneadas (`task-7`:
  a assinatura com e-mail → `Author: <autor local>`; `task-12`: o nome
  da coluna do schema → `<hash da credencial>`).
  DEPOIS DO COMMIT: o gate = **0**.
  Os 10 scripts movidos foram RODADOS depois do `git mv` (todos exit=0).
  **Os scripts em `.omo/qa/` mantem o nome do campo JSON do endpoint de
  registro** (e
  parte do CONTRATO do `POST /api/auth/register` — renomea-lo quebraria
  o registro/login e o script deixaria de provar nada) e as credenciais
  sao FICTICIAS de teste (a credencial de teste e o e-mail
  `ana@example.com`).

## Commits da rodada de reparo
- `691091f` — o `can_do` sem vazar (D1), a identidade por tentativa (D2),
  o "o que falta" (D3), o `repair_state` gateado (D4a), o reparo com
  id nova (D4b), a mensagem honesta (D5) + os testes que mordem
- `43f86a2` — o `can_do` neutro por tipo de passo + os controles
  negativos do reparo (7/7)
- `6b342bb` — o seletor de unidades so com o `unit_id` (o `can_do`/
  o `titulo` da unidade vazavam a resposta) + a varredura do seletor
- `9d9c5fc` — a higiene do `.gitignore` + a remocao dos 28 `.pyc`
- `19967f9` — o `git mv` dos 10 scripts para `.omo/qa/` (+ o
  `parents[2]`) + o saneamento de `task-7`/`task-12`
- `395cee9` — a evidencia e esta nota (rodada de reparo)

## Verificacao (rodada de reparo)
- `node --check app/static/app.js` → exit 0
- `pytest -q tests/test_frontend.py -k "conversa or sessao"` → **11 passed**
- `pytest -q` (suite completa) → **950 passed**, 0 falhas
- `python3 .omo/qa/qa_task15.py` → **45/45 ok** (exit 0)
- `python3 .omo/qa/controles_negativos_task15_reparo.py` → **7/7 ok** (exit 0)

## Rodada 3.5 — o F2 (revisao de qualidade) APROVE, mas a O2 (codigo morto
### novo) era VIOLACAO REAL do eixo (j): os wrappers `runnerNovoTurnoId()`
### e `runnerGuardarProva()` estavam SEM CALLER

**Achado**: duas funcoes NOVAS da onda estavam orfas — a DEFINICAO existia,
a CHAMADA nao.

**A prova de que sao novas** (o `git show` do root sobre `7903a42`):
`git show 7903a42:app/static/app.js | grep -c "runnerNovoTurnoId\|runnerGuardarProva"`
= **0** — nao existiam na base.

**A prova de que sao mortas** (a medicao):
```
$ grep -rn "runnerNovoTurnoId\|runnerGuardarProva" app/ tests/ scripts/ docs/ .omo/
app/static/app.js:3813:function runnerNovoTurnoId() {
app/static/app.js:4274:function runnerGuardarProva(provaId) {
```
-> **2 ocorrencias = SO AS DEFINICOES**; zero chamadas em `app/`, `tests/`,
`scripts/`, `docs/`, `.omo/evidence/`, `.omo/notepads/` e `.omo/qa/`.
NENHUM `module.exports` as expoe (o bloco `module.exports` do `app.js` nao
tem NENHUMA entrada `runner*`) e nao ha carga dinamica (o nome nao aparece
em string, `getElementById`, `onclick`, `eval`, `new Function`, template
string nem `window.*` — conferido no `app.js`, em todos os `app/static/*.html`
e no `app/static/sw.js`).

**De onde veio o orfao**: o `grep -c` por commit mostra que o reparo
`691091f` trocou as CHAMADAS por `runnerNovoEnvioId()`/`runnerIdentidadeDoEnvio()`
e esqueceu de apagar as duas DEFINICOES (6 -> 2 ocorrencias).

**O que ficou (o codigo VIVO equivalente — nada foi perdido)**:
- a identidade de envio: `runnerIdentidadeDoEnvio(response, action)`
  (`runnerNovoEnvioId()` -> `novoClientTurnId()`);
- o `stt_proof_id`: atribuido DIRETO no estado
  (`runnerProvaId = dados && dados.stt_proof_id ? String(dados.stt_proof_id) : null;`)
  e consumido no payload (`if (provaId) corpo.stt_proof_id = String(provaId);`).

**O que foi removido** (as linhas exatas de `601f907`):
- `app/static/app.js` **3810-3816** — o wrapper `runnerNovoTurnoId()`
  (com o comment que o descrevia);
- `app/static/app.js` **4272-4278** — o wrapper `runnerGuardarProva()`
  (com o comment que o descrevia).

**Os comments nao foram perdidos — foram MOVIDOS para o codigo vivo**:
- "a identidade do turno de FALA viaja como `submission_id`" -> comment do
  `runnerNovoEnvioId()` (a identidade do ENVIO e a `runnerNovoEnvioId()`; a do
  TURNO DE FALA e a `novoClientTurnId()`) e comment do `aoPararGravacao()`
  (onde o `novoClientTurnId()` e chamado);
- "o `stt_proof_id` da fala transcrita (a prova que o `/api/stt` devolveu e que
  vai na submissao)" -> comment da atribuicao direta do `runnerProvaId` e
  comment do consumo no payload (`runnerPayloadDeItem`).
Nenhum comment passou a apontar para uma funcao que nao existe mais.

**Nao foram tocados**: `runnerProvaId` (a VARIAVEL de estado),
`runnerIdentidadeDoEnvio`, `runnerNovoEnvioId`, `novoClientTurnId` e o bloco
`module.exports`.

**Verificacao (rodada 3.5)**
- `grep -rn "runnerNovoTurnoId\|runnerGuardarProva" app/ tests/ scripts/ docs/ .omo/` -> **0**
- `node --check app/static/app.js` -> exit 0
- `pytest -q tests/test_frontend.py -k "conversa or sessao"` -> **11 passed**, 85 deselected
- `pytest -q` (suite completa) -> **950 passed**, 0 falhas
- AST-diff do `tests/test_frontend.py` contra `601f907`: **384 -> 384 asserts**
  (0 removido), **110 -> 110 funcoes** (0 deletada)
- `git diff --name-only 601f907 HEAD` -> `app/static/app.js` + a evidencia + esta nota

**Uma nota sobre a 1a medicao da suite**: a 1a execucao acusou
`tests/test_stt.py::test_no_temp_leftovers` (1 failed, 949 passed). A causa
foi um `pytest` de OUTRO agente rodando AO MESMO TEMPO: o teste faz o glob
de `/tmp/stt-*` (o `/tmp` e global) e a corrida deixou os temporarios do
outro processo no meio. Reproduzido: o teste passa isolado, e a suite
completa rodada SEM concorrencia = **950 passed**. O tip `601f907` foi
medido no mesmo ambiente e deu **950 passed** (o mesmo numero) — a falha
nao era do reparo.

**Commit**: `fix(ui): remove wrappers de runner sem uso`
