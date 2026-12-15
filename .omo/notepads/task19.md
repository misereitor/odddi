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
