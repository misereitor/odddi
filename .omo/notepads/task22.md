# todo 22 — Fecha o GAP-11: acentos nos erros de servidor que ainda chegam crus ao aluno

Branch: `feature/todo-22` | Base: `feature/w3-integration` @ `f9dad00`
Plano: `.omo/plans/plano-estudo-real.md`, item `- [ ] 22.` (linhas 505-509)
Evidencia: `.omo/evidence/plano-estudo-real/task-22-plano-estudo-real.txt`

**DESFECHO: PASS** — o GAP-11 (e o IS-11) fecha. O `detail` do servidor
nao chega mais cru ao aluno.

## O que foi feito

1. **59 textos de mensagem acentuados** em `app/auth.py`,
   `app/learning.py`, `app/stt.py`, `app/tts.py`. So o TEXTO: prova por
   AST (as arvores normalizadas — todo literal de string trocado por um
   marcador — sao IDENTICAS antes/depois).

2. **O mapa do frontend passou de 1 grupo para 3**: `DETALHES_EXATOS`
   (13 -> 155), `DETALHES_POR_PREFIXO` (4 -> 32) e o NOVO
   `DETALHES_INTEIRO` (0 -> 14), para as mensagens com o dado dinamico
   NO MEIO ("Voz 'x' nao esta disponivel para ingles."). A
   `chaveDeTraducao` casou EXATOS -> INTEIRO -> PREFIXO. Cada chave
   acentuada ganhou o ALIAS sem acento (o mapa cobre as 2 versoes).

3. **O gate novo** `tests/test_erros_aluno.py` (8 testes): le o
   `app/*.py` REAL por AST (106 mensagens, 5 portas de erro) e roda o
   `app/static/app.js` REAL em `node`. Nada de lista copiada.

## As 3 coisas que o briefing pedia e que valem para quem vier depois

### 1. O "35 mensagens `detail=`" do F4 era uma contagem PARCIAL

O F4 mediu `detail=` literal de UMA linha. O inventario real e **106**
mensagens, porque o `detail` do FastAPI tem 4 formas (string, objeto
`{reason, message}`, lista de `{loc,msg}` do 422) e o backend tem 5
portas de erro (o `HTTPException`, os 3 helpers `_nao_encontrado`/
`_conflito`/`_recusa_422`, o `str(exc)` do `ScoringDomainError`/
`PlanDomainError`, e os validadores do Pydantic). Se voce for contar
"mensagens de erro do backend", **conte as 5 portas** — senao o gate
cobre 1/3 do problema e passa verde.

### 2. O `detail` do Pydantic entra no `detail` do aluno — e ele tem acento

O `msg` do 422 sai como `"Value error, email invalido"`. O `ValueError`
do validador NAO e um `detail` do FastAPI, mas E o texto que o aluno
le. Os validadores dos 4 arquivos do escopo foram acentuados tambem
(9 mensagens). Os de `app/tutor.py`/`app/scoring.py`/`app/plan.py` (MUST
NOT) estao traduzidos no mapa, mas o texto no backend segue sem acento
— **declarado**, nao escondido (o teste `test_as_mensagens_fora_do_escopo_ficam_declaradas`
mede e declara as 28).

### 3. `chaveDeTraducao` compara COM acento (so `toLowerCase()`)

A chave nao e normalizada: `"não encontrado"` e `"nao encontrado"` sao
chaves DIFERENTES. Por isso o mapa tem as duas (a acentuada + o alias
sem acento, gerado por `sem_acento`). Se voce adicionar uma mensagem
nova, **acrescente as duas versoes** — senao o gate falha quando o
backend manda a versao sem acento.

## Armadilhas que custaram tempo (nao repetir)

- **O `!r` do Python num f-string**: `ast.unparse` devolve
  `{item_id!r}` e o `!r` e um atributo `conversion` (=114) do
  `FormattedValue`, nao texto. `expr.split("!")[0]` nao funciona (da
  `{item_id`).
- **O `ast.parse` nao ve o `f"..."` quebrado em 2 linhas como 1 string**:
  o `BinOp(Add)` de 2 `Constant` — trate os dois lados.
- **Um `'''` no meio de um script Python fecha a string**: eu comecei a
  escrever o bloco do `app.js` numa string Python e o em-dash quebrou o
  parse. Use `"""` para o texto do JS.
- **O `/*` do doc-comment precisa do `*/`**: sem ele, o `var
  DETALHES_EXATOS` fica DENTRO do comentario e o `node` da
  `ReferenceError: DETALHES_EXATOS is not defined` — e o `node --check`
  passa (o comentario e comentario). O sintoma e enganoso: parece que o
  mapa nao foi gerado.
- **O `node --check` NAO pega erro de runtime**: ele so valida a
  sintaxe. Rode `node -e "require('./app/static/app.js')"` para pegar o
  caso do comentario.
- **A prova por grep nao distingue "texto" de "codigo"**: o grep
  "linhas nao-texto" acusou 110 linhas, e todas eram a CONTINUACAO de
  uma mensagem composta. A prova certa e a **AST** (normalizar os
  literais de string e comparar as arvores).

## O gate: como ele se protege de "passar verde sempre"

O `tests/test_erros_aluno.py` tem 3 protecoes, e uma delas e a que
manda:

- `assert len(itens) >= 60` — se a leitura AST parar de ver o codigo
  real, o inventario cai e o teste REPROVA (o gate nao pode esvaziar e
  ainda assim passar).
- a contagem e MEDIDA (`len(com_chave) + len(sem_chave) + len(identicas)
  == len(itens)`), nao declarada.
- as mensagens que o mapa REPASSA sem mudar sao EXATAMENTE as 2
  declaradas (`PT_BR_NATURAL`) — nem uma a mais, nem uma a menos.

E a prova de mordida tem **3 mutacoes** (a (M1) e do gate de ACENTO, a
(M2) e a (M3) do gate de TRADUCAO), rodadas numa **copia temporaria** em
`tmp_path` — nunca no branch.

## Numeros (medidos)

| prova | resultado |
|---|---|
| `python3 -m pytest -q` | **1014 passed** (baseline 1006 + 8 novos) |
| `node --check app/static/app.js` | exit 0 |
| inventario do backend | **106** mensagens (46 learning, 17 tutor, 16 scoring, 8 auth, 7 stt, 7 tts, 5 plan) |
| traduzidas pelo mapa | **104** (+ 2 identicas ja em pt-BR natural) |
| crudas ao aluno | **0** |
| sem acento no escopo (learning/auth/stt/tts) | **0** |
| sem acento fora do escopo (tutor/scoring/plan) | **28** — DECLARADAS |
| textos acentuados no backend | **59** |
| asserts de teste atualizados | **0** (nenhum fixava o literal antigo) |
| `tests/test_frontend.py` | 139 passed, ZERO alteracao |

O `grep` do aceite (2) ainda acha **3** linhas — todas em `app/tutor.py`
(MUST NOT). O `grep` so no escopo permitted da **0**.

## Por que ZERO assert foi atualizado

Nenhum teste do repo fixava o texto antigo (sem acento) de uma
mensagem que mudou. Os 4 hits de `grep -rnF "Nao ..."` sao o teste
EXISTENTE do frontend (`test_progresso_metricas_erro_401_aparece_em_portugues`),
que verifica a TRADUCAO do `textoDoDetalhe` — nao o texto do backend. Ele
segue passando sem alteracao.

O `detail` do FastAPI em INGLES continua cru e legivel por decisao (o
`msg` do Pydantic para o TIPO do campo e tecnico; o teste do todo 13 fixa
esse texto). Declarado na evidencia.

## O commit

1 commit:

  fix(api): acenta e traduz os erros do servidor para o aluno

## Nao tocado

`app/tutor.py`, `app/db.py`, `app/curriculum.py`, `app/scoring.py`,
`app/plan.py`, `app/level.py`, `app/errors.py`, `app/main.py`,
`compose.yaml`, `Dockerfile`, `requirements.txt`, `.env`, `docs/`, o
plano. Nenhum container/rede/volume/porta de producao tocado; nenhum
`docker compose`; o Ollama real nunca foi chamado.
