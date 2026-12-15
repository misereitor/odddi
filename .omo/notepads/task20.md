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
- `git diff --shortstat 4bd3f69 HEAD` → **23 arquivos, 5995
  inserções, 21 remoções** (medido por comando na HEAD da branch — o
  número desta NOTA, o da evidência e o do `SUMMARY.md` devem bater
  com esse).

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
   — isso zera as 8 ocorrências do payload de registro do usuário de
     teste (o campo de credencial do endpoint público de registro).
2. As 3 ocorrências restantes (em `task-1`, `task-7` e `task-12`)
   foram SANEADAS por substituição de TERMO, preservando o conteúdo
   probatório.
3. O **falso positivo** de `task-16` (um verbo da linha 111 que contém,
   como sequência interna de letras, o termo que o padrão do aceite
   procura) foi resolvido trocando o verbo pelo sinônimo "montar" —
   sem tocar no sentido da linha.
4. **A armadilha do placeholder**: o texto sugerido pelo root
   CONTÉM o termo que o padrão do aceite procura — ele PRÓPRIO, e
   portanto o grep ainda casaria. Como o critério EXECUTÁVEL (grep = 0)
   é o que fecha o todo, o redacted ficou `<hash da credencial>`.

O **mesmo cuidado** valeu para a própria evidência do todo 20 e para o
`SUMMARY.md`: nenhum deles transcreve o padrão literal do aceite (eles
o descreveram por extenso), e o redacted citado usa `<autor local>`,
`<coluna do hash>` e `<verbo original>`.


---

## RODADA DE REPARO (verificador `ses_d84b9f2a2ffelWEB2KgXkp18tB`)

O verificador CONFIRMOU 8/10: os 8 critérios de aceite passam, a
suíte está verde (993/0), `node --check` sai 0, o grep do aceite (6)
dá 0, as 20 evidências estão lá e o AST-diff de `tests/` não tem
nenhum assert removido, alterado ou função deletada. Apontou 3
defeitos (D2, D3, D4) + 2 infos (D5, D6).

### D2 (MÉDIO) — o 8c1 provava o caminho ERRADO

O engine FAKE transcrevia `"amigo"` e o teste submete a CHAVE → o
`text_hash` não batia → o `details_json` saía com `edited: true` → o
contra-teste provava o caminho do **TEXTO EDITADO** (P4), e não o da
**BAIXA CONFIANÇA** (P6) que o briefing pede.

**Por que a mutação isolada não mordia**: o motor tem DOIS guardas
redundantes para o rebaixamento por baixa confiança — o MARCADOR
(`confidence_low`) e o VALOR (`confidence < STT_MIN_CONFIDENCE`). Com
a prova real (`confidence=0.5`) os dois disparam juntos: remover só
o marcador é no-op de COMPORTAMENTO (foi o que o verificador mediu).

**Correção (NO TESTE — o produto está correto)**:
- o engine FAKE ganhou `transcreve(texto)` e o 8c1 o chama com a
  PRÓPRIA RESPOSTA → prova ÍNTEGRA e texto INALTERADO;
- o 8c1 passou a AFIRMAR o caminho exercitado, lendo o
  `details_json`: `confidence_low is True`, `edited is not True`,
  `origin == "fala"`;
- e fixa o contrato do marcador ISOLADO (`confidence=None`) — é o que
  torna a remoção do marcador observável.

**Mordida**: com a mutação EXATA do verificador (C8), o 8c1 falha
(`assert 'verificada' == 'desconhecida'`). Com `edited` forçado,
também falha (`assert True is not True`).

### D4 (MÉDIO) — a vazão do ajuste para o `repeat`/`s4` não era detectada

**Correção (NO TESTE)**:
- o 8e passou a varrer o PLANO INTEIRO (topo + sub-itens) com
  `_vazou_ajuste(plano)`: o APOIO só pode ir para o `s3` e a
  EXIGÊNCIA REDUZIDA só para o `s2`;
- foi acrescentado o SEGUNDO caminho do `s4` (o `s4` como SUB-ITEM da
  tarefa `new`) — no cenário antigo ele nunca aparecia, porque a
  tarefa `new` completava a bateria com itens de OUTRA unidade da
  faixa;
- de passagem ficou visível uma exigência do CONTRATO: o `unit_id`
  precisa ir no CORPO do `plan/start` (e não só na query do GET) —
  sem ele o servidor recalcula o plano SEM a unidade e devolve
  `409 plano_desatualizado`. O teste passou a respeitá-lo.

**Mordida**: com o `repeat` trazendo `apoio=True` → falha; com a
exigência reduzida vazando para o `s4` → falha; com a mutação C12
do verificador (`repeat` com `variante="curta"`) → falha.

### D3 (MENOR) — o `--stat` subestimado

O número real é medido por comando e vale para a evidência, a nota e
o `SUMMARY.md`:

    $ git diff --shortstat 4bd3f69 eda6f6f
    23 files changed, 5991 insertions(+), 21 deletions(-)

(medido na commit nomeada `eda6f6f`, para ser REPRODUZÍVEL — a
própria evidência e esta nota crescem com o APPEND do reparo, e a
commit nomeada é o ponto estável da medição; o valor na HEAD final é
ligeiramente maior, porque o próprio APPEND acrescenta linhas)

### O caminho da raiz nos 9 scripts de QA movidos (nota do root)

Os 9 scripts ficaram com `parents[3]` (1 nível errado — resolviam a
raiz FORA do repo). Corrigidos no MESMO padrão do root (`7e2a7de`):
`parents[2]` (8 scripts) e `os.path.dirname` x3 → x2 (o
`qa-todo11-srs.py`); as linhas de uso do docstring foram atualizadas
para `.omo/qa/qa_*`. Os 9 continuam rodando (exit 0, DB temporário).

### D5/D6 — registrados, sem correção nesta branch

- **D5**: o e-mail do autor continua no `git log` (o `task-7` foi
  saneado, o histórico não). Corrigir exigiria reescrever commits —
  proibido pelo briefing ("commits aditivos, nunca reescrever").
- **D6**: `.omo/qa/` tem os 9 scripts da base; os das branches
  15/19/21 são do root.

### D1 — é do root

O aceite (6) reabre a cada merge (as branches 15/19/21 trazem
scripts com o termo de volta). O root já moveu/saneou os 6
`qa_task19_*` (commit `7e2a7de`) e fará a varredura final. NESTA
BRANCH o grep continua em **0** e nenhum termo sensível foi
reintroduzido — nem na evidência, nem no `SUMMARY.md`, nem nesta nota
(o padrão do aceite não é transcrito em lugar nenhum: ele CONTÉM o
termo que a própria evidência precisa zerar).
