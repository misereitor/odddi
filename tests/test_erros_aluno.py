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

RODADA 2 (extensao de escopo autorizada pelo root): o `app/tutor.py`
entrou no escopo de acento (as 3 literais de `detail="..."` de linha
unica). Os DOIS lados do debito sao medidos SEPARADAMENTE:

  (a) ACENTO — o aceite (2) do briefing, na forma do grep, medido em
      TODO o `app/`: `test_nenhum_detail_de_linha_unica_do_app_e_sem_acento`.
      As 2 literais que casam com o grep e que NAO tem palavra natural
      a acentuar sao DECLARADAS (`DETALHE_SEM_PALAVRA_ACENTUAVEL`) — o
      texto delas e pt-BR correto sem acento e o resto sao
      identificadores, que nao se acentuam.
  (b) TRADUCAO — as 28 mensagens sem acento que a autorizacao NAO
      alcancou (`app/tutor.py`, `app/scoring.py`, `app/plan.py`) sao
      traduzidas NO MAPA do frontend (o aluno nunca ve o texto cru) e
      isso e medido e DECLARADO em
      `test_as_mensagens_fora_do_escopo_ficam_declaradas`.
"""

import ast
import json
import re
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
#
# RODADA 3: a mensagem "Escreva ou grave uma mensagem antes de enviar."
# saiu daqui — o backend passou a emitir "Escreva ou grave uma mensagem
# antes de enviá-la." (com acento legitimo) e o MAPA traduz esse texto
# novo para a frase sem acento. Portanto ela NAO e mais "identica" ao
# texto do backend: o mapa a TRADUZ (e o aluno ve a frase natural).
PT_BR_NATURAL = {
    "Para começar agora, escolha um tema, um cenário guiado ou uma unidade.",
}

# O ESCOPO DE EDICAO do backend no todo 22: `app/learning.py`,
# `app/auth.py`, `app/stt.py` e `app/tts.py` — os 4 arquivos em que o
# briefing autorizou acentuar TUDO.
#
# O `app/scoring.py` e o `app/plan.py` NAO podem ser editados (MUST NOT
# do briefing) — as mensagens deles sao traduzidas NO MAPA do frontend
# (o aluno nunca ve o texto cru), mas o texto no backend continua sem
# acento. Isso e DECLARADO, nao escondido.
#
# O `app/tutor.py` ENTROU no escopo pela AUTORIZACAO do root (extensao
# de escopo herdada do precedente do todo 19): as 3 literais de
# `detail="..."` de LINHA UNICA daquele arquivo foram acertadas. O
# RESTO do `app/tutor.py` (os validadores do Pydantic e a mensagem
# composta da tutora) continua MUST NOT — por isso `app/tutor.py` NAO
# entra no conjunto abaixo (que e medido pelo INVENTARIO, o qual
# enxerga as 5 portas de erro). O acento das 3 literais autorizadas e
# medido pelo gate do ACEITE (2), que varre TODO o `app/`:
# `test_nenhum_detail_de_linha_unica_do_app_e_sem_acento`.
ARQUIVOS_COM_ACENTO_OBRIGATORIO = {
    "app/learning.py",
    "app/auth.py",
    "app/stt.py",
    "app/tts.py",
}

# Os arquivos cujas mensagens sem acento ficam TRADUZIDAS NO MAPA (o
# aluno nunca ve o texto cru) e sao DECLARADAS como tal: `app/tutor.py`
# (as 9 mensagens que a autorizacao NAO alcancou) + `app/scoring.py` +
# `app/plan.py`.
ARQUIVOS_TRADUZIDOS_NO_MAPA = {
    "app/tutor.py",
    "app/scoring.py",
    "app/plan.py",
}

# A FORMA REAL do aceite (2) do briefing:
#   grep -rnP 'detail="(?![^"]*[\x{00C0}-\x{024F}])[^"]*"' app/*.py
# ou seja: TODO `detail="..."` (de LINHA UNICA) de TODO o `app/` tem que
# conter ALGUM caractere acentuado. Este e o gate do ACEITE.
#
# O `ARQUIVOS_COM_ACENTO_OBRIGATORIO` acima e o gate do ESCOPO (o
# escopo ampliado: `app/learning.py`, `app/auth.py`, `app/stt.py` e
# `app/tts.py`, medidos pelo INVENTARIO, que enxerga as 5 portas de
# erro).
_DETAIL_LINHA_UNICA = re.compile(r'detail="([^"]*)"')

# As literais de `detail="..."` que casam com o aceite (2) e que NAO tem
# PALAVRA NATURAL a acentuar — o texto delas seria pt-BR CORRETO sem
# acento, e as "palavras" que sobram sao IDENTIFICADORES (que nao se
# acentuam). Acentua-las exigiria inventar palavra ou deturpar o
# identificador.
#
# RODADA 3: as 2 literais que ficavam DECLARADAS aqui foram REESCRITAS
# pelo root em pt-BR natural, com acento LEGITIMO (nao forcado):
#
#   app/tutor.py:1472
#     ANTES  "Informe meta_dia_min (minutos por dia) ou study_time_min."
#     DEPOIS "Informe a meta diária em minutos (meta_dia_min) ou o tempo
#             de estudo (study_time_min)."
#   app/tutor.py:2060
#     ANTES  "Escreva ou grave uma mensagem antes de enviar."
#     DEPOIS "Escreva ou grave uma mensagem antes de enviá-la."
#
# MEDIDO (o grep do aceite (2) depois da reescrita): **0** em TODO o
# `app/` — nenhuma literal fica de fora do alcance do gate.
#
# O conjunto declarado fica VAZIO de proposito: nao ha mais nenhuma
# literal de `detail="..."` sem palavra acentuavel. O gate CONTINUA
# mordendo — qualquer literal NOVA sem palavra acentuavel (ou a volta
# de uma das 2 antigas) REPROVA, porque o conjunto declarado e
#compared com o conjunto medido (vazio == vazio so passa enquanto o
# `app/` inteiro tem acento).
DETALHE_SEM_PALAVRA_ACENTUAVEL: set = set()

# As 2 literais que a RODADA 3 reescreveu. O gate mede que elas
# existem, no texto NOVO, e que cada uma tem PALAVRA acentuavel (o
# acento e legitimo — nao e um acento forcado em identificador) e que
# os IDENTIFICADORES do campo continuam intactos (o contrato do
# `meta_dia_min`/`study_time_min` nao muda).
DETALHES_REESCRITAS_COM_ACENTO = {
    "Informe a meta diária em minutos (meta_dia_min) ou o tempo de estudo (study_time_min).": (
        "meta_dia_min", "study_time_min"),
    "Escreva ou grave uma mensagem antes de enviá-la.": (),
}


def _detalhe_de_linha_unica(app_dir: Path) -> list:
    """TODOS os `detail="..."` de LINHA UNICA do `app/` (o aceite (2)).

    Cada item: {arquivo, linha, texto}.
    """
    achados = []
    for caminho in sorted(app_dir.glob("*.py")):
        for numero, linha in enumerate(
                caminho.read_text(encoding="utf-8").splitlines(), 1):
            for encontrado in _DETAIL_LINHA_UNICA.finditer(linha):
                achados.append({
                    "arquivo": f"app/{caminho.name}",
                    "linha": numero,
                    "texto": encontrado.group(1),
                })
    return achados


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


def test_nenhum_detail_de_linha_unica_do_app_e_sem_acento():
    """(b) O ACEITE (2): NENHUM `detail="..."` de linha unica de TODO o
    `app/` e SEM ACENTO.

    Este e o aceite literal do briefing:

      $ grep -rnP 'detail="(?![^"]*[\\x{00C0}-\\x{024F}])[^"]*"' app/*.py
      -> 0

    O gate le o `app/*.py` REAL (a MESMA forma do grep) e exige **0**
    pendencias ACENTUAVEIS em TODO o `app/` — nao so no escopo.

    RODADA 3: as 2 literais que ainda casavam com o grep foram
    REESCRITAS pelo root em pt-BR natural, com acento LEGITIMO (a
    frase original nao tinha NENHUMA palavra acentuavel — medido). O
    conjunto declarado `DETALHE_SEM_PALAVRA_ACENTUAVEL` fica VAZIO: nao
    ha mais nenhuma literal de `detail="..."` sem palavra acentuavel.

    O gate CONTINUA MORDENDO: qualquer literal NOVA sem palavra
    acentuavel REPROVA (ela nao esta no conjunto declarado, que esta
    vazio), e a VOLTA de qualquer das 2 antigas tambem REPROVA (sao
    literais sem acento e nao estao no conjunto declarado). Alem disso,
    as 2 literais REESCRITAS tem que estar no `app/` com o texto NOVO
    (medido, nao declarado) — trocar o texto por outro continua
    reprovando.
    """
    achados = _detalhe_de_linha_unica(APP_DIR)
    # O gate nao pode esvaziar e ainda assim passar (a protecao que
    # segura o "gate decorativo").
    assert len(achados) >= 30, (
        "a leitura dos `detail=` de linha unica ficou pequena demais "
        f"({len(achados)}) — o gate parou de ver o codigo real")
    sem_acento = [a for a in achados if not _tem_acento(a["texto"])]
    # As pendencias que sobram tem que ser EXATAMENTE as declaradas.
    declaradas = [a for a in sem_acento
                  if a["texto"] in DETALHE_SEM_PALAVRA_ACENTUAVEL]
    nao_declaradas = [a for a in sem_acento
                      if a["texto"] not in DETALHE_SEM_PALAVRA_ACENTUAVEL]
    assert not nao_declaradas, (
        "estes `detail=` do backend ainda estao SEM ACENTO:\n"
        + "\n".join(f"  {a['arquivo']}:{a['linha']}  {a['texto']!r}"
                    for a in nao_declaradas))
    # E o conjunto declarado e ESTAVEL (se mudar, a evidencia precisa
    # ser atualizada).
    assert {a["texto"] for a in declaradas} == DETALHE_SEM_PALAVRA_ACENTUAVEL, (
        "o conjunto DECLARADO das literais sem palavra acentuavel mudou "
        f"({sorted({a['texto'] for a in declaradas})}) — a evidencia do "
        "todo 22 precisa ser atualizada")
    # As 2 literais REESCRITAS (rodada 3) tem que estar no `app/` com
    # o texto NOVO e com acento — medido, nao declarado.
    textos = {a["texto"] for a in achados}
    faltando = set(DETALHES_REESCRITAS_COM_ACENTO) - textos
    assert not faltando, (
        "as literais reescritas (rodada 3) sumiram do `app/` ou mudaram "
        f"de texto: {sorted(faltando)}")
    for a in achados:
        if a["texto"] in DETALHES_REESCRITAS_COM_ACENTO:
            assert _tem_acento(a["texto"]), (
                f"a literal reescrita perdeu o acento: {a['texto']!r}")
            # Os IDENTIFICADORES do campo NAO podem ser acentuados (o
            # contrato do campo continua intacto) nem sumir do texto.
            for identificador in DETALHES_REESCRITAS_COM_ACENTO[a["texto"]]:
                assert identificador in a["texto"], (
                    f"a literal reescrita perdeu o identificador "
                    f"{identificador!r}: {a['texto']!r}")
                assert not _tem_acento(identificador), (
                    f"o identificador {identificador!r} foi acentuado — o "
                    "contrato do campo mudou")


def test_nenhum_detail_do_escopo_do_backend_e_sem_acento():
    """(b2) NENHUMA mensagem do backend do ESCOPO do todo 22 e SEM
    ACENTO.

    Este e o mesmo aceite (2), medido pelo INVENTARIO (a leitura AST,
    que enxerga as 5 portas de erro) e restrito ao escopo em que o
    briefing autorizou acentuar TUDO: `app/learning.py`, `app/auth.py`,
    `app/stt.py` e `app/tts.py`.

    O `app/tutor.py` nao entra aqui: a AUTORIZACAO do root alcancou
    SO as 3 literais de `detail="..."` de linha unica, e o resto
    (os validadores do Pydantic e a mensagem composta da tutora)
    continua MUST NOT. O acento das 3 literais autorizadas e medido pelo
    gate do ACEITE (2), que varre TODO o `app/`:
    `test_nenhum_detail_de_linha_unica_do_app_e_sem_acento`.

    As mensagens do `app/scoring.py` e do `app/plan.py` continuam MUST
    NOT: elas sao traduzidas NO MAPA do frontend (o aluno nunca ve o
    texto cru), mas o texto no backend continua sem acento — e isso e
    DECLARADO em `test_as_mensagens_fora_do_escopo_ficam_declaradas`.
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

    O gate nao esconde o debito: ele mede e declara.

    Sao 3 arquivos: `app/tutor.py` (as 9 mensagens que a AUTORIZACAO do
    root NAO alcancou — os validadores do Pydantic e a mensagem
    composta da tutora), `app/scoring.py` (16) e `app/plan.py` (2).
    As mensagens deles sao traduzidas NO MAPA do frontend (o aluno nunca
    ve o texto cru), mas o texto no backend continua sem acento.

    Esta garantia e SEPARADA da do acento (o aceite (2), medido em
    `test_nenhum_detail_de_linha_unica_do_app_e_sem_acento`): acento
    e traducao sao coisas diferentes, e uma pode fechar antes da outra.
    """
    itens = inventario_do_backend(REPO_ROOT)
    fora = [i for i in itens
            if i["arquivo"] in ARQUIVOS_TRADUZIDOS_NO_MAPA
            and not _tem_acento(i["exemplo"])]
    # O conjunto e ESTAVEL e declarado: se mudar, o teste falha (e a
    # evidencia precisa ser atualizada).
    assert {i["arquivo"] for i in fora} == ARQUIVOS_TRADUZIDOS_NO_MAPA, (
        "o conjunto declarado das mensagens fora do escopo mudou: "
        f"{sorted({i['arquivo'] for i in fora})} (esperado "
        f"{sorted(ARQUIVOS_TRADUZIDOS_NO_MAPA)})")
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

    Cinco mutacoes, cada uma medida:
    (M1) o backend volta a emitir "Nao encontrado" (sem acento) — o
         gate de ACENTO reprova (o detalhe sem acento nao pode voltar);
    (M2) uma chave do mapa do frontend e removida — o gate de
         TRADUCAO reprova (a mensagem volta crua);
    (M3) uma mensagem INTEIRA sai do mapa — o gate de TRADUCAO reprova.
    (M4) o "nível" do `app/tutor.py` volta a "nivel" — o gate do
         ACEITE (2) reprova (a pendencia de acento volta).
    (M5) a reescrita da rodada 3 volta a frase SEM acento — o gate do
         ACEITE (2) E o de TRADUCAO reprovam.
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

    # --- (M4) o "nível" do app/tutor.py volta a "nivel" ---
    # O gate do ACEITE (2) e medido na FORMA do grep do briefing
    # (o `detail="..."` de linha unica), e ele varre TODO o `app/`.
    raiz_m4 = _copia_do_repo(tmp_path / "m4")
    caminho = raiz_m4 / "app" / "tutor.py"
    texto = caminho.read_text(encoding="utf-8")
    acento = ('detail="Informe nível (faixa de trabalho) ou '
               'meta_dia_min (meta do dia).",')
    sem_acento = ('detail="Informe nivel (faixa de trabalho) ou '
                  'meta_dia_min (meta do dia).",')
    assert acento in texto
    caminho.write_text(texto.replace(acento, sem_acento), encoding="utf-8")
    achados_m4 = _detalhe_de_linha_unica(raiz_m4 / "app")
    pendentes_m4 = [a for a in achados_m4
                     if not _tem_acento(a["texto"])
                     and a["texto"] not in DETALHE_SEM_PALAVRA_ACENTUAVEL]
    assert pendentes_m4, (
        "a mutacao (M4) nao produziu nenhuma pendencia de acento no "
        "aceite (2) -> o gate do aceite nao morde")

    # --- (M5) a reescrita da rodada 3 volta a frase SEM acento ---
    # O gate do ACEITE (2) na rodada 3 ficou com o conjunto declarado
    # VAZIO: a prova de que ele ainda morde e o gate REPROVAR quando
    # uma das 2 literais REESCRITAS volta ao texto sem acento.
    raiz_m5 = _copia_do_repo(tmp_path / "m5")
    caminho = raiz_m5 / "app" / "tutor.py"
    texto = caminho.read_text(encoding="utf-8")
    com_acento = ('detail="Escreva ou grave uma mensagem antes de '
                  'enviá-la."')
    sem_acento = ('detail="Escreva ou grave uma mensagem antes de '
                  'enviar."')
    assert com_acento in texto
    caminho.write_text(texto.replace(com_acento, sem_acento), encoding="utf-8")
    achados_m5 = _detalhe_de_linha_unica(raiz_m5 / "app")
    pendentes_m5 = [a for a in achados_m5
                    if not _tem_acento(a["texto"])
                    and a["texto"] not in DETALHE_SEM_PALAVRA_ACENTUAVEL]
    assert pendentes_m5, (
        "a mutacao (M5) nao produziu nenhuma pendencia de acento no "
        "aceite (2) -> o gate do aceite nao morde")
    # E o gate de TRADUCAO tambem morde: a mensagem volta crua (a
    # chave do mapa e do texto NOVO, entao o texto antigo nao casa).
    itens_m5 = inventario_do_backend(raiz_m5)
    traduzidos_m5 = traduz_no_node(raiz_m5, itens_m5)
    crus_m5 = [t for t in traduzidos_m5
               if t["cru"] and t["original"] not in PT_BR_NATURAL]
    assert crus_m5, (
        "a mutacao (M5) nao produziu nenhum detail cru -> o gate de "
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
