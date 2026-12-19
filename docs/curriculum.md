# Currículo, escada de 4 passos e contrato de evidência

> Para a trilha de carreira e o padrão de respostas, dicas e explicações,
> consulte [Carreira: respostas, dicas e explicações](carreira-respostas-e-feedback.md).
> A carreira é separada do plano legado descrito abaixo.

Este documento explica **como o currículo curado vira o plano do dia**:
de onde vem o conteúdo, como ele entra no prompt e no SRS, como o `goal`
e a `meta_dia_min` moldam o plano, quais são os três estados de
evidência e quais são os limiares (configuráveis) que o motor usa.

> **Fonte única do conteúdo:** `app/curriculum.json` (carregado por
> `app/curriculum.py`). Nenhum outro módulo lê o JSON diretamente — o
> motor do plano, o prompt do tutor, o seeding do SRS e o placement
> passam pelo loader.

---

## 1. O conteúdo curado

O currículo tem **5 faixas** (A1, A2, B1, B2, C1), **34 unidades** e
**8 tarefas de placement**:

| Faixa | Unidades | Palavras | Frases-modelo | Tópicos de conversa |
|---|---|---|---|---|
| A1 | 8 | 96 | 24 | 24 |
| A2 | 8 | 96 | 24 | 24 |
| B1 | 6 | 48 | 12 | 12 |
| B2 | 6 | 48 | 12 | 12 |
| C1 | 6 | 48 | 12 | 12 |
| **Total** | **34** | **336** | **84** | **84** |

Cada unidade carrega: `id` (`A1-U1`), `titulo`, `can_do` (o objetivo
comunicativo, em pt-BR), `vocabulario` (pares `en`/`pt`),
`frases_modelo` (frases prontas em inglês) e `topicos_conversa` (assuntos
para a conversa livre).

**As 336 palavras, 84 frases e 84 tópicos entram no produto em três
lugares diferentes** — nenhum deles é o JSON cru entregue ao navegador:

1. **No prompt do tutor** (`app/tutor.py` → `app.curriculum.content_for_prompt`):
   só a **unidade ativa** entra, e **limitada**: até **8 palavras**,
   **3 frases-modelo** e **2 tópicos** (`PROMPT_MAX_VOCAB` /
   `PROMPT_MAX_FRASES` / `PROMPT_MAX_TOPICOS`), ordenados por
   **relevância ao passo ativo** (`s1` → o vocabulário da unidade;
   `s3` → as palavras que cabem no banco de apoio). O `can_do` entra
   como "Learning goal".
2. **No SRS**: o seeding curado (`app/db.py:seed_unit_vocab`) grava cada
   palavra da unidade como item `vocab` com `source='curated'` e cria a
   **oportunidade de revisão** correspondente em `review_opportunities`
   (`source='curated'`, chave `palavra × unidade × vencimento`). O
   seeding é feito em **lotes** de `SRS_SEED_WINDOW` (8 itens) e só
   acontece no `plan/start` — o `GET /api/learning/plan/today` é
   **somente leitura**. O primeiro vencimento é
   `now + SRS_SEED_WINDOW_HOURS` (24 h): a palavra curada só entra na
   revisão no dia seguinte.
3. **Na escada de passos** (seção 2): o vocabulário e as frases-modelo
   da unidade viram **itens** (`s1`/`s2`/`s3`/`s4`), e os tópicos
   orientam a conversa livre (`s4`).

**A tradução do LLM nunca vira curadoria.** O `new_vocab` que o modelo
propõe (`source='llm'`) é limitado a 3 palavras por turno
(`SRS_LLM_NEW_VOCAB_CAP`) e **não** entra na coorte de retenção nem
como chave de autoteste — a chave de qualquer item fechado é a
**tradução curada**.

---

## 2. A escada de 4 passos

Cada unidade tem **4 passos**, derivados mecanicamente do conteúdo
curado (`app/curriculum.py:unit_steps`). O `step_id` gravado é sempre o
**completo** (`<unit_id>-s<n>`, ex.: `A1-U1-s4`); `s1`..`s4` soltos são
apenas rótulos do **tipo** de passo.

| Passo | `tipo` | `kind` (evidência) | Itens | O que o aluno faz |
|---|---|---|---|---|
| `s1` | `reconhecer` | `verificada` | 3 | Reconhecer o significado das palavras da unidade (item fechado, chave determinística). |
| `s2` | `construir` | `verificada` | 2 | Construir frases em inglês com as palavras da unidade (item fechado, conjunto de palavras-chave). |
| `s3` | `produzir_apoiado` | `praticada` | 1 | Completar a frase-modelo **com o espaço em branco** — a frase cheia é o gabarito e fica no servidor; o apoio vem do banco de palavras. |
| `s4` | `produzir_livre` | `praticada` | 1 | Produzir sem apoio: a tarefa comunicativa da unidade (`can_do`). |

**Volume fixo** (`STEP_ITEMS`): `s1` = 3, `s2` = 2, `s3` = 1, `s4` = 1.
A tarefa `new` do dia carrega `s1` + `s2` + `s3` = **6 itens**
(5 `verificada` + 1 `praticada`); o `s4` **não** entra nela — ele chega
como `repeat` em dia posterior (intervalo ≥ 24 h entre as duas
ocorrências do mesmo `step_id` completo `<unit_id>-s4`).

**Regras de sigilo do conteúdo** (regra 19):

- `answer_key`, `keywords` e `expected_word` são **gabaritos** e nunca
  saem do servidor. O payload público usa `public_steps()` /
  `public_item()`, que os removem.
- O `s3` **nunca** carrega a frase-modelo completa (a frase com o
  branco **é** o apoio; a frase cheia é a resposta) nem um contexto em
  português que contenha a tradução da palavra em branco — por isso o
  `can_do` é removido do `s3` (o contexto curado da unidade o traz de
  volta, onde é seguro).
- O autoteste do SRS **não** revela a tradução antes da resposta: o
  aluno digita, o servidor compara com a tradução curada.

---

## 3. O contrato de evidência (3 estados)

Toda evidência de aprendizagem é gravada em `attempts.evidence_state` com
**um** destes três valores (`CHECK` no DDL) — a distinção é explícita no
dado persistido, nunca implícita:

| Estado | Significado | Quem produz | O que **não** pode fazer |
|---|---|---|---|
| `verificada` | Item **fechado** com chave determinística foi avaliado (acerto **ou** erro — os dois contam no denominador). `score` 0..1 calculado em Python. | `app/scoring.py` | Não prova fluência, pronúncia nem argumentação. |
| `praticada` | O aluno entregou uma produção (texto ou fala transcrita) **com apoio**. Registrada com o que ele demonstrou (unidade, passo, tópicos tocados), **sem nota numérica**. | `app/tutor.py` (produção) → gravada como `praticada` | Não move a faixa curricular; não conta como `dominada` sozinha; não entra no score de acerto. |
| `desconhecida` | Evidência ausente, não confiável (transcrição com `confidence < 0.75`, sessão abandonada, LLM fora do ar, fala não transcrita) ou ambígua. | Derivado (ausência/heurística) | Não pontua, não move a faixa, não conta como acerto nem como erro. |

**O LLM nunca dá nota.** Ele ensina, faz *coaching* e propõe correções;
`nota`, `nivel` e a decisão de SRS são **sempre** calculados por regra em
Python (`app/scoring.py`). O servidor é o único que decide `kind`
(pelo `item_id` do currículo), `evidence_state` (pelo tipo do item + a
confiabilidade da prova) e o **degrau do ladder** (por um resultado de
reparo observável no servidor). Se o LLM sugerir
`correction.rung_achieved` e divergir, **o valor do servidor prevalece**
e a divergência é registrada.

**Regra 4 — o auto-relato não é medida.** O canal `autoavaliado` (os 6
botões de nota do painel SRS) é um **atalho de estudo**: ele **não**
produz evidência `verificada`, **não** entra na retenção de 7 dias e
**não** conta para `vocab_dominio`. O produtor persistido do autoteste é
o servidor (canal `revisado`); o cliente **nunca** decide se acertou.

**Regra 16 — a prova do STT.** O `text_hash` é calculado **no servidor**,
no momento do STT. Um comprovante válido com `text_hash` diferente do
texto enviado (aluno **editou** a transcrição) → `desconhecida` com
`edited=true`; comprovante **ausente** → `desconhecida`; `confidence <
0.75` → `desconhecida` (nunca `422` — a baixa confiança é uma corte de
triagem, não invalidade estrutural da prova).

**Regra 10 — retenção de 7 dias com denominador explícito.** A coorte é
a janela **fechada** `[now - 7d, now]` das oportunidades **curadas**
(`source='curated'`) cujo `review_due_at` cai nela; o **denominador é
toda** a coorte (respondidas **ou não** — as `expirada` continuam
contando), e o numerador são as respondidas corretamente. Itens de
`source='llm'` **nunca** entram.

**Regra 13 — a oportunidade nasce no agendamento.**
`review_opportunities` é criada quando o item é *programado*; o status
`expirada` é **derivado** (vencimento passado + não respondida) e
**não** bloqueia a resposta tardia (que é justamente a que conta no
numerador).

**Regra 15 — bateria da faixa.** Uma sessão só move a faixa se produziu
uma **bateria fechada**: ≥ `BAND_MIN_VERIFIED_ITEMS` (3) itens
`verificada` **distintos** da faixa atual, **fora** do canal SRS. A
sondagem é avaliada **à parte** e nunca dilui a accuracy da bateria.

**Regra 17 — encerrar e avaliar é atômico.** `plan/finish` grava
`learning_sessions.status='encerrada'` **e** o marcador de avaliação
(`band_evaluated_at`) na **mesma transação**; se a avaliação falhar, a
sessão continua aberta e o cliente pode reexecutar o `finish`.

**Regra 19 — o autoteste não revela a tradução.** Ver seção 2.

---

## 4. Como o `goal` e a `meta_dia_min` moldam o plano

O motor do plano (`app/plan.py:build_today_plan`) é **regra em Python**:
não chama LLM, não inventa histórico e não grava nada (é somente
leitura).

### 4.1 `meta_dia_min` — o ALVO de minutos do dia

`meta_dia_min` vive em `user_learning` (default `META_DIA_MIN_DEFAULT` =
15 min, em `app/db.py`). É um **alvo**, **não um teto**. O orçamento é
uma fórmula:

```
fixos        = (4 se houver `repeat` atribuído, senão 0) + 5   # tarefa `new`
sondagem     = 2 quando a sondagem é autorizada (regra 14)
minimo_do_dia = fixos + sondagem
meta_efetiva = max(meta_dia_min, minimo_do_dia)
itens_srs    = min(PLAN_MAX_SRS_ITEMS,
                   max(0, floor((meta_efetiva - fixos - sondagem) / 2)))
```

O código **nunca** escreve os literais `9` nem `11`: escreve
`fixos + sondagem`. Com a meta padrão de 15 min e um dia normal (com
repetição pendente), sobram 15 − 9 = 6 min ⇒ **3 palavras revisadas**
(o piso-alvo `PLAN_MIN_SRS_ITEMS` = 3). Se o dia couber menos, o piso
**cede** e a UI declara o número real e o motivo do desvio — o sistema
nunca promete 3 palavras e entrega 2.

`PLAN_MIN_DAILY_MINUTES` (9) é **documentação** do dia normal
(`repeat` 4 + `new` 5): ela **não** entra no cálculo — o mínimo
efetivo é uma **função** dos blocos realmente atribuídos (5, 7, 9 ou 11
minutos conforme o que entrou no dia).

### 4.2 `goal` — o objetivo do aluno

`goal` vive em `user_prefs` (nulo, vazio ou inválido ⇒
`GOAL_SEM_AFINIDADE` = `"sem_afinidade"`). Ele escolhe o **tipo** de
tarefa **dentro da unidade alvo** pelo mapa curado `GOAL_TASK_AFFINITY` —
**o `goal` não troca a unidade alvo** (a unidade alvo é a primeira
**não dominada** da faixa atual). Cada entrada do mapa declara `tipo`,
`foco` (o texto exibido) e `passos` (a **ordem de preferência** dos
passos dentro da unidade):

| `goal` | Tipo de tarefa | Ordem dos passos |
|---|---|---|
| `sem_afinidade` (default) | `tarefa_da_unidade` | `s1`, `s2`, `s3` |
| `viagem` | `pedir_informacao_e_hospedar` | `s2`, `s1`, `s3` |
| `trabalho` | `apresentar_se_e_falar_da_rotina` | `s1`, `s3`, `s2` |
| `estudos` | `estudar_e_explicar` | `s2`, `s3`, `s1` |
| `morar-fora` | `resolver_pendencias_do_dia_a_dia` | `s1`, `s2`, `s3` |
| `hobby` | `conversar_sobre_interesses` | `s3`, `s1`, `s2` |
| `outro` | `tarefa_aberta` | `s1`, `s2`, `s3` |

Como a ordem de preferência decide o `item_id`/`step_id` primários da
tarefa `new`, **`goal` muda o `id` da tarefa sem trocar a unidade**. O
`goal` também entra no prompt do tutor (`GOAL_PROMPT_EN`) como ênfase
de objetivo. O `plan_id` **não** varia por causa de um onboarding
pulado: `goal` nulo/vazio/inválido cai sempre na entrada
`sem_afinidade`.

### 4.3 O `plan_id` (congelamento do plano)

`plan_id` = hash de (`user_id`, `plan_date`, lista **achatada** dos itens
atribuídos com `kind`/`item_id`/`opportunity_id`/`unit_id`/`step_id`/
`estimated_min`, a **variante** de cada item de resposta fechada e o
**apoio efetivo** do dia). **Nunca** entram no hash os gabaritos, os
`occurrence_id`, a `reason` textual nem o `can_do`. A ordem dos itens SRS
é fixa (`review_due_at ASC, id ASC`) e **faz parte** da fórmula.

---

## 5. Tabelas de limiar (thresholds)

> **Os números abaixo são HEURÍSTICAS CONFIGURÁVEIS do produto — NÃO são
> fatos de pesquisa.** A pesquisa de base sustenta a **direção**
> (repetição espaçada, feedback dirigido, re-estimação de nível), **não**
> estes valores exatos nem a calibração deles. Cada valor vive em uma
> **constante nomeada** no módulo que o usa, para ajuste em um lugar só.
> Mudar um número aqui é mudar o código — não é um parâmetro de
> configuração em tempo de execução.

| Parâmetro | Valor | Onde | Base |
| --- | --- | --- | --- |
| `PLAN_MIN_SRS_ITEMS` | 3 | `app/plan.py` | **heurística configurável** (a pesquisa sustenta a **direção** — SRS embutido na sessão do dia —, **não** este número): **piso-alvo** de palavras revisadas; cede por falta de orçamento ou de oferta. |
| `PLAN_MIN_DAILY_MINUTES` | 9 | `app/plan.py` | heurística do produto: **o dia normal** (`repeat` 4 + `new` 5). O **mínimo efetivo é uma função** (`fixos + sondagem`), não esta constante — o código nunca escreve 9 nem 11 literais. |
| `PLAN_SONDAGEM_MINUTES` | 2 | `app/plan.py` | heurística do produto: 1 item de sondagem da faixa seguinte ≈ 2 min (regra 14). |
| `PLAN_MAX_ITEMS` | 8 | `app/plan.py` | heurística do produto: teto de **itens de topo** por dia (a tarefa `new` conta 1, mesmo com sub-itens; a lista achatada de sub-itens **não** é limitada por este teto). |
| `PLAN_MAX_SRS_ITEMS` | 5 | `app/plan.py` | heurística do produto: nunca mais de 5 palavras vencidas por dia. |
| `PLAN_ITEM_MINUTES` | 2 | `app/plan.py` | heurística do produto: 1 item de revisão de palavra ≈ 2 min. |
| `PLAN_REPEAT_MINUTES` | 4 | `app/plan.py` | heurística do produto: 1 repetição de tarefa ≈ 4 min. |
| `PLAN_PRODUCTION_MINUTES` | 5 | `app/plan.py` | heurística do produto: 1 tarefa de produção nova ≈ 5 min. |
| `META_DIA_MIN_DEFAULT` | 15 | `app/db.py` | heurística do produto (já capturada no produto): a meta padrão de minutos do dia. |
| `STT_MIN_CONFIDENCE` | 0.75 | `app/stt.py` / `app/scoring.py` | heurística do produto: abaixo disso a transcrição vira `desconhecida` (regra 16 (P6)) — **nunca 422**. O STT **não** calibra `confidence`, então o valor é heurístico. É esta constante que decide `desconhecida` vs `verificada` e, portanto, a promoção. |
| `STEP_COMPLETE_MIN_SCORE` | 0.8 | `app/scoring.py` | heurística do produto: score mínimo para o **passo** contar como completo; e o corte do acerto do item fechado (`score = 1.0` com similaridade ≥ 0.8, senão `0.0` com `partial` se ≥ 0.5). |
| `BAND_MIN_VERIFIED_ITEMS` | 3 | `app/scoring.py` / `app/level.py` | **regra 15**: bateria fechada = 3 itens `verificada` **distintos** da faixa atual; sem isso a faixa não sobe. |
| `EVIDENCE_MIN_ITEMS_FOR_RATE` | 3 | `app/scoring.py` | **regra 6**: taxa de acerto só é exibida com denominador (`n >= 3`); abaixo disso o campo é `null`, nunca 0. |
| `RETENTION_COHORT_MIN_ITEMS` | 3 | `app/scoring.py` | **regra 10**: a retenção de 7 dias só é exibida com `n >= 3` itens na coorte. |
| `SRS_SEED_WINDOW` | 8 | `app/db.py` / `app/curriculum.py` | heurística do produto: **tamanho do lote** de seeding (nunca as 336 de uma vez). |
| `SRS_SEED_WINDOW_HOURS` | 24 | `app/db.py` | heurística do produto: **horas até o vencimento** da primeira exposição (o `review_due_at` da oportunidade de primeira exposição). Nome distinto do `SRS_SEED_WINDOW` acima, que é o tamanho do lote em itens. |
| `SRS_LLM_NEW_VOCAB_CAP` | 3 | `app/tutor.py` | teto já no prompt — aplicado em Python. |
| `LEVEL_MIN_SESSIONS` | 2 | `app/level.py` | **heurística configurável** (a pesquisa sustenta a **direção** — re-estimar a partir de performance observada —, **não** este número): 2 sessões elegíveis encerradas. |
| `LEVEL_MIN_ACCURACY_UP` | 0.80 | `app/level.py` | **heurística configurável** (a pesquisa mostra que acerto importa mais que volume, mas **não** calibra este número): 0.80. |
| `LEVEL_MIN_ACCURACY_DOWN` | 0.40 | `app/level.py` | heurística do produto: rebaixar exige mais certeza que subir. |
| `LEVEL_RETENTION_MIN` | 0.80 | `app/level.py` | heurística do produto: a retenção a 7 dias é requisito de faixa (regra 9). |
| `UNIT_SPACING_HOURS` | 24 | `app/scoring.py` | **heurística configurável** (a pesquisa sustenta o **espaçamento**, não este número): 24 h entre as duas práticas do mesmo passo. |
| `UNIT_MIN_ATTEMPTS` | 2 | `app/scoring.py` | **heurística configurável** (idem: a pesquisa sustenta a direção, não este número): 2 tentativas. |
| `PLATEAU_SESSIONS` | 3 | `app/level.py` | **heurística configurável** (a pesquisa sustenta a **direção** — plateau = sem ganho em N sessões —, **não** este número): 3 sessões. |
| `MAX_INTERRUPTIONS_PER_TURN` | 1 | `app/errors.py` | **heurística configurável** (a pesquisa sustenta a **direção** — o feedback mira **uma** família de erro por vez —, **não** este número): 1. |
| `ERROR_FAMILY_PER_SESSION` | 1 | `app/errors.py` | **heurística configurável** (a pesquisa sustenta a **direção** — ≤2 interrupções por turno —, **não** este número): o plano adota 1 (mais conservador). |
| `LADDER_RUNGS` | 4 | `app/errors.py` | **heurística configurável** (a pesquisa sustenta a **direção** do ladder — recast → esclarecimento → metalinguístico → explícito —, **não** este número): 4 degraus. |
| `GOAL_TASK_AFFINITY` | mapa goal→tipo de tarefa (**sem valor numérico**) | `app/plan.py` | mapa curado e testável: `goal` diferente escolhe tarefa diferente no mesmo nível e na mesma meta; `goal` nulo/vazio cai em `sem_afinidade` para que o `plan_id` não varie conforme o onboarding. |

---

## 6. Diferenças conhecidas entre as contagens (honestidade)

- **D6 — "palavras vencidas" na home ≠ fila do plano.** O contador
  `vocab_due` do `/api/progress` (`app/db.py`) conta as linhas de
  `vocab` com `due_at <= now` (o SM-2 legado reescreve `due_at` a cada
  revisão). O **plano** usa `review_opportunities` (oportunidades
  curadas pendentes, com chave `palavra × unidade × vencimento`).
  As **duas contagens divergem por construção** — o plano nunca lê
  `vocab.due_at`.
- **D7 — meta anunciada vs meta efetiva.** O título da home anuncia o
  `meta_dia_min` (o **alvo**); a meta **efetiva** do dia
  (`max(meta_dia_min, fixos + sondagem)`) é a que dimensiona os itens.
  São dois números diferentes, e o plano devolve os dois.
- **D8 — `erro.dados` carrega o corpo inteiro do erro** em todo erro
  exibido; é verboso, mas é o que a UI tem para mostrar.

---

## 7. Onde cada coisa está implementada

| Assunto | Arquivo | Símbolo |
| --- | --- | --- |
| Currículo (fonte única) | `app/curriculum.py` | `load_curriculum`, `unit_steps`, `public_steps`, `content_for_prompt`, `placement_tasks` |
| Escada de passos / volume fixo | `app/curriculum.py` | `STEP_ITEMS`, `STEP_TYPES`, `STEP_KINDS`, `NEW_TASK_STEPS` |
| Contrato de evidência | `app/scoring.py` | `classify_evidence`, `score_closed_item`, `record_evidence`, `NORMATIVE_MARKERS` |
| Plano do dia | `app/plan.py` | `build_today_plan`, `GOAL_TASK_AFFINITY`, `GOAL_SEM_AFINIDADE`, constantes `PLAN_*` |
| Nível adaptativo | `app/level.py` | `evaluate_session`, `apply_band_change`, constantes `LEVEL_*` |
| Ladder de reparo | `app/errors.py` | `ERROR_FAMILIES`, `LADDER_RUNGS`, `LADDER_TRIGGERS` |
| Schema v10 | `app/db.py` | `SCHEMA_USER_VERSION = 10`, `seed_unit_vocab`, `META_DIA_MIN_DEFAULT` |
| Prompt (goal + conteúdo curado) | `app/tutor.py` | `build_system_prompt`, `PROMPT_MAX_VOCAB/FRASES/TOPICOS` |
| API | `app/learning.py` | `/api/learning/plan/today`, `/api/learning/plan/current`, `/api/learning/plan/start`, `/api/learning/plan/finish` |

O **gate de deploy** da migração v10 (a ordem de disco → quiesce →
snapshot → `--verify-gate` → migração → sobe) está em
[`docs/runbook.md`](runbook.md); as **verificações** estão em
[`docs/verificacao-v2.md`](verificacao-v2.md).
