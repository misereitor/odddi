"""Testes do Todo 5 (plano-exato l.144-145): learning_sessions/vocab/attempts.

Seed via helpers de app/db.py (create_session/add_message/upsert_vocab/
record_attempt) — substitui o "seed via API (chat fixture)" do plano ate
o Todo 4 plugar o chat; helpers sao o caminho de escrita desde ja.
Leituras/reviews sao via API TestClient. DB temporario por teste.
"""

import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db
from app.main import app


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


def _register(client, email="ana@example.com", senha="senha-forte-1", nome="Ana"):
    resp = client.post(
        "/api/auth/register", json={"nome": nome, "email": email, "senha": senha}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _login(client, email, senha="senha-forte-1"):
    return client.post("/api/auth/login", json={"email": email, "senha": senha})


def _logout(client):
    return client.post("/api/auth/logout")


def _switch_to_b(client):
    _logout(client)
    return _register(client, email="bia@example.com", nome="Bia")


def _parse(value):
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _now():
    return datetime.now(timezone.utc)


def _query(db_file, sql, params=()):
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _seed_session(user_id, titulo="Aula 1"):
    # create_session(user_id, titulo): forma LEARNING do dispatch (2 args).
    return db.create_session(user_id, titulo)


def _seed_vocab(user_id, en="went", pt="foi", example_en="I went home."):
    return db.upsert_vocab(user_id, en, pt, example_en)


def _correction():
    return {
        "original": "I go yesterday",
        "corrected": "I went yesterday",
        "explanation_pt": "Passado de go e went.",
    }


# ---------------------------------------------------------------- acceptance


def test_list_sessions_mine_only(client):
    ana = _register(client)
    sess_a = _seed_session(ana["id"], "Da Ana")
    bia = _switch_to_b(client)
    assert client.get("/api/sessions").json() == []
    sess_b = _seed_session(bia["id"], "Da Bia")
    assert [s["titulo"] for s in client.get("/api/sessions").json()] == ["Da Bia"]
    _logout(client)
    assert _login(client, "ana@example.com").status_code == 200
    lista = client.get("/api/sessions").json()
    assert [s["id"] for s in lista] == [sess_a["id"]]
    assert sess_b["id"] not in [s["id"] for s in lista]


def test_get_messages_parses_correction_json(client):
    ana = _register(client)
    sess = _seed_session(ana["id"])
    db.add_message(sess["id"], ana["id"], "user", "I go yesterday", correction=_correction())
    db.add_message(sess["id"], ana["id"], "assistant", "You went yesterday?")
    msgs = client.get(f"/api/sessions/{sess['id']}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[0]["session_id"] == sess["id"]
    assert msgs[0]["text_en"] == "I go yesterday"
    assert msgs[0]["correction_json"] == _correction()  # dict parseado, nao str
    assert msgs[1]["correction_json"] is None


def test_get_other_user_session_messages_404(client):
    ana = _register(client)
    sess = _seed_session(ana["id"])
    db.add_message(sess["id"], ana["id"], "user", "Hello")
    _switch_to_b(client)
    resp = client.get(f"/api/sessions/{sess['id']}/messages")
    assert resp.status_code == 404  # nao 403: nao vaza existencia
    assert client.get("/api/sessions").json() == []


def test_due_returns_only_mine_and_only_overdue(client, db_file):
    ana = _register(client)
    _seed_vocab(ana["id"], "apple", "maca", "I eat an apple.")
    house = _seed_vocab(ana["id"], "house", "casa", "The house is big.")
    conn = sqlite3.connect(str(db_file))
    try:
        conn.execute(
            "UPDATE vocab SET due_at = ? WHERE id = ?",
            ((_now() + timedelta(days=3)).isoformat(), house["id"]),
        )
        conn.commit()
    finally:
        conn.close()
    due = client.get("/api/vocab/due").json()
    assert [v["en"] for v in due] == ["apple"]
    _switch_to_b(client)
    assert client.get("/api/vocab/due").json() == []


def test_dedup_same_en_twice_case_variant_one_row(client, db_file):
    ana = _register(client)
    _seed_vocab(ana["id"], "river", "rio", "The river is wide.")
    _seed_vocab(ana["id"], "River", "rio", "A river flows.")
    rows = _query(db_file, "SELECT en FROM vocab WHERE user_id = ?", (ana["id"],))
    assert len(rows) == 1
    assert rows[0]["en"] == "river"


def test_review_grade5_increases_interval_and_future_due(client):
    ana = _register(client)
    item = _seed_vocab(ana["id"])
    before = _now()
    resp = client.post(f"/api/vocab/{item['id']}/review", json={"grade": 5})
    assert resp.status_code == 200, resp.text
    r1 = resp.json()
    assert r1["repetitions"] == 1
    assert r1["interval_days"] == 1
    assert r1["ease"] == pytest.approx(2.6)
    assert _parse(r1["due_at"]) > before + timedelta(hours=12)
    assert client.get("/api/vocab/due").json() == []  # nao vencido agora

    resp2 = client.post(f"/api/vocab/{item['id']}/review", json={"grade": 5})
    r2 = resp2.json()
    assert r2["repetitions"] == 2
    assert r2["interval_days"] == 3
    assert _parse(r2["due_at"]) > _now() + timedelta(days=2)


def test_review_grade0_resets_repetitions_due_today(client):
    ana = _register(client)
    item = _seed_vocab(ana["id"])
    assert client.post(f"/api/vocab/{item['id']}/review", json={"grade": 5}).status_code == 200
    resp = client.post(f"/api/vocab/{item['id']}/review", json={"grade": 0})
    assert resp.status_code == 200, resp.text
    reviewed = resp.json()
    assert reviewed["repetitions"] == 0
    assert reviewed["interval_days"] == 0
    assert _parse(reviewed["due_at"]) <= _now() + timedelta(seconds=5)
    assert [v["id"] for v in client.get("/api/vocab/due").json()] == [item["id"]]


def test_review_grade3_middle_documented_choice(client):
    ana = _register(client)
    item = _seed_vocab(ana["id"])
    resp = client.post(f"/api/vocab/{item['id']}/review", json={"grade": 3})
    assert resp.status_code == 200, resp.text
    reviewed = resp.json()
    assert reviewed["repetitions"] == 1
    assert reviewed["interval_days"] == 1
    assert reviewed["ease"] == pytest.approx(2.3)  # 2.5 - 0.2


def test_review_grade_out_of_range_422(client):
    ana = _register(client)
    item = _seed_vocab(ana["id"])
    for grade in (9, 6, -1):
        resp = client.post(f"/api/vocab/{item['id']}/review", json={"grade": grade})
        assert resp.status_code == 422, (grade, resp.status_code)


def test_review_other_user_vocab_404(client):
    ana = _register(client)
    item = _seed_vocab(ana["id"])
    _switch_to_b(client)
    resp = client.post(f"/api/vocab/{item['id']}/review", json={"grade": 5})
    assert resp.status_code == 404
    assert db.get_due_vocab(ana["id"])[0]["repetitions"] == 0


def test_progress_plan_fields_match_seeded_data(client):
    ana = _register(client)
    sess = _seed_session(ana["id"])
    db.add_message(sess["id"], ana["id"], "user", "I go yesterday", correction=_correction())
    db.add_message(sess["id"], ana["id"], "assistant", "You went yesterday?")
    # vocab_dominio: repetitions >= 3 via 3 reviews grade5 no helper.
    dom = _seed_vocab(ana["id"], "river", "rio", "A river.")
    for _ in range(3):
        db.review_vocab(ana["id"], dom["id"], 5)
    # unidades: 1 concluida (5/5), 1 incompleta (2/5), 1 total=0 (excluida).
    db.record_attempt(ana["id"], "A1-U1", 5, 5)
    db.record_attempt(ana["id"], "A1-U2", 2, 5)
    db.record_attempt(ana["id"], "A1-U3", 0, 0)

    progress = client.get("/api/progress").json()
    assert progress["nivel"] is None  # sem user_learning (Todo 4) -> null
    # Todo 17: `unidades_concluidas` conta SO as unidades DOMINADAS
    # (derive `app.scoring.unit_mastery`). A linha legada (5/5, sem
    # `evidence_state`) NAO e uma unidade dominada -> 0.
    assert progress["unidades_concluidas"] == 0
    assert progress["unidades_por_nivel"] == {}
    assert progress["streak_dias"] >= 1
    assert progress["total_correcoes"] == 1
    assert progress["vocab_dominio"] == 1

    bia = _switch_to_b(client)
    _seed_session(bia["id"])
    zerado = client.get("/api/progress").json()
    assert zerado["nivel"] is None
    assert zerado["unidades_concluidas"] == 0
    # Todo 17: a sequencia conta DIAS DE ESTUDO (mensagem OU sessao
    # iniciada) — a Bia abriu uma sessao, logo o dia conta.
    assert zerado["streak_dias"] == 1
    assert zerado["dias_estudo"] == 1
    assert zerado["total_correcoes"] == 0
    assert zerado["vocab_dominio"] == 0


def test_unauth_401_on_every_endpoint(client):
    assert client.get("/api/sessions").status_code == 401
    assert client.get("/api/sessions/1/messages").status_code == 401
    assert client.get("/api/vocab/due").status_code == 401
    assert client.post("/api/vocab/1/review", json={"grade": 5}).status_code == 401
    assert client.get("/api/progress").status_code == 401


def test_injection_titulo_harmless(client, db_file):
    ana = _register(client)
    titulo = "'); DROP TABLE users;--"
    sess = _seed_session(ana["id"], titulo)
    assert sess["titulo"] == titulo
    lista = client.get("/api/sessions").json()
    assert [s["titulo"] for s in lista] == [titulo]
    rows = _query(db_file, "SELECT COUNT(*) AS n FROM users")
    assert rows[0]["n"] == 1
    assert client.get("/api/auth/me").status_code == 200


def test_relogin_persists_sessions_and_messages(client):
    ana = _register(client)
    sess = _seed_session(ana["id"], "Persiste")
    db.add_message(sess["id"], ana["id"], "user", "Hello.")
    _logout(client)
    assert client.get("/api/sessions").status_code == 401
    assert _login(client, "ana@example.com").status_code == 200
    assert [s["titulo"] for s in client.get("/api/sessions").json()] == ["Persiste"]
    msgs = client.get(f"/api/sessions/{sess['id']}/messages").json()
    assert [m["text_en"] for m in msgs] == ["Hello."]


def test_init_db_idempotent_preserves_data_version5(client, db_file):
    ana = _register(client)
    sess = _seed_session(ana["id"])
    _seed_vocab(ana["id"])
    db.init_db()
    db.init_db()
    assert client.get("/api/auth/me").status_code == 200
    assert [s["id"] for s in client.get("/api/sessions").json()] == [sess["id"]]
    assert len(client.get("/api/vocab/due").json()) == 1
    conn = sqlite3.connect(str(db_file))
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_USER_VERSION
    finally:
        conn.close()


def test_migration_v2_to_v3_drops_old_tables_keeps_users(tmp_path, monkeypatch):
    path = tmp_path / "v2.db"
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE
                COLLATE NOCASE, nome TEXT NOT NULL, senha_hash TEXT NOT NULL,
                criado_em TEXT NOT NULL);
            INSERT INTO users VALUES (1, 'velho@example.com', 'Velho', 'hash', '2026-01-01T00:00:00+00:00');
            CREATE TABLE conversations (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
                titulo TEXT, criado_em TEXT NOT NULL, atualizado_em TEXT NOT NULL);
            CREATE TABLE messages (id INTEGER PRIMARY KEY, conversation_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL, role TEXT NOT NULL, content_en TEXT NOT NULL,
                criado_em TEXT NOT NULL);
            CREATE TABLE corrections (id INTEGER PRIMARY KEY, message_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL, original TEXT, corrected TEXT,
                explanation_pt TEXT, criado_em TEXT NOT NULL);
            CREATE TABLE vocab_items (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
                word TEXT NOT NULL, translation_pt TEXT, example_en TEXT,
                ease REAL NOT NULL DEFAULT 2.5, interval_days INTEGER NOT NULL DEFAULT 0,
                repetitions INTEGER NOT NULL DEFAULT 0, due_at TEXT NOT NULL,
                criado_em TEXT NOT NULL, UNIQUE (user_id, word));
            INSERT INTO conversations VALUES (1, 1, 'velha', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
            INSERT INTO vocab_items VALUES (1, 1, 'went', 'foi', NULL, 2.5, 0, 0, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
            PRAGMA user_version = 2;
            """
        )
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setenv("DB_PATH", str(path))
    db.init_db()
    conn = sqlite3.connect(str(path))
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_USER_VERSION
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
        assert {"learning_sessions", "messages", "vocab", "attempts", "users", "sessions", "user_learning", "api_usage"} <= tables
        assert not ({"conversations", "corrections", "vocab_items"} & tables)
        # messages v3 tem o schema do plano (sem conversation_id/content_en).
        msg_cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
        assert {"session_id", "text_en", "correction_json", "text_pt_explicacao"} <= msg_cols
        assert "conversation_id" not in msg_cols and "content_en" not in msg_cols
    finally:
        conn.close()
    # Segunda chamada (ja v3) nao apaga dados v3.
    db.init_db()
    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    finally:
        conn.close()


# ---------------------------------------------------------------- R2 perfil


def test_profile_fresh_user_null_level(client):
    _register(client)
    perfil = client.get("/api/learning/profile").json()
    assert perfil["nivel"] is None
    assert perfil["level_source"] is None
    assert perfil["placement_taken"] is False
    assert perfil["prefs"]["onboarding_done"] is False
    assert perfil["prefs"]["pt_support"] is True
    assert perfil["prefs"]["tutor_style"] == "acolhedora"
    assert client.get("/api/learning/profile").status_code == 200
    client.post("/api/auth/logout")
    assert client.get("/api/learning/profile").status_code == 401
    assert client.post("/api/learning/onboarding", json={}).status_code == 401


def test_onboarding_skip_all_and_provisional_level(client):
    ana = _register(client)
    # Skip-all: tudo opcional, so marca onboarding_done.
    resp = client.post("/api/learning/onboarding", json={})
    assert resp.status_code == 200, resp.text
    assert resp.json()["prefs"]["onboarding_done"] is True
    assert resp.json()["nivel"] is None
    # Completo com nivel provisorio: origem onboarding.
    resp2 = client.post(
        "/api/learning/onboarding",
        json={
            "display_name": "Ana Maria",
            "goal": "viagem",
            "familiarity": "um_pouco",
            "pt_support": False,
            "provisional_level": "A2",
        },
    )
    assert resp2.status_code == 200, resp2.text
    body = resp2.json()
    assert body["nivel"] == "A2"
    assert body["level_source"] == "onboarding"
    assert body["placement_taken"] is False
    assert body["prefs"] == {
        "display_name": "Ana Maria",
        "goal": "viagem",
        "familiarity": "um_pouco",
        "pt_support": False,
        "tutor_style": "acolhedora",
        "onboarding_done": True,
        "voice_en": None,
        "voice_pt": None,
        "conversation_mode": "aprender",
    }
    row = db.get_user_learning(ana["id"])
    assert row["level_source"] == "onboarding" and not row["placement_taken_at"]
    # PATCH manual troca a origem p/ manual.
    assert client.patch("/api/learning/level", json={"nivel": "B1"}).status_code == 200
    perfil = client.get("/api/learning/profile").json()
    assert (perfil["nivel"], perfil["level_source"]) == ("B1", "manual")


def test_onboarding_invalid_values_422(client):
    _register(client)
    for payload in (
        {"goal": "xyz"},
        {"familiarity": "fluente"},
        {"provisional_level": "Z9"},
        {"provisional_level": "a1"},
    ):
        assert (
            client.post("/api/learning/onboarding", json=payload).status_code == 422
        ), payload


def test_migration_v5_to_v6_preserves_data_idempotent(tmp_path, monkeypatch):
    path = tmp_path / "v5.db"
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE
                COLLATE NOCASE, nome TEXT NOT NULL, senha_hash TEXT NOT NULL,
                criado_em TEXT NOT NULL);
            CREATE TABLE sessions (token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL
                REFERENCES users(id) ON DELETE CASCADE, criado_em TEXT NOT NULL,
                expira_em TEXT NOT NULL);
            CREATE TABLE user_learning (user_id INTEGER PRIMARY KEY
                REFERENCES users(id) ON DELETE CASCADE, nivel TEXT NOT NULL,
                meta_dia_min INTEGER NOT NULL DEFAULT 15, criado_em TEXT NOT NULL,
                atualizado_em TEXT NOT NULL);
            INSERT INTO users VALUES (1, 'velha@example.com', 'Velha', 'hash',
                '2026-01-01T00:00:00+00:00');
            INSERT INTO user_learning VALUES (1, 'A2', 20,
                '2026-01-01T00:00:00+00:00', '2026-01-02T00:00:00+00:00');
            PRAGMA user_version = 5;
            """
        )
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setenv("DB_PATH", str(path))
    db.init_db()
    db.init_db()  # idempotente na 2a chamada
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_USER_VERSION
        row = conn.execute(
            "SELECT nivel, meta_dia_min, level_source, placement_taken_at"
            " FROM user_learning WHERE user_id = 1"
        ).fetchone()
        # Dado v5 intacto e SEM placement fake: origem NULL.
        assert (row["nivel"], row["meta_dia_min"]) == ("A2", 20)
        assert row["level_source"] is None
        assert row["placement_taken_at"] is None
        cols_prefs = {r[1] for r in conn.execute("PRAGMA table_info(user_prefs)")}
        assert {
            "user_id", "display_name", "goal", "familiarity", "pt_support",
            "tutor_style", "onboarding_done",
        } <= cols_prefs
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    finally:
        conn.close()


# =============================================================================
# Todo 17: `/progresso` — métricas honestas (agregados do `/api/progress`)
#
# Os nomes destes testes casam com `-k "progresso or metricas"`.
# =============================================================================


def _itens_verificados_de(unit_id="A1-U1"):
    """`item_id`s dos passos `verificada` (`s1`/`s2`) da unidade."""
    from app import curriculum

    ids = []
    for passo in curriculum.unit_steps(unit_id):
        if passo["step_id"].rsplit("-", 1)[-1] in ("s1", "s2"):
            ids.extend(i["item_id"] for i in passo["items"])
    return ids


def _responde_todos_verificados(user_id, unit_id="A1-U1", prefixo="v"):
    """Responde corretamente a TODOS os itens `verificada` da unidade."""
    from app import curriculum, scoring

    for idx, item_id in enumerate(_itens_verificados_de(unit_id), start=1):
        item = curriculum.get_item(item_id)
        resposta = (
            item["answer_key"]
            if item["item_type"] == "multiple_choice"
            else " ".join(item["keywords"])
        )
        scoring.record_evidence(
            user_id,
            unit_id,
            item["step_id"],
            item_id,
            resposta,
            "closed_item",
            f"{prefixo}-{idx}",
        )


def test_progresso_metricas_itens_verificados_conta_somente_evidencia_verificada(client):
    """(3b) `frases_revisadas` = ITENS VERIFICADOS: a evidência
    `desconhecida` (o autodeclarado) e a linha legada NAO contam."""
    ana = _register(client)
    # A rota legada grava `evidence_state='desconhecida'` (todo 8).
    client.post("/api/learning/attempts", json={"unit_id": "A1-U1", "status": "completed"})
    p = client.get("/api/progress").json()
    assert p["frases_revisadas"] == 0, "o autodeclarado nao e um item verificado"
    # Uma evidencia `verificada` REAL conta.
    _responde_todos_verificados(ana["id"])
    p = client.get("/api/progress").json()
    assert p["frases_revisadas"] == len(_itens_verificados_de("A1-U1"))
    assert p["frases_revisadas"] > 0


def test_progresso_metricas_unidades_dominadas_agrupadas_por_nivel(client):
    """(3)(3b) `unidades_concluidas` conta SO as unidades DOMINADAS
    (derive) e o total bate com o numero real no banco."""
    ana = _register(client)
    # A linha legada 5/5 NAO e uma unidade dominada.
    db.record_attempt(ana["id"], "A1-U1", 5, 5)
    p = client.get("/api/progress").json()
    assert p["unidades_concluidas"] == 0
    assert p["unidades_por_nivel"] == {}

    # A unidade DOMINADA: todos os passos `verificada` + 2 `praticada`
    # de `s4` em dias distintos (>= 24h).
    from datetime import timedelta

    from app import scoring

    _responde_todos_verificados(ana["id"], "A1-U1", prefixo="dom")
    agora = db._now_arg(None)
    for dias, sub in ((0, "s4-a"), (1, "s4-b")):
        scoring.record_evidence(
            ana["id"], "A1-U1", "A1-U1-s4-i1", "A1-U1-s4-i1",
            "I went to the office yesterday.", "free_production", sub,
            now=agora + timedelta(days=dias),
        )
    p = client.get("/api/progress").json()
    assert p["unidades_concluidas"] == 1
    # Agrupada por nivel: A1 tem 1 unidade dominada.
    assert p["unidades_por_nivel"] == {"A1": 1}
    # O total bate com a soma do agrupamento.
    assert p["unidades_concluidas"] == sum(p["unidades_por_nivel"].values())
    # E bate com o derive real do motor.
    tentativas = [
        dict(r)
        for r in db.get_connection().execute(
            "SELECT * FROM attempts WHERE user_id = ?", (ana["id"],)
        ).fetchall()
    ]
    from app import curriculum

    esperado = sum(
        1
        for u in curriculum.all_units()
        if scoring.unit_mastery(u["id"], tentativas)["status"] == "dominada"
    )
    assert p["unidades_concluidas"] == esperado


def test_progresso_metricas_vocab_dominio_so_conta_o_canal_verificado(client):
    """(4b) `vocab_dominio` conta `repetitions >= 3` EXCLUINDO o canal
    do auto-relato (`review_source='auto'`). O autoteste (`'revisado'`)
    e as legadas (NULL) CONTAM."""
    ana = _register(client)
    # 3 auto-relatos pela ROTA (o `review_source='auto'` e gravado
    # pela rota, todo 11): o contador NAO sobe.
    auto = db.upsert_vocab(ana["id"], "auto_word", "palavra auto")
    for _ in range(3):
        r = client.post(f"/api/vocab/{auto['id']}/review", json={"grade": 5})
        assert r.status_code == 200, r.text
    p = client.get("/api/progress").json()
    assert p["vocab_dominio"] == 0, "o auto-relato nao empurra o contador de dominio"

    # 3 revisoes DIRETAS (sem passar pela rota): o `review_source`
    # fica NULL (a rota e a unica que grava) e a palavra CONTA.
    legado = db.upsert_vocab(ana["id"], "legacy_word", "palavra legada")
    for _ in range(3):
        db.review_vocab(ana["id"], legado["id"], 5)
    p = client.get("/api/progress").json()
    assert p["vocab_dominio"] == 1, "a palavra legada (review_source NULL) conta"

    # O canal do autoteste (`review_source='revisado'`) CONTA.
    conn = db.get_connection()
    with conn:
        conn.execute(
            "UPDATE vocab SET review_source = 'revisado', repetitions = 3"
            " WHERE id = ?", (auto["id"],)
        )
    p = client.get("/api/progress").json()
    assert p["vocab_dominio"] == 2, "o autoteste (revisado) conta"


def test_progresso_metricas_acerto_tem_denominador_e_nao_e_zero(client):
    """(2)(b) A taxa de acerto vem com o DENOMINADOR explicito e e
    `null` (evidencia insuficiente) — NUNCA 0."""
    ana = _register(client)
    p = client.get("/api/progress").json()
    # Sem evidencia: `null`, NUNCA 0.
    assert p["acerto"] is None
    assert p["acerto_n"] == 0
    assert p["acerto_acertos"] == 0

    # Com 1 item avaliado: ainda insuficiente (o minimo e 3).
    _responde_todos_verificados(ana["id"], "A1-U1", prefixo="um")
    p = client.get("/api/progress").json()
    assert p["acerto_n"] >= 1
    if p["acerto_n"] < 3:
        assert p["acerto"] is None, "abaixo de 3 itens o acerto e null, nunca 0"

    # A retencao tambem tem denominador.
    assert p["retencao_7d"] is None
    assert p["retencao_7d_n"] == 0
    assert p["retencao_7d_respondidas"] == 0


def test_progresso_metricas_nivel_mostra_a_origem_e_o_motivo(client):
    """(5) O nivel mostra a ORIGEM da estimativa atual (`source`) e o
    `reason`; com `level_source='manual'` a razao diz que o ajuste e
    manual."""
    ana = _register(client)
    p = client.get("/api/progress").json()
    assert "nivel_source" in p
    assert "nivel_reason" in p
    assert "nivel_support_adjustment" in p
    # `placement_taken_at` e outra coisa: "completou o teste".
    assert "placement_taken_at" in p

    # Um ajuste MANUAL: a origem e `manual` e o motivo diz do ajuste.
    r = client.patch("/api/learning/level", json={"nivel": "A2"})
    assert r.status_code == 200, r.text
    p = client.get("/api/progress").json()
    assert p["nivel"] == "A2"
    assert p["nivel_source"] == "manual"
    assert "manual" in p["nivel_reason"].lower(), p["nivel_reason"]
    # O `placement_taken_at` NAO muda com o ajuste manual (o teste nao
    # foi feito).
    assert p["placement_taken_at"] is None


def test_progresso_metricas_streak_conta_dia_de_estudo(client):
    """(a5)(D1) A sequencia conta DIAS DE ESTUDO (mensagem OU QUALQUER
    sessao de aprendizado em `learning_sessions`) e o total de dias vem
    junto.

    O teste fixa a SEMANTICA REAL do codigo (D1: a documentacao tinha
    que dizer exatamente isto — nenhuma sessao e filtrada por
    `plan_id`)."""
    ana = _register(client)
    p = client.get("/api/progress").json()
    assert p["streak_dias"] == 0
    assert p["dias_estudo"] == 0

    # So uma SESSAO (sem mensagem): ja e um dia de estudo.
    _seed_session(ana["id"])
    p = client.get("/api/progress").json()
    assert p["streak_dias"] == 1
    assert p["dias_estudo"] == 1

    # Uma MENSAGEM no mesmo dia: continua 1 dia (nao 2).
    sess = db.create_session(ana["id"], "Aula 2")
    db.add_message(sess["id"], ana["id"], "user", "I go yesterday", correction=_correction())
    p = client.get("/api/progress").json()
    assert p["streak_dias"] == 1
    assert p["dias_estudo"] == 1


def test_progresso_metricas_docstring_do_streak_diz_a_realidade(client):
    """(D1) A DOCUMENTACAO do `streak`/`dias_estudo` diz EXATAMENTE o
    que o codigo faz.

    O defeito D1: o docstring prometia "sessao de plano iniciada
    (`learning_sessions` com `plan_date`/`plan_id`)" mas o SQL conta
    QUALQUER `learning_sessions` (sem filtro de `plan_id`). A
    documentacao que mente e um defeito de contrato.

    Este teste trava o COMPORTAMENTO (a sessao de conversa conta) e
    exige que a docstring NAO prometa um filtro que o codigo nao
    aplica."""
    import inspect

    from app import db

    doc_streak = inspect.getdoc(db._progress_streak) or ""
    doc_dias = inspect.getdoc(db._progress_dias_de_estudo) or ""
    doc_get = inspect.getdoc(db.get_progress) or ""

    # A docstring NAO pode prometer o filtro de `plan_id`/`plan_date`
    # (o codigo nao aplica nenhum filtro alem do `user_id`).
    for doc, nome in (
        (doc_streak, "_progress_streak"),
        (doc_dias, "_progress_dias_de_estudo"),
        (doc_get, "get_progress"),
    ):
        assert "plan_id" not in doc, (
            f"{nome}: a docstring promete um filtro de `plan_id` que o "
            "codigo NAO aplica (defeito D1)"
        )

    # E o comportamento: uma sessao de CONVERSA (sem `plan_id`) conta.
    ana = _register(client)
    sessao = db.create_session(ana["id"], "Conversa 1")
    linha = db.get_session_full(ana["id"], sessao["id"])
    assert linha is not None
    # A sessao de conversa NAO tem `plan_id` (e a de plano tem).
    assert not linha["plan_id"], "esta sessao de teste deveria ser de conversa"
    p = client.get("/api/progress").json()
    assert p["streak_dias"] == 1, "qualquer sessao de aprendizado conta como dia"
    assert p["dias_estudo"] == 1


def test_progresso_metricas_palavras_a_revisar_e_o_rotulo_do_payload(client):
    """(4) `vocab_due` e o numero de palavras VENCIDAS (o rotulo
    correto e "palavras a revisar", nao "frases")."""
    ana = _register(client)
    # Uma palavra vencida (o `upsert_vocab` ja nasce vencida).
    db.upsert_vocab(ana["id"], "due_word", "palavra vencida")
    p = client.get("/api/progress").json()
    assert p["vocab_due"] == 1
    assert p["vocab_total"] == 1
