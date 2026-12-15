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
  - `runnerDesenharItem()` — desenha o passo ativo: o `can_do`, o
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
