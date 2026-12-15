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
