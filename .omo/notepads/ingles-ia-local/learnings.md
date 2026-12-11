# learnings — ingles-ia-local

## Todo 1 (bench modelo/runtime, 2026-12-11, worktree ingles-ia-local-wave1)
- Vencedor local: gemma4:12b Q4_K_M (unico elegivel: rubrica 16/20 med3, VRAM 8601MiB ctx8192, TTFT ~108ms, tok/s ~38). Default runtime = Ollama (llama.cpp docker-run tok/s -0.5% vs Ollama, regra exige +15%).
- Ollama /api/generate com gemma4 (thinking): sem "think":false, response vem vazio (thinking consome num_predict) — TTFT/score zerados. think:false nao quebra modelos sem thinking.
- llama.cpp docker-run gemma4:12b texto-only sobe SEM --mmproj (projector opcional nao e exigido p/ chat texto); script mantem fallback mmproj.
- Dir real de modelos: systemctl show ollama User=ollama -> home /usr/share/ollama -> /usr/share/ollama/.ollama/models (manifests/.../library/<modelo>/<tag> -> layer model -> blobs/sha256-<digest>).
- Imagem llama.cpp ja local: ghcr.io/ggml-org/llama.cpp:server-cuda@sha256:5bb779a449a18d... (sem pull).
- VRAM ctx8192 Ollama: qwen2.5:14b 10049, ministral-3:14b 10009, gemma3:12b 9265, gemma4:12b 8601, gemma4:e4b 4455 MiB. gemma4:e4b e o mais rapido (75 tok/s) mas rubrica 11/20 (cognato_falso 1/4) barra.
- Rubrica: qwen2.5 acerta explanation_pt (20/20) mas parafraseia correcoes (similaridade>=0.8 so 2/20) — detector de similaridade e o gargalo, nao o PT. Ministral falha tudo (1/20).
- Binario nativo llama.cpp b13171 ubuntu-cuda-12.8 exige GLIBC_2.38/GLIBCXX_3.4.32; host Ubuntu 22.04 (GLIBC 2.35) incompativel — desvio registrado, docker-run rotulado.

## Todo 2 (esqueleto Compose GPU/health/tetos, 2026-12-11, worktree ingles-ia-local-wave1)
- ollama/ollama:latest (0.40.21) QUEBRA no bind :ro do dir. de modelos do host: exige mkdir manifests-v2 (read-only) e /api/tags retorna 500 (container Up mas llm:down — assert JSON pegou). Pin correto = 0.33.2 (mesma versao do servico do host) @sha256:020e4134...: le manifests/ read-only, lista os 10 modelos, GPU ok. Nunca deixar versao nova de container escrever/migrar o dir do host 0.33.2.
- GPU no Compose v2: deploy.resources.reservations.devices (driver nvidia, count all, capabilities [gpu]) funciona fora de swarm neste host (runtimes incluem nvidia); provado por nvidia-smi -L dentro do llm, /dev/nvidia* no app e host nvidia-smi com o llama-server do container a 8520MiB durante generate (ollama ps: gemma4:12b 8.4GB 100% GPU ctx8192).
- Health resiliente: GET /health sempre HTTP 200, ping /api/tags timeout=2s (urllib stdlib, sem httpx). Porta morta -> down em 0.03s; blackhole -> down em 2.06s; RestartCount=0 nos 2 casos.
- Baseline de disco p/ check-budget: Todo 1 nao registrou `docker system df`; baseline registrado no Todo 2 antes do pull = LayersSize 107863233862 bytes (2026-12-11T15:52:29Z) + df 100379926528 livres. Script le LayersSize exato via API (curl unix socket) com fallback parse humano.
- profiles: ["${COMPOSE_PROFILES:-ollama}"] NAO ativa o profile sem env (provado em compose minimo) — default real exige .env (copia do .env.example) ou --env-file; mantido o desenho do plano.
- llm-llama (profile opcional) validado so com config -q/services; nao subido neste todo.

## Todo 3 (auth local + sessoes, 2026-12-11, worktree ingles-ia-local-wave2)
- sqlite3 stdlib (sem SQLAlchemy) + pbkdf2_hmac sha256 600k/salt16B stdlib: imagem continua enxuta; host e container passam 17 testes em ~4-5s.
- Sessao opaca: token_urlsafe(32), banco so sha256(token) (hex 64), expira 30d checada por auth com delete-on-expire; cookie HttpOnly/SameSite=lax/Path=/ sem Secure (escopo LAN HTTP declarado no codigo e no .env.example).
- pytest BINARIO dentro do container nao poe WORKDIR no sys.path (host `python -m pytest` poe): test_auth.py faz sys.path.insert(parent.parent) antes de importar app — necessario p/ `docker compose exec app pytest tests/test_auth.py -q` exato do plano.
- Rate-limit em memoria por IP (10 falhas/15min -> 429; sucesso nao conta) com auth.reset_rate_limits() p/ isolamento de teste; ALLOW_REGISTRATION lido por request (monkeypatch em teste funciona sem restart).
- Logout invalida SO o token apresentado: register+login na sequencia criam 2 sessoes; logout apaga a do cookie atual (testado), a outra so expira em 30d.

## Todo 5 (learning/SRS, 2026-12-11, worktree ingles-ia-local-wave2)
- Schema v2 por CREATE TABLE/INDEX IF NOT EXISTS + PRAGMA user_version=2: migra banco v1 do volume sem tocar users/sessions (provado live: user_version 2, users_total 6 incl. residuo). init_db idempotente testado 2x.
- Hook Todo 4 sem LLM: db.persist_message_exchange(user_id, conv, content_en, reply_en?, correction?, new_vocab?) persiste user(+assistant+correction ligada ao assistant+vocab upsert) na MESMA transacao; sem reply_en salva so msg do aluno. Router aceita vocab {word,translation_pt} e {en,pt} do contrato Todo 4.
- Dedup vocab: word normalizada strip+lower + UNIQUE(user_id,word) COLLATE NOCASE; duplicado atualiza traducao/exemplo mas NAO reseta estado SRS. SM-2 simplificado grade 0..3 em db.review_vocab (erro: rep0/due=now relearn imediato documentado; acerto: 1d/6d/round(interval*ease), ease clamp min 1.3).
- Anti-enumeracao: helpers db levantam LookupError/retornam None p/ recurso de outro user, router traduz em 404 (nunca 403). Toda query filtra user_id da sessao; messages.user_id denormalizado p/ filtro direto.
- Suite learning+auth: 36 passed host e container (18 novos, DB temp por teste, asserts de rows DB alem de HTTP).

## Todo 4 (tutor conversacional + CEFR, 2026-12-11, worktree ingles-ia-local-wave2)
- Mock LLM realista e reutilizavel: tests/mock_llm_server.py (HTTPServer stdlib, Ollama-shape /api/chat) serve p/ fixture pytest (porta efemera em thread, LLM_BASE_URL via monkeypatch lido a cada chamada em app/tutor.py) E p/ QA live como sidecar docker na network do compose com override `LLM_BASE_URL=... docker compose up -d app` (shell > .env na interpolacao; verificado via `docker compose config`) — sem tocar o compose committed.
- Suite completa 53 passed host+container (tutor 19 + auth 18 + learning 16). Schema v4 = user_learning; os asserts `PRAGMA user_version == 3` de test_learning.py precisaram ir p/ 4 (unico toque fora da lista do todo, documentado no evidence).
- Smoke real gemma4:12b: 1a chamada a frio estourou o timeout de 60s do client (502 documentado, nada salvo); apos warmup (/api/generate direto, 14s) o chat real respondeu 200 em ~20s com JSON valido — o parser do tutor tolera JSON cercado por ```json```, formato que o modelo realmente devolveu numa chamada direta.
- SSE do chat: mensagens sao salvas ANTES de streamar e o payload `done` e identico ao JSON; provado em teste (tokens concatenam o reply_en) e live (curl -N, 2 pares de mensagens na sessao).

# learnings — ingles-ia-local

## Todo 8 (TTS dual, 2026-12-11)
- KokoroEngine: `synthesize()` segurando `threading.Lock` e chamando
  `_ensure_pipelines()` que pega o MESMO lock = deadlock silencioso na 1a
  sintese (processo em futex_wait, zero download, 20min). Sempre RLock
  quando um metodo publico chama outro que locka; o fake de teste nao pega
  isso — so a QA com engine real pega.
- `misaki[en]` baixa `en_core_web_sm` (spacy) EM RUNTIME p/ site-packages se
  ausente: furou o offline-LAN explodindo na 1a sintese. Bake na imagem
  (`python -m spacy download en_core_web_sm` no Dockerfile). Pesos do
  Kokoro continuam no volume modelos_voz (HF_HOME).
- torch no Dockerfile ANTES do requirements, da index CPU
  (`--index-url https://download.pytorch.org/whl/cpu torch==2.13.0+cpu`):
  sem isso o kokoro puxa torch PyPI com wheels CUDA (GBs). Gate de imagem
  ficou em 13.93/15 GiB — margem de ~1.1 GiB p/ builds futuros.
- Vozes HF (hexgrad/Kokoro-82M): af_* sao 11 femininas US (af_heart ok);
  pf_dora e a UNICA feminina PT-BR. Enumeracao em runtime via
  list_repo_files bateu com a API publica — ids do doc estao certos.
- PRE-EXISTENTE (nao e do Todo 8): tests/test_auth.py::test_tampered_token_401
  falha porque httpx 0.28.1 `cookies.set` sem domain cria segunda cookie e
  o header sai duplicado; servidor usa a valida (ultima) -> 200. auth.py
  intocado. Corrigir com domain="testserver" no set do teste.
- Chat 502 na 1a chamada com Ollama frio e o timeout de 60s do tutor no
  cold-load do gemma4 (pre-existente Todo 4): p/ QA de chat, aquecer o
  modelo antes ou aceitar ~21s quente. TTS nao participa disso.

## Todo 9 (frontend PT-BR, 2026-12-11, worktree ingles-ia-local-wave4)
- Guarda de pagina protegida NO SERVIDOR: / /plano /progresso sem cookie -> 302 /login em app/main.py (get_current_user). Cliente via /api/auth/me e so reforco. Teste com follow_redirects=False p/ assertar o redirect de verdade.
- STT nunca auto-envia: funcoes puras exportadas no app.js (sttNeedsConfirmation/canSendTranscript) decidem o bloqueio; needs_confirmation desabilita o botao de enviar a transcricao ate o clique "Confirmo o texto acima" (editar o texto nao confirma). Provado com node require() do app.js (guarda `typeof document` + module.exports).
- /api/progress real (Todo 5) usa streak_dias/total_correcoes/vocab_dominio/unidades_concluidas; a UI aceita tambem os aliases curtos (streak/correcoes/dominio/unidades) via pickProgress.
- Nao ha GET das tarefas do placement: o JS embute enunciados/opcoes SEM respostas (PLACEMENT_TASKS) e o servidor pontua. Se curriculum.json mudar, atualizar os dois.
- Seletor "API (teste)" do STT so aparece com provider_api_available=true de /api/stt/config (no compose padrao: false, oculto).
- E2E real 3100 com gemma4:12b aquecido: chat 56s, correction real, TTS en/pt wav RIFF dos dois lados; a frio a 1a chamada estoura os 60s do tutor (pre-existente). test_tampered_token_401 PASSOU neste ambiente (solo e na suite de 67), divergindo do brief — registrado no evidence sem tocar auth.py.

## Todo 10 (bench Docker vs nativo + runbook, 2026-12-11, worktree ingles-ia-local-wave4)
- Docker llm nao publica porta: bench alcanca pelo IP da rede interna (`docker inspect` via `docker compose ps -q llm`) — host roteia p/ bridge sem port-publish. Alternar nativo/docker exige descarregar o OUTRO lado via API keep_alive=0 a cada rep (2 modelos de 8.6GB nao co-residem p/ comparar) + warmup descartado por rep; tempo de carga do warmup vai p/ o JSON, nao p/ o TTFT.
- 1o load do llm do container apos down/up = 68.4s de warmup e rep0 TTFT 5444ms (blob 7.3GB frio do bind :ro), contra ~4.5s/113ms nas reps seguintes e no host. Mediana de 3 absorve, mas o OUTLIER deve ficar nos runs crus do JSON (foi o caso: docker TTFT [5444,113,113], mediana 113.1ms).
- /api/stt nao retornava device (so log "STT: transcrito device=..."): build_response ganhou campo aditivo `device` no Todo 10 p/ o bench provar cuda sem parsear log; fake de teste sem device -> null, contrato antigo intacto.
- Co-residencia real: gemma4:12b no compose (8551MiB) + whisper large-v3-turbo CUDA = 10759MiB total (RTX 3060 12288MiB), transcript exato em 2532ms, status cuda-ok. Margem ~1.5GiB — fallback cpu/int8 do Todo 6 continua necessario como rede de seguranca.
- Sem .env, `docker compose up` sobe SO o app (profile ollama inativo); runbook comeca com cp .env.example .env. Restore testado: stop app + `docker run --rm -i -v ingles-ia-local_dados_db:/data/db ingles-ia-local-app sh -c 'cat > /data/db/app.db'` restaura sem tocar o llm.
- Bench final: nativo 38.31 tok/s / 112.1ms vs docker 39.20 tok/s / 113.1ms (perda -2.31%, TTFT +0.92%) — contingencia host-gateway NAO necessaria, compose intacto. --simulate-slow (tok_s x0.5/TTFT x2 reportados, rotulado) sai EXIT=1: gate morde sem baixar limiar.

## Todo 11 (hardening E2E + auditoria de nao-impacto, 2026-12-11, worktree ingles-ia-local-wave4)
- Causa-raiz do flaky `test_tampered_token_401` CONFIRMADA por probe: container tem starlette 1.10.0 (host 0.52.1) e o TestClient do 1.x grava o cookie com domain `testserver.local`; `cookies.set` sem domain cria segunda cookie domain="" e o header duplicado resolve last-wins p/ a valida (200). Fix no harness: reusar o domain da cookie existente no set — verde nos 2 ambientes, assert 401 intacto, auth.py intocado. Log de aprendizado: pinar fastapi nao pina starlette; drift de major aceita isso silenciosamente.
- Campo aditivo de resposta (Todo 10: `device` no STT) quebra asserts de conjunto-exato de chaves de todos antigos (Todo 7): ao adicionar campo, auditar TODOS os asserts `set(body) ==` do repo. Fix foi incluir a chave + assert do valor ("api"), nao afrouxar p/ subset.
- `scripts/audit_prod.sh`: a comparacao antes/depois so prova algo se o "antes" for lido com a stack parada (ou o relatorio explicita antes==depois de pe). Parser de `ss -tln`: dados tem Local em parts[3] (o header e que parte "Local Address:Port" em 2 tokens) — ler parts[4] descarta tudo e produz igualdade trivial sobre None; conferir sempre os enderecos reais no JSON, nao so os booleanos.
- Porta 8000 nao estava ouvindo no host em nenhum snapshot (None==None): o criterio do audit e IGUALDADE antes/depois por porta, nunca presenca — relatorio guarda as listas reais por porta.
- Suite final: container 123 passed + 1 skipped (teste node do frontend; node nao existe na imagem slim, host roda: 124 passed). Persistencia provada por contagens SQL identicas (users 34/sessions 42/messages 31/vocab 14) apos down SEM -v + up. Degradacao live: llm parado via compose stop -> chat 502 PT amigavel, /health 200 llm=down, 0 Tracebacks nos logs; restart app revive.

## Redesign R1 (resiliencia de envio/layout/estados, 2026-12-11, worktree ingles-ia-local-redesign)
- `think:false` no payload Ollama do tutor e o ganho de latencia real: probe direto 24.12s/905tok -> 4.37s/156tok; via app 45.6-47.0s -> 3.6-5.5s (4/4 JSON valido). `num_predict:512` truncou 1/6 chats reais p/ fallback em JSON cru — teto seguro e 1024 (respostas uteis param em ~150-400tok; o teto e so anti-runaway).
- Autoplay virou estado unico persistido (`tutora.autoplay.v1`): ON toca voz E texto; copia PT plana sem jargao. `play()` rejeitado (politica do navegador) nao vira erro: bolha ganha "Toque para ouvir a tutora."
- Rascunho em localStorage e SO texto do aluno (chaves `tutora.*` auditaveis em teste; o antigo assert "zero localStorage" do Todo 9 foi substituido por allowlist de chaves — token continua proibido). Rascunho de transcricao serializa confidence/needs_confirmation p/ a gate sobreviver ao reload com confirmed=false.
- Layout chat: `body:has(main.pagina-chat)` 100dvh + `#chat-messages` overflow interno + composer sticky/safe-area — em 1280x720 mic/send bottom=589 (era 760). `:has` e suportado nos browsers atuais; sem ele o sticky ainda segura o composer.
- `carregarSessoes(somenteLista)`: init auto-abre a sessao salva ou a mais recente (lista vem ORDER BY atualizado DESC) e carrega historico; apos enviar, so atualiza o seletor. Cancelar envio = AbortController no fetch do chat; texto fica no campo+rascunho e retry re-checa `canSendTranscript` (retry nunca pula a gate).
- Suite host pos-R1: 129 passed (frontend 38 com tutor). Browser Playwright confirmou draft/autoplay persistidos, painel oculto h=0, erro de mic visivel no composer e fluxo enviar->cancelar->retry->reload com sessao 27 restaurada.

## Redesign R2 (onboarding, home /conversa, nivelamento valido, warmup, 2026-12-11, worktree ingles-ia-local-redesign2)
- Schema v6 = ALTER so-se-faltar via PRAGMA table_info (colunas em tabela existente nao saem de CREATE IF NOT EXISTS) + user_prefs numa linha por user. Legado v5 fica level_source NULL de proposito: `placement_taken` deriva de placement_taken_at OU source='placement'; PATCH manual troca a fonte mas PRESERVA o carimbo (teste foi feito != fonte atual). Teste de migracao com fixture v5 montada a mao (insert A2/meta20) prova preservacao + idempotencia.
- Placement incompleto: servidor devolve JSONResponse 400 {detail, missing:[indices]} (HTTPException com detail dict viraria {detail:{...}}, contrato errado). Missing por posicao em PLACEMENT_TASKS (p1..p8), frontend espelha com placementFaltantes() puro (strings ou {id,value}).
- Warmup: thread daemon no lifespan (timeout 180s; cold-load medido ~68-71s). Payload /api/generate {model,prompt:'hi',keep_alive:'30m'} — pos-warmup o 1o chat real foi 8.7s (think:false R1 ja quente). Logger do modulo (app.main) fica em WARNING no uvicorn e o INFO some do docker logs: usar logging.getLogger("uvicorn.error"). LLM_WARMUP=0 desliga — necessario nos fixtures que contam request do mock (race com invalid_once).
- Home/onboarding: guarda de onboarding no cliente busca /api/learning/profile (falha -> segue, nunca loop); pagina de onboarding e a unica excecao (marcador form-onboarding). Botao "Fazer teste rapido" do onboarding POSTa o onboarding antes de ir p/ /plano#placement, senao a guarda devolve o aluno.
- pickProgress nivel default virou null (fim da mascara A1): todo consumidor precisa tratar null (renderProgresso->"Nao definido ainda", plano via rotuloNivelPerfil(perfil), select so seta nivel valido). Missao cumprida sem regressao R1: draft/cancel/transcript-gate/autoplay/100dvh intactos, comprovados por suite 142 passed + Playwright (pendingUnit inglesia consumida no 1o envio e limpa so apos sucesso).
- Nav inferior fixa cobre o composer do chat (100dvh): em paginas-chat vira flex estatica via body:has(>main.pagina-chat); nas demais, main ganha respiro. 390px: nav w=390 h=53 medida no browser.

## Redesign R3 (conversa guiada, vozes, frases, resumo, 2026-12-11, worktree ingles-ia-local-redesign3)
- Schema v7 = ALTER user_prefs so-se-faltar (voice_en/voice_pt NULL); upsert usa sentinela _PRESERVE p/ vozes — omitir preserva, null EXPLICITO limpa (endpoint usa model_fields_set; onboarding antigo nao apaga voz salva). Bump quebra asserts user_version==6 (4 no total; 1 via variavel escapou de replace textual e so a suite pegou).
- Abertura guiada segue a regra R1 de persistencia: sessao+msg da tutora so apos LLM valido; opening salva SO assistant (user_message_id null no payload p/ nao quebrar a forma). repeat_en vai top-level E embutido no correction_json (so quando presente) — historico e pratica releem correction_json, e o teste R1 de igualdade body==salvo continua verde.
- Attempts: path deriva da ULTIMA attempt (latest-wins, teste R2 de rebaixamento preservado); o endpoint e quem nao rebaixa — started sobre unidade concluida devolve a attempt concluida sem gravar linha nova. completed=1/1 libera a proxima via mesma derivacao, sem tocar learning_path.
- Summary sem coluna nova: turnos=assistant (abertura conta 1), vocab=intersecao vocab(user) x textos da sessao INCLUINDO corrected do correction_json (sem isso o went corrigido nao aparecia), unit_id=null honesto (sessao nao guarda unidade; concluir usa contexto em memoria da pagina).
- Vozes: so af_* (11) + pf_dora sao entregaveis verificados no doc (am_*/pm_* NAO expostas); resolucao explicita(validada 400)>prefs(validada silenciosa)>env/default; TTS desligado valida explicita antes do 503 gracioso.
- Query params do pre-chat (?mode/scenario/topic, cards da home) SUPRIMEM o auto-open R1 da sessao mais recente naquela visita — sem isso a abertura guiada era anexada ao historico alheio. Pill de estado e funcao pura textoEstadoPill exportada (node testa as strings literais).
- Suite R3: host 169 passed, container 165+4 skipped (node). QA live real: abertura restaurante EN do gemma4, summary 3 turnos/2 correcoes batendo com 5 msgs, STT fixture en02 transcript exato, Playwright 12/12 com mic fake rotulado.

## Redesign R4 (PWA, privacidade, guia Android, verificacao final, 2026-12-11, worktree ingles-ia-local-redesign4)
- SW servido em /sw.js na raiz com header Service-Worker-Allowed: / (mount /static daria escopo errado). Estrategia: nunca intercepta /api/ nem nao-GET; navegacao network-first com fallback offline.html; estatico network-first atualizando cache v1. Icones PNG gerados por script stdlib (zlib/struct, segmentos p/ o M) — reproduzivel byte a byte (teste compara sha antes/depois de re-rodar).
- Linha viva da privacidade busca /api/stt/config + /health na pagina (funcao pura textoProviderPrivacidade testada em node nos 3 ramos). Sem endpoint de exclusao de conta: texto honesto "fale com o operador", sem botao inventado.
- `127.0.0.1` e contexto seguro (mic OK no PC); IP LAN http nao e. Banner de contexto inseguro na conversa + ancora /privacidade#android-access; logica pura deveMostrarAvisoContextoInseguro centralizada (=== false explicito, undefined nao mostra).
- Dockerfile nao copia .env.example/compose.yaml: teste de container que le os dois quebra FileNotFound — COPY adicionado. node ausente no container: testes node pulam via shutil.which (precedente; container fecha 178+5 skipped, host 183 passed).
- Playwright fake-mic (--use-fake-device-for-media-stream + --use-file-for-fake-audio-capture=en01.wav) abre gravacao/painel mas transcreve vazio nos builds headless-shell e chromium completo: dispositivo fake nao entrega fala — PARCIAL rotulado, nunca mic real. Denied so reproduz SEM --use-fake-ui-for-media-stream (a flag auto-concede).
- Silencio de 1s no whisper CUDA: 200 com transcricao alucinada ("Thank you.", conf 0.758) — tratado sem 500; lixo nao-audio: 400 PT amigavel. Flush de composer: max-height 60dvh+overflow resolve teclado 480px (443px estourava cortando Enviar em 390px).
- Suite R4: host 183 passed, container 178 passed + 5 skipped (node). E2E live: LLM real (correcao completa), STT fixture exata, TTS RIFF, placement 8/8 C1 API+UI, LLM-down com draft intacto, interrupt pill funcionando, restart app persistindo tudo. Pendente real: Android fisico (PWA instalavel + mic fisico via adb/Tailscale) — nao configurado no host por instrucao.

## Redesign R6 (portugues primeiro por padrao, modos persistidos, 2026-12-11, worktree ingles-ia-local-redesign6)
- Diagnostico honesto: pt_support JA era lido pelo prompt desde a R3, mas so modulava explanation_pt; a linha CRITICAL "reply_en ALWAYS English" anulava qualquer reply principal em PT. Modo nao existia (schema so ate v7, sem conversation_mode). Frontend so falava reply_en e o STT forcava lang=en.
- Schema v8 = so user_prefs.conversation_mode (ALTER se faltar, NOT NULL DEFAULT 'aprender'); reply_pt/phrase_en/main_lang do turno vivem embutidos no correction_json (com correcao) ou como metadados JSON em text_pt_explicacao (sem correcao) — padrao R3 do repeat_en, sem coluna nova em messages e sem inflar total_correcoes (que conta correction_json NOT NULL). text_en legado segue reply_en-ou-principal p/ asserts antigos passarem intactos.
- Parser R6 tolerante nos dois sentidos: exige UM reply nao-vazio (aprender so-PT e legado so-EN validos); phrase_en invalida vira null sem derrubar o payload. Mock virou mode-aware lendo "CONVERSATION MODE: X" do system prompt capturado (modo valid/invalid_once seguem reutilizaveis).
- OVERRIDE de pedido em PT e deteccao normalizada sem acentos no servidor (pediu_portugues exportado e testado); a UI nao precisa detectar — o servidor forca reply_pt REQUIRED naquele turno e devolve main_lang=pt, que o modeMainText respeita mesmo com modo salvo imersao.
- Colisao de nomes resolvida mantendo os dois: `mode` do chat continua free|guided (pre-chat R3) e o novo campo e conversation_mode (aprender|praticar|imersao) no chat, no onboarding e no perfil.
- Placeholder praticar/imersao: a copy sugerida continha a substring proibida "Escreva em inglês" (grep=0 exigido), entao a UI usa "Em inglês, se quiser — ou peça ajuda em português." — mesmo convite, source grep limpo.
- TTS segmentado na UI via POST /api/tts direto (buscarAudioDireto -> blob/objectURL) reusando o token/interrupt do R5; /api/tts/reply segue so nos botoes da correcao. Headers ao vivo: lang=en -> af_heart, lang=pt -> pf_dora, RIFF nos dois (curl e Playwright capturando POSTs reais).
- Suite R6: host 203 passed, container 196 passed + 7 skipped (node). QA live real: abertura PT, cafe com phrase_en, override PT, correcao "I work with systems" seguindo em PT, troca imersao<->aprender via API e UI com reload preservando seletor+historico PT, STT pt02 auto exato (conf 0.898) virando turno PT. Stack da main (projeto ingles-ia-local) foi recriada a partir do worktree p/ subir o codigo novo na 3100 — volumes compartilhados, dado v7 migrado p/ v8 ao vivo.

## Redesign R7 (conversa por voz continua com VAD, 2026-12-11, worktree ingles-ia-local-redesign7)
- Arquitetura vinculante = pipeline POR TURNOS no cliente (MediaRecorder+AnalyserNode/VAD -> /api/stt auto -> /api/chat auto -> TTS segmento principal -> guarda 500ms -> escuta), nunca streaming. Auto-envio sem confirmacao vale SO na continua (excecao documentada em codigo); o gate manual canSendTranscript/needs_confirmation nao foi tocado — provado por teste node + regressao R5/R6 na suite.
- Schema v9 minimo: messages.client_turn_id NULL + UNIQUE parcial (session_id, client_turn_id). Dedupe reconstroi o payload dos metadados embutidos R6 (correction_json ou JSON em text_pt_explicacao) — new_vocab nao persiste por mensagem e o reenvio devolve [], sem quebrar o contrato. Sem session_id nao ha chave: o 1o turno depende do lock do cliente ate a 1a resposta (limitacao declarada, nao escondida).
- VAD puro node-testavel (computeRMS/decideEndpoint/VadEndpointing): partida por limiar inicial, fim so com duracao>=400ms E pico>=limiar alto; blip/ruido vira silence-reject sem STT. Silencio puro parado nao gera evento por construcao — p/ o estado "Não consegui ouvir" aparecer em escuta muda foi preciso timeout de ociosidade (15s em Pode falar -> naoOuvi -> resume), senao o item 5 do QA nunca dispararia.
- tocarAudio/tocarTutor resolvem no play() (inicio), nao no fim: na continua a espera do fim da fala e um poll sobre falaTutoraEmAndamento/audioAtual + guarda de 500ms antes de reabrir o VAD; Interromper (token R5) faz esse poll sair na hora. PagFim manual do R5 precisou de guarda vozContinuaAtiva() p/ nao sobrescrever o pill da escuta.
- Botoes dentro de contêiner oculto: alternar so o botao nao adianta — o pai #voz-erro-acoes (retry/falar-de-novo) tambem precisa do toggle. A 1a corrida do LLM-down provou retry invisivel com estado de erro correto; fix de 1 linha + rerun verde.
- Fake-mic do Chromium completo (--use-file-for-fake-audio-capture) ENTROU fala de verdade desta vez (RMS do Analyser + MediaRecorder webm -> whisper): pt01.wav em loop com cabeca de 10s de silencio + 3s entre repeticoes deu 3 turnos automaticos (mesma frase — rotular sempre). O relogio do arquivo comeca no getUserMedia, nao no fim da abertura: cabeca de silencio dimensionada pela duracao medida do turno de abertura (~11s) e o que alinha o 1o segmento util.
- visibilitychange provado so com evento sintetico despachado + stream=null lido via window.voz; troca de aba REAL e tela bloqueada seguem device-pending (Android). Eco real idem: provado suspended/recording=false + 0 bolhas durante a fala, nunca acustica.
- Suite R7: host 213 passed (203+10), container 204 passed + 9 skipped (node). QA LLM-down: retry 1 apos restart falhou (LLM frio estoura os 60s do tutor) e o 2o clique com o MESMO client_turn_id concluiu exatamente 1 turno — o dedupe + a preservacao da transcricao aguentaram o cold start sem duplicar.
- R7-fix (corrida): catch de IntegrityError sozinho NAO basta p/ "LLM 1x" — dois POSTs simultaneos passam no lookup e nos dois chamam o LLM antes do insert estourar. O que garante mock==1 e lock por (user,sessao,turn_id) cobrindo lookup->LLM->save (turnos de chaves diferentes seguem paralelos; refcount evita vazamento). O catch vira rede p/ outro processo/worker, e so funciona bem porque o save virou par atomico (add_message_pair): o perdedor nunca ve aluno sem tutora. Teste concorrente com barreira + clientes separados precisa entrar sequencial (lifespan/login) e so disparar o POST junto.
