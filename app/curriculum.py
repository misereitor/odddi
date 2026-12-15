"""Loader único do currículo e escada de 4 passos por unidade (todo 2).

ÚNICA porta de entrada para `app/curriculum.json`. Nenhum outro módulo
lê o JSON diretamente: o motor do plano (todo 4/7), o prompt do tutor
(todo 10), o seeding do SRS (todo 11) e o placement passam por aqui.

Determinismo: nada de aleatoriedade, nada de relógio, nada de `set` não
ordenado. A ordem dos itens vem da ordem curada do JSON e de ordenações
explícitas por `en`. Duas chamadas — no mesmo processo ou em processos
diferentes — devolvem o mesmo resultado.

Contratos que este módulo fixa:

- `step_id` gravado é SEMPRE o COMPLETO (`<unit_id>-s<n>`, ex.:
  `A1-U1-s4`); `s1`..`s4` soltos são rótulos do TIPO de passo.
- volume fixo por passo: `s1` = 3 `verificada`, `s2` = 2 `verificada`,
  `s3` = 1 `praticada`, `s4` = 1 `praticada`; a tarefa `new` carrega
  `s1`+`s2`+`s3` = 6 itens (5 `verificada` + 1 `praticada`) e o `s4`
  NÃO entra nela (chega como `repeat` em dia posterior — todo 4 (d3)).
- `answer_key`/`keywords`/`expected_word` são montados aqui, mas NUNCA
  podem ser expostas em `plan/current`/`plan/today` (regra 19): use
  `public_steps()`/`public_item()`, que removem os campos privados.
- `error_family` é OPCIONAL (`str | None`) e é produzido pelo loader a
  partir do conteúdo curado — nunca pelo LLM.
- o `s3` NUNCA carrega a frase modelo COMPLETA: a frase com o espaço em
  branco É o apoio; a frase cheia é a resposta e fica no currículo (ela
  chega ao tutor por `content_for_prompt`, todo 10). A `hint_pt` também
  NÃO entrega a tradução da palavra em branco (entregaria a resposta).
- o `s3` NUNCA carrega contexto em PORTUGUÊS que possa conter a
  TRADUÇÃO da palavra em branco: `can_do`, `topic_pt` e `topics_pt`
  foram REMOVIDOS do item e do passo do `s3` (os outros passos os
  mantêm). A tradução aparece no contexto curado da própria unidade
  (`can_do` = "Falar de gostos, lazer e planos de fim de semana" para o
  gabarito `weekend` -> "fim de semana") — trocar a palavra em branco é
  IMPOSSÍVEL nesse caso, logo o caminho real é remover o contexto. O
  `s3` continua servindo o ENUNCIADO: a frase-modelo com o branco + o
  banco de apoio + a pista de mecanismo.

LIMITE DE CONTEÚDO (não é defeito do loader): as unidades B1+ têm só 2
frases modelo e o `s2` usa as 2 primeiras (volume fixado pelo plano) —
logo o `s3` dessas unidades reaproveita a 2ª frase. É a MESMA frase, mas
uma TAREFA diferente (produzir com apoio x construir com palavras-chave)
e um `item_id` diferente (`<unit>-s3-i1` x `<unit>-s2-i2`): a evidência
é contada por `item_id`, então não há contagem dupla. Nas unidades A1/A2
(3 frases) o `s3` usa a 3ª e não colide com o `s2` — EXCETO A1-U4, cujas
frases-modelo não têm palavra do vocabulário na 3ª frase: o `s3` usa a
2ª (o gabarito é uma palavra do vocabulário) e o limite é o MESMO das
unidades B1+ (item_id e step_id distintos; a evidência não conta duas
vezes).
"""

from __future__ import annotations

import copy
import hashlib
import json
import threading
import unicodedata
from pathlib import Path
from typing import Any

CURRICULUM_PATH = Path(__file__).resolve().parent / "curriculum.json"

# Versão do formato gerado aqui (a escada de passos). Serve para o
# motor do plano (todo 4) detectar mudança de shape.
CURRICULUM_VERSION = 1

# Ids curados das 8 tarefas de placement.
PLACEMENT_IDS: tuple[str, ...] = ("p1", "p2", "p3", "p4", "p5", "p6", "p7", "p8")

# Volume FIXO dos passos (o que mantém o critério de domínio alcançável
# no orçamento do dia).
STEP_ITEMS: dict[str, int] = {"s1": 3, "s2": 2, "s3": 1, "s4": 1}

# Rótulo do TIPO de passo (nunca o `step_id` gravado).
STEP_TYPES: tuple[str, ...] = (
    "reconhecer",
    "construir",
    "produzir_apoiado",
    "produzir_livre",
)

# Tipo do item de cada passo: `verificada` (chave determinística) ou
# `praticada` (produção aberta, sem nota).
STEP_KINDS: tuple[str, ...] = ("verificada", "verificada", "praticada", "praticada")

# Passos que compõem a tarefa `new` do dia (todo 4). O `s4` NÃO entra.
NEW_TASK_STEPS: tuple[str, ...] = ("s1", "s2", "s3")

LANG_PT = "pt-BR"
LANG_EN = "en-US"

# Campos que NUNCA podem sair do servidor (regra 19). São GABARITOS:
#  - `answer_key`: a chave determinística do item fechado;
#  - `keywords`: no item `keyword_set` o gabarito É o conjunto de
#    palavras-chave (o todo 3 pontua "todas as keywords presentes"), logo
#    é gabarito também — o todo 7 exige que o corpo da resposta pública
#    não contenha `answer_key` NEM `keywords`;
#  - `expected_word`: a palavra que completa o scaffold do `s3` (o
#    servidor a usa no coaching — o aluno nunca a vê);
#  a frase modelo cheia do `s2`/`s3` NÃO fica no item (ela é a RESPOSTA
#  da tarefa).
PRIVATE_ITEM_FIELDS: tuple[str, ...] = ("answer_key", "keywords", "expected_word")

# Palavras funcionais: fora do conjunto de palavras-chave (s2) e fora
# do vocabulário de apoio (s3).
_STOPWORDS = frozenset(
    """
    a an the and or but if so such as at by for from in into of on onto to
    over under with without is are was were be been being am do does did
    have has had will would shall should can could may might must
    i you he she it we they me him her them my your his its our their
    this that these those there here
    not no yes very just only also both each few more most other some any
    all same own again once
    how what when where why who which whose whom
    into onto about after before during while until than because though
    although if unless while
    """.split()
)


class UnknownUnitError(KeyError, ValueError):
    """Unidade inexistente no currículo.

    Herda de `KeyError` (contrato do plano: `get_unit` levanta KeyError
    para id inexistente) e de `ValueError` (erro de domínio explícito,
    distinguível de um KeyError cru sem mensagem). `str(exc)` acrescenta
    aspas do KeyError — leia `exc.args[0]` para a mensagem limpa.
    """


# ---------------------------------------------------------------------------
# Cache do JSON — invalidado pelo DIGEST do conteúdo (nunca serve velho)
# ---------------------------------------------------------------------------

_CACHE: dict[str, dict[str, Any]] = {}
_CACHE_LOCK = threading.Lock()


def clear_cache() -> None:
    """Limpa o cache do currículo (usado pelos testes)."""
    with _CACHE_LOCK:
        _CACHE.clear()


def load_curriculum(path: str | None = None) -> dict[str, Any]:
    """Lê, valida e devolve `{"placement": [...], "units": {...}}`.

    O arquivo é lido a CADA chamada e o conteúdo é comparado por digest
    SHA-256: o cache só evita re-parsear/re-validar conteúdo idêntico.
    Se o JSON mudar (qualquer byte), o digest muda e o conteúdo novo é
    lido e validado — o loader NUNCA serve estado velho.

    Não há relógio aqui: o conteúdo do currículo não depende de um
    instante. Quem precisar do relógio (o motor do plano) injeta o
    próprio.
    """
    p = Path(path) if path is not None else CURRICULUM_PATH
    try:
        bruto = p.read_bytes()
    except OSError as exc:
        raise ValueError(f"curriculo ilegivel: {p}: {exc}") from exc
    digest = hashlib.sha256(bruto).hexdigest()
    cache_key = str(p.resolve())
    with _CACHE_LOCK:
        cached = _CACHE.get(cache_key)
        if cached is not None and cached["digest"] == digest:
            return copy.deepcopy(cached["data"])
    try:
        raw = json.loads(bruto.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"curriculo ilegivel: {p}: {exc}") from exc
    validate_curriculum(raw)
    with _CACHE_LOCK:
        _CACHE[cache_key] = {"digest": digest, "data": raw}
    return copy.deepcopy(raw)


# ---------------------------------------------------------------------------
# Validação (em tempo de carga — erro explícito, nunca degradação silenciosa)
# ---------------------------------------------------------------------------


def validate_curriculum(cur: Any) -> None:
    """Valida o currículo e levanta `ValueError` com mensagem explícita.

    Regras: id de unidade duplicado; id de placement duplicado; unidade
    sem `id`/`titulo`/`can_do`; unidade com `vocabulario`/
    `frases_modelo`/`topicos_conversa` vazios; `placement` sem
    exatamente 8 itens com ids `p1`..`p8`.
    """
    if not isinstance(cur, dict):
        raise ValueError("curriculo invalido: esperado um objeto JSON")
    placement = cur.get("placement")
    units = cur.get("units")
    if not isinstance(placement, list):
        raise ValueError("curriculo invalido: 'placement' ausente ou nao-lista")
    if not isinstance(units, dict):
        raise ValueError("curriculo invalido: 'units' ausente ou nao-dicionario")

    # --- placement ---
    seen_placement: list[str] = []
    for task in placement:
        if not isinstance(task, dict):
            raise ValueError("curriculo invalido: item de placement nao-objeto")
        tid = task.get("id")
        if tid in seen_placement:
            raise ValueError(f"curriculo invalido: id de placement duplicado: {tid!r}")
        seen_placement.append(tid)
    if len(placement) != len(PLACEMENT_IDS):
        raise ValueError(
            f"curriculo invalido: 'placement' deve ter {len(PLACEMENT_IDS)} itens, "
            f"tem {len(placement)}"
        )
    if sorted(seen_placement) != sorted(PLACEMENT_IDS):
        raise ValueError(
            "curriculo invalido: ids de placement devem ser p1..p8, "
            f"sao {sorted(seen_placement)}"
        )

    # --- units ---
    seen_units: list[str] = []
    for nivel, lista in units.items():
        if not isinstance(lista, list):
            raise ValueError(
                f"curriculo invalido: 'units.{nivel}' ausente ou nao-lista"
            )
        for unit in lista:
            if not isinstance(unit, dict):
                raise ValueError(
                    f"curriculo invalido: unidade do nivel {nivel} nao-objeto"
                )
            uid = unit.get("id")
            if not uid:
                raise ValueError(f"curriculo invalido: unidade do nivel {nivel} sem 'id'")
            if uid in seen_units:
                raise ValueError(f"curriculo invalido: id de unidade duplicado: {uid!r}")
            seen_units.append(uid)
            for campo in ("titulo", "can_do"):
                if not unit.get(campo):
                    raise ValueError(f"curriculo invalido: unidade {uid} sem {campo!r}")
            for campo in ("vocabulario", "frases_modelo", "topicos_conversa"):
                if not unit.get(campo):
                    raise ValueError(
                        f"curriculo invalido: unidade {uid} com {campo!r} vazio"
                    )


# ---------------------------------------------------------------------------
# Leitura de unidades
# ---------------------------------------------------------------------------


def all_units() -> list[dict[str, Any]]:
    """Lista plana das 34 unidades, com `nivel` derivado da chave.

    A ordem é a ordem curada do JSON (níveis e unidades dentro do nível)
    — determinística.
    """
    cur = load_curriculum()
    out: list[dict[str, Any]] = []
    for nivel, lista in cur["units"].items():
        for unit in lista:
            u = copy.deepcopy(unit)
            u["nivel"] = nivel
            out.append(u)
    return out


def get_unit(unit_id: str) -> dict[str, Any]:
    """Unidade por id — levanta `UnknownUnitError` (KeyError) se não existir."""
    cur = load_curriculum()
    for nivel, lista in cur["units"].items():
        for unit in lista:
            if unit.get("id") == unit_id:
                u = copy.deepcopy(unit)
                u["nivel"] = nivel
                return u
    raise UnknownUnitError(
        f"unidade inexistente no curriculo: {unit_id!r} "
        "(ids no formato <NIVEL>-U<n>, ex.: 'A1-U1')"
    )


def content_for_prompt(unit_id: str) -> dict[str, Any]:
    """Conteúdo curado da unidade que vai para o prompt do tutor.

    Devolve `titulo`, `can_do`, `vocabulario` (pares en/pt),
    `frases_modelo` e `topicos_conversa` — o material que hoje NÃO
    chega ao prompt (`app/tutor.py` só usa `id`/`titulo`/`can_do`).
    """
    unit = get_unit(unit_id)
    return {
        "unit_id": unit["id"],
        "nivel": unit["nivel"],
        "titulo": unit["titulo"],
        "can_do": unit["can_do"],
        "vocabulario": [{"en": w["en"], "pt": w["pt"]} for w in unit["vocabulario"]],
        "frases_modelo": list(unit["frases_modelo"]),
        "topicos_conversa": list(unit["topicos_conversa"]),
    }


# ---------------------------------------------------------------------------
# Placement (público: sem answer/keywords, com gloss PT-BR)
# ---------------------------------------------------------------------------

_GLOSS_GENERICO = {
    "choice": "Marque a alternativa correta para completar a frase em inglês.",
    "written": "Escreva a resposta em inglês seguindo o comando do enunciado.",
}


def _gloss_pt(task: dict[str, Any]) -> str:
    """Gloss PT-BR do item de placement.

    Usa o gloss curado (`gloss_pt` no JSON) quando existe; senão cai no
    gloss genérico do tipo da tarefa — determinístico, offline, sem LLM.
    """
    gloss = task.get("gloss_pt")
    if isinstance(gloss, str) and gloss.strip():
        return gloss.strip()
    return _GLOSS_GENERICO.get(task.get("kind"), _GLOSS_GENERICO["choice"])


def placement_tasks() -> list[dict[str, Any]]:
    """As 8 tarefas de placement, SEM `answer`/`keywords`, com gloss PT.

    O gabarito e as keywords ficam no servidor (o JSON cru); o payload
    público é o que a UI consome (todo 18 remove a cópia em JS).
    """
    cur = load_curriculum()
    out: list[dict[str, Any]] = []
    for task in cur["placement"]:
        pub: dict[str, Any] = {
            "id": task["id"],
            "kind": task["kind"],
            "prompt_en": task["prompt_en"],
        }
        if task.get("options"):
            pub["options"] = list(task["options"])
        pub["gloss_pt"] = _gloss_pt(task)
        out.append(pub)
    return out


# ---------------------------------------------------------------------------
# Escada de 4 passos
# ---------------------------------------------------------------------------


def unit_vocab(unit_id: str) -> list[dict[str, str]]:
    """`vocabulario` CURADO da unidade, na ordem de exposure (todo 11).

    Porta ÚNICA do seeding do SRS: `app/db.seed_unit_vocab` consome
    esta lista e nada mais (nenhum outro módulo lê o JSON).

    A ORDEM é a ordem CURADA do JSON (a ordem em que o aluno vê a
    palavra na unidade) — determinística e estável. A lista tem
    `{"en", "pt"}` por item, com o `en` normalizado em minúsculas
    (a chave de comparação do dedup) e o `pt` curado intacto (é a
    CHAVE do autoteste: nunca a do LLM).

    Levanta `UnknownUnitError` para uma unidade inexistente.
    """
    unit = get_unit(unit_id)
    saida: list[dict[str, str]] = []
    for w in unit.get("vocabulario") or []:
        en = str(w.get("en", "")).strip()
        pt = str(w.get("pt", "")).strip()
        if not en or not pt:
            # Item sem palavra ou sem tradução curada não é exposto:
            # o seeding precisa da chave (o `pt`) para o autoteste.
            continue
        saida.append({"en": en.casefold(), "pt": pt})
    return saida


def _sorted_vocab(unit: dict[str, Any]) -> list[dict[str, Any]]:
    """`vocabulario` ordenado por `en` (determinístico, estável)."""
    return sorted(
        unit["vocabulario"],
        key=lambda w: (str(w.get("en", "")).casefold(), str(w.get("en", ""))),
    )


def _vocab_by_en(unit: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Vocabulario da unidade indexado por `en` normalizado (minúsculas)."""
    out: dict[str, dict[str, str]] = {}
    for w in unit["vocabulario"]:
        en = str(w.get("en", ""))
        if en:
            out[en.casefold()] = {"en": en, "pt": str(w.get("pt", ""))}
    return out


def _token(word: str) -> str:
    """Token alfabético de uma palavra (minúsculas, sem pontuação)."""
    return "".join(ch for ch in str(word) if ch.isalpha()).casefold()


def _sem_acento(texto: str) -> str:
    """Comparação de tradução: minúsculas, sem acento, sem pontuação."""
    t = unicodedata.normalize("NFKD", str(texto).casefold())
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    return "".join(ch for ch in t if ch.isalnum())


def _e_cognate(en: str, pt: str) -> bool:
    """True quando a tradução curada é a MESMA palavra (cognate).

    Num cognate (`online` -> "online") a tradução do gabarito é
    indistinguível da própria palavra em inglês: o banco de apoio
    repetiria a tradução (e o vazamento seria indistinguível do
    desenho). Por isso a palavra em branco do `s3` NUNCA é um cognate.
    """
    return bool(_sem_acento(en)) and _sem_acento(en) == _sem_acento(pt)


def _content_indices(frase: str) -> list[int]:
    """Índices das palavras de CONTEÚDO de uma frase (determinístico)."""
    out: list[int] = []
    for idx, raw in enumerate(str(frase).split()):
        tok = _token(raw)
        if len(tok) < 3 or tok in _STOPWORDS:
            continue
        out.append(idx)
    return out


def _error_family(unit: dict[str, Any], source: Any = None) -> str | None:
    """Família-alvo do item: a do conteúdo curado, ou `None`.

    A anotação é produzida pelo LOADER (nunca pelo LLM): se a unidade ou
    o registro de origem define `error_family`, ela é usada; se não,
    fica `None`.
    """
    for rec in (source, unit):
        if isinstance(rec, dict):
            fam = rec.get("error_family")
            if isinstance(fam, str) and fam.strip():
                return fam.strip()
    return None


def _content_words(frase: str) -> list[str]:
    """Palavras-chave de uma frase modelo (tokens alfabéticos, sem
    funcionais), em ordem de aparição e determinísticas."""
    tokens: list[str] = []
    for raw in str(frase).split():
        tok = _token(raw)
        if not tok:
            continue
        if tok in _STOPWORDS or len(tok) < 3:
            continue
        if tok not in tokens:
            tokens.append(tok)
    if not tokens:
        for raw in str(frase).split():
            tok = _token(raw)
            if tok and tok not in tokens:
                tokens.append(tok)
    return tokens[:6]


def _frase_tem_vocab(frase: str, vocab: dict[str, dict[str, str]]) -> bool:
    """True quando a frase modelo tem palavra do VOCABULÁRIO da unidade."""
    return any(_token(w) in vocab for w in str(frase).split())


def _s3_phrase_index(unit: dict[str, Any]) -> int:
    """Índice da frase modelo usada no `s3` (produção com apoio).

    Ordem de preferência:

    1. uma frase que o `s2` NÃO usa (índice >= `STEP_ITEMS["s2"]`) e que
       tem palavra do VOCABULÁRIO da unidade — assim o `s3` não repete a
       frase do `s2`;
    2. (limite de conteúdo) qualquer frase com palavra do vocabulário,
       da última para a primeira — as unidades B1+ têm só 2 frases e o
       `s2` (volume fixo de 2 itens) usa as DUAS; logo o `s3` delas
       reaproveita a 2ª frase. Ver o LIMITE DE CONTEÚDO do módulo;
    3. a última frase (nenhuma frase tem palavra do vocabulário).

    A preferência (1) também exige palavra do vocabulário: sem ela não
    há banco de apoio coerente (o gabarito teria de sair de fora do
    vocabulário da unidade).

    Determinístico: a ordem de percorrimento é sempre a mesma.
    """
    frases = list(unit["frases_modelo"])
    vocab = _vocab_by_en(unit)
    # (1) frase que o `s2` nao usa (indice >= STEP_ITEMS["s2"])
    for idx in range(len(frases) - 1, STEP_ITEMS["s2"] - 1, -1):
        if _frase_tem_vocab(frases[idx], vocab):
            return idx
    # (2) limite de conteudo: qualquer frase com palavra do vocabulario
    for idx in range(len(frases) - 1, -1, -1):
        if _frase_tem_vocab(frases[idx], vocab):
            return idx
    # (3) sem palavra de vocabulario: ultima frase
    return len(frases) - 1


def _blank_index(frase: str, vocab: dict[str, dict[str, str]]) -> int:
    """Índice da palavra que fica em branco no scaffold do `s3`.

    Preferência: uma palavra do VOCABULÁRIO da unidade (o banco de apoio
    e a pista saem dela) que NÃO seja COGNATE (tradução curada igual à
    própria palavra — `online` -> "online": a "tradução" do gabarito
    seria indistinguível do gabarito e o item perderia o sentido);
    sem nenhuma, a palavra de conteúdo mais longa.
    Empate é resolvido pela primeira ocorrência — determinístico.
    """
    indices = _content_indices(frase)
    if not indices:
        return max(len(str(frase).split()) - 1, 0)
    palavras = str(frase).split()
    do_vocab = [i for i in indices if _token(palavras[i]) in vocab]
    nao_cognate = [
        i
        for i in do_vocab
        if not _e_cognate(
            vocab[_token(palavras[i])]["en"], vocab[_token(palavras[i])]["pt"]
        )
    ]
    alvo = nao_cognate or do_vocab or indices
    return max(alvo, key=lambda i: (len(_token(palavras[i])), -i))


def _word_bank(unit: dict[str, Any], resposta: str) -> list[str]:
    """Banco de apoio visual do `s3`: a palavra + 3 da unidade.

    A posição da resposta varia (rotação determinística) para o banco
    não apontar a resposta; a grafia é a do vocabulário da unidade.
    """
    vocab = _sorted_vocab(unit)
    base: list[str] = []
    grafia = resposta
    for w in vocab:
        if str(w.get("en", "")).casefold() == resposta.casefold():
            grafia = str(w.get("en", ""))
            break
    if grafia:
        base.append(grafia)
    for w in vocab:
        en = str(w.get("en", ""))
        if en and en.casefold() != resposta.casefold() and en not in base:
            base.append(en)
    base = base[:4]
    if len(base) < 2:
        return base
    r = 1 % len(base)
    return base[r:] + base[:r]


def _item_comum(
    unit: dict[str, Any],
    step: str,
    idx: int,
    kind: str,
    scoring: str,
    item_type: str,
    language: str,
) -> dict[str, Any]:
    """Item base: ids estáveis + `error_family` opcional."""
    return {
        "item_id": f"{unit['id']}-{step}-i{idx}",
        "unit_id": unit["id"],
        "step_id": f"{unit['id']}-{step}",
        "kind": kind,
        "scoring": scoring,
        "item_type": item_type,
        "language": language,
        "error_family": _error_family(unit),
    }


def _items_reconhecer(unit: dict[str, Any]) -> list[dict[str, Any]]:
    """`s1` — 3 itens `verificada` de múltipla escolha EN->PT.

    As 3 primeiras palavras por `en` (ordem determinística); as opções
    são a tradução curada + 3 distratores da própria unidade.
    """
    vocab = _sorted_vocab(unit)
    total = len(vocab)
    itens: list[dict[str, Any]] = []
    for idx, word in enumerate(vocab[: STEP_ITEMS["s1"]]):
        en = str(word.get("en", ""))
        resposta = str(word.get("pt", ""))
        distratores: list[str] = []
        salto = 1
        while len(distratores) < 3 and salto < total:
            cand = str(vocab[(idx + salto) % total].get("pt", ""))
            if cand and cand != resposta and cand not in distratores:
                distratores.append(cand)
            salto += 1
        base = [resposta] + distratores
        r = (idx + 1) % len(base)
        opcoes = base[r:] + base[:r]
        item = _item_comum(
            unit, "s1", idx + 1, "verificada", "closed", "multiple_choice", LANG_PT
        )
        item.update(
            {
                "prompt_pt": f'Qual é a tradução de "{en}"?',
                "prompt_en": en,
                "options": opcoes,
                "answer_key": resposta,
                "error_family": _error_family(unit, word),
            }
        )
        itens.append(item)
    return itens


def _items_construir(unit: dict[str, Any]) -> list[dict[str, Any]]:
    """`s2` — 2 itens `verificada` de construção de frase.

    Derivados das 2 primeiras `frases_modelo`. O enunciado entrega o
    TEMA da unidade (`can_do`) e o conjunto de palavras-chave (a
    restrição da tarefa) e NUNCA a frase modelo — mostrá-la
    transformaria o item fechado em ditado.

    A chave determinística do item é o conjunto de palavras-chave
    (`answer_key` = as palavras da chave, `keywords` = as mesmas, em
    lista) — é por ela que o item `keyword_set` é avaliado (todo 3).
    A frase modelo de referência NÃO viaja no item: ela fica no
    currículo e chega ao tutor por `content_for_prompt` (todo 10).
    """
    frases = list(unit["frases_modelo"])[: STEP_ITEMS["s2"]]
    itens: list[dict[str, Any]] = []
    for idx, frase in enumerate(frases):
        keywords = _content_words(frase)
        item = _item_comum(
            unit, "s2", idx + 1, "verificada", "closed", "keyword_set", LANG_EN
        )
        item.update(
            {
                "prompt_pt": (
                    f"Construa uma frase em inglês sobre '{unit['can_do']}' usando as "
                    f"palavras-chave: {', '.join(keywords)}."
                ),
                "can_do": unit["can_do"],
                "topics_pt": list(unit["topicos_conversa"]),
                "keywords": keywords,
                "answer_key": " ".join(keywords),
            }
        )
        itens.append(item)
    return itens


def _item_produzir_apoiado(unit: dict[str, Any]) -> dict[str, Any]:
    """`s3` — 1 item `praticada`: completar uma frase modelo com apoio.

    O apoio é visual: a frase com o espaço em branco (é a frase modelo
    MENOS a palavra que o aluno tem de produzir — a frase cheia é a
    RESPOSTA e não viaja no item), o banco de palavras com a resposta e
    a pista de MECANISMO.

    A palavra em branco é sempre uma palavra do VOCABULÁRIO da unidade
    (quando a frase modelo tem uma) — assim o banco de apoio é
    coerente e a pista existe — e NUNCA um COGNATE (`online` -> "online"):
    num cognate a "tradução" do gabarito seria a própria palavra e o
    item perderia o sentido.

    REGRA DE NÃO-VAZAMENTO (a correção do defeito): o `s3` é o ÚNICO
    item do currículo que carrega o gabarito em forma escondida (a
    palavra em branco é a RESPOSTA). Por isso o item do `s3` NÃO
    carrega NENHUM contexto em português que possa conter a tradução
    dessa palavra: `can_do`, `topic_pt` e `topics_pt` foram REMOVIDOS
    do item e do passo. Trocar a palavra em branco é impossível em 7
    das 9 unidades que vazavam (a tradução aparece no contexto curado
    da própria unidade — `can_do` = "Falar de gostos, lazer e planos
    de fim de semana" para o gabarito `weekend` -> "fim de semana"),
    logo o caminho real é REMOVER o contexto, não trocar o gabarito.
    O `s3` continua servindo o ENUNCIADO: a frase-modelo com o branco
    (`prompt_en`/`support.phrase`) + o banco de apoio + a pista de
    mecanismo. Os outros passos (`s1`, `s2`, `s4`) não mudam.
    """
    frases = list(unit["frases_modelo"])
    fi = _s3_phrase_index(unit)
    frase = frases[fi]
    vocab = _vocab_by_en(unit)
    bi = _blank_index(frase, vocab)
    palavras = str(frase).split()
    faltando = _token(palavras[bi])
    scaffold = " ".join(palavras[:bi] + ["____"] + palavras[bi + 1:])
    item = _item_comum(unit, "s3", 1, "praticada", "open", "scaffold", LANG_EN)
    item.update(
        {
            "prompt_pt": (
                "Complete a frase em inglês usando uma palavra do banco de apoio."
            ),
            "prompt_en": scaffold,
            "expected_word": faltando,
            "support": {
                "phrase": scaffold,
                "blank": "____",
                "word_bank": _word_bank(unit, faltando),
                # A pista explica o MECANISMO (qual banco, o que fazer),
                # nunca o SIGNIFICADO da palavra em branco: repetir a
                # tradução aqui entregaria a resposta do scaffold. Por
                # isso o `s3` NAO carrega `can_do`/`topic_pt`/`topics_pt`:
                # o contexto curado da unidade pode conter a tradução
                # da palavra em branco (o vazamento do defeito).
                "hint_pt": (
                    "Escolha no banco de apoio a palavra que completa a "
                    "frase no contexto da unidade."
                ),
            },
        }
    )
    return item


def _item_produzir_livre(unit: dict[str, Any]) -> dict[str, Any]:
    """`s4` — 1 item `praticada`: produção livre ancorada em
    `can_do` + `topicos_conversa` (sem gabarito — produção aberta)."""
    topicos = list(unit["topicos_conversa"])
    item = _item_comum(unit, "s4", 1, "praticada", "open", "free_production", LANG_EN)
    item.update(
        {
            "prompt_pt": (
                f"Produza uma resposta em inglês sobre: {unit['can_do']}. "
                f"Tópicos: {', '.join(topicos)}."
            ),
            "can_do": unit["can_do"],
            "topicos": topicos,
        }
    )
    return item


def unit_steps(unit_id: str) -> list[dict[str, Any]]:
    """Escada de 4 passos da unidade, determinística e versionada.

    s1 `reconhecer` (3 `verificada`), s2 `construir` (2 `verificada`),
    s3 `produzir_apoiado` (1 `praticada`), s4 `produzir_livre`
    (1 `praticada`). O `step_id` gravado é sempre o completo
    (`<unit_id>-s<n>`).
    """
    unit = get_unit(unit_id)
    base = {
        "unit_id": unit["id"],
        "nivel": unit["nivel"],
        "can_do": unit["can_do"],
        "curriculum_version": CURRICULUM_VERSION,
    }

    s1 = dict(
        base,
        step_id=f"{unit['id']}-s1",
        tipo=STEP_TYPES[0],
        ordem=1,
        kind=STEP_KINDS[0],
        prompt_pt="Reconhecer o significado das palavras da unidade.",
        items=_items_reconhecer(unit),
    )
    s2 = dict(
        base,
        step_id=f"{unit['id']}-s2",
        tipo=STEP_TYPES[1],
        ordem=2,
        kind=STEP_KINDS[1],
        prompt_pt="Construir frases em inglês com as palavras da unidade.",
        items=_items_construir(unit),
    )
    s3 = dict(
        base,
        step_id=f"{unit['id']}-s3",
        tipo=STEP_TYPES[2],
        ordem=3,
        kind=STEP_KINDS[2],
        prompt_pt="Produzir com apoio: completar a frase modelo.",
        items=[_item_produzir_apoiado(unit),
        ],
    )
    # O passo `s3` NAO carrega o `can_do` da unidade: e o passo cujo
    # gabarito esta escondido na frase com o branco, e o `can_do` curado
    # pode conter a TRADUCAO da palavra em branco (o vazamento do
    # defeito). Os outros passos mantem o `can_do`.
    s3.pop("can_do", None)
    s4 = dict(
        base,
        step_id=f"{unit['id']}-s4",
        tipo=STEP_TYPES[3],
        ordem=4,
        kind=STEP_KINDS[3],
        prompt_pt="Produzir sem apoio: tarefa livre da unidade.",
        items=[_item_produzir_livre(unit)],
    )
    return [s1, s2, s3, s4]


def new_task_items(unit_id: str) -> list[dict[str, Any]]:
    """Itens da tarefa `new` do dia: `s1`+`s2`+`s3` = 6 itens.

    5 `verificada` (3 do `s1` + 2 do `s2`) + 1 `praticada` (o `s3`).
    O `s4` NAO entra aqui — ele chega como item `repeat` em dia
    posterior (todo 4 (d3)).
    """
    steps = {s["step_id"].rsplit("-", 1)[-1]: s for s in unit_steps(unit_id)}
    itens: list[dict[str, Any]] = []
    for rotulo in NEW_TASK_STEPS:
        itens.extend(steps[rotulo]["items"])
    return itens


def get_item(item_id: str) -> dict[str, Any | None]:
    """Item do currículo pelo `item_id` (derivação servidor-side).

    O servidor deriva `unit_id`/`step_id`/`kind` do `item_id` (regra 11):
    aqui está a única fonte dessa derivação. Devolve `None` se o id não
    existir (o `item_id` do cliente nunca é usado como gabarito).
    """
    for unit in all_units():
        for step in unit_steps(unit["id"]):
            for item in step["items"]:
                if item["item_id"] == item_id:
                    return copy.deepcopy(item)
    return None


# ---------------------------------------------------------------------------
# Serialização pública (regra 19: a chave NUNCA sai daqui)
# ---------------------------------------------------------------------------


def _strip_private(value: Any) -> Any:
    """Remove recursivamente os campos privados (`answer_key`)."""
    if isinstance(value, dict):
        return {
            k: _strip_private(v)
            for k, v in value.items()
            if k not in PRIVATE_ITEM_FIELDS
        }
    if isinstance(value, list):
        return [_strip_private(v) for v in value]
    return value


def public_item(item: dict[str, Any]) -> dict[str, Any]:
    """Item sem os campos privados (`answer_key`)."""
    return _strip_private(copy.deepcopy(item))


def public_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Passos sem o gabarito — o que `plan/current`/`plan/today` podem
    devolver (regra 19)."""
    return [_strip_private(copy.deepcopy(s)) for s in steps]
