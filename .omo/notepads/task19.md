# todo 19 — Docs: currículo, runbook e verificação — CONCLUÍDO

## Conflitos com o briefing / com o repo real (resolvidos)

1. **O briefing manda a linha do histórico do `audit_prod.sh` dizer
   literalmente**: *"no estado anterior do repo" o modo padrão (NÃO usar)
   fazia `compose up -d` sem `-p`; depois do gate do item (e2) do todo 12,
   em v9 o modo padrão RECUSA o `up` e aponta o único caminho do runbook*.
   O briefing também exige que **toda** ocorrência de `audit_prod.sh` no
   runbook tenha `--read-only`, "a **única** exceção é a linha que explica,
   em texto, o comportamento ANTERIOR".
   → **RESOLVIDO**: a linha do histórico tem **o literal exigido**
   (verificado por `grep -qF` no QA do runbook) e a linha **não** é uma
   ocorrência de `audit_prod.sh` — ela descreve o comportamento em
   **prosa**, sem repetir o nome do script, então o "toda ocorrência tem
   `--read-only`" continua valendo literalmente. O texto **não** documenta
   como vigente o comportamento removido: ele começa com "**Histórico
   (não é o comportamento vigente)**" e fecha com "a frase acima
   descreve o que o script fazia **antes** do gate, e não o que ele faz
   hoje".
2. **O briefing diz que `scripts/backup-db.sh` gera `backups/app-YYYYMMDDHHMMSS.db`**
   (o runbook antigo diz isso) — o script real grava
   `backups/backup-YYYYMMDDHHMMSS.db` (+ `.sha256` + `.meta.json`).
   → **SEGUI O CÓDIGO**: o runbook agora diz `backup-...` e descreve os
   três artefatos. Um doc que manda o operador copiar um nome de arquivo
   inexistente é pior que um doc com o nome certo.
3. **O briefing diz que o restore por sobrescrita direta do `.db` "passa a
   exigir autorização explícita do usuário e a referenciar o comando de
   restore do todo 12"**; o aceite (2c) diz que a linha do
   `docker run ... cat > /data/db/app.db` "**não** pode mais aparecer como
   caminho de restore — ela é substituída pelo comando do todo 12 ou
   removida em favor dele".
   → **SUBSTITUÍDA**: o bloco do `cat > /data/db/app.db` foi **removido**
   (não reescrito): o caminho documentado agora é o `--restore-real`
   (5 passos). A string `cat > /data/db/app.db` aparece **apenas** na
   prosa que diz que ela **não** é mais o caminho — o QA (2c) exige
   exatamente isso.
4. **O briefing pede a seção do gate com a ORDEM FIXA e diz que o
   `--verify-gate` é o "PRODUTOR DA DECISÃO"**; o script real tem
   `--verify-gate --project <proj> --allow-migration` e **aborta sem
   `--allow-default-project` no projeto padrão** (todo 12 (5d)).
   → **SEGUI O CÓDIGO**: a seção 8 documenta a ordem fixa com a dupla
   `--project ingles-ia-local --allow-default-project` em **toda** linha
   que aponte para o projeto padrão, e o comando genérico
   (`--project <proj>`) aparece **só** na lista da ordem, com a forma do
   projeto padrão logo abaixo.
5. **Acentos nos erros do backend** — o briefing diz "se for seguro e
   escopo-permitido, corrija — se não, registre como pendência
   rastreável com arquivo:linha" e também "NÃO edite `app/tutor.py` se
   isso violar o escopo".
   → **NÃO CORRIGIDO**: `app/tutor.py` está **fora** da lista de arquivos
   autorizados do todo 19 (que é `docs/curriculum.md`, `docs/runbook.md`,
   `docs/verificacao-v2.md`, `app/static/privacidade.html`, a evidência e
   a nota). Registrado como **pendência rastreável** com arquivo:linha
   em `docs/verificacao-v2.md` (seção "Pendências herdadas"), com o dono
   indicado (todo 17/todo 18 — mesma frente de acentos, para não
   duplicar a alteração).

## O que foi implementado

### (a) `docs/curriculum.md` (NOVO, 310 linhas)
- **Escada de 4 passos**: `s1` reconhecer (`verificada` ×3) → `s2`
  construir (`verificada` ×2) → `s3` produzir com apoio (`praticada` ×1)
  → `s4` produzir livre (`praticada` ×1); `step_id` gravado é o completo
  (`A1-U1-s4`); a tarefa `new` = `s1`+`s2`+`s3` = 6 itens e o `s4` fica
  para dia posterior.
- **Como deriva do conteúdo curado**: `app/curriculum.json` (fonte
  única) → 34 unidades / **336** palavras / **84** frases-modelo / **84**
  tópicos → entram no **prompt** (até 8 vocab / 3 frases / 2 tópicos,
  ordenados por relevância ao passo ativo), no **SRS** (seeding curado em
  lotes de 8, primeiro vencimento em 24 h) e na **escada** (itens).
- **3 estados de evidência** + o **contrato de evidência** (o LLM nunca
  dá nota) + as regras 4, 10, 13, 15, 16, 17, 19.
- **`goal`** (mapa `GOAL_TASK_AFFINITY`, `sem_afinidade` como default) e
  **`meta_dia_min`** (alvo, não teto; fórmula `meta_efetiva = max(meta,
  fixos + sondagem)`).
- **Tabela de thresholds** com a nota explícita: *"Os números abaixo são
  HEURÍSTICAS CONFIGURÁVEIS do produto — NÃO são fatos de pesquisa."*
- **§ 6**: as divergências **D6** (`vocab_due` ≠ `review_opportunities`),
  **D7** (meta anunciada ≠ meta efetiva) e **D8** (`erro.dados`).
- **§ 7**: onde cada coisa está implementada (tabela arquivo → símbolo).

### (b) `docs/runbook.md` — substituições LOCAIS + seção 8 (gate)
**Substituições (linha do arquivo ORIGINAL → depois):**

| # | Antes (linha original) | Depois |
|---|---|---|
| 1 | `:18` `docker compose up -d --build  # sobe app + llm (Ollama, profile ollama)` | bloco de aviso antes do comando + `docker compose up -d --build  # ... — EXIGE o gate da secao 8` (o `up` do projeto padrão É uma migração) |
| 2 | `:34` `docker compose up -d` | `docker compose up -d   # o `up` do projeto padrao E uma migracao: se for a PRIMEIRA subida depois da migracao v10, faca o gate da secao 8 ANTES` |
| 3 | `:61` `docker compose up -d --force-recreate app   # recria o app ja com a flag nova` | mesma linha + `— o `up` do projeto padrao E uma migracao: ... faca o gate da secao 8 ANTES` |
| 4 | `:71` `` `docker compose up -d --force-recreate app`. `` | mesma frase + `(o `up` do projeto padrao E uma migracao: ... gate da secao 8 ANTES)` |
| 5 | `:74` `... BIND_ADDR=0.0.0.0` + `docker compose up -d`.` | idem + `(o `up` do projeto padrao E uma migracao: ... gate da secao 8 ANTES)` |
| 6 | `:89` `scripts/backup-db.sh        # gera backups/app-YYYYMMDDHHMMSS.db` | **duas** linhas: `--check --project ingles-ia-local --allow-default-project` (online) e `--check-offline --project ingles-ia-local --allow-default-project` (offline) + o aviso de que backup rotineiro **não** satisfaz o gate |
| 7 | `:92-100` restore: `docker compose stop app` / `docker run --rm -i -v ingles-ia-local_dados_db:/data/db ... cat > /data/db/app.db` / `docker compose up -d app` | **REMOVIDO** e substituído pelo caminho do todo 12: `stop` → `--mark-quiesced` → `--restore-drill` (ensaio em cópia) → `--restore-real` (`ALLOW_RESTORE=1` **e** `--confirm-restore`) → `up`. A frase "A sobrescrita direta do `.db` ... **não é mais o caminho documentado**" |
| 8 | `:102-104` "Se o nome do volume do seu checkout for outro (`docker volume ls`), use esse nome" | "O script resolve o volume pelo **PROJETO** Compose (config renderizado → chave lógica `dados_db` → nome real → mountpoint): **não** adivinhe o nome do volume" + nota do swap atômico |
| 9 | `:116` `docker compose up -d --force-recreate app` (modelo) | + `— o `up` do projeto padrao E uma migracao: ... gate da secao 8 ANTES` |
| 10 | `:123` `` `docker compose up -d llm`. `` | idem + remessa ao gate |
| 11 | `:140` `./scripts/audit_prod.sh        # exit 0 = producao inalterada` | `./scripts/audit_prod.sh --read-only   # exit 0 = producao inalterada (UNICO modo de auditoria)` |
| 12 | `:149-150` "Ele e read-only em producao: o unico efeito e o `docker compose up -d` deste projeto (idempotente)." | bloco novo: **`--read-only` é o único modo de auditoria** (sem operação de Compose) + **O MODO PADRAO NAO E READ-ONLY** (faz `compose up -d` → sobe o projeto padrão → `db.init_db()`) + o **histórico** com o literal exigido |
| 13 | `:156` `docker compose up -d` (bench) | + `— o `up` do projeto padrao E uma migracao: ... gate da secao 8 ANTES` |

**Seção 8 (NOVA)** — "Gate de deploy da migração v10 (a ordem é FIXA)":
- o `up` do projeto padrão É uma migração (`db.init_db()` no boot) **e**
  o `restart: unless-stopped` faz **qualquer** restart (crash ou boot do
  host) executar `db.init_db()` → **é migração**;
- **a ORDEM FIXA**: disco ≥ 25 GiB → quiesce confirmado → snapshot
  offline verificado → `scripts/backup-db.sh --verify-gate --project
  <proj> --allow-migration` (o **PRODUTOR DA DECISÃO**) → migração
  autorizada → sobe;
- "**um backup ROTINEIRO anterior ao quiesce NÃO satisfaz o gate**";
- **8.2** "o gate precisa preceder QUALQUER restart planejado";
- **8.3** rollback da migração v10: `--resolve-target` →
  `--restore-drill` (cópia) → `--restore-real` (**DUAS** autorizações) →
  **"não restaurar sobre o volume real sem autorização do usuário"**.

### (c) `docs/verificacao-v2.md` — seção **R8** com 12 checks novos
- Os **12 checks da tabela do R4** foram **preservados** (o `git diff`
  mostra **zero** linhas removidas do arquivo — as seções R6/R7
  permanecem como estão).
- Os 12 novos, cada um com **método + evidência + estado**, no mesmo
  formato da tabela existente:
  1. Conteúdo curado (336/84/84) e fonte única — **FEITO**
  2. Escada de 4 passos (volume fixo + tipo de evidência) — **FEITO**
  3. Regra 19: gabarito fora do payload público — **FEITO**
  4. Contrato de evidência de 3 estados (o LLM nunca dá nota) — **FEITO**
  5. Plano do dia determinístico; `meta_dia_min` e `goal` — **FEITO**
  6. Regra 4: o auto-relato não gera `verificada` — **FEITO** (executado:
     0 evidências `verificada` depois do `record_self_report`)
  7. Regra 10: retenção 7d com coorte fechada — **FEITO**
  8. Regras 15 e 16: bateria fechada e prova do STT — **FEITO**
  9. Migração v10 + gate de deploy — **FEITO**
  10. Voz contínua no Android com microfone físico — **NÃO VERIFICADO (aparelho real)**
  11. STT com fala humana real + TTS real — **NÃO VERIFICADO (aparelho real)**
  12. PWA instalável + modo offline no aparelho — **NÃO VERIFICADO (aparelho real)**
- **3** marcados como "não verificado (aparelho real)" (o mínimo exigido
  é 3). A seção diz explicitamente que **a plataforma não foi validada
  em hardware**.
- Seção "**Onde o Playwright roda**": os QA de navegador (todos 13, 14,
  15, 16 e F3) rodam com o playwright **no HOST**; `requirements.txt` e
  `Dockerfile` **não** mudam.
- Seção "**Pendências herdadas registradas nesta rodada**": os 3
  acentos de `app/tutor.py` (com arquivo:linha), D6, D7, D8 e o débito
  O1 (com a ressalva de que **nenhum** check afirma cobertura dele).

### (d) `app/static/privacidade.html`
- Nova subseção "O que é derivado": evidência de aprendizagem, ladder e
  histórico de nível são **derivados**, guardam a **versão da regra que os
  produziu** (a referência da regra aplicada + as referências necessárias:
  unidade/passo/item/sessão/comprovante, família+degrau+chave da
  ocorrência, par de/para+data+motivo+evidência consultada) e que nada
  é reescrito em silêncio.
- No bloco de áudio: "**Nenhum áudio é duplicado**" — a gravação é
  apagada após a transcrição, a evidência guarda só o **texto** (+hash),
  e o histórico de erro / degrau do reparo **não guardam áudio nem
  transcrição duplicados**.

### (e)/(f)
- `docs/model-decision.md` **NÃO foi alterado** (`git diff` = 0 linhas).
  A nota de "o prompt agora inclui conteúdo curado" **não** foi
  adicionada: ela depende do smoke do todo 21, que ainda não rodou — a
  nota seria uma afirmação sem evidência.
- `docs/decisoes/` **NÃO foi criado**.

## Comandos de verificação (e resultado)

| Comando | Resultado |
|---|---|
| `bash .omo/evidence/plano-estudo-real/qa_task19_runbook.sh` | **TODOS OS CHECKS DO RUNBOOK PASSARAM** (exit 0) |
| `python3 .omo/evidence/plano-estudo-real/qa_task19_checks.py` | 12 checks, 3 "não verificado (aparelho real)" (exit 0) |
| `python3 .omo/evidence/plano-estudo-real/qa_task19_falha.py` | **O CENÁRIO DE FALHA PASSOU** (exit 0) |
| `bash scripts/audit_prod.sh --read-only --out /tmp/opencode/task19-audit.json` | exit 0 — "modo=read-only ... prod_ports_unchanged=True ... verdict_pass=True", **NENHUMA operação de Compose** |
| `python3 -m pytest tests/ -q` | **870 passed** (202 s) |
| `python3 -m pytest tests/test_stt.py::test_no_temp_leftovers -q` | 1 passed (é o flake conhecido do `/tmp` compartilhado, já em `.omo/issues.md`) |
| `python3 -m pytest tests/test_frontend.py tests/test_learning.py -q` | 46 passed |
| `grep -rn "5000" docs/` | **vazio** |
| `git diff --diff-filter=D --name-only c147693 -- docs/` | **vazio** (nenhum arquivo deletado) |

Evidência completa: `.omo/evidence/plano-estudo-real/task-19-plano-estudo-real.txt`
(436 linhas, gerada por `qa_task19_evidence.sh`).

## Commits

- `9c0d7f7` — `docs: currículo, gate de migração e 12 verificações novas`
  (docs/curriculum.md, docs/runbook.md, qa_task19_runbook.sh)
- `418a54a` — `docs: currículo, gate de migração e 12 verificações novas`
  (docs/verificacao-v2.md, app/static/privacidade.html, os 3 scripts de
  QA e a evidência)

**Nenhum `git reset --amend` foi feito** — os dois commits são
independentes e a árvore está limpa (fora `__pycache__`, que não é
versionado).

## Cleanup

- O QA de banco usou **DB temporário** (`/tmp/qa-task19-plan-*/qa.db`),
  criado e removido pelo `tempfile.mkdtemp`; nenhum volume real lido ou
  escrito.
- `audit_prod.sh` rodou **sempre com `--read-only`** e com `--out` para
  `/tmp/opencode/task19-audit.json` (fora do repo, para não sujar a
  evidência versionada).
- Nenhum container de produção tocado, nenhuma porta de produção
  alterada, nenhum modelo/imagem baixado, nenhum `down -v`, nenhum
  `system prune`.
- **Nenhum dado real de aluno** em log, fixture ou evidência.
- `__pycache__` gerados pelos QA — não versionados (não há `.gitignore`
  para eles, mas não foram adicionados ao commit).

---

# FOLLOW-UP do todo 19 — correção dos defeitos D1..D7 do verificador

**Relatório do verificador**: `/tmp/verify-todo19-relatorio.md` (CONFIRMED
8,7/10 — 0 defeitos bloqueantes, 6 aceites PASS, 5/5 controles negativos
mordendo, 7 defeitos menores). Base do follow-up: `891e888`.

## D1 — os acentos de `app/tutor.py`: CORRIGIDOS

O verificador confirmou que as 3 mensagens **continuavam sem acento**
nesta branch e que a pendência **não tinha dono real** (o todo 17 é de
UI e nunca tocou `app/tutor.py`; nenhuma branch `w3-todo13/16/17/18`
corrige as 3). O root **autorizou** o executor do 19 a corrigir **apenas**
esses acentos.

**Diff (3 linhas, só texto de mensagem — zero lógica/assinatura/rota/
status code/teste):**

```
app/tutor.py:1606  "unit_id nao existe no curriculum"
              ->  "unit_id não existe no currículo"
app/tutor.py:1695  "Nao encontrado"
              ->  "Não encontrado"
app/tutor.py:2025  "lesson_unit_id nao existe no curriculum"
              ->  "lesson_unit_id não existe no currículo"
```

Nenhum teste dependia do texto antigo (`grep` em `tests/` → vazio) e a
suíte ficou em **870 passed** (mesmo número da base `c147693`).

A **pendência** em `docs/verificacao-v2.md` foi **trocada** por um
registro de "**CORRIGIDO no follow-up do todo 19**" — ela **não aponta
mais** para o todo 17 (dono inexistente). Nota adicional lá: as
mensagens equivalentes de `app/learning.py:241` e `app/learning.py:1161`
(`"Nao encontrado"`) **continuam sem acento** — o root só autorizou
`app/tutor.py`, e `app/learning.py` está no MUST NOT; ficam
registradas com arquivo:linha para quem for dono do backend.

## D2 — referência do débito O1 corrigida

`app/learning.py:1428-1443` → **`app/learning.py:1381-1430`** (a função
`_gravar_assignment`) com destaque para o **`UPDATE` de
`app/learning.py:1415-1429`** (que sobrescreve `assignment_json`,
`plan_id`, `unit_id` e `step_id` da sessão **já aberta** → as
`occurrence_id` antigas ficam órfãs). Conferido no arquivo real da
branch.

## D3 — prosa do runbook sobre o modo padrão (agora descreve o VIGENTE)

O parágrafo "**O MODO PADRAO NAO E READ-ONLY**" dizia que o modo padrão
"pode executar um `up`" — **parcialmente falso** hoje: em **v9** ele
**RECUSA** (confere em `scripts/audit_prod.sh:336-346`) e só executa o
`up` se o `user_version` **já** for o corrente. Reescrito para descrever
o comportamento **vigente**, mantendo o registro do comportamento
**anterior** como histórico (a linha do literal exigido, exigida pelo
aceite (2b), continua **intocada** e presente).

## D4 — justificativa do escopo corrigida

A frase "**`app/tutor.py` não é arquivo autorizado**" (que o verificador
apontou como **inferência**, já que o briefing do 19 não define lista de
arquivos autorizados) **sumiu**: 0 ocorrências. No lugar, o doc registra
que o **root autorizou** a correção e o **escopo** dela (só as 3
mensagens).

## D5 — TODAS as células da tabela de thresholds qualificadas

Verifiquei a tabela **inteira** (não só as 2 apontadas): **9** células
citavam "research"/"a pesquisa" sem a ressalva na **mesma** célula
(`PLAN_MIN_SRS_ITEMS`, `LEVEL_MIN_SESSIONS`, `LEVEL_MIN_ACCURACY_UP`,
`UNIT_SPACING_HOURS`, `UNIT_MIN_ATTEMPTS`, `PLATEAU_SESSIONS`,
`MAX_INTERRUPTIONS_PER_TURN`, `ERROR_FAMILY_PER_SESSION`,
`LADDER_RUNGS`). **Todas as 9** foram reescritas com a forma
`**heurística configurável** (a pesquisa sustenta a **direção** — … —,
**não** este número)`. A nota do bloco continua intacta.

## D6 — o QA agora morde um `compose up` cru em QUALQUER posição

O verificador provou que o QA antigo aceitava um `compose up` cru
inserido **logo abaixo** de uma linha já anotada (janela de 1 linha).

**Nova regra** em `qa_task19_runbook.sh`:

- **(a) LINHA DE COMANDO** (a linha, ignorando o `>` de blockquote e
  espaços, **começa** com `docker compose up`): a remessa ao gate tem de
  estar **NA PRÓPRIA LINHA**. **Sem janela** — um comando cru colado
  abaixo de uma linha anotada é **REPROVADO**.
- **(b) LINHA DE PROSA**: a remessa pode estar na própria linha **ou no
  PARÁGRAFO** (bloco delimitado por linha em branco) em que a linha
  está — a prosa é uma unidade coerente; a linha de comando não é.

**Controles negativos** (novo script `qa_task19_negativos.sh`, mutações
em **cópias temporárias** em `/tmp`, **nunca** na branch) — **todos
morderam**:

| Controle | Mutação | Resultado |
|---|---|---|
| baseline | nenhuma | QA **PASSA** (exit 0) |
| C1 | `compose up` cru **colado abaixo** de uma linha já anotada (§ 1) | **REPROVOU** (linha 28 COMANDO sem remessa) |
| C1b | `compose up` cru em trecho **nunca coberto** (§ 5) | **REPROVOU** (linha 190) |
| C2 | remover `--read-only` de um `audit_prod.sh` | **REPROVOU** |
| C3 | remover a dupla `--project … --allow-default-project` | **REPROVOU** |
| C4a | apagar um dos 12 checks do R8 | **REPROVOU** (11 checks, 2 "aparelho real") |
| C4b | re-rotular um check de aparelho real como FEITO | **REPROVOU** |
| C5 | restaurar `cat > /data/db/app.db` | **REPROVOU** (2b + 2c) |

O `qa_task19_falha.py` ganhou o bloco **(e)**: verifica que a R8 tem
**≥3** checks "NÃO VERIFICADO (aparelho real)" e que **nenhum** check de
aparelho real está rotulado FEITO.

## D7 — redação do gate na § 4 (Atualizar modelo)

A § 4 condicionava o gate a "se for a PRIMEIRA subida" — leitura
apressada, já que trocar o modelo **é** subir código novo sobre um banco
antigo. Reescrito: bloco de aviso **"o gate da seção 8 é OBRIGATÓRIO
(não é condicional)"**, com a frase "o gate precisa preceder QUALQUER
restart planejado" logo ali; o comando agora diz "o gate da secao 8 e
OBRIGATORIO antes deste comando". A mesma formulação foi aplicada ao
`up` do serviço `llm` (que não sobe a app, mas o
`restart: unless-stopped` do host pode).

## Pendências herdadas: rastreabilidade conferida

O contexto do root pede para verificar se **D6 / D7 / D8 / O1** estão
registradas de forma **rastreável** (arquivo:linha + descrição) e **sem
afirmar cobertura falsa**. Conferência:

- **D6** → `app/db.py:2339` (`vocab_due` conta `vocab.due_at`),
  `app/static/app.js:265` (a home consome), `app/plan.py:1361` (o plano
  lê `review_opportunities`). Registrado com os três pontos.
- **D7** → `app/plan.py:247-248` (o payload devolve os **dois** números),
  `app/plan.py:327` (a fórmula). **Detalhe novo**: o título da home que
  escolhe o `meta_dia_min` está na branch `feature/w3-todo13`
  (`app/static/app.js:3646`) e **ainda NÃO está mergeado** nesta branch
  — a divergência é **latente** aqui, não visível nesta árvore.
- **D8** → `erro.dados` está em `feature/w3-todo13`
  (`app/static/app.js:661` e `:3711-3712`), **também não mergeado**.
- **O1** → `app/learning.py:1381-1430` / `UPDATE` em `:1415-1429`.
- Nenhum dos checks 1–9 **afirma** cobertura do caso O1 (a ressalva
  explícita foi mantida).

## Commits do follow-up

- `f6f5d53` — `docs: acerta as pendências do runbook, do verification e os acentos do backend`
  (app/tutor.py, docs/curriculum.md, docs/runbook.md,
  docs/verificacao-v2.md, os 3 scripts de QA + o novo
  `qa_task19_negativos.sh`)
- (commit da evidência e desta nota, com a **mesma** mensagem)

**Nenhum `git reset --amend`** — nenhum commit anterior foi reescrito.

## Comandos de verificação do follow-up

| Comando | Resultado |
|---|---|
| `bash .omo/evidence/plano-estudo-real/qa_task19_runbook.sh` | TODOS OS CHECKS PASSARAM (exit 0) |
| `python3 .omo/evidence/plano-estudo-real/qa_task19_checks.py` | 12 checks, 3 "aparelho real" (exit 0) |
| `python3 .omo/evidence/plano-estudo-real/qa_task19_falha.py` | CENARIO DE FALHA PASSOU (exit 0) |
| `bash .omo/evidence/plano-estudo-real/qa_task19_negativos.sh` | TODOS OS CONTROLES NEGATIVOS MORDERAM (7/7) |
| `python3 -m pytest tests/ -q` | **870 passed** (195 s) — igual à base `c147693` |
| `bash scripts/audit_prod.sh --read-only` | exit 0, `verdict_pass=True`, **ZERO** up/stop/down/exec |
| `git diff c147693..HEAD -- app/tutor.py` | **3 linhas**, só texto de mensagem |
| `git diff --diff-filter=D --name-only c147693..HEAD` | vazio (nenhum arquivo deletado) |
| `git diff --stat c147693..HEAD -- docs/model-decision.md` | vazio (intocado) |

## Cleanup

- As mutações dos controles negativos foram feitas em
  `/tmp/opencode/task19-neg/` e removidas no fim do script.
- A auditoria rodou **sempre** com `--read-only` e `--out` para
  `/tmp/opencode/task19-followup-audit.json` (fora do repo).
- Nenhum container de produção tocado, nenhuma porta de produção
  alterada, nenhum `down -v`, nenhum `prune`, nenhum download de
  modelo/imagem.
- **Nenhum dado real de aluno** em log, fixture ou evidência.

## Higiene dos scripts de QA — 2026-12-15

Os 6 scripts `qa_task19_*` (`.py`/`.sh`) foram **MOVIDOS** de
`.omo/evidence/plano-estudo-real/` para **`.omo/qa/`** via `git mv`
(mesmo nome, modo de arquivo preservado, histórico preservado):

| De | Para |
|---|---|
| `.omo/evidence/plano-estudo-real/qa_task19_checks.py` | `.omo/qa/qa_task19_checks.py` |
| `.omo/evidence/plano-estudo-real/qa_task19_evidence.sh` | `.omo/qa/qa_task19_evidence.sh` |
| `.omo/evidence/plano-estudo-real/qa_task19_falha.py` | `.omo/qa/qa_task19_falha.py` |
| `.omo/evidence/plano-estudo-real/qa_task19_runbook.sh` | `.omo/qa/qa_task19_runbook.sh` |
| `.omo/evidence/plano-estudo-real/qa_task19_negativos.sh` | `.omo/qa/qa_task19_negativos.sh` |
| `.omo/evidence/plano-estudo-real/qa_task19_followup.sh` | `.omo/qa/qa_task19_followup.sh` |

### A substituição do termo sensível

- `.omo/qa/qa_task19_checks.py:147` — **antes**: um `INSERT` cru na
  tabela `users` listando as 4 colunas (`nome`, `email`, a coluna de
  credencial e `criado_em`), seguido de um
  `SELECT id FROM users WHERE email=?` para recuperar o `uid`.
  **Depois**: o usuário passa a ser inserido pela **API pública**
  `db.create_user("QA", "qa-task19@example.local", "x")`, que devolve o
  `uid` direto.
  **Por que**: o nome da coluna de credencial é o nome **REAL** em
  `app/db.py:794` (`CREATE TABLE users`) — um placeholder literal
  (`<hash da credencial>`) no SQL produziria `no such column` e
  quebraria o check 5. Pela API pública o nome da coluna fica em
  `app/db.py`, fora do script de QA, e o check continua provando
  **exatamente o que provava**: existe um usuário com `uid` próprio,
  pronto para o plano do dia ser construído duas vezes.
  A evidência probatória foi conferida por **diff byte a byte** da
  saída do script antigo (no diretório antigo) vs. o novo:
  **saída IDÊNTICA** (12 checks, 3 "aparelho real", exit 0).

### O ajuste de caminho (consequência da mudança de profundidade)

`.omo/qa/` é **um nível** mais raso que `.omo/evidence/plano-estudo-real/`,
então as referências internas ao diretório foram ajustadas (e só elas):

| Arquivo | Antes | Depois |
|---|---|---|
| `qa_task19_checks.py:21` | `Path(__file__).resolve().parents[3]` | `...parents[2]` |
| `qa_task19_falha.py:15` | `Path(__file__).resolve().parents[3]` | `...parents[2]` |
| `qa_task19_runbook.sh:5` | `$(dirname "$0")/../../..` | `$(dirname "$0")/../..` |
| `qa_task19_evidence.sh:6` | `$(dirname "$0")/../../..` | `$(dirname "$0")/../..` |
| `qa_task19_followup.sh:8` | `$(dirname "$0")/../../..` | `$(dirname "$0")/../..` |
| `qa_task19_negativos.sh:9` | `$(dirname "$0")/../../..` | `$(dirname "$0")/../..` |

As auto-referências (`bash .omo/evidence/plano-estudo-real/qa_task19_*`)
dos scripts `evidence.sh` / `followup.sh` / `negativos.sh` passaram a
`.omo/qa/qa_task19_*`. No `negativos.sh`, o **sandbox** temporário em
`/tmp/opencode/task19-neg/` passou a espelhar o layout novo
(`.omo/qa/` em vez de `.omo/evidence/plano-estudo-real/`), para que a
resolução da raiz continue caindo na raiz do sandbox.

### Comandos de verificação (pós-move)

| Comando | Resultado |
|---|---|
| `bash .omo/qa/qa_task19_runbook.sh` | TODOS OS CHECKS PASSARAM (exit 0) |
| `python3 .omo/qa/qa_task19_checks.py` | 12 checks, 3 "aparelho real" (exit 0) — saída **idêntica** à do script no diretório antigo |
| `python3 .omo/qa/qa_task19_falha.py` | O CENARIO DE FALHA PASSOU (exit 0) |
| `bash .omo/qa/qa_task19_negativos.sh` | TODOS OS CONTROLES NEGATIVOS MORDERAM (7/7) |
| `grep -rniE "<padrao do aceite 6>" .omo/qa/` | **0 ocorrências** (exit 1) |

Nenhum arquivo de produto (`app/`, `scripts/`, `docs/`, `tests/`,
`compose.yaml`, `Dockerfile`, `requirements.txt`, `.env`) foi tocado,
e nenhuma evidência `.txt` de `.omo/evidence/plano-estudo-real/` foi
alterada.

