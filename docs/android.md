# Acesso pelo Android — guia honesto

Este guia explica como abrir o app num celular Android. O ponto que
nada aqui pode contornar: **o microfone do navegador só funciona em
conexão segura** — HTTPS válido, ou o endereço local `127.0.0.1` na
própria máquina. Endereço IP comum da rede local (`http://192.168.x.x`)
NÃO é conexão segura: o navegador bloqueia o microfone nesse caso
(texto e escuta funcionam; voz para falar, não).

Nenhuma das opções abaixo é feita pelo app: são passos do operador
(quem administra o PC/servidor), feitos uma vez.

## Diagrama

```
  PC (servidor, docker compose)          Celular Android (cliente)
  ┌──────────────────────────────┐       ┌───────────────────────┐
  │ app 127.0.0.1:3100           │       │ Chrome                │
  │ llm (Ollama interno)         │       │  └─ app instalado     │
  │ modelos de voz (whisper/TTS) │       │     (PWA) ou aba      │
  └──────────────────────────────┘       └───────────────────────┘
        ▲                                        ▲
        │  USB+adb (Opção A)  ·  rede privada   │
        │  com HTTPS (Opção B)  ·  LAN HTTP (C)  │
        └────────────────────────────────────────┘
  O PC precisa estar ligado; a sessão é a mesma conta dos outros aparelhos.
```

## Pré-requisitos comuns

- Stack de pé no PC: `docker compose up -d` na raiz do projeto e
  `curl http://127.0.0.1:3100/health` respondendo `ok`.
- Celular e PC na mesma rede (Opções A/C) ou na mesma rede privada
  (Opção B).
- Conta criada (tela de login, “criar conta”).

## Opção A — Cabo USB (desenvolvimento/depuração)

Requer depuração USB ativa no Android e `adb` instalado no PC.

```bash
# no PC, com o celular conectado por USB:
adb reverse tcp:3100 tcp:3100
```

No Chrome do Android, abra `http://127.0.0.1:3100`.

- O endereço é local no aparelho → **contexto seguro → microfone OK**.
- Só funciona com o cabo conectado e a depuração ativa; não é para
  uso contínuo.
- Ao desconectar, o redirecionamento cai (`adb reverse --list` mostra
  os ativos; remover com `adb reverse --remove tcp:3100`).

## Opção B — Tailscale + HTTPS (recomendada para uso contínuo)

Instale o Tailscale no PC e no celular, entre na mesma conta, e no PC
publique o app local com HTTPS:

```bash
# no PC (passos do OPERADOR, uma vez — o app não faz isto por você):
tailscale serve --bg http://127.0.0.1:3100
# saída: uma URL https://<maquina>.<tailnet>.ts.net
```

Abra essa URL https no Chrome do Android e entre com sua conta.

- **Microfone OK** (HTTPS válido = conexão segura).
- App instalável como PWA (ver “Instalar o PWA” abaixo).
- Nenhuma porta do roteador é aberta e o PC continua escutando só em
  `127.0.0.1:3100` (o bind padrão não muda).
- Limitação: Tailscale precisa estar ativo nos dois aparelhos; sem o
  PC ligado (ou sem o `tailscale serve` ativo), o app não abre.

## Opção C — Rede local direta (HTTP, sem microfone)

No `.env` do projeto, `BIND_ADDR=0.0.0.0` + `docker compose up -d`
(expõe o app no IP do PC para toda a rede local; ver aviso no
`.env.example`). No celular, abra `http://<IP-do-PC>:3100`.

- **AVISO — microfone BLOQUEADO por HTTP** (exceto em
  `127.0.0.1`): nesta opção só texto e escuta da tutora funcionam.
  Não prometa voz ao aluno nesta configuração.
- A sessão viaja por HTTP sem `Secure`: só em rede local confiável.
- Nunca exponha o app à internet sem HTTPS e conta forte — este
  projeto não foi feito para acesso público direto.

## Instalar o PWA na tela inicial

1. Abra o app no Chrome Android via Opção A ou B (conexão segura).
2. Menu ⋮ → **Instalar app** (ou “Adicionar à tela inicial”).
3. Ícone “Inglês com a Mia” aparece na tela inicial; ao abrir, roda em
   tela cheia (modo `standalone`), sem barra do navegador.

Limitações do modo instalado, honestas:

- O PWA é só a casca: **conversas, correções e progresso exigem rede**
  até o PC. Sem conexão, o service worker mostra a página simples
  “você está sem conexão” — ele nunca inventa dados nem guarda
  respostas de API no cache.
- O PC servidor precisa estar ligado e acessível (Opção B/C), e a
  sessão precisa estar válida (login expira como no navegador).

## Firewall (Windows/Linux) — nota breve

- Windows: na primeira subida em `BIND_ADDR=0.0.0.0`, o Firewall do
  Windows pode perguntar sobre o Docker — libere apenas em rede
  privada/confiável, nunca em rede pública.
- Linux: com `ufw`, só se for usar a Opção C:
  `sudo ufw allow from <rede-local> to any port 3100 proto tcp`
  (restrinja à sua rede; não abra `3100` para o mundo).
- Opções A e B não pedem regra nova de firewall (USB / rede privada).

## Resumo das opções

| Opção | Microfone | PWA instalável | Uso |
|---|---|---|---|
| A — USB + adb reverse | Sim (`127.0.0.1`) | Sim | Desenvolvimento, com cabo |
| B — Tailscale + HTTPS | Sim | Sim | **Uso contínuo recomendado** |
| C — LAN HTTP (`BIND_ADDR=0.0.0.0`) | **Não** | Não | Só texto/escuta em casa |

A página `/privacidade#android-access` do app resume estas opções
para o aluno; este arquivo é o passo a passo do operador.
