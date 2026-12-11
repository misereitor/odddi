---
slug: ingles-ia-local
status: approved-scope-amended
intent: unclear
review_required: true
plan_path: .omo/plans/ingles-ia-local.md
plan_sha256: aba18281a24eb6c485b41ba1128892ecfd8f8b55950135a46b5137cb79cb814f
review_round_id: r4-ingles-ia-local-20261211
pending-action: review .omo/plans/ingles-ia-local.md
review:
  momus:
    status: approved
    workspace_root: /opt/odddi
    runtime_home: null
    target: .omo/plans/ingles-ia-local.md
    round_id: r4-ingles-ia-local-20261211
    plan_sha256: aba18281a24eb6c485b41ba1128892ecfd8f8b55950135a46b5137cb79cb814f
    launch_id: general-a-r4-ingles-ia-local
    session: ses_d9a774275ffeiQdwFeL0blTp3h
    result: approved_with_notes
  independent:
    status: approved
    workspace_root: /opt/odddi
    runtime_home: null
    target: .omo/plans/ingles-ia-local.md
    round_id: r4-ingles-ia-local-20261211
    plan_sha256: aba18281a24eb6c485b41ba1128892ecfd8f8b55950135a46b5137cb79cb814f
    launch_id: general-b-r4-ingles-ia-local
    session: ses_d9a774275ffd0xhpsFeH7Ty92i
    result: approved_with_notes
approach: Tudo em Docker Compose em /opt/odddi (perfil LAN/local, porta 3100, sem tocar producao 3000/443/8000/nginx): servico LLM llama.cpp OU Ollama decidido por benchmark local de velocidade+qualidade de correcao, STT faster-whisper large-v3-turbo com transcricao editavel/confianca antes de enviar (+ API STT desligada por padrao so p/ teste), TTS dual nativo (EN p/ tutor, PT-BR p/ explicacoes), plano de aprendizado CEFR+SRS, usuarios/sessoes locais isoladas prontos p/ compartilhar.
---

# Draft: ingles-ia-local

## Affected user and ideal state
- Operador do PC: hoje producao (nginx, WAHA 3000) + /opt/odddi vazio. Depois: stack Docker propria liga/para isolada, GPU/disco sob teto, benchmark prova que Docker nao rouba desempenho.
- Aluno PT-BR (e convidados futuros com conta): hoje sem sistema proprio. Depois: cria conta local, segue plano CEFR, conversa por voz/texto, ouve EN nativo e explicacao PT-BR nativa, historico/SRS persistem por usuario.

IS-1 Aluno cria conta/entrar e conversa por texto OU voz, tutor responde EN | sem friccao de cadastro externo; requisito usuario #7 (usuarios/sessoes/compartilhar)
IS-2 Velocidade prioritaria: 1o token rapido e geracao fluida medidos NESTE PC, modelo/runtime escolhidos por benchmark (nao por propaganda web) | #1 rapidez + #2 llama.cpp
IS-3 Cada erro vira correcao PT-BR (correta + porque) sem quebrar conversa; explicacao falada usa voz PT-BR nativa, fala do tutor usa voz EN nativa | #4 fala nativa brasileira nas explicacoes + EN correto no ingles; zero sotaque cruzado
IS-4 Plano de aprendizado: nivel CEFR avaliado, trilha de licoes faladas, vocab SRS, progresso por usuario entre sessoes | #3 plano exige sequencia, nao chat solto
IS-5 STT entende ingles com sotaque BR (e PT do aluno): mostra transcricao editavel + confianca ANTES de enviar; baixa confianca pede confirmacao; contexto da conversa desambigua | #5 entender o que foi dito, zero interpretacao errada silenciosa
IS-6 API de STT so em ultimo caso: provider plugavel DESLIGADO por padrao, sem chave/gasto sem autorizacao, apenas p/ avaliar amostras dificeis | #6 autoriza testar API, nao autoriza gasto continuo
IS-7 Usuarios/sessoes isolados por conta (historico, plano, SRS nao vazam entre usuarios); pronto p/ compartilhar na LAN | #7 compartilhar projeto com alguem
IS-8 Tudo em Docker Compose organizado, com prova de desempenho docker-vs-nativo (limiar: perda <10% tok/s e TTFT dentro da margem) | #8 Docker se nao pegar desempenho
IS-9 Operador: nada toca 3000/443/8000/nginx/WAHA; publico na internet so com autorizacao explicita separada | seguranca producao CLAUDE.md
IS-10 Disco/GPU sob teto: 1 modelo ativo na GPU 12GB, downloads novos gated por espaco, imagens/logs com teto | disco 90% 85GB livres; Docker ja 107GB imagens na maquina

GAP-1 /opt/odddi vazio: sem app, auth, plano, persistencia | IS-1,IS-4,IS-7
GAP-2 Modelo default antigo (qwen2.5:14b ~30tok/s ref) sem benchmark local vs gemma4/ministral ja baixados; llama-server nao instalado | IS-2
GAP-3 Sem curriculum CEFR/SRS/progresso | IS-4
GAP-4 STT: openai-whisper instalado mas sem faster-whisper large-v3-turbo, sem fluxo transcricao-editavel/confianca, sem eval sotaque BR | IS-5,IS-6
GAP-5 TTS: sem roteamento dual EN/PT-BR; /opt/tts/kokoro existe mas nao inspecionado/reusado ainda | IS-3
GAP-6 Sem Docker Compose, sem benchmark docker-vs-nativo, sem teto imagens (docker system df: 99 imgs 107.9GB) | IS-8,IS-10

## Components (topology ledger)
C1 Benchmark e selecao LLM/runtime: llama.cpp (Docker server-cuda, flash-attn, KV q8_0) vs Ollama, candidatos ja baixados primeiro; metricas TTFT/tok/s/VRAM + rubrica correcao EN->PT | active | #1,#2
C2 Tutor + plano de aprendizado: persona, CEFR adaptativo, trilha de licoes, SRS vocab, metas de sessao | active | #3
C3 Entendimento de fala: faster-whisper large-v3-turbo EN/PT, transcricao editavel+confianca pre-envio, contexto desambiguacao, eval sotaque BR, API fallback desligada | active | #5,#6
C4 Voz nativa dual: TTS EN nativo (tutor) + PT-BR nativo (explicacoes), reusar /opt/tts/kokoro se servir | active | #4
C5 App web multiusuario: auth local (senha hash), sessoes/historico isolados, UI chat+mic+plano, perfil LAN compartilhável | active | #7
C6 Docker + persistencia + ops: Compose (app/llm/stt-tts/db volume), SQLite por volume, health/start/stop, budget disco/GPU, bench regressao | active | #8

## Open assumptions (announced defaults)
A1 (REVOGA default anterior) usuarios/sessoes LOCAIS sim, senha com hash, dados isolados por usuario; exposicao publica continua fora ate autorizacao p/ nginx/proxy | #7 pede compartilhar, seguranca producao mantem gate | reversivel
A2 API paga: nada ligado por padrao; STT-API so teste com chave do dono, teto explicito no todo, desligado se sem chave | #6 "ultimo caso p/ testar" != gasto recorrente | reversivel
A3 Runtime nao decidido a priori: benchmark local llama.cpp vs Ollama no mesmo modelo/quant; llama.cpp so vence se >=15% melhor TTFT+tok/s sem perder rubrica/VRAM | #2 "vamos ver se rodamos" = avaliar, nao impor | reversivel
A4 Interpretacao de #4: DUAS vozes nativas roteadas por idioma da frase (EN=EN nativo, explicacao=PT-BR nativo) + STT treinado p/ sotaque BR; se usuario quis outra coisa, veto no gate/plano | frase ambigua, cobre leitura PT e leitura EN | reversivel
A5 Qualidade tutor desconhecida nos modelos atuais (explore nao testou): rubrica com frases-erro reais BR antes de escolher | nao confiar auto-informe de modelo | reversivel
A6 Disco: candidatos primeiro os ja baixados (0GB novo); download novo so 1 por vez apos `df` gate >=25GB livres apos; nada de prune Docker global em producao | 85GB livres, Docker imagens 107GB | reversivel
A7 Nome provisorio em /opt/odddi, sem copiar marca/conteudo oddi.com.br | referencia funcional | reversivel

## Findings (cited)
- Base: /opt/odddi 0 entradas; RTX3060 12288MiB used 9MiB; RAM 27Gi 18 avail; disco 85G livres 90%; Ubuntu 22.04; Python3.12 Node22 Docker29 Compose v2.40.3.
- Ollama 0.33.2 modelos: qwen2.5:14b 9.0GB Q4_K_M, gemma4:12b 7.6GB, gemma4:e4b 9.6GB, ministral-3:14b 9.1GB, gemma3:12b 8.1GB, Ornith-9B Q6 7.4GB, LFM2.5-VL-3B 3.5GB, nomic-embed 274MB. Mpdelos 14B refs RTX3060 ~30tok/s (web, nao medido aqui).
- Web 2026: Gemma4 12B e Qwen3.5-9B aparecem ~90tok/s em blogs (hardware/methodo variavel - CLAIM nao verificado aqui, benchmark local obrigatorio); 8B ~50tok/s ref modelfit; MoE/pequenos rapidos mas qualidade correcao incerta.
- llama.cpp: nao instalado no host (sem llama-server); flags -fa + --cache-type-k/v q8_0 reduzem KV ~metade; Ollama usa llama.cpp por baixo, ganho do direto e controle/overhead - medir, nao assumir 1.8x de blog.
- Docker GPU: runtimes incluem `nvidia`, nvidia-ctk presente; ref overhead <1% (gigagpu, claim) - plano exige bench docker-vs-nativo <10% perda. Docker disk: 99 imagens 107.9GB, reclaimable 24.5GB - PROIBIDO prune global (producao).
- STT: pip host openai-whisper 20250625 + torch; faster-whisper nao instalado. large-v3-turbo 809M, ~6x faster que large-v3 c/ leve perda (HF); melhor p/ sotaque que medium (metawhisp). Parakeet v3 rapido EN mas cobertura idiomas menor.
- TTS: Kokoro 82M tem vozes EN US/GB e PT-BR (3 vozes PT, pm_alex) refs web; Piper tem pt_BR (licenca GPL-3 recente - fallback); /opt/tts contem kokoro, ChatTTS, CosyVoice, F5-TTS etc nao inspecionados.
- Portas: 3000 WAHA, 443/80 nginx NAO TOCAR; 3100/8001 livres; app usa 3100.
- oddi.com.br web: aprenda ingles conversando com personagem Oddi + respostas/correcoes; referencia funcional apenas.

## Decisions (amended)
D1 Ordem: C1 benchmark antes de fixar modelo/runtime (inversao do default anterior qwen fixo).
D2 Docker Compose tudo, gate desempenho IS-8; se bench falhar, fallback = servico LLM fora do Docker mantendo app em Docker (registrar desvio).
D3 Transcricao editavel pre-envio e o mecanismo de garantia #5 (humano confirma o que STT ouviu), nao fe em output de modelo.
D4 Privacidade por usuario no SQLite (user_id em todas tabelas, testes de isolamento cross-user).
D5 Publico/internet e mudanca de nginx = fora de escopo ate autorizacao explicita nova (mantem IS-9 mesmo com #7).

## Scope IN
Benchmark+selecao modelo/runtime; Docker Compose; auth+sessoes multiusuario LAN; tutor EN c/ correcao PT-BR; plano CEFR+licoes+SRS+progresso; STT turbo editavel/confianca + eval sotaque BR; TTS dual EN/PT-BR; API-STT desligada plugavel p/ teste; persistencia; QA agent-executado por todo.

## Scope OUT (Must NOT have)
Nao tocar producao; nao expor internet/nginx sem nova autorizacao; nao gastar API sem chave/teto do dono; nao baixar modelo sem gate disco; nao prune Docker global; nao copiar marca oddi; nao designar modelo vencedor sem bench local; nao enviar audio transcrito errado sem confirmacao quando confianca baixa.

## Approval gate
status: approved-scope-amended (usuario: "Certo, vamos escrever" + itens 1-8 em 2026-12-11)
Metis: subagente metis DESPAchado e falhou com "ChatGPT usage limit reached" (mesmo erro do librarian); fallback = self-grill do planner registrado aqui e embutido no plano: maior pressuposto (Docker+llama.cpp p/ velocidade) NAO foi assumido — virou gate de benchmark nos Todos 1 e 10 com fallback Ollama/host documentado; demais riscos (disco, gasto API, seguranca publica, sotaque) viraram Must-NOT-Have/tetos nos todos. Nenhuma feature reduzida por causa disso.
next: review dual automatico (momus+oracle, round r1-ingles-ia-local-20261211, sha acima) sobre .omo/plans/ingles-ia-local.md completo; corrigir blockers elegiveis e re-submeter; entregar resumo; execucao so via sessao worker $ulw-execute separada.

Review round r1: momus+oracle DISPAchados, ambos retornaram erro "ChatGPT usage limit reached" sem veredito (sessoes registradas nos lanes). Resultado = INCONCLUSIVE por limite do provedor, NAO aprovado. Plano sofreu 2 micro-edicoes pos-round (typo Todo 1 + next-move TL;DR) => sha do round invalidado de qualquer forma; proxima tentativa exige round fresco com novo sha. Parado pela guarda de convergencia: aguardando decisao do usuario (retry quando resetar / aceitar sem review / ajustar).

Round r2: substituicao autorizada pelo usuario ("Rode como general") — 2 lanes general independentes substituem momus/oracle (ambos falharam por limite ChatGPT no r1). Contrato dual nativo+oracle NAO cumprido; equivalencia e decisao do dono, registrada aqui.

Lane A (general) r2: APPROVED com 5 notas nao-bloqueantes (meta GAP-3 no Todo5; Todo7 no Blocked-by do Todo9; default profile llm no Todo2; assert SRS no acceptance Todo4; typos Todos 8/11). Nenhuma edicao no plano ate lane B voltar (sha preservado).

Round r2 (general): A APPROVED com notas; B CHANGES_REQUESTED com 3 blockers elegiveis verificados no host pelo planner (/usr/share/ollama/.ollama/models real, limite VRAM p/ co-residencia whisper, circularidade docker-vs-nativo no Todo 10). Fixes minimos aplicados (paths Ollama reais, gate VRAM <=9000MiB + fallback OOM + Kokoro CPU, metodo nativo por vencedor + host-gateway, rubrica por categoria/mediana, perfil default COMPOSE_PROFILES, ALLOW_REGISTRATION no Todo 3). Round r3 disparado.

Round r3 (general): A APPROVED (notas corrigidas, sem regressao). B CHANGES_REQUESTED 2 blockers: prova de co-residencia GPU ausente no Todo 10; paths Ollama contraditorios em References/compose. Fixes minimos aplicados (passo (c) co-residencia no Todo 10+acceptance+QA+L233; bind fonte host->destino container explicitos; notas (c)/(containers/candidatos)/baseline re-medido/contingencia sem binario). Round r4 disparado.

Lane B (general) r4: APPROVED sha aba18281a24eb6c485b41ba1128892ecfd8f8b55950135a46b5137cb79cb814f session ses_d9a774275ffd0xhpsFeH7Ty92i — co-residencia Todo10 e paths Ollama fechados, sem regressao elegivel. Aguardando lane A r4.

Round r4 (general): AMBAS lanes APPROVED no mesmo sha aba18281a24eb6c485b41ba1128892ecfd8f8b55950135a46b5137cb79cb814f (A ses_d9a774275ffeiQdwFeL0blTp3h; B ses_d9a774275ffd0xhpsFeH7Ty92i). Contrato nativo momus+oracle NAO cumprido (falha de uso r1); substituicao por 2 lanes general independentes foi decisao explicita do usuario ("Rode como general"). Plano pronto p/ $ulw-execute em sessao separada.
