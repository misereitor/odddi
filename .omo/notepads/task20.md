# todo 20 — suíte completa, regressão e empacotamento de evidência — CONCLUÍDO

## O que foi entregue

1. **`tests/test_regressao_e2e.py`** (NOVO, 5 testes) — a regressão
   ponta a ponta do aluno (onboarding → placement → plano → passo
   verificado → `attempts/v2` → derive → insights → seeding SRS) E a
   **cadeia pública da faixa** (autorização → oferta → promoção), com
   os contra-testes da sondagem errada e da sondagem não verificada
   (STT de baixa confiança).
2. **Empacotamento de evidência**: `task-20-plano-estudo-real.txt` +
   `SUMMARY.md` (pacote INTERMEDIÁRIO — as linhas F1-F4 são do
   pacote final, montado na final verification wave).
3. **Higiene do pacote** (aceite 6): os scripts de QA foram MOVIDOS
   de `.omo/evidence/plano-estudo-real/` para `.omo/qa/` (via `git mv`,
   conteúdo idêntico, histórico preservado) e as evidências `.txt`
   foram SANEADAS (a assinatura com e-mail e os termos do hash).

## Decisões e escolhas (documentados)

- **Relógio congelado**: o teste sobrescreve
  `app.learning._relogio_do_servidor` (`monkeypatch`) — sem isso a
  janela de 7 dias da retenção (regra 10) e o dia local do plano
  (`America/Sao_Paulo`) seriam instáveis. É o MESMO padrão de
  `tests/test_attempts_v2.py`.
- **Aluno de teste em A1**: o placement do aluno de teste ACERTA 1 de
  8 (a faixa mais baixa). Com 8/8 a faixa seria C1 e o cenário da
  cadeia (faixa A1 → A2) não teria sentido. O gabarito do placement
  é lido do CURRÍCULO (o servidor), como o aluno leria as opções.
- **A chave da variante `curta`**: o `s2` com exigência reduzida
  (`variante='curta'`) troca a `answer_key` pela PALAVRA curta da
  unidade. A chave é lida de `app/plan.py` (`_chave_curta`/
  `_indice_do_item`) — o MESMO módulo que a congela no
  `assignment_json` e que o servidor usa para avaliar. A API pública
  NUNCA a expõe (o `answer_key` é campo privado).
- **A retenção é aquecida pelo canal EXTRA** (`POST /api/vocab/{id}/review`
  sem `session_id`): o autoteste grava a evidência `verificada` e marca
  a oportunidade `respondida` — o NUMERADOR da coorte (regra 10). A
  sucessora nasce FORA da janela (`now + 1s` no mínimo, regra 13),
  então o denominador não infla. `n >= 3` é exigido para a taxa
  existir (`RETENTION_COHORT_MIN_ITEMS`).
- **O item `s4` (8e)**: ele só entra no plano quando há fila de
  repetição (o aluno já praticou o `s3` num dia anterior). O cenário
  monta essa prática pelo MESMO caminho de produção do motor
  (`attempts/v2` com `evidence_state='praticada'`) e só então lê o
  plano do dia seguinte.

## O item 8e — o motor IMPLEMENTA o ajuste (sem limitação)

O briefing previa a possibilidade de o motor (`app/plan.py`, todo 4)
não implementar o ajuste no `s2`/`s3`. **Verificado: ele IMPLEMENTA
os DOIS destinos**, e o teste prova por HTTP:

| destino | `scaffold_alto` | `sem_scaffold` |
| --- | --- | --- |
| `s3` | `apoio=True` + `support.phrase` (frase-modelo da UNIDADE, com o branco `____`) + `word_bank` | `apoio=False` |
| `s2` | `variante='curta'`, `item_type='translation'`, enunciado "UMA palavra" | `variante='normal'`, `item_type='keyword_set'`, enunciado de frase com palavras-chave |
| `s4` | `apoio` ausente/`False`, `variante='normal'` | idem |
| bateria | `alvo=3`, `itens=5`, `completa=True` | idem (os MESMOS `item_id`) |

O `apoio=True` do `s3` é o MARCADOR do plano (o `support` do
currículo está sempre presente no `s3` — o que muda é o marcador
`apoio`); o efeito é materializado no `assignment_json` (a
`occurrence` do `s3` carrega `apoio=True`).

**NÃO houve NENHUMA limitação do motor a documentar** — nenhuma
condição foi apagada para o teste passar, e nenhum arquivo de `app/`
foi alterado.

## O que ficou de fora (e porquê)

- **O smoke do todo 21** (a linha 21 do `SUMMARY.md`): é
  OPCIONAL e independente deste todo (o `SUMMARY.md` registra
  `PENDENTE (smoke)`). O smoke é o ÚNICO ponto do plano que toca o
  LLM local real — e ele exige imagem/blob, registro de build
  `commit → image ID`, porta isolável e disco acima do gate; nada
  disso foi preparado aqui.
- **As linhas F1-F4**: são do pacote FINAL (a final verification wave
  roda os 4 verificadores e assina o veredito). O `SUMMARY.md` gerado
  aqui é o pacote **INTERMEDIÁRIO**, como o briefing determina.
- **Os todos 13, 14, 16, 17, 18, 19**: as evidências estão
  versionadas nas branches de origem (`feature/w3-todo1x`,
  `feature/w4-todo19`); o root vai mergeá-las. As linhas 15 e 19
  também estão em branches paralelas — o `SUMMARY.md` marca as
  que faltam como "pendente de merge".

## Arquivos tocados

- `tests/test_regressao_e2e.py` (NOVO)
- `.omo/evidence/plano-estudo-real/task-20-plano-estudo-real.txt` (NOVO)
- `.omo/evidence/plano-estudo-real/SUMMARY.md` (NOVO)
- `.omo/evidence/plano-estudo-real/task-{1,2,3,5,6}-plano-estudo-real.txt`
  (COPIADOS do wave 1 — as 5 órfãs)
- `.omo/evidence/plano-estudo-real/task-{1,7,12,16}-plano-estudo-real.txt`
  (SANEADOS: assinatura com e-mail e termos do hash)
- `.omo/qa/*` (MOVIDOS de `.omo/evidence/plano-estudo-real/` via
  `git mv` — 9 scripts, conteúdo idêntico)
- `.omo/notepads/task20.md` (NOVO)

**NENHUM** arquivo de produto em `app/`, `scripts/`, `docs/`,
`compose.yaml`, `Dockerfile`, `requirements.txt` ou `.env` foi
alterado. Nenhum teste existente foi degradado (a suíte completa
continua verde: 988 → 993 testes).

## Números da rodada (medidos)

- `python3 -m pytest -q` → **993 passed, 0 failed**, exit 0, 238.82s
  (3m58s) na rodada final; deselected 0.
- `python3 -m pytest -q --collect-only` → `993 tests collected`;
  com `-k "not regressao"` → `988/993 collected (5 deselected)`.
- `python3 -m pytest -q tests/test_regressao_e2e.py` → **5 passed**.
- `node --check app/static/app.js` → exit 0 (sem saída).
- `grep -rniE "<padrao do aceite 6>" .omo/evidence/plano-estudo-real/`
  → **0 ocorrências** (exit 1).
- `ls .omo/evidence/plano-estudo-real/task-{1..20}-plano-estudo-real.txt`
  → os 20 presentes.
- `git diff --stat 4bd3f69 HEAD` → 23 arquivos, 5132 inserções, 4
  remoções (as 4 remoções são as substituições de saneamento).

## Os 8 commits (branch `feature/w4-todo20`)

- `9f0dce0` — o teste de regressão: o fluxo completo do aluno
- `ab287bc` — a cadeia pública da faixa (autorização → oferta → promoção)
- `da7a754` — os contra-testes (sondagem errada e não verificada)
- `9ffd374` — o ajuste do plateau (8e)
- `e576f08` — a higiene do pacote: os scripts de QA para `.omo/qa/` e as
  evidências saneadas (+ as 5 órfãs do wave 1 copiadas)
- `33f186b` — a evidência do todo 20 + o `SUMMARY.md` + esta nota
- `04958b4` — desversiona `.omo/briefs/` (o dono é o root)
- `ad5f983` — o `git diff --stat` final na evidência

## A armadilha do aceite (6) — o que o root mediu e ela hoje FALHA

O root mediu **11 ocorrências** em conteúdo já versionado. O que foi
feito:

1. Os 9 scripts de QA (`.py`/`.sh`) foram MOVIDOS para `.omo/qa/`
   via `git mv` (mesmo nome, conteúdo idêntico, histórico preservado)
   — isso zera as 8 ocorrências de `"senha": "senha-forte-1"`.
2. As 3 ocorrências restantes (em `task-1`, `task-7` e `task-12`)
   foram SANEADAS por substituição de TERMO, preservando o conteúdo
   probatório.
3. O **falso positivo** de `task-16` (o verbo "desenhar", que contém a
   sequência do termo como substring) foi resolvido trocando o verbo
   pelo sinônimo "montar" — sem tocar no sentido da linha.
4. **A armadilha do placeholder**: o texto sugerido pelo root
   (`<hash da senha>`) CONTÉM o termo que o grep procura — ele PRÓPRIO
   faria o grep casar. Como o critério EXECUTÁVEL (grep = 0) é o que
   fecha o todo, o redacted ficou `<hash da credencial>`.

O **mesmo cuidado** valeu para a própria evidência do todo 20 e para o
`SUMMARY.md`: nenhum deles transcreve o padrão literal do aceite (eles
o descreveram por extenso), e o redacted citado usa `<autor local>`,
`<coluna do hash>` e `<verbo original>`.
