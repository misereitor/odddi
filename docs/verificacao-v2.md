# Verificação final (R4) — os 12 checks, com método e resultado

Rodada executada neste ambiente (stack do projeto em `127.0.0.1:3100`,
LLM real local, whisper local em CUDA no container, Kokoro CPU,
Playwright/Chromium). Convenção honesta:

- **FEITO** — executado de verdade aqui, método indicado.
- **PARCIAL** — fluxo exercitado com substituto rotulado (nunca
  apresentado como dispositivo real).
- **PENDENTE (aparelho real)** — só um Android físico com microfone
  físico prova; nada aqui afirma o contrário.

As suítes automatizadas: host `183 passed`; container
`178 passed, 5 skipped` (skips de `node` ausente no container, como
nas ondas anteriores). Resumo executável em
`.omo/evidence/task-R4-redesign.txt`.

| # | Check | Estado | Método e evidência |
|---|---|---|---|
| 1 | Registro + onboarding | **FEITO** | API: register 201 + onboarding 200 (`onboarding_done=true`). UI: cadastro pela tela → cai em `/onboarding` → "Começar a conversar" → home "Olá, Onboard!"; login pela tela → home. |
| 2 | Chat de texto com correção real | **FEITO** | API: "I goes to school yesterday." → reply EN + correction (`corrected`: "I went…", explicação PT). UI: enviar pela conversa (com SW ativo) → bolhas da tutora renderizam. |
| 3 | Multi-turno + reabrir histórico | **FEITO** | API: 2 turnos na mesma sessão; `/api/sessions` lista a sessão; `/messages` ≥4. UI: bolhas persistem após reload. |
| 4 | Voz: STT → chat → TTS | **FEITO (API) / PARCIAL (mic fake)** | API: fixture `en01.wav` → `POST /api/stt` (whisper local) → "Hello, how are you today?" (conf. 0,80) → chat com a transcrição → 200. TTS: `/api/tts/reply` → URL → WAV RIFF (110.444 bytes). Playwright com dispositivo fake (`--use-fake-device-for-media-stream` + `--use-file-for-fake-audio-capture`): permissão/gravação/painel funcionam, mas a transcrição veio vazia nos builds testados — **mic fake ≠ microfone real**. |
| 5 | Negado, silêncio/lixo, LLM fora, interromper | **FEITO** (com nota) | Negado (browser limpo, sem permissão): erro PT "Não consegui acessar o microfone… Libere a permissão…". Lixo (bytes não-áudio): 400 amigável, sem stacktrace. Silêncio (wav 1s): 200 sem erro — o whisper alucinou "Thank you."; a UI tem o fluxo de confirmação, mas silêncio pela UI não foi exercitado. LLM parado (só o llm deste projeto; restart depois): erro PT com o texto mantido. Interromper (botão do R4, hoje **aposentado**): pill "Mia falando" → botão Interromper → pill "Pausada" — **comportamento superado**: o `btn-interromper-fala` saiu dos fontes de produção e quem corta a fala hoje é o "Falar agora" das duas abas, que **entrega o microfone** em vez de só pausar — ver § R9. |
| 6 | Rascunho não se perde em falha | **FEITO** | Reload restaura o rascunho do composer (localStorage). Com o LLM fora, enviar falha e o campo mantém o texto digitado. |
| 7 | Placement vazio/incompleto não classifica | **FEITO** | API: `[]` e parcial → 400 com `missing[]` e detalhe PT. UI: enviar vazio → "Faltam 8 perguntas: responda todas antes de enviar.", nível intacto. |
| 8 | Placement completo persiste + explicação | **FEITO** | API: 8/8 → nível C1 persistido. UI: formulário completo → painel "Sua estimativa de nível: C1 (pontuação 8 de 8)" + explicação de que é estimativa ajustável. |
| 9 | Atividade completa + review + progresso | **FEITO** | `POST /api/learning/attempts completed` → unidade `concluida` no path (próxima liberada). Vocabulário devido → review grade 3 (repetitions=1). Frases de prática: 14 itens. Progresso reflete os três. |
| 10 | Mobile 390px + conversa longa | **FEITO** | Playwright 390×844, sessão semeada com 40 bolhas (via banco, rotulado): composer visível no rodapé. Probe de teclado (viewport 390×480): antes do ajuste R4 o composer (443px) estourava e cortava o Enviar; com `max-height:60dvh` + rolagem interna ele fica inteiro (288px, Enviar visível). |
| 11 | Reload + restart do container | **FEITO** | Reload da página: histórico visível. `docker compose restart app`: login de novo, sessões e mensagens intactas (volume `dados_db`), progresso C1 preservado. |
| 12 | Indicadores UI = API | **FEITO** | `/progresso` renderiza os mesmos números de `GET /api/progress` (nível, unidades concluídas, sessões no momento da leitura). |

## PENDENTE — só com aparelho real (não afirmado aqui)

- **Android físico**: instalar o PWA pela tela inicial (ícone,
  modo `standalone`) e reabrir pelo ícone.
- **Microfone físico no Chrome Android** — via Opção A (USB/adb) ou
  Opção B (HTTPS/Tailscale) de `docs/android.md`. O fake-mic do
  Playwright **não** substitui isto.
- **HTTPS real no aparelho**: Tailscale/certs **não** foram
  configurados no host nesta onda (por instrução); o bind real
  continua `127.0.0.1` e nada exposto na LAN.
- Teclado virtual real, tamanho real de tela e sessão longa de uso
  no aparelho (a probe de resize simula, não substitui).
- Qualidade de transcrição com fala humana real (as fixtures são
  voz sintetizada; ver `tests/fixtures/stt_cases.json`).

## Arquivos desta onda

- PWA: `app/static/manifest.webmanifest`, `app/static/sw.js`,
  `app/static/offline.html`, `app/static/icons/*.png` (gerados por
  `scripts/gen_pwa_icons.py`, stdlib puro), rotas em `app/main.py`,
  meta/link nas páginas, registro do SW em `app/static/app.js`.
- Privacidade: `app/static/privacidade.html` (rota guardada
  `/privacidade`) com a linha viva de provedor via
  `/api/stt/config` + `/health`; aviso de contexto inseguro na
  conversa. **Não há endpoint de exclusão de conta** — a página diz
  isso e manda falar com o operador, sem botão inventado.
- Acesso Android: `docs/android.md` (Opções A/B/C e limitações),
  ponteiro em `docs/runbook.md`, avisos em `.env.example`.
  Nenhuma mudança de bind: `BIND_ADDR` segue `127.0.0.1`.

## R6 — português primeiro por padrão, modos persistidos (2026-12-11)

Rodada com modelo real (gemma4:12b no container), conta nova sem
nível, stack em `127.0.0.1:3100`. Resumo executável em
`.omo/evidence/task-R6-redesign.txt`. Suítes: host `203 passed`;
container `196 passed, 7 skipped` (node ausente na imagem).

| # | Aceitação | Estado | Evidência real |
|---|---|---|---|
| 1 | Abertura aprender em PT | **FEITO** | reply_pt: "Olá! Que bom ter você aqui. Eu sou a Mia e vou te ajudar a praticar seu inglês. O que você quer aprender ou dizer em inglês hoje sobre o seu dia a dia?" (`main_lang=pt`, `reply_en=null`) |
| 2 | Pedido em PT vira frase ensinada | **FEITO** | "Quero aprender a pedir um café em inglês" → PT principal + `phrase_en` "I would like a coffee, please." / "Eu gostaria de um café, por favor." + convite "Tente repetir essa frase!" |
| 3 | "Não entendi, explique em português" em PT na hora | **FEITO** | reply_pt explicando "I would like" = "Eu gostaria", principal no turno (override não muda o modo salvo) |
| 4 | Erro em EN corrigido com explicação PT | **FEITO** | "I work with system" → corrected "I work with systems", explanation_pt sobre o plural, e a conversa segue em PT |
| 5 | Troca de modo no meio + reabrir | **FEITO** | API: imersão → reply_en principal gravado no perfil; volta aprender → PT. UI/Playwright: seletor segmentado troca subtítulo/placeholder na hora, bolha muda de idioma nos dois sentidos; após reload o seletor continua em aprender, o histórico PT fica e o próximo turno segue em PT |
| 6 | Voz segmentada (STT PT + TTS por idioma) | **FEITO** | Fixture pt02 com `lang=auto` → "Eu gostaria de um copo de água, por favor." (pt, conf. 0,898) → tutora responde em PT com phrase_en. `/api/tts lang=en` → RIFF com `x-tts-voice: af_heart`; `lang=pt` → RIFF com `x-tts-voice: pf_dora`. Na UI: botão da frase posta `lang=en`, botão da bolha em aprender posta `lang=pt` |

Limitações honestas do R6:

- **Fala misturando PT/EN na transcrição**: o whisper automático
  escolhe o idioma dominante da gravação; frases seguidas em
  idiomas diferentes podem sair todas num idioma só. A página de
  privacidade documenta isso e o seletor "Automático (pt/en)" da
  conversa permite forçar `pt` ou `en`.
- **TTS segmentado por turno**: cada botão sintetiza um trecho
  num idioma só (bolha principal, frase ensinada, correção ou
  explicação) — nunca o texto misto inteiro numa voz só. O
  autoplay fala só o texto principal do turno.

## R7 — conversa por voz contínua automática (2026-12-11)

Pipeline **por turnos no cliente** (não é streaming em tempo real):
`MediaRecorder` + `AnalyserNode`/VAD detectam o fim da fala →
`POST /api/stt` → `POST /api/chat` → TTS da resposta → escuta volta
sozinha. O modo manual (gravar, conferir a transcrição, enviar) segue
intacto — o auto-envio sem confirmação vale **só** para o modo
contínuo, e está documentado no código como exceção explícita.

Backend: schema **v9** idempotente — `messages.client_turn_id` +
índice único parcial `(session_id, client_turn_id)`. Reenvio do
mesmo turno na mesma sessão devolve o desfecho salvo
(`deduplicated: true`) **sem chamar o LLM de novo**; `>64` caracteres
= 422. Suítes: host `213 passed`; container `204 passed, 9 skipped`
(node ausente na imagem). Resumo executável em
`.omo/evidence/task-R7-redesign.txt`.

QA live: Playwright/Chromium real em `127.0.0.1:3100` (LLM, whisper e
Kokoro reais do compose), microfone **fake** do Chromium
(`--use-fake-device-for-media-stream` +
`--use-fake-ui-for-media-stream` +
`--use-file-for-fake-audio-capture=<wav>`). O wav de loop é a fixture
`pt01.wav` ("Olá, como você está hoje?") repetida com 3s de silêncio
entre falas — **a mesma frase sintetizada em todos os turnos**, nunca
fala humana nem microfone físico.

| # | Aceitação | Estado | Evidência real |
|---|---|---|---|
| 1 | Um toque inicia; tutora fala primeiro | **FEITO (mic fake)** | Clique em "Iniciar conversa por voz" → `Mia está pensando` → `Mia está falando` (abertura real) → volta a `Pode falar` |
| 2 | Fim de fala automático → STT → chat sem clicar Enviar | **FEITO (mic fake)** | Bolha do aluno "Olá, como você está hoje?" apareceu sozinha (o roteiro só clicou *iniciar*; *Enviar* nunca foi clicado) e a resposta foi falada |
| 3 | ≥3 turnos consecutivos sem cliques | **FEITO (mic fake, mesma frase em loop)** | 3 bolhas do aluno idênticas (3 turnos) + abertura; 3 transcrições e 4 chats na rede (contagem inclui abertura) |
| 4 | Pausar / Retomar / Encerrar | **FEITO (mic fake)** | `Pausado` com *Retomar* visível → `Pode falar`; *Encerrar* → `Microfone desligado` e "Iniciar conversa por voz" de volta |
| 5 | Silêncio → "Não consegui ouvir", zero turnos | **FEITO (wav de silêncio fake)** | Estado `Não consegui ouvir` após a escuta parada; 0 transcrições novas e nenhum chat além da abertura; 0 bolhas do aluno |
| 6 | Permissão negada | **FEITO (contexto limpo, sem fake-ui)** | Erro PT "Não consegui acessar o microfone…" na área da voz, modo manual (`ou digite`) aberto e visível, *Iniciar* de volta, sem crash |
| 7 | Interromper durante a fala | **FEITO (mic fake)** | Clique em *Interromper* com `Mia está falando` → `Pode falar` no mesmo segundo — **registro do botão do R4/R7, hoje aposentado**: o `btn-interromper-fala` saiu dos fontes de produção e o corte passou a ser o "Falar agora" das duas abas (§ R9) |
| 8 | Eco: nada do aluno nasce durante a fala da tutora | **PARCIAL** | Durante `Mia está falando`: `voz.suspended=true, recording=false` (leitura do estado real na página) e 0 bolhas criadas no período da abertura. O fake-mic não é a saída do alto-falante — **eco acústico real segue pendente de aparelho** |
| 9 | LLM cai no meio → transcrição guardada + retry único | **FEITO (mic fake)** | `docker compose stop llm` do projeto no meio: `Não consegui enviar — tente de novo` com *Tentar novamente* visível e "Você disse: Como você está hoje?" preservada; LLM de volta → 1ª tentativa de retry falhou (LLM frio), 2ª gerou exatamente +1 bolha, sem duplicata |

Achados do QA ao vivo (corrigidos na mesma rodada):

- 1ª corrida do item 9 expôs um bug real: os botões de retry ficavam
  invisíveis porque o contêiner `#voz-erro-acoes` nunca era
  desocultado (só os botões eram alternados). Corrigido com
  alternância do contêiner junto e rerodado verde.
- Modo manual revalidado na mesma sessão: texto digitado gera par
  user+assistant no banco e o pill volta a "Pronta para ouvir" após a
  fala automática.
- `visibilitychange` exercitado por **evento sintético despachado**
  (não é troca de aba do SO): estado `Pausado` com a dica exata
  "Escuta pausada — toque em Retomar" e `voz.stream=null` (trilhas
  paradas).

## PENDENTE — só com aparelho real (não afirmado aqui)

- **Microfone físico / fala humana**: os limiares de RMS, o silêncio
  para fim de fala (900/1400/2000 ms) e a sensibilidade (baixa/normal/
  alta) foram provados com voz sintetizada de fixture; ajuste fino
  com voz humana, distância e ruído de ambiente é **device-pending**.
- **Eco acústico real**: alto-falante da Mia sendo captado pelo
  microfone no mesmo ambiente. A suspensão da escuta durante a fala
  (+~500 ms de guarda) está provada por estado/código, não por
  acústica.
- **Tela bloqueada / troca de aba do SO** no Android (o handler de
  `visibilitychange` foi provado com evento sintético; o bloqueio
  real do aparelho desliga a página de outros jeitos).
- **Android físico** com conexão segura (ver `docs/android.md`):
  nada aqui foi executado em aparelho.

## R8 — 12 verificações novas (todo 19, documentação do gate e do currículo)

Rodada de **documentação + verificação por máquina** do todo 19. Nenhuma
operação de Compose, nenhum container de produção tocado, nenhum volume
real lido ou escrito; o QA de banco usou **DB temporário**
(`/tmp/qa-task19-plan-*/qa.db`) e a leitura do repo.

Convenção desta rodada (mesma da rodada R4):

- **FEITO** — executado de verdade aqui, método indicado.
- **NAO VERIFICADO (aparelho real)** — **só** um Android físico com
  microfone físico prova; nada aqui afirma o contrário. **A plataforma
  NÃO foi validada em hardware.**

| # | Verificação | Estado | Método e evidência |
|---|---|---|---|
| 1 | Conteúdo curado (336/84/84) e fonte única do currículo | **FEITO** | `app/curriculum.py` (`load_curriculum`): 34 unidades, **336** palavras, **84** frases-modelo, **84** tópicos de conversa. Nenhum outro módulo lê o JSON cru — o loader é a porta única (plano, prompt, seeding do SRS e placement passam por ele). Evidência executável: `.omo/evidence/plano-estudo-real/qa_task19_checks.py` (check 1). |
| 2 | Escada de 4 passos por unidade (volume fixo + tipo de evidência) | **FEITO** | `curriculum.unit_steps("A1-U1")`: `s1` reconhecer/`verificada` ×3, `s2` construir/`verificada` ×2, `s3` produzir_apoiado/`praticada` ×1, `s4` produzir_livre/`praticada` ×1; a tarefa `new` carrega `s1`+`s2`+`s3` = **6** itens e o `s4` fica para dia posterior. `step_id` gravado é sempre o completo (`A1-U1-s4`). |
| 3 | Regra 19: gabarito fora do payload público | **FEITO** | `curriculum.public_steps()` de A1-U1: **0** ocorrências de `answer_key`/`keywords`/`expected_word` nos 7 itens; o `s3` também não carrega `can_do` (contexto que entregaria a tradução da palavra em branco). Cobertura: `tests/test_attempts_v2.py::test_details_json_nunca_carrega_o_gabarito`. |
| 4 | Contrato de evidência de 3 estados (o LLM nunca dá nota) | **FEITO** | `app/scoring.classify_evidence`: `verificada` (confiança 1.0), `praticada` (item de produção), `desconhecida` (confiança 0.10 < `STT_MIN_CONFIDENCE`=0.75). `score_closed_item` em item `praticada` **levanta erro** — produção aberta nunca recebe nota. |
| 5 | Plano do dia determinístico; `meta_dia_min` e `goal` moldam o plano | **FEITO** | `app/plan.build_today_plan(uid)` duas vezes com o mesmo relógio → `plan_id` **idêntico**. `meta_dia_min`=15 é **alvo, não teto**; `minimo_do_dia`=5 = `fixos`(5) + `sondagem`(0) (a fórmula, nunca o literal 9). `goal` vazio cai em `sem_afinidade` — o `plan_id` não varia por onboarding pulado. |
| 6 | Regra 4: o auto-relato (`autoavaliado`) não gera `verificada` | **FEITO** | `app/learning.py` → `scoring.record_self_report`: grava `review_source='auto'`, **não** grava evidência `verificada`, **não** resolve oportunidade e **não** conta para `vocab_dominio` (só reagenda a palavra pelo SM-2 legado). **Executado**: após `record_self_report(grade=3)`, a contagem de `attempts` com `evidence_state='verificada'` do usuário = **0**. |
| 7 | Regra 10: retenção 7d com coorte fechada e denominador explícito | **FEITO** | `app/scoring.retention_7d`: a coorte é a janela **fechada** `[now-7d, now]` das oportunidades `source='curated'`; o **denominador é toda** a coorte (as `expirada` continuam contando) e `source='llm'` nunca entra; com `n < 3` (`RETENTION_COHORT_MIN_ITEMS`) o valor é `null`. Cobertura: `tests/test_scoring.py::test_retention_le_a_oportunidade_e_nao_o_vocab_due_at`. |
| 8 | Regras 15 e 16: bateria fechada e prova do STT | **FEITO** | `BAND_MIN_VERIFIED_ITEMS`=3 (fonte única, reexportada por `app/plan.py` e `app/level.py`): o canal SRS **não** entra na bateria e a sondagem é avaliada à parte. `STT_MIN_CONFIDENCE`=0.75: texto **editado** (hash ≠ do reconhecido) → `desconhecida`; `confidence < 0.75` → `desconhecida` (nunca 422). O `text_hash` é calculado no servidor. |
| 9 | Migração v10 + gate de deploy (ordem fixa) e recusa sem gate válido | **FEITO** | `app/db.py`: `SCHEMA_USER_VERSION = 10`, migração versionada, idempotente, em transação explícita. `app/main.py` chama `db.init_db()` no boot → **QUALQUER `compose up` do projeto padrão É uma migração**. `scripts/backup-db.sh` tem os modos `--mark-quiesced` / `--check-offline` / `--verify-gate` / `--restore-real` e **aborta** sem `--allow-default-project` no projeto padrão; `scripts/audit_prod.sh` tem `--read-only` como **único** modo de auditoria (sem operação de Compose). A **ordem fixa** (disco ≥ 25 GiB → quiesce → snapshot offline → `--verify-gate --allow-migration` → migração autorizada → sobe) está em `docs/runbook.md` § 8. |
| 10 | Voz contínua no Android com microfone físico | **NÃO VERIFICADO (aparelho real)** | `docs/android.md` Opções A (USB/`adb reverse tcp:3100`) e B (Tailscale+HTTPS) descrevem o caminho, mas **neste ambiente não existe Android físico**: o que só se prova aqui é o **mic FAKE** do Chromium (R7), que **não** é microfone real. Limiares de RMS, silêncio para fim de fala (900/1400/2000 ms) e sensibilidade com voz humana, distância e ruído de ambiente: **não verificado**. |
| 11 | STT com fala humana real + TTS real (qualidade de áudio) | **NÃO VERIFICADO (aparelho real)** | O STT foi exercitado com fixtures de **voz sintetizada** (`tests/fixtures/stt_cases.json`) e o TTS com WAV gerado no host. A confiança do whisper **não é calibrada** (`app/stt.py`) e a confiança declarada pelo navegador **não é confiável** (a prova é o `text_hash` do servidor). Qualidade com fala humana e o áudio no alto-falante do aparelho: **não verificado**. |
| 12 | PWA instalável + modo offline no aparelho | **NÃO VERIFICADO (aparelho real)** | O service worker e o manifest existem no repo (`app/static/sw.js`, `app/static/manifest.webmanifest`) e o modo offline foi verificado no navegador do **host**; a **instalação pela tela inicial** do Chrome Android e o modo `standalone` de verdade não são prováveis sem o aparelho. **Não verificado**. |

**Onde o Playwright roda (aceite 3 do todo 19).** Os QA de navegador de
todos os todos 13, 14, 15, 16 e F3 rodam com o **playwright instalado
no HOST do executor**, apontando para o servidor local. O
`requirements.txt` **não** ganhou `playwright` e o `Dockerfile` **não**
mudou por causa disso — nenhuma dependência nova entrou na imagem
(nenhum download de browser dentro do container).

**Resumo desta rodada**: **9** verificações **FEITO** (por máquina) e
**3** marcadas **NÃO VERIFICADO (aparelho real)**. A plataforma **não**
foi validada em hardware nesta rodada.

### Pendências herdadas registradas nesta rodada

- **Acentos nas mensagens de erro do backend — CORRIGIDO no follow-up
  do todo 19.** As 3 mensagens de `app/tutor.py` que iam cruas ao aluno
  (sem acento) foram corrigidas — **só o texto da mensagem** mudou
  (nenhuma lógica, assinatura, rota, status code ou teste):
  - `app/tutor.py:1606` — `"unit_id nao existe no curriculum"` →
    `"unit_id não existe no currículo"`
  - `app/tutor.py:1695` — `"Nao encontrado"` → `"Não encontrado"`
  - `app/tutor.py:2025` — `"lesson_unit_id nao existe no curriculum"` →
    `"lesson_unit_id não existe no currículo"`
  - O commit é o **follow-up do todo 19** (branch `feature/w4-todo19`).
    A pendência **não fica mais aberta** e **não depende** do todo 17 (que
    é de UI e nunca tocou `app/tutor.py`).
  - **Nota**: as mensagens equivalentes de `app/learning.py:241` e
    `app/learning.py:1161` (`"Nao encontrado"`) continuam sem acento —
    o root autorizou o executor do 19 a mexer **apenas** em
    `app/tutor.py`; as de `app/learning.py` ficam como pendência para
    quem for dono do backend (arquivo:linha registrados aqui).
- **D6** — a contagem de "palavras vencidas" da home (`vocab_due`) usa a
  tabela `vocab`, enquanto o plano usa `review_opportunities` — as duas
  **divergem por construção**. Rastreável em:
  - `app/db.py:2339` — `"vocab_due"`: conta `vocab` com `due_at <= now`
    (o SM-2 legado reescreve `due_at` a cada revisão);
  - `app/static/app.js:265` — a home consome esse campo;
  - `app/plan.py:1361` — a fila do plano lê `review_opportunities`
    (chave palavra × unidade × vencimento).
  - Documentado em `docs/curriculum.md` § 6. **Nenhum** dos checks 1–9
    afirma que as duas contagens coincidem.
- **D7** — o título da home anuncia o `meta_dia_min` (o **alvo**), e
  não a meta **efetiva** do dia (`max(meta_dia_min, fixos + sondagem)`).
  Rastreável em:
  - `app/plan.py:247-248` — o payload do plano devolve os **dois**
    números (`meta_dia_min` = alvo, `meta_efetiva` = o que dimensiona os
    itens);
  - `app/plan.py:327` — `meta_efetiva = max(meta_dia_min,
    fixos + sondagem_min)`;
  - o título da home que escolhe o `meta_dia_min` está na branch
    `feature/w3-todo13` (`app/static/app.js:3646`, `metaDoPlano`) e
    **ainda não está mergeado** nesta branch — por isso a divergência é
    **latente** aqui, não visível nesta árvore.
  - Documentado em `docs/curriculum.md` § 6.
- **D8** — `erro.dados` carrega o corpo inteiro do erro em todo erro
  (verboso, mas é o que a UI tem para mostrar). Rastreável em
  `feature/w3-todo13` (`app/static/app.js:661` — `erro.dados = dados` —
  e `app/static/app.js:3711-3712`, que lê `erro.dados.detail`):
  **também ainda não mergeado** nesta branch. Documentado em
  `docs/curriculum.md` § 6.
- **D9 — dívida técnica do SSE (streaming de texto) no frontend.**
  Origem: o `Must NOT have` bullet 6 do plano
  `.omo/plans/plano-estudo-real.md` — "Sem streaming de texto (SSE) no
  frontend nesta onda — o backend já emite SSE e o frontend nunca pede;
  **fica registrado como dívida técnica em `docs/`**". Este é o registro
  que o plano exigia:
  - o **backend emite SSE** — `POST /api/chat` responde
    `text/event-stream` quando o pedido traz `Accept: text/event-stream`
    (`app/tutor.py:2247-2257`; gerador `_sse_events` em
    `app/tutor.py:2228-2244`). A referência do plano é
    `app/tutor.py:1446-1462` — o mesmo bloco, com a numeração de linhas da
    árvore em que o plano foi escrito;
  - o **frontend não consome** o SSE nesta onda — a guarda foi respeitada:
    `git grep -E "EventSource|text/event-stream" -- app/static/` = **0
    ocorrências**; o cliente pede o caminho JSON comum e o backend segue
    emitindo SSE como já emitia;
  - isto é **dívida técnica** — não é funcionalidade faltando nem defeito:
    o plano **proibiu** o streaming no frontend **nesta onda** e pediu
    apenas que a dívida ficasse registrada;
  - **efeito conhecido**: o cliente divide a resposta **já pronta** em
    eventos — `_sse_events` quebra `main_text` em palavras e emite
    `event: token` a cada uma, fechando com `event: done` — logo **não há
    streaming em tempo real no navegador**; a conversa chega **por turnos**,
    pelo pipeline do cliente descrito na seção R7 deste arquivo
    (`docs/verificacao-v2.md:93`);
  - **o que seria preciso para quitar a dívida** (registro de escopo, sem
    propor nem implementar código aqui): ou o frontend **adota SSE**,
    consumindo `event: token` com renderização parcial/atencional (pintar
    os tokens conforme chegam), ou o backend **deixa de emitir SSE** — uma
    das duas, decidida pelo dono do produto;
  - **medição**: o caminho SSE é coberto por teste automatizado com LLM
    mock (`tests/test_tutor.py:256` e `tests/test_hardening.py:221`); **não
    foi exercitado contra o Ollama real nem em aparelho real** nesta onda.
- **Débito O1** (todo 7) — `_gravar_assignment` faz `UPDATE` da
  sessão **aberta** com `plan_id` novo → `occurrence_id` novas →
  evidência órfã. Rastreável em `app/learning.py:1381-1430`
  (função `_gravar_assignment`) e, em especial, no `UPDATE` de
  `app/learning.py:1415-1429`, que sobrescreve `assignment_json`,
  `plan_id`, `unit_id` e `step_id` da sessão **já aberta** — as
  `occurrence_id` antigas ficam órfãs. **Não** é do escopo do todo 19 e
  **não** está coberto por nenhuma das verificações acima: os checks 1–9
  **não** afirmam nada sobre esse caso.

## R9 — o gesto preso à voz e o bargue-in da Mia (2026-12-17)

Rodada de **comportamento entregue + registro documental** (plano
`.omo/plans/avatar-audio-bargein.md`, todos 1–6). O que mudou na
conversa com a Mia: o **gesto nasce com a voz** (e não antes dela), o
aluno ganha um **"Falar agora"** que corta a fala e **entrega o
microfone**, o **envio por texto** passa a **interromper** a Mia em vez
de ser recusado, e uma **resposta longa** é falada em **pedaços de no
máximo 1000 caracteres** em vez de falhar em silêncio.

Convenção desta rodada (a mesma das ondas anteriores):

- **FEITO** — o comportamento está **no código e travado por teste**; o
  método e o teste que o travam estão nomeados abaixo.
- **NÃO VERIFICADO (aparelho real)** — a parte **acústica e gestual**
  (o que se ouve e o que se vê) **não** é provada por máquina aqui: o
  **repositório não declara nenhum navegador headless**
  (`requirements.txt` não traz `playwright`/`selenium`; o `Dockerfile` só
  instala `ffmpeg`) e **nenhum teste do repositório abre um navegador** —
  o Playwright citado na § R8 é ferramenta do **host** do executor, não
  dependência do projeto. O que o código garante é a **decisão** (a ordem
  das chamadas, a duração, o cancelamento); o que o ouvido/vista confirma
  é **manual**.
- **PENDENTE (humano com navegador)** — o procedimento está em
  `scripts/qa_avatar_bargein.sh` (todo 8), que **imprime** os seis
  passos manuais e **exige** PASS/FAIL (ou BLOCKED) com a observação
  concreta. Uma lista impressa é **procedimento**, não é evidência.

| # | Comportamento | Estado | Método e evidência |
|---|---|---|---|
| 1 | O gesto **nasce com a voz** e dura **o tempo do áudio** | **FEITO (código) / PENDENTE (acústico)** | O render **resolve e arma** a emoção (`resolverEmocaoPayload`, `app/static/app.js:553`; armado em `emocaoTurno`, `app/static/app.js:3024`) e **não aplica gesto nenhum** — a função antiga `applyReplyEmotion` **sumiu** do `app.js` (0 ocorrência). O gesto é aplicado pela **bridge 3D** **no instante real do som**: `src.start(0)` e, logo depois, `applyEmotion(opts.emotion, duracaoPose)` (`app/static/avatar3d/mia-bridge.mjs:453` e `:459`), com `duracaoPose = Math.max(0.7, duracaoAudio + 0.09)` e `duracaoAudio = audioBuffer.duration / src.playbackRate.value` (`mia-bridge.mjs:456-458`) — a duração vem do **áudio**, não de um 2,6 s fixo. Cobertura: `tests/test_avatar_emotion_appjs.py::test_o_render_arma_a_emocao_e_nao_a_aplica`, `::test_apply_reply_emotion_sumiu_do_app_js`, `::test_a_resposta_deduplicada_nao_arma_gesto`; `tests/test_avatar_bridge_contracts.py::test_bridge_posicional_gesto_nasce_com_o_som`, `::test_bridge_posicional_duracao_vem_do_audio`. **Manual:** passo 1 de `scripts/qa_avatar_bargein.sh` (ninguém mexe os braços antes do som; mantém a pose enquanto fala) |
| 2 | **Sem som, sem gesto** — nenhum gesto se o áudio nunca toca | **FEITO (código) / PENDENTE (acústico)** | A emoção viaja **até o playback**: `tocarUrlAguardandoFim(url, token, …, { emotion: emocao })` → `tocarAudio` → `window.MiaAvatar3D.playAudioUrl(url, …, { emotion: emocaoAudio })` (`app/static/app.js:2406`, `:1948`, `:2019`) e só a bridge a aplica, **depois** de `src.start(0)`. Sem áudio — TTS desligado (503), erro de TTS, autoplay off, falha de decode ou turno cancelado — **não há `src.start`, logo não há gesto**. Cobertura: `tests/test_avatar_bridge_contracts.py::test_cenario_decode_adiado_cancelamento_impede_o_start`. **Manual:** passo 2 do QA (TTS desligado → nenhum gesto) |
| 3 | **"Falar agora"** existe nas **duas abas** e fica visível durante a fala da Mia | **FEITO (código)** | Dois botões com o **mesmo handler**: `#btn-falar-agora-voz` (dock da aba Voz, `app/static/conversa.html:185`) e `#btn-falar-agora-texto` (aba Texto, **fora** do `<details id="voz-ou-digite">`, `conversa.html:317`), ligados em `ligarBotoesFalarAgora` (`app/static/app.js:2239`). A **visibilidade tem UM só escritor**: `sincronizarBotaoFalarAgora` (`app/static/app.js:1815`), chamado de dentro de `sincronizarBotaoEnviar` (`:1796`) e dirigido pela flag de **turno** `falaTutoraEmAndamento` — aparece desde o pedido de TTS (inclusive enquanto a síntese ainda baixa) e some quando o turno acaba. O `title`/`aria-label` é `"Interromper a fala da Mia e falar agora"` (`ROTULO_FALAR_AGORA`, `app/static/app.js:2225`) — é essa a palavra que sobrevive do botão antigo. Cobertura: `tests/test_avatar_buttons_markup.py::test_o_antigo_botao_interromper_fala_saiu_do_html`, `::test_botao_do_texto_nao_e_descendente_do_compositor_colapsado` |
| 4 | O que o "Falar agora" faz **em cada modo** | **FEITO (código) / PENDENTE (acústico)** | A decisão é o helper **puro** `decidirAcaoFalarAgora` (`app/static/app.js:2211`): sem fala em andamento → `"nada"` (o controle nem aparece); **voz contínua ativa e não pausada** → `"retomarEscuta"`; **modo manual ou sessão pausada** → `"gravarManual"`. No caso contínuo, `falarAgora` (`app/static/app.js:2247`) **corta a fala** e **devolve a escuta**: `voz.guardUntil = Date.now() + 500` (a mesma guarda anti-eco de ~500 ms), `voz.vad.reset()`, `voz.suspended = false` e o estado vira **"Pode falar"** com a dica "Interrompido — pode falar." — o **microfone não é pedido de novo** (a sessão contínua é dona da stream). No caso manual, ele **reabre o compositor**, **leva o aluno para a aba "Texto"** (`#btn-foco-chat`) e **inicia a gravação** (`iniciarGravacao`, `app/static/app.js:3810`); a transcrição aparece depois no **painel de transcrição da aba Texto** para o aluno conferir e confirmar antes de enviar (`aoPararGravacao`, `app/static/app.js:3749` — **sem envio automático**). Cobertura: `tests/test_avatar_bargein.py::test_o_helper_puro_tem_os_quatro_casos`, `::test_o_botao_continuo_interrompe_sem_pedir_o_microfone`, `::test_o_botao_manual_pede_o_microfone_grava_e_troca_de_aba`. **Manual:** passo 3 do QA |
| 5 | **Enviar texto durante a fala** interrompe a Mia e **sai na hora** | **FEITO (código)** | O guard do envio foi **dividido** em `tentarEnviarMensagem` (`app/static/app.js:3373`): o **POST em andamento** (`envioEmAndamento`) **recusa** com o aviso visível "A tutora ainda está respondendo — aguarde o envio atual terminar." (`avisarEnvioBloqueado`, `app/static/app.js:1845`); a **fala da tutora** (`falaTutoraEmAndamento`) **é interrompida** (`interromperFala()`) e **o envio continua** — não há mais recusa por fala. O **botão Enviar só é bloqueado pelo POST em andamento** (`sincronizarBotaoEnviar`, `app/static/app.js:1796`: `bloqueado = !!envioEmAndamento`), e a **trava de envio único cobre o POST e o cleanup dele, nunca o áudio** (a reserva é liberada em `opcoes.aoResolverPost`, que roda **dentro** de `enviarParaChat`, depois do cleanup do campo e antes do autoplay; a fala vem **depois**, no `try/catch` do chamador — por isso **uma falha de TTS nunca vira "envio falhou"**). Cobertura: `tests/test_avatar_send_policy.py::test_a_mensagem_interrompe_a_mia_e_sai_na_hora`, `::test_o_segundo_envio_durante_o_post_e_recusado_com_aviso_visivel`, `::test_a_trava_e_liberada_antes_da_fala_da_resposta`, `::test_uma_sintese_falha_nunca_e_um_envio_falho`. **Manual:** passo 4 do QA |
| 6 | **"Segure para falar"** (PTT) e o botão de gravar **nunca são no-op silenciosos** | **FEITO (código) / PENDENTE (acústico)** | O PTT **interrompe** a fala da Mia **antes** de pedir o microfone (`app/static/app.js:9054`: `if (falaTutoraEmAndamento) interromperFala();`) — assim a gravação não capta o eco dela. Se a recusa for mesmo necessária, ela é **explicada**: "A tutora ainda está respondendo — aguarde o envio atual terminar." (POST em andamento) ou "A conversa por voz contínua está ativa — pause a escuta para usar o Segure para falar." (escuta ocupada). O botão de gravar (`iniciarGravacao`, `app/static/app.js:3810`) também **interrompe** a Mia antes de pedir o microfone e, se a escuta contínua estiver realmente ocupada, diz por quê. Cobertura: `tests/test_avatar_bargein.py::test_o_guard_do_ptt_nao_silencia_a_fala_da_mia`. **Manual:** passo 5 do QA |
| 7 | **Resposta longa** é falada em **pedaços de no máximo 1000 caracteres** | **FEITO (código) / PENDENTE (acústico)** | O **limite do servidor continua 1000** (`app/tts.py`: `MAX_TEXT_CHARS = 1000`; `POST /api/tts` com 1001 caracteres **continua respondendo 400** — o servidor **não** mudou). A quebra é **no cliente**: `dividirTextoEmPedacos` (`app/static/app.js:489`) com `MAX_CARACTERES_TTS = 1000` (`:470`), preferindo **fim de frase**, depois **fim de palavra**, e só então **corte seco**; **nenhum par de surrogates é partido** e a quebra é **sem perdas** (concatenar os pedaços reproduz o texto). Um pedaço **só com espaços nunca é pedido** (`pedacosParaPedir`, `app/static/app.js:536`) — o servidor responderia 400 e a sequência inteira morreria. Os pedaços são tocados **em sequência** e a emoção é **rearmada a cada pedaço** (cada pedaço é um segmento de áudio próprio). Cobertura: `tests/test_tts_chunking.py::test_o_limite_do_cliente_e_o_limite_do_servidor`, `::test_o_helper_puro_quebra_sem_perdas_e_respeita_o_limite`, `::test_o_servidor_ainda_rejeita_1001_caracteres`. **Manual:** passo 6 do QA |
| 8 | O estado **depois da interrupção** | **FEITO (código) / PENDENTE (acústico)** | A ordem de `interromperFala` (`app/static/app.js:2139`) é **parte do contrato**: (1) captura os handles vivos; (2) chama `window.MiaAvatar3D.cancelarAudio()` — que **cancela um áudio ainda em download** (o `playAudioUrl` da bridge aborta antes/depois do decode e nunca chega a `src.start`); (3) **para o som** e **fecha a boca do 2D** (`bocaPendenteLimpar`); (4) **liquida o gancho de fim pendente** (`audioFimPendente`) — a promessa de `tocarUrlAguardandoFim` **nunca fica pendurada**; (5) **só então** invalida o token (`falaTutoraToken += 1`); (6) aborta o pedido de TTS, zera `falaTutoraEmAndamento`, **reescreve a visibilidade dos botões** (`sincronizarBotaoEnviar`) e devolve a escuta (`resumirEscutaAposInterrupcao`) ou põe o pill em "pronta"/"Pausada". Na **bridge 3D**, `stopAudio` (`mia-bridge.mjs:178`) chama **`head.stopGesture()`** (o braço não fica congelado) e **`head.resetLips()`** (a boca fecha) e **muteia a saída a jusante do delay de 90 ms** (o que já está dentro do delay não vaza). O **pill** e os **botões** ficam coerentes: o pill mostra "A tutora ainda está falando — toque em Falar agora para responder." (`PILL_TEXTOS.bloqueadoFala`, `app/static/app.js:755`) enquanto a fala está no ar, e o controle fica visível **apenas** durante o turno. Cobertura: `tests/test_avatar_bargein.py::test_a_ordem_da_interrupcao_e_parte_do_contrato`, `::test_a_interrupcao_durante_o_decode_invalida_e_liquida_a_promessa`; `tests/test_avatar_bridge_contracts.py::test_bridge_contrato_mute_downstream_do_delay` |

**O que esta rodada NÃO afirma.** A guarda de eco **acústico** do
microfone continua **pendente de aparelho real** (o mesmo limite do R7):
o código garante que a escuta fica **suspensa** enquanto a Mia fala e
que a interrupção **devolve** a escuta, mas **quem prova** que o
alto-falante não é captado pelo microfone no mesmo ambiente é uma
**pessoa** com o aparelho. Do mesmo modo, o **gesto na tela** e o
**corte instantâneo do som** são garantidos no código (a ordem das
chamadas, a duração vinda do áudio, o cancelamento do download) e
**observados** por um humano com navegador — **esta seção não os dá
como verificados em CI**, porque **este repositório não declara nem
testa com navegador headless** (o procedimento é o script, não um teste
automatizado). O procedimento dos seis passos está impresso por
`scripts/qa_avatar_bargein.sh` (todo 8); ele **não** é evidência: um
passo só conta como observado quando alguém escreve PASS/FAIL com a
observação (ou BLOCKED com o motivo).

**Nota de escopo.** Esta rodada **não** introduziu duplex automático:
o microfone **continua suspenso** enquanto a Mia fala e o aluno **toma
a vez pelo botão**. Nenhum endpoint novo, nenhuma mudança no contrato
de `/api/chat`, `/api/stt`, `/api/tts` ou `/api/tts/reply`, nenhuma
dependência nova.
