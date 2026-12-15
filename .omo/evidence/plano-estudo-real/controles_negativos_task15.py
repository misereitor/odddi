#!/usr/bin/env python3
"""Os CONTROLES NEGATIVOS do todo 15 (mutacoes em COPIAS TEMPORARIAS).

Cada mutacao e aplicada numa COPIA do repo em `/tmp` (o branch NUNCA e
tocado) e o gate (`pytest -k "conversa or sessao"`) tem que FALHAR: um
controle negativo que passa = o teste nao prova o que deveria provar.

Mutacoes:
  (a) trocar `attempts/v2` pelo `vocab/review` no item SRS
  (b) remover o `session_id` do payload do SRS
  (c) mostrar a frase-modelo no `s4`
  (d) remover o `repair: true` da acao "Tentar de novo"
  (e) deixar o botao "Marcar unidade como concluida" no HTML
  (f) mandar `kind`/`evidence_state` no payload de `attempts/v2`
  (g) remover `client_turn_id`/`session_id` do `POST /api/stt`

Uso:
    python3 .omo/evidence/plano-estudo-real/controles_negativos_task15.py
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
GATE = ["-q", "tests/test_frontend.py", "-k", "conversa or sessao"]


def aplicar(raiz: Path, nome_arquivo: str, antigo: str, novo: str) -> bool:
    """Aplica a mutacao na COPIA. Devolve `True` se ela teve efeito."""
    caminho = raiz / nome_arquivo
    if not caminho.exists():
        raise AssertionError(f"arquivo ausente na copia: {nome_arquivo}")
    texto = caminho.read_text(encoding="utf-8")
    if antigo not in texto:
        raise AssertionError(f"mutacao sem alvo em {nome_arquivo}: {antigo[:60]!r}")
    caminho.write_text(texto.replace(antigo, novo, 1), encoding="utf-8")
    return True


MUTACOES = [
    (
        "(a) SRS do plano usa o attempts/v2 (sem branch proprio)",
        "app/static/app.js",
        'if (runnerPassoDoItem(item) === "srs") {',
        'if (false) {',
    ),
    (
        "(b) o payload do SRS perde o `session_id`",
        "app/static/app.js",
        """    opportunity_id: item && item.opportunity_id !== undefined && item.opportunity_id !== null
      ? Number(item.opportunity_id) : null,
    session_id: runnerSessaoId,
  };""",
        """    opportunity_id: item && item.opportunity_id !== undefined && item.opportunity_id !== null
      ? Number(item.opportunity_id) : null,
  };""",
    ),
    (
        "(c) a frase-modelo aparece no `s4`",
        "app/static/app.js",
        """function runnerModeloDeApoio(item) {
  if (!item) return null;
  if (runnerPassoDoItem(item) !== "s3") return null;""",
        """function runnerModeloDeApoio(item) {
  if (!item) return null;""",
    ),
    (
        "(d) a acao 'Tentar de novo' perde o `repair: true`",
        "app/static/app.js",
        'await runnerEnviarResposta(resposta, "texto", null, true, runnerNovoTurnoId());',
        'await runnerEnviarResposta(resposta, "texto", null, false, runnerNovoTurnoId());',
    ),
    (
        "(e) o botao 'Marcar unidade como concluida' volta ao HTML",
        "app/static/conversa.html",
        '<button type="button" id="btn-encerrar-sessao" class="secundario">Encerrar sessão</button>',
        '<button type="button" id="btn-concluir-unidade" class="oculto">Marcar unidade como concluída</button>\n'
        '      <button type="button" id="btn-encerrar-sessao" class="secundario">Encerrar sessão</button>',
    ),
    (
        "(f) o payload de `attempts/v2` manda `kind`/`evidence_state`",
        "app/static/app.js",
        """    action: acao,
  };""",
        """    action: acao,
    kind: "closed_item",
    evidence_state: "verificada",
  };""",
    ),
    (
        "(g) o `POST /api/stt` perde o `client_turn_id`/`session_id`",
        "app/static/app.js",
        """  if (extras && extras.client_turn_id) {
    caminho += "&client_turn_id=" + encodeURIComponent(String(extras.client_turn_id));
  }
  if (extras && extras.session_id) {
    caminho += "&session_id=" + encodeURIComponent(String(extras.session_id));
  }""",
        """  /* (mutacao de controle negativo) */""",
    ),
]


def main() -> int:
    falhas = []
    for nome, arquivo, antigo, novo in MUTACOES:
        with tempfile.TemporaryDirectory(prefix="ctrl-neg-t15-") as tmp:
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
                timeout=600,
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
    print(f"\n=== controles negativos: {len(MUTACOES) - len(falhas)}/{len(MUTACOES)} ok ===")
    if falhas:
        print("FALHAS: " + ", ".join(falhas))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
