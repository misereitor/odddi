"""Testes do seeding curado do SRS e dos DOIS canais de revisao (todo 11).

Provas (aceites do brief do todo 11):
- `seed_unit_vocab` cria os 12 itens curados da unidade e as 12
  oportunidades de `review_opportunities` (`source='curated'`,
  `unit_id` da unidade, `status='pendente'`), com o vencimento PROPRIO
  da exposicao (`now + 24h`) e SEM reescrever o `due_at` legado;
- o seeding e IDEMPOTENTE e respeita o LIMITE DE LOTE (`limit=8` ->
  8, depois 4, depois 0 — sem reagendar os existentes);
- a colisao preserva a traducao curada (nos DOIS sentidos) e nunca
  reseta o historico de revisao;
- a coluna `state` existe e distingue `fresh` de `due`, mas o
  `GET /api/vocab/due` continua devolvendo SO vencidas (em LISTA);
- `POST /api/vocab/{id}/review` tem DOIS canais: o autoteste
  (`revisado`, com `response` + `opportunity_id`) e o auto-relato
  (`autoavaliado`, so `grade`) — nunca somados;
- a sucessora NUNCA nasce vencida e a linha respondida NUNCA e apagada;
- a mesma palavra em DUAS unidades sao DUAS associacoes independentes.

DB temporario por teste (`tmp_path` + `DB_PATH`), relogio congelado
(`now=` injetavel) e NENHUMA rota de sucessor e exercitada.
"""

import json
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db, scoring
from app.main import app

# ---------------------------------------------------------------------------
# Relogio congelado
# ---------------------------------------------------------------------------

T0 = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
DIA = timedelta(days=1)


def _iso(momento: datetime) -> str:
    return momento.isoformat()


def _parse(valor: str) -> datetime:
    dt = datetime.fromisoformat(valor)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@contextmanager
def _relogio(momento: datetime):
    """Fixa o `now` do servidor no instante pedido.

    O `now` do servidor e lido por `db._now_arg(None)` (o relogio
    injetavel do modulo) e por `db.utcnow_iso()` (as leituras sem
    `now=` explicito) — o patch intercepta as DUAS.
    """
    original_now = db._now_arg
    original_iso = db.utcnow_iso

    def _fixo(now=None):
        if now is None:
            return momento
        return original_now(now)

    def _iso_fixo():
        return momento.isoformat()

    db._now_arg = _fixo
    db.utcnow_iso = _iso_fixo
    try:
        yield momento
    finally:
        db._now_arg = original_now
        db.utcnow_iso = original_iso


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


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


@pytest.fixture()
def user(db_file):
    """Usuario do seeding (o MESMO que a rota ve depois do login).

    A senha e a de verdade (hash do `app/auth.py`) para que o login
    case: a rota ve o user_id pela sessao.
    """
    return db.create_user("Ana", "ana@example.com", auth.hash_password("senha-forte-1"))


@pytest.fixture()
def outro_user(db_file):
    return db.create_user("Bia", "bia@example.com", "hash-bia")


# ---------------------------------------------------------------------------
# Helpers de leitura (SQL proprio — o teste confere o dado gravado)
# ---------------------------------------------------------------------------


def _linhas(sql, params=()):
    conn = db.get_connection()
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def _vocab(user_id):
    return _linhas(
        "SELECT * FROM vocab WHERE user_id = ? ORDER BY id ASC", (int(user_id),)
    )


def _palavra(user_id, en):
    return [i for i in _vocab(user_id) if i["en"] == en][0]


def _oportunidades(user_id, unit_id=None, vocab_id=None):
    sql = "SELECT * FROM review_opportunities WHERE user_id = ?"
    params = [int(user_id)]
    if unit_id is not None:
        sql += " AND unit_id = ?"
        params.append(unit_id)
    if vocab_id is not None:
        sql += " AND vocab_id = ?"
        params.append(int(vocab_id))
    sql += " ORDER BY id ASC"
    return _linhas(sql, tuple(params))


def _tentativas(user_id):
    return _linhas(
        "SELECT * FROM attempts WHERE user_id = ? ORDER BY id ASC", (int(user_id),)
    )


def _detalhes(linha):
    bruto = linha.get("details_json")
    if isinstance(bruto, dict):
        return bruto
    if not bruto:
        return {}
    return json.loads(bruto)


def _oportunidade(user_id, vocab_id, unit_id, review_due_at, source="curated"):
    """Oportunidade plantada direto (fixture de cenario independente)."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO review_opportunities (user_id, vocab_id, source,"
                " unit_id, review_due_at, status, created_at, ease,"
                " repetitions, interval_days)"
                " VALUES (?, ?, ?, ?, ?, 'pendente', ?, 2.5, 0, 0)",
                (
                    int(user_id),
                    int(vocab_id),
                    source,
                    unit_id,
                    _iso(review_due_at),
                    _iso(T0),
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _registrar(client, email="ana@example.com", nome="Ana"):
    """Registra (ou faz login) e devolve o public do usuario.

    O `user` do fixture ja existe com a senha `senha-forte-1`: o
    registro aqui falha (email ja cadastrado) e o login e o caminho
    certo — assim a rota ve o MESMO user_id do seeding.
    """
    resp = client.post(
        "/api/auth/register",
        json={"nome": nome, "email": email, "senha": "senha-forte-1"},
    )
    if resp.status_code == 409:
        resp = client.post(
            "/api/auth/login", json={"email": email, "senha": "senha-forte-1"}
        )
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


# ===========================================================================
# (0) A OPORTUNIDADE E CRIADA NO AGENDAMENTO
# ===========================================================================


def test_seed_cria_12_itens_e_12_oportunidades_complash(user):
    """(0a) 12 itens curados + 12 oportunidades pendentes da unidade."""
    resultado = db.seed_unit_vocab(user, "A1-U1", now=T0)
    assert resultado["itens"] == 12
    assert resultado["oportunidades"] == 12

    itens = _vocab(user)
    assert len(itens) == 12
    vencimento = _iso(T0 + timedelta(hours=24))
    for item in itens:
        assert item["source"] == "curated"
        assert item["unit_id"] == "A1-U1"
        assert item["first_seen_at"] == _iso(T0)
        assert item["state"] == "fresh"
        assert item["repetitions"] == 0
        assert item["due_at"] == vencimento

    oportunidades = _oportunidades(user)
    assert len(oportunidades) == 12
    for op in oportunidades:
        assert op["source"] == "curated"
        assert op["unit_id"] == "A1-U1"
        assert op["status"] == "pendente"
        # O vencimento e PROPRIO da exposicao (now + 24h) — o `due_at`
        # da PALAVRA nao decide o agendamento.
        assert op["review_due_at"] == vencimento


def test_seed_nao_reescreve_o_due_at_da_palavra(user):
    """(0a) O seeding nao reescreve o `due_at` legado da palavra.

    A palavra ja existia (vencida, do LLM): o seeding expoe a palavra
    sem mexer no agendamento legado — so a OPORTUNIDADE tem o
    vencimento proprio.
    """
    db.upsert_vocab(user, "hello", "oi", None)
    antes = _palavra(user, "hello")
    assert antes["source"] == "llm"

    db.seed_unit_vocab(user, "A1-U1", now=T0)
    depois = _palavra(user, "hello")
    assert depois["due_at"] == antes["due_at"]
    assert depois["repetitions"] == antes["repetitions"]
    # A traducao curada prevalece sobre a do LLM.
    assert depois["pt"] == "olá"
    assert depois["source"] == "curated"


def test_seed_idempotent_nao_duplica(user):
    """(2) Rodar o seeding de novo nao duplica nem altera o estado."""
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    antes_vocab = _vocab(user)
    antes_opps = _oportunidades(user)

    db.seed_unit_vocab(user, "A1-U1", now=T0)

    assert len(_vocab(user)) == len(antes_vocab) == 12
    assert len(_oportunidades(user)) == len(antes_opps) == 12
    for agora, antes in zip(_vocab(user), antes_vocab):
        assert agora["due_at"] == antes["due_at"]
        assert agora["repetitions"] == antes["repetitions"]
        assert agora["ease"] == antes["ease"]
        assert agora["interval_days"] == antes["interval_days"]


def test_seed_batch_limite_de_lote_8_4_e_0(user):
    """(1) O limite de lote: 8 -> 8, depois os 4 restantes, depois 0.

    A 3a chamada cria 0 e NAO reagenda os existentes.
    """
    db.seed_unit_vocab(user, "A1-U1", limit=8, now=T0)
    assert len(_vocab(user)) == 8
    assert len(_oportunidades(user)) == 8

    db.seed_unit_vocab(user, "A1-U1", limit=8, now=T0)
    assert len(_vocab(user)) == 12
    assert len(_oportunidades(user)) == 12

    estado = {i["en"]: i for i in _vocab(user)}
    db.seed_unit_vocab(user, "A1-U1", limit=8, now=T0)
    assert len(_vocab(user)) == 12
    assert len(_oportunidades(user)) == 12
    for en, item in estado.items():
        agora = [i for i in _vocab(user) if i["en"] == en][0]
        assert agora["due_at"] == item["due_at"]
        assert agora["repetitions"] == item["repetitions"]


def test_seed_sem_limit_consome_a_lista_inteira(user):
    """(1) Sem `limit`, a lista inteira e consumida (12 itens)."""
    resultado = db.seed_unit_vocab(user, "A1-U1", now=T0)
    assert resultado["itens"] == 12
    assert resultado["oportunidades"] == 12


def test_unidade_b1_tem_8_itens_e_1_lote(user):
    """(1) B1+ tem 8 itens: 1 lote de 8."""
    resultado = db.seed_unit_vocab(user, "B1-U1", now=T0)
    assert resultado["itens"] == 8
    assert resultado["oportunidades"] == 8


def test_seed_dentro_da_transacao_do_chamador_reverte_tudo(user, monkeypatch):
    """Regra 17: se o SEGUNDO lote falhar, a operacao INTEIRA reverte.

    O seeding roda dentro da transacao do chamador: nem o primeiro
    lote (8 itens), nem as 8 oportunidades ficam gravados.
    """
    original = db.upsert_vocab_preserving
    chamadas = {"n": 0}

    def _quebra_no_segundo_lote(*args, **kwargs):
        chamadas["n"] += 1
        if chamadas["n"] > db.SRS_SEED_WINDOW:
            raise sqlite3.OperationalError("falha injetada no segundo lote")
        return original(*args, **kwargs)

    monkeypatch.setattr(db, "upsert_vocab_preserving", _quebra_no_segundo_lote)

    conn = db.get_connection()
    conn.isolation_level = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.Error):
            db.seed_unit_vocab(user, "A1-U1", now=T0, conn=conn)
        conn.execute("ROLLBACK")
    finally:
        conn.close()
    # Nada do seeding sobreviveu ao ROLLBACK (nem o primeiro lote).
    assert _vocab(user) == []
    assert _oportunidades(user) == []


def test_seed_repetido_depois_de_auto_relato_nao_cria_cadeia(client, user):
    """(7j) Semear de novo depois de um auto-relato NAO cria cadeia nova.

    O auto-relato reescreve o `vocab.due_at`; se o seeding usasse o
    `due_at` da palavra como chave, criaria uma 2a cadeia. A chave e
    `(user_id, vocab_id, unit_id)`.
    """
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    assert len(_oportunidades(user, "A1-U1")) == 12

    palavra = _palavra(user, "hello")
    resp = client.post(f"/api/vocab/{palavra['id']}/review", json={"grade": 4})
    assert resp.status_code == 200, resp.text

    db.seed_unit_vocab(user, "A1-U1", now=T0)
    assert len(_oportunidades(user, "A1-U1")) == 12

    # Unidade nova: exatamente 1 cadeia nova (8 itens da unidade B1).
    db.seed_unit_vocab(user, "B1-U1", now=T0)
    assert len(_oportunidades(user, "B1-U1")) == 8


# ===========================================================================
# (b) COLISAO — a traducao curada sempre prevalece
# ===========================================================================


def test_collision_llm_sem_pt_sobre_item_curado(user):
    """(3) Um item do LLM sem `pt` sobre um item curado: o `pt` curado
    vence e o `source` continua 'curated'."""
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    assert _palavra(user, "hello")["pt"] == "olá"

    db.upsert_vocab(user, "hello", None, None)
    depois = _palavra(user, "hello")
    assert depois["pt"] == "olá"
    assert depois["source"] == "curated"


def test_collision_llm_nao_sobrescreve_a_traducao_curada(user):
    """(3) O texto do LLM NAO sobrescreve a traducao curada."""
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    db.upsert_vocab(user, "hello", "oi", "Hello there!")
    depois = _palavra(user, "hello")
    assert depois["pt"] == "olá"
    assert depois["source"] == "curated"


def test_collision_curado_sobre_llm_vence_o_curado(user):
    """(3) Ordem inversa: LLM primeiro, curado depois — o curado vence."""
    db.upsert_vocab(user, "hello", "oi", None)
    antes = _palavra(user, "hello")
    assert antes["pt"] == "oi"
    assert antes["source"] == "llm"

    db.seed_unit_vocab(user, "A1-U1", now=T0)
    depois = _palavra(user, "hello")
    assert depois["pt"] == "olá"
    assert depois["source"] == "curated"


def test_collision_nao_reseta_o_historico_de_revisao(user):
    """(b)(ii) A escrita NUNCA reseta o historico de revisao existente."""
    db.upsert_vocab(user, "hello", "oi", None)
    db.review_vocab(user, _palavra(user, "hello")["id"], 5)
    antes = _palavra(user, "hello")
    assert antes["repetitions"] == 1

    db.seed_unit_vocab(user, "A1-U1", now=T0)
    depois = _palavra(user, "hello")
    assert depois["repetitions"] == 1
    assert depois["interval_days"] == antes["interval_days"]
    assert depois["ease"] == antes["ease"]
    assert depois["due_at"] == antes["due_at"]


def test_item_novo_do_llm_entra_com_llm_e_due_at_now(user):
    """(4) Um item NOVO do LLM entra com `source='llm'` e `due_at=now`."""
    db.upsert_vocab(user, "zebra", "zebra", None)
    linha = _palavra(user, "zebra")
    assert linha["source"] == "llm"
    assert _parse(linha["due_at"]) <= datetime.now(timezone.utc) + timedelta(seconds=5)


def test_item_llm_nao_entra_no_denominador_da_retencao(user):
    """(0c) Item `source='llm'` nao gera oportunidade no seeding."""
    db.upsert_vocab(user, "zebra", "zebra", None)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    fontes = {o["source"] for o in _oportunidades(user)}
    assert fontes == {"curated"}
    assert len(_oportunidades(user)) == 12


# ===========================================================================
# (c) EXPOSICAO x RECALL
# ===========================================================================


def test_item_recem_exposto_nao_conta_como_dominio(user):
    """(5) `vocab_dominio` (repetitions >= 3) nao conta um item recem
    exposto."""
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    assert db.get_progress(user, now=T0)["vocab_dominio"] == 0


# ===========================================================================
# (d) A COLUNA `state`
# ===========================================================================


def test_fresh_state_existe_e_o_due_continua_so_com_due(user):
    """(6) A coluna `state` existe e distingue; o `get_due_vocab`
    continua devolvendo SO as vencidas (e em LISTA)."""
    db.seed_unit_vocab(user, "A1-U1", now=T0)

    conn = db.get_connection()
    try:
        colunas = {r["name"] for r in conn.execute("PRAGMA table_info(vocab)")}
    finally:
        conn.close()
    assert "state" in colunas

    # O item recem exposto NAO aparece em `/api/vocab/due`.
    linhas = db.get_due_vocab(user, now=T0)
    assert isinstance(linhas, list)
    assert linhas == []

    # A leitura NOVA traz o item recem exposto.
    fresh = db.get_vocab_by_state(user, state="fresh")
    assert len(fresh) == 12
    assert {i["en"] for i in fresh} == {i["en"] for i in _vocab(user)}


def test_due_vocab_e_uma_lista_e_nao_traz_fresh(client, user):
    """(6) O corpo do `/api/vocab/due` e uma LISTA (compat) e traz SO as
    vencidas — o item recem exposto (`fresh`) NAO aparece."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)

    # No instante da exposicao: nada venceu ainda (o item curado
    # entra na revisao no dia seguinte).
    with _relogio(T0):
        resp = client.get("/api/vocab/due")
        assert resp.status_code == 200, resp.text
        corpo = resp.json()
    assert isinstance(corpo, list)
    assert corpo == []

    # Depois do vencimento: o item aparece (o `state` virou 'due').
    with _relogio(T0 + timedelta(days=1)):
        resp = client.get("/api/vocab/due")
        assert resp.status_code == 200, resp.text
        corpo = resp.json()
    assert isinstance(corpo, list)
    assert len(corpo) == 12


def test_coluna_state_existe_apos_init_db_em_db_v9(tmp_path, monkeypatch):
    """(6) `PRAGMA table_info(vocab)` traz a coluna `state` APOS
    `init_db()` num banco v9 (o DDL e do todo 1)."""
    from tests.test_migration_v10 import _construir_v9  # noqa: PLC0415

    caminho = tmp_path / "v9.db"
    _construir_v9(caminho)
    monkeypatch.setenv("DB_PATH", str(caminho))
    db.init_db()
    conn = sqlite3.connect(str(caminho))
    try:
        colunas = {r[1] for r in conn.execute("PRAGMA table_info(vocab)")}
    finally:
        conn.close()
    assert "state" in colunas


# ===========================================================================
# (e) A ROTA DE REVISAO — DOIS CANAIS
# ===========================================================================


def test_autoteste_grava_evidencia_verificada(client, user):
    """(7) Autoteste: evidencia `verificada`, canal `revisado`,
    `source='curated'`, score 1.0."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    palavra = _palavra(user, "hello")
    op = _oportunidades(user, vocab_id=palavra["id"])[0]

    resp = client.post(
        f"/api/vocab/{palavra['id']}/review",
        json={"response": "olá", "opportunity_id": op["id"]},
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["correct"] is True
    assert corpo["score"] == 1.0
    assert corpo["review_source"] == "revisado"

    tentativas = _tentativas(user)
    assert len(tentativas) == 1
    detalhes = _detalhes(tentativas[0])
    assert detalhes["channel"] == "revisado"
    assert detalhes["source"] == "curated"
    assert tentativas[0]["evidence_state"] == "verificada"
    assert tentativas[0]["review_opportunity_id"] == op["id"]


def test_autoteste_sem_opportunity_id_e_422_e_nao_grava(client, user):
    """(7) Sem `opportunity_id`, o caminho do autoteste e 422 e nao
    grava evidencia `verificada`."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    palavra = _palavra(user, "hello")

    resp = client.post(
        f"/api/vocab/{palavra['id']}/review", json={"response": "olá"}
    )
    assert resp.status_code == 422, resp.text
    assert _tentativas(user) == []
    assert [o["status"] for o in _oportunidades(user)] == ["pendente"] * 12


def test_request_sem_grade_e_sem_autoteste_e_422(client, user):
    """O request sem NENHUM dos dois canais e 422 e nada e gravado."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    palavra = _palavra(user, "hello")

    resp = client.post(f"/api/vocab/{palavra['id']}/review", json={})
    assert resp.status_code == 422, resp.text
    assert _tentativas(user) == []
    assert _palavra(user, "hello")["repetitions"] == 0


def test_autoteste_errado_marca_respondida_e_cria_sucessora(client, user):
    """(0b)/(7d) Responder (acerto e erro) marca SO aquela linha como
    `respondida` (com `attempt_id`) e cria UMA sucessora; a anterior
    NAO e apagada."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    palavra = _palavra(user, "hello")
    op = _oportunidades(user, vocab_id=palavra["id"])[0]

    resp = client.post(
        f"/api/vocab/{palavra['id']}/review",
        json={"response": "adeus", "opportunity_id": op["id"]},
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["correct"] is False
    assert corpo["score"] == 0.0

    respondida = [o for o in _oportunidades(user) if o["id"] == op["id"]][0]
    assert respondida["status"] == "respondida"
    assert respondida["attempt_id"] is not None
    assert respondida["responded_at"] is not None

    sucessora = [o for o in _oportunidades(user) if o["id"] == corpo["successor_id"]][0]
    assert sucessora["status"] == "pendente"
    assert sucessora["vocab_id"] == palavra["id"]
    assert sucessora["unit_id"] == "A1-U1"
    # A linha respondida CONTINUA existindo (a sequencia e auditavel).
    assert len(_oportunidades(user)) == 13


def test_review_due_at_da_oportunidade_e_imutavel(client, user):
    """(7f) O `review_due_at` da oportunidade e imutavel e a linha
    continua existindo depois da resposta."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    palavra = _palavra(user, "hello")
    op = _oportunidades(user, vocab_id=palavra["id"])[0]
    antes = op["review_due_at"]

    client.post(
        f"/api/vocab/{palavra['id']}/review",
        json={"response": "olá", "opportunity_id": op["id"]},
    )
    depois = [o for o in _oportunidades(user) if o["id"] == op["id"]][0]
    assert depois["review_due_at"] == antes
    assert depois["status"] == "respondida"


def test_auto_relato_grava_review_source_auto_e_nao_grava_evidencia(client, user):
    """(7b)/(7h) O auto-relato grava `review_source='auto'`, nao grava
    evidencia `verificada` e nao marca nenhuma oportunidade."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    palavra = _palavra(user, "hello")

    resp = client.post(f"/api/vocab/{palavra['id']}/review", json={"grade": 4})
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["review_source"] == "auto"
    # O SM-2 legado continua aplicado na PALAVRA (comportamento atual).
    assert corpo["repetitions"] >= 1

    assert _tentativas(user) == []
    assert [o["status"] for o in _oportunidades(user)] == ["pendente"] * 12

    linha = [i for i in _vocab(user) if i["id"] == palavra["id"]][0]
    assert linha["review_source"] == "auto"


def test_auto_relato_nao_encerra_nenhuma_oportunidade(client, user):
    """(7h) 3 auto-relatos deixam a palavra `review_source='auto'` e
    NENHUMA oportunidade marcada."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    palavra = _palavra(user, "hello")
    for _ in range(3):
        resp = client.post(f"/api/vocab/{palavra['id']}/review", json={"grade": 5})
        assert resp.status_code == 200, resp.text
    assert [o["status"] for o in _oportunidades(user)] == ["pendente"] * 12
    assert _tentativas(user) == []
    linha = [i for i in _vocab(user) if i["id"] == palavra["id"]][0]
    assert linha["review_source"] == "auto"


def test_auto_relato_nao_entra_no_numerador_da_retencao(client, user):
    """(7b) O auto-relato nao altera o numerador/denominador da
    retencao."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    antes = scoring.retention_7d(user, now=T0)
    palavra = _palavra(user, "hello")
    client.post(f"/api/vocab/{palavra['id']}/review", json={"grade": 4})
    depois = scoring.retention_7d(user, now=T0)
    assert depois["answered"] == antes["answered"]
    assert depois["n"] == antes["n"]


def test_os_dois_canais_nao_sao_somados(client, user):
    """(7c) Os dois canais nunca sao somados na mesma metrica.

    O auto-relato nao gera evidencia `verificada`; o autoteste gera
    exatamente 1.
    """
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    hello = _palavra(user, "hello")
    goodbye = _palavra(user, "goodbye")
    op_hello = _oportunidades(user, vocab_id=hello["id"])[0]
    op_goodbye = _oportunidades(user, vocab_id=goodbye["id"])[0]

    client.post(f"/api/vocab/{goodbye['id']}/review", json={"grade": 5})
    client.post(
        f"/api/vocab/{hello['id']}/review",
        json={"response": "olá", "opportunity_id": op_hello["id"]},
    )
    canal = [t for t in _tentativas(user) if _detalhes(t).get("channel")]
    assert len(canal) == 1
    assert _detalhes(canal[0])["channel"] == "revisado"
    assert op_goodbye["status"] == "pendente"


def test_item_llm_no_caminho_do_autoteste_e_422(client, user):
    """(7e) Um item de `source='llm'` no caminho do autoteste e recusado
    (422) e nao grava evidencia."""
    _registrar(client)
    db.upsert_vocab(user, "zebra", "zebra", None)
    linha = _palavra(user, "zebra")
    op = _oportunidade(user, linha["id"], "A1-U1", T0, source="llm")

    resp = client.post(
        f"/api/vocab/{linha['id']}/review",
        json={"response": "zebra", "opportunity_id": op},
    )
    assert resp.status_code == 422, resp.text
    assert _tentativas(user) == []


# ===========================================================================
# (7g) A SUCESSORA — nunca nasce vencida, sem colisao
# ===========================================================================


def test_sucessora_nunca_nasce_vencida(client, user):
    """(0d4) A sucessora nasce ESTRITAMENTE depois da resposta.

    A oportunidade venceu as 10h e foi respondida (errada) as 11h: a
    sucessora nasce depois das 11h, logo nao entra na coorte lida no
    instante da resposta.
    """
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    palavra = _palavra(user, "hello")
    op = _oportunidades(user, vocab_id=palavra["id"])[0]

    # O clock da resposta: 1 dia + 1h depois do vencimento.
    resposta_em = T0 + timedelta(days=1, hours=1)
    with _relogio(resposta_em):
        resp = client.post(
            f"/api/vocab/{palavra['id']}/review",
            json={"response": "adeus", "opportunity_id": op["id"]},
        )
        assert resp.status_code == 200, resp.text
        corpo = resp.json()
        sucessora = [
            o for o in _oportunidades(user) if o["id"] == corpo["successor_id"]
        ][0]
        assert _parse(sucessora["review_due_at"]) > resposta_em


def test_coorte_crece_de_1_para_2_quando_a_sucessora_vence(client, user):
    """(0d4) No instante da resposta a coorte tem SO a oportunidade
    original; depois que a sucessora vence, tem as DUAS."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    palavra = _palavra(user, "hello")
    op = _oportunidades(user, vocab_id=palavra["id"])[0]
    vencimento = _parse(op["review_due_at"])

    # Antes de responder: a coorte tem a oportunidade original.
    antes = scoring.retention_7d(user, now=vencimento)
    assert antes["n"] == 12

    resposta_em = vencimento + timedelta(hours=1)
    with _relogio(resposta_em):
        resp = client.post(
            f"/api/vocab/{palavra['id']}/review",
            json={"response": "adeus", "opportunity_id": op["id"]},
        )
        assert resp.status_code == 200, resp.text
        corpo = resp.json()

        # No instante da resposta: a sucessora NAO entra no denominador.
        na_resposta = scoring.retention_7d(user, now=resposta_em)
        assert na_resposta["n"] == 12

    # Depois que a sucessora vence: as DUAS entram.
    depois = scoring.retention_7d(
        user, now=_parse(corpo["successor_due_at"]) + timedelta(seconds=1)
    )
    assert depois["n"] == 13


def test_duas_submissoes_da_mesma_oportunidade(client, user):
    """(7g) Duas submissoes concorrentes da MESMA oportunidade: uma
    resposta e uma sucessora.

    A garantia vem do guard `status='pendente'` (a 2a submissao leva
    409 `oportunidade_ja_respondida`) e do indice unico da sucessora.
    """
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    palavra = _palavra(user, "hello")
    op = _oportunidades(user, vocab_id=palavra["id"])[0]

    with _relogio(T0 + timedelta(days=1)):
        primeiro = client.post(
            f"/api/vocab/{palavra['id']}/review",
            json={"response": "olá", "opportunity_id": op["id"]},
        )
        assert primeiro.status_code == 200, primeiro.text

        segundo = client.post(
            f"/api/vocab/{palavra['id']}/review",
            json={"response": "olá", "opportunity_id": op["id"]},
        )
        assert segundo.status_code == 409, segundo.text
        assert segundo.json()["detail"]["reason"] == "oportunidade_ja_respondida"

    # Uma resposta, uma sucessora pendente.
    assert len(_tentativas(user)) == 1
    pendentes = [
        o
        for o in _oportunidades(user)
        if o["status"] == "pendente" and o["vocab_id"] == palavra["id"]
    ]
    assert len(pendentes) == 1


def test_envio_antecipado_nao_grava_nada(client, user):
    """(7g2)(i) Uma oportunidade AINDA NAO vencida: 422 e nada gravado."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    palavra = _palavra(user, "hello")
    op = _oportunidades(user, vocab_id=palavra["id"])[0]

    # O clock no instante da exposicao: a oportunidade vence em 24h.
    with _relogio(T0):
        resp = client.post(
            f"/api/vocab/{palavra['id']}/review",
            json={"response": "olá", "opportunity_id": op["id"]},
        )
        assert resp.status_code == 422, resp.text
    assert _tentativas(user) == []
    assert [o["status"] for o in _oportunidades(user)] == ["pendente"] * 12
    assert len(_oportunidades(user)) == 12


def test_envio_apos_o_vencimento_e_aceito(client, user):
    """(7g2)(iii) Depois do vencimento: 200, evidencia gravada e UMA
    sucessora criada."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    palavra = _palavra(user, "hello")
    op = _oportunidades(user, vocab_id=palavra["id"])[0]

    with _relogio(T0 + timedelta(days=1)):
        resp = client.post(
            f"/api/vocab/{palavra['id']}/review",
            json={"response": "olá", "opportunity_id": op["id"]},
        )
        assert resp.status_code == 200, resp.text
    assert len(_tentativas(user)) == 1
    assert len(_oportunidades(user)) == 13


# ===========================================================================
# (7k) A MESMA PALAVRA EM DUAS UNIDADES = DUAS ASSOCIACOES
# ===========================================================================


def test_a_mesma_palavra_em_duas_unidades_sao_duas_oportunidades(user):
    """(0d)/(7k) `office` em `A1-U4` e em `A2-U5`: DUAS oportunidades
    (mesmo `vocab_id`, `unit_id` diferente)."""
    db.seed_unit_vocab(user, "A1-U4", now=T0)
    db.seed_unit_vocab(user, "A2-U5", now=T0)
    office = _palavra(user, "office")
    opps = _oportunidades(user, vocab_id=office["id"])
    assert len(opps) == 2
    assert {o["unit_id"] for o in opps} == {"A1-U4", "A2-U5"}


def test_responder_uma_unidade_nao_marca_a_outra(client, user):
    """(0d) Responder a oportunidade de `A1-U4` nao marca a de
    `A2-U5`."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U4", now=T0)
    db.seed_unit_vocab(user, "A2-U5", now=T0)
    office = _palavra(user, "office")
    op_a1 = _oportunidades(user, "A1-U4", office["id"])[0]
    op_a2 = _oportunidades(user, "A2-U5", office["id"])[0]

    with _relogio(T0 + timedelta(days=1)):
        resp = client.post(
            f"/api/vocab/{office['id']}/review",
            json={"response": "escritório", "opportunity_id": op_a1["id"]},
        )
        assert resp.status_code == 200, resp.text

    assert [o for o in _oportunidades(user) if o["id"] == op_a1["id"]][0][
        "status"
    ] == "respondida"
    assert [o for o in _oportunidades(user) if o["id"] == op_a2["id"]][0][
        "status"
    ] == "pendente"


def test_o_estado_do_sm2_e_por_associacao(client, user):
    """(0d2) Cada primeira sucessora mantem o intervalo derivado da
    SUA associacao (nenhuma herda o estado da outra)."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U4", now=T0)
    db.seed_unit_vocab(user, "A2-U5", now=T0)
    office = _palavra(user, "office")
    op_a1 = _oportunidades(user, "A1-U4", office["id"])[0]
    op_a2 = _oportunidades(user, "A2-U5", office["id"])[0]

    with _relogio(T0 + timedelta(days=1)):
        # Responde A2-U5 PRIMEIRO.
        primeiro = client.post(
            f"/api/vocab/{office['id']}/review",
            json={"response": "escritório", "opportunity_id": op_a2["id"]},
        )
        assert primeiro.status_code == 200, primeiro.text
        sucessora_a2 = [
            o for o in _oportunidades(user) if o["id"] == primeiro.json()["successor_id"]
        ][0]
        assert sucessora_a2["unit_id"] == "A2-U5"
        assert sucessora_a2["repetitions"] == 1
        assert sucessora_a2["interval_days"] == 1

        # Responde A1-U4 depois: a SUA sucessora nasce com o mesmo
        # intervalo derivado do estado da PROPRIA associacao.
        segundo = client.post(
            f"/api/vocab/{office['id']}/review",
            json={"response": "escritório", "opportunity_id": op_a1["id"]},
        )
        assert segundo.status_code == 200, segundo.text
        sucessora_a1 = [
            o for o in _oportunidades(user) if o["id"] == segundo.json()["successor_id"]
        ][0]
        assert sucessora_a1["unit_id"] == "A1-U4"
        assert sucessora_a1["repetitions"] == 1
        assert sucessora_a1["interval_days"] == 1


def test_auto_relato_intercalado_nao_muda_a_data_da_sucessora(client, user):
    """(0d3) Um auto-relato no meio NAO muda a data da proxima
    oportunidade verificada de cada associacao."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U4", now=T0)
    db.seed_unit_vocab(user, "A2-U5", now=T0)
    office = _palavra(user, "office")
    op_a1 = _oportunidades(user, "A1-U4", office["id"])[0]

    with _relogio(T0 + timedelta(days=1)):
        # O auto-relato intercalado (na PALAVRA compartilhada).
        auto = client.post(f"/api/vocab/{office['id']}/review", json={"grade": 5})
        assert auto.status_code == 200, auto.text

        resp = client.post(
            f"/api/vocab/{office['id']}/review",
            json={"response": "escritório", "opportunity_id": op_a1["id"]},
        )
        assert resp.status_code == 200, resp.text
        sucessora = [
            o for o in _oportunidades(user) if o["id"] == resp.json()["successor_id"]
        ][0]
        # A sucessora nasce do estado da PROPRIA associacao
        # (repetitions=1 -> 1 dia), nao do `due_at` reescrito pela
        # palavra.
        assert sucessora["interval_days"] == 1
        assert sucessora["repetitions"] == 1


def test_a_retencao_conta_as_duas_associacoes(user):
    """(7k) A retencao conta as DUAS oportunidades quando ambas estao
    na janela."""
    db.seed_unit_vocab(user, "A1-U4", now=T0)
    db.seed_unit_vocab(user, "A2-U5", now=T0)
    vencimento = T0 + timedelta(hours=24)
    ret = scoring.retention_7d(user, now=vencimento)
    office = _palavra(user, "office")
    da_unidade = _oportunidades(user, vocab_id=office["id"])
    assert ret["n"] == 24  # 12 + 12
    assert len(da_unidade) == 2


# ===========================================================================
# A LISTA DO PAINEL — sem a traducao (regra 19)
# ===========================================================================


def test_lista_de_oportunidades_nao_traz_a_traducao(client, user):
    """O `GET /api/learning/review/opportunities` devolve as oportunidades
    curadas vencidas SEM a traducao."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)

    with _relogio(T0 + timedelta(days=1)):
        resp = client.get("/api/learning/review/opportunities")
        assert resp.status_code == 200, resp.text
        corpo = resp.json()
    assert isinstance(corpo, list)
    assert len(corpo) == 12
    for item in corpo:
        assert set(item) == {
            "opportunity_id",
            "vocab_id",
            "en",
            "unit_id",
            "review_due_at",
        }
        assert "pt" not in item
        assert "answer_key" not in item


def test_lista_de_oportunidades_ignora_as_nao_vencidas(client, user):
    """A lista traz so as VENCIDAS."""
    _registrar(client)
    db.seed_unit_vocab(user, "A1-U1", now=T0)
    with _relogio(T0):
        resp = client.get("/api/learning/review/opportunities")
        assert resp.status_code == 200, resp.text
        assert resp.json() == []
