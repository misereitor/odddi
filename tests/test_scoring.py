"""Testes do `app/scoring.py` (todo 3): score determinístico e contrato
de evidência de 3 estados.

Provas (aceites do brief do todo 3):
- score dos 3 tipos de item fechado (`multiple_choice`, `translation`
  PARA o português, `keyword_set`);
- o detector de similaridade é O MESMO de `scripts/bench_models.py`
  (importado, não reimplementado);
- idempotência por `(user_id, submission_id)`;
- derive de unidade (`nao_iniciada`/`em_andamento`/`dominada`), com a
  melhor evidência por `item_id` e as 2 práticas livres (`s4`) em dias
  distintos (a `s3` guiada NUNCA conta);
- retenção a 7 dias pela COORTE de `review_opportunities` (4 → 0.75,
  2 → None, `source='llm'` fora do denominador);
- duas oportunidades da MESMA palavra (`office` em `A1-U4` e `A2-U5`);
- recusa de `source='llm'`, de prova de STT alheia/consumida;
- `grade=5`/`grade=2` e sucessora que NÃO nasce vencida;
- `repair_of` sem alterar o numerador da bateria;
- canais separados: autoteste (`revisado`) x auto-relato (`auto`).

DB temporário por teste (`tmp_path` + `DB_PATH`), relógio congelado
(`now=` injetável) e NENHUMA rota de sucessor é exercitada.
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from app import curriculum, db, scoring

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
    db.init_db  # noop: mantém a referência viva para o linter


@pytest.fixture()
def user(db_file):
    return db.create_user("Ana", "ana@example.com", "hash-ana")


@pytest.fixture()
def outro_user(db_file):
    return db.create_user("Bia", "bia@example.com", "hash-bia")


# ---------------------------------------------------------------------------
# Helpers de seed (o seeding curado é do todo 11 — aqui só o que o
# derive precisa: palavra curada + oportunidade agendada)
# ---------------------------------------------------------------------------


def _vocab_curado(user_id, en, pt, unit_id="A1-U1", source="curated"):
    """Linha de `vocab` com origem explícita (curada ou do LLM)."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO vocab (user_id, en, pt, example_en, ease,"
                " repetitions, interval_days, due_at, created_at, source,"
                " first_seen_at, unit_id, review_source)"
                " VALUES (?, ?, ?, ?, 2.5, 0, 0, ?, ?, ?, ?, ?, NULL)",
                (
                    int(user_id),
                    en,
                    pt,
                    f"Example of {en}.",
                    _iso(T0),
                    _iso(T0),
                    source,
                    _iso(T0),
                    unit_id,
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _oportunidade(user_id, vocab_id, unit_id, review_due_at, source="curated"):
    """Linha de `review_opportunities` (plantada direto: o seeding
    curado é do todo 11, sucessor deste todo)."""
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


def _oportunidades(user_id, vocab_id):
    conn = db.get_connection()
    try:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM review_opportunities WHERE user_id = ? AND vocab_id = ?"
                " ORDER BY id ASC",
                (int(user_id), int(vocab_id)),
            ).fetchall()
        ]
    finally:
        conn.close()


def _detalhes(linha):
    """`details_json` de uma linha crua de `attempts` (parseado)."""
    bruto = linha.get("details_json")
    if isinstance(bruto, dict):
        return bruto
    if not bruto:
        return {}
    return json.loads(bruto)


def _tentativas(user_id=None):
    conn = db.get_connection()
    try:
        sql = "SELECT * FROM attempts"
        params = ()
        if user_id is not None:
            sql += " WHERE user_id = ?"
            params = (int(user_id),)
        sql += " ORDER BY id ASC"
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def _attempt_verificada(user_id, unit_id, item_id, score, quando, step_id=None):
    """Linha de `attempts` `verificada` (usada para montar a coorte de
    retenção e as fixtures do derive)."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total,"
                " criado_em, evidence_state, step_id, kind, item_id,"
                " details_json, submitted_at)"
                " VALUES (?, ?, ?, ?, ?, 'verificada', ?, 'closed_item', ?, ?, ?)",
                (
                    int(user_id),
                    unit_id,
                    1 if score >= 1.0 else 0,
                    1,
                    _iso(quando),
                    step_id or f"{unit_id}-s1",
                    item_id,
                    '{"score": %s}' % score,
                    _iso(quando),
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _prova_stt(user_id, texto, confidence=0.9, client_turn_id=None, session_id=None,
               consumed_at=None, proof_id=None):
    """Comprovante de STT plantado (o emissor real é o todo 8)."""
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO stt_proofs (id, user_id, client_turn_id, session_id,"
                " text_hash, confidence, created_at, consumed_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    proof_id or f"proof-{user_id}-{texto}",
                    int(user_id),
                    client_turn_id,
                    session_id,
                    scoring.text_hash(texto),
                    confidence,
                    _iso(T0),
                    consumed_at,
                ),
            )
            return proof_id or f"proof-{user_id}-{texto}"
    finally:
        conn.close()


# ===========================================================================
# (a) Score dos itens fechados
# ===========================================================================


def test_closed_item_multiple_choice_correct_and_wrong():
    """(1) item `multiple_choice` de A1-U1: opção correta → 1.0, errada
    → 0.0."""
    item = curriculum.get_item("A1-U1-s1-i1")
    assert item["item_type"] == "multiple_choice"
    assert item["answer_key"] in item["options"]

    score, detail = scoring.score_closed_item(item, item["answer_key"])
    assert score == 1.0
    assert detail["matched"] is True

    errada = [o for o in item["options"] if o != item["answer_key"]][0]
    score_errado, detail_errado = scoring.score_closed_item(item, errada)
    assert score_errado == 0.0
    assert detail_errado["matched"] is False


def test_closed_item_translation_aceita_ola_e_recusa_adeus():
    """(2) item `translation` (tradução PARA o português): `olá` aceito
    (1.0) e `adeus` recusado (0.0)."""
    item = {
        "item_id": "srs-hello",
        "kind": "verificada",
        "scoring": "closed",
        "item_type": "translation",
        "language": "pt-BR",
        "answer_key": "olá",
    }
    score, detail = scoring.score_closed_item(item, "olá")
    assert score == 1.0
    assert detail["similarity"] >= scoring.STEP_COMPLETE_MIN_SCORE

    score_ruim, detail_ruim = scoring.score_closed_item(item, "adeus")
    assert score_ruim == 0.0
    assert detail_ruim["similarity"] < scoring.STEP_COMPLETE_MIN_SCORE


def test_closed_item_translation_normaliza_caixa_acento_e_ponto():
    """A normalização tolera caixa, acento, artigo inicial e pontuação."""
    item = {
        "item_type": "translation",
        "language": "pt-BR",
        "answer_key": "olá",
    }
    for resposta in ("olá", "OLA", "ola", "olá!", "  olá  ", "a olá"):
        score, _ = scoring.score_closed_item(item, resposta)
        assert score == 1.0, resposta


def test_closed_item_keyword_set_todas_presentes():
    """`keyword_set`: todas as palavras-chave presentes → 1.0; falta uma
    → 0.0 (sem aceitação por cobertura parcial)."""
    item = curriculum.get_item("A1-U1-s2-i1")
    assert item["item_type"] == "keyword_set"
    score, detail = scoring.score_closed_item(item, "Hello, my name is Ana!")
    assert score == 1.0
    assert detail["keywords_missing"] == []

    score_incompleto, detail_incompleto = scoring.score_closed_item(item, "Hello my name")
    assert score_incompleto == 0.0
    assert detail_incompleto["keywords_missing"] == ["ana"]


def test_closed_item_praticada_nunca_recebe_score():
    """(10) item `praticada` NUNCA recebe score numérico."""
    item = curriculum.get_item("A1-U1-s4-i1")
    assert item["kind"] == "praticada"
    with pytest.raises(scoring.ScoringDomainError) as exc:
        scoring.score_closed_item(item, "I went to the office yesterday")
    assert exc.value.reason == "item_praticada_sem_score"
    assert not hasattr(scoring, "score_open_item")


def test_detector_de_similaridade_e_o_mesmo_do_bench():
    """O detector é IMPORTADO de `scripts/bench_models.py` (o mesmo do
    rubric) — não um detector novo."""
    caminho = (Path(__file__).resolve().parent.parent / "scripts" / "bench_models.py")
    bench = scoring._carregar_bench_models()

    # o detector vem do ARQUIVO do rubric (não é uma reimplementação)
    assert Path(bench.__file__).resolve() == caminho.resolve()
    assert Path(scoring.token_similarity.__code__.co_filename).resolve() == (
        caminho.resolve()
    )
    # e é o MESMO objeto do módulo do rubric (nada divergiu)
    assert scoring.token_similarity is bench.token_similarity
    assert scoring.tokens is bench.tokens
    assert scoring.normalize_text is bench.normalize_text
    assert sys.modules[scoring._BENCH_MODULE_NAME] is bench

    # O score reproduz o detector do rubric, aplicado à MESMA resposta.
    item = {
        "item_type": "translation",
        "language": "pt-BR",
        "answer_key": "olá",
    }
    _, detail = scoring.score_closed_item(item, "olá")
    esperado = bench.token_similarity(bench.normalize_text("olá"), bench.normalize_text("olá"))
    assert detail["similarity"] == pytest.approx(esperado)

    # e a RECUSA ("adeus") também sai do MESMO detector
    _, detail_ruim = scoring.score_closed_item(item, "adeus")
    esperado_ruim = bench.token_similarity(
        bench.normalize_text("adeus"), bench.normalize_text("olá")
    )
    assert detail_ruim["similarity"] == pytest.approx(esperado_ruim)


# ===========================================================================
# (b) Classificação do estado da evidência
# ===========================================================================


def test_classify_evidence_tres_estados():
    assert scoring.classify_evidence("closed_item") == "verificada"
    assert scoring.classify_evidence("free_production") == "praticada"
    assert scoring.classify_evidence("guided_production") == "praticada"
    assert scoring.classify_evidence("manual_close") == "desconhecida"


def test_classify_evidence_confidence_baixa_rebaixa():
    """(9) STT com `confidence < 0.75` → `desconhecida` (nunca 422)."""
    assert (
        scoring.classify_evidence("free_production", confidence=0.5, has_proof=True)
        == "desconhecida"
    )
    assert (
        scoring.classify_evidence("free_production", confidence=0.9, has_proof=True)
        == "praticada"
    )


def test_classify_evidence_prova_ausente_e_texto_editado():
    assert (
        scoring.classify_evidence("free_production", action="transcricao", has_proof=False)
        == "desconhecida"
    )
    assert (
        scoring.classify_evidence("free_production", action="transcricao", has_proof=True)
        == "praticada"
    )
    assert (
        scoring.classify_evidence("free_production", action="transcricao", has_proof=True,
                                  edited=True)
        == "desconhecida"
    )
    assert scoring.classify_evidence("free_production", delivered=False) == "desconhecida"


# ===========================================================================
# (c) Gravação da evidência
# ===========================================================================


def test_record_evidence_grava_estado_score_e_marcadores(db_file, user):
    """Evidência `verificada` de item fechado: `acertos`/`total`
    coerentes, `kind`, `details_json` com os marcadores normativos."""
    linha = scoring.record_evidence(
        user,
        "A1-U1",
        "A1-U1-s1-i1",
        "A1-U1-s1-i1",
        "amigo",
        "closed_item",
        "sub-001",
        now=T0,
        session_id=None,
        occurrence_id="occ-1",
        details_marcadores={"action": "texto", "origin": "texto"},
    )
    assert linha["evidence_state"] == "verificada"
    assert linha["kind"] == "closed_item"
    assert linha["acertos"] == 1 and linha["total"] == 1
    assert linha["step_id"] == "A1-U1-s1-i1"
    assert linha["item_id"] == "A1-U1-s1-i1"
    assert linha["occurrence_id"] == "occ-1"
    assert linha["submitted_at"] == _iso(T0)
    assert _detalhes(linha)["score"] == 1.0
    assert _detalhes(linha)["digest_bruto"]
    assert _detalhes(linha)["digest_canonico"]
    # o gabarito e a resposta do aluno NUNCA são persistidos
    assert "amigo" not in _detalhes(linha).get("answer_key", "")


def test_record_evidence_praticada_sem_score_numerico(db_file, user):
    """Item `praticada`: sem nota, `acertos=total=0` (não é acerto nem
    erro)."""
    linha = scoring.record_evidence(
        user,
        "A1-U1",
        "A1-U1-s4-i1",
        "A1-U1-s4-i1",
        "I went to the office yesterday.",
        "free_production",
        "sub-free-1",
        now=T0,
    )
    assert linha["evidence_state"] == "praticada"
    assert linha["acertos"] == 0 and linha["total"] == 0
    assert _detalhes(linha).get("score") is None


def test_idempotente_mesmo_submission_id_grava_uma_linha(db_file, user):
    """(3) reenviar o MESMO `submission_id` → exatamente 1 linha."""
    scoring.record_evidence(
        user, "A1-U1", "A1-U1-s1-i1", "A1-U1-s1-i1", "amigo",
        "closed_item", "sub-idemp", now=T0,
    )
    segunda = scoring.record_evidence(
        user, "A1-U1", "A1-U1-s1-i1", "A1-U1-s1-i1", "amigo",
        "closed_item", "sub-idemp", now=T0 + timedelta(minutes=5),
    )
    linhas = _tentativas(user)
    assert len(linhas) == 1
    assert segunda["created"] is False
    assert segunda["id"] == linhas[0]["id"]


def test_idempotente_submission_id_diferente_grava_duas_linhas(db_file, user):
    """(4) `submission_id` diferente com a MESMA resposta → 2 linhas."""
    for sub in ("sub-a", "sub-b"):
        scoring.record_evidence(
            user, "A1-U1", "A1-U1-s1-i1", "A1-U1-s1-i1", "amigo",
            "closed_item", sub, now=T0,
        )
    assert len(_tentativas(user)) == 2


def test_record_evidence_prova_alheia_e_consumida_nao_gravam(db_file, user, outro_user):
    """(0g) prova de STT de outro usuário → recusada e NADA gravado;
    prova já consumida → recusada."""
    alheia = _prova_stt(outro_user, "hello there", proof_id="proof-alheia")
    with pytest.raises(scoring.ScoringDomainError):
        scoring.record_evidence(
            user, "A1-U1", "A1-U1-s3-i1", "A1-U1-s3-i1", "hello there",
            "free_production", "sub-prova-alheia", now=T0, stt_proof_id=alheia,
        )
    assert _tentativas(user) == []

    consumida = _prova_stt(
        user, "hello there", proof_id="proof-consumida", consumed_at=_iso(T0)
    )
    with pytest.raises(scoring.ScoringDomainError):
        scoring.record_evidence(
            user, "A1-U1", "A1-U1-s3-i1", "A1-U1-s3-i1", "hello there",
            "free_production", "sub-prova-consumida", now=T0, stt_proof_id=consumida,
        )
    assert _tentativas(user) == []


def test_record_evidence_voz_sem_prova_e_desconhecida(db_file, user):
    """(0g) produção de voz SEM `stt_proof_id` → `desconhecida` (o
    payload NÃO é rejeitado)."""
    linha = scoring.record_evidence(
        user, "A1-U1", "A1-U1-s3-i1", "A1-U1-s3-i1", "hello there",
        "free_production", "sub-sem-prova", now=T0,
        details_marcadores={"action": "transcricao"},
    )
    assert linha["evidence_state"] == "desconhecida"
    assert linha["acertos"] == 0 and linha["total"] == 0


def test_record_evidence_stt_confidence_baixa_e_desconhecida(db_file, user):
    """(9) prova íntegra com `confidence=0.5` → `desconhecida` + marcador
    `confidence_low` (nunca 422)."""
    prova = _prova_stt(user, "hello there", confidence=0.5, proof_id="proof-baixa")
    linha = scoring.record_evidence(
        user, "A1-U1", "A1-U1-s3-i1", "A1-U1-s3-i1", "hello there",
        "free_production", "sub-baixa", now=T0, stt_proof_id=prova,
        details_marcadores={"action": "transcricao"},
    )
    assert linha["evidence_state"] == "desconhecida"
    assert _detalhes(linha)["confidence_low"] is True


def test_record_evidence_texto_editado_e_desconhecida(db_file, user):
    """(0g) texto editado após o STT → `desconhecida` + `edited=true`."""
    prova = _prova_stt(user, "hello there", proof_id="proof-editado")
    linha = scoring.record_evidence(
        user, "A1-U1", "A1-U1-s3-i1", "A1-U1-s3-i1", "hello there friend",
        "free_production", "sub-editado", now=T0, stt_proof_id=prova,
        details_marcadores={"action": "transcricao"},
    )
    assert linha["evidence_state"] == "desconhecida"
    assert _detalhes(linha)["edited"] is True


# ===========================================================================
# (d) Derive do status da unidade
# ===========================================================================


def _itens_verificados_de(unit_id="A1-U1"):
    """`item_id`s dos passos `verificada` (`s1`/`s2`) da unidade."""
    ids = []
    for passo in curriculum.unit_steps(unit_id):
        if passo["step_id"].rsplit("-", 1)[-1] in ("s1", "s2"):
            ids.extend(i["item_id"] for i in passo["items"])
    return ids


def _responde_todos_verificados(user, unit_id="A1-U1", quando=None, sub_prefix="v"):
    """Responde corretamente a TODOS os itens `verificada` da unidade."""
    quando = quando or T0
    for idx, item_id in enumerate(_itens_verificados_de(unit_id), start=1):
        item = curriculum.get_item(item_id)
        resposta = item["answer_key"] if item["item_type"] == "multiple_choice" else " ".join(
            item["keywords"]
        )
        scoring.record_evidence(
            user,
            unit_id,
            item["step_id"],
            item_id,
            resposta,
            "closed_item",
            f"{sub_prefix}-{idx}",
            now=quando,
        )


def test_mastery_unidade_sem_evidencia_e_nao_iniciada():
    assert scoring.unit_mastery("A1-U1", [])["status"] == "nao_iniciada"


def test_mastery_dominada_com_passos_e_duas_praticas_livre_espacadas(db_file, user):
    """(7) conjunto completo de passos `verificada` + 2 `praticada` de
    `s4` em dias distintos (>=24h) → `dominada`."""
    _responde_todos_verificados(user)
    for dias, sub in ((0, "s4-a"), (1, "s4-b")):
        scoring.record_evidence(
            user, "A1-U1", "A1-U1-s4-i1", "A1-U1-s4-i1",
            "I went to the office yesterday.", "free_production", sub,
            now=T0 + timedelta(days=dias),
        )
    status = scoring.unit_mastery("A1-U1", _tentativas(user))
    assert status["status"] == "dominada"
    assert status["praticada_livre"]["ocorrencias"] == 2
    assert status["praticada_livre"]["dias_distintos"] == 2


def test_mastery_praticas_mesmo_dia_nao_dominam(db_file, user):
    """(7) as 2 práticas com <24h de intervalo → `em_andamento`."""
    _responde_todos_verificados(user)
    for horas, sub in ((0, "s4-a"), (3, "s4-b")):
        scoring.record_evidence(
            user, "A1-U1", "A1-U1-s4-i1", "A1-U1-s4-i1",
            "I went to the office yesterday.", "free_production", sub,
            now=T0 + timedelta(hours=horas),
        )
    status = scoring.unit_mastery("A1-U1", _tentativas(user))
    assert status["status"] == "em_andamento"


def test_mastery_praticada_guinada_s3_nunca_conta(db_file, user):
    """A `praticada` guiada (`s3`) NUNCA conta para o domínio."""
    _responde_todos_verificados(user)
    for dias, sub in ((0, "s3-a"), (1, "s3-b")):
        scoring.record_evidence(
            user, "A1-U1", "A1-U1-s3-i1", "A1-U1-s3-i1",
            "My name is Ana.", "guided_production", sub,
            now=T0 + timedelta(days=dias),
        )
    status = scoring.unit_mastery("A1-U1", _tentativas(user))
    assert status["status"] == "em_andamento"
    assert status["praticada_livre"]["ocorrencias"] == 0


def test_mastery_conjunto_parcial_de_passos_nao_dominam(db_file, user):
    """(6) conjunto parcial de passos completos NÃO resulta em
    `dominada`."""
    item = curriculum.get_item("A1-U1-s1-i1")
    scoring.record_evidence(
        user, "A1-U1", item["step_id"], item["item_id"], item["answer_key"],
        "closed_item", "parcial-1", now=T0,
    )
    for dias, sub in ((0, "s4-a"), (1, "s4-b")):
        scoring.record_evidence(
            user, "A1-U1", "A1-U1-s4-i1", "A1-U1-s4-i1",
            "I went to the office yesterday.", "free_production", sub,
            now=T0 + timedelta(days=dias),
        )
    status = scoring.unit_mastery("A1-U1", _tentativas(user))
    assert status["status"] == "em_andamento"
    assert status["faltam"]


def test_mastery_attempt_legado_nao_dominam(db_file, user):
    """(5) attempt legado (`acertos=total=1`, `evidence_state` NULL) NÃO
    resulta em `dominada`."""
    conn = db.get_connection()
    try:
        with conn:
            for idx, item_id in enumerate(_itens_verificados_de("A1-U1"), start=1):
                conn.execute(
                    "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em)"
                    " VALUES (?, 'A1-U1', 1, 1, ?)",
                    (int(user), _iso(T0)),
                )
    finally:
        conn.close()
    assert len(_tentativas(user)) == 5
    status = scoring.unit_mastery("A1-U1", _tentativas(user))
    assert status["status"] == "em_andamento"


def test_mastery_reparo_recalcula_sem_alterar_o_numerador(db_file, user):
    """O reparo grava `repair_of` e o derive usa a MELHOR evidência do
    `item_id` — sem alterar o numerador da bateria (o item continua
    contando UMA vez)."""
    item = curriculum.get_item("A1-U1-s1-i1")
    errada = [o for o in item["options"] if o != item["answer_key"]][0]
    primeira = scoring.record_evidence(
        user, "A1-U1", item["step_id"], item["item_id"], errada,
        "closed_item", "erro-1", now=T0, session_id=1,
    )
    assert primeira["evidence_state"] == "verificada"
    assert primeira["acertos"] == 0 and primeira["total"] == 1

    reparo = scoring.record_evidence(
        user, "A1-U1", item["step_id"], item["item_id"], item["answer_key"],
        "closed_item", "reparo-1", now=T0 + timedelta(minutes=1),
        repair_of=primeira["id"], session_id=1,
    )
    assert reparo["repair_of"] == primeira["id"]

    # a bateria conta o item UMA vez (o reparo não soma um 2º item)
    bateria = scoring.eligible_sessions(
        [{"id": 1, "status": "em_andamento", "unit_id": "A1-U1"}],
        _tentativas(user),
    )
    assert bateria[0]["verified_items"] == 1
    # o erro original continua no denominador (não foi reescrito)
    assert primeira["acertos"] == 0 and primeira["total"] == 1
    assert _tentativas(user)[0]["acertos"] == 0


def test_mastery_usa_a_melhor_evidencia_por_item(db_file, user):
    """Item re-oferecido mantém a melhor evidência; o reparo válido
    recalcula o score do item."""
    item = curriculum.get_item("A1-U1-s1-i1")
    errada = [o for o in item["options"] if o != item["answer_key"]][0]
    scoring.record_evidence(
        user, "A1-U1", item["step_id"], item["item_id"], errada,
        "closed_item", "tentativa-errada", now=T0,
    )
    antes = scoring.unit_mastery("A1-U1", _tentativas(user))
    assert antes["passos_verificados"]["s1"]["completos"] == 0

    scoring.record_evidence(
        user, "A1-U1", item["step_id"], item["item_id"], item["answer_key"],
        "closed_item", "tentativa-certa", now=T0 + timedelta(minutes=1),
    )
    depois = scoring.unit_mastery("A1-U1", _tentativas(user))
    assert depois["passos_verificados"]["s1"]["completos"] == 1


# ===========================================================================
# (e) evidence_rate
# ===========================================================================


def test_evidence_rate_none_ate_o_minimo(db_file, user):
    """(8) `evidence_rate` devolve `None` com 2 itens (nunca 0)."""
    tentativas = [
        {"evidence_state": "verificada", "acertos": 1, "total": 1,
         "submitted_at": _iso(T0)},
        {"evidence_state": "verificada", "acertos": 0, "total": 1,
         "submitted_at": _iso(T0)},
    ]
    assert scoring.evidence_rate(tentativas) is None


def test_evidence_rate_com_quatro_itens(db_file, user):
    """(8) 4 itens (2 acertos) → 0.5."""
    tentativas = []
    for idx in range(4):
        tentativas.append(
            {
                "evidence_state": "verificada",
                "acertos": 1 if idx < 2 else 0,
                "total": 1,
                "submitted_at": _iso(T0),
            }
        )
    assert scoring.evidence_rate(tentativas) == 0.5


def test_evidence_rate_janela_filtra_por_instante(db_file, user):
    """A janela é explícita: um item fora da janela não entra no
    denominador."""
    dentro = {"evidence_state": "verificada", "acertos": 1, "total": 1,
              "submitted_at": _iso(T0)}
    dentro2 = {"evidence_state": "verificada", "acertos": 1, "total": 1,
               "submitted_at": _iso(T0 - timedelta(days=2))}
    dentro3 = {"evidence_state": "verificada", "acertos": 0, "total": 1,
               "submitted_at": _iso(T0 - timedelta(days=1))}
    fora = {"evidence_state": "verificada", "acertos": 1, "total": 1,
            "submitted_at": _iso(T0 - 30 * DIA)}
    # 4 itens no histórico: 3 acertos + 1 erro -> 3/4
    assert scoring.evidence_rate([dentro, dentro2, dentro3, fora]) == pytest.approx(0.75)
    # a janela FILTRA: o item de 30 dias fora não entra no denominador
    assert scoring.evidence_rate(
        [dentro, dentro2, dentro3, fora], (T0 - 3 * DIA, T0)
    ) == pytest.approx(2 / 3)
    # n < EVIDENCE_MIN_ITEMS_FOR_RATE na janela -> None (nunca 0)
    assert scoring.evidence_rate([dentro, fora], (T0 - DIA, T0)) is None
    assert scoring.evidence_rate(
        [dentro, dentro2, dentro3, fora], (T0 - 40 * DIA, T0 - 10 * DIA)
    ) is None


# ===========================================================================
# (f) Elegibilidade da sessão
# ===========================================================================


def test_eligible_sessions_praticada_elegivel_mas_nao_move_faixa(db_file, user):
    """`praticada` conta como elegível para a sessão, mas NUNCA move a
    faixa curricular (regra 9)."""
    scoring.record_evidence(
        user, "A1-U1", "A1-U1-s4-i1", "A1-U1-s4-i1", "I went there.",
        "free_production", "eleg-s4", now=T0, session_id=7,
    )
    sessoes = scoring.eligible_sessions(
        [{"id": 7, "status": "em_andamento", "unit_id": "A1-U1"}],
        _tentativas(user),
    )
    assert len(sessoes) == 1
    assert sessoes[0]["eligible"] is True
    assert sessoes[0]["verified_items"] == 0
    assert sessoes[0]["moves_band"] is False


def test_eligible_sessions_exige_bateria_para_mover_faixa(db_file, user):
    """Com 3 itens `verificada` DISTINTOS a sessão move a faixa."""
    _responde_todos_verificados(user, sub_prefix="eleg")
    sessoes = scoring.eligible_sessions(
        [{"id": 9, "status": "encerrada", "unit_id": "A1-U1"}],
        _tentativas(user),
    )
    # as evidências acima não têm `session_id`: a sessão 9 não tem bateria
    assert sessoes == []

    linhas = _tentativas(user)
    for linha in linhas:
        conn = db.get_connection()
        try:
            with conn:
                conn.execute(
                    "UPDATE attempts SET session_id = 9 WHERE id = ?", (linha["id"],)
                )
        finally:
            conn.close()
    sessoes = scoring.eligible_sessions(
        [{"id": 9, "status": "encerrada", "unit_id": "A1-U1"}],
        _tentativas(user),
    )
    assert sessoes[0]["moves_band"] is True
    assert sessoes[0]["verified_items"] == 5


# ===========================================================================
# (g) Retenção a 7 dias
# ===========================================================================


def test_retention_coorte_de_4_com_3_acertos_da_075(db_file, user):
    """(0) coorte com 4 oportunidades curadas na janela, 3 respondidas
    corretamente e 1 NÃO respondida → `rate == 0.75`."""
    ids = []
    for idx, en in enumerate(("alpha", "beta", "gamma", "delta")):
        vocab_id = _vocab_curado(user, en, f"pt-{en}")
        ids.append(_oportunidade(user, vocab_id, "A1-U1", T0 - timedelta(days=idx + 1)))
    for idx, opp_id in enumerate(ids[:3]):
        attempt_id = _attempt_verificada(
            user, "A1-U1", f"A1-U1-srs-{idx}", 1.0, T0 - timedelta(days=idx)
        )
        conn = db.get_connection()
        try:
            with conn:
                conn.execute(
                    "UPDATE review_opportunities SET status = 'respondida',"
                    " attempt_id = ?, responded_at = ? WHERE id = ?",
                    (attempt_id, _iso(T0), opp_id),
                )
        finally:
            conn.close()

    retencao = scoring.retention_7d(user, now=T0)
    assert retencao["n"] == 4
    assert retencao["answered"] == 3
    assert retencao["rate"] == 0.75


def test_retention_dois_itens_da_none(db_file, user):
    """(0) com 2 oportunidades na coorte → `rate is None` (n < 3)."""
    for idx, en in enumerate(("alpha", "beta")):
        vocab_id = _vocab_curado(user, en, f"pt-{en}")
        _oportunidade(user, vocab_id, "A1-U1", T0 - timedelta(days=idx + 1))
    retencao = scoring.retention_7d(user, now=T0)
    assert retencao["n"] == 2
    assert retencao["answered"] == 0
    assert retencao["rate"] is None


def test_retention_origem_llm_fica_fora_do_denominador(db_file, user):
    """(0z) um item de `source='llm'` dentro da janela NÃO entra no
    denominador nem altera o `rate`."""
    vocab_id = _vocab_curado(user, "alpha", "pt-alpha")
    _oportunidade(user, vocab_id, "A1-U1", T0 - timedelta(days=1))
    antes = scoring.retention_7d(user, now=T0)
    assert antes["n"] == 1

    vocab_llm = _vocab_curado(user, "zeta", "pt-zeta", source="llm")
    _oportunidade(user, vocab_llm, "A1-U1", T0 - timedelta(days=1), source="llm")
    depois = scoring.retention_7d(user, now=T0)
    assert depois["n"] == antes["n"]
    assert depois["rate"] == antes["rate"]


def test_retention_le_a_oportunidade_e_nao_o_vocab_due_at(db_file, user):
    """(0d) o `vocab.due_at` reescrito pelo SM-2 NÃO muda a coorte: a
    oportunidade é imutável."""
    vocab_id = _vocab_curado(user, "alpha", "pt-alpha")
    opp_id = _oportunidade(user, vocab_id, "A1-U1", T0 - timedelta(days=1))
    attempt_id = _attempt_verificada(user, "A1-U1", "A1-U1-srs-0", 1.0, T0)
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE review_opportunities SET status = 'respondida', attempt_id = ?,"
                " responded_at = ? WHERE id = ?",
                (attempt_id, _iso(T0), opp_id),
            )
            # o SM-2 reescreve o due_at da PALAVRA para o futuro
            conn.execute(
                "UPDATE vocab SET due_at = ?, repetitions = 1, interval_days = 1"
                " WHERE id = ?",
                (_iso(T0 + 30 * DIA), vocab_id),
            )
    finally:
        conn.close()
    retencao = scoring.retention_7d(user, now=T0)
    assert retencao["n"] == 1
    assert retencao["answered"] == 1
    # n < RETENTION_COHORT_MIN_ITEMS (3) -> `rate` é None (nunca 0)
    assert retencao["rate"] is None


def test_retention_fora_da_janela_nao_entra(db_file, user):
    """Oportunidade vencida há mais de 7 dias está FORA da coorte."""
    vocab_id = _vocab_curado(user, "alpha", "pt-alpha")
    _oportunidade(user, vocab_id, "A1-U1", T0 - timedelta(days=8))
    retencao = scoring.retention_7d(user, now=T0)
    assert retencao["n"] == 0
    assert retencao["rate"] is None


# ===========================================================================
# (h) Canais do SRS
# ===========================================================================


def test_autotest_canal_revisado_grava_evidencia_verificada(db_file, user):
    """(0b) `record_autotest_result(correct=True)` grava 1 evidência
    `verificada` com `details_json.channel == 'revisado'`."""
    vocab_id = _vocab_curado(user, "office", "escritório", unit_id="A1-U4")
    opp_id = _oportunidade(user, vocab_id, "A1-U4", T0 - timedelta(hours=1))
    resultado = scoring.record_autotest_result(user, opp_id, True, now=T0)

    assert resultado["grade"] == 5
    assert resultado["score"] == 1.0
    linhas = _tentativas(user)
    assert len(linhas) == 1
    assert linhas[0]["evidence_state"] == "verificada"
    assert linhas[0]["kind"] == "srs_closed_item"
    assert linhas[0]["step_id"] == "srs"
    assert linhas[0]["unit_id"] == "A1-U4"
    assert linhas[0]["review_opportunity_id"] == opp_id
    assert _detalhes(linhas[0])["channel"] == "revisado"
    assert _detalhes(linhas[0])["source"] == "curated"
    assert _detalhes(linhas[0])["vocab_id"] == vocab_id
    assert _detalhes(linhas[0])["opportunity_id"] == opp_id

    # a oportunidade foi marcada como respondida
    oportunidades = _oportunidades(user, vocab_id)
    respondida = [o for o in oportunidades if o["id"] == opp_id][0]
    assert respondida["status"] == "respondida"
    assert respondida["attempt_id"] == linhas[0]["id"]
    assert respondida["responded_at"]


def test_autotest_erro_usa_grade_2_e_conta_no_denominador(db_file, user):
    """(0b/0d) resposta errada: `grade=2`, score 0.0 e a oportunidade
    continua no denominador da coorte (erro conta)."""
    vocab_id = _vocab_curado(user, "office", "escritório", unit_id="A1-U4")
    opp_id = _oportunidade(user, vocab_id, "A1-U4", T0 - timedelta(hours=1))
    resultado = scoring.record_autotest_result(user, opp_id, False, now=T0)
    assert resultado["grade"] == 2
    assert resultado["score"] == 0.0
    linhas = _tentativas(user)
    assert linhas[0]["acertos"] == 0 and linhas[0]["total"] == 1
    assert linhas[0]["evidence_state"] == "verificada"


def test_autotest_sucessora_nao_nasce_vencida(db_file, user):
    """A sucessora nasce ESTRITAMENTE depois da resposta (termo
    `now+1s`) — mesmo com a resposta errada (o SM-2 reseta
    `due_at = now`)."""
    vocab_id = _vocab_curado(user, "office", "escritório", unit_id="A1-U4")
    opp_id = _oportunidade(user, vocab_id, "A1-U4", T0 - timedelta(hours=1))
    resultado = scoring.record_autotest_result(user, vocab_id and opp_id, False, now=T0)

    sucessora = [o for o in _oportunidades(user, vocab_id) if o["id"] == resultado["successor_id"]][0]
    vencimento = datetime.fromisoformat(sucessora["review_due_at"])
    assert vencimento > T0
    assert vencimento >= T0 + timedelta(seconds=1)
    # também é depois do vencimento da respondida
    respondida = [o for o in _oportunidades(user, vocab_id) if o["id"] == opp_id][0]
    assert vencimento > datetime.fromisoformat(respondida["review_due_at"])
    # e a sucessora NÃO entra na coorte lida no instante da resposta
    assert scoring.retention_7d(user, now=T0)["n"] == 1


def test_autotest_acerto_cria_sucessora_com_sm2_de_um_dia(db_file, user):
    """(0f) responder cria UMA nova oportunidade com o novo
    `review_due_at` (SM-2) — e ela não entra na coorte já fechada."""
    vocab_id = _vocab_curado(user, "office", "escritório", unit_id="A1-U4")
    opp_id = _oportunidade(user, vocab_id, "A1-U4", T0 - timedelta(hours=1))
    resultado = scoring.record_autotest_result(user, opp_id, True, now=T0)

    oportunidades = _oportunidades(user, vocab_id)
    assert len(oportunidades) == 2
    sucessora = [o for o in oportunidades if o["id"] == resultado["successor_id"]][0]
    assert sucessora["status"] == "pendente"
    assert sucessora["unit_id"] == "A1-U4"
    assert sucessora["vocab_id"] == vocab_id
    assert datetime.fromisoformat(sucessora["review_due_at"]) == T0 + timedelta(days=1)
    # a coorte lida no instante da resposta tem só a original
    assert scoring.retention_7d(user, now=T0)["n"] == 1


def test_autotest_recusa_fonte_llm(db_file, user):
    """(0c) oportunidade/palavra de `source='llm'` → recusada e NADA
    gravado."""
    vocab_llm = _vocab_curado(user, "zeta", "pt-zeta", source="llm")
    opp_llm = _oportunidade(user, vocab_llm, "A1-U1", T0 - timedelta(hours=1), source="llm")
    with pytest.raises(scoring.ScoringDomainError) as exc:
        scoring.record_autotest_result(user, opp_llm, True, now=T0)
    assert exc.value.reason == "fonte_nao_curada"
    assert _tentativas(user) == []

    # a palavra de origem LLM por trás de uma oportunidade curada também
    # é recusada (a chave é SEMPRE a curada)
    vocab_misto = _vocab_curado(user, "eta", "pt-eta", source="llm")
    opp_misto = _oportunidade(user, vocab_misto, "A1-U1", T0 - timedelta(hours=1))
    with pytest.raises(scoring.ScoringDomainError) as exc:
        scoring.record_autotest_result(user, opp_misto, True, now=T0)
    assert exc.value.reason == "fonte_nao_curada"
    assert _tentativas(user) == []


def test_autotest_duas_oportunidades_da_mesma_palavra(db_file, user):
    """(0e) a MESMA palavra em duas unidades = duas oportunidades:
    responder uma marca SÓ a uma; a outra continua pendente e conta
    como NÃO retida."""
    vocab_id = _vocab_curado(user, "office", "escritório", unit_id="A1-U4")
    opp_a = _oportunidade(user, vocab_id, "A1-U4", T0 - timedelta(days=1))
    opp_b = _oportunidade(user, vocab_id, "A2-U5", T0 - timedelta(days=1))

    resultado = scoring.record_autotest_result(user, opp_a, True, now=T0)
    assert resultado["opportunity_id"] == opp_a

    oportunidades = _oportunidades(user, vocab_id)
    por_id = {o["id"]: o for o in oportunidades}
    assert por_id[opp_a]["status"] == "respondida"
    assert por_id[opp_a]["attempt_id"] == resultado["attempt_id"]
    assert por_id[opp_b]["status"] == "pendente"

    linhas = _tentativas(user)
    assert len(linhas) == 1
    assert linhas[0]["review_opportunity_id"] == opp_a
    assert linhas[0]["unit_id"] == "A1-U4"

    # a B continua no denominador e conta como NÃO retida
    retencao = scoring.retention_7d(user, now=T0)
    assert retencao["n"] == 2
    assert retencao["answered"] == 1
    # n < RETENTION_COHORT_MIN_ITEMS (3) -> `rate` é None (nunca 0)
    assert retencao["rate"] is None


def test_autotest_recusa_oportunidade_ja_respondida(db_file, user):
    """A oportunidade já respondida é recusada (guarda de pendência)."""
    vocab_id = _vocab_curado(user, "office", "escritório", unit_id="A1-U4")
    opp_id = _oportunidade(user, vocab_id, "A1-U4", T0 - timedelta(hours=1))
    scoring.record_autotest_result(user, opp_id, True, now=T0)
    with pytest.raises(scoring.ScoringDomainError) as exc:
        scoring.record_autotest_result(user, opp_id, True, now=T0 + timedelta(minutes=1))
    assert exc.value.reason == "oportunidade_ja_respondida"
    assert len(_tentativas(user)) == 1


def test_self_report_canal_auto_nao_grava_evidencia(db_file, user):
    """(0b) `record_self_report` grava `review_source='auto'`, NÃO grava
    evidência `verificada` e NÃO altera a retenção."""
    vocab_id = _vocab_curado(user, "office", "escritório", unit_id="A1-U4")
    _oportunidade(user, vocab_id, "A1-U4", T0 - timedelta(days=1))
    antes = scoring.retention_7d(user, now=T0)

    resultado = scoring.record_self_report(user, vocab_id, 4, now=T0)
    assert resultado["review_source"] == "auto"
    assert _tentativas(user) == []

    conn = db.get_connection()
    try:
        linha = conn.execute(
            "SELECT review_source, repetitions FROM vocab WHERE id = ?", (vocab_id,)
        ).fetchone()
    finally:
        conn.close()
    assert linha["review_source"] == "auto"
    # o SM-2 legado continua aplicado na PALAVRA (comportamento atual)
    assert linha["repetitions"] == 1

    # nenhuma oportunidade marcada e a retenção intacta
    assert _oportunidades(user, vocab_id)[0]["status"] == "pendente"
    depois = scoring.retention_7d(user, now=T0)
    assert depois == antes


def test_self_report_intercalado_nao_muda_a_sucessora(db_file, user):
    """(regra 13) um auto-relato intercalado NÃO muda a data da próxima
    oportunidade verificada (o agendamento vem do estado por
    associação)."""
    vocab_id = _vocab_curado(user, "office", "escritório", unit_id="A1-U4")
    opp_id = _oportunidade(user, vocab_id, "A1-U4", T0 - timedelta(hours=1))
    scoring.record_self_report(user, vocab_id, 5, now=T0)
    resultado = scoring.record_autotest_result(user, opp_id, True, now=T0)
    sucessora = [o for o in _oportunidades(user, vocab_id) if o["id"] == resultado["successor_id"]][0]
    assert datetime.fromisoformat(sucessora["review_due_at"]) == T0 + timedelta(days=1)


def test_autotest_e_self_report_nao_sao_somados(db_file, user):
    """(0b/0c) os dois canais nunca são somados na mesma métrica."""
    vocab_a = _vocab_curado(user, "office", "escritório", unit_id="A1-U4")
    vocab_b = _vocab_curado(user, "river", "rio", unit_id="A1-U4")
    opp_a = _oportunidade(user, vocab_a, "A1-U4", T0 - timedelta(days=1))
    _oportunidade(user, vocab_b, "A1-U4", T0 - timedelta(days=1))


    scoring.record_autotest_result(user, opp_a, True, now=T0)
    scoring.record_self_report(user, vocab_b, 5, now=T0)

    assert len(_tentativas(user)) == 1  # só o autoteste é evidência
    retencao = scoring.retention_7d(user, now=T0)
    assert retencao["n"] == 2
    assert retencao["answered"] == 1  # o auto-relato não soma ao numerador
    assert retencao["rate"] is None  # n < 3 -> ainda não há evidência suficiente


def test_record_evidence_prova_integra_marca_origin_fala(db_file, user):
    """(12a) prova íntegra + texto inalterado → a origem `fala` fica no
    `details_json` e a evidência é `praticada` (a prova NÃO impõe
    `praticada`: aqui o item É de produção)."""
    prova = _prova_stt(user, "hello there", proof_id="proof-fala")
    linha = scoring.record_evidence(
        user, "A1-U1", "A1-U1-s3-i1", "A1-U1-s3-i1", "hello there",
        "free_production", "sub-fala", now=T0, stt_proof_id=prova,
        details_marcadores={"action": "transcricao"},
    )
    assert linha["evidence_state"] == "praticada"
    assert _detalhes(linha)["origin"] == "fala"


def test_prova_de_voz_em_item_fechado_continua_verificada(db_file, user):
    """(P3) a prova NÃO impõe `praticada`: uma resposta vocal a um item
    FECHADO continua `verificada` (e conta para a bateria)."""
    item = curriculum.get_item("A1-U1-s1-i1")
    prova = _prova_stt(user, item["answer_key"], proof_id="proof-fechado")
    linha = scoring.record_evidence(
        user, "A1-U1", item["step_id"], item["item_id"], item["answer_key"],
        "closed_item", "sub-fechado-fala", now=T0, stt_proof_id=prova,
        details_marcadores={"action": "transcricao"}, session_id=3,
    )
    assert linha["evidence_state"] == "verificada"
    assert linha["acertos"] == 1 and linha["total"] == 1
    bateria = scoring.eligible_sessions(
        [{"id": 3, "status": "em_andamento", "unit_id": "A1-U1"}],
        _tentativas(user),
    )
    assert bateria[0]["verified_items"] == 1


def test_attempt_legado_nao_conta_como_mastery_nem_como_taxa(db_file, user):
    """(5) attempt legado (`evidence_state` NULL) NÃO é mastery e NÃO
    entra na taxa de acerto como item avaliado do contrato novo."""
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em)"
                " VALUES (?, 'A1-U1', 1, 1, ?)",
                (int(user), _iso(T0)),
            )
    finally:
        conn.close()
    tentativas = _tentativas(user)
    assert tentativas[0]["evidence_state"] is None
    assert scoring.unit_mastery("A1-U1", tentativas)["status"] == "em_andamento"


def test_evidence_rate_insufficient_e_none_nunca_zero():
    """(8) abaixo do mínimo a taxa é `None` — NUNCA 0 (o zero seria uma
    métrica mentirosa)."""
    nenhuma = []
    assert scoring.evidence_rate(nenhuma) is None
    uma = [{"evidence_state": "verificada", "acertos": 0, "total": 1,
             "submitted_at": _iso(T0)}]
    assert scoring.evidence_rate(uma) is None


def test_evidence_rate_conta_o_erro_no_denominador():
    """O erro conta no denominador (item avaliado = acerto OU erro)."""
    linhas = [
        {"evidence_state": "verificada", "acertos": 1, "total": 1,
         "submitted_at": _iso(T0)},
        {"evidence_state": "verificada", "acertos": 0, "total": 1,
         "submitted_at": _iso(T0)},
        {"evidence_state": "verificada", "acertos": 1, "total": 1,
         "submitted_at": _iso(T0)},
    ]
    assert scoring.evidence_rate(linhas) == pytest.approx(2 / 3)


def test_item_praticada_nunca_entra_na_taxa_de_acerto():
    """Item `praticada` (sem nota) NÃO entra na taxa de acerto."""
    linhas = [
        {"evidence_state": "praticada", "acertos": 0, "total": 0,
         "submitted_at": _iso(T0)},
        {"evidence_state": "desconhecida", "acertos": 0, "total": 0,
         "submitted_at": _iso(T0)},
    ]
    assert scoring.evidence_rate(linhas) is None


def test_resposta_errada_grava_erro_no_denominador(db_file, user):
    """Resposta errada em item fechado: evidência `verificada` com
    `score=0.0` e `acertos=0, total=1` (o erro CONTA no denominador)."""
    item = curriculum.get_item("A1-U1-s1-i1")
    errada = [o for o in item["options"] if o != item["answer_key"]][0]
    linha = scoring.record_evidence(
        user, "A1-U1", item["step_id"], item["item_id"], errada,
        "closed_item", "sub-errada", now=T0, session_id=5,
    )
    assert linha["evidence_state"] == "verificada"
    assert linha["acertos"] == 0 and linha["total"] == 1
    assert _detalhes(linha)["score"] == 0.0


def test_repair_muda_o_digest_bruto(db_file, user):
    """O `repair` ENTRA na identidade do payload (o digest bruto muda
    entre a tentativa e o reparo)."""
    item = curriculum.get_item("A1-U1-s1-i1")
    errada = [o for o in item["options"] if o != item["answer_key"]][0]
    primeira = scoring.record_evidence(
        user, "A1-U1", item["step_id"], item["item_id"], errada,
        "closed_item", "sub-digest-1", now=T0,
    )
    reparo = scoring.record_evidence(
        user, "A1-U1", item["step_id"], item["item_id"], item["answer_key"],
        "closed_item", "sub-digest-2", now=T0 + timedelta(minutes=1),
        repair_of=primeira["id"],
    )
    digest_1 = _detalhes(primeira)["digest_bruto"]
    digest_2 = _detalhes(reparo)["digest_bruto"]
    assert digest_1 != digest_2


def test_record_evidence_aceita_transacao_do_chamador(db_file, user):
    """A transação de escrita é ÚNICA por operação: com `conn` do
    chamador, o helper usa a transação dele (nada é commitado por
    fora)."""
    conn = db.get_connection()
    try:
        with conn:
            linha = scoring.record_evidence(
                user, "A1-U1", "A1-U1-s1-i1", "A1-U1-s1-i1", "amigo",
                "closed_item", "sub-tx", now=T0, conn=conn,
            )
            assert linha["id"] is not None
    finally:
        conn.close()
    assert len(_tentativas(user)) == 1


def test_record_evidence_rejeita_kind_invalido(db_file, user):
    """O `kind` tem CHECK fixo no schema: valor inválido é recusado
    (erro de domínio, nada gravado)."""
    with pytest.raises(scoring.ScoringDomainError):
        scoring.record_evidence(
            user, "A1-U1", "A1-U1-s1-i1", "A1-U1-s1-i1", "amigo",
            "kind_invalido", "sub-kind", now=T0,
        )
    assert _tentativas(user) == []


def test_record_self_report_palavra_inexistente_devolve_none(db_file, user):
    """Auto-relato de palavra alheia/inexistente → `None` (sem
    escrita)."""
    assert scoring.record_self_report(user, 9999, 3, now=T0) is None
    assert _tentativas(user) == []


def test_sondagem_nao_entra_na_bateria_nem_no_dominio(db_file, user):
    """(regra 14/15) a sondagem (item da FAIXA SEGUINTE) é avaliada à
    parte: ela NÃO entra na bateria da faixa atual nem no domínio da
    unidade."""
    item = curriculum.get_item("A2-U1-s1-i1")
    linha = scoring.record_evidence(
        user, "A2-U1", item["step_id"], item["item_id"], item["answer_key"],
        "sondagem", "sond-1", now=T0, session_id=11,
    )
    assert linha["evidence_state"] == "verificada"
    assert linha["kind"] == "sondagem"

    bateria = scoring.eligible_sessions(
        [{"id": 11, "status": "em_andamento", "unit_id": "A2-U1"}],
        _tentativas(user),
    )
    assert bateria[0]["verified_items"] == 0
    assert bateria[0]["moves_band"] is False
    # nem o domínio de A2-U1 (nenhum passo verificado da unidade)
    assert scoring.unit_mastery("A2-U1", _tentativas(user))["status"] == "em_andamento"


def test_bateria_da_unidade_ignora_o_canal_srs(db_file, user):
    """O canal SRS (`step_id='srs'`) é `verificada` mas NÃO entra na
    bateria da faixa atual (regra 15)."""
    vocab_id = _vocab_curado(user, "office", "escritório", unit_id="A1-U4")
    opp_id = _oportunidade(user, vocab_id, "A1-U4", T0 - timedelta(days=1))
    scoring.record_autotest_result(user, opp_id, True, now=T0, session_id=12)

    bateria = scoring.eligible_sessions(
        [{"id": 12, "status": "em_andamento", "unit_id": "A1-U4"}],
        _tentativas(user),
    )
    assert bateria[0]["verified_items"] == 0
    assert bateria[0]["moves_band"] is False


def test_bateria_da_unidade_conta_os_itens_da_unidade(db_file, user):
    """A bateria da unidade conta os itens `verificada` DISTINTOS dela
    (o mesmo `item_id` não conta duas vezes)."""
    _responde_todos_verificados(user, sub_prefix="bat")
    linhas = _tentativas(user)
    bateria = scoring._bateria_da_unidade("A1-U1", linhas)
    assert len(bateria) == 5
    assert scoring._bateria_da_unidade("A2-U1", linhas) == set()


def test_record_evidence_falha_no_meio_faz_rollback(db_file, user, monkeypatch):
    """Atomicidade: um erro no meio da operação NÃO deixa linha
    gravada (a transação de escrita é única e reverte tudo)."""
    original = scoring._inserir_attempt

    def _quebra(c, campos):
        raise RuntimeError("falha injetada no meio da gravacao")

    monkeypatch.setattr(scoring, "_inserir_attempt", _quebra)
    with pytest.raises(RuntimeError):
        scoring.record_evidence(
            user, "A1-U1", "A1-U1-s1-i1", "A1-U1-s1-i1", "amigo",
            "closed_item", "sub-rollback", now=T0,
        )
    monkeypatch.setattr(scoring, "_inserir_attempt", original)
    assert _tentativas(user) == []


def test_autotest_falha_no_meio_nao_deixa_oportunidade_respondida(
    db_file, user, monkeypatch
):
    """A falha na criação da sucessora REVERTE a marcação da
    oportunidade (a resposta é uma operação só)."""
    vocab_id = _vocab_curado(user, "office", "escritório", unit_id="A1-U4")
    opp_id = _oportunidade(user, vocab_id, "A1-U4", T0 - timedelta(hours=1))
    original = scoring._criar_sucessora

    def _quebra(c, oportunidade, grade, now_dt, now_iso):
        raise RuntimeError("falha injetada ao reagendar")

    monkeypatch.setattr(scoring, "_criar_sucessora", _quebra)
    with pytest.raises(RuntimeError):
        scoring.record_autotest_result(user, opp_id, True, now=T0)
    monkeypatch.setattr(scoring, "_criar_sucessora", original)

    assert _tentativas(user) == []
    assert _oportunidades(user, vocab_id)[0]["status"] == "pendente"


def test_manual_close_preserva_acertos_total_legado(db_file, user):
    """O fechamento legado (`kind='manual_close'`) grava
    `evidence_state='desconhecida'` e PRESERVA `acertos=1,total=1` (a
    compatibilidade de `/api/learning/path`) — o override explícito
    `acertos_total` existe para isso.

    O `acertos=1,total=1` legado NÃO conta como mastery (o derive lê
    `evidence_state`).
    """
    linha = scoring.record_evidence(
        user, "A1-U1", None, None, None, "manual_close", "close-1",
        now=T0, acertos_total=(1, 1),
    )
    assert linha["kind"] == "manual_close"
    assert linha["evidence_state"] == "desconhecida"
    assert linha["acertos"] == 1 and linha["total"] == 1
    assert scoring.unit_mastery("A1-U1", _tentativas(user))["status"] == "em_andamento"
