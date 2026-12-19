"""Testes da rota de insights de FAIXA DE TRABALHO (todo 9).

`GET /api/learning/level/insights` é um **ESPELHO DO ESTADO**: ela lê
`app.level.estimate_band` (LEITURA PURA — nunca escreve) e o que já
está persistido em `user_learning`. A reavaliação da faixa acontece
**apenas** em `app.level.evaluate_session`, disparado pelo `plan/finish`
(todo 7) — esta rota **NÃO** promove, **NÃO** rebaixa e **NÃO** chama
`evaluate_session`.

Provas (aceites do brief do todo 9, restricted to what THIS todo owns):
- (1) a faixa já promovida (persistida pelo `evaluate_session`, que é
  o ÚNICO escritor) é refletida: `nivel='A2'`, `source='adaptive'`,
  `reason` não vazio, `history` com 1 entrada;
- (1b) **sem** reavaliação (sessões plantadas, nunca encerradas) → a
  faixa **não** muda e o `reason` diz que a faixa ainda não foi
  reavaliada;
- (1c) cada condição ausente é nomeada no `reason`: bateria incompleta
  ("evidência insuficiente: 2 de 3"), sondagem errada ("sondagem não
  acertada"), sondagem pulada ("sondagem não realizada"), retenção
  abaixo do limiar ("retenção insuficiente");
- (1d) a **precedência** da fonte: com `level_source='manual'` a rota
  mostra `source='manual'` e o `reason` diz que o motor adaptativo
  está pausado — **sem** reavaliar;
- (2) a rota **NÃO ESCREVE**: contagens/linhas do banco idênticas
  antes e depois de N chamadas; e 2 chamadas devolvem o MESMO corpo;
- (3) `malformed_input`: sem sessão → 401; cookie inválido → 401; o
  `user_id` da sessão (nunca o do payload) decide o que é lido.

DB temporário por teste (`tmp_path` + `DB_PATH`) e NENHUMA rota de
sucessor é exercitada (o `plan/finish` é do todo 7).
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db, level, scoring
from app.main import app

# ---------------------------------------------------------------------------
# Relógio congelado
# ---------------------------------------------------------------------------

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
    estimate_band = level.estimate_band
    monkeypatch.setattr(level, "estimate_band", lambda user_id, now=None:
                        estimate_band(user_id, now=now if now is not None else T0 + DIA * 2))
    retention = scoring.retention_7d
    monkeypatch.setattr(scoring, "retention_7d", lambda user_id, now=None:
                        retention(user_id, now=now if now is not None else T0 + DIA * 2))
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
# Helpers de seed (plantados por fixture — o produtor real é o todo 7/8)
# ---------------------------------------------------------------------------


def _perfil(user_id, nivel="A1", level_source="placement", support_level="scaffold_medio"):
    """Linha de `user_learning` (perfil de trabalho do aluno)."""
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_learning (user_id, nivel, criado_em, atualizado_em,"
                " level_source, placement_taken_at, support_level)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    int(user_id),
                    nivel,
                    _iso(T0),
                    _iso(T0),
                    level_source,
                    _iso(T0),
                    support_level,
                ),
            )
    finally:
        conn.close()


def _sessao(user_id, quando, status="encerrada", unit_id="A1-U1"):
    """Sessão de trabalho do aluno."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO learning_sessions (user_id, titulo, criado_em,"
                " atualizado_em, status, unit_id, plan_date)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    int(user_id),
                    "sessão",
                    _iso(quando),
                    _iso(quando),
                    status,
                    unit_id,
                    quando.date().isoformat(),
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _evidencia(
    user_id,
    session_id,
    unit_id,
    item_id,
    score,
    quando,
    step_id=None,
    kind="closed_item",
    evidence_state="verificada",
):
    """Evidência (`attempts`) plantada pela fixture."""
    if evidence_state == "verificada":
        acertos, total = (1 if score >= scoring.STEP_COMPLETE_MIN_SCORE else 0), 1
    else:
        acertos, total = 0, 0
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " evidence_state, step_id, kind, item_id, details_json, submitted_at,"
                " session_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(user_id),
                    unit_id,
                    acertos,
                    total,
                    _iso(quando),
                    evidence_state,
                    step_id or f"{unit_id}-s1",
                    kind,
                    item_id,
                    json.dumps({"score": score}),
                    _iso(quando),
                    int(session_id),
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _bateria(user_id, session_id, unit_id, quando, acertos=3):
    """Bateria fechada da sessão: `acertos` itens `verificada` distintos."""
    for indice in range(acertos):
        _evidencia(
            user_id,
            session_id,
            unit_id,
            f"{unit_id}-s1-i{indice + 1}",
            1.0,
            quando + timedelta(minutes=indice),
            step_id=f"{unit_id}-s1",
        )


def _bateria_com_erro(user_id, session_id, unit_id, quando, acertos=0, total=3):
    """Bateria fechada com `acertos` acertos e `total` itens distintos."""
    for indice in range(total):
        _evidencia(
            user_id,
            session_id,
            unit_id,
            f"{unit_id}-s1-i{indice + 1}",
            1.0 if indice < acertos else 0.0,
            quando + timedelta(minutes=indice),
            step_id=f"{unit_id}-s1",
        )


def _sondagem(
    user_id,
    session_id,
    unit_id="A2-U1",
    score=1.0,
    quando=None,
    evidence_state="verificada",
):
    """Item de sondagem da faixa seguinte (`kind='sondagem'`)."""
    _evidencia(
        user_id,
        session_id,
        unit_id,
        f"{unit_id}-s1-i1",
        score,
        quando or T0,
        step_id=f"{unit_id}-s1",
        kind="sondagem",
        evidence_state=evidence_state,
    )


def _vocab_curado(user_id, en, pt, unit_id="A1-U1"):
    """Palavra curada (`source='curated'`)."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO vocab (user_id, en, pt, example_en, ease, repetitions,"
                " interval_days, due_at, created_at, source, first_seen_at, unit_id)"
                " VALUES (?, ?, ?, ?, 2.5, 0, 0, ?, ?, 'curated', ?, ?)",
                (
                    int(user_id),
                    en,
                    pt,
                    f"Example of {en}.",
                    _iso(T0),
                    _iso(T0),
                    _iso(T0),
                    unit_id,
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _oportunidade(user_id, vocab_id, unit_id, review_due_at, status="pendente", attempt_id=None):
    """Oportunidade de revisão (a coorte da retenção)."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO review_opportunities (user_id, vocab_id, source, unit_id,"
                " review_due_at, status, created_at, ease, repetitions, interval_days,"
                " attempt_id, responded_at)"
                " VALUES (?, ?, 'curated', ?, ?, ?, ?, 2.5, 0, 0, ?, ?)",
                (
                    int(user_id),
                    int(vocab_id),
                    unit_id,
                    _iso(review_due_at),
                    status,
                    _iso(T0),
                    attempt_id,
                    _iso(T0) if attempt_id else None,
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _resposta_curada(user_id, quando):
    """Evidência `verificada` ACERTADA (o numerador da retenção)."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " evidence_state, step_id, kind, item_id, details_json, submitted_at)"
                " VALUES (?, 'A1-U1', 1, 1, ?, 'verificada', 'srs', 'srs_closed_item', NULL,"
                " ?, ?)",
                (int(user_id), _iso(quando), json.dumps({"score": 1.0}), _iso(quando)),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _retencao_alta(user_id, n=4, acertadas=4, prefixo="w"):
    """Coorte curada com retenção alta (>= `LEVEL_RETENTION_MIN`)."""
    base = T0 - timedelta(hours=1)
    for indice in range(n):
        vocab_id = _vocab_curado(user_id, f"{prefixo}{indice}", f"palavra{indice}")
        due_at = base - timedelta(hours=indice)
        if indice < acertadas:
            attempt_id = _resposta_curada(user_id, due_at)
            _oportunidade(
                user_id,
                vocab_id,
                "A1-U1",
                due_at,
                status="respondida",
                attempt_id=attempt_id,
            )
        else:
            _oportunidade(user_id, vocab_id, "A1-U1", due_at, status="pendente")
    return n


def _perfil_leitura(user_id):
    """Linha de `user_learning` lida direto do banco."""
    conn = db.get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM user_learning WHERE user_id = ?", (int(user_id),)
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def _contagem(user_id, tabela):
    """Contagem de linhas da tabela para o usuário."""
    conn = db.get_connection()
    try:
        return int(
            conn.execute(
                f"SELECT COUNT(*) FROM {tabela} WHERE user_id = ?", (int(user_id),)
            ).fetchone()[0]
        )
    finally:
        conn.close()


def _snapshot(user_id):
    """Retrato do banco (contagens + linha de `user_learning`)."""
    perfil = _perfil_leitura(user_id)
    return {
        "attempts": _contagem(user_id, "attempts"),
        "sessoes": _contagem(user_id, "learning_sessions"),
        "oportunidades": _contagem(user_id, "review_opportunities"),
        "perfil": dict(perfil) if perfil else None,
    }


def _insights(client):
    """GET dos insights (200 esperado)."""
    resp = client.get("/api/learning/level/insights")
    assert resp.status_code == 200, resp.text
    return resp.json()


# ===========================================================================
# (1) A faixa já decidida é refletida (a rota NÃO promove)
# ===========================================================================


def test_insights_reflect_promoted_band_and_history(client, ana):
    """(1) a faixa promovida pelo ÚNICO escritor (`evaluate_session`, do
    predecessor) é refletida: `nivel='A2'`, `source='adaptive'`, `reason`
    não vazio e `history` com 1 entrada."""
    _perfil(ana["id"], nivel="A1", level_source="placement")
    _retencao_alta(ana["id"], prefixo="v")
    sessao_antiga = _sessao(ana["id"], T0)
    _bateria(ana["id"], sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(ana["id"], T0 + DIA)
    _bateria(ana["id"], sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(ana["id"], sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    # O ÚNICO escritor da faixa (o predecessor, todo 5) promove.
    resultado = level.evaluate_session(ana["id"], sessao_nova, T0 + DIA)
    assert resultado["decisao"] == "promover"

    corpo = _insights(client)

    assert corpo["nivel"] == "A2"
    assert corpo["source"] == "adaptive"
    assert corpo["reason"]
    assert corpo["nivel_anterior"] == "A1"
    assert len(corpo["history"]) == 1
    assert corpo["history"][0]["from"] == "A1"
    assert corpo["history"][0]["to"] == "A2"
    assert corpo["evidence"]["sessions_elegiveis"] >= 2


def test_insights_does_not_promote_on_its_own(client, ana):
    """(1b) **sem** reavaliação (sessões plantadas, nunca encerradas) a
    faixa NÃO muda: o GET é um espelho, não um gatilho."""
    _perfil(ana["id"], nivel="A1", level_source="placement")
    _retencao_alta(ana["id"], prefixo="v")
    sessao = _sessao(ana["id"], T0, status="em_andamento")
    _bateria(ana["id"], sessao, "A1-U1", T0)
    _sondagem(ana["id"], sessao, "A2-U1", score=1.0, quando=T0)

    corpo = _insights(client)

    assert corpo["nivel"] == "A1"
    assert _perfil_leitura(ana["id"])["nivel"] == "A1"
    assert _perfil_leitura(ana["id"])["level_source"] == "placement"


# ===========================================================================
# (1c) Cada condição ausente é nomeada no `reason`
# ===========================================================================


def test_insights_reason_names_the_missing_battery(client, ana):
    """(1c)(i) bateria com 2 de 3 itens verificados → o `reason` cita
    "evidência insuficiente: 2 de 3"."""
    _perfil(ana["id"], nivel="A1", level_source="placement")
    _retencao_alta(ana["id"], prefixo="v")
    sessao_antiga = _sessao(ana["id"], T0)
    _bateria(ana["id"], sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(ana["id"], T0 + DIA)
    _bateria_com_erro(ana["id"], sessao_nova, "A1-U1", T0 + DIA, acertos=2, total=2)
    _sondagem(ana["id"], sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    corpo = _insights(client)

    assert corpo["nivel"] == "A1"
    assert "evidência insuficiente: 2 de 3" in corpo["reason"]


def test_insights_reason_names_the_wrong_sondagem(client, ana):
    """(1c)(ii) sondagem RESPONDIDA ERRADA → o `reason` cita "sondagem
    não acertada"."""
    _perfil(ana["id"], nivel="A1", level_source="placement")
    _retencao_alta(ana["id"], prefixo="v")
    sessao_antiga = _sessao(ana["id"], T0)
    _bateria(ana["id"], sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(ana["id"], T0 + DIA)
    _bateria(ana["id"], sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(ana["id"], sessao_nova, "A2-U1", score=0.0, quando=T0 + DIA)

    corpo = _insights(client)

    assert corpo["nivel"] == "A1"
    assert "sondagem não acertada" in corpo["reason"]


def test_insights_reason_names_the_skipped_sondagem(client, ana):
    """(1c)(iii) sondagem PULADA → o `reason` cita "sondagem não
    realizada"."""
    _perfil(ana["id"], nivel="A1", level_source="placement")
    _retencao_alta(ana["id"], prefixo="v")
    sessao_antiga = _sessao(ana["id"], T0)
    _bateria(ana["id"], sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(ana["id"], T0 + DIA)
    _bateria(ana["id"], sessao_nova, "A1-U1", T0 + DIA)

    corpo = _insights(client)

    assert corpo["nivel"] == "A1"
    assert "sondagem não realizada" in corpo["reason"]


def test_insights_reason_names_the_low_retention(client, ana):
    """(1c)(iv) retenção abaixo de `LEVEL_RETENTION_MIN` → o `reason` cita
    "retenção insuficiente"."""
    _perfil(ana["id"], nivel="A1", level_source="placement")
    # Coorte de 4 oportunidades com 1 respondida corretamente → 0.25.
    _retencao_alta(ana["id"], n=4, acertadas=1, prefixo="w1")
    sessao_antiga = _sessao(ana["id"], T0)
    _bateria(ana["id"], sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(ana["id"], T0 + DIA)
    _bateria(ana["id"], sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(ana["id"], sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    corpo = _insights(client)

    assert corpo["nivel"] == "A1"
    assert "retenção insuficiente" in corpo["reason"]
    assert corpo["evidence"]["retention_7d"] < level.LEVEL_RETENTION_MIN
    assert corpo["evidence"]["retention_n"] == 4


# ===========================================================================
# (1d) Precedência da fonte: `manual` PAUSA o motor adaptativo
# ===========================================================================


def test_insights_manual_override_shows_the_pause(client, ana):
    """(1d) com `level_source='manual'` a rota mostra `source='manual'` e
    o `reason` explica que o motor adaptativo está pausado — **sem**
    reavaliar (a faixa e o `level_source` ficam intactos)."""
    _perfil(ana["id"], nivel="A1", level_source="manual")
    _retencao_alta(ana["id"], prefixo="v")
    sessao_antiga = _sessao(ana["id"], T0)
    _bateria(ana["id"], sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(ana["id"], T0 + DIA)
    _bateria(ana["id"], sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(ana["id"], sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    corpo = _insights(client)

    assert corpo["source"] == "manual"
    assert corpo["nivel"] == "A1"
    assert "pausada" in corpo["reason"]
    # O GET NÃO reavaliou: a faixa e a origem continuam intactas.
    perfil = _perfil_leitura(ana["id"])
    assert perfil["nivel"] == "A1"
    assert perfil["level_source"] == "manual"
    assert perfil["level_history_json"] in (None, "", "[]")


def test_insights_llm_suggestion_never_changes_the_band(client, ana):
    """(7) o `level_suggestion` do LLM NUNCA vira faixa: nem a rota de
    insights o aplica (o GET é leitura pura), nem a sessão sem
    bateria/sondagem qualificada promove."""
    _perfil(ana["id"], nivel="A1", level_source="placement")
    # Sessão plantada SEM bateria fechada e SEM sondagem: nada muda.
    sessao = _sessao(ana["id"], T0)
    _evidencia(
        ana["id"],
        sessao,
        "A1-U1",
        "A1-U1-s4-i1",
        0.0,
        T0,
        step_id="A1-U1-s4",
        kind="free_production",
        evidence_state="praticada",
    )
    # A "sugestão" do LLM é só um texto — a rota não a lê nem a aplica.
    assert "C1" not in json.dumps(_insights(client))

    corpo = _insights(client)
    assert corpo["nivel"] == "A1"
    assert _perfil_leitura(ana["id"])["nivel"] == "A1"


def test_insights_manual_source_prefixes_the_pause_over_a_stale_reason(
    client, ana
):
    """(1d) com `level_reason` gravado de uma decisão ANTERIOR (que não
    fala de pausa), a rota PREPÕE o motivo da pausa manual — a
    precedência é da rota, não um efeito colateral do motor."""
    _perfil(ana["id"], nivel="A1", level_source="manual")
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET level_reason = ? WHERE user_id = ?",
                ("faixa mantida em A1: motivo de uma decisão ANTERIOR", int(ana["id"])),
            )
    finally:
        conn.close()

    corpo = _insights(client)

    assert corpo["source"] == "manual"
    assert corpo["reason"].startswith(level.MOTIVO_PAUSA_MANUAL)
    assert "motivo de uma decisão ANTERIOR" in corpo["reason"]


# ===========================================================================
# (2) A rota é LEITURA PURA: NADA é gravado
# ===========================================================================


def test_insights_never_writes_to_the_database(client, ana):
    """(2) N chamadas ao GET não mudam NADA no banco: contagens de
    linhas e a linha de `user_learning` são idênticas antes e depois."""
    _perfil(ana["id"], nivel="A1", level_source="placement")
    _retencao_alta(ana["id"], prefixo="v")
    sessao = _sessao(ana["id"], T0)
    _bateria(ana["id"], sessao, "A1-U1", T0)

    antes = _snapshot(ana["id"])
    for _ in range(3):
        _insights(client)
    depois = _snapshot(ana["id"])

    assert depois == antes
    # Nenhum marcador de avaliação foi gravado (o `evaluate_session` é
    # o único que grava `band_evaluated_at`).
    conn = db.get_connection()
    try:
        avaliadas = conn.execute(
            "SELECT COUNT(*) FROM learning_sessions WHERE band_evaluated_at IS NOT NULL"
        ).fetchone()[0]
    finally:
        conn.close()
    assert int(avaliadas) == 0


def test_insights_two_calls_return_the_same_body(client, ana):
    """(2) 2 chamadas seguidas devolvem o MESMO corpo (a rota é
    determinística e não acumula estado)."""
    _perfil(ana["id"], nivel="A1", level_source="placement")
    sessao = _sessao(ana["id"], T0)
    _bateria(ana["id"], sessao, "A1-U1", T0)

    primeiro = _insights(client)
    segundo = _insights(client)

    assert primeiro == segundo


def test_insights_follows_the_persisted_band(client, ana):
    """`stale_state`: mudar `user_learning.nivel` muda a resposta — a
    rota lê o estado persistido, não um cache."""
    _perfil(ana["id"], nivel="A1", level_source="placement")

    antes = _insights(client)
    assert antes["nivel"] == "A1"

    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET nivel = 'B1' WHERE user_id = ?",
                (int(ana["id"]),),
            )
    finally:
        conn.close()

    depois = _insights(client)
    assert depois["nivel"] == "B1"


# ===========================================================================
# (3) `malformed_input`: autenticação e escopo do usuário
# ===========================================================================


def test_insights_requires_authentication(client):
    """(3) sem sessão → 401 (nunca 500, nunca vaza dado)."""
    resp = client.get("/api/learning/level/insights")
    assert resp.status_code == 401


def test_insights_rejects_an_invalid_cookie(client, ana):
    """(3) cookie de sessão INVÁLIDO → 401 (não 500)."""
    client.cookies.set("session", "token-que-nao-existe")
    resp = client.get("/api/learning/level/insights")
    assert resp.status_code == 401


def test_insights_rejects_a_session_of_a_removed_user(client, ana):
    """(3) sessão cujo usuário foi removido → 401 (nunca 500, nunca
    vazamento de dados de outro aluno)."""
    orfa = client.post(
        "/api/auth/register",
        json={"nome": "Orfa", "email": "orfa@example.com", "senha": "senha-forte-3"},
    )
    assert orfa.status_code == 201, orfa.text
    token = "token-de-usuario-removido"
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO sessions (token_hash, user_id, criado_em, expira_em)"
                " VALUES (?, ?, ?, ?)",
                (
                    auth._token_hash(token),
                    int(orfa.json()["id"]),
                    _iso(T0),
                    _iso(T0 + timedelta(days=30)),
                ),
            )
            conn.execute("DELETE FROM users WHERE id = ?", (int(orfa.json()["id"]),))
    finally:
        conn.close()

    client.cookies.set("session", token)
    resp = client.get("/api/learning/level/insights")
    assert resp.status_code in (401, 403)
    assert "nivel" not in (resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {})


def test_insights_reads_only_the_session_user(client, ana):
    """(3) o `user_id` vem da SESSÃO: outro aluno não enxerga a faixa
    nem o histórico do primeiro."""
    _perfil(ana["id"], nivel="A1", level_source="placement")
    _sessao(ana["id"], T0)
    _bateria(ana["id"], _sessao(ana["id"], T0), "A1-U1", T0)

    corpo_ana = _insights(client)
    assert corpo_ana["nivel"] == "A1"

    client.post("/api/auth/logout")
    resp = client.post(
        "/api/auth/register",
        json={"nome": "Bia", "email": "bia@example.com", "senha": "senha-forte-2"},
    )
    assert resp.status_code == 201, resp.text

    corpo_bia = _insights(client)
    assert corpo_bia["nivel"] is None
    assert corpo_bia["history"] == []
    assert corpo_bia["evidence"]["sessions_elegiveis"] == 0


# ===========================================================================
# (4) Contrato do payload
# ===========================================================================


def test_insights_accuracy_is_null_below_the_minimum_denominator(client, ana):
    """Regra 6: a taxa de acerto só é EXIBIDA com denominador (`n >=
    EVIDENCE_MIN_ITEMS_FOR_RATE`); abaixo disso é `null` — nunca 0. O
    denominador (`bateria_itens`) continua visível."""
    _perfil(ana["id"], nivel="A1", level_source="placement")
    sessao = _sessao(ana["id"], T0)
    _bateria_com_erro(ana["id"], sessao, "A1-U1", T0, acertos=1, total=2)

    corpo = _insights(client)

    evidencia = corpo["evidence"]
    assert evidencia["bateria_itens"] == 2
    assert evidencia["accuracy"] is None


def test_insights_returns_the_contracted_shape(client, ana):
    """O payload tem as chaves do contrato: faixa, faixa anterior,
    confiança, razão, origem, apoio, histórico e evidência."""
    _perfil(ana["id"], nivel="A1", level_source="placement")

    corpo = _insights(client)

    for chave in (
        "nivel",
        "nivel_anterior",
        "confidence",
        "level_confidence",
        "reason",
        "source",
        "support_level",
        "support_adjustment",
        "history",
        "evidence",
    ):
        assert chave in corpo, chave
    assert isinstance(corpo["history"], list)
    assert isinstance(corpo["confidence"], float)
    assert isinstance(corpo["reason"], str) and corpo["reason"]
    for chave in (
        "sessions_elegiveis",
        "accuracy",
        "retention_7d",
        "retention_n",
    ):
        assert chave in corpo["evidence"], chave


def test_insights_reason_says_the_band_was_not_re_evaluated(client, ana):
    """Sem `level_reason` gravado e com sessão encerrada ainda não
    avaliada, o `reason` avisa que a faixa ainda não foi reavaliada (o
    GET não dispara a reavaliação — quem reavalia é o `plan/finish`)."""
    _perfil(ana["id"], nivel="A1", level_source="placement")
    sessao = _sessao(ana["id"], T0)
    _bateria(ana["id"], sessao, "A1-U1", T0)

    corpo = _insights(client)

    assert "ainda não reavaliada" in corpo["reason"]


def test_insights_shows_the_persisted_band_not_the_speculative_estimate(
    client, ana
):
    """A faixa mostrada é a PERSISTIDA (`user_learning.nivel`), NUNCA a
    estimativa especulativa do motor: com tudo pronto para promover mas
    SEM `evaluate_session` (o gatilho é o `plan/finish`), o motor estima
    A2 e a rota mostra A1 (o que está gravado) + a nota de "ainda não
    reavaliada"."""
    _perfil(ana["id"], nivel="A1", level_source="placement")
    _retencao_alta(ana["id"], prefixo="v")
    sessao_antiga = _sessao(ana["id"], T0)
    _bateria(ana["id"], sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(ana["id"], T0 + DIA)
    _bateria(ana["id"], sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(ana["id"], sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    # O motor ESTIMARIA a promoção (mas a gravação é do `plan/finish`).
    estimativa = level.estimate_band(ana["id"])
    assert estimativa["nivel"] == "A2"

    corpo = _insights(client)

    # A rota mostra o PERSISTIDO (A1), não a estimativa (A2).
    assert corpo["nivel"] == "A1"
    assert _perfil_leitura(ana["id"])["nivel"] == "A1"
    assert "ainda não reavaliada" in corpo["reason"]


def test_insights_reason_has_no_pending_note_after_the_evaluation(client, ana):
    """Depois da reavaliação (a sessão avaliada tem `band_evaluated_at`),
    o `reason` é o da decisão gravada e NÃO carrega a nota de "faixa
    ainda não reavaliada"."""
    _perfil(ana["id"], nivel="A1", level_source="placement")
    _retencao_alta(ana["id"], prefixo="v")
    sessao_antiga = _sessao(ana["id"], T0)
    _bateria(ana["id"], sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(ana["id"], T0 + DIA)
    _bateria(ana["id"], sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(ana["id"], sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)
    level.evaluate_session(ana["id"], sessao_nova, T0 + DIA)

    corpo = _insights(client)

    assert corpo["nivel"] == "A2"
    assert "ainda não reavaliada" not in corpo["reason"]
    assert "promovida de A1 para A2" in corpo["reason"]
