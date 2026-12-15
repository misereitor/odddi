# todo 16 — UI do ladder de reparo e cartão de correção tolerante — CONCLUÍDO

## O que foi implementado

### `app/static/app.js` (o grosso)
- **Bloco novo "todo 16"** (antes do `cartaoCorrecao`):
  - `DEGRAUS_LADDER` = os 4 degraus na ordem (`recast` → `clarification_request`
    → `metalinguistic_clue` → `explicit`), `ROTULOS_DEGRAU` (pt-BR) e
    `ACOES_DEGRAU` (o "o que fazer a seguir" de cada degrau).
  - `FAMILIAS_PT` — as 6 famílias de `app/errors.py` em pt-BR.
  - `normalizaRung` / `rotuloDegrau` / `acaoDoDegrau` / `proximoDegrau`.
  - `degrauDoServidor(planCurrent)` e `estadoDeReparoDoServidor(planCurrent)` —
    leem **só** o `item_ativo.rung` / `item_ativo.repair_state` do
    `GET /api/learning/plan/current` (todo 7 (g)). **O `correction.rung_achieved`
    do LLM nunca é lido** (regra 11: o LLM não tem autoridade sobre degrau).
  - `aplicarEstadoLadder` / `renderizarLadder` / `atualizarEstadoLadder` —
    desenham o painel do ladder (4 degraus + o atual marcado com
    `aria-current="step"`).
  - `ativaFamiliaDaSessao` — **uma família por sessão**: a primeira ativada não é
    substituída por outra.
  - `normalizaCorrecao` / `explicacaoFallbackDaCorrecao` — a correção
    **tolerante**: `corrected` sem `explanation_pt` vira uma explicação de
    fallback **em pt-BR** (derivada da família ativa da sessão), nunca JSON cru,
    nunca `"{}"`/`"null"`/`"undefined"`/`"[object Object]"`.
  - `intervencoesDoTurno` — coleta as correções do turno.
  - `deveMostrarOriginal` — no turno **por voz** o original (a transcrição) **não**
    entra no cartão (a transcrição já está na bolha do aluno → não duplica nem
    vaza no DOM).
- **`cartaoCorrecao` reescrito**: o cartão agora é **ensinável** —
  `Você escreveu: "…"` (original), `Assim em inglês: "…"` (corrigido),
  `Por quê: <razão pt-BR>`, `O que fazer agora: <ação> Se ainda não sair, o
  próximo passo é: <rótulo do próximo degrau>`. Mais o degrau em uso
  (`Nível do reparo agora: <rótulo>`), os botões de áudio (EN/PT), o
  `Ouvir e repetir` e o **reparo como sugestão** (`Usar esta sugestão` /
  `Tentar de novo`, com `data-reparo`).
- **Uma intervenção por turno**: `intervencaoExibidaNoTurno` (reiniciado em
  `renderizarTurno`); o segundo erro do mesmo turno **não** gera uma segunda
  intervenção e **não** bloqueia a conversa (a bolha da tutora é sempre
  renderizada).
- `cartaoPalavrasNovas` — as `new_vocab` foram para um cartão próprio (antes
  ficavam dentro do cartão de correção).
- `renderizarHistorico` usa o **mesmo** cartão tolerante (uma correção antiga
  sem `explanation_pt` continua legível em pt-BR).
- O `origem` do turno (`"text"`/`"voice"`) chega ao `renderizarTurno`.
- `resetarEstadoLadder()` ao trocar de sessão / iniciar conversa nova (uma
  família por sessão).

### `app/static/conversa.html`
- Novo `<section id="ladder-painel">` **antes** do `#chat-messages`: o título
  "Nível do reparo", o `#ladder-estado` (o degrau atual, em pt-BR) e o
  `#ladder-degraus` (a `<ol>` com os 4 degraus).

### `app/static/style.css`
- Estilos do `.cartao-correcao` (original/corrigido/razão/próximo, o bloco de
  reparo) e do painel do ladder (`.ladder-degraus`, `.ladder-degrau`,
  `.degrau-atual`, `.ladder-numero`).

## Conflitos com o briefing e decisões

1. **`correction` como LISTA no payload** — o backend (`app/tutor.py`) devolve
   **um** objeto `correction`, nunca uma lista. Mas o briefing (c)/(d) fala em
   "2 erros no mesmo turno" e "2 famílias no mesmo turno". Decisão: a UI
   **aceita as duas formas** (`correction` como objeto OU lista, e o alias
   `corrections`) e aplica as regras (c)/(d) sobre a lista — assim o critério
   é testável **e** o backend atual (um `correction`) continua funcionando
   sem alteração. Nenhuma rota/backend foi tocada.
2. **O texto original no cartão (item (e)) x "nada duplicado" (item (g))** —
   estes dois itens colidem no turno por **voz**: a transcrição já está na
   bolha do aluno, então mostrá-la de novo no cartão duplicaria o dado.
   Decisão: no turno por **voz** o original **não** entra no cartão
   (`deveMostrarOriginal`); no turno por **texto** ele entra (é o conteúdo
   pedagógico do item (e) — "o original, o corrigido"). O item (g) fala
   explicitamente de **áudio/transcrição**, e é exatamente o caso do turno por
   voz que foi separado.
3. **O "original" do aluno quando o LLM não manda `original`** — o backend
   (`_correction_tolerante`) só preenche `original` quando o LLM mandou. A UI
   **não inventa** o original: usa o que veio. (O teste do item (e) usa um
   payload com `original`.)
4. **`explanation_pt` ausente** — o backend (todo 10) **já** preenche a
   explicação com o fallback da família ativa; a UI tem um fallback próprio
   (mesma fórmula, com a família da sessão) porque a UI não pode depender
   do backend para **renderizar** — é o que o briefing pede ("a UI renderiza a
   correção com a explicação de fallback vinda do servidor, em pt-BR, sem
   texto cru e sem JSON").
5. **O botão "Usar esta sugestão"** — o briefing (f) diz "o aluno pode aceitá-la
   ou tentar de novo" e "o degrau só avança com resultado observável, **não por
   clique**". O botão **preenche o campo de mensagem** com a frase sugerida (é
   a "aceitação" da sugestão) e **não** grava nada, **não** chama o backend e
   **não** move o degrau (o QA prova: o clique deixa o `rung` do servidor
   intacto). O degrau só muda quando o servidor avalia a tentativa de reparo
   (`repair: true` do todo 8) — o que o todo 16 **não** implementa (é o
   todo 15, o runner do passo).
6. **A UI não envia `repair: true`** — escopo do todo 15 (o runner do passo);
   o todo 16 só **lê** o degrau do servidor. Os testes de integração do todo 16
   exercitam o `repair: true` **pela API** (prova de que o degrau que a UI
   exibe é o do servidor).

## Asserts trocados nos testes existentes

**NENHUM.** Todos os 57 testes anteriores de `tests/test_frontend.py` seguem
verdes sem alteração (só foram adicionados os 12 novos). Nenhum outro arquivo
de teste foi tocado.

## Testes novos (13 — casam com o `-k "correcao or ladder"`)

| Teste | Prova |
|---|---|
| `test_ladder_correcao_tolerante_renderiza_explicacao_pt_br_sem_json_cru` | (a) `corrected` sem `explanation_pt` → cartão em pt-BR, sem `{`/`}`/`null`/`undefined`/`[object Object]`/`corrected`/`explanation_pt` |
| `test_ladder_correcao_com_explicacao_do_servidor_e_preservada` | (a) a explicação do servidor (todo 10) é preservada |
| `test_ladder_sem_correcao_a_conversa_segue_sem_cartao_e_sem_erro` | (6) sem `correction` → sem cartão, conversa segue, sem erro |
| `test_ladder_os_quatro_degraus_tem_rotulo_pt_br_e_o_atual_e_visivel` | (b) os 4 degraus com rótulo pt-BR (sem nome técnico), o atual marcado (`aria-current`) e visível no `#ladder-estado` |
| `test_ladder_uma_intervencao_por_turno_com_dois_erros` | (c) 2 erros → **1** intervenção; a conversa não bloqueia |
| `test_ladder_uma_familia_por_sessao_a_primeira_vence` | (d) 2 famílias → só a 1ª (a explicação usa a ativa) |
| `test_ladder_o_reparo_chega_como_sugestao_e_o_degrau_e_o_do_servidor` | (f) `aceitar` + `tentar-de-novo`; o degrau exibido é o **do servidor** (o `rung_achieved: 3` do LLM é ignorado) |
| `test_ladder_a_correcao_ensinavel_mostra_original_corrigido_razao_e_proximo` | (e) original + corrigido + razão + "o que fazer agora" (com o próximo degrau nomeado) |
| `test_ladder_a_transcricao_nao_vaza_nem_duplica_no_cartao_de_correcao` | (g) a transcrição não vaza no cartão nem duplica no DOM |
| `test_ladder_o_text_content_do_chat_nao_contem_chaves_internas` | (7) o `textContent` sem `corrected`/`explanation_pt`/`rung_achieved`/`original`/`reply_en`/`new_vocab`/`correction` |
| `test_ladder_no_fluxo_integrado_o_degrau_exibido_e_o_do_servidor` | (3b)/(3d) **fluxo integrado**: o reparo falho avança o `rung` do `plan/current` em 1; o **replay** não o move; o reparo válido zera |
| `test_ladder_o_degrau_do_servidor_ignora_a_sugestao_do_llm` | (3c) mock LLM sugerindo `rung_achieved: 3` → o valor **exibido** continua sendo o do servidor (1) |
| `test_ladder_o_cartao_mostra_o_degrau_vigente_do_servidor` | (b)/(f) o cartão carrega o degrau **vigente** (o `plan/current` é lido **antes** do render) |

O harness de DOM (`_LADDER_DOM_JS`) é um DOM mínimo em node que registra a
**árvore** (para o `textContent` do `#chat-messages` e para contar os cartões) —
o `app.js` roda de verdade (`require`), igual ao padrão dos outros testes de
frontend do repo.

## Commits (3, com a MESMA mensagem)

- `52e3a5d` — `feat(ui): ladder de reparo e cartao de correcao tolerante`
  (`app/static/app.js`, `app/static/conversa.html`, `app/static/style.css`,
  `tests/test_frontend.py`)
- `c5d9f0f` — `feat(ui): ladder de reparo e cartao de correcao tolerante`
  (`.omo/evidence/plano-estudo-real/qa_task16.py` +
  `.omo/evidence/plano-estudo-real/task-16-plano-estudo-real.txt`)
- `969737e` — `feat(ui): ladder de reparo e cartao de correcao tolerante`
  (`.omo/notepads/task16.md`)
- `b4d5a0c` → **commit final** `feat(ui): ladder de reparo e cartao de
  correcao tolerante` (o ajuste de ORDEM do degrau + o 13º teste + a
  evidência re-verificada).

Nenhum `git reset --amend` / reescrita de commit anterior.

## Ajuste de ordem (feito no 3º commit)

O `plan/current` é lido **ANTES** de desenhar o cartão (o `atualizarEstadoLadder`
veio para antes do `renderizarTurno` / `renderizarRespostaTutora` no chat de
texto, na voz contínua e na abertura). Sem isso, o cartão do turno mostraria o
degrau **antigo** (o lido no boot) em vez do vigente. O 13º teste
(`test_ladder_o_cartao_mostra_o_degrau_vigente_do_servidor`) trava essa ordem.

## Verificação

- `node --check app/static/app.js` → **exit 0** (sem saída)
- `python3 -m pytest -q tests/test_frontend.py -k "correcao or ladder"` →
  **13 passed**, 57 deselected (coleta = **13** ≥ 1)
- `python3 -m pytest -q tests/test_frontend.py` → **70 passed** (57 antigos + 13 novos)
- `python3 -m pytest -q` (suíte completa) → **924 passed**, 0 falhas
- QA Playwright 390×844 (`.omo/evidence/plano-estudo-real/qa_task16.py`) →
  **45/45 ok** (backend real em porta efemera + mock LLM + DB temporário)
- `git diff --stat 16a7a03..HEAD` → 7 arquivos, nada fora do escopo

## QA (Playwright 390×844) — o que foi provado

O ambiente **tem** playwright (host, fora da imagem — o `requirements.txt` não
ganhou dependência): `python3 -c "import playwright"` OK, chromium 148.0.7778.96.

1. **AC(2)**: o payload `{"reply_en":"I went yesterday.","correction":{"corrected":"I went yesterday."}}`
   (sem `explanation_pt`) é **injetado** no navegador (`page.route` em
   `/api/chat`) → o cartão aparece com a explicação de **fallback em pt-BR**
   ("Por quê: Revise esta parte da frase: ajuste o uso das palavras e a ordem
   para deixar a frase mais natural em inglês.") e o DOM **não** tem `{`, `}`,
   `null`, `undefined` nem `[object Object]`;
2. o DOM não tem as chaves internas (`corrected`, `explanation_pt`,
   `rung_achieved`);
3. os 4 degraus na tela com rótulo pt-BR (`Reformulação`,
   `Pergunta de esclarecimento`, `Pista sobre a frase`, `Explicação da regra`);
4. o degrau atual é o **do servidor** (1 → "degrau 2 de 4"), com o mock LLM
   sugerindo 3 — a sugestão **não** aparece na tela;
5. o cartão é ensinável (original + corrigido + razão + o que fazer agora);
6. o reparo chega como sugestão (`aceitar` / `tentar-de-novo`) e **o clique não
   move o degrau** (`rung` continua 1);
7. sem `correction`: a conversa segue, sem erro na tela e sem cartão novo;
8. no turno por voz, a transcrição não vaza no cartão nem duplica no DOM.

**Total: 45/45 checks ok.**

## Cleanup

- O QA rodou com `DB_PATH` temporário (`/tmp/qa-task16-*/qa.db`) e um
  uvicorn em **porta efemera** (nenhuma porta de produção tocada: 3000/443/80/8000
  intactas; nenhum container tocado; nenhum `docker` executado).
- O mock LLM (`tests/mock_llm_server.py`) foi usado — **o Ollama real nunca
  foi chamado**.
- Nenhum dado real de aluno em log/fixture/evidência (o QA usa `ana@qa.local`
  num banco temporário).

---

# RETRY — correção do D1 (regressão) e do D3 (cobertura)

Veredito do verificador independente: **CONFIRMED 8,5/10** (relatório
`/tmp/verify-todo16-relatorio.md`, alvo `3045986`). Pendências corrigidas
neste retry: **D1** (MÉDIO, regressão), **D2** (BAIXO) e **D3** (BAIXO).

## D1 — o texto do aluno aparecia 2× no DOM (MUST NOT (g))

**Causa**: três caminhos renderizavam o `correction.original` do aluno
**em duplicata**:
1. a **HISTÓRIA** (`renderizarHistorico`) passava `mostrarOriginal = true`
   **fixo** — o `original` de um turno de voz (a transcrição) voltava ao
   cartão e a bolha do aluno já tinha o mesmo texto;
2. o **TURNO POR TEXTO** (`renderizarTurno`) renderizava a bolha do aluno
   **e** o cartão carregava o `original` (o mesmo texto) → 2 ocorrências;
3. a **VOZ** já estava certa (o `original` = a transcrição é omitido).

**Correção (por caminho — o critério (e) continua vivo)**:
- `deveMostrarOriginal(original, textoAluno, origem)` ganhou o
  `origem === "historico"`: no histórico o original só entra quando ele
  **NÃO** é o texto visível na bolha do aluno acima (`mesmoTexto` compara
  ignorando caixa/espaços das pontas).
- `renderizarTurno` (texto): quando o cartão vai carregar o `original`
  (o "antes" do antes/depois), a **bolha do aluno não o repete** → o
  texto do aluno aparece **1×** (o cartão assume o "antes").
- `renderizarHistorico`: o `original` é comparado com o `text_en` da
  mensagem do aluno anterior; se coincide → **omitido** (a bolha já tem).
- `originalDoPayload(payload)` (novo) lê o `original` da **primeira**
  correção do payload — tolerante a `correction` como **objeto ou lista**
  (o D2a).

**Contagem de ocorrências do texto do aluno no DOM** (a mesma medição do
verificador — `probe_d1.js`):

| caminho | ANTES (`3045986`) | DEPOIS |
|---|---|---|
| HISTÓRIA | **2** | **1** |
| TEXTO | **2** | **1** |
| VOZ | 1 | 1 |

## D2 — o "original" (critério (e)) em todos os caminhos

- **`correction` como LISTA**: `renderizarTurno` lia
  `payload.correction.original` (que é `undefined` numa lista) → o
  original não entrava. Agora `originalDoPayload` lê a primeira correção
  da lista → o cartão é ensinável.
- **A ABERTURA** (`renderizarRespostaTutora` sem o 2º argumento): o
  `mostrarOriginal === undefined` zerava o original. Agora o ausência do
  argumento significa "abertura" (não há bolha do aluno → o original
  entra). A abertura passou por uma função nova, `renderizarAberturaTutora`,
  que também **reinicia** o limite de intervenção do turno.
- **HISTÓRIO**: o `original` entra quando ele **não** está na bolha (o
  critério (e) continua vivo no histórico).

Efeito colateral corrigido no caminho: o limite de "uma intervenção por
turno" (`intervencaoExibidaNoTurno`) é **por turno** — quem **inicia** um
turno declara isso (`renderizarRespostaTutora(payload, mostrarOriginal,
novoTurno)`; o `renderizarTurno` e o `renderizarAberturaTutora` iniciam
turno; cada mensagem do histórico é um turno próprio). Antes, um
`renderizarRespostaTutora` avulso herdava o estado do turno anterior e
**perdia o cartão** (foi o que a sonda D2 expôs).

## D3 — a ordem do degrau agora é **protegida** por teste

O teste anterior (`test_ladder_o_cartao_mostra_o_degrau_vigente_do_servidor`)
chamava `renderizarTurno` **direto** — nunca passava por
`enviarParaChat`, então a mutação da ordem passava a suíte verde.
**Substituído** por **3 testes que passam pelo caminho REAL**:

| Teste | Caminho real | Mutação que morde |
|---|---|---|
| `test_ladder_a_ordem_do_degrau_e_travada_pelo_caminho_real` | `enviarParaChat` (chat de texto) | **M8** |
| `test_ladder_a_ordem_do_degrau_e_travada_no_caminho_real_da_voz` | `enviarFalaAoChat` (voz contínua) | **M8b** |
| `test_ladder_a_ordem_do_degrau_e_travada_no_caminho_real_da_abertura` | `comecarConversa` (abertura) | **M8c** |

O harness usa um `fetch` falso que **muda o degrau do servidor** (0 → 1)
entre os turnos; o LLM sempre **sugere** 3 (`rung_achieved`), então o
cartão tem que mostrar o degrau do **servidor** (regra 11).

**Controle negativo obrigatório** (mutações aplicadas numa **cópia**,
`/tmp/opencode/mut-todo16/repo` — nunca no branch):

```
M8  -> FAILED test_ladder_a_ordem_do_degrau_e_travada_pelo_caminho_real            (exit 1)
M8b -> FAILED test_ladder_a_ordem_do_degrau_e_travada_no_caminho_real_da_voz        (exit 1)
M8c -> FAILED test_ladder_a_ordem_do_degrau_e_travada_no_caminho_real_da_abertura   (exit 1)
```

## Testes novos neste retry (4 — casam com o `-k "correcao or ladder"`)

| Teste | Prova |
|---|---|
| `test_ladder_a_ordem_do_degrau_e_travada_pelo_caminho_real` | (3)/(D3) M8 morde |
| `test_ladder_a_ordem_do_degrau_e_travada_no_caminho_real_da_voz` | (3)/(D3) M8b morde |
| `test_ladder_a_ordem_do_degrau_e_travada_no_caminho_real_da_abertura` | (3)/(D3) M8c morde |
| `test_ladder_o_texto_do_aluno_aparece_uma_vez_no_dom_em_cada_caminho` | (g)/(D1) 1 ocorrência em **histórico**, **texto** e **voz** |
| `test_ladder_o_original_do_aluno_e_ensinavel_em_todos_os_caminhos` | (e)/(D2) o original entra na **lista**, na **abertura** e no **histórico** (quando não está na bolha) |

O teste antigo de 13 linhas (`test_ladder_o_cartao_mostra_o_degrau_vigente_do_servidor`)
foi **removido** (não mordia) e **substituído** pelos 3 testes de caminho real.
**Nenhum outro teste foi alterado**; **nenhum assert existente foi removido**.

## Commits (neste retry)

- `8c49745` — `fix(ui): original do aluno uma unica vez no dom e ordem do degrau coberta`
  (`app/static/app.js`, `tests/test_frontend.py`)
- (commit final) — `fix(ui): original do aluno uma unica vez no dom e ordem do degrau coberta`
  (a evidência e esta nota)

Nenhum commit anterior foi reescrito (nenhum `amend`).

## Verificação (neste retry)

- `node --check app/static/app.js` → exit 0
- `pytest -q tests/test_frontend.py -k "correcao or ladder"` → **17 passed**, 57 deselected
  (coleta = **17**; antes eram 13)
- `pytest -q tests/test_frontend.py` → **74 passed**
- `pytest -q` (suíte completa) → **928 passed**, 0 falhas
- QA Playwright 390×844 → **48/48 ok** (o QA ganhou 3 checks: o histórico
  não duplica o texto do aluno, o cartão do histórico continua ensinável)
- Escopo: `git diff --name-only 16a7a03..HEAD` → os mesmos **7 arquivos**
  (nada fora do escopo; nenhum `app/*.py` tocado)

## Cleanup

- As mutações de controle negativo ficaram em `/tmp/opencode/mut-todo16/`
  (cópia descartável — o branch nunca foi mutado).
- O QA rodou com `DB_PATH` temporário e uvicorn em porta efemera; nenhum
  container/porta de produção tocado; o Ollama real nunca foi chamado.
