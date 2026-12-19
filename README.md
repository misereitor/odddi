# ODDDI / Mia

Tutora de inglês com voz: conversa por áudio, corrige, ensina e acompanha seu progresso rumo à fluência. Feita para rodar em produção local (LAN ou Docker) e em modo PWA.

## O que ela faz

- **Conversa por voz** em inglês e português, com reconhecimento de fala fiel (mantém gaguejos e erros, não "arruma" o que você falou) e respostas faladas com voz própria.
- **Correções e dicas** em cada turno: no máximo uma correção por vez, reage ao conteúdo antes de corrigir.
- **Personas** ajustáveis: acolhedora, direta, dinâmica (se adapta à dificuldade) e professora.
- **Currículo por módulos e níveis** (A1 a C1), com vocabulário, frases-modelo e tópicos de conversa, escada de 4 passos e repetição espaçada (SRS).
- **Plano do dia** com metas, diagnóstico inicial (placement) e página de progresso.
- **Painel admin** de uso (`/admin`).

## Stack

- Python 3.12 + FastAPI + Uvicorn
- Frontend estático (HTML/CSS/JS) como PWA, com avatar 3D
- STT: local (Qwen ASR / faster-whisper) ou via API
- TTS: OmniVoice (voz clonada), Kokoro, Fish Audio/ElevenLabs via API
- LLM: Ollama local ou provedores externos (OpenRouter, Gemini, Groq, etc.), com fallback entre modelos
- SQLite como banco de dados

## Como rodar

### Docker (recomendado)

```bash
cp .env.example .env    # nunca commitar o .env
docker compose up -d --build
curl -s http://127.0.0.1:3100/health
```

A app sobe em `127.0.0.1:3100` por padrão (`BIND_ADDR`/`APP_PORT` no `.env`).

### Local (sem Docker)

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
set -a && . ./.env && set +a
uvicorn app.main:app --host 127.0.0.1 --port 3100
```

## Configuração

Tudo vem do ambiente (veja `.env.example`, cada variável tem comentário). Principais grupos:

| Grupo | Exemplos |
|---|---|
| Servidor | `BIND_ADDR`, `APP_PORT`, `DB_PATH`, `ALLOW_REGISTRATION` |
| LLM | `LLM_PROVIDER`, `TUTOR_MODEL`, `LLM_API_KEY`, `*_API_KEY`, `LLM_MODEL_COOLDOWN_SECONDS` |
| STT | `STT_PROVIDER`, `STT_ENGINE`, `STT_API_MODEL`, `STT_DENOISE`, `QWEN_ASR_*` |
| TTS | `TTS_PROVIDER`, `TTS_VOICE_EN/PT`, `OMNIVOICE_*`, `ELEVENLABS_*` |

Chaves de API nunca têm valor padrão: sem ela, aquele provedor simplesmente fica indisponível e a app cai no fallback.

## Endpoints principais

- `/login`, `/onboarding`, `/conversa` (voz), `/plano`, `/progresso`, `/privacidade`, `/admin`
- `/health` — status da app, LLM, STT e TTS
- `/api/*` — autenticação, tutor, lições, STT, TTS, plano, progresso

## Testes

```bash
python3 -m pytest -q
```

São 60 arquivos de teste cobrindo voz, STT, TTS, currículo, lições, segurança, API e frontend.

## Estrutura

```
app/               código da aplicação
  main.py          rotas HTTP e páginas
  tutor.py         prompt, persona e regras de ensino
  llm.py           provedores e fallback de modelos
  stt.py           reconhecimento de fala
  tts.py           síntese de voz
  learning.py      plano, preferências e validação
  lesson_engine.py lições e práticas
  curriculum.py    + curriculum.json (conteúdo curado)
  apostila.py      metodologia do workbook
  db.py            SQLite, migrações e repos
  admin.py         painel de uso
  static/          frontend (PWA, avatar 3D)
docs/              documentação de arquitetura e decisões
scripts/           utilitários operacionais
tests/             suíte de testes
```

## Documentação

- `docs/runbook.md` — operação (subir, logs, deploy, migração)
- `docs/curriculum.md` — currículo e contrato de evidência
- `docs/model-decision.md` / `docs/tts-decision.md` — escolhas de modelo e voz
- `docs/verificacao-v2.md` — verificação da versão 2

## Licença

MIT — veja [LICENSE](LICENSE).
