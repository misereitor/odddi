# todo 17 — `/progresso`: métricas honestas, a11y e acentos — CONCLUÍDO

Branch: `feature/w3-todo17` (base `16a7a03`) · Worktree: `/opt/odddi-wt/w3-todo17`

## O que foi implementado

### (a) Métricas honestas nos agregados (`app/db.py`)

| chave | antes | depois |
|---|---|---|
| `frases_revisadas` | `COUNT(attempts)` (contava o autodeclarado) | **itens `verificada` AVALIADOS** (o reparo `repair_of` não conta) — a CHAVE sobrevive, o NÚMERO mudou |
| `unidades_concluidas` | `COUNT(DISTINCT unit_id) WHERE total>0 AND acertos>=total` (contava qualquer nível e a linha legada) | **unidades `dominada` pelo derive** (`app.scoring.unit_mastery`), agrupadas por nível em `unidades_por_nivel` |
| `vocab_dominio` | `repetitions >= 3` (contava o auto-relato) | `repetitions >= 3` **excluindo `review_source='auto'`** — o `'revisado'` e o `NULL` (legado) contam |
| `streak_dias` | só `messages.criado_em` | **dias de ESTUDO** (mensagem OU sessão de plano iniciada) |
| `dias_estudo` | (não existia) | total de dias distintos com atividade |

Helpers novos em `app/db.py`: `_progress_itens_verificados`, `_progress_vocab_dominio`,
`_progress_dias_de_estudo`, `_progress_unidades_dominadas` (+ `_progress_streak` reescrito).

### (b) Métricas honestas novas (`GET /api/progress`, `app/learning.py`)

- `acerto` (taxa) + `acerto_n` + `acerto_acertos` — `None` quando `n < 3` (**nunca 0**).
- `retencao_7d` + `retencao_7d_n` + `retencao_7d_respondidas` — `None` quando a coorte é pequena.
- `dias_estudo`, `unidades_por_nivel`.
- Reuso (nada reimplementado): `scoring.evidence_rate`, `scoring.retention_7d`,
  `scoring.unit_mastery`, `scoring._item_avaliado`, `scoring._acerto_estrito`,
  `level.estimate_band`, `level.MOTIVO_PAUSA_MANUAL`, `_perfil_de_faixa`.

### (c) Nível

`nivel_source`, `nivel_reason`, `nivel_support_adjustment`, `nivel_confidence`,
`placement_taken_at`. O `reason` com `source='manual'` nomeia o ajuste manual
(`level.MOTIVO_PAUSA_MANUAL`). `placement_taken_at` continua significando
"completou o teste" (o ajuste manual **não** o mexe).

### (d) a11y

- `.status-bloqueada`: `#8a97a8` (2.97:1) → `#5c6a7d` (**5.51:1** sobre o branco do card).
- Os 6 botões de nota do SRS ganham `aria-label` ("Nota 0 — não lembrei" … "Nota 5 — fácil, lembrei").

### (e) Acentos

- `traduzirDetalhe()` / `chaveDeTraducao()` no `app/static/app.js`: o `detail`
  cru ("Not authenticated", "Nao autenticado", "Sessao expirada") vira pt-BR
  ("Você precisa entrar na sua conta para ver isto.").
- `app/static/progresso.html` já declarava `lang="pt-BR"`; **os outros 7 HTMLs
  também** (conferido por script — nada a fazer).

### (f) Hashes

`abrirPainelDoHash()` (novo) — `#placement`/`#revisao`/`#pratica` no boot **e**
no `hashchange` (o link "Revisar palavras" da home cai direto no SRS mesmo
com o aluno já no `/plano`). O `scrollIntoView` leva ao painel.

### (g)

Os 8 `data-campo` de `#progresso-lista` (`plano.html:129-142`) são preenchidos
pelo novo payload; o `/progresso` tem 15 (os 8 + 7 novos honestos).

## Decisões de conflito com o briefing (com justificativa)

1. **`app/db.py` importa `app/scoring` de forma TARDIA (dentro da função).**
   `app/scoring.py` importa `app.db` no topo — um import no topo do `db.py`
   seria circular. O import dentro de `_progress_unidades_dominadas` é
   executado em runtime, quando os dois módulos já estão carregados, e o
   derive fica em UM lugar só (`scoring.unit_mastery`).
   Alternativa considered: fazer a rota (`app/learning.py`) montar o mapa —
   rejeitada porque o `db.get_progress` é usado direto por testes e por
   `tests/test_srs_seeding.py:456`; o helper do `db` mantem o contrato.

2. **O `aria-label` dos 6 botões de nota foi aplicado pelo JS, não pelo HTML.**
   `app/static/plano.html` está FORA do escopo de edição do todo 17. Em vez
   de deixar a pendência, o `app/static/app.js` aplica o `aria-label` no boot
   (`rotularBotoesDeNota()`), o que entrega o resultado no runtime — provado
   pelo Playwright (os 6 `aria-label` presentes) e por um teste pytest.
   A pendência (mover o atributo para o HTML) está registrada na evidência.

3. **O `detail` cru do servidor NÃO foi alterado.** `app/auth.py:178` continua
   devolvendo "Nao autenticado" (`app/auth.py` está fora do escopo). O
   briefing mandou interceptar **no cliente** — foi o que foi feito.

4. **A tradução do `detail` não come o detalhe técnico do 422.** O mapa tem
   dois grupos: `DETALHES_EXATOS` (casamento inteiro) e
   `DETALHES_POR_PREFIXO` (só mensagens de autenticação, que podem vir com
   sufixo). O 422 do FastAPI ("Input should be less than or equal to 5")
   continua legível como o servidor escreveu — o teste existente do `detail`
   lista (todo 13, `tests/test_frontend.py:1303`) fixa esse texto.

5. **`streak_dias` passou a contar a sessão iniciada.** Consequência direta da
   semântica nova ("dia de estudo"): `tests/test_learning.py` (o `streak_dias == 0`
   da Bia, que só tinha uma sessão) foi para `== 1`. Declarado aqui porque é
   uma mudança de assert fora da lista dos 6 do briefing.

## Asserts trocados (autorizados pelo briefing)

| arquivo:linha | antes | depois |
|---|---|---|
| `tests/test_redesign3.py:356` | `p["frases_revisadas"] == 0` | `== 0` (mesmo valor, **comentário novo**: agora são itens verificados) |
| `tests/test_redesign3.py:362` | `p["frases_revisadas"] == 1` | `== 0` (o autodeclarado é `desconhecida`) |
| `tests/test_redesign3.py:471` | `data-campo="frases_revisadas"` | `data-campo="itens_verificados"` |
| `tests/test_redesign3.py:508` | `pickProgress({frases_revisadas: 5})` | `pickProgress({itens_verificados: 5})` + asserts das DUAS chaves |
| `tests/test_redesign3.py:510` | `p.frases_revisadas == 5` | `p.itens_verificados == 5` **e** `p.frases_revisadas == 5` (+ o caso legado) |
| `tests/test_learning.py:241` | `unidades_concluidas == 1` | `== 0` (+ `unidades_por_nivel == {}`) |

**Todos no mesmo commit** (`a751641`) da mudança do agregado — o gate de
commit exige suíte verde em cada todo.

### Testes NOVOS (todos casam com `-k "progresso or metricas"`)

`tests/test_frontend.py` (8): rotulos honestos no HTML · o `/plano` mantém o
campo legado · acerto "—" sem evidência · dominadas por nível · 401 em pt-BR ·
contraste calculado por script · hashes · `lang="pt-BR"` em todos os HTMLs ·
`aria-label` dos 6 botões.

`tests/test_learning.py` (7): itens verificados só com evidência `verificada` ·
dominadas agrupadas por nível (bate com o derive do banco) · `vocab_dominio`
só no canal verificado · acerto com denominador e `null` · nível com origem e
motivo · streak de dia de estudo · `vocab_due`.

## Verificação

- `node --check app/static/app.js` → exit 0
- `python3 -m pytest -q tests/test_frontend.py -k "progresso or metricas"` → **12 passed**, 54 deselected
- `python3 -m pytest -q tests/test_frontend.py tests/test_learning.py tests/test_redesign3.py -k "progresso or metricas"` → **20 passed**, 100 deselected
- `python3 -m pytest -q` (suíte completa) → **927 passed** (base tinha 911; +16 novos)
- QA Playwright 390x844 (`.omo/evidence/plano-estudo-real/qa_task17.py`) → **32/32 verificações OK**
- Evidência: `.omo/evidence/plano-estudo-real/task-17-plano-estudo-real.txt`

## Commits

- `a751641` — `feat(ui): métricas honestas, a11y e acentos no progresso` (agregados + asserts + frontend + CSS)
- `9e8f1e0` — `feat(ui): métricas honestas, a11y e acentos no progresso` (testes novos + QA Playwright)

Nenhum `git reset --amend` / reescrita de commit anterior.

## Cleanup

- QA rodou com `DB_PATH` temporário (`/tmp/qa-task17-*/qa.db`), removido no fim.
- Nenhum container/porta de produção tocado (só porta efimera do uvicorn na QA).
- O Ollama real nunca foi chamado (mock LLM `tests/mock_llm_server.py`).
- Nenhum dado real de aluno em log/fixture/evidência (só `ana@qa.local` /
  `bia@qa.local`, gerados no QA).

---

# RETRY do todo 17 — correção de D1, D2 e D4 (veredito 8,5/10)

O verificador independente confirmou a entrega anterior (`3586116`) com
**8,5/10**: nenhum defeito bloqueante, mas **5 ressalvas** (D1..D5) que
são defeitos reais de contrato. Este retry corrige **D1, D2 e D4**;
**D3 e D5** ficam registrados como pendência rastreável.

Relatório do verificador: `/tmp/verify-todo17-relatorio.md` (44 KB).

## D1 — a documentação mentia (docstring × código)

**Escolha: opção (b) — alinhar a DOCUMENTAÇÃO ao CÓDIGO.**

O código (`app/db.py`) conta **qualquer** linha de `learning_sessions`
(filtro só pelo `user_id`); o docstring prometia "sessão de plano
iniciada (`learning_sessions` com `plan_date`/`plan_id`)".

**Justificativa:**
1. O briefing (a5) diz que a semântica é documentada como **"dias com
   atividade"** — que é exatamente o que o código faz.
2. A opção (a) (filtrar por `plan_id`) **mudaria o comportamento** e
   quebraria o `tests/test_learning.py:257` (`streak_dias == 1`, já
   atualizado pelo executor anterior com base na semântica atual). O
   briefing não pede essa mudança.
3. O efeito prático de (a) seria nulo (toda sessão de conversa real nasce
   com ≥1 mensagem, que já contaria o dia).
4. O root preferiu (b).

**O que mudou** (só documentação, **zero** mudança de comportamento):
- `app/db.py` `_progress_streak` — o docstring agora diz "houve mensagem
  do aluno OU **qualquer sessão de aprendizado** gravada em
  `learning_sessions` (a sessão de plano do dia e também as sessões de
  conversa; o filtro é o `user_id`, e a sessão não precisa ser a de
  plano)".
- `app/db.py` `_progress_dias_de_estudo` — o mesmo.
- `app/db.py` `get_progress` (docstring do payload) — o mesmo.
- `app/static/progresso.html` ("Como calculamos") — "mandou uma mensagem
  ou abriu uma sessão de estudo" (antes: "conversa ou sessão de plano").

**Conferência:** `plan_id`/`plan_date` não aparecem mais em nenhum
docstring ligado ao progresso. As menções restantes em `app/db.py`
(`:1815-1837`) são dos helpers de sessão de **plano**
(`get_session_de_plano`), que realmente filtram por `plan_id IS NOT
NULL` — ali a documentação já era verdadeira.

**Teste que morde:** `tests/test_learning.py::test_progresso_metricas_docstring_do_streak_diz_a_realidade`
— exige que nenhum docstring prometa `plan_id` **e** fixa o
comportamento (uma sessão de conversa conta).

## D2 — o `support_adjustment` (plateau) não aparecia na tela

**O que mudou:**
- `app/static/app.js`: nova função **`textoDoAjusteDeApoio(ajuste)`** —
  traduz o `support_adjustment` (`{support_level, acoes[], plateau,
  feature_alvo, motivo}`) em pt-BR:
  - `"apoio: apoio médio"` (rotulos: `apoio médio` / `apoio alto` /
    `sem apoio extra`);
  - `"em plateau (sem ganho na feature-alvo)"` + o motivo, quando
    `plateau` é verdadeiro;
  - `"o plano de hoje aplica: aumentar apoio"` (os `rotulo`s das ações).
  - **Sem ajuste** (`null`/`{}`/sem ações) → `"sem ajuste de apoio"` —
    estado **neutro legível**, nunca `undefined`/`null`/`Erro`/
    `[object Object]`.
- `app/static/app.js` `renderProgresso`: o objeto `valores` ganhou a
  chave **`nivel_apoio`** (o RENDER só escreve quando a chave existe).
- `app/static/progresso.html`: novo
  `<dt>Ajuste de apoio no plano</dt><dd data-campo="nivel_apoio">` +
  uma linha nova em "Como calculamos".
- `app/static/plano.html` **NÃO** foi tocado (fora do escopo) — a
  correção é no `/progresso`.

**Testes que mordem:**
- `tests/test_frontend.py::test_progresso_metricas_ajuste_de_apoio_do_plateau_e_visivel`
  (presença do `data-campo` + da chave no RENDER);
- `tests/test_frontend.py::test_progresso_metricas_ajuste_de_apoio_texto_legivel_e_neutro`
  (conteúdo + estado neutro sem ajuste).
- QA Playwright: `"apoio: apoio médio · o plano de hoje aplica: aumentar apoio"`
  no DOM real (390x844).

## D4 — os `aria-label` das notas 1 e 2 contradiziam o SM-2

**Semântica real lida no código** (`app/db.py:review_vocab` e
`app/scoring.py:_sm2` — as mesmas regras nos dois caminhos), medida
empiricamente no motor:

| grade | repetitions | interval_days | due_at |
|---|---|---|---|
| 0 | 0 | 0 | **== agora** (volta HOJE) |
| 1 | 0 | 0 | **== agora** (volta HOJE) |
| 2 | 0 | 0 | **== agora** (volta HOJE) |
| 3 | 1 | 1 | agora + 1 dia |
| 4 | 1 | 1 | agora + 1 dia |
| 5 | 1 | 1 | agora + 1 dia |

`grade <= 2` é **ERRO**: `repetitions=0`, `interval_days=0`,
`due_at = agora` — a palavra **volta hoje**. "quase lembrei" seria uma
leitura de **sucesso** que o motor não faz.

**Rótulos finais** (`app/static/app.js`, `ROTULOS_NOTA_SRS`):
```
"0": "Nota 0 — não lembrei, a palavra volta hoje"
"1": "Nota 1 — não lembrei, a palavra volta hoje"
"2": "Nota 2 — não lembrei, a palavra volta hoje"
"3": "Nota 3 — quase lembrei, a palavra volta depois"
"4": "Nota 4 — lembrei, a palavra volta depois"
"5": "Nota 5 — fácil, a palavra volta depois"
```
A estratégia de aplicação **em runtime** foi mantida
(`rotularBotoesDeNota()` no boot — o `plano.html` está fora do escopo).

**Testes que mordem:**
- `tests/test_frontend.py::test_progresso_metricas_rotulos_do_srs_sao_fieis_ao_sm2`
  (node: conteúdo + as notas 0/1/2 dizem "hoje" e **nunca** "quase");
- `tests/test_frontend.py::test_progresso_metricas_rotulos_do_srs_batem_com_o_sm2_do_backend`
  (**cross-check com o SM-2 REAL do backend** — se o motor mudar o
  corte, o teste fica vermelho);
- `tests/test_frontend.py::test_progresso_metricas_aria_label_aplicado_aos_6_botoes_no_dom`
  (DOM falso: o `aria-label` é aplicado aos **6** botões, idempotente).

## D5 — fechado PARCIALMENTE (de propósito)

As 4 lacunas de granularidade do verificador (M18, M21, M28, M29) — que
NÃO mordiam — foram fechadas, porque são melhorias de cobertura sem
impacto de comportamento:
- **M18**: o `<dt>` de cada `data-campo` é asserido pelo **texto exato**
  (`test_progresso_metricas_rotulos_honestos_no_html`);
- **M21/M28**: o `aria-label` é asserido pelo **conteúdo** e pela
  **aplicação no DOM** dos 6 botões;
- **M29**: o rótulo é cross-checado contra o **SM-2 real**.

As 4 mutações correspondentes agora mordem (controle negativo (iv)(v)(vi)(vii)).

**O que fica de D5**: o `reason` do `PATCH` persistido (M22/M26) — é uma
regressão do **todo 9** (o `/api/learning/level/insights` se comporta
igual), não do todo 17.

## D3 — registrado como pendência (NÃO implementado)

`app/static/plano.html:136` → `<dt>Unidades concluídas</dt>` e
`app/static/plano.html:138` → `<dt>Frases revisadas</dt>`. O `/plano`
está **fora do escopo de edição** do todo 17 (e do retry — MUST NOT).
O **número** que eles exibem já é o honesto (o `pickProgress` mapeia os
dois nomes e o RENDER escreve as duas chaves — o `/plano` não fica em
"Carregando...", verificado por Playwright), mas o **rótulo** continua
legacy.
**Destino:** `app/static/plano.html` — dono natural: o todo que tiver o
`/plano` no escopo (todo 14).

## Commits do retry

| hash | conteúdo |
|---|---|
| `4dd5353` | D1 (docstrings) + D2 (render do ajuste) + D4 (rótulos) + 4 testes novos |
| `fe985b7` | QA Playwright com as checagens D2/D4 novas (+6) |
| `5c6651f` | fecha as lacunas de granularidade do D5 (M18/M21/M28/M29) |

**Nenhum `git reset --amend`** — os 3 commits do retry são **aditivos**
sobre `3586116`.

## Verificação do retry

- `node --check app/static/app.js` → exit 0
- `python3 -m pytest -q tests/test_frontend.py -k "progresso or metricas"` → **17 passed**, 54 deselected (era 12)
- `python3 -m pytest -q tests/test_frontend.py tests/test_learning.py tests/test_redesign3.py -k "progresso or metricas"` → **25 passed**, 100 deselected (era 20)
- `python3 -m pytest -q` (suíte completa) → **933 passed** (era 927; +6 novos)
- QA Playwright 390x844 → **38/38** verificações OK (era 32/32; +6 novas)
- **Controles negativos: 7/7 mordem** (i) D2 sem o ajuste no render,
  (ii) D4 nota 2 "quase lembrei", (iii) D1 docstring prometendo
  `plan_id`, (iv) M18 `<dt>` trocado, (v) M21 `aria-label` só no botão 0,
  (vi) M28 rótulo da nota 5 vazio, (vii) M29 rótulo da nota 0 trocado —
  **todas em cópia temporária**, nunca no branch
- AST-diff contra `3586116`: **0 assert removido, 0 teste deletado**
- Contraste `.status-bloqueada` = **5.51:1** (inalterado; o retry não
  tocou em `app/static/style.css`)
- Escopo: **nenhum arquivo proibido tocado** (`app/auth.py`,
  `app/static/plano.html`, `app/static/index.html`,
  `app/static/conversa.html`, `app/static/sw.js`, `app/curriculum.json`,
  `scripts/`, `compose.yaml`, `Dockerfile`, `requirements.txt`, `.env`,
  `docs/` — todos intocados)

## Cleanup

- As 7 cópias temporárias dos controles negativos
  (`/tmp/opencode/negctl17/`) foram removidas no fim.
- O QA rodou com `DB_PATH` temporário (`/tmp/qa-task17-*/qa.db`),
  removido no fim; porta efimera do uvicorn.
- Nenhum container/porta de produção tocado; o Ollama real nunca foi
  chamado (mock `tests/mock_llm_server.py`).
- Nenhum dado real de aluno em log/fixture/evidência.

## Evidência

`.omo/evidence/plano-estudo-real/task-17-plano-estudo-real.txt` —
**append** com o veredito, o D1/D2/D4, os comandos e saídas, os 7
controles negativos, o contraste e o `git diff --stat`.
