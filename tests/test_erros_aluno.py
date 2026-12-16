"""Todo 22 (GAP-11): NENHUM erro do servidor chega CRU (ou SEM ACENTO)
ao aluno.

O gate tem DUAS metades, e as duas sao EXECUTADAS (nao literais
copiadas):

1. A INVENTARIO: um leitor ESTATICO (AST) de `app/*.py` extrai TODAS
   as mensagens que o backend pode devolver no `detail` do FastAPI:
   - `HTTPException(detail=<str>)`;
   - `detail={"reason": ..., "message": <str>}` (a `message` e o que o
     aluno ve);
   - os helpers `_nao_encontrado`/`_conflito`/`_recusa_422`;
   - `ScoringDomainError`/`PlanDomainError` (o `str(exc)` vira a
     `message` do 422/409);
   - os VALIDADORES do Pydantic (o `msg` do 422 sai como "Value error,
     <texto>").

2. O TRADUTOR: o MESMO `textoDoDetalhe` do `app/static/app.js`,
   carregado em `node` (o arquivo real, nao uma replica). O teste
   exige que NENHUMA mensagem do inventario volte CRUA (a traducao
   mudou o texto) e que NENHUMA mensagem do backend seja SEM ACENTO.

O gate MORDE: `test_gate_morde_quando_a_mutacao_roda` refaz as duas
metades numa COPIA TEMPORARIA do repo com o backend mutado e prova
que o gate reprova.
"""

import ast
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_DIR = REPO_ROOT / "app"
STATIC_DIR = APP_DIR / "static"

# Os arquivos que levantam `HTTPException` (o `detail` do FastAPI).
ARQUIVOS_HTTP = ["learning.py", "auth.py", "stt.py", "tts.py", "tutor.py"]
# Os arquivos que levantam o erro de DOMINIO (vira a `message` do 422).
ORIGEM_DOMINIO = ["scoring.py", "plan.py"]
HELPERS = {"_nao_encontrado", "_conflito", "_recusa_422"}
EXC_DOMINIO = {"ScoringDomainError", "PlanDomainError"}

# As mensagens do backend que JA eram pt-BR natural (o mapa so as
# repassa): nao ha o que traduzir nelas.
PT_BR_NATURAL = {
    "Para começar agora, escolha um tema, um cenário guiado ou uma unidade.",
    "Escreva ou grave uma mensagem antes de enviar.",
}

# O ESCOPO DE EDICAO do backend no todo 22: `app/learning.py`,
# `app/auth.py`, `app/stt.py` e `app/tts.py`. O `app/tutor.py`,
# `app/scoring.py` e `app/plan.py` NAO podem ser editados (MUST NOT do
# briefing) — as mensagens deles sao traduzidas NO MAPA do frontend (o
# aluno nunca ve o texto cru), mas o texto no backend continua sem
# acento. Isso e DECLARADO, nao escondido.
ARQUIVOS_COM_ACENTO_OBRIGATORIO = {
    "app/learning.py",
    "app/auth.py",
    "app/stt.py",
    "app/tts.py",
}


# ---------------------------------------------------------------------------
# 1. A INVENTARIO (leitura estatica do backend)
# ---------------------------------------------------------------------------


def _constantes(raiz: Path) -> dict:
    """As constantes de modulo (para os templates com interpolacao)."""
    out = {}
    for nome in ARQUIVOS_HTTP:
        caminho = raiz / "app" / nome
        if not caminho.is_file():
            continue
        arvore = ast.parse(caminho.read_text(encoding="utf-8"))
        for node in arvore.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                alvo = node.targets[0]
                if isinstance(alvo, ast.Name):
                    try:
                        out[alvo.id] = ast.literal_eval(node.value)
                    except Exception:
                        pass
    return out


_AMOSTRA_FIXA = {
    "item_id": "A1-U1-s1",
    "escolhido": "A2-U1",
    "exc": "detalhe",
    "kind": "verificada",
    "estado": "erro",
    "item_type": "desconhecido",
    "lang": "xx",
    "idioma": "português",
}


def _amostra(chave: str, constantes: dict) -> str:
    valor = constantes.get(chave)
    if valor is None:
        return _AMOSTRA_FIXA.get(chave, "?" + chave + "?")
    if isinstance(valor, (tuple, list)):
        return "(" + ", ".join(repr(str(x)) for x in valor) + ")"
    return str(valor)


def _texto_de(node, constantes: dict):
    """(template, tem_interpolacao) ou None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, False
    if isinstance(node, ast.JoinedStr):
        partes = []
        interpo = False
        for valor in node.values:
            if isinstance(valor, ast.Constant) and isinstance(valor.value, str):
                partes.append(valor.value)
                continue
            interpo = True
            expr = ast.unparse(valor)
            nome = expr.strip("{}").split("!")[0].split(".")[-1]
            if getattr(valor, "conversion", -1) == 114:
                # o `!r` do Python: o valor vai entre aspas simples.
                amostra = _amostra(nome, constantes)
                if not amostra.startswith("'"):
                    amostra = "'" + amostra.strip("'") + "'"
                partes.append(amostra)
                continue
            partes.append("{" + nome + "}")
        return "".join(partes), interpo
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        esq = _texto_de(node.left, constantes)
        dir = _texto_de(node.right, constantes)
        if esq and dir:
            return esq[0] + dir[0], esq[1] or dir[1]
    return None


def _exemplo(template: str, constantes: dict) -> str:
    saida = template
    for chave in constantes:
        saida = saida.replace("{" + chave + "}", _amostra(chave, constantes))
    for chave, valor in _AMOSTRA_FIXA.items():
        saida = saida.replace("{" + chave + "}", valor)
    return saida


def inventario_do_backend(raiz: Path) -> list:
    """TODAS as mensagens que o backend pode devolver no `detail`.

    Cada item: {arquivo, linha, template, exemplo}.
    """
    constantes = _constantes(raiz)
    itens = []

    def add(arquivo, linha, template):
        itens.append({
            "arquivo": arquivo,
            "linha": linha,
            "template": template,
            "exemplo": _exemplo(template, constantes),
        })

    for nome in ARQUIVOS_HTTP:
        caminho = raiz / "app" / nome
        if not caminho.is_file():
            continue
        arvore = ast.parse(caminho.read_text(encoding="utf-8"))
        for node in ast.walk(arvore):
            if isinstance(node, ast.Call):
                funcao = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if funcao == "HTTPException":
                    for kw in node.keywords:
                        if kw.arg != "detail":
                            continue
                        valor = kw.value
                        if isinstance(valor, ast.Dict):
                            for chave, item in zip(valor.keys, valor.values):
                                if (isinstance(chave, ast.Constant)
                                        and chave.value == "message"):
                                    texto = _texto_de(item, constantes)
                                    if texto:
                                        add(f"app/{nome}", node.lineno, texto[0])
                            continue
                        texto = _texto_de(valor, constantes)
                        if texto:
                            add(f"app/{nome}", node.lineno, texto[0])
                elif funcao in HELPERS:
                    args = node.args
                    candidato = None
                    if funcao == "_nao_encontrado":
                        candidato = args[0] if args else None
                    elif len(args) > 1:
                        candidato = args[1]
                    if candidato is not None:
                        texto = _texto_de(candidato, constantes)
                        if texto:
                            add(f"app/{nome}", node.lineno, texto[0])
            if isinstance(node, ast.Dict):
                for chave, item in zip(node.keys, node.values):
                    if isinstance(chave, ast.Constant) and chave.value == "message":
                        texto = _texto_de(item, constantes)
                        if texto:
                            add(f"app/{nome}", node.lineno, texto[0])

    # O default do `_nao_encontrado`.
    caminho = raiz / "app" / "learning.py"
    if caminho.is_file():
        arvore = ast.parse(caminho.read_text(encoding="utf-8"))
        for node in ast.walk(arvore):
            if (isinstance(node, ast.FunctionDef)
                    and node.name == "_nao_encontrado"):
                for default in node.args.defaults:
                    texto = _texto_de(default, constantes)
                    if texto:
                        add("app/learning.py", node.lineno, texto[0])

    # As mensagens de DOMINIO (a `message` do 422/409 do app/learning.py).
    for nome in ORIGEM_DOMINIO:
        caminho = raiz / "app" / nome
        if not caminho.is_file():
            continue
        arvore = ast.parse(caminho.read_text(encoding="utf-8"))
        for node in ast.walk(arvore):
            if isinstance(node, ast.Call):
                funcao = getattr(node.func, "id", None)
                if funcao in EXC_DOMINIO and node.args:
                    texto = _texto_de(node.args[0], constantes)
                    if texto:
                        add(f"app/{nome}", node.lineno, texto[0])

    # Os VALIDADORES do Pydantic (o `msg` do 422 sai como "Value error, ...").
    for nome in ARQUIVOS_HTTP:
        caminho = raiz / "app" / nome
        if not caminho.is_file():
            continue
        arvore = ast.parse(caminho.read_text(encoding="utf-8"))
        for node in ast.walk(arvore):
            if (isinstance(node, ast.Call)
                    and getattr(node.func, "id", None) == "ValueError"
                    and node.args):
                texto = _texto_de(node.args[0], constantes)
                if texto:
                    add(f"app/{nome}", node.lineno, "Value error, " + texto[0])

    # Dedup por (arquivo, template).
    vistos = set()
    saida = []
    for item in sorted(itens, key=lambda x: (x["arquivo"], x["linha"], x["template"])):
        chave = (item["arquivo"], item["template"])
        if chave in vistos:
            continue
        vistos.add(chave)
        saida.append(item)
    return saida


# ---------------------------------------------------------------------------
# 2. O TRADUTOR (o `app/static/app.js` real, rodado em node)
# ---------------------------------------------------------------------------

_SCRIPT_NODE = """
const m = require(process.argv[1]);
const fs = require("fs");
const itens = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const saida = [];
for (const item of itens) {
  const texto = m.textoDoDetalhe(item.exemplo);
  saida.push({
    arquivo: item.arquivo,
    linha: item.linha,
    original: item.exemplo,
    traduzido: texto,
    cru: texto === item.exemplo,
  });
}
process.stdout.write(JSON.stringify(saida));
"""


def traduz_no_node(raiz: Path, itens: list) -> list:
    """Roda o `textoDoDetalhe` do app.js REAL sobre o inventario."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = raiz / "app" / "static" / "app.js"
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8") as tmp:
        json.dump(itens, tmp, ensure_ascii=False)
        caminho = tmp.name
    try:
        run = subprocess.run(
            [node, "-e", _SCRIPT_NODE, str(app_js), caminho],
            capture_output=True, text=True, timeout=120,
        )
    finally:
        Path(caminho).unlink(missing_ok=True)
    assert run.returncode == 0, run.stderr + run.stdout
    return json.loads(run.stdout)


def _tem_acento(texto: str) -> bool:
    return any(0xC0 <= ord(c) <= 0x24F for c in texto)


# ---------------------------------------------------------------------------
# OS GATES
# ---------------------------------------------------------------------------


def test_nenhum_detail_do_backend_chega_cru_ao_aluno():
    """(a) NENHUMA mensagem do backend volta CRUA do `textoDoDetalhe`.

    A lista vem do CODIGO REAL (`app/*.py`, leitura AST) e o tradutor e
    o `app/static/app.js` REAL (rodado em node).
    """
    itens = inventario_do_backend(REPO_ROOT)
    assert len(itens) >= 60, (
        "a inventario do backend ficou pequena demais ("
        f"{len(itens)} mensagens) - o gate parou de ver o codigo real")
    traduzidos = traduz_no_node(REPO_ROOT, itens)
    crus = [t for t in traduzidos if t["cru"] and t["original"] not in PT_BR_NATURAL]
    assert not crus, (
        "estas mensagens do backend chegam CRUAS ao aluno:\n"
        + "\n".join(f"  {c['arquivo']}:{c['linha']}  {c['original']!r}"
                    for c in crus))


def test_nenhum_detail_do_escopo_do_backend_e_sem_acento():
    """(b) NENHUMA mensagem do backend do ESCOPO do todo 22 e SEM ACENTO.

    Este e o aceite (2) do briefing: o `detail` que o aluno le tem que
    estar em pt-BR acentuado.

    O escopo e `app/learning.py`, `app/auth.py`, `app/stt.py` e
    `app/tts.py` (os 4 arquivos que o briefing autoriza a acentuar).
    `app/tutor.py`, `app/scoring.py` e `app/plan.py` estao no MUST NOT:
    as mensagens deles sao traduzidas NO MAPA do frontend (o aluno nunca
    ve o texto cru), mas o texto no backend continua sem acento — e
    isso e DECLARADO em `test_as_mensagens_fora_do_escopo_ficam_declaradas`.
    """
    itens = inventario_do_backend(REPO_ROOT)
    sem_acento = [i for i in itens
                  if i["arquivo"] in ARQUIVOS_COM_ACENTO_OBRIGATORIO
                  and not _tem_acento(i["exemplo"])]
    assert not sem_acento, (
        "estas mensagens do backend ainda estao SEM ACENTO:\n"
        + "\n".join(f"  {i['arquivo']}:{i['linha']}  {i['exemplo']!r}"
                    for i in sem_acento))


def test_as_mensagens_fora_do_escopo_ficam_declaradas():
    """(c) As mensagens FORA do escopo de edicao (MUST NOT) sao
    CONHECIDAS e estao todas traduzidas no mapa do frontend.

    O gate nao esconde o debito: ele mede e declara. Se um dia o
    `app/tutor.py` (ou o `app/scoring.py`/`app/plan.py`) for liberado
    para edicao, este teste passa a exigir o acento tambem la.
    """
    itens = inventario_do_backend(REPO_ROOT)
    fora = [i for i in itens
            if i["arquivo"] not in ARQUIVOS_COM_ACENTO_OBRIGATORIO
            and not _tem_acento(i["exemplo"])]
    # O conjunto e ESTAVEL e declarado: se mudar, o teste falha (e a
    # evidencia precisa ser atualizada).
    esperados = {
        "app/scoring.py",
        "app/plan.py",
        "app/tutor.py",
    }
    assert {i["arquivo"] for i in fora} <= esperados, (
        "uma mensagem sem acento saiu do conjunto declarado: "
        f"{sorted({i['arquivo'] for i in fora} - esperados)}")
    # E elas NAO chegam cruas ao aluno (o mapa as traduz).
    traduzidos = traduz_no_node(REPO_ROOT, fora)
    crus = [t for t in traduzidos
            if t["cru"] and t["original"] not in PT_BR_NATURAL]
    assert not crus, (
        "uma mensagem fora do escopo de edicao chega CRUA ao aluno:\n"
        + "\n".join(f"  {c['arquivo']}:{c['linha']}  {c['original']!r}"
                    for c in crus))


def test_o_mapa_do_frontend_cobre_o_backend_por_construcao():
    """(d) O mapa tem chave para TODA mensagem do backend (a contagem
    e medida, nao declarada)."""
    itens = inventario_do_backend(REPO_ROOT)
    traduzidos = traduz_no_node(REPO_ROOT, itens)
    com_chave = [t for t in traduzidos if not t["cru"]]
    sem_chave = [t for t in traduzidos
                 if t["cru"] and t["original"] not in PT_BR_NATURAL]
    identicas = [t for t in traduzidos
                 if t["cru"] and t["original"] in PT_BR_NATURAL]
    assert len(com_chave) + len(sem_chave) + len(identicas) == len(itens)
    assert not sem_chave
    # As mensagens que o mapa REPASSA sem mudar sao exatamente as
    # declaradas (a contagem e medida).
    assert {t["original"] for t in identicas} == PT_BR_NATURAL


def test_o_detail_do_fastapi_em_ingles_continua_legivel():
    """(d) O `detail` do FastAPI (422) em INGLES continua legivel — a
    traducao nao come o detalhe tecnico (o teste do todo 13 fixa o
    texto)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    lista422 = [{"type": "less_than_equal", "loc": ["body", "grade"],
                 "msg": "Input should be less than or equal to 5", "input": 99}]
    script = (
        "const m = require(process.argv[1]);"
        "const lista = JSON.parse(process.argv[2]);"
        "process.stdout.write(String(m.textoDoDetalhe(lista)));"
    )
    run = subprocess.run(
        [node, "-e", script, app_js, json.dumps(lista422)],
        capture_output=True, text=True, timeout=60,
    )
    assert run.returncode == 0, run.stderr + run.stdout
    assert "Input should be less than or equal to 5" in run.stdout
    assert "grade" in run.stdout


# ---------------------------------------------------------------------------
# A PROVA DE MORDIDA
# ---------------------------------------------------------------------------


def _copia_do_repo(destino: Path) -> Path:
    """Uma copia do repo (so o que o gate le) para a mutacao."""
    (destino / "app" / "static").mkdir(parents=True, exist_ok=True)
    for nome in ARQUIVOS_HTTP + ORIGEM_DOMINIO:
        origem = APP_DIR / nome
        if origem.is_file():
            shutil.copy2(origem, destino / "app" / nome)
    shutil.copy2(STATIC_DIR / "app.js", destino / "app" / "static" / "app.js")
    return destino


def test_gate_morde_quando_a_mutacao_roda(tmp_path):
    """O gate MORDE: com o backend mutado, o gate REPROVA.

    Tres mutacoes, cada uma medida:
    (M1) o backend volta a emitir "Nao encontrado" (sem acento) — o
         gate de ACENTO reprova (o detalhe sem acento nao pode voltar);
    (M2) uma chave do mapa do frontend e removida — o gate de
         TRADUCAO reprova (a mensagem volta crua);
    (M3) uma mensagem INTEIRA sai do mapa — o gate de TRADUCAO reprova.
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")

    # --- (M1) o backend sem acento ---
    raiz_m1 = _copia_do_repo(tmp_path / "m1")
    caminho = raiz_m1 / "app" / "learning.py"
    texto = caminho.read_text(encoding="utf-8")
    assert 'detail="Não encontrado"' in texto
    caminho.write_text(
        texto.replace('detail="Não encontrado"', 'detail="Nao encontrado"'),
        encoding="utf-8")
    itens_m1 = inventario_do_backend(raiz_m1)
    sem_acento = [i for i in itens_m1
                  if i["arquivo"] in ARQUIVOS_COM_ACENTO_OBRIGATORIO
                  and not _tem_acento(i["exemplo"])]
    assert sem_acento, (
        "a mutacao (M1) nao produziu nenhum detail sem acento no escopo "
        "-> o gate de acento nao morde")

    # --- (M2) uma chave do mapa removida ---
    raiz_m2 = _copia_do_repo(tmp_path / "m2")
    caminho = raiz_m2 / "app" / "static" / "app.js"
    texto = caminho.read_text(encoding="utf-8")
    alvo = '  "não encontrado": "Não encontramos o que você pediu.",\n'
    assert alvo in texto
    caminho.write_text(texto.replace(alvo, ""), encoding="utf-8")
    itens_m2 = inventario_do_backend(raiz_m2)
    traduzidos_m2 = traduz_no_node(raiz_m2, itens_m2)
    crus_m2 = [t for t in traduzidos_m2
               if t["cru"] and t["original"] not in PT_BR_NATURAL]
    assert crus_m2, (
        "a mutacao (M2) nao produziu nenhum detail cru -> o gate de "
        "traducao nao morde")

    # --- (M3) uma mensagem INTEIRA sai do mapa (as duas variantes) ---
    raiz_m3 = _copia_do_repo(tmp_path / "m3")
    caminho = raiz_m3 / "app" / "static" / "app.js"
    texto = caminho.read_text(encoding="utf-8")
    for linha in ('  "não encontrado": "Não encontramos o que você pediu.",\n',
                  '  "nao encontrado": "Não encontramos o que você pediu.",\n'):
        assert linha in texto, linha
        texto = texto.replace(linha, "")
    caminho.write_text(texto, encoding="utf-8")
    itens_m3 = inventario_do_backend(raiz_m3)
    traduzidos_m3 = traduz_no_node(raiz_m3, itens_m3)
    crus_m3 = [t for t in traduzidos_m3
               if t["cru"] and t["original"] not in PT_BR_NATURAL]
    assert crus_m3, (
        "a mutacao (M3) nao produziu nenhum detail cru -> o gate de "
        "traducao nao morde")


def test_o_frontend_ainda_traduz_o_401_do_fastapi():
    """(e) O `detail` do FastAPI em ingles ("Not authenticated") continua
    traduzido (o teste do todo 17/22)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    app_js = str(STATIC_DIR / "app.js")
    script = (
        "const m = require(process.argv[1]);"
        "process.stdout.write(String(m.textoDoDetalhe('Not authenticated')));"
    )
    run = subprocess.run([node, "-e", script, app_js],
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "Você precisa entrar" in run.stdout
    assert "Not authenticated" not in run.stdout


def test_o_node_roda_o_app_js():
    """(f) `node --check` passa (o app.js continua sintaticamente valido)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    run = subprocess.run([node, "--check", str(STATIC_DIR / "app.js")],
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr + run.stdout
