# Integracao wave 3 (todo 14 + todo 16) — nota do executor

Worktree: `/opt/odddi-wt/w3-integration`
Branch: `feature/w3-integration`
Base: `cf78928` (wave3: todos 7, 8, 13, 14, 18 — 949 passed)
Merge: `66cef21` (`feature/w3-todo16`)
Data: 2026-12-15

---

## o que foi feito

1. **Salvei as 3 versoes** em `/tmp/merge16/` (`head_teste.py`,
   `other_teste.py`, `head_app.js`, `other_app.js`) **antes** de editar
   qualquer coisa, para comparar depois.
2. **Fiz o merge**: `git merge --no-commit --no-ff feature/w3-todo16`.
   Parou com 2 arquivos em conflito: `app/static/app.js` (1 conflito, no
   `module.exports`) e `tests/test_frontend.py` (3 conflitos).
3. **Resolvi `tests/test_frontend.py` por CONCATENACAO** (receita
   deterministica):
   - **prefixo** = o resultado do merge automatico do git (ate a 1a
     conflito), que ja traz `from app import auth, curriculum, db, tts`,
     `T0`, `_ladder_iso`, a fixture `cliente_ladder` e todo o bloco do
     todo 13;
   - **bloco do TODO 14** = de `head_teste.py`, da marca
     `# TODO 14 — ...` ate o fim do arquivo;
   - **bloco do todo 16** = de `other_teste.py`, da marca
     `# todo 16 — ...` ate o fim do arquivo.
   - Verifiquei por AST que os 3 blocos sao **disjuntos** (nenhum
     `def`/`class`/atribuicao de nivel de modulo colide): nao houve
     "quem ganha" a deduzir.
4. **Resolvi `app/static/app.js`**: o unico conflito era o
   `module.exports` — mantive **os dois blocos de export, um depois do
   outro** (o do 14 e o do 16). O corpo do arquivo foi auto-mesclado
   pelo git **sem conflito** (todo 13 + 14 + 16): **nenhuma funcao
   precisou ser reinserida**.
5. **Validei**:
   - `node --check app/static/app.js` → **exit 0**;
   - `python3 -c "import ast, ...; ast.parse(...)"` → **AST OK**;
   - `grep -c '^<<<<<<<\|^=======\|^>>>>>>>'` → **0** nos dois arquivos;
   - contagens antes/depois por AST (funcoes e `def test_*`): **nada
     perdido, nada duplicado** (ver tabela abaixo).
6. **Rodei os 3 comandos de pytest**:
   - `tests/test_frontend.py` → **112 passed**;
   - `-k "trilha or steps or nivel"` → **36 passed** (nao regrediu);
   - `-k "correcao or ladder"` → **17 passed**;
   - suite completa → **966 passed, 0 falhas** (baseline 949 + os 17 do 16).
7. **Gravei a evidencia** em
   `.omo/evidence/plano-estudo-real/task-integration-wave3-16-plano-estudo-real.txt`
   e esta nota, e commitei **tudo no mesmo commit do merge**.

## contagens antes / depois (por file)

| arquivo | medida | head (cf78928) | other (todo16) | final (merge) |
|---|---|---|---|---|
| `app/static/app.js` | `^function <nome>` (unicas) | 163 | 165 | **181** |
| `app/static/app.js` | exports do `module.exports` | 73 | 97 | **103** |
| `app/static/app.js` | linhas | 5123 | 4770 | **5552** |
| `tests/test_frontend.py` | defs (AST) | 108 | 83 | **132** |
| `tests/test_frontend.py` | `def test_*` | 87 | 66 | **104** |
| `tests/test_frontend.py` | linhas | 3074 | 2651 | **4114** |

**perdidas do head: [] | perdidas do other: [] | duplicadas: []**
(tanto para as funcoes do `app.js` quanto para os defs/testes do arquivo
de testes).

## defeitos encontrados

**Nenhum defeito de PRODUTO e nenhum defeito do merge.** Nenhuma logica
foi reescrita.

O unico contratempo foi **flaky pre-existente**, fora do merge:

### D-C — `tests/test_stt.py::test_no_temp_leftovers`

Na 1a execucao da suite completa: `1 failed, 965 passed`. O assert
falhou com `Extra items in the right set` — ou seja, no `after` havia
`.wav` que **nao** estavam no `before`. O arquivo orfao
`/tmp/stt-yy3o7h3_.wav` foi deixado por **outro** teste de STT rodando
no mesmo processo (o assert so olha o glob `stt-*` do tmpdir, entao
qualquer teste de STT que deixe resíduo "acusa" este).

Prova de que nao e do merge:

```
$ python3 -m pytest -q tests/test_stt.py::test_no_temp_leftovers
1 passed in 0.51s
$ python3 -m pytest -q
966 passed in 231.87s
```

Nao mexi em `tests/test_stt.py` (fora do escopo do merge) — o fix do
flake pertence a um todo proprio, se o root quiser abrir.

## comandos

```bash
cd /opt/odddi-wt/w3-integration

# versoes salvas (antes de editar)
mkdir -p /tmp/merge16
git show cf78928:tests/test_frontend.py         > /tmp/merge16/head_teste.py
git show feature/w3-todo16:tests/test_frontend.py > /tmp/merge16/other_teste.py
git show cf78928:app/static/app.js              > /tmp/merge16/head_app.js
git show feature/w3-todo16:app/static/app.js     > /tmp/merge16/other_app.js

# merge
git merge --no-commit --no-ff feature/w3-todo16

# resolucao (app.js: 2 blocos de export em sequencia;
#             test_frontend.py: prefixo + bloco 14 + bloco 16)

# validacao
grep -c '^<<<<<<<\|^=======\|^>>>>>>>' app/static/app.js tests/test_frontend.py   # 0 e 0
node --check app/static/app.js                                                    # exit 0
python3 -c "import ast,pathlib; ast.parse(pathlib.Path('tests/test_frontend.py').read_text(encoding='utf-8'))"

# testes
python3 -m pytest -q tests/test_frontend.py                                        # 112 passed
python3 -m pytest -q tests/test_frontend.py -k "trilha or steps or nivel"         # 36 passed
python3 -m pytest -q tests/test_frontend.py -k "correcao or ladder"               # 17 passed
python3 -m pytest -q                                                                # 966 passed

# commit
git add app/static/app.js tests/test_frontend.py \
        .omo/evidence/plano-estudo-real/task-integration-wave3-16-plano-estudo-real.txt \
        .omo/notepads/task-integration-wave3-16.md
git commit -m "chore(merge): todo 16 - ladder de reparo e cartao de correcao tolerante"
```

## commits

1. **Merge** — `chore(merge): todo 16 - ladder de reparo e cartao de
   correcao tolerante`
   (pais: `cf78928` wave3 + `66cef21` todo16)
   arquivos: `app/static/app.js`, `tests/test_frontend.py`,
   `app/static/conversa.html`, `app/static/style.css` (os 2 ultimos ja
   vinham do 16), `.omo/evidence/plano-estudo-real/qa_task16.py`,
   `.omo/evidence/plano-estudo-real/task-16-plano-estudo-real.txt`,
   `.omo/notepads/task16.md`,
   `.omo/evidence/plano-estudo-real/task-integration-wave3-16-plano-estudo-real.txt`,
   `.omo/notepads/task-integration-wave3-16.md`

## o que NAO foi tocado

- `app/static/plano.html`, `app/static/progresso.html`,
  `app/static/index.html` — nada.
- `app/static/conversa.html` e `app/static/style.css` — mexidos pelo
  **proprio todo 16**, nao pelo merge.
- `app/*.py`, `app/curriculum.json`, `scripts/`, `docs/`, `compose.yaml`,
  `Dockerfile`, `requirements.txt`, `.env` — nada.
- `tests/test_stt.py` — nada (o flaky D-C ficou como esta).
- O plano, os checkboxes e `.omo/ulw-execute/` — nada.
- `main` / `/opt/odddi` — nada (sem push, sem merge na main).
- Portas 3000 (WAHA), 443/80 (nginx), 8000 — nada. Sem
  `docker compose down -v`, sem `docker system prune`, sem mexer em
  container de producao.
- Ollama real — nenhuma chamada (o `mock_llm_server` do proprio
  `tests/` foi o unico LLM).
- `__pycache__` e `.omo/briefs/` — nao commitados (ficaram untracked).
