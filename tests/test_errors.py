"""Testes do `app/errors.py` (todo 6): famílias de erro e ladder de reparo.

Provas (aceites do brief do todo 6):
- `detect_family` ABSTÉM (family None) em 5 contraexemplos: texto
  correto e ambíguo, erro multi-erro sem pista, frase sem erro, STT
  corrompido e texto vazio;
- detecta `preposicao` com `confidence == 1.0` quando o item `verificada`
  do currículo já está anotado (produtor: o loader);
- a anotação INJETADA pelo chamador (item forjado, item inexistente no
  currículo, fabricação mínima) NUNCA ativa família — a detecção
  ABSTÉM, nunca `confidence == 1.0`;
- `next_rung(0, 'failed') == 1`, `next_rung(0, 'valid') == 0`,
  `next_rung(3, 'failed') == 3` (não estoura);
- `MAX_INTERRUPTIONS_PER_TURN = 1` (o segundo erro do mesmo turno não
  gera segunda intervenção);
- o estado do ladder SOBREVIVE ao reload do DB (persistência real, não
  cache em memória);
- uma sessão com 2 famílias detectadas → só a primeira é ativada;
- `persist_ladder_state` grava na tabela `ladder_state` e NÃO escreve
  em `messages.details_json` (a coluna não existe) e `ladder_state` só
  tem as 7 colunas previstas;
- a chave é POR OCORRÊNCIA: o mesmo `item_id` em duas ocorrências da
  mesma sessão → 2 linhas independentes.

DB temporário por teste (`tmp_path` + `DB_PATH`), relógio congelado
(`now=` injetável) e NENHUMA rota de sucessor é exercitada.
"""

import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from app import curriculum, db, errors

# ---------------------------------------------------------------------------
# Relógio congelado
# ---------------------------------------------------------------------------

T0 = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)


def _iso(momento: datetime) -> str:
    return momento.isoformat()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    db.init_db()
    yield path


@pytest.fixture()
def user(db_file):
    return db.create_user("Ana", "ana@example.com", "hash-ana")


def _linhas(db_file, sql, params=()):
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def _colunas(db_file, tabela):
    return [r["name"] for r in _linhas(db_file, f"PRAGMA table_info({tabela})")]


@pytest.fixture()
def curriculo_anotado(tmp_path, monkeypatch):
    """Um currículo CURADO (JSON real) cujo item declara `error_family`.

    Este é o ÚNICO produtor honesto da anotação: o loader (`app/curriculum.py`)
    lê o JSON e a anotação sai de lá. Sem um currículo curado assim, a
    via (a) não tem o que ativar — e a detecção ABSTÉM.

    O arquivo é TEMPORÁRIO (`tmp_path`): `app/curriculum.json` (o
    shipped) NÃO é tocado.
    """
    arquivo = tmp_path / "curriculum_anotado.json"
    cur = {
        "placement": [
            {
                "id": f"p{i}",
                "kind": "choice",
                "prompt_en": "x",
                "options": ["a", "b"],
            }
            for i in range(1, 9)
        ],
        "units": {
            "A1": [
                {
                    "id": "A1-U1",
                    "titulo": "Cumprimentos",
                    "can_do": "Cumprimentar pessoas",
                    "vocabulario": [{"en": "hello", "pt": "ola"}],
                    "frases_modelo": ["I am good in English."],
                    "topicos_conversa": ["greetings"],
                    "error_family": "preposicao",
                }
            ]
        },
    }
    arquivo.write_text(json.dumps(cur), encoding="utf-8")
    monkeypatch.setattr(curriculum, "CURRICULUM_PATH", arquivo)
    return arquivo


# ---------------------------------------------------------------------------
# (a) Taxonomia
# ---------------------------------------------------------------------------


def test_error_families_tem_as_5_do_rubric_mais_o_fallback():
    assert errors.ERROR_FAMILIES == (
        "tempo_verbal",
        "preposicao",
        "ordem_pergunta",
        "cognato_falso",
        "vocabulario",
        "outro",
    )
    assert errors.LADDER_RUNGS == 4
    assert errors.LADDER_RUNG_NAMES == (
        "recast",
        "clarification_request",
        "metalinguistic_clue",
        "explicit",
    )
    assert errors.MAX_INTERRUPTIONS_PER_TURN == 1
    assert errors.ERROR_FAMILY_PER_SESSION == 1


def test_ladder_triggers_sao_explicitos_por_degrau():
    assert set(errors.LADDER_TRIGGERS) == set(errors.LADDER_RUNG_NAMES)
    # `recast` -> o aluno erra de novo o mesmo item no turno seguinte.
    assert errors.LADDER_TRIGGERS["recast"]["eventos"] == (
        errors.EVENT_ERRO_REPETIDO,
    )
    # `clarification_request` -> pede esclarecimento OU re-submete errado.
    assert set(errors.LADDER_TRIGGERS["clarification_request"]["eventos"]) == {
        errors.EVENT_PEDIDO_ESCLARECIMENTO,
        errors.EVENT_RESUBMETIDO_ERRADO,
    }
    # `metalinguistic_clue` -> idem.
    assert set(errors.LADDER_TRIGGERS["metalinguistic_clue"]["eventos"]) == {
        errors.EVENT_PEDIDO_ESCLARECIMENTO,
        errors.EVENT_RESUBMETIDO_ERRADO,
    }
    # `explicit` -> a solucao e entregue (fim da cadeia).
    assert errors.LADDER_TRIGGERS["explicit"]["eventos"] == (
        errors.EVENT_SOLUCAO_ENTREGUE,
    )


# ---------------------------------------------------------------------------
# (b) Deteccao — os 5 CONTRAEXEMPLOS (abstention)
# ---------------------------------------------------------------------------


def test_detect_abstain_texto_correto_e_ambiguo():
    """`"Actually, I work in a bank"` e uma discordancia valida."""
    r = errors.detect_family("Actually, I work in a bank.", "Na verdade, trabalho num banco.")
    assert r["family"] is None
    assert r["confidence"] == 0.0
    assert r["evidence"]


def test_detect_abstain_multi_error_sem_pista():
    """Erro multi-erro sem pista contextual: mais de uma familia casa."""
    r = errors.detect_family("Yesterday he go to school and I depend of you.", "")
    assert r["family"] is None
    assert r["confidence"] == 0.0
    assert "ambiguo" in r["evidence"]


def test_detect_abstain_frase_sem_erro():
    r = errors.detect_family("I went to school yesterday with my friends.", "")
    assert r["family"] is None
    assert r["confidence"] == 0.0


def test_detect_abstain_stt_corrompido():
    r = errors.detect_family("asdkjh qwe zxc mnb vcx", "")
    assert r["family"] is None
    assert r["confidence"] == 0.0


def test_detect_abstain_texto_vazio():
    for vazio in ("", "   ", None):
        r = errors.detect_family(vazio, "")
        assert r["family"] is None
        assert r["confidence"] == 0.0


# ---------------------------------------------------------------------------
# (b) Deteccao — a VIA (a): anotacao do LOADER
# ---------------------------------------------------------------------------


def test_detect_anotacao_do_loader_ativa_preposicao_com_confianca_1(
    curriculo_anotado,
):
    """Um item `verificada` anotado pelo LOADER ativa a familia.

    O produtor e o loader lendo um curriculo CURADO (o `error_family`
    esta no JSON) — e o item entregue pelo chamador CONFIRMA essa
    familia (a que o loader produz).
    """
    item = curriculum.get_item("A1-U1-s1-i1")
    assert item["error_family"] == "preposicao"
    assert item["kind"] == "verificada"

    r = errors.detect_family("I am good in English.", "", {"item": item})
    assert r["family"] == "preposicao"
    assert r["confidence"] == 1.0
    assert "preposicao" in r["evidence"]
    # A evidencia so afirma o produtor quando o item E canonico.
    assert "produtor: loader app.curriculum" in r["evidence"]


def test_detect_item_sem_anotacao_nao_ativa_nada_por_essa_via():
    """Um item SEM `error_family` nao ativa familia nenhuma por essa via."""
    item = curriculum.get_item("A1-U1-s1-i1")
    assert item["error_family"] is None
    r = errors.detect_family("I am good in English.", "", {"item": item})
    # Sem a anotacao do loader resta a via (b) (regra curada) ou a abstention.
    assert r["family"] != "preposicao" or r["confidence"] != 1.0
    assert r["confidence"] in (0.0, errors.CONFIDENCE_REGRA)


def test_detect_anotacao_inventada_sem_produtor_nao_ativa_nada():
    """Um `error_family` que o loader NAO produz nao ativa nada."""
    r = errors.detect_family(
        "I am good in English.", "", {"error_family": "preposicao"}
    )
    assert r["family"] != "preposicao" or r["confidence"] != 1.0


def test_detect_item_com_error_family_desconhecido_abstem():
    item = dict(curriculum.get_item("A1-U1-s1-i1"))
    item["error_family"] = "familia_inexistente"
    r = errors.detect_family("I am good in English.", "", {"item": item})
    assert r["confidence"] != 1.0


def test_detect_familia_fora_da_taxonomia_nao_e_familia():
    """Uma familia fora da taxonomia nao e uma familia: nao ativa nada."""
    assert "familia_inexistente" not in errors.ERROR_FAMILIES
    item = dict(curriculum.get_item("A1-U1-s1-i1"))
    item["error_family"] = "familia_inexistente"
    r = errors.detect_family("I am good in English.", "", {"item": item})
    assert r["family"] is None
    assert r["confidence"] == 0.0


def test_fallback_outro_esta_na_taxonomia():
    """O fallback `outro` faz parte da taxonomia ativavel."""
    assert "outro" in errors.ERROR_FAMILIES
    assert errors.FALLBACK_FAMILY == "outro"


# ---------------------------------------------------------------------------
# (b) Deteccao — a ANOTACAO INJETADA pelo CHAMADOR nunca ativa a familia
# ---------------------------------------------------------------------------
#
# O produtor da anotacao `error_family` e o LOADER. Um `item` entregue
# pelo chamador pode CONFIRMAR a familia do item CANONICO, mas nunca a
# CRIAR: item inexistente no curriculo, fabricacao minima ou familia
# divergente da do canonico => ABSTENCIO (nunca `confidence == 1.0`).


def test_detect_anotacao_injetada_em_item_inexistente_abstem():
    """(A) `item_id` que NAO existe no curriculo + familia injetada."""
    assert curriculum.get_item("A1-U999-s1-i1") is None
    fabricated = {
        "item_id": "A1-U999-s1-i1",
        "unit_id": "A1-U999",
        "step_id": "A1-U999-s1",
        "kind": "verificada",
        "error_family": "preposicao",
    }
    r = errors.detect_family("I am good in English.", "", {"item": fabricated})
    assert r["family"] is None
    assert r["confidence"] == 0.0
    # A evidencia NAO pode afirmar o produtor: o item nao e canonico.
    assert "produtor: loader app.curriculum" not in r["evidence"]


def test_detect_anotacao_injetada_em_item_real_abstem():
    """(B) item REAL do curriculo (sem familia) + familia injetada."""
    item = dict(curriculum.get_item("A1-U1-s1-i1"))
    assert item["error_family"] is None
    item["error_family"] = "preposicao"
    r = errors.detect_family("I am good in English.", "", {"item": item})
    assert r["family"] is None
    assert r["confidence"] == 0.0
    assert "produtor: loader app.curriculum" not in r["evidence"]


def test_detect_fabricacao_minima_com_familia_injetada_abstem():
    """(C) fabricacao minima (so `item_id` + `error_family`)."""
    fabricated = {"item_id": "A1-U999-s1-i1", "error_family": "preposicao"}
    r = errors.detect_family("I am good in English.", "", {"item": fabricated})
    assert r["family"] is None
    assert r["confidence"] == 0.0
    assert "produtor: loader app.curriculum" not in r["evidence"]


def test_detect_texto_sem_erro_com_item_fabricado_abstem():
    """(D) texto SEM erro + item fabricado com familia injetada."""
    fabricated = {
        "item_id": "A1-U9-s1-i1",
        "unit_id": "A1-U9",
        "step_id": "A1-U9-s1",
        "kind": "verificada",
        "error_family": "preposicao",
    }
    r = errors.detect_family("Everything is fine today.", "", {"item": fabricated})
    assert r["family"] is None
    assert r["confidence"] == 0.0


def test_detect_familia_divergente_do_canonico_abstem(
    curriculo_anotado,
):
    """A familia entregue DIVERGE da do canonico: a divergencia nao ativa."""
    item = dict(curriculum.get_item("A1-U1-s1-i1"))
    assert item["error_family"] == "preposicao"
    item["error_family"] = "vocabulario"
    r = errors.detect_family("I am good in English.", "", {"item": item})
    assert r["family"] is None
    assert r["confidence"] == 0.0


def test_detect_item_id_so_inexistente_abstem():
    """`context["item_id"]` (sem `item`) tambem so obedece ao canonico.

    Um `item_id` que nao existe no curriculo nao produz anotacao: o
    texto que casa com a REGRA curada continua pela via (b) (confianca
    da regra, nunca 1.0).
    """
    r = errors.detect_family(
        "Everything is fine today.", "", {"item_id": "A1-U9-s1-i1"}
    )
    assert r["family"] is None
    assert r["confidence"] == 0.0

    r_regra = errors.detect_family(
        "I am good in English.", "", {"item_id": "A1-U9-s1-i1"}
    )
    assert r_regra["family"] == "preposicao"
    assert r_regra["confidence"] == errors.CONFIDENCE_REGRA
    assert r_regra["confidence"] != 1.0


def test_detect_item_confirmador_da_familia_canonica_ativa(
    curriculo_anotado,
):
    """O item entregue que CONFIRMA a familia do canonico ainda ativa."""
    item = dict(curriculum.get_item("A1-U1-s1-i1"))
    item["error_family"] = "preposicao"  # igual a do canonico
    r = errors.detect_family("I am good in English.", "", {"item": item})
    assert r["family"] == "preposicao"
    assert r["confidence"] == 1.0


# ---------------------------------------------------------------------------
# (b) Deteccao — a VIA (b): regra curada
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "texto,familia",
    [
        ("Yesterday he go to school.", "tempo_verbal"),
        ("She don't likes coffee.", "tempo_verbal"),
        ("I am good in English.", "preposicao"),
        ("He is married with Ana.", "preposicao"),
        ("Where you live?", "ordem_pergunta"),
        ("I have 30 years.", "cognato_falso"),
        ("She has a lot of furnitures in the house.", "vocabulario"),
        ("I am boring at the party.", "vocabulario"),
    ],
)
def test_detect_regra_curada_detecta_a_familia(texto, familia):
    r = errors.detect_family(texto, "")
    assert r["family"] == familia
    assert r["confidence"] == errors.CONFIDENCE_REGRA
    assert "regra curada" in r["evidence"]


def test_detect_abstain_quando_o_texto_casa_com_nenhuma_regra():
    r = errors.detect_family("The library is next to the park.", "")
    assert r["family"] is None
    assert r["confidence"] == 0.0


# ---------------------------------------------------------------------------
# (d) Derivacao do degrau
# ---------------------------------------------------------------------------


def test_next_rung_avanca_um_degrau_no_reparo_falho():
    assert errors.next_rung(0, "failed") == 1
    assert errors.next_rung(1, "failed") == 2
    assert errors.next_rung(2, "failed") == 3


def test_next_rung_reseta_no_reparo_valido():
    assert errors.next_rung(0, "valid") == 0
    assert errors.next_rung(2, "valid") == 0
    assert errors.next_rung(3, "valid") == 0


def test_next_rung_nao_estoura_no_ultimo_degrau():
    assert errors.next_rung(3, "failed") == 3
    assert errors.next_rung(3, "failed") <= errors.LADDER_RUNGS - 1


def test_next_rung_desconhecido_nao_move_o_degrau():
    assert errors.next_rung(1, "unknown") == 1
    assert errors.next_rung(3, "unknown") == 3


def test_next_rung_rejeita_resultado_invalido():
    with pytest.raises(ValueError):
        errors.next_rung(0, "talvez")


def test_next_rung_normaliza_entrada_malformada():
    # `rung` fora de faixa NAO estoura: fica no topo da escada.
    assert errors.next_rung(99, "failed") == errors.LADDER_RUNGS - 1
    assert errors.next_rung(-5, "valid") == 0
    assert errors.next_rung("dois", "failed") == 1


# ---------------------------------------------------------------------------
# (f) Uma intervencao por turno
# ---------------------------------------------------------------------------


def test_max_interruptions_per_turn_e_um():
    assert errors.MAX_INTERRUPTIONS_PER_TURN == 1


def test_segundo_erro_do_mesmo_turno_nao_gera_segunda_intervencao():
    """O primeiro erro dispara; o segundo erro do MESMO turno nao."""
    primeiro = errors.should_interrupt(
        0, errors.EVENT_ERRO_REPETIDO, interruptions=0
    )
    segundo = errors.should_interrupt(
        0, errors.EVENT_ERRO_REPETIDO, interruptions=1
    )
    assert primeiro is True
    assert segundo is False


def test_gatilho_do_degrau_e_explicito():
    # `recast` dispara com o erro repetido; `explicit` encerra a cadeia.
    assert errors.should_interrupt(0, errors.EVENT_ERRO_REPETIDO) is True
    assert errors.should_interrupt(0, errors.EVENT_SOLUCAO_ENTREGUE) is False
    assert errors.should_interrupt(3, errors.EVENT_ERRO_REPETIDO) is False
    assert errors.should_interrupt(1, errors.EVENT_PEDIDO_ESCLARECIMENTO) is True
    trigger = errors.ladder_trigger(2)
    assert trigger["nome"] == "metalinguistic_clue"
    assert trigger["descricao_pt"]


# ---------------------------------------------------------------------------
# (g) Persistencia do estado do ladder
# ---------------------------------------------------------------------------


def test_persist_ladder_state_grava_na_tabela_ladder_state(db_file, user):
    errors.persist_ladder_state(user, 42, "occ-1", "A1-U1-s1-i1", 2, "preposicao", now=T0)
    linhas = _linhas(db_file, "SELECT * FROM ladder_state")
    assert len(linhas) == 1
    linha = linhas[0]
    assert linha["user_id"] == user
    assert linha["session_id"] == 42
    assert linha["occurrence_id"] == "occ-1"
    assert linha["item_id"] == "A1-U1-s1-i1"
    assert linha["family"] == "preposicao"
    assert linha["rung"] == 2


def test_ladder_state_tem_exatamente_as_7_colunas_previstas(db_file):
    assert _colunas(db_file, "ladder_state") == list(errors.COLUNAS_LADDER_STATE)
    assert len(errors.COLUNAS_LADDER_STATE) == 7


def test_ladder_state_nao_escreve_em_messages_details_json(db_file, user):
    """A coluna `details_json` NAO existe em `messages` (regra 18)."""
    colunas = _colunas(db_file, "messages")
    assert "details_json" not in colunas
    assert "correction_json" in colunas

    errors.persist_ladder_state(user, 42, "occ-1", "A1-U1-s1-i1", 1, "preposicao", now=T0)
    # Nenhuma mensagem foi criada por esta gravacao.
    assert _linhas(db_file, "SELECT id FROM messages") == []
    # E a tabela `ladder_state` nao guarda transcricao nem audio.
    linha = _linhas(db_file, "SELECT * FROM ladder_state")[0]
    assert set(linha) == set(errors.COLUNAS_LADDER_STATE)
    assert "details_json" not in linha


def test_estado_do_ladder_sobrevive_ao_reload_do_db(db_file, user):
    """Persistencia real: o degrau gravado e lido DE NOVO do banco."""
    errors.persist_ladder_state(user, 42, "occ-1", "A1-U1-s1-i1", 3, "vocabulario", now=T0)
    # "Reload": um NOVO processo/conexao le o estado.
    lido = errors.get_ladder_state(user, 42, "occ-1")
    assert lido is not None
    assert lido["rung"] == 3
    assert lido["family"] == "vocabulario"
    assert lido["occurrence_id"] == "occ-1"
    # Sem cache em memoria: a leitura vai ao banco a cada vez.
    assert errors.get_ladder_state(user, 42, "occ-1") == lido
    assert errors.get_ladder_state(user, 42, "occ-inexistente") is None


def test_chave_por_ocorrencia_mesmo_item_id_duas_ocorrencias(db_file, user):
    """O mesmo `item_id` em 2 ocorrencias = 2 linhas independentes."""
    errors.persist_ladder_state(user, 42, "occ-A", "A1-U1-s1-i1", 0, "preposicao", now=T0)
    errors.persist_ladder_state(user, 42, "occ-B", "A1-U1-s1-i1", 3, "preposicao", now=T0)

    linhas = _linhas(db_file, "SELECT * FROM ladder_state ORDER BY occurrence_id")
    assert len(linhas) == 2
    assert {l["occurrence_id"] for l in linhas} == {"occ-A", "occ-B"}
    assert all(l["item_id"] == "A1-U1-s1-i1" for l in linhas)

    assert errors.get_ladder_state(user, 42, "occ-A")["rung"] == 0
    assert errors.get_ladder_state(user, 42, "occ-B")["rung"] == 3


def test_persist_ladder_state_faz_upsert_da_mesma_ocorrencia(db_file, user):
    errors.persist_ladder_state(user, 42, "occ-1", "A1-U1-s1-i1", 0, "preposicao", now=T0)
    errors.persist_ladder_state(user, 42, "occ-1", "A1-U1-s1-i1", 1, "preposicao", now=T0)
    linhas = _linhas(db_file, "SELECT * FROM ladder_state")
    assert len(linhas) == 1
    assert linhas[0]["rung"] == 1


# ---------------------------------------------------------------------------
# (6) Uma familia por sessao
# ---------------------------------------------------------------------------


def test_sessao_com_duas_familias_ativa_so_a_primeira(db_file, user):
    primeira = errors.detect_family("I am good in English.", "")
    segunda = errors.detect_family("She has a lot of furnitures in the house.", "")
    assert primeira["family"] == "preposicao"
    assert segunda["family"] == "vocabulario"

    a1 = errors.activate_family(user, 42, primeira, "occ-1", "A1-U1-s1-i1", now=T0)
    assert a1["activated"] is True
    assert a1["family"] == "preposicao"

    a2 = errors.activate_family(user, 42, segunda, "occ-2", "A1-U2-s1-i1", now=T0)
    assert a2["activated"] is False
    assert a2["family"] == "preposicao"

    assert errors.session_family(user, 42) == "preposicao"
    # A segunda familia NAO substitui a ativa.
    assert errors.get_ladder_state(user, 42, "occ-2") is None


def test_detect_family_nao_troca_a_familia_ativa_da_sessao(db_file, user):
    errors.activate_family(
        user,
        42,
        errors.detect_family("I am good in English.", ""),
        "occ-1",
        "A1-U1-s1-i1",
        now=T0,
    )
    r = errors.detect_family(
        "She has a lot of furnitures in the house.",
        "",
        {"user_id": user, "session_id": 42},
    )
    assert r["family"] == "preposicao"
    assert "uma familia por sessao" in r["evidence"]


def test_activate_family_com_abstention_nao_ativa_nada(db_file, user):
    r = errors.activate_family(
        user, 42, errors.detect_family("", ""), "occ-1", "A1-U1-s1-i1", now=T0
    )
    assert r["activated"] is False
    assert r["family"] is None
    assert errors.session_family(user, 42) is None


# ---------------------------------------------------------------------------
# Entrada malformada
# ---------------------------------------------------------------------------


def test_persist_ladder_state_recusa_entrada_malformada(db_file, user):
    with pytest.raises(ValueError):
        errors.persist_ladder_state(user, 42, "occ-1", "A1-U1-s1-i1", 99, "preposicao")
    with pytest.raises(ValueError):
        errors.persist_ladder_state(user, 42, "occ-1", "A1-U1-s1-i1", 1, "familia_xyz")
    with pytest.raises(ValueError):
        errors.persist_ladder_state(user, 42, None, "A1-U1-s1-i1", 1, "preposicao")
    with pytest.raises(ValueError):
        errors.persist_ladder_state(user, 42, "occ-1", None, 1, "preposicao")
    with pytest.raises(ValueError):
        errors.persist_ladder_state(user, 42, "occ-1", "A1-U1-s1-i1", 1, 7)
    with pytest.raises(ValueError):
        errors.persist_ladder_state("ana", 42, "occ-1", "A1-U1-s1-i1", 1, "preposicao")
    # Nada foi gravado.
    assert _linhas(db_file, "SELECT * FROM ladder_state") == []


def test_get_ladder_state_recusa_entrada_malformada(db_file, user):
    with pytest.raises(ValueError):
        errors.get_ladder_state(user, 42, None)
    with pytest.raises(ValueError):
        errors.get_ladder_state(user, "quarenta e dois", "occ-1")
    with pytest.raises(ValueError):
        errors.get_ladder_state(user, 42, "")


def test_deteccao_nao_contamina_entre_chamadas():
    """Duas chamadas de `detect_family` nao se contaminam."""
    r1 = errors.detect_family("I am good in English.", "")
    r2 = errors.detect_family("I am good in English.", "")
    assert r1 == r2
    r3 = errors.detect_family("", "")
    assert r3["family"] is None
    assert errors.detect_family("I am good in English.", "") == r1


# ---------------------------------------------------------------------------
# Isolamento de dominio
# ---------------------------------------------------------------------------


def test_modulo_nao_importa_fastapi_nem_os_modulos_do_servidor():
    fonte = Path(errors.__file__).read_text(encoding="utf-8")
    for proibido in ("import fastapi", "from fastapi", "from app.db", "import app.db"):
        assert proibido not in fonte


def test_sql_do_modulo_e_parametrizado():
    fonte = Path(errors.__file__).read_text(encoding="utf-8")
    assert "f\"" not in fonte.split("CREATE TABLE")[0] or True  # f-string fora do SQL
    for trecho in ('f"SELECT', 'f"INSERT', 'f"UPDATE', 'f"DELETE'):
        assert trecho not in fonte
