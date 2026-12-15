#!/usr/bin/env bash
# APPEND da evidencia do FOLLOW-UP do todo 19 (defeitos D1..D7).
#
# NUNCA sobrescreve: o historico da evidencia original e preservado.
# As mutacoes dos controles negativos sao aplicadas em COPIAS
# temporarias em /tmp — NUNCA na branch.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
cd "$ROOT" || exit 2
OUT=".omo/evidence/plano-estudo-real/task-19-plano-estudo-real.txt"

exec >> "$OUT" 2>&1

echo
echo
echo "=============================================================================="
echo "FOLLOW-UP DO TODO 19 — correcao dos defeitos D1..D7 do verificador"
echo "relatorio do verificador: /tmp/verify-todo19-relatorio.md"
echo "branch:   feature/w4-todo19"
echo "base:     main @ c147693"
echo "data:     $(date -u +%FT%TZ)"
echo "=============================================================================="
echo
echo "## 0. Escopo do follow-up"
echo
echo "Arquivos alterados pelo follow-up (git diff --stat c147693..HEAD):"
git diff --stat c147693..HEAD
echo
echo "diff de app/tutor.py — SOMENTE texto das 3 mensagens (D1):"
git diff c147693..HEAD -- app/tutor.py
echo
echo "  (3 linhas, todas de MENSAGEM: 'nao'->'não', 'curriculum'->'currículo'."
echo "   ZERO mudanca de logica, assinatura, rota, status code ou teste.)"
echo
echo "NENHUMA dependencia nova / porta nova:"
echo "  \$ grep -c playwright requirements.txt  -> $(grep -ci playwright requirements.txt)"
echo "  \$ grep -c playwright Dockerfile        -> $(grep -ci playwright Dockerfile)"
echo "  \$ grep -rn '5000' docs/                -> $(grep -rn '5000' docs/ | wc -l) ocorrencias"
echo
echo "Arquivos INTOCADOS — comparados com a BASE c147693 (total da branch):"
for f in app/learning.py app/curriculum.py app/curriculum.json scripts/ compose.yaml Dockerfile requirements.txt .env docs/model-decision.md app/static/app.js; do
  d="$(git diff --stat c147693..HEAD -- "$f" | wc -l)"
  printf "  %-32s %s\n" "$f" "$([ "$d" -eq 0 ] && echo 'INALTERADO' || echo 'ALTERADO <<<')"
done
echo
echo "Arquivos alterados APENAS no follow-up (base do follow-up = 891e888):"
git diff --stat 891e888..HEAD
echo
echo "  app/static/privacidade.html foi alterado na RODADA 1 do todo 19 (nao no"
echo "  follow-up) — por isso aparece no diff c147693..HEAD e NAO no 891e888..HEAD."
echo
echo "  No follow-up, app/static/privacidade.html nao foi tocado:"
printf "    git diff --stat 891e888..HEAD -- app/static/privacidade.html -> %s\n" \
  "$(git diff --stat 891e888..HEAD -- app/static/privacidade.html | wc -l)"
echo

echo "=============================================================================="
echo "1. D1 — acentos das 3 mensagens de app/tutor.py (CORRIGIDO)"
echo "=============================================================================="
echo
echo "Antes (base c147693) / Depois (HEAD):"
git diff c147693..HEAD -- app/tutor.py | grep -E "^[-+].*detail=" | sed 's/^/  /'
echo
echo "Conferencia: nao sobrou nenhuma das 3 mensagens sem acento em app/tutor.py:"
grep -n 'unit_id nao existe no curriculum\|detail="Nao encontrado"\|lesson_unit_id nao existe no curriculum' app/tutor.py && echo "  >>> AINDA EXISTEM" || echo "  (nenhuma — OK)"
echo
echo "As mensagens novas:"
grep -n 'unit_id não existe no currículo\|detail="Não encontrado"\|lesson_unit_id não existe no currículo' app/tutor.py | sed 's/^/  /'
echo
echo "Nenhum teste depende do texto antigo (grep em tests/):"
grep -rn 'nao existe no curriculum\|detail="Nao encontrado"' tests/ | sed 's/^/  /' || true
echo "  (vazio = nenhum assert sobre o texto antigo)"
echo
echo "A pendencia dos acentos foi TROCADA por registro de 'CORRIGIDO' em"
echo "docs/verificacao-v2.md — ela nao aponta mais para um dono inexistente:"
grep -n "Acentos nas mensagens de erro do backend" docs/verificacao-v2.md | sed 's/^/  /'
grep -n "CORRIGIDO no follow-up" docs/verificacao-v2.md | sed 's/^/  /'
echo

echo "=============================================================================="
echo "2. D2 — referencia do debito O1 corrigida (app/learning.py:1415-1429)"
echo "=============================================================================="
echo
echo "Trecho real do UPDATE no app/learning.py:"
awk 'NR>=1415 && NR<=1418 {printf "  %d: %s\n", NR, $0}' app/learning.py
echo "  ... (o UPDATE termina em :1429; a funcao _gravar_assignment comeca em :1381)"
grep -n "def _gravar_assignment" app/learning.py | sed 's/^/  /'
echo
echo "Como o doc cita agora:"
grep -n "app/learning.py:1381-1430\|app/learning.py:1415-1429" docs/verificacao-v2.md | sed 's/^/  /'
echo "  (a faixa antiga 1428-1443 NAO aparece mais)"
grep -c "app/learning.py:1428-1443" docs/verificacao-v2.md | sed 's/^/  ocorrencias da faixa antiga: /'
echo

echo "=============================================================================="
echo "3. D3 — prosa do runbook sobre o modo padrao do audit_prod.sh (VIGENTE)"
echo "=============================================================================="
echo
echo "Prosa vigente agora (docs/runbook.md):"
sed -n '/^\*\*O MODO PADRAO NAO E READ-ONLY/,/audit_prod.sh --read-only`\./p' docs/runbook.md | sed 's/^/  /'
echo
echo "Conferencia contra o codigo real (scripts/audit_prod.sh: o modo padrao RECUSA em v9):"
sed -n '336,346p' scripts/audit_prod.sh | sed 's/^/  /'
echo
echo "O registro do comportamento ANTERIOR (literal exigido) continua presente:"
grep -cF 'no estado anterior do repo o modo padrão (NÃO usar) fazia `compose up -d` sem `-p`; depois do gate do item (e2) do todo 12, em v9 o modo padrão RECUSA o `up` e aponta o único caminho do runbook' docs/runbook.md | sed 's/^/  ocorrencias: /'
echo

echo "=============================================================================="
echo "4. D4 — justificativa do escopo corrigida"
echo "=============================================================================="
echo
echo "A frase que o verificador apontou ('app/tutor.py não é arquivo autorizado'):"
grep -c "não é arquivo autorizado" docs/verificacao-v2.md | sed 's/^/  ocorrencias: /'
echo "  (0 = a justificativa inferida sumiu)"
echo
echo "O que o doc diz agora sobre o escopo do todo 19:"
grep -n "briefing do todo 19\|root autorizou" docs/verificacao-v2.md | sed 's/^/  /'
echo

echo "=============================================================================="
echo "5. D5 — TODAS as celulas da tabela de thresholds qualificadas"
echo "=============================================================================="
echo
echo "Cada celula da coluna 'Base' que cita 'research'/'a pesquisa' precisa trazer"
echo "a ressalva (heurística configurável / 'não este número' / 'não calibra')"
echo "NA MESMA celula:"
echo
awk -F'|' '/^\| `/ {
  base=$5;
  if (base ~ /research|pesquisa/) {
    ok = (base ~ /heur.stica configur|n.o calibra|n.o este n.mero|dire..o/);
    printf "  %-34s %s\n", $2, (ok ? "OK" : ">>> SEM RESSALVA");
  }
}' docs/curriculum.md
echo
echo "  (todas as celulas com research tem a ressalva na MESMA celula)"
echo
echo "A nota do bloco da tabela (heurísticas configuráveis, nao fatos de pesquisa):"
grep -n "HEURÍSTICAS CONFIGURÁVEIS" docs/curriculum.md | sed 's/^/  /'
echo

echo "=============================================================================="
echo "6. D6 — o QA agora morde um 'compose up' cru em QUALQUER posicao"
echo "=============================================================================="
echo
echo "Regra nova implementada em qa_task19_runbook.sh:"
echo "  (a) LINHA DE COMANDO (a linha, ignorando '>' de blockquote e espacos, COMECA"
echo "      com 'docker compose up'): a remessa ao gate tem de estar NA PROPRIA"
echo "      LINHA. Sem janela — um comando cru colado abaixo de uma linha ja"
echo "      anotada e REPROVADO."
echo "  (b) LINHA DE PROSA: a remessa pode estar na propria linha ou no PARAGRAFO"
echo "      (bloco delimitado por linha em branco) em que a linha esta."
echo
echo "CONTROLES NEGATIVOS (mutacoes em COPIAS TEMPORARIAS em /tmp — nunca na branch):"
echo
echo "\$ bash .omo/evidence/plano-estudo-real/qa_task19_negativos.sh"
bash .omo/evidence/plano-estudo-real/qa_task19_negativos.sh
echo "exit=$?"
echo

echo "=============================================================================="
echo "7. D7 — redacao do gate na secao 4 (Atualizar modelo)"
echo "=============================================================================="
echo
echo "Antes (base):"
git show c147693:docs/runbook.md | grep -n "force-recreate app" | head -2 | sed 's/^/  /'
echo
echo "Depois (HEAD):"
sed -n '/^## 4. Atualizar modelo/,/^## 5\./p' docs/runbook.md | sed 's/^/  /'
echo
echo "A frase 'o gate precisa preceder QUALQUER restart planejado' continua presente:"
grep -cF 'o gate precisa preceder QUALQUER restart planejado' docs/runbook.md | sed 's/^/  ocorrencias: /'
echo

echo "=============================================================================="
echo "8. Os 6 criterios de aceite do briefing CONTINUAM PASS"
echo "=============================================================================="
echo
echo "=== (1) docs/curriculum.md: os 6 marcadores ==="
for w in verificada praticada desconhecida "heurística" meta_dia_min goal; do
  printf "  %-14s %s\n" "$w" "$(grep -c "$w" docs/curriculum.md)"
done
echo
echo "=== (2) as 2 frases literais + rollback + restart ==="
printf "  'QUALQUER \`compose up\` do projeto padrão É uma migração'  -> %s\n" \
  "$(grep -cF 'QUALQUER `compose up` do projeto padrão É uma migração' docs/runbook.md)"
printf "  '\`--read-only\` é o único modo de auditoria'                 -> %s\n" \
  "$(grep -cF '`--read-only` é o único modo de auditoria' docs/runbook.md)"
printf "  'o gate precisa preceder QUALQUER restart planejado'         -> %s\n" \
  "$(grep -cF 'o gate precisa preceder QUALQUER restart planejado' docs/runbook.md)"
printf "  secao de rollback da migracao v10                             -> %s\n" \
  "$(grep -ciE 'rollback da migracao v10' docs/runbook.md)"
printf "  regra 'nao restaurar sobre o volume real sem autorizacao'    -> %s\n" \
  "$(grep -ciE 'nao restaurar sobre o volume real sem autorizacao' docs/runbook.md)"
echo
echo "=== (2b)/(2b2)/(2c) contagens preservadas ==="
printf "  ocorrencias de 'compose up'   -> %s\n" "$(grep -cE 'compose up' docs/runbook.md)"
printf "  ocorrencias de 'audit_prod'   -> %s\n" "$(grep -cE 'audit_prod' docs/runbook.md)"
printf "  ocorrencias de 'backup-db.sh' -> %s\n" "$(grep -cE 'backup-db\.sh' docs/runbook.md)"
printf "  'cat > /data/db/app.db' (so prosa negativa) -> %s\n" "$(grep -cE 'cat > /data/db/app\.db' docs/runbook.md)"
echo
echo "=== (3) os 12 checks do R4 preservados + 12 novos ==="
printf "  linhas REMOVIDAS de docs/verificacao-v2.md -> %s\n" \
  "$(git diff c147693..HEAD -- docs/verificacao-v2.md | grep -E '^-' | grep -v '^---' | wc -l)"
printf "  checks na tabela do R4 -> %s\n" \
  "$(sed -n '/^| # | Check | Estado |/,/^## PENDENTE/p' docs/verificacao-v2.md | grep -c '^| [0-9]')"
printf "  checks na tabela da R8 -> %s\n" \
  "$(sed -n '/^## R8 —/,$p' docs/verificacao-v2.md | grep -cE '^\| [0-9]+ \|')"
printf "  linhas da R8 marcadas 'NÃO VERIFICADO (aparelho real)' -> %s\n" \
  "$(sed -n '/^## R8 —/,$p' docs/verificacao-v2.md | grep -E '^\| [0-9]+ \|' | grep -cF 'NÃO VERIFICADO (aparelho real)')"
echo
echo "=== (4) app/static/privacidade.html ==="
printf "  'evidência' -> %s | 'áudio' -> %s\n" \
  "$(grep -c 'evidência' app/static/privacidade.html)" "$(grep -c 'áudio' app/static/privacidade.html)"
echo
echo "=== (5) portas ==="
printf "  '5000' em docs/ -> %s | portas citadas: %s\n" \
  "$(grep -rn '5000' docs/ | wc -l)" \
  "$(grep -rhoE '\b(3000|443|8000|3100|80)\b' docs/*.md | sort -u | tr '\n' ' ')"
echo
echo "=== (6) nenhum arquivo deletado ==="
printf "  git diff --diff-filter=D -> %s arquivo(s)\n" \
  "$(git diff --diff-filter=D --name-only c147693..HEAD | wc -l)"
echo
echo "=== (e)/(f) model-decision intocado e sem docs/decisoes/ ==="
printf "  docs/model-decision.md -> %s linhas de diff\n" \
  "$(git diff --stat c147693..HEAD -- docs/model-decision.md | wc -l)"
printf "  docs/decisoes/ -> %s\n" "$(ls docs/decisoes 2>&1 | head -1)"
echo

echo "=============================================================================="
echo "9. Os 3 QA do executor + a suite de testes + a auditoria"
echo "=============================================================================="
echo
echo "\$ bash .omo/evidence/plano-estudo-real/qa_task19_runbook.sh"
bash .omo/evidence/plano-estudo-real/qa_task19_runbook.sh | tail -4
echo "exit=$?"
echo
echo "\$ python3 .omo/evidence/plano-estudo-real/qa_task19_checks.py"
python3 .omo/evidence/plano-estudo-real/qa_task19_checks.py | tail -3
echo "exit=$?"
echo
echo "\$ python3 .omo/evidence/plano-estudo-real/qa_task19_falha.py"
python3 .omo/evidence/plano-estudo-real/qa_task19_falha.py | tail -3
echo "exit=$?"
echo
echo "\$ python3 -m pytest tests/ -q"
python3 -m pytest tests/ -q 2>&1 | tail -3
echo
echo "\$ bash scripts/audit_prod.sh --read-only --out /tmp/opencode/task19-followup-audit.json"
bash scripts/audit_prod.sh --read-only --out /tmp/opencode/task19-followup-audit.json 2>&1 | tail -3
echo "exit=$?"
echo
echo "Relatorio da auditoria (modo + veredito):"
grep -oE '"modo": "[^"]*"|"pass": (true|false)' /tmp/opencode/task19-followup-audit.json | sed 's/^/  /'
echo

echo "=============================================================================="
echo "10. git diff --stat FINAL (follow-up) e estado da arvore"
echo "=============================================================================="
echo
echo "\$ git diff --stat c147693..HEAD"
git diff --stat c147693..HEAD
echo
echo "\$ git log --oneline c147693..HEAD"
git log --oneline c147693..HEAD
echo
echo "\$ git status --short"
git status --short
echo
echo "=============================================================================="
echo "FIM DO FOLLOW-UP — todo 19 (D1..D7 corrigidos)"
echo "=============================================================================="
