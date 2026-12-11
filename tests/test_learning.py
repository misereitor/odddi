"""Testes do Todo 5: persistencia de aprendizado por usuario (TestClient).

Cada teste usa DB temporario via DB_PATH (nunca o volume dados_db).
Identidade trocada via logout/register/login no mesmo client (jar unico).
Todas as queries de dono filtram user_id da sessao; outro usuario -> 404.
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
    return client.post(
        "/api/auth/register", json={"nome": nome, "email": email, "senha": senha}
    )


def _login(client, email, senha="senha-forte-1"):
    return client.post("/api/auth/login", json={"email": email, "senha": senha})


def _logout(client):
    return client.post("/api/auth/logout")


def _query(db_file, sql, params=()):
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _query_one(db_file, sql, params=()):
    rows = _query(db_file, sql, params)
    return rows[0] if rows else None


def _parse(value):
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _now():
    return datetime.now(timezone.utc)


def _create_conv(client, titulo="Aula 1"):
    resp = client.post("/api/conversations", json={"titulo": titulo})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _post_msg(client, conv_id, **payload):
    return client.post(f"/api/conversations/{conv_id}/messages", json=payload)


def _switch_to_b(client):
    _logout(client)
    assert _register(client, email="bia@example.com", nome="Bia").status_code == 201


def test_create_conversation_201(client):
    user = _register(client).json()
    conv = _create_conv(client, "Primeira")
    assert conv["user_id"] == user["id"]
    assert conv["titulo"] == "Primeira"
    assert conv["id"] >= 1
    assert conv["criado_em"]
    assert _parse(conv["atualizado_em"]) >= _parse(conv["criado_em"])


def test_list_conversations_mine_only(client):
    _register(client)
    mine = _create_conv(client, "Da Ana")
    _switch_to_b(client)
    assert client.get("/api/conversations").json() == []
    _create_conv(client, "Da Bia")
    lista_b = client.get("/api/conversations").json()
    assert [c["titulo"] for c in lista_b] == ["Da Bia"]
    assert all(c["id"] != mine["id"] for c in lista_b)
    _logout(client)
    assert _login(client, "ana@example.com").status_code == 200
    lista_a = client.get("/api/conversations").json()
    assert [c["titulo"] for c in lista_a] == ["Da Ana"]


def test_other_user_get_messages_404_and_list_empty(client):
    _register(client)
    conv = _create_conv(client)
    assert _post_msg(client, conv["id"], content_en="Hello").status_code == 201
    _switch_to_b(client)
    resp = client.get(f"/api/conversations/{conv['id']}/messages")
    assert resp.status_code == 404  # nao 403: nao vaza existencia
    assert client.get("/api/conversations").json() == []


def test_post_message_user_only_persists(client, db_file):
    user = _register(client).json()
    conv = _create_conv(client)
    resp = _post_msg(client, conv["id"], content_en="I go yesterday.")
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["assistant_message"] is None
    assert body["correction"] is None
    rows = _query(
        db_file, "SELECT * FROM messages WHERE conversation_id = ?", (conv["id"],)
    )
    assert len(rows) == 1
    assert rows[0]["role"] == "user"
    assert rows[0]["content_en"] == "I go yesterday."
    assert rows[0]["user_id"] == user["id"]
    assert body["user_message"]["id"] == rows[0]["id"]


def test_post_message_with_reply_correction_vocab_persists_linked(client, db_file):
    user = _register(client).json()
    conv = _create_conv(client)
    resp = _post_msg(
        client,
        conv["id"],
        content_en="I go yesterday to school.",
        reply_en="Oh, you went yesterday? Nice!",
        correction={
            "original": "I go yesterday",
            "corrected": "I went yesterday",
            "explanation_pt": "Passado de go e went.",
        },
        new_vocab=[
            {"word": "went", "translation_pt": "foi (passado de ir)", "example_en": "I went home."}
        ],
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["user_message"]["role"] == "user"
    assert body["assistant_message"]["role"] == "assistant"

    msgs = _query(
        db_file, "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id", (conv["id"],)
    )
    assert len(msgs) == 2
    assert all(m["user_id"] == user["id"] for m in msgs)

    corrs = _query(db_file, "SELECT * FROM corrections WHERE user_id = ?", (user["id"],))
    assert len(corrs) == 1
    # Correcao ligada a mensagem do assistente (contrato da tarefa).
    assert corrs[0]["message_id"] == body["assistant_message"]["id"]
    assert corrs[0]["corrected"] == "I went yesterday"
    assert body["correction"]["id"] == corrs[0]["id"]

    vocabs = _query(db_file, "SELECT * FROM vocab_items WHERE user_id = ?", (user["id"],))
    assert len(vocabs) == 1
    assert vocabs[0]["word"] == "went"
    assert vocabs[0]["translation_pt"] == "foi (passado de ir)"
    assert vocabs[0]["example_en"] == "I went home."
    assert vocabs[0]["ease"] == 2.5
    assert vocabs[0]["repetitions"] == 0
    assert vocabs[0]["interval_days"] == 0
    assert _parse(vocabs[0]["due_at"]) <= _now() + timedelta(seconds=5)

    # GET messages traz as correcoes junto.
    lista = client.get(f"/api/conversations/{conv['id']}/messages").json()
    assert [m["role"] for m in lista] == ["user", "assistant"]
    assert lista[0]["corrections"] == []
    assert len(lista[1]["corrections"]) == 1
    assert lista[1]["corrections"][0]["corrected"] == "I went yesterday"


def test_vocab_dedup_same_word_twice_one_row(client, db_file):
    user = _register(client).json()
    conv = _create_conv(client)
    payload = lambda w: {  # noqa: E731
        "content_en": "hi",
        "reply_en": "hello",
        "new_vocab": [{"word": w, "translation_pt": "rio", "example_en": "The river is wide."}],
    }
    assert _post_msg(client, conv["id"], **payload("river")).status_code == 201
    assert _post_msg(client, conv["id"], **payload("River")).status_code == 201
    rows = _query(db_file, "SELECT * FROM vocab_items WHERE user_id = ?", (user["id"],))
    assert len(rows) == 1
    assert rows[0]["word"] == "river"


def test_due_returns_overdue_own_items_only(client, db_file):
    user = _register(client).json()
    conv = _create_conv(client)
    resp = _post_msg(
        client,
        conv["id"],
        content_en="hi",
        reply_en="hello",
        new_vocab=[
            {"word": "apple", "translation_pt": "maca", "example_en": "I eat an apple."},
            {"word": "house", "translation_pt": "casa", "example_en": "The house is big."},
        ],
    )
    assert resp.status_code == 201, resp.text
    # Joga 'house' p/ o futuro direto no DB: nao pode aparecer no due.
    futuro = (_now() + timedelta(days=3)).isoformat()
    conn = sqlite3.connect(str(db_file))
    try:
        conn.execute(
            "UPDATE vocab_items SET due_at = ? WHERE user_id = ? AND word = ?",
            (futuro, user["id"], "house"),
        )
        conn.commit()
    finally:
        conn.close()

    due = client.get("/api/vocab/due").json()
    assert [v["word"] for v in due] == ["apple"]

    _switch_to_b(client)
    assert client.get("/api/vocab/due").json() == []


def test_review_grade3_advances_due_and_repetitions(client):
    _register(client)
    conv = _create_conv(client)
    _post_msg(
        client,
        conv["id"],
        content_en="hi",
        reply_en="hello",
        new_vocab=[{"word": "river", "translation_pt": "rio", "example_en": "A river."}],
    )
    item = client.get("/api/vocab/due").json()[0]
    before = _now()
    resp = client.post(f"/api/vocab/{item['id']}/review", json={"grade": 3})
    assert resp.status_code == 200, resp.text
    reviewed = resp.json()
    assert reviewed["repetitions"] == 1
    assert reviewed["interval_days"] == 1
    assert reviewed["ease"] == pytest.approx(2.6)
    assert _parse(reviewed["due_at"]) > before + timedelta(hours=12)
    assert _parse(reviewed["due_at"]) <= _now() + timedelta(days=2)
    # Nao vencido agora.
    assert client.get("/api/vocab/due").json() == []

    # Segunda revisao acerto: repetitions 1 -> intervalo 6d.
    resp2 = client.post(f"/api/vocab/{item['id']}/review", json={"grade": 3})
    assert resp2.status_code == 200
    assert resp2.json()["repetitions"] == 2
    assert resp2.json()["interval_days"] == 6
    assert _parse(resp2.json()["due_at"]) > _now() + timedelta(days=4)


def test_review_grade0_resets_repetitions(client):
    _register(client)
    conv = _create_conv(client)
    _post_msg(
        client,
        conv["id"],
        content_en="hi",
        reply_en="hello",
        new_vocab=[{"word": "river", "translation_pt": "rio", "example_en": "A river."}],
    )
    item = client.get("/api/vocab/due").json()[0]
    assert client.post(f"/api/vocab/{item['id']}/review", json={"grade": 3}).status_code == 200
    resp = client.post(f"/api/vocab/{item['id']}/review", json={"grade": 0})
    assert resp.status_code == 200, resp.text
    reviewed = resp.json()
    assert reviewed["repetitions"] == 0
    assert reviewed["interval_days"] == 0
    assert _parse(reviewed["due_at"]) <= _now() + timedelta(seconds=5)
    # Re-vencido imediatamente: volta ao due.
    assert [v["id"] for v in client.get("/api/vocab/due").json()] == [item["id"]]


def test_review_other_user_vocab_404(client, db_file):
    _register(client)
    conv = _create_conv(client)
    _post_msg(
        client,
        conv["id"],
        content_en="hi",
        reply_en="hello",
        new_vocab=[{"word": "river", "translation_pt": "rio", "example_en": "A river."}],
    )
    item_id = _query_one(db_file, "SELECT id FROM vocab_items")[0]
    _switch_to_b(client)
    resp = client.post(f"/api/vocab/{item_id}/review", json={"grade": 3})
    assert resp.status_code == 404
    row = _query_one(db_file, "SELECT repetitions, interval_days FROM vocab_items WHERE id = ?", (item_id,))
    assert row["repetitions"] == 0 and row["interval_days"] == 0


def test_review_grade_out_of_range_422(client):
    _register(client)
    conv = _create_conv(client)
    _post_msg(
        client,
        conv["id"],
        content_en="hi",
        reply_en="hello",
        new_vocab=[{"word": "river", "translation_pt": "rio", "example_en": "A river."}],
    )
    item = client.get("/api/vocab/due").json()[0]
    for grade in (9, -1, 4):
        resp = client.post(f"/api/vocab/{item['id']}/review", json={"grade": grade})
        assert resp.status_code == 422, (grade, resp.status_code)


def test_progress_consistent_after_ops(client):
    _register(client)
    conv = _create_conv(client)
    assert client.get("/api/progress").json() == {
        "total_conversations": 1,
        "total_messages": 0,
        "corrections_count": 0,
        "vocab_due": 0,
        "vocab_total": 0,
        "messages_7d": 0,
    }
    _post_msg(client, conv["id"], content_en="Solo user.")
    _post_msg(
        client,
        conv["id"],
        content_en="I go yesterday.",
        reply_en="You went yesterday?",
        correction={
            "original": "I go yesterday",
            "corrected": "I went yesterday",
            "explanation_pt": "Passado de go e went.",
        },
        new_vocab=[{"word": "went", "translation_pt": "foi", "example_en": "I went home."}],
    )
    progress = client.get("/api/progress").json()
    assert progress == {
        "total_conversations": 1,
        "total_messages": 3,
        "corrections_count": 1,
        "vocab_due": 1,
        "vocab_total": 1,
        "messages_7d": 3,
    }

    _switch_to_b(client)
    assert client.get("/api/progress").json() == {
        "total_conversations": 0,
        "total_messages": 0,
        "corrections_count": 0,
        "vocab_due": 0,
        "vocab_total": 0,
        "messages_7d": 0,
    }


def test_unauth_401_on_every_endpoint(client):
    assert client.post("/api/conversations", json={"titulo": "x"}).status_code == 401
    assert client.get("/api/conversations").status_code == 401
    assert client.get("/api/conversations/1/messages").status_code == 401
    assert client.post("/api/conversations/1/messages", json={"content_en": "hi"}).status_code == 401
    assert client.get("/api/vocab/due").status_code == 401
    assert client.post("/api/vocab/1/review", json={"grade": 3}).status_code == 401
    assert client.get("/api/progress").status_code == 401


def test_injection_titulo_stored_harmless(client, db_file):
    user = _register(client).json()
    titulo = "'); DROP TABLE users;--"
    conv = _create_conv(client, titulo)
    assert conv["titulo"] == titulo
    row = _query_one(db_file, "SELECT titulo FROM conversations WHERE id = ?", (conv["id"],))
    assert row["titulo"] == titulo
    # users intacta: a conta continua valida e consultavel.
    assert _query_one(db_file, "SELECT COUNT(*) AS n FROM users")["n"] == 1
    assert _query_one(db_file, "SELECT email FROM users WHERE id = ?", (user["id"],))["email"] == "ana@example.com"
    assert client.get("/api/auth/me").status_code == 200


def test_empty_content_en_422(client):
    _register(client)
    conv = _create_conv(client)
    for content in ("", "   "):
        resp = _post_msg(client, conv["id"], content_en=content)
        assert resp.status_code == 422, (content, resp.status_code)


def test_post_message_to_other_users_conversation_404_no_rows(client, db_file):
    _register(client)
    conv = _create_conv(client)
    _switch_to_b(client)
    resp = _post_msg(client, conv["id"], content_en="intruso", reply_en="oi")
    assert resp.status_code == 404
    assert _query(db_file, "SELECT * FROM messages") == []


def test_relogin_persists_data(client):
    _register(client)
    conv = _create_conv(client, "Persiste")
    _post_msg(client, conv["id"], content_en="Hello.")
    _logout(client)
    assert client.get("/api/conversations").status_code == 401
    assert _login(client, "ana@example.com").status_code == 200
    lista = client.get("/api/conversations").json()
    assert [c["titulo"] for c in lista] == ["Persiste"]
    msgs = client.get(f"/api/conversations/{conv['id']}/messages").json()
    assert [m["content_en"] for m in msgs] == ["Hello."]


def test_init_db_idempotent_preserves_users_and_bumps_version(client, db_file):
    _register(client)
    db.init_db()
    db.init_db()
    assert client.get("/api/auth/me").status_code == 200
    assert _query_one(db_file, "SELECT COUNT(*) AS n FROM users")["n"] == 1
    conn = sqlite3.connect(str(db_file))
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()
    assert version == 2
