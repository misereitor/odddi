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

```bash
cp .env.example .env          # 1a vez so, se nao existir .env (nunca commitar .env)
docker compose up -d --build  # sobe app + llm (Ollama, profile ollama)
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
docker compose up -d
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
docker compose up -d --force-recreate app   # recria o app ja com a flag nova
```

Efeito: `POST /api/auth/register` -> `403 Registro desabilitado` e
`POST /api/auth/login` de usuario existente -> `200` (provado por
`tests/test_auth.py::test_allow_registration_zero_with_existing_user_403`).
Excecao documentada: com `users=0` (nenhuma conta no banco) o bootstrap do
primeiro usuario continua permitido mesmo com a flag em 0.

Reabrir convites: `ALLOW_REGISTRATION=1` no `.env` + o mesmo
`docker compose up -d --force-recreate app`.

Expose na LAN inteira (opcional, so em rede confiavel — sessao viaja por
HTTP sem `Secure`): no `.env`, `BIND_ADDR=0.0.0.0` + `docker compose up -d`.
Fora da LAN confiavel isso NAO deve ser feito (exigiria HTTPS, fora de
escopo).

**Semantica do `BIND_ADDR` (inalterada)**: padrao `127.0.0.1` (so o PC
acessa). Mudar p/ `0.0.0.0` expoe na LAN inteira — e so um passo
OPCIONAL do operador, ver `docs/android.md`. Para acesso Android COM
microfone (uso continuo), o caminho recomendado e Tailscale + HTTPS
sobre `127.0.0.1:3100` (`docs/android.md`, Opcao B), sem mudar o bind.

## 3. Backup / restore do SQLite (volume `dados_db`)

Backup (copia o banco de dentro do container, sem parar nada):

```bash
scripts/backup-db.sh        # gera backups/app-YYYYMMDDHHMMSS.db
```

Restore (sobrescreve o banco pelo backup; app parado durante a troca):

```bash
docker compose stop app
docker run --rm -i -v ingles-ia-local_dados_db:/data/db ingles-ia-local-app \
  sh -c 'cat > /data/db/app.db' < backups/app-YYYYMMDDHHMMSS.db
docker compose up -d app
curl -s http://127.0.0.1:3100/health
```

Troque `YYYYMMDDHHMMSS` pelo arquivo real em `backups/`. Se o nome do
volume do seu checkout for outro (`docker volume ls | grep dados_db`
mostra), use esse nome. Fazer backup antes de restore/update.

## 4. Atualizar modelo (com gate de disco)

Os modelos do llm vem do diretorio do Ollama do host, montado **read-only**
no container (`/usr/share/ollama/.ollama/models:ro` no `compose.yaml`): o
container nao baixa modelo sozinho. Fluxo:

```bash
scripts/check-budget.sh     # FAIL (exit!=0) se livres <25GiB ou imagens +15GiB
ollama pull <modelo:novo>   # NO HOST (servico existente), apos o gate acima
# no .env: TUTOR_MODEL=<modelo:novo>  (padrao atual: gemma4:12b, ver docs/model-decision.md)
docker compose up -d --force-recreate app
curl -s http://127.0.0.1:3100/health    # llm: reachable
```

Atualizar a **imagem** do llm = trocar o digest pinado em `compose.yaml`
(sempre a 0.33.2 — versoes novas quebram no bind `:ro`, ver comentario no
compose), rodar `scripts/check-budget.sh` antes/depois e
`docker compose up -d llm`.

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
./scripts/audit_prod.sh        # exit 0 = producao inalterada
cat .omo/evidence/prod-audit.json
```

O script tira antes/depois de `ss -tln` (portas 3000/443/80/8000 identicas;
3100 somente no bind esperado `${BIND_ADDR:-127.0.0.1}`), de
`docker ps --format '{{.Names}} {{.Ports}}'` (containers alheios inalterados;
so o app publica a porta do compose e o llm nao publica nenhuma), de
`df -h /` (folga >= 25 GiB) e registra sha256 de `compose.yaml` + `docs/*.md`.
Ele e read-only em producao: o unico efeito e o `docker compose up -d`
deste projeto (idempotente). Exit != 0 se qualquer porta de producao mudar,
se aparecer mapeamento alem do compose ou se o disco cair abaixo do gate.

## 7. Regressao de desempenho (Docker vs nativo)

```bash
docker compose up -d
./scripts/bench_docker.sh --out .omo/evidence/bench-docker.json
# exit 0 = perda tok/s <=10% e TTFT pior <=25% (nativo re-medido na mesma
# sessao) + co-residencia LLM+whisper em cuda-ok ou fallback-cpu-pos-oom
# logado. ./scripts/bench_docker.sh --simulate-slow deve sair !=0 (gate).
```
