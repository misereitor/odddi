# SUMMARY — pacote de evidência do plano `plano-estudo-real`

**PACOTE INTERMEDIÁRIO.** Este arquivo é montado pelo **todo 20**
(`task-20-plano-estudo-real.txt`). O **pacote FINAL** — com as linhas
**F1-F4** e a assinatura do veredito — é montado DEPOIS, no passo de
**empacotamento final** da *final verification wave*, quando os 4
verificadores independentes rodarem.

- worktree: `/opt/odddi-wt/w4-todo20`
- branch: `feature/w4-todo20`
- base: `feature/w3-integration` @ `4bd3f69` (988 testes verdes)
- data: 2026-12-15 (UTC)

---

## 1. A tabela "todo → critério → status" (os 20 todos)

| todo | critério | status |
|---|---|---|
| 1 | migração v9→v10 aditiva e idempotente, com fixture v9 congelado, `PRAGMA integrity_check`, `foreign_key_check` e falha injetada | **PASS** — `task-1-plano-estudo-real.txt` |
| 2 | currículo como fonte única (passos, prompt, seeding, placement via API) + escada de 4 passos por unidade | **PASS** — `task-2-plano-estudo-real.txt` |
| 3 | contrato de evidência de 3 estados (`verificada`/`praticada`/`desconhecida`), derive de unidade, retenção 7d com denominador explícito | **PASS** — `task-3-plano-estudo-real.txt` |
| 4 | plano de hoje determinístico (SRS + repetição + tarefa nova), sondagem orçada, `plan_id` estável | **PASS** — `task-4-plano-estudo-real.txt` |
| 5 | nível adaptativo com métricas observadas, limiares de subida/descida, razão visível, histórico e ajuste de suporte no plateau | **PASS** — `task-5-plano-estudo-real.txt` |
| 6 | feedback dirigido a uma família de erro por sessão, ladder de reparo de 4 degraus, parse tolerante | **PASS** — `task-6-plano-estudo-real.txt` |
| 7 | sessão ligada à unidade e ao passo ativo, `plan/start`/`plan/current`/`plan/skip`/`plan/finish` idempotente e atômico | **PASS** — `task-7-plano-estudo-real.txt` |
| 8 | evidência amarrada à sessão e à origem (prova de STT, 4 resultados distintos, `attempts/v2`) | **PASS** — `task-8-plano-estudo-real.txt` |
| 9 | insights da faixa como ESPELHO do estado (nunca gatilho), separado da meta do dia | **PASS** — `task-9-plano-estudo-real.txt` |
| 10 | prompt com `goal`, `meta_dia_min` e família-alvo + parse tolerante (o LLM nunca dá nota) | **PASS** — `task-10-plano-estudo-real.txt` |
| 11 | SRS com 2 canais (`revisado`/`autoavaliado`), oportunidades agendadas, seeding curado, `vocab_dominio` honesto | **PASS** — `task-11-plano-estudo-real.txt` |
| 12 | backup verificado do volume `dados_db` como pré-requisito de deploy (gate de WAL) | **PASS** — `task-12-plano-estudo-real.txt` |
| 13 | métricas honestas na home (acentos, rótulos, estados derivados) | **PASS** — `task-13-plano-estudo-real.txt` |
| 14 | o autoteste NÃO revela a tradução antes da resposta (regra 19) + cartões do plano | **PASS** — `task-14-plano-estudo-real.txt` |
| 15 | `/conversa`: runner de passo, vínculo de sessão e conclusão derivada | **PASS** (cópia da branch de origem; pendente de merge) — `task-15-plano-estudo-real.txt` |
| 16 | ladder de reparo e cartão de correção tolerante (grau real da escada + cobertura que morde) | **PASS** — `task-16-plano-estudo-real.txt` |
| 17 | métricas honestas, a11y e acentos nos erros de servidor | **PASS** — `task-17-plano-estudo-real.txt` |
| 18 | service worker com `CACHE_NAME` bump, sem CDN, manifesto e offline | **PASS** — `task-18-plano-estudo-real.txt` |
| 19 | documentação: currículo, runbook e verificação | **PASS** (cópia da branch de origem; pendente de merge) — `task-19-plano-estudo-real.txt` |
| 20 | suíte completa (0 falhas), regressão ponta a ponta + cadeia pública da faixa, evidência empacotada e saneada | **PASS** — `task-20-plano-estudo-real.txt` |
| 21 | smoke end-to-end no container (o ÚNICO ponto que toca o LLM local real) | **PENDENTE (smoke)** — opcional e independente; não bloqueia o todo 20 |

**Total: 20 de 20 todos com evidência real. 0 falhas.**

### As linhas que ainda dependem de merge

- **15** → a evidência foi COPIADA de `feature/w3-todo15` (mesmo conteúdo, via `git show`), para que o aceite (4) — "existe um arquivo para N=1..20" — seja verificável já neste worktree; o root vai mergear a branch.
- **19** → a evidência foi COPIADA de `feature/w4-todo19` (mesmo conteúdo, via `git show`); o root vai mergear a branch (junto com os 6 scripts `qa_task19_*`).

> **AÇÃO PENDENTE DO ROOT:** quando mergear os todos 15 e 19, **regenerar este `SUMMARY.md`** (o commit final) para trocar as marcas "pendente de merge" por "PASS", e mover os 6 scripts `qa_task19_*.py`/`.sh` de `.omo/evidence/plano-estudo-real/` para `.omo/qa/` — o aceite (6) do grep (`= 0 ocorrências`) continua valendo depois do merge.

---

## 2. A cadeia pública da faixa (o único todo que reúne TODOS os produtores)

Prova pública montada no **todo 20** (`tests/test_regressao_e2e.py`), por HTTP, sem `INSERT` direto em `attempts`/`learning_sessions`:

| sub-etapa | o que se prova | status |
|---|---|---|
| (8a) | 2 sessões elegíveis **ENCERRADAS** com accuracy >= 0.80 e retenção 7d >= 0.80 → a **3ª** sessão elegível (montada pelo `plan/start`) traz **1 item de sondagem** (`kind='sondagem'`, da faixa seguinte) | **PASS** |
| (8b) | o aluno **acerta** a sondagem → `plan/finish` → `level/insights` devolve a faixa **promovida** (A1 → A2), `reason` não vazio e `level_history_json` com **1** entrada | **PASS** |
| (8c) | **contra-teste**: sondagem **ERRADA** → a faixa **não** sobe, o `reason` nomeia "sondagem não acertada" e a sessão **continua elegível** | **PASS** |
| (8c1) | **contra-teste da sondagem NÃO VERIFICADA**: resposta certa com prova STT de **baixa confiança** (0.5, prova íntegra, texto inalterado) → evidência `desconhecida` com `score=1.0` → a faixa **não** sobe e o `reason` nomeia "sondagem não verificada" | **PASS** |
| (8c2) | a evidência registra a **bateria inteira** da 3ª sessão (quantos `verificada`, quais `item_id`, a accuracy) — e não só o acerto da sondagem | **PASS** |
| (8d) | a cadeia é percorrida **por HTTP** (nenhum `INSERT` direto em `attempts`/`learning_sessions`) | **PASS** |
| (8e) | o ajuste do plateau manifesta-se no **`s3`** (apoio = frase-modelo da unidade, nunca a chave do item avaliado) e no **`s2`** (exigência reduzida: uma palavra em vez de uma frase); o **`s4`** não recebe nenhuma das duas; e **nenhuma** altera a contagem da bateria (`BAND_MIN_VERIFIED_ITEMS` continua 3) | **PASS** |

**Nenhuma limitação do motor a documentar no item 8e**: o motor (`app/plan.py`, todo 4) **implementa** os dois destinos do ajuste. Nenhum arquivo de `app/` foi alterado e nenhuma condição foi apagada para o teste passar.

---

## 3. Não verificado (aparelho real)

Tudo abaixo **NÃO** foi verificado neste ambiente — e nada aqui afirma o contrário. Cada item precisa de hardware ou de uma configuração que não existe neste host.

1. **Voz contínua em aparelho Android real** — o loop de voz contínua (`R7`) foi exercitado só com fake-mic do Playwright; no aparelho, o comportamento de interrupção, de rejeição (negado/silêncio/lixo) e de retomada precisa de um **Android físico** com microfone físico.
2. **Microfone físico no Chrome Android** — o fake-mic do Playwright **não** substitui isto (o `docs/verificacao-v2.md` já registra essa limitação do R4). Os caminhos são os do `docs/android.md` (Opção A: USB/adb; Opção B: HTTPS/Tailscale).
3. **STT real (fala humana)** — o STT foi testado com fixtures de voz sintetizada (`tests/fixtures/audio/`, `tests/fixtures/stt_cases.json`) e, no todo 20, com um **engine FAKE** de confiança baixa. A taxa de erro com fala humana real (WER) e a calibração real do `confidence` do STT **não** estão verificadas.
4. **TTS real (Kokoro no container)** — a síntese foi exercitada por contrato (formato da resposta, voz por idioma, cache), não por audição humana. A qualidade, a prosódia e a latência real da voz em fone de ouvido **não** estão verificadas.
5. **HTTPS real no aparelho** — o bind do app segue em `127.0.0.1`; nada foi exposto na LAN. Tailscale/certs **não** foram configurados neste host.
6. **PWA offline no aparelho** — instalar o PWA pela tela inicial (ícone, modo `standalone`), reabrir pelo ícone e navegar offline **no aparelho**: não verificado. O service worker foi verificado por contrato (escopo, `CACHE_NAME`, sem CDN) e por inspeção do cache no host.
7. **Teclado virtual, tamanho real de tela e sessão longa de uso** — a probe de resize simula o viewport; não substitui o teclado virtual real do aparelho.
8. **O smoke do todo 21 (container + LLM local real + build)** — o smoke exige imagem/blob presente, registro de build `commit → image ID`, porta isolável e disco acima do gate. Nada disso foi preparado aqui; por isso a linha 21 está `PENDENTE (smoke)`.

---

## 4. O pacote INTERMEDIÁRIO e o que falta para o FINAL

Este `SUMMARY.md` é o **pacote intermediário**. O **pacote final** acrescenta:

| linha | o que é | quem assina |
|---|---|---|
| F1 | o veredito do **verificador 1** | o verificador 1 (final verification wave) |
| F2 | o veredito do **verificador 2** | o verificador 2 |
| F3 | o veredito do **verificador 3** | o verificador 3 |
| F4 | o veredito do **verificador 4** | o verificador 4 |

Os 4 verificadores **não** são exigidos pelo todo 20 — eles rodam **depois** e é o passo de empacotamento final quem fecha o pacote.

---

## 5. Os números da rodada

| medida | valor |
|---|---|
| suíte completa | **993 passed, 0 failed** (exit 0) |
| base antes deste todo | 988 passed |
| testes novos | 5 (`tests/test_regressao_e2e.py`) |
| deselected | 0 |
| tempo da suíte | 228.04s (3m50s) |
| `node --check app/static/app.js` | exit 0 (sem saída) |
| o `grep` de segredo do aceite (6) sobre `.omo/evidence/plano-estudo-real/` (o padrão literal não é transcrito aqui: ele CONTÉM o termo que a evidência precisa zerar) | **0 ocorrências** |
| arquivos de evidência `task-<N>` para N=1..20 | 20/20 presentes |
| GPU | nenhuma (o STT do contra-teste usa engine FAKE) |
| rede | nenhuma externa (o LLM é o mock local `tests/mock_llm_server.py`) |
| portas de produção tocadas | nenhuma (3000/WAHA, 443/80/nginx, 8000) |
| arquivos de produto alterados | **nenhum** (`app/`, `scripts/`, `docs/`, `compose.yaml`, `Dockerfile`, `requirements.txt`, `.env`) |
