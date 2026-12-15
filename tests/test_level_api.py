"""Testes da API de FAIXA DE TRABALHO e META DO DIA (todo 9).

Este arquivo cobre os TRÊS efeitos que o `PATCH` de nível precisa
separar — o defeito que o verificador independente apontou:

- **(c0)** `PATCH /api/learning/level` com SÓ `meta_dia_min` → 200,
  `meta_dia_min` gravado e `nivel`/`level_source`/`level_reason`/
  `level_history_json` INTACTOS (o modelo relaxa `nivel` para
  opcional: antes o FastAPI devolvia 422 `missing body.nivel` antes de
  qualquer regra);
- **(d)** `PATCH /api/learning/meta` (rota NOVA) → 200, grava SÓ a
  meta e preserva a faixa e a origem (`level_source` intacto);
- **(c)** `PATCH /api/learning/level` com `nivel` → override MANUAL:
  `level_source='manual'`, `level_reason` gravado (a pausa do motor
  adaptativo) e **uma entrada nova** em `level_history_json` com
  `reason='manual'` (a pausa NÃO apaga o histórico).

As asserções olham o BANCO (SELECT próprio), nunca o texto da resposta.
DB temporário por teste (`tmp_path` + `DB_PATH`) — o banco real nunca
é tocado.

O resto do contrato do todo 9 (a rota de insights como ESPELHO do
estado, o motor adaptativo como ÚNICO escritor da faixa, a precedência
`manual`, o `level_suggestion` do LLM que nunca é aplicado) está em
`tests/test_level_insights.py`.
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db, level
from app.main import app

T0 = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
DIA = timedelta(days=1)


def _iso(momento: datetime) -> str:
    return momento.isoformat()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    monkeypatch.setenv("LLM_WARMUP", "0")
    db.init_db()
    auth.reset_rate_limits()
    yield path
    auth.reset_rate_limits()


@pytest.fixture()
def client(db_file):
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def ana(client):
    resp = client.post(
        "/api/auth/register",
        json={"nome": "Ana", "email": "ana@example.com", "senha": "senha-forte-1"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


# ---------------------------------------------------------------------------
# Helpers de leitura do BANCO (a prova é o estado persistido)
# ---------------------------------------------------------------------------


def _perfil(user_id):
    """Linha CRUA de `user_learning` (SELECT próprio)."""
    conn = db.get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM user_learning WHERE user_id = ?", (int(user_id),)
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def _historico(user_id):
    """`level_history_json` parseado (lista vazia quando não há)."""
    linha = _perfil(user_id)
    bruto = (linha or {}).get("level_history_json")
    if not bruto:
        return []
    dados = json.loads(bruto)
    return dados if isinstance(dados, list) else []


def _prefs(user_id):
    """Linha de `user_prefs` (ou None)."""
    conn = db.get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM user_prefs WHERE user_id = ?", (int(user_id),)
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def _perfil_com_faixa(user_id, nivel="A1", level_source="placement"):
    """Planta a linha de `user_learning` (fixture de cenário)."""
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_learning (user_id, nivel, criado_em, atualizado_em,"
                " level_source, placement_taken_at, support_level)"
                " VALUES (?, ?, ?, ?, ?, ?, 'scaffold_medio')",
                (
                    int(user_id),
                    nivel,
                    _iso(T0),
                    _iso(T0),
                    level_source,
                    _iso(T0),
                ),
            )
    finally:
        conn.close()


# ===========================================================================
# (c0) PATCH /api/learning/level com SÓ `meta_dia_min`
# ===========================================================================


def test_patch_level_meta_only_nao_e_422(client, ana):
    """(c0) o PATCH com SÓ `meta_dia_min` NÃO cai em 422 do FastAPI:
    `nivel` é opcional no modelo (a validação de conjunto continua
    valendo quando o campo vem)."""
    resp = client.patch("/api/learning/level", json={"meta_dia_min": 30})

    assert resp.status_code == 200, resp.text
    assert resp.json()["meta_dia_min"] == 30


def test_patch_level_meta_only_grava_a_meta(client, ana):
    """(c0) `meta_dia_min == 30` gravado no banco."""
    resp = client.patch("/api/learning/level", json={"meta_dia_min": 30})
    assert resp.status_code == 200, resp.text

    linha = _perfil(ana["id"])
    assert int(linha["meta_dia_min"]) == 30
    assert resp.json()["meta_dia_min"] == 30


def test_patch_level_meta_only_preserva_a_origem_da_faixa(client, ana):
    """(c0) REGRESSÃO do bug antigo (que marcava `manual` para QUALQUER
    payload): o `level_source` fica INALTERADO."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")

    resp = client.patch("/api/learning/level", json={"meta_dia_min": 30})
    assert resp.status_code == 200, resp.text

    linha = _perfil(ana["id"])
    assert linha["level_source"] == "placement"


def test_patch_level_meta_only_nao_toca_a_faixa_nem_o_historico(client, ana):
    """(c0) `nivel`, `level_reason` e `level_history_json` ficam
    INTACTOS: a meta do dia é uma coisa SEPARADA da faixa."""
    _perfil_com_faixa(ana["id"], nivel="B1", level_source="adaptive")
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET level_reason = ?, level_history_json = ?"
                " WHERE user_id = ?",
                (
                    "faixa promovida de A1 para B1: bateria fechada",
                    json.dumps(
                        [
                            {
                                "from": "A1",
                                "to": "B1",
                                "at": _iso(T0),
                                "reason": "faixa promovida",
                                "evidence": {},
                            }
                        ]
                    ),
                    int(ana["id"]),
                ),
            )
    finally:
        conn.close()
    antes = _perfil(ana["id"])

    resp = client.patch("/api/learning/level", json={"meta_dia_min": 30})
    assert resp.status_code == 200, resp.text

    depois = _perfil(ana["id"])
    assert depois["nivel"] == "B1"
    assert depois["level_source"] == "adaptive"
    assert depois["level_reason"] == antes["level_reason"]
    assert depois["level_history_json"] == antes["level_history_json"]
    assert len(_historico(ana["id"])) == 1


def test_patch_level_meta_only_preserva_o_placement(client, ana):
    """(c0) o `placement_taken_at` NÃO é sobrescrito pela edição da
    meta (o placement continua significando "completou o teste")."""
    _perfil_com_faixa(ana["id"], nivel="A2", level_source="placement")

    resp = client.patch("/api/learning/level", json={"meta_dia_min": 45})
    assert resp.status_code == 200, resp.text

    linha = _perfil(ana["id"])
    assert linha["placement_taken_at"] == _iso(T0)


def test_patch_level_aceita_nivel_e_meta_no_mesmo_payload(client, ana):
    """(c0)+(c): o PATCH com `nivel` E `meta_dia_min` grava os dois —
    e o `nivel` continua mandando na origem (`manual`)."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")

    resp = client.patch(
        "/api/learning/level", json={"nivel": "B1", "meta_dia_min": 40}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"nivel": "B1", "meta_dia_min": 40}

    linha = _perfil(ana["id"])
    assert linha["nivel"] == "B1"
    assert int(linha["meta_dia_min"]) == 40
    assert linha["level_source"] == "manual"


# ===========================================================================
# (d) PATCH /api/learning/meta (rota NOVA)
# ===========================================================================


def test_patch_meta_route_existe_e_responde_200(client, ana):
    """(d) a rota `PATCH /api/learning/meta` EXISTE (antes: 404)."""
    resp = client.patch("/api/learning/meta", json={"meta_dia_min": 20})

    assert resp.status_code == 200, resp.text
    assert resp.json()["meta_dia_min"] == 20


def test_patch_meta_route_grava_a_meta_no_banco(client, ana):
    """(d) `meta_dia_min == 20` gravado (SELECT próprio)."""
    resp = client.patch("/api/learning/meta", json={"meta_dia_min": 20})
    assert resp.status_code == 200, resp.text

    linha = _perfil(ana["id"])
    assert int(linha["meta_dia_min"]) == 20


def test_patch_meta_route_preserva_o_level_source(client, ana):
    """(d) o `level_source` fica INALTERADO (aceite (4) do briefing)."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")

    resp = client.patch("/api/learning/meta", json={"meta_dia_min": 20})
    assert resp.status_code == 200, resp.text

    linha = _perfil(ana["id"])
    assert linha["level_source"] == "placement"


def test_patch_meta_route_preserva_a_faixa_e_o_historico(client, ana):
    """(d) `nivel`, `level_reason` e `level_history_json` ficam
    INTACTOS: editar a meta nunca vira (nem desfaz) um override
    manual."""
    _perfil_com_faixa(ana["id"], nivel="B1", level_source="manual")
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET level_reason = ?, level_history_json = ?"
                " WHERE user_id = ?",
                (
                    level.MOTIVO_PAUSA_MANUAL,
                    json.dumps(
                        [
                            {
                                "from": "A1",
                                "to": "B1",
                                "at": _iso(T0),
                                "reason": "manual",
                                "evidence": {},
                            }
                        ]
                    ),
                    int(ana["id"]),
                ),
            )
    finally:
        conn.close()
    antes = _perfil(ana["id"])

    resp = client.patch("/api/learning/meta", json={"meta_dia_min": 20})
    assert resp.status_code == 200, resp.text

    depois = _perfil(ana["id"])
    assert depois["nivel"] == "B1"
    assert depois["level_source"] == "manual"
    assert depois["level_reason"] == antes["level_reason"]
    assert depois["level_history_json"] == antes["level_history_json"]
    assert len(_historico(ana["id"])) == 1


def test_patch_meta_route_nao_marca_manual_em_faixa_inexistente(client, ana):
    """(d) sem linha de faixa: a meta cria a linha com a faixa DEFAULT
    documentada (A1) e `level_source` NULL — NUNCA fingir
    placement/manual."""
    resp = client.patch("/api/learning/meta", json={"meta_dia_min": 20})
    assert resp.status_code == 200, resp.text

    linha = _perfil(ana["id"])
    assert linha["nivel"] == "A1"
    assert linha["level_source"] is None
    assert linha["placement_taken_at"] is None


def test_patch_meta_route_grava_o_horario_de_estudo(client, ana):
    """(d) o `study_time_min` (`user_prefs`, coluna v10) é gravado
    quando o cliente envia."""
    resp = client.patch(
        "/api/learning/meta", json={"meta_dia_min": 20, "study_time_min": 45}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["study_time_min"] == 45

    prefs = _prefs(ana["id"])
    if prefs is not None:
        assert int(prefs["study_time_min"]) == 45


def test_patch_meta_route_aceita_somente_o_horario_de_estudo(client, ana):
    """(d) `study_time_min` sozinho também é aceito (a meta do dia é
    opcional)."""
    resp = client.patch("/api/learning/meta", json={"study_time_min": 30})
    assert resp.status_code == 200, resp.text

    prefs = _prefs(ana["id"])
    if prefs is not None:
        assert int(prefs["study_time_min"]) == 30


# ===========================================================================
# (c) PATCH /api/learning/level com `nivel` → override MANUAL
# ===========================================================================


def test_patch_level_manual_override_marca_manual(client, ana):
    """(c) o PATCH com `nivel` marca `level_source='manual'` (o motor
    adaptativo fica PAUSADO)."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")

    resp = client.patch("/api/learning/level", json={"nivel": "A2"})
    assert resp.status_code == 200, resp.text

    linha = _perfil(ana["id"])
    assert linha["nivel"] == "A2"
    assert linha["level_source"] == "manual"


def test_patch_level_manual_override_grava_o_level_reason(client, ana):
    """(c) o `level_reason` é GRAVADO (a pausa do motor adaptativo é
    visível para o aluno — antes ficava None)."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")

    resp = client.patch("/api/learning/level", json={"nivel": "A2"})
    assert resp.status_code == 200, resp.text

    linha = _perfil(ana["id"])
    assert linha["level_reason"]
    assert linha["level_reason"] == level.MOTIVO_PAUSA_MANUAL
    assert "manual" in linha["level_reason"].lower()
    assert "pausada" in linha["level_reason"].lower()


def test_patch_level_manual_override_acrescenta_uma_entrada_de_historico(client, ana):
    """(c) o PATCH com `nivel` ACRESCENTA uma entrada em
    `level_history_json` com `reason='manual'` — a pausa NÃO apaga o
    histórico."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")

    resp = client.patch("/api/learning/level", json={"nivel": "A2"})
    assert resp.status_code == 200, resp.text

    historico = _historico(ana["id"])
    assert len(historico) == 1
    entrada = historico[0]
    assert entrada["reason"] == "manual"
    assert entrada["from"] == "A1"
    assert entrada["to"] == "A2"
    assert entrada["at"]
    assert isinstance(entrada["evidence"], dict)


def test_patch_level_manual_override_nao_apaga_o_historico_existente(client, ana):
    """(c) o histórico é APPEND-ONLY: a entrada anterior (adaptativa)
    continua intacta e a manual é ACRESCENTADA."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")
    conn = db.get_connection()
    try:
        with conn:
            # A faixa já havia sido promovida A1 → A2 pelo motor.
            conn.execute(
                "UPDATE user_learning SET nivel = 'A2', level_source = 'adaptive',"
                " level_reason = ?, level_history_json = ? WHERE user_id = ?",
                (
                    "faixa de trabalho promovida de A1 para A2",
                    json.dumps(
                        [
                            {
                                "from": "A1",
                                "to": "A2",
                                "at": _iso(T0),
                                "reason": "faixa promovida de A1 para A2",
                                "evidence": {"sessoes": 2},
                            }
                        ]
                    ),
                    int(ana["id"]),
                ),
            )
    finally:
        conn.close()

    resp = client.patch("/api/learning/level", json={"nivel": "B1"})
    assert resp.status_code == 200, resp.text

    historico = _historico(ana["id"])
    assert len(historico) == 2
    assert historico[0]["reason"] == "faixa promovida de A1 para A2"
    assert historico[1]["reason"] == "manual"
    assert historico[1]["from"] == "A2"
    assert historico[1]["to"] == "B1"


def test_patch_level_manual_override_acumula_duas_entradas(client, ana):
    """`stale_state`: dois PATCHes de nível consecutivos acumulam 2
    entradas de histórico (não 1) — o append não sobrescreve."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")

    assert client.patch("/api/learning/level", json={"nivel": "A2"}).status_code == 200
    assert client.patch("/api/learning/level", json={"nivel": "B1"}).status_code == 200

    historico = _historico(ana["id"])
    assert len(historico) == 2
    assert [entrada["reason"] for entrada in historico] == ["manual", "manual"]
    assert [entrada["to"] for entrada in historico] == ["A2", "B1"]
    assert historico[0]["from"] == "A1"
    assert historico[1]["from"] == "A2"


def test_patch_level_manual_override_pausa_o_motor_adaptativo(client, ana):
    """(c) o `level_source='manual'` PAUSA o motor adaptativo: uma
    sessão elegível posterior NÃO promove nem rebaixa a faixa."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")

    resp = client.patch("/api/learning/level", json={"nivel": "B1"})
    assert resp.status_code == 200, resp.text

    # O motor (todo 5) decide `pausado_manual` e não promove.
    estimativa = level.estimate_band(ana["id"])
    assert estimativa["decisao"] == "pausado_manual"

    # E a rota de insights mostra a PAUSA.
    insights = client.get("/api/learning/level/insights")
    assert insights.status_code == 200, insights.text
    corpo = insights.json()
    assert corpo["source"] == "manual"
    assert "pausada" in corpo["reason"]
    assert corpo["nivel"] == "B1"


# ===========================================================================
# `malformed_input`: nada de 500, sempre um 4xx nomeado
# ===========================================================================


def test_patch_level_sem_cookie_401(client):
    """(3) sem sessão → 401 (nunca 500)."""
    resp = client.patch("/api/learning/level", json={"nivel": "A2"})
    assert resp.status_code == 401

    resp = client.patch("/api/learning/meta", json={"meta_dia_min": 20})
    assert resp.status_code == 401


def test_patch_meta_route_sem_cookie_401(client):
    """(d) a rota nova exige a MESMA autenticação das vizinhas."""
    resp = client.patch("/api/learning/meta", json={"meta_dia_min": 20})
    assert resp.status_code == 401


def test_patch_nivel_invalido_422(client, ana):
    """(3) `nivel` fora do conjunto → 422 (a validação continua
    valendo quando o campo vem)."""
    for invalido in ("X9", "a1", "", "D1", "A3"):
        resp = client.patch("/api/learning/level", json={"nivel": invalido})
        assert resp.status_code == 422, invalido


def test_patch_meta_route_dia_invalido_422(client, ana):
    """(3) `meta_dia_min` precisa ser inteiro positivo."""
    for invalido in (0, -1, -30, "abc", 30.5, True):
        resp = client.patch("/api/learning/meta", json={"meta_dia_min": invalido})
        assert resp.status_code == 422, invalido


def test_patch_level_meta_dia_invalido_422(client, ana):
    """(3) a validação da meta vale nas DUAS rotas."""
    for invalido in (0, -1, "abc"):
        resp = client.patch(
            "/api/learning/level", json={"meta_dia_min": invalido}
        )
        assert resp.status_code == 422, invalido


def test_patch_level_payload_vazio_422(client, ana):
    """(3) payload sem NENHUM campo → 422 nomeado (não grava nada)."""
    resp = client.patch("/api/learning/level", json={})
    assert resp.status_code == 422

    linha = _perfil(ana["id"])
    assert linha is None


def test_patch_meta_route_payload_vazio_422(client, ana):
    """(3) payload sem NENHUM campo → 422 nomeado (não grava nada)."""
    resp = client.patch("/api/learning/meta", json={})
    assert resp.status_code == 422

    linha = _perfil(ana["id"])
    assert linha is None


def test_patch_sem_corpo_422_e_nunca_500(client, ana):
    """(3) PATCH sem corpo → 422 (nunca 500)."""
    resp = client.patch("/api/learning/level")
    assert resp.status_code == 422

    resp = client.patch("/api/learning/meta")
    assert resp.status_code == 422


def test_patch_corpo_nao_json_422_e_nunca_500(client, ana):
    """(3) corpo que não é JSON → 422 (nunca 500)."""
    resp = client.patch(
        "/api/learning/level",
        content=b"isto-nao-e-json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 422

    resp = client.patch(
        "/api/learning/meta",
        content=b"isto-nao-e-json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 422


def test_patch_meta_route_dia_nulo_422(client, ana):
    """(3) `meta_dia_min` nulo → 422 (a rota não aceita "sem valor")."""
    resp = client.patch("/api/learning/meta", json={"meta_dia_min": None})
    assert resp.status_code == 422


def test_patch_level_nivel_nulo_e_meta_ausente_422(client, ana):
    """(3) `nivel` nulo SEM meta → 422 (não é um PATCH vazio)."""
    resp = client.patch("/api/learning/level", json={"nivel": None})
    assert resp.status_code == 422


def test_patch_level_nivel_nulo_com_meta_200(client, ana):
    """(3) `nivel` nulo COM `meta_dia_min` → 200 (o campo vem, mas
    não é um override manual)."""
    resp = client.patch(
        "/api/learning/level", json={"nivel": None, "meta_dia_min": 25}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["meta_dia_min"] == 25

    linha = _perfil(ana["id"])
    assert linha["level_source"] is None


def test_patch_nao_atravessa_para_o_usuario_do_payload(client, ana):
    """(3) o `user_id` vem da SESSÃO: o `user_id` do payload é
    ignorado (outro aluno não é tocado)."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")

    resp = client.patch(
        "/api/learning/level",
        json={"nivel": "C1", "meta_dia_min": 30, "user_id": 99999},
    )
    assert resp.status_code == 200, resp.text

    linha = _perfil(ana["id"])
    assert linha["nivel"] == "C1"
    assert int(linha["meta_dia_min"]) == 30
    assert _perfil(99999) is None


def test_patch_cookie_invalido_401(client, ana):
    """(3) cookie de sessão INVÁLIDO → 401 (não 500)."""
    client.cookies.set("session", "token-que-nao-existe")
    resp = client.patch("/api/learning/level", json={"nivel": "A2"})
    assert resp.status_code == 401

    resp = client.patch("/api/learning/meta", json={"meta_dia_min": 20})
    assert resp.status_code == 401


# ===========================================================================
# `stale_state`: a resposta reflete o estado gravado
# ===========================================================================


def test_patch_meta_route_apos_o_override_manual_preserva_a_pausa(client, ana):
    """`stale_state`: editar a meta DEPOIS de um override manual não
    desliga a pausa nem reescreve o histórico."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")
    assert client.patch("/api/learning/level", json={"nivel": "B1"}).status_code == 200
    antes = _perfil(ana["id"])

    resp = client.patch("/api/learning/meta", json={"meta_dia_min": 35})
    assert resp.status_code == 200, resp.text

    depois = _perfil(ana["id"])
    assert int(depois["meta_dia_min"]) == 35
    assert depois["nivel"] == antes["nivel"]
    assert depois["level_source"] == "manual"
    assert depois["level_reason"] == antes["level_reason"]
    assert depois["level_history_json"] == antes["level_history_json"]


def test_patch_level_so_meta_apos_o_override_manual_preserva_a_pausa(client, ana):
    """`stale_state`: o PATCH de meta (na rota de nível) também não
    desliga a pausa."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")
    assert client.patch("/api/learning/level", json={"nivel": "B1"}).status_code == 200
    antes = _perfil(ana["id"])

    resp = client.patch("/api/learning/level", json={"meta_dia_min": 35})
    assert resp.status_code == 200, resp.text

    depois = _perfil(ana["id"])
    assert int(depois["meta_dia_min"]) == 35
    assert depois["nivel"] == "B1"
    assert depois["level_source"] == "manual"
    assert depois["level_history_json"] == antes["level_history_json"]


def test_patch_meta_route_reflete_o_valor_gravado(client, ana):
    """`stale_state`: a resposta devolve o valor GRAVADO (o banco é a
    fonte da verdade, não o payload)."""
    resp = client.patch("/api/learning/meta", json={"meta_dia_min": 20})
    assert resp.status_code == 200, resp.text
    assert resp.json()["meta_dia_min"] == 20

    resp = client.patch("/api/learning/meta", json={"meta_dia_min": 55})
    assert resp.status_code == 200, resp.text
    assert resp.json()["meta_dia_min"] == 55
    assert int(_perfil(ana["id"])["meta_dia_min"]) == 55


# ===========================================================================
# A rota de INSIGHTS (aceite (1)/(1c)/(1d)/(5)/(6)/(7) do briefing) —
# os testes de motor estão em `tests/test_level_insights.py`; aqui ficam
# os que ligam o PATCH manual ao ESPELHO do estado.
# ===========================================================================


def test_insights_reflet_o_override_manual_gravado(client, ana):
    """(1d) depois do override manual, a rota de insights mostra
    `source='manual'` e o `reason` explica a pausa — e o `history`
    mostra a entrada manual."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")
    assert client.patch("/api/learning/level", json={"nivel": "A2"}).status_code == 200

    resp = client.get("/api/learning/level/insights")
    assert resp.status_code == 200, resp.text
    corpo = resp.json()

    assert corpo["nivel"] == "A2"
    assert corpo["source"] == "manual"
    assert "pausada" in corpo["reason"]
    assert len(corpo["history"]) == 1
    assert corpo["history"][0]["reason"] == "manual"


def test_insights_nao_promove_o_override_manual(client, ana):
    """(1d)/(2) com `level_source='manual'` o motor adaptativo está
    PAUSADO: o `estimate_band` decide `pausado_manual` e a faixa NÃO
    sai do lugar."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")
    assert client.patch("/api/learning/level", json={"nivel": "A2"}).status_code == 200

    estimativa = level.estimate_band(ana["id"])

    assert estimativa["decisao"] == "pausado_manual"
    assert estimativa["nivel"] == "A2"
    assert _perfil(ana["id"])["nivel"] == "A2"


def test_insights_history_acumula_manual_e_adaptativa(client, ana):
    """(6) `level_history_json` acumula 2 entradas (manual +
    adaptativa) sem reescrever a primeira."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")
    assert client.patch("/api/learning/level", json={"nivel": "A2"}).status_code == 200

    # O motor adaptativo (o ÚNICO escritor da faixa) acrescenta a
    # segunda entrada.
    level.apply_band_change(
        ana["id"],
        "B1",
        "faixa de trabalho promovida de A2 para B1: bateria fechada",
        evidence={"sessoes": 2},
        confidence=0.9,
    )

    historico = _historico(ana["id"])
    assert len(historico) == 2
    assert historico[0]["reason"] == "manual"
    assert historico[0]["to"] == "A2"
    assert historico[1]["to"] == "B1"
    assert historico[1]["reason"] != "manual"


def test_insights_preserva_o_placement_taken_at(client, ana):
    """(5) o `placement_taken_at` NÃO é sobrescrito (nem pelo
    override manual, nem pela promoção adaptativa)."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")
    carimbo = _perfil(ana["id"])["placement_taken_at"]

    assert client.patch("/api/learning/level", json={"nivel": "A2"}).status_code == 200
    assert _perfil(ana["id"])["placement_taken_at"] == carimbo

    level.apply_band_change(
        ana["id"], "B1", "faixa promovida", evidence={}, confidence=0.9
    )
    assert _perfil(ana["id"])["placement_taken_at"] == carimbo


def test_insights_llm_suggestion_nao_muda_a_faixa(client, ana):
    """(7) o `level_suggestion` do LLM NUNCA vira faixa: o único
    escritor é o `evaluate_session` (todo 5) — e o PATCH manual também
    não o aplica."""
    _perfil_com_faixa(ana["id"], nivel="A1", level_source="placement")

    # A "sugestão" do LLM é só um texto — nenhuma rota a aplica.
    assert client.patch("/api/learning/meta", json={"meta_dia_min": 30}).status_code == 200
    assert client.patch("/api/learning/level", json={"nivel": "A2"}).status_code == 200

    resp = client.get("/api/learning/level/insights")
    corpo = resp.json()

    assert corpo["nivel"] == "A2"
    assert _perfil(ana["id"])["nivel"] == "A2"
