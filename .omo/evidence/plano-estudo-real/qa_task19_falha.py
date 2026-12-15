#!/usr/bin/env python3
"""QA do todo 19 — cenario de FALHA: nenhum check que dependa de aparelho
real pode estar rotulado como "verificado"/"FEITO".

So le os docs (docs/verificacao-v2.md). Nao toca em container, porta,
volume nem banco.
"""
from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
F = ROOT / "docs" / "verificacao-v2.md"

falhas = 0


def ok(msg: str) -> None:
    print(f"PASS: {msg}")


def bad(msg: str) -> None:
    global falhas
    print(f"FALHA: {msg}")
    falhas += 1


def sem_acento(t: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn"
    )


def main() -> int:
    texto = F.read_text(encoding="utf-8")
    plano = sem_acento(texto).lower()

    print("=" * 70)
    print("QA cenario de FALHA — nada de aparelho real rotulado como verificado")
    print("=" * 70)

    # --- (a) os 3 checks de aparelho real com estado NAO VERIFICADO ------
    print("\n--- (a) os 3 checks 'aparelho real' com estado NAO VERIFICADO ---")
    n_nao = 0
    for alvo in ("Voz contínua no Android", "STT com fala humana real", "PWA instalável"):
        linhas = [l for l in texto.splitlines() if alvo in l and l.startswith("|")]
        if not linhas:
            bad(f"(a) check ausente na tabela: {alvo}")
            continue
        linha = linhas[0]
        if "NÃO VERIFICADO (aparelho real)" in linha:
            ok(f"(a) '{alvo}' esta como NÃO VERIFICADO (aparelho real)")
            n_nao += 1
        else:
            bad(f"(a) '{alvo}' NAO esta como NÃO VERIFICADO (aparelho real): {linha}")
    if n_nao >= 3:
        ok(f"(a) >=3 checks marcados como nao verificado (aparelho real) (obtidos: {n_nao})")
    else:
        bad(f"(a) exigido >=3 checks nao verificados; obtidos {n_nao}")

    # --- (b) o documento nao AFIRMA validacao em hardware ---------------
    print("\n--- (b) o documento nao afirma validacao em hardware ---")
    # A negacao pode estar na FRASE ANTERIOR ("A plataforma nao foi
    # validada em hardware"): a frase e dividida em sentencas com o
    # ponto, e a negacao e procurada na janela de 90 caracteres antes.
    frases = re.split(r"[.\n|]", plano)
    afirmacoes = []
    for i, f in enumerate(frases):
        if not re.search(r"validad[ao] em hardware", f):
            continue
        janela = " ".join(frases[max(0, i - 2) : i + 1])
        if not re.search(r"\bnao\b|nunca|never|sem |nenhum", janela):
            afirmacoes.append(f.strip())
    if afirmacoes:
        bad("(b) o documento AFIRMA validacao em hardware: " + " | ".join(afirmacoes))
    else:
        ok("(b) nenhuma afirmacao de validacao em hardware (as ocorrencias sao negacoes)")

    # --- (c) os 12 checks do R4 preservados ----------------------------
    print("\n--- (c) os 12 checks do R4 preservados ---")
    linhas = texto.splitlines()
    ini = next(i for i, l in enumerate(linhas) if l.startswith("| # | Check | Estado |"))
    fim = ini
    while fim < len(linhas) and (
        linhas[fim].startswith("|") or not linhas[fim].strip()
    ):
        fim += 1
    tabela = "\n".join(linhas[ini:fim])
    # a CONVENCAO do R4 (a legenda "PENDENTE (aparelho real)") fica no
    # preambulo da secao R4, imediatamente antes da tabela.
    preambulo = "\n".join(linhas[max(0, ini - 20) : ini])
    n_r4 = len([l for l in linhas[ini:fim] if re.match(r"^\| \d+ \|", l)])
    if n_r4 == 12:
        ok(f"(c) a tabela do R4 tem 12 checks (obtidos: {n_r4})")
    else:
        bad(f"(c) a tabela do R4 deveria ter 12 checks; obtidos {n_r4}")
    if "PENDENTE (aparelho real)" in tabela or "PENDENTE (aparelho real)" in preambulo:
        ok("(c) a convencao 'PENDENTE (aparelho real)' do R4 preservada")
    else:
        bad("(c) a convencao 'PENDENTE (aparelho real)' do R4 sumiu")
    if "NÃO VERIFICADO" in tabela:
        bad("(c) um check do R4 foi re-rotulado como NÃO VERIFICADO")
    else:
        ok("(c) nenhum check do R4 foi re-rotulado")
    # os 12 estados do R4 continuam sendo os de antes (FEITO/PARCIAL/PENDENTE)
    for esperado in ("FEITO", "PARCIAL"):
        if esperado in tabela:
            ok(f"(c) o estado '{esperado}' continua presente na tabela do R4")

    # --- (d) os 12 checks novos na tabela R8 ---------------------------
    print("\n--- (d) os 12 checks novos na tabela R8 ---")
    ini8 = next(i for i, l in enumerate(linhas) if l.startswith("## R8 —"))
    r8 = "\n".join(linhas[ini8:])
    n_r8 = len([l for l in r8.splitlines() if re.match(r"^\| \d+ \|", l)])
    if n_r8 == 12:
        ok(f"(d) a tabela R8 tem 12 checks (obtidos: {n_r8})")
    else:
        bad(f"(d) a tabela R8 deveria ter 12 checks; obtidos {n_r8}")
    malformadas = 0
    for l in r8.splitlines():
        if re.match(r"^\| \d+ \|", l) and l.count("|") != 5:
            malformadas += 1
    if malformadas == 0:
        ok("(d) todas as 12 linhas da R8 tem Metodo + Evidencia + Estado")
    else:
        bad(f"(d) {malformadas} linhas da R8 malformadas")
    # as secoes R6/R7 permanecem
    for sec in ("## R6 —", "## R7 —", "## R8 —"):
        if sec in texto:
            ok(f"(d) a secao '{sec.strip('# ')}' permanece")
        else:
            bad(f"(d) a secao '{sec.strip('# ')}' sumiu")

    # --- (e) os >=3 checks de aparelho real da R8 ------------------------
    print("\n--- (e) os >=3 checks 'nao verificado (aparelho real)' da R8 ---")
    n_aparelho = len(
        [
            l
            for l in r8.splitlines()
            if re.match(r"^\| \d+ \|", l) and "NÃO VERIFICADO (aparelho real)" in l
        ]
    )
    if n_aparelho >= 3:
        ok(f"(e) a R8 tem >=3 checks marcados como nao verificado (aparelho real) (obtidos: {n_aparelho})")
    else:
        bad(f"(e) a R8 exige >=3 checks 'nao verificado (aparelho real)'; obtidos {n_aparelho}")
    # nenhum check de aparelho real pode estar rotulado FEITO
    rotulados = []
    for l in r8.splitlines():
        if not re.match(r"^\| \d+ \|", l):
            continue
        alvo = sem_acento(l).lower()
        if (
            any(
                k in alvo
                for k in (
                    "voz continua no android",
                    "stt com fala humana",
                    "pwa instalavel",
                )
            )
            and "nao verificado (aparelho real)" not in alvo
            and "**feito**" in alvo
        ):
            rotulados.append(l[:60])
    if rotulados:
        bad("(e) um check de aparelho real esta rotulado como FEITO: " + " | ".join(rotulados))
    else:
        ok("(e) nenhum check de aparelho real esta rotulado como FEITO")

    print()
    print("=" * 70)
    if falhas == 0:
        print("RESULTADO: O CENARIO DE FALHA PASSOU (nada de aparelho real como verificado)")
    else:
        print(f"RESULTADO: {falhas} FALHA(S)")
    print("=" * 70)
    return falhas


if __name__ == "__main__":
    sys.exit(main())
