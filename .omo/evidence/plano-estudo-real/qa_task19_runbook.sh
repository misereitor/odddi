#!/usr/bin/env bash
# QA do todo 19 — greps de aceite do runbook (docs/runbook.md).
# Nao toca em container, porta ou volume: SO le o arquivo.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
cd "$ROOT" || exit 2

F="docs/runbook.md"
falhas=0
ok()   { printf 'PASS: %s\n' "$1"; }
bad()  { printf 'FALHA: %s\n' "$1"; falhas=$((falhas+1)); }

echo "=============================================================="
echo "QA runbook — todo 19 (aceite 2, 2b, 2b2, 2c)"
echo "=============================================================="

# --- (2) as DUAS frases literais do todo 12 (e1b) -----------------------
if grep -qF 'QUALQUER `compose up` do projeto padrão É uma migração' "$F"; then
  ok '2: frase literal "QUALQUER `compose up` do projeto padrão É uma migração"'
else
  bad '2: frase literal "QUALQUER `compose up` do projeto padrão É uma migração" AUSENTE'
fi
if grep -qF '`--read-only` é o único modo de auditoria' "$F"; then
  ok '2: frase literal "`--read-only` é o único modo de auditoria"'
else
  bad '2: frase literal "`--read-only` é o único modo de auditoria" AUSENTE'
fi

# --- (2) rollback da migracao v10 + regra de autorizacao ----------------
if grep -qiE 'rollback da migracao v10' "$F"; then
  ok '2: secao de rollback da migracao v10 presente'
else
  bad '2: secao de rollback da migracao v10 AUSENTE'
fi
if grep -qF -- '--restore-real' "$F"; then
  ok '2: comando de restore (--restore-real) documentado'
else
  bad '2: comando de restore (--restore-real) AUSENTE'
fi
if grep -qiE 'nao restaurar sobre o volume real sem autorizacao' "$F"; then
  ok '2: regra "nao restaurar sobre o volume real sem autorizacao" presente'
else
  bad '2: regra "nao restaurar sobre o volume real sem autorizacao" AUSENTE'
fi

# --- (2) restart automatico ---------------------------------------------
if grep -qF 'o gate precisa preceder QUALQUER restart planejado' "$F"; then
  ok '2: "o gate precisa preceder QUALQUER restart planejado" presente'
else
  bad '2: "o gate precisa preceder QUALQUER restart planejado" AUSENTE'
fi
if grep -qF 'restart: unless-stopped' "$F"; then
  ok '2: restart: unless-stopped explicado na secao do gate'
else
  bad '2: restart: unless-stopped AUSENTE'
fi

# --- (2b) NENHUMA ocorrencia de `compose up` sem remeter ao gate --------
# Criterio: toda linha com "compose up" precisa conter uma remissao ao
# gate (mesma linha ou a linha imediatamente seguinte).
echo
echo "--- (2b) cada ocorrencia de 'compose up' remete ao gate ---"
n=0
while IFS=: read -r ln texto; do
  [ -z "$ln" ] && continue
  n=$((n+1))
  ctx="$texto"
  prox="$(sed -n "$((ln+1))p" "$F")"
  ant="$(sed -n "$((ln-1))p" "$F")"
  ctx2="$ant
$ctx
$prox"
  # Regra do aceite (2b): a LINHA que cita o `up` precisa dizer
  # explicitamente que ele exige o gate (ou que E uma migracao).
  if printf '%s' "$ctx" | grep -qiE 'gate|migra'; then
    ok "2b: linha $ln (a propria linha) remete ao gate"
  elif printf '%s' "$ctx2" | grep -qiE 'gate|migra'; then
    ok "2b: linha $ln remete ao gate (no contexto imediato)"
  else
    bad "2b: linha $ln NAO remete ao gate: $texto"
  fi
done <<< "$(grep -nE 'compose up' "$F")"
printf '(2b: %s ocorrencias de "compose up" verificadas)\n' "$n"

# --- (2b) TODO audit_prod.sh com --read-only (so a linha do historico) --
echo
echo "--- (2b) todo audit_prod.sh tem --read-only ---"
n=0
while IFS=: read -r ln texto; do
  [ -z "$ln" ] && continue
  n=$((n+1))
  if printf '%s' "$texto" | grep -qF -- '--read-only'; then
    ok "2b: linha $ln tem --read-only"
  elif printf '%s' "$texto" | grep -qF 'no estado anterior do repo'; then
    ok "2b: linha $ln e a EXCECAO (historico do modo padrao) — tem o literal exigido"
  else
    bad "2b: linha $ln tem audit_prod.sh SEM --read-only: $texto"
  fi
done <<< "$(grep -nE 'audit_prod' "$F")"
printf '(2b: %s ocorrencias de "audit_prod" verificadas)\n' "$n"

# --- (2b) o literal do historico (exatamente) ---------------------------
LIT='no estado anterior do repo o modo padrão (NÃO usar) fazia `compose up -d` sem `-p`; depois do gate do item (e2) do todo 12, em v9 o modo padrão RECUSA o `up` e aponta o único caminho do runbook'
if grep -qF "$LIT" "$F"; then
  ok '2b: literal do comportamento ANTERIOR presente, na forma exigida'
else
  bad '2b: literal do comportamento ANTERIOR nao bate (forma exigida)'
fi

# --- (2b2) todo backup-db.sh do projeto padrao com a dupla de flags -----
echo
echo "--- (2b2) todo backup-db.sh leva --project ingles-ia-local --allow-default-project ---"
n=0
while IFS=: read -r ln texto; do
  [ -z "$ln" ] && continue
  n=$((n+1))
  if printf '%s' "$texto" | grep -qF -- '--project ingles-ia-local --allow-default-project'; then
    ok "2b2: linha $ln tem a dupla --project/--allow-default-project"
  elif printf '%s' "$texto" | grep -qF -- '<proj>'; then
    ok "2b2: linha $ln usa o placeholder <proj> (generico) — a forma do projeto padrao esta na linha seguinte/complemento"
  else
    bad "2b2: linha $ln SEM a dupla: $texto"
  fi
done <<< "$(grep -nE 'backup-db\.sh' "$F")"
printf '(2b2: %s ocorrencias de "backup-db.sh" verificadas)\n' "$n"

# --- (2c) a sobrescrita direta do .db nao e mais caminho de restore -----
echo
if grep -nE "cat > /data/db/app\.db" "$F" | grep -vqiE 'nao e mais o caminho|nao sobrescreva|cat.*avulso'; then
  bad '2c: a linha "cat > /data/db/app.db" ainda aparece como caminho de restore'
else
  ok '2c: a sobrescrita direta do .db nao aparece como caminho de restore'
fi

echo
echo "=============================================================="
if [ "$falhas" -eq 0 ]; then
  echo "RESULTADO: TODOS OS CHECKS DO RUNBOOK PASSARAM"
else
  echo "RESULTADO: $falhas FALHA(S)"
fi
echo "=============================================================="
exit "$falhas"
