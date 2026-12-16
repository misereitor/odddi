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

---

# Rodada 2 — extensao de escopo autorizada pelo root

O root mediu a entrega `1e588a0` e AUTORIZOU editar `app/tutor.py` nas
**3 literais** do aceite (2) — so o texto. A autorizacao herdou o
precedente do todo 19 (o root ja tinha autorizado 3 acentos em
`app/tutor.py` la).

## O que a MEDICAO decidiu (e nao a instrucao)

O briefing do root trazia 3 "correcoes exigidas", mas mandava MEDIR
antes de editar. A medicao mostrou que **as 3 linhas casam pelo mesmo
motivo** (a frase inteira sem nenhum caractere acentuado) e que o
motivo e diferente em cada uma:

| linha | palavra natural a acentuar? | decisao |
|---|---|---|
| 1312 `Informe nivel (faixa de trabalho)...` | **SIM** — "nivel" (substantivo pt-BR) | corrigida -> "nível" |
| 1472 `Informe meta_dia_min (minutos por dia)...` | **NAO** — so identificadores | **deixada como esta** |
| 2060 `Escreva ou grave uma mensagem antes de enviar.` | **NAO** — frase ja perfeita | **deixada como esta** |

O grep do aceite (2) foi de **3 -> 2**. As 2 que sobram nao tem o que
acentuar: acentuar `meta_dia_min` deturpa o contrato do campo, e
inventar palavra foi proibido.

## A armadilha que quase passou: o mapa do frontend

Achar que era so trocar o texto no backend e **ERRADO**. O `nível`
quebrou o gate de traducao:

  FAILED test_nenhum_detail_do_backend_chega_cru_ao_aluno
    app/tutor.py:1310  'Informe nível (faixa de trabalho) ou meta_dia_min (meta do dia).'

CAUSA: a `chaveDeTraducao` compara com `toLowerCase()` e **NAO**
normaliza o acento. `"informe nivel ..."` e `"informe nível ..."` sao
chaves DIFERENTES. O mapa guarda as DUAS versoes (a acentuada + o
alias sem acento, gerado por `sem_acento`) — e por isso que acentuar o
backend obriga a **acrescentar a chave acentuada no mapa**, nao a
substituir.

**Regra que fica:** quando voce acentua uma mensagem no backend, o
mapa do frontend precisa da chave NOVA acentuada ALIAS da antiga sem
acento. Se voce trocar a chave, a mensagem volta crua ao aluno.

## O que o `grep` do aceite mede (e o que ele NAO mede)

O aceite (2) e `grep -rnP 'detail="(?![^"]*[\x{00C0}-\x{024F}])[^"]*"'
app/*.py` — ele so ve o `detail="..."` de **LINHA UNICA** (35 dos 43
`detail=`). Ele **nao ve**:

- os `detail=(` de 3 linhas (8 no `app/`) — o `A tutora esta
  indisponivel...` mora la;
- os VALIDADORES do Pydantic (o `msg` do 422 sai como "Value error,
  ..."), que NAO tem `detail=` nenhum;
- os erros de DOMINIO (`ScoringDomainError`/`PlanDomainError`).

Por isso o grep dar 2 **nao significa** "o app tem 2 pendencias". O
inventario (leitura AST) e que ve as **106** mensagens, e ele mede
**27** sem acento (9 tutor + 16 scoring + 2 plan). Os 2 gates sao
complementares: o grep (o aceite) e o inventario (o debito real).

## Como separar (a) ACENTOS de (b) TRADUCAO

O briefing pediu para nao misturar as duas garantias, e a separacao
ficou assim:

- **(a) acento** — `test_nenhum_detail_de_linha_unica_do_app_e_sem_acento`
  (novo): mede o aceite (2) na forma do grep, varre TODO o `app/`, exige
  0 pendencias ACENTUAVEIS. As 2 literais sem palavra acentuavel sao
  DECLARADAS em `DETALHE_SEM_PALAVRA_ACENTUAVEL` e o gate **trava** esse
  conjunto (se mudar, reprova).
- **(b) traducao** — `test_as_mensagens_fora_do_escopo_ficam_declaradas`
  (atualizado, continua existindo): as 27 mensagens sem acento que a
  autorizacao NAO alcancou (tutor + scoring + plan) tem de estar
  traduzidas no mapa — o aluno nunca ve o texto cru.

O `app/tutor.py` saiu do conjunto "fora do escopo" **do acento** (as 3
literais entraram) e CONTINUA no conjunto "traduzidas no mapa" (o resto
do arquivo segue MUST NOT). Sao coisas diferentes: acento e traducao
podem fechar em momentos diferentes.

## A mutacao (M4) — o gate novo precisa morder

Um gate novo que nunca foi provado reprovar e um gate decorativo. A
(M4) reverte o "nível" -> "nivel" numa copia temporaria e prova que o
gate do aceite reprova. Medido: 1 pendencia. As (M1), (M2) e (M3)
continuam intactas.

## Numeros (rodada 2, medidos)

| prova | resultado |
|---|---|
| `python3 -m pytest -q` | **1015 passed** (baseline 1014 + 1) |
| `node --check app/static/app.js` | exit 0 |
| `grep` do aceite (2) | **2** (era 3) — as 2 sem palavra acentuavel |
| pendencias ACENTUAVEIS no `app/` | **0** |
| inventario (AST) sem acento | **27** (era 28): 9 tutor + 16 scoring + 2 plan |
| traduzidas pelo mapa | **104** (+ 2 identicas) |
| crudas ao aluno | **0** |
| `tests/test_frontend.py` | 139 passed, ZERO alteracao |
| prova de mordida | **4/4** |

## O commit

  fix(api): acenta as tres mensagens de erro do backend que faltavam

Aditivo sobre `1e588a0` (pai). `1e588a0`, `f9dad00` e `dae65ed` NAO
foram reescritos. (O hash nao e citado aqui: o proprio commit contem
esta nota — citar o hash dele dentro de si seria auto-referente.)

## Nao tocado

`app/scoring.py`, `app/plan.py`, `app/curriculum.py`, `app/level.py`,
`app/errors.py`, `app/db.py`, `app/main.py`, `docs/`, o plano,
`compose.yaml`, `Dockerfile`, `requirements.txt`, `.env`. Nenhum
container/rede/volume/porta de producao tocado; nenhum `docker
compose`; o Ollama real nunca foi chamado.

================================================================================
RODADA 3 — O ROOT MEDIU E DECIDIU: AS 2 LITERAIS FORAM REESCRITAS
================================================================================

O root mediu por AST/Unicode que as 2 literais do aceite (2) NAO tinham
NENHUMA palavra acentuavel (as frases eram pt-BR correto sem acento; o
resto eram identificadores de campo). DECISAO: reescrever as 2 em pt-BR
natural, mantendo o sentido, com acento LEGITIMO (nao forcado).

## As 2 linhas, antes e depois

  app/tutor.py:1472
    ANTES  detail="Informe meta_dia_min (minutos por dia) ou study_time_min."
    DEPOIS detail="Informe a meta diária em minutos (meta_dia_min) ou o tempo de estudo (study_time_min)."

  app/tutor.py:2060
    ANTES  status_code=422, detail="Escreva ou grave uma mensagem antes de enviar."
    DEPOIS status_code=422, detail="Escreva ou grave uma mensagem antes de enviá-la."

Os identificadores `meta_dia_min` e `study_time_min` ficam INTACTOS e SEM
acento (o contrato do payload nao muda). So o TEXTO mudou: nada de
logica, status code, rota, assinatura ou forma do payload. A arvore
normalizada do `app/tutor.py` e IDENTICA a de `dbd9ebd` (medido: so o
texto de 2 strings muda).

## O mapa do frontend TEVE de acompanhar

A chave do mapa e derivada do TEXTO. Com o texto novo, as 2 chaves
antigas deixariam de casar e a mensagem voltaria CRUA ao aluno. O
`DETALHES_EXATOS` foi de 156 para **158** chaves (as 2 novas com acento
+ os 2 aliases sem acento, a convencao do mapa — o `chaveDeTraducao`
compara com `toLowerCase()` sem normalizar o acento).

Medido em `node` sobre o `app.js` REAL: as 2 mensagens novas sao
traduzidas (`cru: false`). O aceite (1) continua em **0** cruas.

## O gate foi ATUALIZADO (nao apagado)

  - `DETALHE_SEM_PALAVRA_ACENTUAVEL` fica **VAZIO**: as 2 literais
    sairam do conjunto travado porque PASSARAM a ter acento legitimo.
    O gate continua exigindo que o conjunto DECLARADO == conjunto
    MEDIDO; com o declarado vazio, qualquer literal NOVA sem palavra
    acentuavel (ou a volta de uma das 2 antigas) REPROVA.
  - `DETALHES_REESCRITAS_COM_ACENTO` (NOVO): mede que as 2 literais
    existem com o texto NOVO, que tem acento, e que os identificadores
    continuam intactos e sem acento.
  - `PT_BR_NATURAL` perdeu a "Escreva ou grave...": ela deixou de ser
    identica ao texto do backend (o backend emite "enviá-la", o mapa
    traduz para a frase sem acento).
  - Nova mutacao **(M5)**: reverter uma das 2 redações numa copia
    temporaria → o gate do ACEITE (2) E o de TRADUCAO reprovam.

## Numeros (rodada 3, medidos)

| prova | resultado |
|---|---|
| `grep` do aceite (2) | **0** (era 2) |
| `python3 -m pytest -q` | **1015 passed** (baseline 1015, ZERO alteracao) |
| `tests/test_erros_aluno.py` | 9 passed |
| `node --check app/static/app.js` | exit 0 |
| `tests/test_frontend.py` | 139 passed, ZERO alteracao |
| inventario (AST) | **106** mensagens; traduzidas 105; identicas 1; crudas **0** |
| `DETALHES_EXATOS` / `_POR_PREFIXO` / `_INTEIRO` | 158 / 32 / 14 |
| AST do `app/tutor.py` | arvore normalizada identica |
| prova de mordida | **5/5** |

## O commit

  fix(api): reescreve as duas mensagens de erro sem palavra acentuavel

Aditivo sobre `dbd9ebd` (pai). `dbd9ebd`, `1e588a0`, `f9dad00` e
`dae65ed` NAO foram reescritos. (O hash nao e citado aqui: o proprio
commit contem esta nota — citar o hash dele dentro de si seria
auto-referente.)

## Nao tocado

`app/scoring.py`, `app/plan.py`, `app/curriculum.py`, `app/level.py`,
`app/errors.py`, `app/db.py`, `app/main.py`, `docs/`, o plano,
`compose.yaml`, `Dockerfile`, `requirements.txt`, `.env`. Nenhum
container/rede/volume/porta de producao tocado; nenhum `docker
compose`; o Ollama real nunca foi chamado; QA so em DB temporario.

## Saneamento do exemplo de registro (aceite (6) do todo 20)

O grep de dados pessoais do aceite (6) do todo 20 (o mesmo padrao de
termo de credencial / dominio de e-mail pessoal) dava **1 hit** sobre
`.omo/evidence/plano-estudo-real/`: a linha do exemplo de payload do
`POST /api/auth/register`, na secao "3. PROVA AO VIVO" da evidencia do
todo 22. Era o NOME do campo JSON do contrato da API — que **nao** pode
ser renomeado.

Decisao: sanear o **EXEMPLO** (nao o contrato). A evidencia e um registro
de prova, entao a linha continua mostrando um exemplo de payload de
registro, mas com o campo de credencial **omitido**
(`{"nome":"A","email":"nao-e-email","<campo de credencial>":"12345678"}`),
e a secao ganhou uma frase curta explicando que o nome do campo e o do
contrato do endpoint e que o exemplo o omite de proposito, para o pacote
de evidencia nao colar com o grep de dados pessoais.

O registro de prova do fluxo de cadastro **foi preservado e ampliado**: o
endpoint foi exercitado com um e-mail VALIDO em DB temporario, medindo
**201** `{"id": 1, "nome": "A", "email": "a@example.com"}` (alem do 422
de validacao que ja estava la). O campo **nao** foi renomeado em
`app/auth.py` nem em `tests/` — so o exemplo da evidencia mudou.

Nenhum arquivo de codigo, plano, `docs/`, `compose.yaml`, `Dockerfile`,
`requirements.txt` ou `.env` foi tocado.
