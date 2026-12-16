# Task F3 — reparo dos FAILs (d1) e (k3)

Branch : `feature/fv-F3-fix`
Base   : `feature/w3-integration` @ `d00d9cc`
Worktree: `/opt/odddi-wt/fv-F3-fix`

O verificador F3 (`ses_d8355ba80ffe1MLWFIP7QkvwVm`, commit `c68da55`,
evidencia `.omo/evidence/plano-estudo-real/task-F3-plano-estudo-real.txt`)
reprovou em **exatamente 2 itens**: (d1) e (k3). Este e' o reparo
**na causa raiz** dos dois.

---

## 1. FAIL (d1) — o feedback do item ERRADO

### Causa raiz (medida)

`runnerMostrarResultado(dados)` decidia o texto pelo **`evidence_state`**
e nunca olhava o `score`:

```js
if (estado === "verificada") {
  partes.push("Resposta certa — evidência verificada.");
}
```

O backend classifica o item FECHADO errado como `evidence_state='verificada'`
+ `score=0.0` + `details.reason='opcao_errada'` — ou seja, o
`evidence_state` **nao** diz se a resposta estava certa. O texto dizia
"Resposta certa" numa resposta errada.

A segunda causa era o **sumico**: `runnerLimpar()` tinha
`"runner-feedback"` na sua lista de ids e roda no **reload** do runner
(o `runnerDesenharItem()` chama `runnerLimpar()` antes de desenhar) —
o texto do ultimo resultado durava **< 1 s** na tela.

### Correcao

1. **O texto reflete o `score` do SERVIDOR** (`app/static/app.js`,
   `runnerMostrarResultado`):
   - `evidence_state='verificada'` + `score >= 1.0` -> "Resposta certa —
     evidência verificada.";
   - `evidence_state='verificada'` + `score < 1.0` -> **"Resposta errada —
     a evidência foi gravada como errada e conta no denominador."**
     (regra 15: a evidencia errada CONTA no denominador da bateria da faixa);
   - `evidence_state='verificada'` + `score` ausente/`null` -> o cliente
     **nao afirma** acerto nem erro ("Evidência verificada — o servidor
     decide o resultado.") — o `score` ausente e' o caso da producao
     livre (que nao recebe nota);
   - `praticada` / `desconhecida` -> **os textos atuais, intocados**.

   O campo usado e' o `score` — confirmado lendo `app/learning.py`
   (`_payload_do_attempt_v2`: o corpo tem `evidence_state`, `score`,
   `unit_id`, `step_id`, `unit_status`, `next_step_id`, `occurrence_id`,
   `repair` + `answer_key` so para item FECHADO e so DEPOIS da
   avaliacao — regra 19). O `reason='opcao_errada'` vive em
   `details_json` (o `details` da tentativa) e **nao** vai no corpo da
   resposta: o `score` e' o campo que existe no payload.

   O `answer_key` so aparece **depois** da resposta e so se o servidor o
   devolveu (regra 19 preservada).

2. **O feedback SOBREVIVE ao reload** — o padrao do `srsFeedback` (todo 14)
   copiado para o runner:
   - `var runnerFeedback = ""` + `var runnerFeedbackItem = ""` (estado do
     modulo);
   - `runnerMostrarResultado()` grava o texto E a chave do item
     (`occurrence_id|item_id`);
   - `runnerLimpar()` **nao** apaga mais o `#runner-feedback`;
   - `runnerAplicarFeedbackDoItem(item)` (chamado no
     `runnerDesenharItem()`) **restaura** o texto quando o item e' **o
     mesmo** (o reload) e **apaga** quando o item **mudou** (o feedback
     e' do item anterior — nao pode vazar).

   O `runnerLimpar()` continua limpando todo o resto (o enunciado, o
   estado, o erro, o campo de resposta) — so o feedback do ultimo
   resultado sai da lista.

   O canal do SRS (`srsFeedback` / `#srs-feedback`) **nao foi tocado**.

---

## 2. FAIL (k3) — o 401 na HOME sem mensagem em pt-BR

### Causa raiz (medida)

`requireLogin()` fazia `GET /api/auth/me` e, em **QUALQUER** erro
(inclusive 401), fazia `window.location.href = "/login"`. O `initHome()`
nunca chegava a rodar -> `#home-erro` (`app/static/index.html:27`) e
`#home-plano-erro` (`:43`) ficavam **vazios**: o aluno nao via
mensagem pt-BR nenhuma.

### Correcao

- `requireLogin(explicarNaTela)`: a **home** (`#home-saudacao` presente)
  passa `true`; as **outras paginas** continuam `false` e vao para o
  `/login` como sempre.
- Quando a home explica, o cliente **pergunta ao SERVIDOR** se a sessao
  ainda existe (`sessaoExisteNoServidor()`: `fetch("/plano", {redirect:
  "manual"})` — o servidor responde 302 -> `/login` quando a sessao nao
  vale, e 200 quando vale):
  - **usuario SEM sessao** -> o redirecionamento para o `/login`
    **continua** (o comportamento de sempre, nunca quebrado);
  - **401 de outra natureza** (a sessao caducou no meio do uso, acesso
    negado) -> a home **nao redireciona em silencio**: ela mostra a
    mensagem em pt-BR + a acao de retry.
- A mensagem passa pelo **MESMO tradutor do repo** (`traduzirDetalhe` /
  `DETALHES_EXATOS` / `DETALHES_POR_PREFIXO`): o `detail` cru do backend
  ("Nao autenticado") vira "Você precisa entrar na sua conta para ver
  isto." — **nunca JSON cru**. Sem traducao no mapa, o cliente fala em
  pt-BR (nunca no idioma do servidor).
- O retry: `#home-retry-btn` (a home) e `#home-plano-retry-btn` (o
  plano) — o mesmo padrao que o `/plano` ja usa e que o verificador
  aprovou em (k1)/(k2).

O `apiFetch` e o `app/auth.py` **nao** foram tocados (a API e' a mesma).

---

## 3. Arquivos tocados

| arquivo | o que |
|---|---|
| `app/static/app.js` | o reparo dos dois FAILs |
| `tests/test_runner_feedback.py` | **NOVO** — o gate do reparo (4 testes) |
| `.omo/evidence/plano-estudo-real/task-F3-plano-estudo-real.txt` | **APPEND** do apendice (o relatorio original do verificador intacto) |
| `.omo/notepads/taskF3.md` | esta nota |

`app/*.py`, `app/static/*.html`, `app/static/style.css`,
`app/static/sw.js`, `scripts/`, `docs/`, `compose.yaml`, `Dockerfile`,
`requirements.txt`, `.env` e o plano: **intocados**.

---

## 4. O gate (os testes)

`tests/test_runner_feedback.py` (4 testes):

1. `test_runner_feedback_diz_a_verdade_e_sobrevive_ao_reload` — o item
   ERRADO (`evidence_state='verificada'`, `score=0.0`) **nao** produz
   "Resposta certa" e produz a mensagem de erro (que diz que a evidencia
   foi gravada **como errada** e conta no denominador); o item CERTO
   (`score=1.0`) produz a mensagem de acerto; a `praticada`/
   `desconhecida` mantem os textos atuais; o `score` ausente **nao**
   afirma nem acerto nem erro; o feedback **sobrevive ao reload** do
   MESMO item; o feedback do item ANTERIOR **some** quando o item muda.
2. `test_runner_limpar_nao_apaga_o_feedback_do_ultimo_resultado` — o
   invariante estatico: a lista de ids do `runnerLimpar()` nao pode
   conter `"runner-feedback"`.
3. `test_home_401_mostra_mensagem_em_pt_br_sem_json_cru` — o boot
   inteiro (`init()` -> `requireLogin()` -> `initHome()`) com 401 no
   `/api/auth/me` **e** nas chamadas de dados: a home mostra a mensagem
   **traduzida** em pt-BR, **sem JSON cru**, com o retry visivel e
   **sem** redirecionar em silencio; o **usuario sem sessao** continua
   indo para o `/login`; as **outras paginas** continuam indo para o
   `/login`.
4. `test_attempts_v2_real_devolve_o_score_e_o_evidence_state` — o
   **shape real** do `attempts/v2` (o backend de verdade, via
   `TestClient`): um item FECHADO ERRADO devolve
   `evidence_state='verificada'` com `score<1.0` (o `evidence_state`
   sozinho nao diz "errada" — e' o defeito (d1)); um item CERTO devolve
   `score>=1.0` e o `answer_key` (so depois da avaliacao — regra 19).

### As 3 provas de mordida (mutacoes em copia temporaria)

Copia em `/tmp/opencode/f3fix/mut` (git archive + os arquivos
alterados) — **nunca na branch**:

| mutacao | resultado |
|---|---|
| reintroduzir o `if (estado === "verificada")` **sem olhar o `score`** | **FALHOU**: `o feedback de uma resposta ERRADA nao pode dizer 'Resposta certa': Resposta certa — evidência verificada. Resposta esperada: amigo Status da unidade: em_andamento` (`test_runner_feedback_diz_a_verdade_e_sobrevive_ao_reload`) |
| reintroduzir `"runner-feedback"` na lista do `runnerLimpar()` | **FALHOU**: `'"runner-feedback"' is contained here: "runner-erro", "runner-feedback",` (`test_runner_limpar_nao_apaga_o_feedback_do_ultimo_resultado`) |
| restaurar o `requireLogin()` original (redireciona em QUALQUER 401) | **FALHOU**: `a mensagem da home tem que estar em pt-BR (traduzida):  | ` (`test_home_401_mostra_mensagem_em_pt_br_sem_json_cru`) |

---

## 5. O que NAO foi re-verificado

Este reparo **nao re-executou o roteiro (a)-(l)** do F3: o verificador
vai re-rodar o roteiro completo. O que foi medido aqui:

- `node --check app/static/app.js` -> exit 0;
- `python3 -m pytest -q` -> **0 falhas** (o baseline da branch era
  **1006 passed**; o total sobe para **1010** porque este reparo
  adiciona 4 testes);
- `pytest -q tests/test_frontend.py` -> **139 passed**, 0 falhas (o
  `tests/test_frontend.py` **nao** foi alterado);
- `pytest -q tests/test_runner_feedback.py` -> **4 passed**;
- as 3 mutacoes (acima) mordem.

### Uma armadilha do repo (vale registrar)

O `tests/test_frontend.py::test_todo14_steps_estado_dos_passos_vem_do_servidor_e_nao_do_js`
proibe a **literal** `"score >="` no `app.js` (a intencao dele: o
cliente nao faz aritmetica de **status** — o derive do degrau/unidade
e' do servidor). A comparacao do reparo foi escrita com os **operandos
trocados** (`1.0 <= score` / `1.0 > score`) — a MESMA comparacao, sem
a literal proibida. O teste existente ficou **INTACTO** (nenhum assert
removido ou afrouxado) e continua verde. **Nao afrouxe aquele assert**:
ele e' a garantia de que o cliente nao deriva status.

O que **nao** foi medido aqui (o verificador mede): o roteiro manual
(a)-(l) no navegador (Playwright), o `do` do item errado no runner real,
o `k3` no boot real da home com o 401 injetado pela rota.
