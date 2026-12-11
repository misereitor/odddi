# issues — ingles-ia-local

## Todo 1 (2026-12-11)
- Nativo llama.cpp pre-compilado oficial (b13171, ubuntu-cuda-12.8) INCOMPATIVEL com host Ubuntu 22.04 (GLIBC_2.38/GLIBCXX_3.4.32 ausentes). Timings llama.cpp do Todo 1 = docker-run (rotulado). Se IS-8 exigir nativo, precisa release p/ ubuntu 22.04 ou build local.
- gemma4:12b elegivel no limite: rubrica exatamente 16/20 e cognato_falso exatamente 2/4 — qualquer mudanca de prompt/detector nos Todos seguintes pode derrubar a elegibilidade; numeros estaveis em 6 rodadas medidas (Ollama+docker x3) mas margem zero.
- bin/llama/ (~800MB, tarballs+extraidos b13171) ficou no worktree gitignored como evidencia da tentativa nativa; pode ser apagado sem perda (digests em docs/model-decision.md e SHA256SUMS.txt).

## Todo 2 (2026-12-11)
- ollama/ollama:latest (0.40.21) incompativel com bind :ro (manifests-v2 -> /api/tags 500). Corrigido pinando 0.33.2 (versao do host) por digest; se um dia migrar o servico do host p/ >=0.40, o container precisa revalidar (e o :ro pode virar migracao do dir compartilhado — risco).
- `docker compose up` puro sem .env nao ativa profile ollama (llm nao sobe); fluxo exige copiar .env.example -> .env. Neste worktree ficou um .env local gitignored (copia do example, sem segredos, untracked) p/ o up puro funcionar; no merge p/ /opt/odddi ele nao vai junto (esperado: copiar de novo).
- Profile llama (llm-llama) so validado por config; health da app usa /api/tags (Ollama) — no modo llama o /health deve reportar down mesmo com llama-server vivo ate o Todo 4 adaptar a checagem por runtime.

## Todo 3 (2026-12-11)
- `docker compose up -d --build app` sozinho NAO sobe o llm (service sem dependencia); health reporta llm:down ate `docker compose up -d` (todos os services do profile). QA manual subiu os dois.
- Volume dados_db ficou com o usuario qa3@example.com da QA manual (1 user / sessao do register valida): nao e dado real, nao apagar volume sem decidir — merge/limpeza de volume e decisao do orquestrador.
- Starlette no container emite warning de depreciacao TestClient/httpx->httpx2 (cosmetico nos pins atuais).

## Todo 3 fix (2026-12-11)
- ALLOW_REGISTRATION/DB_PATH estavam so no .env.example, nao no compose.yaml: container via None e o default do codigo (1) vencia silenciosamente. Corrigido ligando as envs no services.app.environment; prova live com ALLOW_REGISTRATION=0 -> register 403 (users>0) e env do processo conferida.
- Timing de login vazava existencia de email (wrong-email ~2ms vs wrong-password ~85ms): verify dummy com pbkdf2 600k igualou (82-89ms vs 81-82ms live); regressao por spy de contagem, nao por relogio.

## Todo 5 (2026-12-11)
- Divergencia plano x summary do orquestrador registrada no evidence: plano l.140 pede sessions/messages(text_en)/vocab(en,pt)/grade0..5 e attempts; summary especifica conversations/messages(content_en)/corrections/vocab_items(word,translation_pt)/grade0..3 sem attempts. Seguido o summary (contrato do hook Todo 4); se verificador cobrar o plano literal, renomear/migrar sera outro passo.
- Volume dados_db segue com residuo dev: Todo 3 (qa3 etc) + QA5 (qa5a id5, qa5b id6, conv 1-2, vocab went). users_total 6 live. Nao apagado (sem -v); limpeza de volume = decisao do orquestrador.
- GET /api/conversations/{id}/messages retorna lista pura com corrections aninhadas por mensagem (sem envelope conversation/messages) — forma escolhida na ausencia de spec fechada; UI/Todo 9 deve consumir assim ou pedir ajuste.
- Script QA live: 1a query inline de injecao no container retornou 0 por bug de quoting do script (nao do produto); re-assert com script python via stdin confirmou 1 row literal e users intacta. Evidence registra os dois.

## Todo 5 rework plano-exato (2026-12-11)
- COLISAO `sessions`: a tabela de auth (Todo 3, token opaco) ja se chama `sessions`; a de aprendizado do plano virou `learning_sessions` (paths /api/sessions mantidos). Colisao tambem nos helpers db.create_session/get_session: auth usa (token_hash,...)/(token_hash), learning usa (user_id,titulo)/(user_id,id) — resolvido com dispatch por aridade/tipo nas funcoes publicas de db.py (documentado no modulo), sem editar app/auth.py. Todo 4 importa create_session(user_id,titulo) forma learning.
- DIVERGENCIA plano x summary resolvida a favor do plano (rework): fora conversations/corrections/vocab_items/grade0..3/persist_message_exchange; dentro learning_sessions/messages(text_en,correction_json)/vocab(en,pt)/attempts/grade0..5/backup-db.sh. Migracao v2->v3 droppa tabelas v2 (dev/QA descartavel), users/sessions intactos, user_version fim=3 (provado live no volume).
- Grade 3 (plano silencioso): escolha documentada rep+1/intervalo1d/ease-0.2 clamp1.3; grade<=2 ease inalterado. Acceptance so fixa grade5/grade0/grade9.
- Volume dados_db: apos rework users_total=8 (inclui qa6a id7/qa6b id8 + residuo anterior); tabelas v2 do volume foram dropadas pela migracao v3 no boot (esperado, sem dados reais). Backup QA gerado e removido no cleanup; script recria sob demanda.

## Todo 4 (2026-12-11)
- Timeout do client LLM fixo em 60s (contrato do todo): a 1a chamada a frio (load do gemma4:12b + geracao) passou de 60s -> 502 PT-BR sem salvar nada (comportamento desenhado). Warm responde em ~20s. Se o produto sofrer com cold-start, opcoes futuras: warmup no boot ou timeout maior — decisao nao tomada neste todo.
- /health continua pingando /api/tags (Ollama): com LLM_BASE_URL p/ o mock (ou runtime nao-Ollama) reporta llm:down mesmo com o chat funcionando. Herdado do Todo 2; nao bloqueia.
- Volume dados_db segue acumulando residuo dev de QA (qa4tutor@example.com id=11 do Todo 4 incluso); `docker compose down` sem -v no cleanup, GPU voltou a 9MiB. Limpeza do volume segue decisao do orquestrador.

# issues — ingles-ia-local

## Todo 6 (STT local) — achados
- av 19.x quebra faster-whisper 1.2.1 (`metadata_errors` removido do av.open): pinado `av==18.1.1` em requirements.txt. QA live pegou (TypeError em toda transcricao).
- Excecao no retry de fallback cuda->cpu virava 500 cru do framework; agora embrulhada em STTEngineError -> 503. Regressao coberta em tests/test_stt.py.
- CUDA em imagem slim: wheels nvidia-cublas/cudnn-cu12 instalam mas ctranslate2 nao acha `libcublas.so.12` sem LD_LIBRARY_PATH apontando p/ site-packages/nvidia/{cublas,cudnn}/lib (ENV no Dockerfile). Sem isso o fallback cpu/int8 funciona (logado), mas GPU e preferencial.
- edge-tts do host (7.2.8) -> 403 do servico Bing; 7.4.2 funciona. Fixtures sinteticas geradas so no venv descartavel; wavs versionados (limitacao: sintetico != sotaque real; WER EN sintetico=0.0).
- Campo multipart do POST /api/stt: `file` (alias `audio` aceito). Contrato definido aqui p/ o Todo 9.
- venv ad-hoc em /tmp mostrou falha espuria de cookie em test_auth (deriva starlette); suite no python do sistema: 70/70.
