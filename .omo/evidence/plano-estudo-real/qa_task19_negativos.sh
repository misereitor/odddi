#!/usr/bin/env bash
# CONTROLES NEGATIVOS do follow-up do todo 19 (D6).
#
# Todas as mutacoes sao aplicadas em COPIAS TEMPORARIAS em /tmp —
# NUNCA na branch. O objetivo e provar que o QA do executor MORDE:
# um `compose up` cru tem de ser reprovado em QUALQUER posicao do
# arquivo, inclusive logo abaixo de uma linha JA anotada.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
QA="$ROOT/.omo/evidence/plano-estudo-real/qa_task19_runbook.sh"
QA_FALHA="$ROOT/.omo/evidence/plano-estudo-real/qa_task19_falha.py"
WORK="/tmp/opencode/task19-neg"
rm -rf "$WORK"; mkdir -p "$WORK"

falhas=0
ok()  { printf 'PASS: %s\n' "$1"; }
bad() { printf 'FALHA: %s\n' "$1"; falhas=$((falhas+1)); }

# Copia do repo (docs + o QA) para poder mutar o runbook.
preparar() {
  rm -rf "$WORK/$1"; mkdir -p "$WORK/$1/docs" "$WORK/$1/.omo/evidence/plano-estudo-real"
  cp "$ROOT/docs/runbook.md" "$WORK/$1/docs/runbook.md"
  cp "$ROOT/docs/verificacao-v2.md" "$WORK/$1/docs/verificacao-v2.md"
  cp "$ROOT/docs/curriculum.md" "$WORK/$1/docs/curriculum.md"
  cp "$QA" "$WORK/$1/.omo/evidence/plano-estudo-real/qa_task19_runbook.sh"
  cp "$QA_FALHA" "$WORK/$1/.omo/evidence/plano-estudo-real/qa_task19_falha.py"
}

rodar_qa() {
  ( cd "$WORK/$1" && bash .omo/evidence/plano-estudo-real/qa_task19_runbook.sh 2>&1 )
}

echo "=============================================================================="
echo "CONTROLES NEGATIVOS (D6) — o QA tem de REPROVAR em qualquer posicao"
echo "=============================================================================="
echo

# --- baseline: sem mutacao, o QA tem que PASSAR ----------------------------
echo "--- baseline (sem mutacao) ---"
preparar baseline
out="$(rodar_qa baseline)"
if printf '%s' "$out" | grep -q "RESULTADO: TODOS OS CHECKS DO RUNBOOK PASSARAM"; then
  ok "baseline: o QA PASSA no runbook original (exit 0)"
else
  bad "baseline: o QA falhou no runbook original:
$(printf '%s' "$out" | grep FALHA)"
fi
echo

# --- C1: `compose up` cru COLADO logo abaixo de uma linha JA anotada ------
echo "--- C1: 'compose up' cru colado logo abaixo de uma linha JA anotada ---"
preparar c1_colado
# a linha 27 e a do `docker compose up -d --build ... EXIGE o gate da secao 8`
# (linha JA anotada). Inserimos um comando CRU logo DEPOIS dela.
python3 - "$WORK/c1_colado/docs/runbook.md" <<'PY'
import sys
p = sys.argv[1]
lines = open(p, encoding="utf-8").read().splitlines()
alvo = None
for i, l in enumerate(lines):
    if l.startswith("docker compose up -d --build"):
        alvo = i
        break
assert alvo is not None, "nao achei a linha anotada"
# comando CRU: nem a propria linha nem o paragrafo mencionam gate/migracao
lines.insert(alvo + 1, "docker compose up -d")
open(p, "w", encoding="utf-8").write("\n".join(lines) + "\n")
print(f"  (inserido 'docker compose up -d' na linha {alvo+2}, logo abaixo da linha anotada)")
PY
out="$(rodar_qa c1_colado)"
if printf '%s' "$out" | grep -q "RESULTADO: TODOS OS CHECKS DO RUNBOOK PASSARAM"; then
  bad "C1: o QA PASSOU (NAO MORDEU) com um 'compose up' cru colado abaixo de linha anotada"
else
  ok "C1: o QA REPROVOU com um 'compose up' cru colado abaixo de linha anotada"
  printf '%s\n' "$out" | grep FALHA | sed 's/^/      /'
fi
echo

# --- C1b: `compose up` cru num trecho NUNCA coberto (secao sem gate) ------
echo "--- C1b: 'compose up' cru num trecho nunca coberto (secao 5) ---"
preparar c1b
python3 - "$WORK/c1b/docs/runbook.md" <<'PY'
import sys
p = sys.argv[1]
lines = open(p, encoding="utf-8").read().splitlines()
alvo = None
for i, l in enumerate(lines):
    if l.startswith("## 5. Parar tudo sem tocar producao"):
        alvo = i
        break
assert alvo is not None, "nao achei a secao 5"
lines.insert(alvo + 2, "docker compose up -d")
open(p, "w", encoding="utf-8").write("\n".join(lines) + "\n")
print(f"  (inserido 'docker compose up -d' na linha {alvo+3}, na secao 5)")
PY
out="$(rodar_qa c1b)"
if printf '%s' "$out" | grep -q "RESULTADO: TODOS OS CHECKS DO RUNBOOK PASSARAM"; then
  bad "C1b: o QA PASSOU (NAO MORDEU) com um 'compose up' cru na secao 5"
else
  ok "C1b: o QA REPROVOU com um 'compose up' cru na secao 5"
  printf '%s\n' "$out" | grep FALHA | sed 's/^/      /'
fi
echo

# --- C2: remover --read-only de uma ocorrencia de audit_prod.sh ----------
echo "--- C2: remover '--read-only' de uma ocorrencia de audit_prod.sh ---"
preparar c2
python3 - "$WORK/c2/docs/runbook.md" <<'PY'
import sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()
s = s.replace("./scripts/audit_prod.sh --read-only   # exit 0 = producao inalterada (UNICO modo de auditoria)",
              "./scripts/audit_prod.sh   # exit 0 = producao inalterada", 1)
open(p, "w", encoding="utf-8").write(s)
print("  (removido '--read-only' da 1a ocorrencia de audit_prod.sh)")
PY
out="$(rodar_qa c2)"
if printf '%s' "$out" | grep -q "RESULTADO: TODOS OS CHECKS DO RUNBOOK PASSARAM"; then
  bad "C2: o QA PASSOU (NAO MORDEU) sem --read-only"
else
  ok "C2: o QA REPROVOU sem --read-only"
  printf '%s\n' "$out" | grep FALHA | sed 's/^/      /'
fi
echo

# --- C3: remover a dupla de flags de um backup-db.sh ---------------------
echo "--- C3: remover a dupla '--project ingles-ia-local --allow-default-project' ---"
preparar c3
python3 - "$WORK/c3/docs/runbook.md" <<'PY'
import sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()
antes = s
s = s.replace("scripts/backup-db.sh --check-offline --project ingles-ia-local --allow-default-project",
              "scripts/backup-db.sh --check-offline", 1)
assert s != antes, "nao achei a linha para mutar"
open(p, "w", encoding="utf-8").write(s)
print("  (removida a dupla de flags do '--check-offline')")
PY
out="$(rodar_qa c3)"
if printf '%s' "$out" | grep -q "RESULTADO: TODOS OS CHECKS DO RUNBOOK PASSARAM"; then
  bad "C3: o QA PASSOU (NAO MORDEU) sem a dupla de flags"
else
  ok "C3: o QA REPROVOU sem a dupla de flags"
  printf '%s\n' "$out" | grep FALHA | sed 's/^/      /'
fi
echo

# --- C5: restaurar o `cat > /data/db/app.db` como caminho de restore ----
echo "--- C5: restaurar 'cat > /data/db/app.db' como caminho de restore ---"
preparar c5
python3 - "$WORK/c5/docs/runbook.md" <<'PY'
import sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()
alvo = "```bash\n# 1) PARE a app (o script NUNCA para nada por conta propria)"
assert alvo in s, "nao achei o bloco do restore"
s = s.replace(alvo,
  "```bash\ndocker compose stop app\ndocker run --rm -i -v ingles-ia-local_dados_db:/data/db ingles-ia-local-app \\\n  sh -c 'cat > /data/db/app.db' < backups/backup-YYYYMMDDHHMMSS.db\ndocker compose up -d app\n\n# 1) PARE a app (o script NUNCA para nada por conta propria)", 1)
open(p, "w", encoding="utf-8").write(s)
print("  (restaurado o bloco do `cat > /data/db/app.db` + o `up` cru)")
PY
out="$(rodar_qa c5)"
if printf '%s' "$out" | grep -q "RESULTADO: TODOS OS CHECKS DO RUNBOOK PASSARAM"; then
  bad "C5: o QA PASSOU (NAO MORDEU) com o `cat > /data/db/app.db` de volta"
else
  ok "C5: o QA REPROVOU com o `cat > /data/db/app.db` de volta"
  printf '%s\n' "$out" | grep FALHA | sed 's/^/      /'
fi
echo

echo
echo "--- C4a: apagar um dos 12 checks novos do R8 ---"
preparar c4a
python3 - "$WORK/c4a/docs/verificacao-v2.md" <<'PY'
import re, sys
p = sys.argv[1]
lines = open(p, encoding="utf-8").read().splitlines()
ini = next(i for i, l in enumerate(lines) if l.startswith("## R8 —"))
for i in range(ini, len(lines)):
    if re.match(r"^\| 12 \|", lines[i]):
        del lines[i]
        break
else:
    raise SystemExit("nao achei o check 12 da R8")
open(p, "w", encoding="utf-8").write("\n".join(lines) + "\n")
print("  (removido o check 12 da tabela R8)")
PY
out="$(cd "$WORK/c4a" && python3 .omo/evidence/plano-estudo-real/qa_task19_falha.py 2>&1)"
if printf '%s' "$out" | grep -q "RESULTADO: O CENARIO DE FALHA PASSOU"; then
  bad "C4a: o QA PASSOU (NAO MORDEU) com 11 checks na R8"
else
  ok "C4a: o QA REPROVOU com 11 checks na R8"
  printf '%s\n' "$out" | grep FALHA | sed 's/^/      /'
fi
echo

echo "--- C4b: re-rotular um check de aparelho real como FEITO ---"
preparar c4b
python3 - "$WORK/c4b/docs/verificacao-v2.md" <<'PY'
import re, sys
p = sys.argv[1]
lines = open(p, encoding="utf-8").read().splitlines()
for i, l in enumerate(lines):
    if re.match(r"^\| 10 \|", l) and "NÃO VERIFICADO (aparelho real)" in l:
        lines[i] = l.replace("**NÃO VERIFICADO (aparelho real)**", "**FEITO**")
        break
else:
    raise SystemExit("nao achei o check 10 da R8")
open(p, "w", encoding="utf-8").write("\n".join(lines) + "\n")
print("  (re-rotulado o check 10 como FEITO)")
PY
out="$(cd "$WORK/c4b" && python3 .omo/evidence/plano-estudo-real/qa_task19_falha.py 2>&1)"
if printf '%s' "$out" | grep -q "RESULTADO: O CENARIO DE FALHA PASSOU"; then
  bad "C4b: o QA PASSOU (NAO MORDEU) com um check de aparelho real rotulado FEITO"
else
  ok "C4b: o QA REPROVOU com um check de aparelho real rotulado FEITO"
  printf '%s\n' "$out" | grep FALHA | sed 's/^/      /'
fi
echo

echo "=============================================================================="
if [ "$falhas" -eq 0 ]; then
  echo "RESULTADO: TODOS OS CONTROLES NEGATIVOS MORDERAM"
else
  echo "RESULTADO: $falhas CONTROLE(S) NAO MORDERAM"
fi
echo "=============================================================================="
rm -rf "$WORK"
exit "$falhas"
