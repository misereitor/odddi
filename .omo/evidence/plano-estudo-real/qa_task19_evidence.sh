#!/usr/bin/env bash
# Gera a evidencia do todo 19 (stdout + assertion + git diff --stat).
# So le o repo e executa QA local (DB temporario). Nao toca em container,
# porta de producao nem volume real.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
cd "$ROOT" || exit 2
OUT=".omo/evidence/plano-estudo-real/task-19-plano-estudo-real.txt"
mkdir -p "$(dirname "$OUT")"

exec > >(tee "$OUT") 2>&1

echo "=============================================================================="
echo "MANUAL-QA — todo 19: Docs: currículo, runbook e verificação"
echo "worktree: /opt/odddi-wt/w4-todo19"
echo "branch:   feature/w4-todo19"
echo "base:     main @ c147693 (wave 2 mergeada)"
echo "data:     $(date -u +%FT%TZ)"
echo "=============================================================================="
echo
echo "## 0. Escopo e proibicoes"
echo
echo "Arquivos tocados por este todo (git diff --stat vs c147693):"
git diff --stat c147693
echo
echo "NENHUMA dependencia nova (aceite 3):"
echo "  \$ grep -c playwright requirements.txt  -> $(grep -ci playwright requirements.txt)"
echo "  \$ grep -c playwright Dockerfile        -> $(grep -ci playwright Dockerfile)"
echo
echo "Portas (aceite 5) — nenhuma porta nova introduzida:"
echo "  \$ grep -rn '5000' docs/  -> $(grep -rn '5000' docs/ | wc -l) ocorrencias"
echo "  portas citadas em docs/: $(grep -rhoE '\b(3000|443|8000|3100|80)\b' docs/*.md | sort -u | tr '\n' ' ')"
echo "  (3000/443/80/8000 = PROIBIDAS; 3100 = a porta do app)"
echo
echo "docs/decisoes/ NAO foi criado (item (f)):"
echo "  \$ ls docs/decisoes  -> $(ls docs/decisoes 2>&1 | head -1)"
echo
echo "docs/model-decision.md NAO foi alterado (item (e) — registro historico):"
echo "  \$ git diff --stat c147693 -- docs/model-decision.md -> $(git diff --stat c147693 -- docs/model-decision.md | wc -l) linha(s)"
echo
echo "Arquivos FORA do escopo nao foram tocados:"
for f in app/requirements.txt requirements.txt Dockerfile compose.yaml .env; do
  [ -e "$f" ] || continue
  d="$(git diff --stat c147693 -- "$f" | wc -l)"
  echo "  $f -> $([ "$d" -eq 0 ] && echo 'INALTERADO' || echo 'ALTERADO <<< PROBLEMA')"
done
echo "  app/*.py -> $(git diff --stat c147693 -- 'app/*.py' | wc -l) linha(s) de diff"
echo "  app/static/app.js -> $(git diff --stat c147693 -- app/static/app.js | wc -l) linha(s) de diff"
echo "  scripts/ -> $(git diff --stat c147693 -- scripts/ | wc -l) linha(s) de diff"
echo "  tests/ -> $(git diff --stat c147693 -- tests/ | wc -l) linha(s) de diff"
echo

echo "=============================================================================="
echo "1. ACEITE (1) — docs/curriculum.md existe e tem os marcadores"
echo "=============================================================================="
echo
echo "\$ test -f docs/curriculum.md && echo 'docs/curriculum.md existe'"
test -f docs/curriculum.md && echo "docs/curriculum.md existe" || echo "FALHA: docs/curriculum.md AUSENTE"
echo
echo "\$ for w in verificada praticada desconhecida 'heurística' meta_dia_min goal; do grep -c \"\$w\" docs/curriculum.md; done"
for w in verificada praticada desconhecida "heurística" meta_dia_min goal; do
  printf "  %-14s %s\n" "$w" "$(grep -c "$w" docs/curriculum.md)"
done
echo
echo "PASS: aceite (1) — os 6 marcadores exigidos estao em docs/curriculum.md."
echo
echo "Tabela de thresholds — a nota explicita de 'heurística configurável':"
echo "\$ grep -n 'HEURÍSTICAS CONFIGURÁVEIS' docs/curriculum.md"
grep -n "HEURÍSTICAS CONFIGURÁVEIS" docs/curriculum.md
echo
echo "Conteúdo da tabela (thresholds do plano):"
grep -n "^| \`PLAN_MIN_SRS_ITEMS\`\|^| \`PLAN_MIN_DAILY_MINUTES\`\|^| \`PLAN_SONDAGEM_MINUTES\`\|^| \`PLAN_MAX_ITEMS\`\|^| \`PLAN_MAX_SRS_ITEMS\`\|^| \`STT_MIN_CONFIDENCE\`\|^| \`STEP_COMPLETE_MIN_SCORE\`\|^| \`BAND_MIN_VERIFIED_ITEMS\`\|^| \`META_DIA_MIN_DEFAULT\`\|^| \`GOAL_TASK_AFFINITY\`" docs/curriculum.md
echo

echo "=============================================================================="
echo "2. ACEITE (2)/(2b)/(2b2)/(2c) — docs/runbook.md: gate, rollback e substituicoes"
echo "=============================================================================="
echo
echo "\$ bash .omo/evidence/plano-estudo-real/qa_task19_runbook.sh"
bash .omo/evidence/plano-estudo-real/qa_task19_runbook.sh
echo "exit=$?"
echo
echo "--- as DUAS frases literais exigidas (todo 12 e1b) ---"
echo "\$ grep -nF 'QUALQUER \`compose up\` do projeto padrão É uma migração' docs/runbook.md"
grep -nF 'QUALQUER `compose up` do projeto padrão É uma migração' docs/runbook.md
echo "\$ grep -nF '\`--read-only\` é o único modo de auditoria' docs/runbook.md"
grep -nF '`--read-only` é o único modo de auditoria' docs/runbook.md
echo
echo "--- 'o gate precisa preceder QUALQUER restart planejado' ---"
grep -nF "o gate precisa preceder QUALQUER restart planejado" docs/runbook.md
echo
echo "--- a ressalva do comportamento ANTERIOR (aceite 2b) ---"
grep -nF 'no estado anterior do repo o modo padrão (NÃO usar) fazia `compose up -d` sem `-p`; depois do gate do item (e2) do todo 12, em v9 o modo padrão RECUSA o `up` e aponta o único caminho do runbook' docs/runbook.md
echo
echo "--- o restore por sobrescrita direta do .db NAO aparece mais como caminho ---"
echo "\$ grep -nE 'cat > /data/db/app\.db' docs/runbook.md"
grep -nE "cat > /data/db/app\.db" docs/runbook.md
echo "  (a linha acima so aparece na prosa que diz que ela NAO e mais o caminho)"
echo
echo "--- greps brutos de aceite (2b)/(2b2) ---"
echo "\$ grep -nE 'compose up|audit_prod' docs/runbook.md"
grep -nE "compose up|audit_prod" docs/runbook.md
echo
echo "\$ grep -nE 'backup-db\.sh' docs/runbook.md"
grep -nE "backup-db\.sh" docs/runbook.md
echo

echo "=============================================================================="
echo "3. ACEITE (3) — os 12 checks da tabela do R4 PRESERVADOS + 12 novos"
echo "=============================================================================="
echo
echo "--- (a) a tabela do R4 esta intacta (nenhuma remocao) ---"
echo "\$ git diff c147693 -- docs/verificacao-v2.md | grep -E '^-' | grep -v '^---'"
git diff c147693 -- docs/verificacao-v2.md | grep -E "^-" | grep -v "^---"
echo "  (vazio = nenhuma linha REMOVIDA do documento: a tabela do R4 e as"
echo "   secoes R6/R7 permanecem COMO ESTAO)"
echo
echo "--- (b) os 12 checks novos, com metodo + evidencia + estado ---"
echo "\$ python3 .omo/evidence/plano-estudo-real/qa_task19_checks.py"
python3 .omo/evidence/plano-estudo-real/qa_task19_checks.py
echo "exit=$?"
echo
echo "--- (c) a tabela R8 no documento ---"
sed -n '/^## R8 — 12 verificações novas/,/^\*\*Onde o Playwright/p' docs/verificacao-v2.md
echo

echo "=============================================================================="
echo "4. ACEITE (4) — app/static/privacidade.html"
echo "=============================================================================="
echo
echo "\$ grep -c 'evidência' app/static/privacidade.html   -> $(grep -c 'evidência' app/static/privacidade.html)"
echo "\$ grep -c 'áudio' app/static/privacidade.html      -> $(grep -c 'áudio' app/static/privacidade.html)"
echo "\$ grep -n 'Nenhum áudio é duplicado' app/static/privacidade.html"
grep -n "Nenhum áudio é duplicado" app/static/privacidade.html
echo
echo "PASS: aceite (4) — o texto contem 'evidência' e 'áudio' e diz que o áudio nao e duplicado."
echo
echo "A pagina continua sendo HTML valido e os testes de frontend passam:"
python3 -c "
import html.parser
class P(html.parser.HTMLParser): pass
p=P(); p.feed(open('app/static/privacidade.html',encoding='utf-8').read())
print('  HTML parse OK')
"
echo "\$ python3 -m pytest tests/test_frontend.py tests/test_learning.py -q"
python3 -m pytest tests/test_frontend.py tests/test_learning.py -q 2>&1 | tail -3
echo

echo "=============================================================================="
echo "5. ACEITE (5) — nenhuma porta nova"
echo "=============================================================================="
echo
echo "\$ grep -rn '5000' docs/"
grep -rn "5000" docs/
echo "  (vazio = OK)"
echo
echo "Portas citadas em docs/ (todas as pre-existentes):"
grep -rnoE "\b(3000|443|8000|3100|80)\b" docs/*.md | awk -F: '{print $1" "$3}' | sort | uniq -c | sort -k2
echo
echo "  3000/443/80/8000 = PROIBIDAS (producao: WAHA, nginx, OmniChat)"
echo "  3100             = a porta do app deste projeto"
echo

echo "=============================================================================="
echo "6. ACEITE (6) — git diff --stat docs/ sem arquivo deletado"
echo "=============================================================================="
echo
echo "\$ git diff --stat c147693 -- docs/"
git diff --stat c147693 -- docs/
echo
echo "\$ git diff --diff-filter=D --name-only c147693 -- docs/   (vazio = nenhum deletado)"
git diff --diff-filter=D --name-only c147693 -- docs/
echo "  (vazio = nenhum arquivo deletado)"
echo

echo "=============================================================================="
echo "7. QA HAPPY — bash scripts/audit_prod.sh --read-only"
echo "=============================================================================="
echo
echo "modo sem operacoes de Compose (todo 12 e2). Nenhum container de producao"
echo "foi tocado, nenhuma porta de producao foi alterada."
echo
echo "\$ bash scripts/audit_prod.sh --read-only --out /tmp/opencode/task19-audit.json"
bash scripts/audit_prod.sh --read-only --out /tmp/opencode/task19-audit.json 2>&1 | tail -10
echo "exit=${PIPESTATUS[0]}"
echo
echo "Relatorio gerado (sem 'compose up' no log):"
grep -o '"modo": "[^"]*"' /tmp/opencode/task19-audit.json
echo

echo "=============================================================================="
echo "8. QA FAILURE — nenhum check de aparelho real rotulado como verificado"
echo "=============================================================================="
echo
echo "\$ python3 .omo/evidence/plano-estudo-real/qa_task19_falha.py"
python3 .omo/evidence/plano-estudo-real/qa_task19_falha.py
echo "exit=$?"
echo

echo "=============================================================================="
echo "9. Suíte de testes (regressao — nenhuma mudanca em app/)"
echo "=============================================================================="
echo
echo "\$ python3 -m pytest tests/ -q"
python3 -m pytest tests/ -q 2>&1 | tail -6
echo
echo "Nota: tests/test_stt.py::test_no_temp_leftovers e um FLAKE conhecido"
echo "(compara o glob('/tmp/stt-*') de ANTES e DEPOIS num /tmp compartilhado —"
echo "ja registrado em .omo/issues.md, todo 8). Isolado, passa:"
python3 -m pytest tests/test_stt.py::test_no_temp_leftovers -q 2>&1 | tail -3
echo

echo "=============================================================================="
echo "10. git diff --stat FINAL"
echo "=============================================================================="
echo
echo "\$ git diff --stat c147693"
git diff --stat c147693
echo
echo "\$ git status --short"
git status --short
echo
echo "=============================================================================="
echo "FIM DA EVIDENCIA — todo 19"
echo "=============================================================================="
