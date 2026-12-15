# Runbook operacional — ingles-ia-local (LAN, Docker local)

Stack deste projeto: app (web/voz, porta **3100**) + llm (Ollama do compose,
interno) rodando **nesta maquina**. Nao publica nada alem de 3100 e nao
depende de nuvem. Todos os comandos abaixo sao da **raiz do worktree/repo**
(a pasta que contem `compose.yaml`).

> **Portas PROIBIDAS — nunca tocar:** 3000, 443, 80, 8000 (producao: WAHA,
> nginx, OmniChat). Este projeto usa so **3100** (app; padrao bind
> `127.0.0.1:3100`, ver `.env.example`). O Ollama do host em 11434 e de
> outro servico: so se envia request p/ ele; **nunca** reiniciar ou
> reconfigurar `ollama.service` por este runbook.

## 1. Subir / descer / logs / saude

> **ATENCAO — a partir da v10 o `up` do projeto padrao E uma
> MIGRACAO.** O `app/main.py` chama `db.init_db()` no boot, e o
> `compose.yaml` tem `restart: unless-stopped` — logo **QUALQUER
> `compose up` do projeto padrao E uma migracao**. Antes de subir a
> stack, faca o **gate de deploy** da secao 8 (disco -> quiesce ->
> snapshot -> `--verify-gate --allow-migration` -> sobe). O
> `docker compose up` abaixo **so e valido** depois do gate valido.

```bash
cp .env.example .env          # 1a vez so, se nao existir .env (nunca commitar .env)
# gate de deploy ANTES do up (secao 8) — o `up` do projeto padrao E uma migracao
docker compose up -d --build  # sobe app + llm (Ollama, profile ollama) — EXIGE o gate da secao 8
docker compose ps             # app deve mostrar 127.0.0.1:3100->3100/tcp
curl -s http://127.0.0.1:3100/health   # {"status":"ok","llm":"reachable",...}
docker compose logs --tail 50 app     # logs da app
docker compose logs --tail 50 llm     # logs do llm do compose
```

Descer (para tudo do projeto, **sem** apagar volumes/dados):

```bash
docker compose down        # NUNCA -v aqui: -v apaga o SQLite e os modelos de voz
```

Subir de novo preserva a conta/banco (volume `dados_db`):

```bash
docker compose up -d   # o `up` do projeto padrao E uma migracao: se for a PRIMEIRA subida depois da migracao v10, faca o gate da secao 8 ANTES
curl -s http://127.0.0.1:3100/health
```

Paginas (R2): `/` = início, `/conversa` = chat com a tutora,
`/onboarding` = boas-vindas do primeiro acesso (login sem onboarding
concluído é mandado para lá). No startup o app aquece o modelo em
background (`warmup LLM` nos logs; timeout 180s, nunca bloqueia a
subida) para o primeiro chat não estourar o timeout a frio.
Desligar só para testes: `LLM_WARMUP=0`.

## 2. Conta p/ convidado (registro aberto na LAN) e fechar convites

Com `ALLOW_REGISTRATION=1` (padrao do `.env.example`), qualquer pessoa na
LAN cria a propria conta na tela de login ("criar conta"):

```bash
curl -s -X POST http://127.0.0.1:3100/api/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"nome":"Convidado","email":"convidado@exemplo.local","senha":"senha-forte-123"}'
# HTTP 201 + cookie de sessao; a partir dai a pessoa usa a UI normalmente.
```

Fechar registros novos (contas existentes continuam logando normal):

```bash
# no .env: ALLOW_REGISTRATION=0
docker compose up -d --force-recreate app   # recria o app ja com a flag nova — o `up` do projeto padrao E uma migracao: se for a PRIMEIRA subida depois da migracao v10, faca o gate da secao 8 ANTES
```

Efeito: `POST /api/auth/register` -> `403 Registro desabilitado` e
`POST /api/auth/login` de usuario existente -> `200` (provado por
`tests/test_auth.py::test_allow_registration_zero_with_existing_user_403`).
Excecao documentada: com `users=0` (nenhuma conta no banco) o bootstrap do
primeiro usuario continua permitido mesmo com a flag em 0.

Reabrir convites: `ALLOW_REGISTRATION=1` no `.env` + o mesmo
`docker compose up -d --force-recreate app` (o `up` do projeto padrao E
uma migracao: se for a PRIMEIRA subida depois da migracao v10, faca o
gate da secao 8 ANTES).

Expose na LAN inteira (opcional, so em rede confiavel — sessao viaja por
HTTP sem `Secure`): no `.env`, `BIND_ADDR=0.0.0.0` + `docker compose up -d`
(o `up` do projeto padrao E uma migracao: se for a PRIMEIRA subida depois
da migracao v10, faca o gate da secao 8 ANTES).
Fora da LAN confiavel isso NAO deve ser feito (exigiria HTTPS, fora de
escopo).

**Semantica do `BIND_ADDR` (inalterada)**: padrao `127.0.0.1` (so o PC
acessa). Mudar p/ `0.0.0.0` expoe na LAN inteira — e so um passo
OPCIONAL do operador, ver `docs/android.md`. Para acesso Android COM
microfone (uso continuo), o caminho recomendado e Tailscale + HTTPS
sobre `127.0.0.1:3100` (`docs/android.md`, Opcao B), sem mudar o bind.

## 3. Backup / restore do SQLite (volume `dados_db`)

> Todo comando que le ou escreve no volume `dados_db` **do projeto
> padrao** (`ingles-ia-local`) precisa da **dupla**:
> `--project ingles-ia-local --allow-default-project`. **Sem a flag o
> script ABORTA** (o volume de producao so e lido com autorizacao
> explicita). O `--project` tambem e obrigatorio: sem ele o script
> aborta.

Backup rotineiro ONLINE (app rodando; a API do SQLite consolida o WAL):

```bash
scripts/backup-db.sh --check --project ingles-ia-local --allow-default-project
# gera backups/backup-YYYYMMDDHHMMSS.db (+ .sha256 e .meta.json)
```

Snapshot OFFLINE (app parada; e o snapshot do gate de deploy):

```bash
scripts/backup-db.sh --check-offline --project ingles-ia-local --allow-default-project
```

> Um backup **rotineiro** (mesmo ONLINE, `--check`) **NAO satisfaz o
> gate de deploy**: o gate exige quiesce vigente + snapshot tirado
> DEPOIS do quiesce (secao 8).

Restore — **exige autorizacao explicita do usuario**. A sobrescrita
direta do `.db` (`cat > /data/db/app.db`) **nao e mais o caminho
documentado**: o caminho oficial e o modo `--restore-real` do
`scripts/backup-db.sh --restore-real --project ingles-ia-local --allow-default-project`,
que exige **DUAS** autorizacoes (`ALLOW_RESTORE=1` no ambiente **e**
`--confirm-restore`), um quiesce vigente e um snapshot valido, e faz a
reposicao por swap atomico:

```bash
# 1) PARE a app (o script NUNCA para nada por conta propria)
docker compose -p ingles-ia-local stop app

# 2) marque o quiesce (so com a app parada)
scripts/backup-db.sh --mark-quiesced --project ingles-ia-local --allow-default-project

# 3) ENSAIO em copia (nunca escreve no volume real)
scripts/backup-db.sh --restore-drill --project ingles-ia-local --allow-default-project --snapshot backups/backup-YYYYMMDDHHMMSS.db

# 4) RESTORE REAL — as DUAS autorizacoes; a 2a e a confirmacao explicita
ALLOW_RESTORE=1 scripts/backup-db.sh --restore-real --project ingles-ia-local --allow-default-project --confirm-restore --snapshot backups/backup-YYYYMMDDHHMMSS.db

# 5) suba de novo (o `up` do projeto padrao E uma migracao: o gate da
#    secao 8 e valido aqui — o banco restaurado ja e o destino)
docker compose -p ingles-ia-local up -d app
curl -s http://127.0.0.1:3100/health
```

Troque `YYYYMMDDHHMMSS` pelo arquivo real em `backups/`. O script
resolve o volume pelo PROJETO Compose (config renderizado -> chave
logica `dados_db` -> nome real -> mountpoint): **nao** adivinhe o nome
do volume. O `--restore-real` faz a **reposicao por swap atomico** e
**nao** apaga o `.db` original antes de validar o snapshot
(`integrity_check`, `user_version` e digest logico conferidos antes da
troca).

## 4. Atualizar modelo (com gate de disco)

Os modelos do llm vem do diretorio do Ollama do host, montado **read-only**
no container (`/usr/share/ollama/.ollama/models:ro` no `compose.yaml`): o
container nao baixa modelo sozinho. Fluxo:

> **Trocar o modelo e subir CODIGO NOVO — o gate da secao 8 e
> OBRIGATORIO (nao e condicional).** O `--force-recreate` recria o
> container da app, e o startup executa `db.init_db()`: se o codigo novo
> subir sobre um banco antigo (v9), isso **e uma migracao**. Faca o gate
> **antes** do `up`. O **gate precisa preceder QUALQUER restart
> planejado** (secao 8.2).

```bash
scripts/check-budget.sh     # FAIL (exit!=0) se livres <25GiB ou imagens +15GiB
ollama pull <modelo:novo>   # NO HOST (servico existente), apos o gate acima
# no .env: TUTOR_MODEL=<modelo:novo>  (padrao atual: gemma4:12b, ver docs/model-decision.md)
# gate de deploy da secao 8 ANTES: disco -> quiesce -> snapshot -> --verify-gate --allow-migration
docker compose up -d --force-recreate app   # o `up` do projeto padrao E uma migracao: o gate da secao 8 e OBRIGATORIO antes deste comando
curl -s http://127.0.0.1:3100/health    # llm: reachable
```

Atualizar a **imagem** do llm = trocar o digest pinado em `compose.yaml`
(sempre a 0.33.2 — versoes novas quebram no bind `:ro`, ver comentario no
compose), rodar `scripts/check-budget.sh` antes/depois e
`docker compose up -d llm` (o `up` do projeto padrao E uma migracao: o
gate da secao 8 e OBRIGATORIO antes deste comando — o `up` do servico
`llm` nao sobe a app, mas o `restart: unless-stopped` do host pode
subir a app depois, e esse startup executa `db.init_db()`).

## 5. Parar tudo sem tocar producao

```bash
docker compose down         # so este projeto (compose.yaml desta pasta), sem -v
ss -tln | grep -E ':(3000|443|80|8000|3100) '   # conferencia: producao intacta, 3100 sumiu
```

Nunca: parar containers de outros projetos, editar nginx, mexer nas
portas da lista do topo, `docker compose down -v` neste projeto (apaga
contas/vocabulario SQLite e a cache de voz nos volumes).

## 6. Auditoria de nao-impacto em producao (Todo 11)

```bash
docker compose down            # opcional: com a stack parada, o "antes" e o baseline puro
./scripts/audit_prod.sh --read-only   # exit 0 = producao inalterada (UNICO modo de auditoria)
cat .omo/evidence/prod-audit.json
```

O script tira antes/depois de `ss -tln` (portas 3000/443/80/8000 identicas;
3100 somente no bind esperado `${BIND_ADDR:-127.0.0.1}`), de
`docker ps --format '{{.Names}} {{.Ports}}'` (containers alheios inalterados;
so o app publica a porta do compose e o llm nao publica nenhuma), de
`df -h /` (folga >= 25 GiB) e registra sha256 de `compose.yaml` + `docs/*.md`.

**`--read-only` é o único modo de auditoria.** No modo `--read-only` o
script **nao executa NENHUMA operacao de Compose** (nada de up/stop/
down/exec) e nao depende da stack estar de pe: com a stack de pe ele faz
o probe completo de `/health`; com a stack parada ele reporta o estado
observavel no host e marca como `SKIPPED (stack parada)` o que exige a
app no ar. Exit 0 nos dois estados.

**O MODO PADRAO NAO E READ-ONLY.** Ele faz as mesmas checagens estaticas
e so pode executar um `up` do projeto **se a migracao JA TIVER
ACONTECIDO** — o script le o `user_version` do banco resolvido pelo
mesmo mecanismo do `--verify-gate` (o gate da secao 8) e, em **v9**
(versao anterior a v10), **RECUSA**: nao sobe, nao migra, e imprime o
**unico caminho do runbook** (a secao 8). Se o `user_version` **ja** for
o da versao corrente (ou seja, a migracao ja aconteceu), ele executa o
`up` — e o `up` do projeto padrao executa `db.init_db()` no startup, ou
seja, **e uma migracao** (porem uma migracao ja aplicada, que a v10 faz
de forma idempotente). Por isso o modo padrao **nao e um caminho de
auditoria**: use sempre `./scripts/audit_prod.sh --read-only`.

> **Historico (nao e o comportamento vigente):** no estado anterior do repo o modo padrão (NÃO usar) fazia `compose up -d` sem `-p`; depois do gate do item (e2) do todo 12, em v9 o modo padrão RECUSA o `up` e aponta o único caminho do runbook. Ou seja: hoje o modo padrao **recusa** subir o projeto padrao — a frase acima descreve o que o script fazia **antes** do gate, e nao o que ele faz hoje.

Exit != 0 se qualquer porta de producao mudar, se aparecer mapeamento
alem do compose ou se o disco cair abaixo do gate.

## 7. Regressao de desempenho (Docker vs nativo)

```bash
docker compose up -d   # o `up` do projeto padrao E uma migracao: se for a PRIMEIRA subida depois da migracao v10, faca o gate da secao 8 ANTES
./scripts/bench_docker.sh --out .omo/evidence/bench-docker.json
# exit 0 = perda tok/s <=10% e TTFT pior <=25% (nativo re-medido na mesma
# sessao) + co-residencia LLM+whisper em cuda-ok ou fallback-cpu-pos-oom
# logado. ./scripts/bench_docker.sh --simulate-slow deve sair !=0 (gate).
```

## 8. Gate de deploy da migracao v10 (a ordem e FIXA)

**Por que existe:** o `app/main.py` chama `db.init_db()` no boot da app.
Logo, **QUALQUER `compose up` do projeto padrão É uma migração** — e o
`compose.yaml` tem `restart: unless-stopped`, entao **QUALQUER restart**
do container da app (inclusive um **crash** ou um **boot do host**)
tambem executa `db.init_db()` e portanto tambem e uma migracao. Por
isso: **o gate precisa preceder QUALQUER restart planejado**.

**A ORDEM FIXA (nao troque a ordem, nao pule etapa):**

1. **Disco ≥ 25 GiB livres** (`df -B1 --output=avail /`, em BYTES
   EXATOS — `df -BG` arredonda para cima e passaria com 24,9 GiB).
   Sem espaco, nada e feito.
2. **Quiesce confirmado** — a app **parada** e as **escritas
   bloqueadas**. O script **nunca** para nada por conta propria:
   o operador para a stack e depois marca o quiesce, que grava a
   "geracao de parada" do container (se o container reiniciar depois, o
   marcador e invalidado e o gate recusa).
3. **Snapshot offline verificado** — tirado **DEPOIS** do quiesce
   (`--check-offline`), com `integrity_check=ok`, `sha256` gravado e
   `.meta.json` ligado ao projeto/volume/`DB_PATH` de origem.
4. **`scripts/backup-db.sh --verify-gate --project <proj> --allow-migration`**
   — este e o **PRODUTOR DA DECISAO**: exit 0 = gate valido (a
   migracao esta autorizada), exit != 0 = **recusa** (nada foi migrado,
   nada foi subido). Ele confere disco, quiesce vigente, checksum,
   `user_version` e digest logico da origem e da copia. No **projeto
   padrao** a linha completa e
   `scripts/backup-db.sh --verify-gate --project ingles-ia-local --allow-default-project --allow-migration`
   (sem `--allow-default-project` o script ABORTA).
5. **Migracao autorizada** — so depois do exit 0 do `--verify-gate`.
6. **Sobe** a stack.

> **Um backup ROTINEIRO anterior ao quiesce NAO satisfaz o gate.** O
> snapshot do gate precisa referenciar o quiesce **vigente** (o
> `.meta.json` carrega o `quiesce_id`); um `--check` (online) ou um
> `--check-offline` tirado **antes** do quiesce e recusado pelo
> `--verify-gate`.

### 8.1 O roteiro completo (projeto padrao)

```bash
# 1) espaco em disco (gate de 25 GiB, em bytes exatos)
df -B1 --output=avail /

# 2) PARE a app (o script NUNCA para nada por conta propria)
docker compose -p ingles-ia-local stop app

# 3) marque o quiesce (disco + app parada + user_version esperado)
scripts/backup-db.sh --mark-quiesced --project ingles-ia-local --allow-default-project

# 4) snapshot offline (depois do quiesce)
scripts/backup-db.sh --check-offline --project ingles-ia-local --allow-default-project

# 5) PRODUTOR DA DECISAO: sem gate valido, ele RECUSA
scripts/backup-db.sh --verify-gate --project ingles-ia-local --allow-default-project --allow-migration
# exit 0 = "GATE PASS" = a migracao esta autorizada

# 6) sobe (o `up` do projeto padrao E uma migracao — e agora esta autorizada)
docker compose -p ingles-ia-local up -d
curl -s http://127.0.0.1:3100/health
```

> A flag `--allow-default-project` e **obrigatoria** no projeto padrao:
> sem ela o script **ABORTA** ("o volume de producao so e lido com
> autorizacao explicita"). O `--project` tambem e obrigatorio.

### 8.2 O restart automatico (leia antes de QUALQUER restart planejado)

O `compose.yaml` tem `restart: unless-stopped` nos servicos. Isso
significa que **um crash da app, um `docker compose restart`, um
`docker compose up` de manha (uma migracao: exige o gate da secao 8) ou
o proprio boot do host** voltam a subir o container — e o startup executa
`db.init_db()`, que aplica a migracao pendente. Portanto:

- **o gate precisa preceder QUALQUER restart planejado** — e o
  `docker compose up` de manha (ou de um boot do host) tambem e um
  `up` do projeto padrao, logo **exige o gate** da secao 8;
- um restart **nao** planejado (crash, boot do host) **nao tem** gate:
  por isso a migracao e **idempotente** (`app/db.py` roda a migracao
  versionada v9->v10 dentro de transacao explicita) e por isso o
  gate de deploy existe para o caso em que o codigo **novo** sobe
  sobre um banco **antigo**;
- em caso de duvida, rode
  `scripts/backup-db.sh --verify-gate --project ingles-ia-local --allow-default-project --allow-migration`
  — ele recusa se faltar etapa.

### 8.3 Rollback da migracao v10 (se a migracao falhar)

Se a migracao falhar **no meio** (o `db.init_db()` levanta excecao),
o banco fica no estado anterior (a migracao e transacional e
idempotente) e a app **nao sobe**. O caminho de rollback:

1. **Diagnostique primeiro**:
   `scripts/backup-db.sh --resolve-target --project ingles-ia-local --allow-default-project`
   mostra o alvo (projeto, volume, `DB_PATH`) e o `user_version` do banco.
2. **Ensaie em COPIA** (nunca escreve no volume real):
   `scripts/backup-db.sh --restore-drill --project ingles-ia-local --allow-default-project --snapshot backups/backup-YYYYMMDDHHMMSS.db`.
   O ensaio compara o digest logico da copia com o da origem de
   origem e **recusa** se divergirem.
3. **Restore real — so com autorizacao explicita do usuario**:
   `ALLOW_RESTORE=1 scripts/backup-db.sh --restore-real --project ingles-ia-local --allow-default-project --confirm-restore --snapshot backups/backup-YYYYMMDDHHMMSS.db`.
   Sao **DUAS** autorizacoes (`ALLOW_RESTORE=1` no ambiente **e**
   `--confirm-restore` na linha de comando), alem do quiesce vigente
   e do snapshot valido. A reposicao e por **swap atomico**.
4. **Regra dura: nao restaurar sobre o volume real sem autorizacao do
   usuario.** Sem a autorizacao explicita, o caminho documentado e o
   `--restore-drill` (em copia) e o diagnostico — nunca a sobrescrita
   do banco de producao.

```bash
# rollback da migracao v10 — com autorizacao EXPLICITA do usuario
ALLOW_RESTORE=1 scripts/backup-db.sh --restore-real --project ingles-ia-local --allow-default-project --confirm-restore --snapshot backups/backup-YYYYMMDDHHMMSS.db
docker compose -p ingles-ia-local up -d app
curl -s http://127.0.0.1:3100/health
```

> **Nao** sobrescreva o `.db` do volume real por `cat`/`cp` avulso: o
> caminho oficial e o `--restore-real` (swap atomico + validacao de
> `integrity_check`, `user_version` e digest logico antes da troca).
