"""Testes do todo 2 (loader único do currículo + escada de 4 passos).

TDD: o modulo `app/curriculum.py` e a fonte da verdade `app/curriculum.json`.
Nada aqui depende de rede, LLM ou banco — o loader e puro e offline.
"""

import copy
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import curriculum

CURRICULUM_JSON = ROOT / "app" / "curriculum.json"
RAW = json.loads(CURRICULUM_JSON.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _unidade_minima(unit_id="X1-U1", **over):
    """Unidade sintética válida (para os testes de `validate_curriculum`)."""
    unit = {
        "id": unit_id,
        "titulo": "Titulo",
        "can_do": "Fazer algo",
        "vocabulario": [{"en": "hello", "pt": "ola"}],
        "frases_modelo": ["Hello, my name is Ana."],
        "topicos_conversa": ["Saudar"],
    }
    unit.update(over)
    return unit


def _curriculo_minimo(n_units=1):
    placement = [
        {"id": f"p{i}", "kind": "choice", "prompt_en": "x", "options": ["a", "b"], "answer": "a"}
        for i in range(1, 9)
    ]
    return {
        "placement": placement,
        "units": {"A1": [_unidade_minima(f"A1-U{i + 1}") for i in range(n_units)]},
    }


# ---------------------------------------------------------------------------
# (1) contagens e baseline do conteúdo curado
# ---------------------------------------------------------------------------


def test_all_units_count_is_34():
    assert len(curriculum.all_units()) == 34


def test_all_units_ids_are_unique_and_well_formed():
    ids = [u["id"] for u in curriculum.all_units()]
    assert len(ids) == len(set(ids))
    for uid in ids:
        nivel, _, num = uid.partition("-U")
        assert nivel in ("A1", "A2", "B1", "B2", "C1")
        assert num.isdigit()


def test_all_units_carry_level_derived_from_key():
    for u in curriculum.all_units():
        assert u["nivel"] in RAW["units"]
        assert u["id"] in {x["id"] for x in RAW["units"][u["nivel"]]}


def test_content_baseline_counts_are_preserved():
    """336 palavras, 84 frases e 84 topicos — baseline contra perda."""
    units = curriculum.all_units()
    assert sum(len(u["vocabulario"]) for u in units) == 336
    assert sum(len(u["frases_modelo"]) for u in units) == 84
    assert sum(len(u["topicos_conversa"]) for u in units) == 84


def test_loader_does_not_mutate_the_source_file():
    before = CURRICULUM_JSON.read_bytes()
    curriculum.all_units()
    curriculum.unit_steps("A1-U1")
    curriculum.placement_tasks()
    assert CURRICULUM_JSON.read_bytes() == before


# ---------------------------------------------------------------------------
# (2) get_unit
# ---------------------------------------------------------------------------


def test_get_unit_returns_unit_with_level():
    u = curriculum.get_unit("A1-U1")
    assert u["id"] == "A1-U1"
    assert u["nivel"] == "A1"
    assert u["titulo"] == RAW["units"]["A1"][0]["titulo"]


def test_get_unit_raises_keyerror_for_unknown_id():
    with pytest.raises(KeyError):
        curriculum.get_unit("Z9-U9")


def test_get_unit_error_carries_explicit_message():
    with pytest.raises(curriculum.UnknownUnitError) as exc:
        curriculum.get_unit("Z9-U9")
    assert "Z9-U9" in exc.value.args[0]


def test_unknown_unit_error_is_also_valueerror():
    assert issubclass(curriculum.UnknownUnitError, KeyError)
    assert issubclass(curriculum.UnknownUnitError, ValueError)


# ---------------------------------------------------------------------------
# (3) validate_curriculum
# ---------------------------------------------------------------------------


def test_validate_curriculum_accepts_the_real_file():
    curriculum.validate_curriculum(RAW)  # nao levanta


def test_validate_curriculum_rejects_duplicate_unit_id():
    cur = _curriculo_minimo(2)
    cur["units"]["A1"][1]["id"] = cur["units"]["A1"][0]["id"]
    with pytest.raises(ValueError) as exc:
        curriculum.validate_curriculum(cur)
    assert "duplicado" in str(exc.value)


def test_validate_curriculum_rejects_duplicate_placement_id():
    cur = _curriculo_minimo()
    cur["placement"][3]["id"] = cur["placement"][2]["id"]
    with pytest.raises(ValueError) as exc:
        curriculum.validate_curriculum(cur)
    assert "duplicado" in str(exc.value)


def test_validate_curriculum_rejects_unit_without_can_do():
    cur = _curriculo_minimo()
    del cur["units"]["A1"][0]["can_do"]
    with pytest.raises(ValueError) as exc:
        curriculum.validate_curriculum(cur)
    assert "can_do" in str(exc.value)


def test_validate_curriculum_rejects_unit_without_titulo():
    cur = _curriculo_minimo()
    del cur["units"]["A1"][0]["titulo"]
    with pytest.raises(ValueError) as exc:
        curriculum.validate_curriculum(cur)
    assert "titulo" in str(exc.value)


def test_validate_curriculum_rejects_unit_without_id():
    cur = _curriculo_minimo()
    del cur["units"]["A1"][0]["id"]
    with pytest.raises(ValueError) as exc:
        curriculum.validate_curriculum(cur)
    assert "id" in str(exc.value)


@pytest.mark.parametrize(
    "campo", ["vocabulario", "frases_modelo", "topicos_conversa"]
)
def test_validate_curriculum_rejects_empty_collections(campo):
    cur = _curriculo_minimo()
    cur["units"]["A1"][0][campo] = []
    with pytest.raises(ValueError) as exc:
        curriculum.validate_curriculum(cur)
    assert campo in str(exc.value)


def test_validate_curriculum_rejects_placement_with_seven_items():
    cur = _curriculo_minimo()
    cur["placement"] = cur["placement"][:7]
    with pytest.raises(ValueError) as exc:
        curriculum.validate_curriculum(cur)
    assert "8" in str(exc.value)


def test_validate_curriculum_rejects_placement_with_wrong_ids():
    cur = _curriculo_minimo()
    cur["placement"][0]["id"] = "pX"
    with pytest.raises(ValueError) as exc:
        curriculum.validate_curriculum(cur)
    assert "p1..p8" in str(exc.value)


def test_load_curriculum_validates_on_load(tmp_path):
    """Um JSON invalido no disco faz `load_curriculum` levantar ValueError."""
    cur = _curriculo_minimo()
    cur["placement"][2]["id"] = "p1"
    p = tmp_path / "curriculo.json"
    p.write_text(json.dumps(cur), encoding="utf-8")
    with pytest.raises(ValueError):
        curriculum.load_curriculum(str(p))


def test_load_curriculum_rejects_malformed_json(tmp_path):
    p = tmp_path / "curriculo.json"
    p.write_text("{nao e json", encoding="utf-8")
    with pytest.raises(ValueError):
        curriculum.load_curriculum(str(p))


# ---------------------------------------------------------------------------
# (4) escada de passos
# ---------------------------------------------------------------------------


def test_unit_steps_returns_exactly_four_steps():
    steps = curriculum.unit_steps("A1-U1")
    assert len(steps) == 4


def test_unit_steps_step_ids_are_complete_and_stable():
    steps = curriculum.unit_steps("A1-U1")
    assert [s["step_id"] for s in steps] == [
        "A1-U1-s1",
        "A1-U1-s2",
        "A1-U1-s3",
        "A1-U1-s4",
    ]


def test_unit_steps_step_kinds_follow_the_ladder():
    steps = curriculum.unit_steps("A1-U1")
    assert [s["kind"] for s in steps] == ["verificada", "verificada", "praticada", "praticada"]
    assert [s["tipo"] for s in steps] == [
        "reconhecer",
        "construir",
        "produzir_apoiado",
        "produzir_livre",
    ]


def test_unit_steps_volume_is_fixed_per_step():
    steps = curriculum.unit_steps("A1-U1")
    assert [len(s["items"]) for s in steps] == [3, 2, 1, 1]


def test_unit_steps_volume_is_fixed_for_all_units():
    for u in curriculum.all_units():
        steps = curriculum.unit_steps(u["id"])
        assert [len(s["items"]) for s in steps] == [3, 2, 1, 1], u["id"]


def test_unit_steps_item_ids_are_stable_format():
    steps = curriculum.unit_steps("A1-U1")
    assert [i["item_id"] for i in steps[0]["items"]] == [
        "A1-U1-s1-i1",
        "A1-U1-s1-i2",
        "A1-U1-s1-i3",
    ]
    assert steps[3]["items"][0]["item_id"] == "A1-U1-s4-i1"


def test_unit_steps_item_ids_are_unique_across_the_unit():
    ids = [i["item_id"] for s in curriculum.unit_steps("C1-U3") for i in s["items"]]
    assert len(ids) == len(set(ids)) == 7


def test_step_items_carry_kind_scoring_and_language():
    steps = curriculum.unit_steps("A1-U1")
    for s in steps:
        for item in s["items"]:
            assert item["kind"] in ("verificada", "praticada")
            assert item["scoring"] == ("closed" if item["kind"] == "verificada" else "open")
            assert item["language"]
            assert item["unit_id"] == "A1-U1"
            assert item["step_id"].startswith("A1-U1-s")


def test_closed_items_have_explicit_answer_key():
    steps = curriculum.unit_steps("A1-U1")
    for s in steps[:2]:
        for item in s["items"]:
            assert item["answer_key"]
            assert item["item_type"] in ("multiple_choice", "keyword_set")


def test_open_items_have_no_answer_key():
    steps = curriculum.unit_steps("A1-U1")
    for s in steps[2:]:
        for item in s["items"]:
            assert "answer_key" not in item


def test_error_family_is_optional_and_none_when_absent():
    steps = curriculum.unit_steps("A1-U1")
    for s in steps:
        for item in s["items"]:
            assert "error_family" in item
            assert item["error_family"] is None


def test_error_family_is_read_from_curated_content():
    """Se o JSON curado define a familia, o loader a propaga."""
    unit = curriculum.get_unit("A1-U1")
    unit["error_family"] = "cognato_falso"
    steps = curriculum._items_reconhecer(unit)
    assert all(i["error_family"] == "cognato_falso" for i in steps)


def test_s1_items_are_multiple_choice_en_to_pt():
    unit = curriculum.get_unit("A1-U1")
    itens = curriculum._items_reconhecer(unit)
    vocab = sorted(unit["vocabulario"], key=lambda w: w["en"].casefold())
    assert [i["prompt_en"] for i in itens] == [w["en"] for w in vocab[:3]]
    for i in itens:
        assert i["item_type"] == "multiple_choice"
        assert i["language"] == "pt-BR"
        assert len(i["options"]) == 4
        assert i["answer_key"] in i["options"]


def test_s2_items_come_from_the_first_two_model_sentences():
    unit = curriculum.get_unit("A1-U1")
    itens = curriculum._items_construir(unit)
    # a chave do item vem das 2 primeiras frases modelo (palavras-chave)
    assert len(itens) == 2
    for item, frase in zip(itens, unit["frases_modelo"][:2]):
        assert item["keywords"]
        assert all(k in frase.casefold() for k in item["keywords"])


def test_s2_item_never_shows_the_model_sentence_publicly():
    """O gabarito do `s2` NAO pode vazar no item publico (regra 19)."""
    unit = curriculum.get_unit("A1-U1")
    itens = curriculum._items_construir(unit)
    for i in itens:
        assert i["answer_key"] not in i["prompt_pt"]
        publico = curriculum.public_item(i)
        assert "answer_key" not in publico
        assert "answer_key" not in json.dumps(publico, ensure_ascii=False)


def test_s2_closed_item_keeps_kind_and_language():
    unit = curriculum.get_unit("A1-U1")
    for i in curriculum._items_construir(unit):
        assert i["kind"] == "verificada"
        assert i["scoring"] == "closed"
        assert i["item_type"] == "keyword_set"
        assert i["language"] == "en-US"


def test_s2_keywords_are_server_side_only():
    """No item `keyword_set` o GABARITO e o conjunto de palavras-chave
    (o todo 3 pontua "todas as keywords presentes"). Logo `keywords` e
    gabarito: o todo 7 exige que o corpo publico nao contenha
    `answer_key` NEM `keywords`.

    O item BRUTO (servidor) mantem as keywords — e delas que o scoring
    precisa —; so o payload publico as remove."""
    unit = curriculum.get_unit("A1-U1")
    bruto = curriculum._items_construir(unit)[0]
    assert bruto["keywords"]
    assert bruto["answer_key"] == " ".join(bruto["keywords"])
    publico = curriculum.public_item(bruto)
    assert "keywords" not in publico
    assert "answer_key" not in publico
    assert "keywords" not in json.dumps(publico, ensure_ascii=False)


def test_public_payload_of_every_unit_has_no_gabarito():
    """O payload publico das 34 unidades nao carrega NENHUM gabarito."""
    publico = curriculum.public_steps(
        [s for u in curriculum.all_units() for s in curriculum.unit_steps(u["id"])]
    )
    texto = json.dumps(publico, ensure_ascii=False)
    for gabarito in ("answer_key", "expected_word", '"keywords"'):
        assert gabarito not in texto, gabarito


def test_s2_item_prompt_carries_the_can_do_and_the_keywords():
    """O `s2` ancora no OBJETIVO da unidade (`can_do`), nunca num
    topico pareado por indice — o pareamento posicional era
    semanticamente falso ("Nice to meet you." != "Perguntar como a
    pessoa esta")."""
    unit = curriculum.get_unit("A1-U1")
    item = curriculum._items_construir(unit)[0]
    assert item["can_do"] == unit["can_do"]
    assert item["topics_pt"] == unit["topicos_conversa"]
    for k in item["keywords"]:
        assert k in item["prompt_pt"]


def test_s2_items_exist_even_when_unit_has_only_two_sentences():
    unit = curriculum.get_unit("B1-U1")
    assert len(unit["frases_modelo"]) == 2
    assert len(curriculum._items_construir(unit)) == 2


def test_s3_item_is_a_scaffold_with_visual_support():
    unit = curriculum.get_unit("A1-U1")
    item = curriculum._item_produzir_apoiado(unit)
    assert item["kind"] == "praticada"
    assert "____" in item["support"]["phrase"]
    assert item["support"]["word_bank"]
    assert item["support"]["hint_pt"]


def test_s3_never_ships_the_full_model_sentence_as_the_prompt():
    """O `s3` NUNCA carrega a frase modelo COMPLETA: a frase cheia e a
    RESPOSTA da tarefa. O item carrega so a frase com o branco."""
    for u in curriculum.all_units():
        item = curriculum._item_produzir_apoiado(u)
        frases = u["frases_modelo"]
        for frase in frases:
            assert frase != item["prompt_en"], u["id"]
            assert frase not in item["support"]["phrase"], u["id"]
        # o item publico tambem nao vaza a frase cheia
        publico = curriculum.public_item(item)
        for frase in frases:
            assert frase not in json.dumps(publico, ensure_ascii=False), u["id"]


def test_s3_blank_word_always_comes_from_the_unit_vocabulary():
    """A palavra em branco do scaffold e uma palavra do VOCABULARIO da
    unidade — e o banco de apoio e a pista saem dela."""
    for u in curriculum.all_units():
        item = curriculum._item_produzir_apoiado(u)
        vocab_en = {w["en"].casefold() for w in u["vocabulario"]}
        esperado = item["expected_word"]
        assert esperado in vocab_en, (u["id"], esperado)
        # o banco de apoio contem a resposta (com a grafia curada)
        banco = [w.casefold() for w in item["support"]["word_bank"]]
        assert esperado in banco, (u["id"], item["support"]["word_bank"])


def test_s3_word_bank_has_four_words_and_never_points_to_the_answer_first():
    for u in curriculum.all_units():
        item = curriculum._item_produzir_apoiado(u)
        banco = item["support"]["word_bank"]
        assert len(banco) == 4, (u["id"], banco)
        assert len(set(banco)) == 4, (u["id"], banco)
        # a posicao da resposta varia (rotacao deterministica)
        assert item["expected_word"] != banco[0].casefold(), u["id"]


def test_s3_scaffold_has_exactly_one_blank():
    for u in curriculum.all_units():
        item = curriculum._item_produzir_apoiado(u)
        assert item["support"]["phrase"].count("____") == 1, u["id"]


def test_s3_uses_the_last_model_sentence_when_it_has_a_vocab_word():
    """O `s3` prefere a frase que o `s2` NAO usa (a ultima), quando ela
    tem palavra do vocabulario — os dois passos nao colidem."""
    unit = curriculum.get_unit("A1-U1")
    item = curriculum._item_produzir_apoiado(unit)
    assert item["prompt_en"] != unit["frases_modelo"][0]
    assert item["prompt_en"] != unit["frases_modelo"][1]


def test_s3_expected_word_is_private():
    """`expected_word` e gabarito do scaffold: NUNCA sai no payload
    publico (regra 19)."""
    item = curriculum._item_produzir_apoiado(curriculum.get_unit("A1-U1"))
    publico = curriculum.public_item(item)
    assert "expected_word" not in publico
    assert "expected_word" not in json.dumps(publico, ensure_ascii=False)


def test_s3_hint_never_reveals_the_translation_of_the_blank():
    """A pista do `s3` NAO entrega a tradução da palavra em branco —
    isso entregaria a resposta do scaffold."""
    for u in curriculum.all_units():
        item = curriculum._item_produzir_apoiado(u)
        hint = item["support"]["hint_pt"]
        pt_do_blank = ""
        for w in u["vocabulario"]:
            if w["en"].casefold() == item["expected_word"]:
                pt_do_blank = w["pt"]
                break
        if pt_do_blank:
            assert pt_do_blank not in hint, (u["id"], pt_do_blank)
        assert hint.strip(), u["id"]


# ---------------------------------------------------------------------------
# (4b) NAO-VAZAMENTO DO GABARITO no passo `s3`
# ---------------------------------------------------------------------------
#
# O `s3` e o UNICO item do curriculo que carrega o gabarito escondido
# (a palavra em branco e a RESPOSTA). O defeito: o payload PUBLICO do
# `s3` expunha a TRADUCAO dessa palavra em `can_do`, `support.topic_pt`,
# `support.topics_pt` (e `title`) — a resposta estava escrita no
# enunciado. Ex.: A1-U8, gabarito `weekend` -> "fim de semana"; o
# `can_do` = "Falar de gostos, lazer e planos de fim de semana".
#
# A correcao: o item e o passo do `s3` NAO carregam mais `can_do` /
# `topic_pt` / `topics_pt` (trocar a palavra em branco e IMPOSSIVEL em
# 7 das 9 unidades que vazavam — a traducao aparece no contexto curado
# da propria unidade — logo o caminho real e REMOVER o contexto). O `s3`
# continua servindo o ENUNCIADO: a frase-modelo com o branco + o banco
# de apoio + a pista de mecanismo.


def _sem_acento(texto):
    """Minúsculas, sem acento, com ESPAÇOS preservados (frase intacta).

    Os espaços viram fronteira de PALAVRA: é o que permite distinguir
    "plano" de "planos" e casar "fim de semana" como frase inteira.
    """
    import unicodedata

    t = unicodedata.normalize("NFKD", str(texto).casefold())
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    t = "".join(ch if ch.isalnum() else " " for ch in t)
    return re.sub(r"\s+", " ", t).strip()


def _como_palavra_inteira(texto, alvo):
    """True quando `alvo` (frase) aparece como PALAVRA(S) INTEIRA(S).

    "plano" NÃO casa com "planos" nem com "planejar"; "fim de semana"
    só casa como frase inteira (com as 3 palavras inteiras)."""
    if not alvo:
        return False
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(alvo) + r"(?![a-z0-9])", texto))


def _como_traducao_exata(texto, alvo):
    """True quando a tradução EXATA aparece no texto como frase inteira.

    A regra EXATA é a mesma da regra de PALAVRA INTEIRA (a tradução
    completa, com fronteiras de palavra) — a distincao está em que a
    tradução é comparada como um TODO ("fim de semana") e não palavra
    a palavra."""
    return _como_palavra_inteira(texto, alvo)


# Palavras funcionais do portugues: nao contam como "palavra de conteudo"
# na regra de PALAVRA INTEIRA (uma traducao como "fim de semana" nao
# pode casar com o "de" de qualquer frase em portugues).
_FUNCAO_PT = frozenset(
    """
    a o as os de do da dos das e em no na nos nas um uma uns umas
    para por com que se ao aos the of
    """.split()
)


def _palavras_de_conteudo(frase):
    """Palavras de CONTEUDO de uma frase (sem as funcionais)."""
    return [p for p in _sem_acento(frase).split() if p and p not in _FUNCAO_PT]


def _campos_de_texto(valor, prefixo=""):
    """Todos os (caminho, texto) de um payload serializável."""
    if isinstance(valor, dict):
        for k, v in valor.items():
            yield from _campos_de_texto(v, f"{prefixo}.{k}" if prefixo else str(k))
    elif isinstance(valor, list):
        for i, v in enumerate(valor):
            yield from _campos_de_texto(v, f"{prefixo}[{i}]")
    elif isinstance(valor, str):
        yield prefixo, valor


def _traducao_da_palavra_em_branco(unidade, item):
    """Tradução curada da palavra em branco do `s3` (None se não houver)."""
    alvo = str(item.get("expected_word", "")).casefold()
    for w in unidade["vocabulario"]:
        if str(w.get("en", "")).casefold() == alvo:
            return str(w.get("pt", "")) or None
    return None


def _vazamentos_do_s3():
    """Vazamentos observados no payload PUBLICO do `s3` de todas as unidades.

    Varre TODOS os campos de texto publicos do item `s3` E do passo `s3`
    das 34 unidades, procurando a tradução da palavra em branco:
      * por tradução EXATA (a tradução como substring); e
      * por PALAVRA INTEIRA (a tradução como token inteiro — "plano"
        NÃO casa com "planos" nem com "planejar").

    Devolve a lista de (unidade, campo, tradução, trecho).
    """
    achados = []
    for u in curriculum.all_units():
        passos = curriculum.unit_steps(u["id"])
        s3 = next(s for s in passos if s["step_id"].endswith("-s3"))
        bruto = s3["items"][0]
        traducao = _traducao_da_palavra_em_branco(u, bruto)
        if not traducao:
            continue
        alvo = _sem_acento(traducao)
        # as DUAS regras: traducao EXATA (a frase inteira, com fronteiras
        # de palavra) e PALAVRA INTEIRA (cada palavra de CONTEUDO da
        # traducao como token inteiro — "plano" nao casa com "planos").
        palavras = _palavras_de_conteudo(traducao)
        resposta = _sem_acento(bruto.get("expected_word", ""))
        for escopo, publico in (
            ("item", curriculum.public_item(bruto)),
            ("passo", curriculum.public_steps([s3])[0]),
        ):
            for caminho, texto in _campos_de_texto(publico, escopo):
                if caminho.startswith(f"{escopo}.support.word_bank["):
                    # o banco de apoio carrega a RESPOSTA em ingles por
                    # desenho (o aluno escolhe entre 4 palavras) — isso
                    # NAO e traducao vazada.
                    if _sem_acento(texto) == resposta:
                        continue
                normal = _sem_acento(texto)
                exato = _como_traducao_exata(normal, alvo)
                inteira = any(_como_palavra_inteira(normal, p) for p in palavras)
                if exato or inteira:
                    achados.append(
                        (
                            u["id"],
                            f"{escopo}.{caminho}",
                            traducao,
                            "exata" if exato else "palavra",
                            texto[:120],
                        )
                    )
    return achados


def test_s3_public_payload_never_leaks_the_translation_of_the_blank():
    """O payload PUBLICO do `s3` NAO pode conter a tradução da palavra em
    branco em NENHUM campo de texto — nas 34 unidades, item e passo.

    Varredura por tradução EXATA e por PALAVRA INTEIRA (a tradução como
    token inteiro, para "plano" não casar com "planos")."""
    vazamentos = _vazamentos_do_s3()
    assert vazamentos == [], vazamentos


def test_s3_leak_sweep_covers_every_unit_and_every_public_field():
    """A varredura do teste anterior é REAL: ela varre as 34 unidades,
    os 136 passos e os 238 itens — e a regra casa de fato (a tradução
    EXATA e a PALAVRA INTEIRA)."""
    unidades = curriculum.all_units()
    assert len(unidades) == 34
    assert sum(len(curriculum.unit_steps(u["id"])) for u in unidades) == 136
    assert (
        sum(len(s["items"]) for u in unidades for s in curriculum.unit_steps(u["id"]))
        == 238
    )
    # a regra casa: uma traducao injetada no payload publico E achada
    vazamento_falso = curriculum.public_item(
        curriculum._item_produzir_apoiado(curriculum.get_unit("A1-U8"))
    )
    vazamento_falso["can_do"] = "Falar de planos de fim de semana"
    achou = [
        (campo, texto)
        for campo, texto in _campos_de_texto(vazamento_falso, "item")
        if _como_traducao_exata(_sem_acento(texto), _sem_acento("fim de semana"))
    ]
    assert achou, "a varredura nao Casa: o teste passaria por uma razao errada"
    # e a PALAVRA INTEIRA distingue: "planos" nao casa com "plano"
    falso2 = curriculum.public_item(
        curriculum._item_produzir_apoiado(curriculum.get_unit("A1-U8"))
    )
    falso2["can_do"] = "Falar de planos"
    assert not [
        (campo, texto)
        for campo, texto in _campos_de_texto(falso2, "item")
        if _como_palavra_inteira(_sem_acento(texto), _sem_acento("plano"))
    ]
    # ... mas "plano" (singular) E achado
    falso3 = curriculum.public_item(
        curriculum._item_produzir_apoiado(curriculum.get_unit("A1-U8"))
    )
    falso3["can_do"] = "Falar de um plano"
    assert [
        (campo, texto)
        for campo, texto in _campos_de_texto(falso3, "item")
        if _como_palavra_inteira(_sem_acento(texto), _sem_acento("plano"))
    ]


def test_s3_item_and_step_carry_no_portuguese_context():
    """O item e o passo do `s3` NAO carregam `can_do`/`topic_pt`/
    `topics_pt` — é a REMOÇÃO do contexto curado que mata o vazamento
    (trocar a palavra em branco é impossível em 7 das 9 unidades que
    vazavam: a tradução aparece no próprio contexto da unidade)."""
    for u in curriculum.all_units():
        item = curriculum._item_produzir_apoiado(u)
        assert "can_do" not in item, u["id"]
        assert "topics_pt" not in item, u["id"]
        assert "topic_pt" not in item["support"], u["id"]
        assert "topics_pt" not in item["support"], u["id"]
        passo = next(
            s for s in curriculum.unit_steps(u["id"]) if s["step_id"].endswith("-s3")
        )
        assert "can_do" not in passo, u["id"]
        # ... e o `s3` continua servindo o ENUNCIADO
        assert item["prompt_en"].count("____") == 1, u["id"]
        assert item["support"]["phrase"] == item["prompt_en"], u["id"]
        assert item["support"]["word_bank"], u["id"]
        assert item["support"]["hint_pt"].strip(), u["id"]
        # os OUTROS passos mantem o `can_do` (comportamento inalterado)
        for s in curriculum.unit_steps(u["id"]):
            if s["step_id"].endswith("-s3"):
                continue
            assert s["can_do"] == u["can_do"], s["step_id"]


def test_s3_blank_word_is_never_a_cognate():
    """A palavra em branco NUNCA e um COGNATE (`online` -> "online").

    Num cognate a "tradução" do gabarito seria a própria palavra: o
    item perderia o sentido e o vazamento seria indistinguível do
    desenho do banco de apoio."""
    for u in curriculum.all_units():
        item = curriculum._item_produzir_apoiado(u)
        pt = _traducao_da_palavra_em_branco(u, item)
        assert pt is not None, u["id"]
        assert _sem_acento(pt) != _sem_acento(item["expected_word"]), (
            u["id"],
            item["expected_word"],
            pt,
        )


def test_s3_prefers_a_model_sentence_the_s2_does_not_use():
    """O `s3` prefere a frase-modelo que o `s2` NAO usa (índice >= 2).

    Onde a unidade tem frase alternativa com palavra do vocabulário, o
    `s3` usa a 3ª — as 19 unidades de reuso são o LIMITE DE CONTEÚDO
    (B1+ tem 2 frases e o `s2` usa as 2; A1-U4 tem 3 frases mas a 3ª
    não tem palavra do vocabulário)."""
    for u in curriculum.all_units():
        frases = list(u["frases_modelo"])
        idx = curriculum._s3_phrase_index(u)
        s2_usa = set(range(min(curriculum.STEP_ITEMS["s2"], len(frases))))
        tem_alternativa = any(
            i not in s2_usa
            and curriculum._frase_tem_vocab(frases[i], curriculum._vocab_by_en(u))
            for i in range(len(frases))
        )
        if tem_alternativa:
            assert idx not in s2_usa, (u["id"], idx)
        else:
            # limite de conteudo: o `s3` reusa a frase do `s2` — mas o
            # `item_id`/`step_id`/`kind` sao DISTINTOS (nao conta 2x)
            assert idx in s2_usa, (u["id"], idx)


def test_s3_and_s2_reuse_is_documented_as_a_content_limit():
    """O reuso frase `s2`/`s3` é o LIMITE DE CONTEÚDO do currículo curado.

    As unidades B1+ têm 2 frases modelo e o `s2` (volume fixo de 2
    itens) usa as DUAS — não há 3ª frase para o `s3`. O `item_id`, o
    `step_id` e o `kind` são distintos, logo a evidência NÃO conta duas
    vezes."""
    reuso = []
    for u in curriculum.all_units():
        frases = list(u["frases_modelo"])
        idx = curriculum._s3_phrase_index(u)
        s2_usa = set(range(min(curriculum.STEP_ITEMS["s2"], len(frases))))
        if idx in s2_usa:
            reuso.append(u["id"])
    # o limite e REAL (nao e um numero inventado): as unidades B1+ tem
    # 2 frases e A1-U4 tem a 3a sem palavra do vocabulario
    assert len(reuso) == 19, reuso
    for uid in reuso:
        u = curriculum.get_unit(uid)
        assert len(u["frases_modelo"]) == 2 or uid == "A1-U4", uid
    # e a distincao entre as DUAS tarefas e garantida
    for uid in reuso:
        passos = {
            s["step_id"].rsplit("-", 1)[-1]: s for s in curriculum.unit_steps(uid)
        }
        s2 = passos["s2"]["items"]
        s3 = passos["s3"]["items"]
        assert not ({i["item_id"] for i in s2} & {i["item_id"] for i in s3}), uid
        assert all(i["kind"] == "verificada" for i in s2), uid
        assert all(i["kind"] == "praticada" for i in s3), uid
        assert all(i["scoring"] == "closed" for i in s2), uid
        assert all(i["scoring"] == "open" for i in s3), uid


def test_s4_item_is_anchored_on_can_do_and_topics():
    unit = curriculum.get_unit("A1-U1")
    item = curriculum._item_produzir_livre(unit)
    assert item["kind"] == "praticada"
    assert item["can_do"] == unit["can_do"]
    assert item["topicos"] == unit["topicos_conversa"]


def test_s4_never_reuses_the_s3_scaffold_sentence():
    unit = curriculum.get_unit("A1-U1")
    s3 = curriculum._item_produzir_apoiado(unit)
    s4 = curriculum._item_produzir_livre(unit)
    assert s3["prompt_en"] != s4.get("prompt_en")
    assert s3["support"]["phrase"] != s4.get("prompt_en")


def test_s2_and_s3_never_share_an_item_id_or_a_step():
    """O `s2` (construir, fechada) e o `s3` (produzir com apoio, aberta)
    sao itens DISTINTOS: a evidencia e contada por `item_id` e o tipo do
    item e diferente — a producao guiada NAO entra na bateria da faixa.

    Nas unidades B1+ (2 frases modelo) o `s3` pode reusar a FRASE do
    `s2` — e limitacao do conteudo curado, nao do loader: o `item_id`,
    o `step_id`, o `kind` e o `scoring` sao sempre distintos."""
    for u in curriculum.all_units():
        steps = {s["step_id"].rsplit("-", 1)[-1]: s for s in curriculum.unit_steps(u["id"])}
        s2 = steps["s2"]["items"]
        s3 = steps["s3"]["items"]
        ids_s2 = {i["item_id"] for i in s2}
        ids_s3 = {i["item_id"] for i in s3}
        assert not (ids_s2 & ids_s3), u["id"]
        assert all(i["kind"] == "verificada" for i in s2), u["id"]
        assert all(i["kind"] == "praticada" for i in s3), u["id"]
        assert all(i["scoring"] == "closed" for i in s2), u["id"]
        assert all(i["scoring"] == "open" for i in s3), u["id"]


# ---------------------------------------------------------------------------
# (5) volume da tarefa `new`
# ---------------------------------------------------------------------------


def test_new_task_has_six_items():
    itens = curriculum.new_task_items("A1-U1")
    assert len(itens) == 6


def test_new_task_is_five_verified_plus_one_practiced():
    itens = curriculum.new_task_items("A1-U1")
    kinds = [i["kind"] for i in itens]
    assert kinds.count("verificada") == 5
    assert kinds.count("praticada") == 1


def test_new_task_excludes_s4():
    itens = curriculum.new_task_items("A1-U1")
    assert not any(i["step_id"].endswith("-s4") for i in itens)


def test_new_task_volume_is_six_for_every_unit():
    for u in curriculum.all_units():
        assert len(curriculum.new_task_items(u["id"])) == 6, u["id"]


# ---------------------------------------------------------------------------
# (6) determinismo
# ---------------------------------------------------------------------------


def test_unit_steps_is_deterministic_within_process():
    a = curriculum.unit_steps("B2-U4")
    b = curriculum.unit_steps("B2-U4")
    assert json.dumps(a, sort_keys=True, ensure_ascii=False) == json.dumps(
        b, sort_keys=True, ensure_ascii=False
    )


def test_unit_steps_is_deterministic_across_processes():
    """Duas chamadas em PROCESSOS SEPARADOS devolvem o mesmo JSON."""
    code = (
        "import json,sys;"
        f"sys.path.insert(0, {str(ROOT)!r});"
        "from app import curriculum;"
        "print(json.dumps(curriculum.unit_steps('B2-U4'), sort_keys=True, ensure_ascii=False))"
    )
    r1 = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    r2 = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert r1.stdout == r2.stdout
    assert json.loads(r1.stdout) == curriculum.unit_steps("B2-U4")


def test_all_units_order_is_stable():
    assert [u["id"] for u in curriculum.all_units()] == [
        u["id"] for u in curriculum.all_units()
    ]


def test_item_ids_do_not_depend_on_hash_randomization():
    """`PYTHONHASHSEED` diferente nao muda nada (nada de `set` na saida)."""
    code = (
        "import json,sys;"
        f"sys.path.insert(0, {str(ROOT)!r});"
        "from app import curriculum;"
        "print(json.dumps([s['items'] for s in curriculum.unit_steps('C1-U6')],"
        " sort_keys=True, ensure_ascii=False))"
    )
    outs = []
    for seed in ("0", "1", "12345"):
        r = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
            env={"PATH": "/usr/bin:/bin", "PYTHONHASHSEED": seed},
        )
        outs.append(r.stdout)
    assert outs[0] == outs[1] == outs[2]


# ---------------------------------------------------------------------------
# (7) placement publico
# ---------------------------------------------------------------------------


def test_placement_tasks_returns_eight_items():
    tasks = curriculum.placement_tasks()
    assert len(tasks) == 8
    assert [t["id"] for t in tasks] == ["p1", "p2", "p3", "p4", "p5", "p6", "p7", "p8"]


def test_placement_tasks_never_expose_answer_or_keywords():
    for t in curriculum.placement_tasks():
        assert "answer" not in t
        assert "keywords" not in t
        assert "answer_key" not in t


def test_placement_tasks_keep_prompt_and_options_untouched():
    raw = {t["id"]: t for t in RAW["placement"]}
    for t in curriculum.placement_tasks():
        assert t["prompt_en"] == raw[t["id"]]["prompt_en"]
        assert t["kind"] == raw[t["id"]]["kind"]
        if "options" in raw[t["id"]]:
            assert t["options"] == raw[t["id"]]["options"]
        else:
            assert "options" not in t


def test_placement_tasks_have_non_empty_gloss_pt():
    for t in curriculum.placement_tasks():
        assert t["gloss_pt"].strip()
        assert t["gloss_pt"]


def test_placement_gloss_prefers_curated_value():
    cur = _curriculo_minimo()
    cur["placement"][0]["gloss_pt"] = "Escolha o verbo correto."
    p = Path(curriculum.CURRICULUM_PATH)
    assert p.exists()
    # gloss curado wins; generico quando nao ha gloss no JSON
    task = {"id": "p1", "kind": "choice"}
    assert curriculum._gloss_pt(task) == curriculum._GLOSS_GENERICO["choice"]
    task["gloss_pt"] = "Escolha o verbo correto."
    assert curriculum._gloss_pt(task) == "Escolha o verbo correto."


# ---------------------------------------------------------------------------
# (8) content_for_prompt
# ---------------------------------------------------------------------------


def test_content_for_prompt_includes_the_model_sentence():
    unit = curriculum.get_unit("A1-U1")
    conteudo = curriculum.content_for_prompt("A1-U1")
    for frase in unit["frases_modelo"]:
        assert frase in json.dumps(conteudo, ensure_ascii=False)


def test_content_for_prompt_includes_at_least_eight_vocab_pairs():
    conteudo = curriculum.content_for_prompt("A1-U1")
    pares = [w for w in conteudo["vocabulario"] if w.get("en") and w.get("pt")]
    assert len(pares) >= 8


def test_content_for_prompt_carries_all_curated_fields():
    conteudo = curriculum.content_for_prompt("C1-U3")
    unit = curriculum.get_unit("C1-U3")
    assert conteudo["titulo"] == unit["titulo"]
    assert conteudo["can_do"] == unit["can_do"]
    assert conteudo["frases_modelo"] == unit["frases_modelo"]
    assert conteudo["topicos_conversa"] == unit["topicos_conversa"]
    assert len(conteudo["vocabulario"]) == len(unit["vocabulario"])


def test_content_for_prompt_raises_for_unknown_unit():
    with pytest.raises(KeyError):
        curriculum.content_for_prompt("ZZ-U1")


# ---------------------------------------------------------------------------
# (9) regra 19 — a chave nunca sai
# ---------------------------------------------------------------------------


def test_public_steps_remove_the_answer_key():
    steps = curriculum.public_steps(curriculum.unit_steps("A1-U1"))
    for s in steps:
        for item in s["items"]:
            assert "answer_key" not in item


def test_public_steps_keep_the_rest_of_the_item():
    bruto = curriculum.unit_steps("A1-U1")
    publico = curriculum.public_steps(bruto)
    assert [s["step_id"] for s in publico] == [s["step_id"] for s in bruto]
    assert [len(s["items"]) for s in publico] == [len(s["items"]) for s in bruto]
    for s, p in zip(bruto, publico):
        for item, pub in zip(s["items"], p["items"]):
            assert item["item_id"] == pub["item_id"]
            assert item["kind"] == pub["kind"]


def test_public_steps_do_not_mutate_the_source():
    steps = curriculum.unit_steps("A1-U1")
    antes = copy.deepcopy(steps)
    curriculum.public_steps(steps)
    assert steps == antes


# ---------------------------------------------------------------------------
# (10) cache — nunca serve conteudo velho
# ---------------------------------------------------------------------------


def test_cache_is_invalidated_when_the_file_changes(tmp_path):
    p = tmp_path / "curriculo.json"
    p.write_text(json.dumps(_curriculo_minimo()), encoding="utf-8")
    first = curriculum.load_curriculum(str(p))
    assert first["units"]["A1"][0]["titulo"] == "Titulo"

    cur = _curriculo_minimo()
    cur["units"]["A1"][0]["titulo"] = "Outro titulo"
    p.write_text(json.dumps(cur), encoding="utf-8")
    second = curriculum.load_curriculum(str(p))
    assert second["units"]["A1"][0]["titulo"] == "Outro titulo"


def test_cache_returns_equal_but_independent_objects(tmp_path):
    p = tmp_path / "curriculo.json"
    p.write_text(json.dumps(_curriculo_minimo()), encoding="utf-8")
    a = curriculum.load_curriculum(str(p))
    b = curriculum.load_curriculum(str(p))
    assert a == b
    assert a is not b
    a["units"]["A1"][0]["titulo"] = "mexido"
    assert curriculum.load_curriculum(str(p))["units"]["A1"][0]["titulo"] == "Titulo"


# ---------------------------------------------------------------------------
# (11) get_item — derivacao servidor-side
# ---------------------------------------------------------------------------


def test_get_item_finds_item_by_id():
    item = curriculum.get_item("A1-U1-s4-i1")
    assert item is not None
    assert item["step_id"] == "A1-U1-s4"
    assert item["kind"] == "praticada"


def test_get_item_returns_none_for_unknown_id():
    assert curriculum.get_item("A1-U1-s9-i1") is None


# ---------------------------------------------------------------------------
# (12) malformado / degradacao
# ---------------------------------------------------------------------------


def test_unit_with_missing_vocabulario_is_rejected_by_the_loader(tmp_path):
    """Uma unidade sem `vocabulario` NAO degrada em silencio: erro explicito."""
    cur = _curriculo_minimo()
    del cur["units"]["A1"][0]["vocabulario"]
    p = tmp_path / "curriculo.json"
    p.write_text(json.dumps(cur), encoding="utf-8")
    with pytest.raises(ValueError) as exc:
        curriculum.load_curriculum(str(p))
    assert "vocabulario" in str(exc.value)


def test_unit_with_missing_frases_modelo_is_rejected(tmp_path):
    cur = _curriculo_minimo()
    del cur["units"]["A1"][0]["frases_modelo"]
    p = tmp_path / "curriculo.json"
    p.write_text(json.dumps(cur), encoding="utf-8")
    with pytest.raises(ValueError):
        curriculum.load_curriculum(str(p))


def test_loader_never_uses_datetime_now():
    """Nao existe relogio no loader (o tempo e injetavel em quem consumir)."""
    src = (ROOT / "app" / "curriculum.py").read_text(encoding="utf-8")
    assert "datetime" not in src
    assert "time.time" not in src


def test_loader_has_no_mutable_global_state():
    """O cache e interno e protegido por lock; nenhum estado global
    MUTAVEL e exposto (o consumidor nao pode corromper o loader).

    Le a AST do modulo: todo nomes de nivel de modulo tem de ser
    constante (imutavel) ou interno (prefixo `_`)."""
    import ast

    src = (ROOT / "app" / "curriculum.py").read_text(encoding="utf-8")
    arvore = ast.parse(src)
    exported = []
    for no in arvore.body:
        if isinstance(no, ast.Assign):
            for alvo in no.targets:
                if isinstance(alvo, ast.Name):
                    exported.append(alvo.id)
        elif isinstance(no, ast.AnnAssign) and isinstance(no.target, ast.Name):
            exported.append(no.target.id)
    for nome in exported:
        if nome.startswith("_"):
            continue
        # constante = nome em CAIXA ALTA (ou Path, que e imutavel)
        assert nome.isupper() or nome == "CURRICULUM_PATH", (
            f"estado global mutavel exposto: {nome}"
        )
    # e o cache interno NAO pode ser reescrito pelo consumidor
    assert curriculum._CACHE is not None
    assert curriculum._CACHE_LOCK is not None


def test_cache_clear_leaves_the_loader_working():
    """`clear_cache()` limpa o cache e o loader volta a funcionar."""
    curriculum.clear_cache()
    assert len(curriculum.all_units()) == 34
    curriculum.clear_cache()
    assert len(curriculum.all_units()) == 34


def test_error_family_key_is_always_present_and_nullable():
    """`error_family` e OPCIONAL (`str | None`): a chave existe sempre e
    vale `None` quando o conteudo curado nao define familia."""
    for u in curriculum.all_units():
        for s in curriculum.unit_steps(u["id"]):
            for item in s["items"]:
                assert "error_family" in item
                assert item["error_family"] is None or isinstance(item["error_family"], str)


def test_step_ids_are_never_the_bare_step_label():
    """O `step_id` gravado e SEMPRE o completo (`<unit_id>-s<n>`) — o
    rotulo cru (`s1`..`s4`) nunca vira id."""
    for u in curriculum.all_units():
        for s in curriculum.unit_steps(u["id"]):
            assert s["step_id"] == f"{u['id']}-{s['step_id'].rsplit('-', 1)[-1]}"
            assert s["step_id"].startswith(f"{u['id']}-s")
            assert s["step_id"] not in ("s1", "s2", "s3", "s4")
            for item in s["items"]:
                assert item["step_id"] == s["step_id"]


def test_item_ids_are_unique_across_the_whole_curriculum():
    """Nenhum `item_id` colide entre unidades/passos."""
    ids = [
        i["item_id"]
        for u in curriculum.all_units()
        for s in curriculum.unit_steps(u["id"])
        for i in s["items"]
    ]
    assert len(ids) == len(set(ids)) == 34 * 7
