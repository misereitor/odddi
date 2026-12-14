"""Prova dos guardas de CANAL da rota do SRS (todo 11 (e) + regra 13).

Nao e parte de `tests/test_srs_seeding.py` (ficou aqui para nao
misturar o gate de aceite): exercita os 409 do plano
(`item_nao_ativo`) e do canal extra (`oportunidade_reservada`) sem
chamar NENHUMA rota de sucessor (o `plan/start` e do todo 7) — a
sessao de plano e montada direto no banco, como o `plan/start` faria.
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db
from app.main import app

T0 = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    db.init_db()
    auth.reset_rate_limits()
    yield path
    auth.reset_rate_limits()


@pytest.fixture()
def client(db_file):
    with TestClient(app) as c:
        yield c


def _registrar(client):
    resp = client.post(
        "/api/auth/register",
        json={
            "nome": "Ana",
            "email": "ana@example.com",
            "senha": "senha-forte-1",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _sessao_de_plano(user_id, itens, status="em_andamento"):
    """Sessao de PLANO montada direto (o `plan/start` e do todo 7)."""
    agora = T0.isoformat()
    corpo = json.dumps(
        {"plan_id": "plano-x", "plan_date": "2026-12-10", "itens": itens},
        ensure_ascii=False,
    )
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO learning_sessions (user_id, titulo, criado_em,"
                " atualizado_em, status, unit_id, step_id, assignment_json,"
                " plan_date, plan_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(user_id),
                    "plano 2026-12-10",
                    agora,
                    agora,
                    status,
                    "A1-U1",
                    "A1-U1-s1",
                    corpo,
                    "2026-12-10",
                    "plano-x",
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _oportunidades(user_id):
    conn = db.get_connection()
    try:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM review_opportunities WHERE user_id = ? ORDER BY id ASC",
                (int(user_id),),
            ).fetchall()
        ]
    finally:
        conn.close()


def test_canal_do_plano_recusa_item_nao_ativo(client, db_file):
    """Com `session_id`, uma oportunidade que NAO e o item ativo do
    plano leva 409 `item_nao_ativo` e nada e gravado."""
    ana = _registrar(client)
    db.seed_unit_vocab(ana["id"], "A1-U1", now=T0)
    opps = _oportunidades(ana["id"])
    ativa = opps[0]
    futura = opps[1]

    # O plano atribui os DOIS, mas so o PRIMEIRO e o item ativo.
    _sessao_de_plano(
        ana["id"],
        [
            {"kind": "srs", "opportunity_id": ativa["id"], "vocab_id": ativa["vocab_id"]},
            {"kind": "srs", "opportunity_id": futura["id"], "vocab_id": futura["vocab_id"]},
        ],
    )

    resp = client.post(
        f"/api/vocab/{futura['vocab_id']}/review",
        json={
            "response": "olá",
            "opportunity_id": futura["id"],
            "session_id": 1,
        },
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "item_nao_ativo"

    # Nada gravado: a oportunidade continua pendente e sem tentativa.
    assert [o for o in _oportunidades(ana["id"]) if o["id"] == futura["id"]][0][
        "status"
    ] == "pendente"
    conn = db.get_connection()
    try:
        tentativas = conn.execute(
            "SELECT COUNT(*) AS n FROM attempts WHERE user_id = ?", (ana["id"],)
        ).fetchone()["n"]
    finally:
        conn.close()
    assert tentativas == 0


def test_canal_extra_recusa_oportunidade_reservada(client, db_file):
    """SEM `session_id`, uma oportunidade RESERVADA por um plano ABERTO
    leva 409 `oportunidade_reservada` e nada e gravado."""
    ana = _registrar(client)
    db.seed_unit_vocab(ana["id"], "A1-U1", now=T0)
    opps = _oportunidades(ana["id"])
    reservada = opps[0]

    _sessao_de_plano(
        ana["id"],
        [
            {
                "kind": "srs",
                "opportunity_id": reservada["id"],
                "vocab_id": reservada["vocab_id"],
            }
        ],
    )

    resp = client.post(
        f"/api/vocab/{reservada['vocab_id']}/review",
        json={"response": "olá", "opportunity_id": reservada["id"]},
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "oportunidade_reservada"
    assert [o for o in _oportunidades(ana["id"]) if o["id"] == reservada["id"]][0][
        "status"
    ] == "pendente"


def test_canal_extra_aceita_oportunidade_livre(client, db_file):
    """SEM `session_id` e SEM plano que a reserve: o canal extra
    responde 200 e grava a evidencia."""
    ana = _registrar(client)
    db.seed_unit_vocab(ana["id"], "A1-U1", now=T0)
    opps = _oportunidades(ana["id"])
    livre = opps[0]

    conn = db.get_connection()
    try:
        conn.execute(
            "UPDATE review_opportunities SET review_due_at = ? WHERE id = ?",
            ((T0 - timedelta(hours=1)).isoformat(), livre["id"]),
        )
        conn.commit()
    finally:
        conn.close()

    resp = client.post(
        f"/api/vocab/{livre['vocab_id']}/review",
        json={"response": "olá", "opportunity_id": livre["id"]},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["correct"] is True


def test_canal_do_plano_recusa_sessao_encerrada(client, db_file):
    """Com `session_id` de uma sessao ENCERRADA: 409 e nada gravado."""
    ana = _registrar(client)
    db.seed_unit_vocab(ana["id"], "A1-U1", now=T0)
    opps = _oportunidades(ana["id"])
    ativa = opps[0]

    _sessao_de_plano(
        ana["id"],
        [
            {"kind": "srs", "opportunity_id": ativa["id"], "vocab_id": ativa["vocab_id"]}
        ],
        status="encerrada",
    )
    conn = db.get_connection()
    try:
        conn.execute(
            "UPDATE review_opportunities SET review_due_at = ? WHERE id = ?",
            ((T0 - timedelta(hours=1)).isoformat(), ativa["id"]),
        )
        conn.commit()
    finally:
        conn.close()

    resp = client.post(
        f"/api/vocab/{ativa['vocab_id']}/review",
        json={
            "response": "olá",
            "opportunity_id": ativa["id"],
            "session_id": 1,
        },
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "sessao_encerrada"


def test_duas_submissoes_concorrentes_da_mesma_oportunidade(client, db_file):
    """(7g) Duas submissoes CONCORRENTES da MESMA oportunidade.

    A garantia vem do guard `status='pendente'` reavaliado dentro da
    transacao do produtor: a 2a submissao encontra a oportunidade ja
    respondida -> **409 `oportunidade_ja_respondida`** e nada gravado.
    Resultado: UMA resposta e UMA sucessora pendente.
    """
    import threading

    ana = _registrar(client)
    db.seed_unit_vocab(ana["id"], "A1-U1", now=T0)
    opps = _oportunidades(ana["id"])
    alvo = opps[0]

    conn = db.get_connection()
    try:
        conn.execute(
            "UPDATE review_opportunities SET review_due_at = ? WHERE id = ?",
            ((T0 - timedelta(hours=1)).isoformat(), alvo["id"]),
        )
        conn.commit()
    finally:
        conn.close()

    status = []
    trava = threading.Lock()

    def _responder():
        with TestClient(app) as c:
            c.post(
                "/api/auth/login",
                json={"email": "ana@example.com", "senha": "senha-forte-1"},
            )
            r = c.post(
                f"/api/vocab/{alvo['vocab_id']}/review",
                json={"response": "olá", "opportunity_id": alvo["id"]},
            )
            with trava:
                status.append(r.status_code)

    threads = [threading.Thread(target=_responder) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(status) == [200, 409], status

    # UMA resposta (tentativa) e UMA sucessora pendente.
    conn = db.get_connection()
    try:
        tentativas = conn.execute(
            "SELECT COUNT(*) AS n FROM attempts WHERE user_id = ?", (ana["id"],)
        ).fetchone()["n"]
        pendentes = conn.execute(
            "SELECT COUNT(*) AS n FROM review_opportunities"
            " WHERE user_id = ? AND vocab_id = ? AND status = 'pendente'",
            (ana["id"], alvo["vocab_id"]),
        ).fetchone()["n"]
        respondida = conn.execute(
            "SELECT status FROM review_opportunities WHERE id = ?", (alvo["id"],)
        ).fetchone()["status"]
    finally:
        conn.close()
    assert tentativas == 1
    assert pendentes == 1
    # A linha respondida NAO e apagada.
    assert respondida == "respondida"
