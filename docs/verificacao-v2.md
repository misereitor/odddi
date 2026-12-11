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
| 5 | Negado, silêncio/lixo, LLM fora, interromper | **FEITO** (com nota) | Negado (browser limpo, sem permissão): erro PT "Não consegui acessar o microfone… Libere a permissão…". Lixo (bytes não-áudio): 400 amigável, sem stacktrace. Silêncio (wav 1s): 200 sem erro — o whisper alucinou "Thank you."; a UI tem o fluxo de confirmação, mas silêncio pela UI não foi exercitado. LLM parado (só o llm deste projeto; restart depois): erro PT com o texto mantido. Interromper: pill "Mia falando" → botão Interromper → pill "Pausada". |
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
