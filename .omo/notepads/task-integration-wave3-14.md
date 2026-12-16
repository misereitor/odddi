# Integracao wave 3 (todo 13 + todo 14) — nota do executor

Worktree: `/opt/odddi-wt/w3-integration`
Branch: `feature/w3-integration`
Base: `16a7a03` (wave3: todos 7, 8, 13, 18)
Merge: `37aba4c` (`feature/w3-todo14`)
Data: 2026-12-15

---

## o que foi feito

1. **Confirmei a resolucao do merge** (nao refiz): `MERGE_HEAD` presente,
   1 unico caminho sem merge (`tests/test_frontend.py`), sem marcadores
   `<<<<<<<`/`>>>>>>>`, `ast.parse` OK.
2. **Verifiquei a resolucao por AST** (contra os dois lados, `:2:` e
   `:3:`): 96 funcoes no merge, nenhuma perdida de nenhum lado, nenhuma
   duplicada. As 2 unicas divergencias de corpo sao a fusao legitima dos
   2 lados no mesmo teste (`test_confirmation_and_stt_flow_present_in_js`
   e `test_r2_home_onboarding_placement_static_contracts`).
3. **Commitei o merge** (`git commit`, sem `-a`, o indice ja estava
   preparado): `efda16a` — 2 pais (16a7a03 + 37aba4c).
4. **Corrigi os 2 testes quebrados** (so `tests/test_frontend.py`).
5. **Rodei os controles negativos** (5 mutacoes em copias temporarias em
   /tmp): todos mordem.
6. **Verifiquei**: `tests/test_frontend.py` 89 passed; suite completa 943
   passed; `node --check app/static/app.js` exit 0.
7. **AST-diff final**: 96 funcoes antes e depois, 0 removidas, 0
   adicionadas, 94 corpos IDENTICOS, so os 2 corpos alvo mudaram;
   codigo de nivel de modulo intacto.
8. **Gravei a evidencia** em
   `.omo/evidence/plano-estudo-real/task-integration-wave3-14-plano-estudo-real.txt`.

## defeitos encontrados

Nenhum defeito de PRODUTO. Os 2 testes quebrados eram **proxies
obsoletos de cada lado**, que so se contradizem quando os dois ficam no
mesmo arquivo.

### D-A — `test_home_cta_consome_as_apis_do_plano_e_nao_cria_rota_nova`
(todo 13; `tests/test_frontend.py:1102`)

O proxy era `assert '"/api/learning/plan/finish"' not in js` — proibia a
rota em **todo** o `app.js`. O todo 14 adicionou legitimamente o botao
**"Encerrar sessao"** no `/plano`, que chama `POST
/api/learning/plan/finish` — rota **ja existente** (todo 7). O proxy
("nenhuma rota nova no backend") passou a proibir uma rota legada.

**Correcao**: o assert passou a ser escopado ao **bloco do CTA da home**
(no `app.js`, entre `/* ---------------- home: o CTA do plano de hoje
(Todo 13) ----------------` e `/* ---------------- inicio (home, R2)
----------------`), e o proxy virou um que detecta rota nova de verdade:

- o conjunto de rotas do CTA e **exatamente**
  `{plan/today, plan/current, plan/start}` (igualdade de conjunto, nao
  lista negada de strings);
- `plan/skip` e `plan/finish` **nao** estao no CTA (elas ficam no
  `/plano`);
- cada rota do CTA **existe no router** do backend
  (`app.learning.router.routes`) — a "nenhuma rota nova" passou a ser
  verificada contra o backend, e nao por negacao de string.

O proxy ficou **mais forte**, nao mais fraco: agora ele pega tambem a
rota nova que **existe** no backend mas nao pertence ao trio do plano
(controle D-A2).

### D-B — `test_todo14_steps_escada_tem_os_4_passos_com_step_id_kind_e_estado`
(todo 14; `tests/test_frontend.py:1814`)

O teste lia `GET /api/learning/units/A1-U1` e, se respondesse 200, usava
esse payload para o `kind`. O **detalhe** (todo 8) tem
`step_id/tipo/ordem/prompt_pt/itens/estado` e **nao tem `kind`** — o
`kind` (`verificada`/`praticada`) so existe no
`GET /api/learning/units/{id}/steps` (todo 7). Com o todo 8 mergeado, o
ramo `else` virou o caminho quente: `KeyError: 'kind'`.

**Correcao**: o teste passou a validar os **dois contratos**, cada um na
sua fonte (nada foi apagado nem relaxado):

- **ESCADA** (`/steps`, todo 7): 4 passos, `step_id` `A1-U1-s1..s4`,
  `kind` em ("verificada","praticada"), `tipo` em (reconhecer,
  construir, produzir_apoiado, produzir_livre), `ordem` em (1..4),
  `prompt_pt` nao vazio e a sequencia de `kind` ==
  [verificada, verificada, praticada, praticada];
- **ESTADO** (`/units/{id}`, todo 8): 4 passos com os mesmos `step_id`,
  `estado` dentro do conjunto derivado pelo servidor (`pendente`,
  `em_andamento`, `concluido_verificado`, `concluido_praticado`,
  `nao_verificavel`), `tipo` e `prompt_pt`, os `tipo` da escada e do
  detalhe batendo, o estado inicial de um aluno sem evidencia (s1/s2
  `pendente`, s3/s4 `nao_verificavel`) e o `status` da unidade com o
  MOTIVO.

Alinhado ao comportamento real da UI: o `app.js` do 14 le `passo.kind`
(data-step-kind) e `rotuloTipoPasso(passo.tipo)`, e le `passo.estado`
do detalhe (data-step-estado) — com o fallback "Estado não informado",
sem inventar estado no cliente.

## controles negativos

Metodo: mutacao aplicada em uma **copia temporaria** da arvore (em
/tmp, sem tocar no repo) + rodar o teste alvo contra a copia.

| # | mutacao | alvo | resultado |
|---|---------|------|-----------|
| D-A1 | `plan/today` -> `plan/nova-rota-cta` dentro do bloco do CTA | `test_home_cta_consome_as_apis_do_plano_e_nao_cria_rota_nova` | **FALHOU** (extra item no conjunto) |
| D-A2 | `plan/today` -> `plan/skip` (rota que EXISTE) dentro do bloco do CTA | idem | **FALHOU** |
| D-A3 | uma linha nova chamando `plan/nova-2` no bloco do CTA | idem | **FALHOU** |
| D-A4 | `@router.get("/learning/plan/today")` -> `.../today-renomeado` (a rota sai do backend) | idem | **FALHOU** (`rota in do_backend`) |
| D-B1 | `app/curriculum.py::public_steps` remove a chave `kind` | `test_todo14_steps_escada_tem_os_4_passos_com_step_id_kind_e_estado` | **FALHOU** (`KeyError: 'kind'`) |
| D-B2 | `app/learning.py::learning_unit_detail` devolve `"estado": ""` | idem | **FALHOU** (`'' in (...)`) |

**controles que NAO morderam: 0**

Nota de metodo: a 1a versao do script de controle aplicava a mutacao na
1a ocorrencia da string no `app.js` — que cai na secao do `/plano`
(linha 3499), **fora** do bloco do CTA da home — e por isso o teste
PASSAVA. O script foi corrigido para aplicar a mutacao dentro do bloco
delimitado pelo CTA; a tabela acima ja usa o escopo certo.

## comandos

```bash
cd /opt/odddi-wt/w3-integration

# estado do merge
git status
git rev-parse MERGE_HEAD
git ls-files -u
grep -n '<<<<<<<\|>>>>>>>' tests/test_frontend.py
python3 -c "import ast;ast.parse(open('tests/test_frontend.py').read());print('AST OK')"

# baseline
python3 -m pytest -q tests/test_frontend.py          # 2 failed, 87 passed

# commitar o merge (indice ja preparado; sem -a)
git add tests/test_frontend.py
git commit -m "chore(merge): todo 14 - escada de passos e status derivados no plano"

# correcao (so tests/test_frontend.py)
python3 -m pytest -q tests/test_frontend.py -k "test_home_cta_consome_as_apis_do_plano_e_nao_cria_rota_nova or test_todo14_steps_escada_tem_os_4_passos_com_step_id_kind_e_estado"

# verificacao
python3 -m pytest -q tests/test_frontend.py          # 89 passed
python3 -m pytest -q                                 # 943 passed
node --check app/static/app.js                       # exit 0

# controles negativos (copias temporarias em /tmp)
python3 /tmp/opencode/controle_negativo.py
python3 /tmp/opencode/controle_extra.py
```

## commits

1. **Merge** — `efda16a7f4a451df55d3c67db30f52eee60642fb`
   `chore(merge): todo 14 - escada de passos e status derivados no plano`
   (pais: `16a7a03` wave3 + `37aba4c` todo14)
   arquivos: `app/static/app.js`, `app/static/plano.html`,
   `tests/test_frontend.py`, `.omo/evidence/plano-estudo-real/qa_task14.py`,
   `.omo/evidence/plano-estudo-real/task-14-plano-estudo-real.txt`,
   `.omo/notepads/task14.md`

2. **Correcao** — `fix(test): alinha os testes do merge da wave 3 com as
   rotas reais do backend`
   arquivos: `tests/test_frontend.py`,
   `.omo/evidence/plano-estudo-real/task-integration-wave3-14-plano-estudo-real.txt`,
   `.omo/notepads/task-integration-wave3-14.md`

## o que NAO foi tocado

- `app/`, `app/static/`, `app/curriculum.json`, `scripts/`,
  `compose.yaml`, `Dockerfile`, `requirements.txt`, `.env` — nada.
- O plano, os checkboxes e `.omo/ulw-execute/` — nada.
- `main` / `/opt/odddi` — nada (sem push, sem merge na main).
- Portas 3000 (WAHA), 443/80 (nginx), 8000 — nada. Sem
  `docker compose down -v`, sem `docker system prune`, sem mexer em
  container de producao.
- Ollama real — nenhuma chamada (o `mock_llm_server` do proprio
  `tests/` foi o unico LLM).
