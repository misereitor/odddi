#!/usr/bin/env python3
"""Os CONTROLES NEGATIVOS da RODADA DE REPARO do todo 15 (D1..D5).

Cada mutacao e aplicada numa COPIA do repo em `/tmp` (o branch NUNCA e
tocado) e o gate (`pytest -q tests/test_frontend.py -k "conversa or
sessao"`) tem que FALHAR: um controle negativo que passa = o teste nao
prova o que deveria provar.

Mutacoes:
  (1) reintroduzir o fallback do `can_do` da UNIDADE  -> D1 (FALHAR)
  (2) trocar o `can_do` do item por uma constante neutra -> D1 (FALHAR)
  (3) reaproveitar o `submission_id` entre voz e texto  -> D2 (FALHAR)
  (4) decidir o `repair_state` no JS                  -> D4a (FALHAR)
  (5) o reparo com o `submission_id` antigo             -> D4b (FALHAR)
  (6) remover o render do "o que falta"                -> D3 (FALHAR)
  (7) o runner se anunciar sem sessao de plano         -> D5 (FALHAR)

Uso:
    python3 .omo/evidence/plano-estudo-real/controles_negativos_task15_reparo.py
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE = ["-q", "tests/test_frontend.py", "-k", "conversa or sessao"]


def aplicar(raiz: Path, nome_arquivo: str, antigo: str, novo: str) -> None:
    caminho = raiz / nome_arquivo
    if not caminho.exists():
        raise AssertionError(f"arquivo ausente na copia: {nome_arquivo}")
    texto = caminho.read_text(encoding="utf-8")
    if antigo not in texto:
        raise AssertionError(f"mutacao sem alvo em {nome_arquivo}: {antigo[:70]!r}")
    caminho.write_text(texto.replace(antigo, novo, 1), encoding="utf-8")


MUTACOES = [
    (
        "(1) D1: o runner volta a usar o `can_do` da UNIDADE",
        "app/static/app.js",
        """  if (!runnerItemFechado(item)) {
    var proprio = String(item.can_do || "").trim();
    if (proprio) return proprio;
  }
  return runnerCanDoNeutro(item, escada);""",
        """  var proprio = String(item.can_do || "").trim();
  if (proprio) return proprio;
  if (escada && escada.can_do) return String(escada.can_do).trim();
  return runnerCanDoNeutro(item, escada);""",
    ),
    (
        "(2) D1: o `can_do` do item vira uma constante neutra (o texto real some)",
        "app/static/app.js",
        """  if (!runnerItemFechado(item)) {
    var proprio = String(item.can_do || "").trim();
    if (proprio) return proprio;
  }
  return runnerCanDoNeutro(item, escada);""",
        """  return runnerCanDoNeutro(item, escada);""",
    ),
    (
        "(3) D2: o `submission_id` volta a ser COMPARTILHADO entre os "
        "caminhos de cliente (voz -> texto)",
        "app/static/app.js",
        """  var novo = runnerNovoEnvioId();
  runnerEnvioPendente = {
    submission_id: novo,
    response: response,
    action: action,
  };
  return novo;""",
        """  if (!runnerUltimaIdentidadeEnviada) {
    runnerUltimaIdentidadeEnviada = runnerNovoEnvioId();
  }
  runnerEnvioPendente = {
    submission_id: runnerUltimaIdentidadeEnviada,
    response: response,
    action: action,
  };
  return runnerUltimaIdentidadeEnviada;""",
    ),
    (
        "(4) D4a: o JS decide que ha erro pendente (sem ler o servidor)",
        "app/static/app.js",
        """function runnerEstadoDeReparo(item) {
  if (!item) return "nenhum";
  var estado = String(item.repair_state || "");
  if (estado === "pendente" || estado === "resolvido") return estado;
  return "nenhum";
}""",
        """function runnerEstadoDeReparo(item) {
  if (!item) return "nenhum";
  return "pendente";
}""",
    ),
    (
        "(5) D4b: o reparo reusa a `submission_id` da tentativa comum",
        "app/static/app.js",
        """  await runnerEnviarResposta(resposta, "texto", null, true, runnerNovoEnvioId());""",
        """  await runnerEnviarResposta(
    resposta, "texto", null, true,
    runnerUltimaIdentidadeEnviada || runnerNovoEnvioId()
  );""",
    ),
    (
        "(6) D3: o runner deixa de renderizar o 'o que falta'",
        "app/static/app.js",
        """  runnerDesenharDerivado(escada);""",
        """  /* (mutacao de controle negativo) */""",
    ),
    (
        "(7) D5: sem sessao de plano o runner se anuncia como 'percorreu tudo'",
        "app/static/app.js",
        """      /* (D5) SEM sessao de plano: o runner NAO se anuncia como
       * "percorreu tudo" (o aluno nao começou nada) — ele some. */
      painel.classList.add("oculto");""",
        """      var enunSem = $("runner-enunciado");
      if (enunSem) {
        enunSem.textContent = "Você percorreu todos os itens de hoje.";
      }
      var estSem = $("runner-estado");
      if (estSem) estSem.textContent = "Passo concluído";
      painel.classList.remove("oculto");""",
    ),
]


def main() -> int:
    falhas = []
    for nome, arquivo, antigo, novo in MUTACOES:
        with tempfile.TemporaryDirectory(prefix="ctrl-neg-t15r-") as tmp:
            raiz = Path(tmp) / "repo"
            shutil.copytree(
                REPO_ROOT,
                raiz,
                ignore=shutil.ignore_patterns(
                    ".git", "__pycache__", "*.pyc", ".omo/briefs",
                ),
            )
            aplicar(raiz, arquivo, antigo, novo)
            run = subprocess.run(
                [sys.executable, "-m", "pytest", *GATE],
                cwd=str(raiz),
                capture_output=True,
                text=True,
                timeout=900,
            )
            falhou = run.returncode != 0
            print(
                f"{'PASS' if falhou else 'FALHA'} :: {nome} :: "
                f"exit={run.returncode} (o gate tem que FALHAR)",
                flush=True,
            )
            if not falhou:
                falhas.append(nome)
                print(
                    "  >>> o gate PASSOU com a mutacao: o teste nao prova "
                    "esse contrato",
                    flush=True,
                )
    print(f"\n=== controles negativos (reparo): {len(MUTACOES) - len(falhas)}/{len(MUTACOES)} ok ===")
    if falhas:
        print("FALHAS: " + ", ".join(falhas))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
