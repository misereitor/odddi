"""Testes do `app/level.py` (todo 5): faixa curricular adaptativa.

Provas (aceites do brief do todo 5):
- (1) 1 sessão elegível → a faixa NÃO muda (exige 2) e `confidence < 1`;
- (2) 2 sessões sem itens da faixa seguinte e sem coorte de retenção → a
  faixa NÃO avança e o `reason` nomeia as duas condições;
- (3) 2 sessões ENCERRADAS + retenção >= 0.80 + bateria fechada +
  sondagem ACERTADA E VERIFICADA → A1 → A2, `level_source='adaptive'`,
  `level_history_json` com 1 entrada;
- (3b) cada condição ausente impede a promoção e é nomeada no `reason`;
- (3c) a sondagem NUNCA altera a accuracy da bateria (3/3 com sondagem
  errada continua 3/3) e a sessão continua elegível;
- (3d) a JANELA DE PROMOÇÃO é a das 2 mais RECENTES com bateria fechada
  (caso limite `3/3, 3/3, 0/3` NÃO promove) e a retenção é RELIDA no
  instante do `finish`;
- (4) 2 sessões com accuracy 0.2 → a faixa recua de A2 para A1;
- (5) 3 sessões sem ganho → `support_adjustment` com DUAS ações
  nomeadas e o `support_level` GRAVADO;
- (6) evidência incompleta → nada muda;
- (7) `level_source='manual'` → a faixa não muda e o `level_reason` diz
  que o motor foi pausado;
- (8) `placement_taken_at` não muda quando a faixa muda via adaptativo;
- (9) `level_history_json` acumula (2 mudanças = 2 entradas, a primeira
  nunca é reescrita);
- (10) gatilho único (`evaluate_session` 2x = no-op) e sessão não
  encerrada = no-op;
- (11) a faixa de uma sessão é FIXADA no início (`assignment_json`) e a
  sessão seguinte usa a nova faixa;
- (v) dedup da bateria (o mesmo `item_id` em `repeat` e `new` conta
  UMA vez) e o número da bateria vem da ocorrência ATIVA.

DB temporário por teste (`tmp_path` + `DB_PATH`), relógio congelado
(`now=` injetável) e NENHUMA rota de sucessor é exercitada.
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from app import db, level, scoring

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
    db.init_db()
    yield path


@pytest.fixture()
def user(db_file):
    return db.create_user("Ana", "ana@example.com", "hash-ana")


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


def _perfil_legacy_null(user_id, nivel="A1"):
    """Perfil legado: `level_source` NULL (tratado como 'placement')."""
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_learning (user_id, nivel, criado_em, atualizado_em)"
                " VALUES (?, ?, ?, ?)",
                (int(user_id), nivel, _iso(T0), _iso(T0)),
            )
    finally:
        conn.close()


def _sessao(user_id, quando, status="encerrada", unit_id="A1-U1", assignment=None):
    """Sessão de trabalho do aluno."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO learning_sessions (user_id, titulo, criado_em,"
                " atualizado_em, status, unit_id, assignment_json, plan_date)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(user_id),
                    "sessão",
                    _iso(quando),
                    _iso(quando),
                    status,
                    unit_id,
                    json.dumps(assignment) if assignment is not None else None,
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
    occurrence_id=None,
):
    """Evidência (`attempts`) plantada pela fixture.

    `acertos`/`total` seguem o contrato de `app/scoring.py`: item
    `verificada` avaliado → `total=1` e `acertos=1` quando o score
    passou do limiar; `desconhecida`/`praticada` → `total=0`.
    """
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
                " session_id, occurrence_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                    occurrence_id,
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _bateria(user_id, session_id, unit_id, quando, acertos=3, step_id=None):
    """Bateria fechada da sessão: `acertos` itens `verificada` distintos."""
    itens = []
    for indice in range(acertos):
        item_id = f"{unit_id}-s1-i{indice + 1}"
        itens.append(
            _evidencia(
                user_id,
                session_id,
                unit_id,
                item_id,
                1.0,
                quando + timedelta(minutes=indice),
                step_id=step_id or f"{unit_id}-s1",
            )
        )
    return itens


def _bateria_com_erro(user_id, session_id, unit_id, quando, acertos=0, total=3):
    """Bateria fechada com `acertos` acertos e `total` itens distintos."""
    for indice in range(total):
        item_id = f"{unit_id}-s1-i{indice + 1}"
        _evidencia(
            user_id,
            session_id,
            unit_id,
            item_id,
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


def _oportunidade(
    user_id, vocab_id, unit_id, review_due_at, source="curated", status="pendente",
    attempt_id=None,
):
    """Oportunidade de revisão (a coorte da retenção)."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO review_opportunities (user_id, vocab_id, source, unit_id,"
                " review_due_at, status, created_at, ease, repetitions, interval_days,"
                " attempt_id, responded_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 2.5, 0, 0, ?, ?)",
                (
                    int(user_id),
                    int(vocab_id),
                    source,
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
    """Evidência `verificada` ACERTADA (o numerator da retenção)."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " evidence_state, step_id, kind, item_id, details_json, submitted_at)"
                " VALUES (?, ?, 1, 1, ?, 'verificada', 'srs', 'srs_closed_item', NULL,"
                " ?, ?)",
                (
                    int(user_id),
                    "A1-U1",
                    _iso(quando),
                    json.dumps({"score": 1.0}),
                    _iso(quando),
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _retencao_alta(user_id, n=4, acertadas=4, prefixo="w", base=None):
    """Coorte curada com retenção alta (>= LEVEL_RETENTION_MIN).

    A coorte é a janela de 7 dias (regra 10) e é uma JANELA MÓVEL: o
    denominador são TODAS as oportunidades curadas agendadas na
    janela (respondidas ou não) e o numerador são as respondidas com
    acerto verificado pelo servidor.

    As oportunidades são agendadas no PASSADO (`base` = T0 - 1h) e as
    respondidas apontam para uma evidência `verificada` acertada — o
    estado da coorte é plantado pela fixture (o agendamento curado é do
    todo 11). Assim a leitura da retenção é estável em QUALQUER
    instante dentro da janela de 7 dias: não há sucessora do SM-2
    para inflar o denominador.
    """
    base = base or (T0 - timedelta(hours=1))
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


def _historico(user_id):
    """`level_history_json` parseado."""
    linha = _perfil_leitura(user_id)
    if not linha or not linha.get("level_history_json"):
        return []
    return json.loads(linha["level_history_json"])


def _sessao_leitura(user_id, session_id):
    """Linha de `learning_sessions` lida direto do banco."""
    conn = db.get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM learning_sessions WHERE id = ? AND user_id = ?",
            (int(session_id), int(user_id)),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


# ===========================================================================
# (1) Evidência insuficiente: 1 sessão não move a faixa
# ===========================================================================


def test_insufficient_one_session_does_not_move_band_and_confidence_below_one(user):
    """(1) 1 sessão elegível com accuracy 1.0 → a faixa NÃO muda (exige
    `LEVEL_MIN_SESSIONS` = 2) e `confidence < 1`."""
    _perfil(user, nivel="A1", level_source="placement")
    sessao = _sessao(user, T0)
    _bateria(user, sessao, "A1-U1", T0)

    estimativa = level.estimate_band(user, T0)

    assert estimativa["nivel"] == "A1"
    assert estimativa["nivel_anterior"] == "A1"
    assert estimativa["confidence"] < 1
    assert "evidência insuficiente" in estimativa["reason"]
    assert _perfil_leitura(user)["nivel"] == "A1"


# ===========================================================================
# (2) 2 sessões sem sondagem e sem retenção → não avança
# ===========================================================================


def test_insufficient_without_sondagem_and_retention_names_both_conditions(user):
    """(2) 2 sessões elegíveis com accuracy 0.9, SEM itens da faixa
    seguinte e SEM coorte de retenção → a faixa NÃO avança e o `reason`
    nomeia a falta de evidência de itens da faixa seguinte E de
    retenção."""
    _perfil(user, nivel="A1", level_source="placement")
    for indice in range(2):
        sessao = _sessao(user, T0 + indice * DIA)
        _bateria(user, sessao, "A1-U1", T0 + indice * DIA)

    estimativa = level.estimate_band(user, T0 + 2 * DIA)

    assert estimativa["nivel"] == "A1"
    reason = estimativa["reason"]
    assert "faixa seguinte" in reason
    assert "retenção insuficiente" in reason
    assert _perfil_leitura(user)["nivel"] == "A1"


# ===========================================================================
# (3) Promoção: as QUATRO condições cumulativas
# ===========================================================================


def test_promote_a1_to_a2_with_all_four_conditions(user):
    """(3) 2 sessões ENCERRADAS com accuracy >= 0.80 + retenção a 7 dias
    >= 0.80 + bateria fechada (3 itens `verificada` distintos) +
    sondagem da faixa seguinte ACERTADA E VERIFICADA → a faixa avança de
    A1 para A2, `level_source='adaptive'`, `level_reason` não vazio e
    `level_history_json` com 1 entrada `{from:'A1', to:'A2'}`."""
    _perfil(user, nivel="A1", level_source="placement")
    _retencao_alta(user, prefixo='v')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(user, sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    resultado = level.evaluate_session(user, sessao_nova, T0 + DIA)

    assert resultado["decisao"] == "promover"
    assert resultado["nivel"] == "A2"
    assert resultado["mudou"] is True

    perfil = _perfil_leitura(user)
    assert perfil["nivel"] == "A2"
    assert perfil["level_source"] == "adaptive"
    assert perfil["level_reason"]
    assert perfil["level_updated_at"]

    historico = _historico(user)
    assert len(historico) == 1
    assert historico[0]["from"] == "A1"
    assert historico[0]["to"] == "A2"
    assert historico[0]["at"]
    assert historico[0]["reason"]


def test_promote_requires_sondagem_verificada_and_correct(user):
    """(3) a sondagem promoting precisa, NA MESMA TENTATIVA,
    `evidence_state='verificada'` E `score >= LEVEL_MIN_ACCURACY_UP`."""
    _perfil(user, nivel="A1", level_source="placement")
    _retencao_alta(user, prefixo='v')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(
        user,
        sessao_nova,
        "A2-U1",
        score=1.0,
        quando=T0 + DIA,
        evidence_state="desconhecida",
    )

    resultado = level.evaluate_session(user, sessao_nova, T0 + DIA)

    assert resultado["decisao"] != "promover"
    assert _perfil_leitura(user)["nivel"] == "A1"
    assert "sondagem não verificada" in resultado["reason"]


# ===========================================================================
# (3b) Cada condição ausente impede a promoção e é nomeada
# ===========================================================================


def test_promote_blocked_when_session_is_not_encerrada(user):
    """(3b)(i) sessão ainda ABERTA → sem promoção."""
    _perfil(user, nivel="A1", level_source="placement")
    _retencao_alta(user, prefixo='v')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA, status="em_andamento")
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(user, sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    resultado = level.evaluate_session(user, sessao_nova, T0 + DIA)

    assert resultado["decisao"] == "ignorar"
    assert _perfil_leitura(user)["nivel"] == "A1"
    assert _sessao_leitura(user, sessao_nova)["band_evaluated_at"] is None


def test_promote_blocked_when_battery_incomplete_names_the_count(user):
    """(3b)(ii) bateria com 2 de 3 itens verificados → sem promoção e o
    `reason` cita "evidência insuficiente: 2 de 3"."""
    _perfil(user, nivel="A1", level_source="placement")
    _retencao_alta(user, prefixo='v')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria_com_erro(user, sessao_nova, "A1-U1", T0 + DIA, acertos=2, total=2)
    _sondagem(user, sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    resultado = level.evaluate_session(user, sessao_nova, T0 + DIA)

    assert resultado["decisao"] != "promover"
    assert _perfil_leitura(user)["nivel"] == "A1"
    assert "evidência insuficiente: 2 de 3" in resultado["reason"]


def test_promote_blocked_when_sondagem_wrong_names_it(user):
    """(3b)(iii) sondagem RESPONDIDA ERRADA → sem promoção e o `reason`
    cita "sondagem não acertada"."""
    _perfil(user, nivel="A1", level_source="placement")
    _retencao_alta(user, prefixo='v')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(user, sessao_nova, "A2-U1", score=0.0, quando=T0 + DIA)

    resultado = level.evaluate_session(user, sessao_nova, T0 + DIA)

    assert resultado["decisao"] != "promover"
    assert _perfil_leitura(user)["nivel"] == "A1"
    assert "sondagem não acertada" in resultado["reason"]


def test_promote_blocked_when_sondagem_skipped_names_it(user):
    """(3b)(iv) sondagem PULADA (sem item de sondagem na sessão) → sem
    promoção e o `reason` nomeia a falta de sondagem."""
    _perfil(user, nivel="A1", level_source="placement")
    _retencao_alta(user, prefixo='v')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)

    resultado = level.evaluate_session(user, sessao_nova, T0 + DIA)

    assert resultado["decisao"] != "promover"
    assert _perfil_leitura(user)["nivel"] == "A1"
    assert "sondagem não realizada" in resultado["reason"]


def test_promote_blocked_when_retention_below_threshold(user):
    """(3d)(ii) a retenção abaixo de `LEVEL_RETENTION_MIN` impede a
    promoção e é nomeada no `reason` (a retenção é RELIDA no instante do
    `finish`)."""
    _perfil(user, nivel="A1", level_source="placement")
    # Coorte de 4 oportunidades com 1 respondida corretamente → 0.25.
    _retencao_alta(user, n=4, acertadas=1, prefixo='w1')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(user, sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    resultado = level.evaluate_session(user, sessao_nova, T0 + DIA)

    assert resultado["decisao"] != "promover"
    assert _perfil_leitura(user)["nivel"] == "A1"
    assert "retenção insuficiente" in resultado["reason"]


# ===========================================================================
# (3c) A sondagem NUNCA altera a accuracy da bateria
# ===========================================================================


def test_sondagem_errada_nao_altera_accuracy_da_bateria(user):
    """(3c) a sondagem NUNCA entra na bateria: uma bateria `3/3` com a
    sondagem ERRADA continua `3/3`; a faixa NÃO sobe (a sondagem errada
    bloqueia SÓ a promoção) e a sessão CONTINUA elegível."""
    _perfil(user, nivel="A1", level_source="placement")
    _retencao_alta(user, prefixo='v')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(user, sessao_nova, "A2-U1", score=0.0, quando=T0 + DIA)

    resultado = level.evaluate_session(user, sessao_nova, T0 + DIA)

    bateria = resultado["evidence"]["bateria_sessao_avaliada"]
    assert bateria["itens"] == 3
    assert bateria["acertos"] == 3
    assert bateria["accuracy"] == 1.0
    assert resultado["decisao"] != "promover"
    assert _perfil_leitura(user)["nivel"] == "A1"
    # A sessão continua elegível (entra na janela de promoção).
    assert any(
        item["session_id"] == sessao_nova
        for item in resultado["evidence"]["janela_promocao"]
    )


# ===========================================================================
# (3d) A JANELA DE PROMOÇÃO é a das 2 mais RECENTES (caso limite)
# ===========================================================================


def test_retention_dropped_between_assembly_and_finish_blocks_promotion(user):
    """(3d)(ii) a retenção CAI entre a montagem e o `finish` → no `finish`
    a faixa NÃO sobe e o `reason` cita a retenção insuficiente (a
    retenção é RELIDA no instante do `finish`, nunca congelada)."""
    _perfil(user, nivel="A1", level_source="placement")
    # Na MONTAGEM (T0) a coorte tem 4 oportunidades, todas respondidas
    # corretamente → retenção 1.0 e a sondagem é autorizada.
    _retencao_alta(user, prefixo='alta')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(user, sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    # Na MONTAGEM a janela de oferta está aberta (retenção >= 0.80).
    oferta = level.offer_window(user, T0)
    assert len(oferta) == 2

    # A retenção CAI: 4 oportunidades novas entram na coorte sem
    # resposta (o denominador é a coorte PROGRAMADA, regra 10).
    for indice in range(4):
        vocab_id = _vocab_curado(user, f"nova{indice}", f"nova{indice}")
        _oportunidade(user, vocab_id, "A1-U1", T0 + DIA - timedelta(minutes=10 + indice))

    resultado = level.evaluate_session(user, sessao_nova, T0 + DIA)

    assert resultado["decisao"] != "promover"
    assert _perfil_leitura(user)["nivel"] == "A1"
    assert "retenção insuficiente" in resultado["reason"]
    assert resultado["evidence"]["retencao_7d"]["rate"] < level.LEVEL_RETENTION_MIN


def test_promotion_window_takes_two_most_recent_not_the_two_best(user):
    """(3d)(iii) caso limite `3/3, 3/3, 0/3`: a sessão recém-encerrada
    ENTRA na janela de promoção (as 2 mais recentes com bateria fechada,
    selecionadas SEM filtrar por accuracy) e a sua accuracy `0/3` é
    testada depois da seleção → a faixa NÃO sobe."""
    _perfil(user, nivel="A1", level_source="placement")
    _retencao_alta(user, prefixo='v')
    primeira = _sessao(user, T0)
    _bateria(user, primeira, "A1-U1", T0)
    segunda = _sessao(user, T0 + DIA)
    _bateria(user, segunda, "A1-U1", T0 + DIA)
    terceira = _sessao(user, T0 + 2 * DIA)
    _bateria_com_erro(user, terceira, "A1-U1", T0 + 2 * DIA, acertos=0, total=3)
    _sondagem(user, terceira, "A2-U1", score=1.0, quando=T0 + 2 * DIA)

    resultado = level.evaluate_session(user, terceira, T0 + 2 * DIA)

    janela = resultado["evidence"]["janela_promocao"]
    assert [item["session_id"] for item in janela] == [segunda, terceira]
    assert janela[-1]["accuracy"] == 0.0
    assert resultado["decisao"] != "promover"
    assert _perfil_leitura(user)["nivel"] == "A1"


def test_offer_window_keeps_authorization_open_in_the_limit_case(user):
    """(3d)(iii) a JANELA DE OFERTA (as 2 mais ANTIGAS que satisfazem
    accuracy + retenção) continua aberta no caso `3/3, 3/3, 0/3`: são
    dois conjuntos lidos em dois instantes diferentes."""
    _perfil(user, nivel="A1", level_source="placement")
    _retencao_alta(user, prefixo='v')
    primeira = _sessao(user, T0)
    _bateria(user, primeira, "A1-U1", T0)
    segunda = _sessao(user, T0 + DIA)
    _bateria(user, segunda, "A1-U1", T0 + DIA)
    terceira = _sessao(user, T0 + 2 * DIA)
    _bateria_com_erro(user, terceira, "A1-U1", T0 + 2 * DIA, acertos=0, total=3)

    janela = level.offer_window(user, T0 + 2 * DIA)

    assert [item["id"] for item in janela] == [primeira, segunda]


def test_battery_dedup_counts_distinct_item_ids(user):
    """(3d)(iv) dedup da bateria: o mesmo `item_id` numa tarefa `repeat`
    e depois na `new` conta UMA vez — a repetição não aumenta o número
    de verificados."""
    _perfil(user, nivel="A1", level_source="placement")
    sessao = _sessao(user, T0)
    # `repeat` com o item i1 e `new` com i1, i2, i3 → 3 itens DISTINTOS.
    _evidencia(
        user,
        sessao,
        "A1-U1",
        "A1-U1-s1-i1",
        0.0,
        T0,
        step_id="A1-U1-s1",
        occurrence_id="repeat-1",
    )
    _bateria(user, sessao, "A1-U1", T0 + timedelta(minutes=1))

    estimativa = level.estimate_band(user, T0)
    bateria = estimativa["evidence"]["bateria_sessao_avaliada"]

    assert bateria["itens"] == 3
    assert bateria["acertos"] == 3
    assert bateria["accuracy"] == 1.0


def test_battery_uses_the_most_recent_occurrence(user):
    """(3d)(vi) o número da bateria vem da OCORRÊNCIA ATIVA: um `repeat`
    errado + um `new` certo do MESMO `item_id` produzem um resultado
    único (o score da ocorrência mais recente)."""
    _perfil(user, nivel="A1", level_source="placement")
    sessao = _sessao(user, T0)
    _evidencia(
        user,
        sessao,
        "A1-U1",
        "A1-U1-s1-i1",
        0.0,
        T0,
        step_id="A1-U1-s1",
        occurrence_id="repeat-1",
    )
    _evidencia(
        user,
        sessao,
        "A1-U1",
        "A1-U1-s1-i1",
        1.0,
        T0 + timedelta(minutes=1),
        step_id="A1-U1-s1",
        occurrence_id="new-1",
    )
    _evidencia(
        user,
        sessao,
        "A1-U1",
        "A1-U1-s1-i2",
        1.0,
        T0 + timedelta(minutes=2),
        step_id="A1-U1-s1",
        occurrence_id="new-2",
    )
    _evidencia(
        user,
        sessao,
        "A1-U1",
        "A1-U1-s1-i3",
        1.0,
        T0 + timedelta(minutes=3),
        step_id="A1-U1-s1",
        occurrence_id="new-3",
    )

    estimativa = level.estimate_band(user, T0)
    bateria = estimativa["evidence"]["bateria_sessao_avaliada"]

    assert bateria["itens"] == 3
    assert bateria["acertos"] == 3
    assert bateria["accuracy"] == 1.0


# ===========================================================================
# (4) Recuo: 2 sessões com accuracy 0.2 → A2 vira A1
# ===========================================================================


def test_demote_a2_to_a1_with_two_low_accuracy_sessions(user):
    """(4) 2 sessões elegíveis com accuracy 0.2 → a faixa RECUA de A2
    para A1 (recuar exige mais certeza que avançar)."""
    _perfil(user, nivel="A2", level_source="placement")
    for indice in range(2):
        sessao = _sessao(user, T0 + indice * DIA, unit_id="A2-U1")
        _bateria_com_erro(
            user, sessao, "A2-U1", T0 + indice * DIA, acertos=0, total=5
        )

    # A sessão avaliada é a última encerrada:
    conn = db.get_connection()
    try:
        ultima = conn.execute(
            "SELECT id FROM learning_sessions WHERE user_id = ? ORDER BY id DESC LIMIT 1",
            (int(user),),
        ).fetchone()
    finally:
        conn.close()
    resultado = level.evaluate_session(user, int(ultima["id"]), T0 + DIA)

    assert resultado["decisao"] == "retroceder"
    assert resultado["nivel"] == "A1"
    perfil = _perfil_leitura(user)
    assert perfil["nivel"] == "A1"
    assert perfil["level_source"] == "adaptive"
    historico = _historico(user)
    assert len(historico) == 1
    assert historico[0]["from"] == "A2"
    assert historico[0]["to"] == "A1"


def test_demote_requires_two_sessions(user):
    """(4) 1 sessão só com accuracy 0.2 NÃO recua (recuar exige
    `LEVEL_MIN_SESSIONS` = 2)."""
    _perfil(user, nivel="A2", level_source="placement")
    sessao = _sessao(user, T0, unit_id="A2-U1")
    _bateria_com_erro(user, sessao, "A2-U1", T0, acertos=0, total=5)

    resultado = level.evaluate_session(user, sessao, T0)

    assert resultado["decisao"] != "retroceder"
    assert _perfil_leitura(user)["nivel"] == "A2"


def test_demote_has_precedence_over_plateau(user):
    """(4)+(5) o RECUO tem precedência sobre o plateau: 3 sessões com
    accuracy 0 (sem ganho) recuam a faixa — o aluno precisa de MENOS
    nível (com mais apoio dentro dele), não de mais apoio na faixa
    atual."""
    _perfil(user, nivel="A2", level_source="placement")
    for indice in range(3):
        sessao = _sessao(user, T0 + indice * DIA, unit_id="A2-U1")
        _bateria_com_erro(
            user, sessao, "A2-U1", T0 + indice * DIA, acertos=0, total=5
        )

    resultado = level.evaluate_session(user, _ultima_sessao(user), T0 + 3 * DIA)

    assert resultado["decisao"] == "retroceder"
    assert resultado["nivel"] == "A1"
    assert _perfil_leitura(user)["nivel"] == "A1"


def test_sem_scaffold_means_no_actions(user):
    """O mapeamento FIXO: `sem_scaffold` = 0 ações (nem apoio no `s3`
    nem exigência reduzida no `s2`)."""
    _perfil(user, nivel="A1", level_source="placement", support_level="sem_scaffold")
    sessao = _sessao(user, T0)
    _bateria(user, sessao, "A1-U1", T0)

    estimativa = level.estimate_band(user, T0)

    ajuste = estimativa["support_adjustment"]
    assert ajuste["support_level"] == "sem_scaffold"
    assert ajuste["acoes"] == []


# ===========================================================================
# (5) Plateau: DUAS ações nomeadas e `support_level` GRAVADO
# ===========================================================================


def test_plateau_returns_two_named_actions_and_persists_support_level(user):
    """(5) 3 sessões elegíveis encerradas sem ganho → `support_adjustment`
    com as DUAS ações nomeadas (aumentar apoio E reduzir exigência), a
    faixa INALTERADA e o `support_level` GRAVADO em `user_learning`
    (o ajuste não é só texto devolvido)."""
    _perfil(user, nivel="A1", level_source="placement", support_level="scaffold_medio")
    for indice in range(3):
        sessao = _sessao(user, T0 + indice * DIA)
        _bateria(user, sessao, "A1-U1", T0 + indice * DIA)

    resultado = level.evaluate_session(user, _ultima_sessao(user), T0 + 3 * DIA)

    ajuste = resultado["support_adjustment"]
    assert ajuste["plateau"] is True
    acoes = ajuste["acoes"]
    assert len(acoes) == 2
    rotulos = {acao["acao"] for acao in acoes}
    assert rotulos == {"aumentar_apoio", "reduzir_exigencia"}
    destinos = {acao["destino"] for acao in acoes}
    assert destinos == {"s3", "s2"}
    assert "s4" not in destinos

    # A faixa NÃO muda (plateau não promove nem rebaixa).
    assert resultado["nivel"] == "A1"
    assert _perfil_leitura(user)["nivel"] == "A1"
    # O ajuste é PERSISTIDO.
    assert _perfil_leitura(user)["support_level"] == "scaffold_alto"
    assert "sem ganho" in _perfil_leitura(user)["level_reason"]
    assert "sem ganho" in resultado["reason"]


def test_plateau_does_not_change_the_battery_size(user):
    """(5) nenhuma das DUAS ações altera a contagem da bateria:
    `BAND_MIN_VERIFIED_ITEMS` permanece 3."""
    assert level.BAND_MIN_VERIFIED_ITEMS == 3
    assert level.scoring.BAND_MIN_VERIFIED_ITEMS == 3


def test_support_level_mapping_is_fixed(user):
    """O mapeamento FIXO do `support_level`: `sem_scaffold` = 0 ações;
    `scaffold_medio` = só o apoio no `s3`; `scaffold_alto` = apoio no
    `s3` + `s2` curto."""
    assert level.SUPPORT_ACTIONS["sem_scaffold"] == ()
    assert [a["destino"] for a in level.SUPPORT_ACTIONS["scaffold_medio"]] == ["s3"]
    assert [a["destino"] for a in level.SUPPORT_ACTIONS["scaffold_alto"]] == [
        "s3",
        "s2",
    ]
    # Nenhuma ação altera a contagem da bateria.
    for acoes in level.SUPPORT_ACTIONS.values():
        for acao in acoes:
            assert acao["destino"] in ("s2", "s3")


# ===========================================================================
# (6) Evidência incompleta → nada muda
# ===========================================================================


def test_insufficient_abandoned_session_changes_nothing(user):
    """(6) sessão abandonada → nada muda."""
    _perfil(user, nivel="A1", level_source="placement")
    sessao = _sessao(user, T0, status="abandonada")
    _bateria(user, sessao, "A1-U1", T0)

    resultado = level.evaluate_session(user, sessao, T0)

    assert resultado["decisao"] == "ignorar"
    assert _perfil_leitura(user)["nivel"] == "A1"


def test_insufficient_session_without_verified_items_changes_nothing(user):
    """(6) sessão sem nenhum item `verificada` avaliado → nada muda."""
    _perfil(user, nivel="A1", level_source="placement")
    sessao = _sessao(user, T0)
    _evidencia(
        user,
        sessao,
        "A1-U1",
        "A1-U1-s4-i1",
        0.0,
        T0,
        step_id="A1-U1-s4",
        kind="free_production",
        evidence_state="praticada",
    )

    resultado = level.evaluate_session(user, sessao, T0)

    assert resultado["decisao"] != "promover"
    assert _perfil_leitura(user)["nivel"] == "A1"


# ===========================================================================
# (7) Precedência de fonte: `manual` PAUSA o motor
# ===========================================================================


def test_manual_source_pauses_the_band_motor(user):
    """(7) com `level_source='manual'` pré-existente e 2 sessões com
    accuracy 0.9 → a faixa NÃO muda e o `level_reason` diz que o
    ajuste automático está pausado."""
    _perfil(user, nivel="A1", level_source="manual")
    _retencao_alta(user, prefixo='v')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(user, sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    resultado = level.evaluate_session(user, sessao_nova, T0 + DIA)

    assert resultado["decisao"] == "pausado_manual"
    assert _perfil_leitura(user)["nivel"] == "A1"
    assert _perfil_leitura(user)["level_source"] == "manual"
    assert "pausada" in _perfil_leitura(user)["level_reason"]
    assert "pausada" in resultado["reason"]


def test_legacy_null_source_does_not_pause_the_motor(user):
    """(7) `level_source` NULL (legado) NÃO pausa o motor — é tratado
    como 'placement' presumido."""
    _perfil_legacy_null(user, nivel="A1")
    _retencao_alta(user, prefixo='v')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(user, sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    resultado = level.evaluate_session(user, sessao_nova, T0 + DIA)

    assert resultado["decisao"] == "promover"
    assert _perfil_leitura(user)["nivel"] == "A2"
    # A proveniência desconhecida é PRESERVADA no histórico.
    historico = _historico(user)
    assert historico[0]["from"] == "A1"
    assert historico[0]["evidence"]["source_anterior"] is None


def test_onboarding_source_does_not_pause_the_motor(user):
    """(7) `level_source='onboarding'` NÃO pausa o motor."""
    _perfil(user, nivel="A1", level_source="onboarding")
    _retencao_alta(user, prefixo='v')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(user, sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    resultado = level.evaluate_session(user, sessao_nova, T0 + DIA)

    assert resultado["decisao"] == "promover"
    assert _perfil_leitura(user)["nivel"] == "A2"


def test_placement_retake_resumes_the_motor(user):
    """(f0) o re-teste de placement RETOMA o motor: `level_source` volta
    a 'placement' e a faixa volta a ser avaliada na sessão seguinte."""
    _perfil(user, nivel="A1", level_source="manual")
    # Re-teste de placement: a origem volta a 'placement'.
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET level_source = 'placement' WHERE user_id = ?",
                (int(user),),
            )
    finally:
        conn.close()
    _retencao_alta(user, prefixo='v')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(user, sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    resultado = level.evaluate_session(user, sessao_nova, T0 + DIA)

    assert resultado["decisao"] == "promover"
    assert _perfil_leitura(user)["nivel"] == "A2"


# ===========================================================================
# (8) `placement_taken_at` NÃO muda quando a faixa muda via adaptativo
# ===========================================================================


def test_placement_taken_at_is_immutable_on_adaptive_change(user):
    """(8) `placement_taken_at` continua significando "completou o
    teste" (imutável): só `level_source`/`level_updated_at` mudam."""
    _perfil(user, nivel="A1", level_source="placement")
    carimbo = _perfil_leitura(user)["placement_taken_at"]
    _retencao_alta(user, prefixo='v')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(user, sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    level.evaluate_session(user, sessao_nova, T0 + DIA)

    perfil = _perfil_leitura(user)
    assert perfil["placement_taken_at"] == carimbo
    assert perfil["level_source"] == "adaptive"
    assert perfil["level_updated_at"] == _iso(T0 + DIA)


# ===========================================================================
# (9) `level_history_json` acumula
# ===========================================================================


def test_level_history_accumulates_and_never_rewrites(user):
    """(9) 2 mudanças = 2 entradas e a primeira NUNCA é reescrita."""
    _perfil(user, nivel="A1", level_source="placement")
    _retencao_alta(user, prefixo='v')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(user, sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)
    level.evaluate_session(user, sessao_nova, T0 + DIA)

    primeira = _historico(user)
    assert len(primeira) == 1

    # Segunda mudança (A2 → B1), com sessão nova na faixa A2.
    _retencao_alta(user, prefixo='v2')
    sessao_b1 = _sessao(user, T0 + 2 * DIA, unit_id="A2-U1")
    _bateria(user, sessao_b1, "A2-U1", T0 + 2 * DIA)
    sessao_b2 = _sessao(user, T0 + 3 * DIA, unit_id="A2-U1")
    _bateria(user, sessao_b2, "A2-U1", T0 + 3 * DIA)
    _sondagem(user, sessao_b2, "B1-U1", score=1.0, quando=T0 + 3 * DIA)
    level.evaluate_session(user, sessao_b2, T0 + 3 * DIA)

    historico = _historico(user)
    assert len(historico) == 2
    assert historico[0] == primeira[0]
    assert historico[0]["from"] == "A1"
    assert historico[0]["to"] == "A2"
    assert historico[1]["from"] == "A2"
    assert historico[1]["to"] == "B1"
    assert _perfil_leitura(user)["nivel"] == "B1"


# ===========================================================================
# (10) Gatilho único
# ===========================================================================


def test_single_trigger_evaluate_twice_writes_one_history_entry(user):
    """(10) `evaluate_session` chamado 2x com a mesma sessão → a 2ª é
    no-op (1 entrada em `level_history_json`)."""
    _perfil(user, nivel="A1", level_source="placement")
    _retencao_alta(user, prefixo='v')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(user, sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    primeiro = level.evaluate_session(user, sessao_nova, T0 + DIA)
    segundo = level.evaluate_session(user, sessao_nova, T0 + DIA)

    assert primeiro["decisao"] == "promover"
    assert segundo["decisao"] == "ignorar"
    assert segundo["mudou"] is False
    assert len(_historico(user)) == 1
    assert _perfil_leitura(user)["nivel"] == "A2"
    # O marcador de avaliação foi gravado na sessão.
    assert _sessao_leitura(user, sessao_nova)["band_evaluated_at"] == _iso(T0 + DIA)


def test_single_trigger_open_session_is_a_noop(user):
    """(10) `evaluate_session` numa sessão que NÃO foi encerrada → no-op
    (nada muda, o marcador não é gravado)."""
    _perfil(user, nivel="A1", level_source="placement")
    sessao = _sessao(user, T0, status="em_andamento")
    _bateria(user, sessao, "A1-U1", T0)

    resultado = level.evaluate_session(user, sessao, T0)

    assert resultado["decisao"] == "ignorar"
    assert resultado["gravado"] is False
    assert _sessao_leitura(user, sessao)["band_evaluated_at"] is None
    assert _perfil_leitura(user)["nivel"] == "A1"


def test_single_trigger_unknown_session_is_a_noop(user):
    """`evaluate_session` numa sessão inexistente → no-op (sem exceção)."""
    _perfil(user, nivel="A1", level_source="placement")

    resultado = level.evaluate_session(user, 99999, T0)

    assert resultado["decisao"] == "ignorar"
    assert _perfil_leitura(user)["nivel"] == "A1"


def test_malformed_identifiers_are_noop_not_exception(user):
    """`malformed_input`: identificador malformado (string/None) vira
    no-op — o motor NUNCA levanta por entrada inválida do chamador."""
    _perfil(user, nivel="A1", level_source="placement")

    for user_id, session_id in (
        (user, "nao-e-int"),
        (user, None),
        ("x", 1),
        (None, 1),
    ):
        resultado = level.evaluate_session(user_id, session_id, T0)
        assert resultado["decisao"] == "ignorar"

    estimativa = level.estimate_band("x", T0)
    assert estimativa["decisao"] == "ignorar"
    assert _perfil_leitura(user)["nivel"] == "A1"


def test_corrupted_details_json_is_read_without_exception(user):
    """`malformed_input`: `details_json` corrompido é lido sem exceção
    (o score cai no fallback `acertos`/`total`)."""
    _perfil(user, nivel="A1", level_source="placement")
    sessao = _sessao(user, T0)
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " evidence_state, step_id, kind, item_id, details_json, submitted_at,"
                " session_id)"
                " VALUES (?, 'A1-U1', 1, 1, ?, 'verificada', 'A1-U1-s1', 'closed_item',"
                " 'A1-U1-s1-i9', 'NAO-E-JSON', ?, ?)",
                (int(user), _iso(T0), _iso(T0), int(sessao)),
            )
    finally:
        conn.close()

    estimativa = level.estimate_band(user, T0)

    assert isinstance(estimativa, dict)
    bateria = estimativa["evidence"]["bateria_sessao_avaliada"]
    assert bateria["itens"] == 1
    # O fallback `acertos == total` conta o item como acertado.
    assert bateria["acertos"] == 1


# ===========================================================================
# (11) A faixa da sessão é FIXADA no início
# ===========================================================================


def test_band_is_fixed_in_assignment_json_for_the_running_session(user):
    """(11) a faixa de uma sessão é FIXADA no início (gravada no
    `assignment_json`): a sessão em andamento não muda de faixa."""
    _perfil(user, nivel="A1", level_source="placement")
    sessao = _sessao(
        user,
        T0,
        status="em_andamento",
        assignment={"faixa": "A1", "itens": [{"item_id": "A1-U1-s1-i1"}]},
    )

    linha = _sessao_leitura(user, sessao)
    assert json.loads(linha["assignment_json"])["faixa"] == "A1"
    assert linha["status"] == "em_andamento"

    # A promoção de outra sessão não muda a faixa desta sessão em curso.
    _retencao_alta(user, prefixo='v')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(user, sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)
    level.evaluate_session(user, sessao_nova, T0 + DIA)

    assert _perfil_leitura(user)["nivel"] == "A2"
    # A sessão em andamento continua com a faixa FIXADA no início.
    assert json.loads(_sessao_leitura(user, sessao)["assignment_json"])["faixa"] == "A1"


# ===========================================================================
# (v) `estimate_band` é LEITURA PURA (nunca escreve)
# ===========================================================================


def test_estimate_band_never_writes(user):
    """`estimate_band` é a função de LEITURA PURA: chamá-la não muda o
    banco (nem a faixa, nem o histórico, nem o `support_level`)."""
    _perfil(user, nivel="A1", level_source="placement")
    _retencao_alta(user, prefixo='v')
    for indice in range(3):
        sessao = _sessao(user, T0 + indice * DIA)
        _bateria(user, sessao, "A1-U1", T0 + indice * DIA)

    antes = _perfil_leitura(user)
    conn = db.get_connection()
    try:
        antes_sessoes = conn.execute(
            "SELECT COUNT(*) FROM learning_sessions WHERE band_evaluated_at IS NOT NULL"
        ).fetchone()[0]
    finally:
        conn.close()

    for _ in range(3):
        level.estimate_band(user, T0 + 3 * DIA)

    depois = _perfil_leitura(user)
    conn = db.get_connection()
    try:
        depois_sessoes = conn.execute(
            "SELECT COUNT(*) FROM learning_sessions WHERE band_evaluated_at IS NOT NULL"
        ).fetchone()[0]
    finally:
        conn.close()

    assert depois["nivel"] == antes["nivel"]
    assert depois["level_source"] == antes["level_source"]
    assert depois["level_history_json"] == antes["level_history_json"]
    assert depois["support_level"] == antes["support_level"]
    assert depois_sessoes == antes_sessoes == 0


def test_estimate_band_returns_the_contracted_keys(user):
    """`estimate_band` devolve `{nivel, nivel_anterior, confidence,
    evidence, reason, support_adjustment}`."""
    _perfil(user, nivel="A1", level_source="placement")
    sessao = _sessao(user, T0)
    _bateria(user, sessao, "A1-U1", T0)

    estimativa = level.estimate_band(user, T0)

    for chave in (
        "nivel",
        "nivel_anterior",
        "confidence",
        "evidence",
        "reason",
        "support_adjustment",
    ):
        assert chave in estimativa, chave
    assert isinstance(estimativa["confidence"], float)
    assert isinstance(estimativa["evidence"], dict)
    assert isinstance(estimativa["reason"], str) and estimativa["reason"]


# ===========================================================================
# `apply_band_change`: grava a faixa e ACRESCENTA o histórico
# ===========================================================================


def test_apply_band_change_appends_to_history_and_keeps_placement(user):
    """`apply_band_change` grava `nivel`, `level_source='adaptive'`,
    `level_confidence`, `level_updated_at`, `level_reason` e ACRECENTA a
    entrada `{from, to, at, reason, evidence}` no histórico (nunca
    sobrescreve) — e `placement_taken_at` fica intacto."""
    _perfil(user, nivel="A1", level_source="placement")
    carimbo = _perfil_leitura(user)["placement_taken_at"]

    level.apply_band_change(
        user,
        "A2",
        "promoção manual do teste",
        T0,
        evidence={"janela": [1, 2]},
        confidence=0.9,
    )

    perfil = _perfil_leitura(user)
    assert perfil["nivel"] == "A2"
    assert perfil["level_source"] == "adaptive"
    assert perfil["level_confidence"] == 0.9
    assert perfil["level_updated_at"] == _iso(T0)
    assert perfil["level_reason"] == "promoção manual do teste"
    assert perfil["placement_taken_at"] == carimbo

    historico = _historico(user)
    assert len(historico) == 1
    assert historico[0]["from"] == "A1"
    assert historico[0]["to"] == "A2"
    assert historico[0]["at"] == _iso(T0)
    assert historico[0]["reason"] == "promoção manual do teste"
    assert historico[0]["evidence"] == {"janela": [1, 2]}


def test_apply_band_change_appends_without_rewriting_the_first_entry(user):
    """A segunda chamada ACRESCENTA: a primeira entrada nunca é
    reescrita."""
    _perfil(user, nivel="A1", level_source="placement")
    level.apply_band_change(user, "A2", "primeira", T0)
    primeira = _historico(user)[0]
    level.apply_band_change(user, "B1", "segunda", T0 + DIA)

    historico = _historico(user)
    assert len(historico) == 2
    assert historico[0] == primeira
    assert historico[1]["from"] == "A2"
    assert historico[1]["to"] == "B1"


# ===========================================================================
# Atomicidade: `evaluate_session` com `conn=` do chamador
# ===========================================================================


def test_evaluate_session_with_caller_connection_is_atomic(user):
    """Com `conn=` do chamador, `evaluate_session` NÃO abre a própria
    transação (regra 17): o `band_evaluated_at` e a faixa ficam na
    MESMA transação do chamador."""
    _perfil(user, nivel="A1", level_source="placement")
    _retencao_alta(user, prefixo='atom')
    sessao_antiga = _sessao(user, T0)
    _bateria(user, sessao_antiga, "A1-U1", T0)
    sessao_nova = _sessao(user, T0 + DIA)
    _bateria(user, sessao_nova, "A1-U1", T0 + DIA)
    _sondagem(user, sessao_nova, "A2-U1", score=1.0, quando=T0 + DIA)

    conn = db.get_connection()
    conn.isolation_level = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        resultado = level.evaluate_session(user, sessao_nova, T0 + DIA, conn=conn)
        # Dentro da transação do chamador: nada foi commitado ainda.
        outra = db.get_connection()
        try:
            linha_externa = outra.execute(
                "SELECT nivel FROM user_learning WHERE user_id = ?", (int(user),)
            ).fetchone()
        finally:
            outra.close()
        assert linha_externa["nivel"] == "A1"
        conn.execute("COMMIT")
    finally:
        conn.close()

    assert resultado["decisao"] == "promover"
    assert _perfil_leitura(user)["nivel"] == "A2"
    assert _sessao_leitura(user, sessao_nova)["band_evaluated_at"] == _iso(T0 + DIA)


# ===========================================================================
# Auxiliares
# ===========================================================================


def _ultima_sessao(user_id) -> int:
    """Id da última sessão do usuário."""
    conn = db.get_connection()
    try:
        row = conn.execute(
            "SELECT id FROM learning_sessions WHERE user_id = ? ORDER BY id DESC LIMIT 1",
            (int(user_id),),
        ).fetchone()
        return int(row["id"])
    finally:
        conn.close()
