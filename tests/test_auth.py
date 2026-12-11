"""Testes do Todo 3: auth local + sessoes isoladas (TestClient).

Cada teste usa um DB temporario via DB_PATH (fixture monkeypatch) e
reseta o rate-limit em memoria via auth.reset_rate_limits().
"""

import hashlib
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Garante import de `app` tanto no host (raiz do worktree) quanto no
# container (WORKDIR /app, pytest binario nao expoe o cwd no sys.path).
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


def _set_cookie_header(resp) -> str:
    return resp.headers.get("set-cookie", "")


def _register(client, email="ana@example.com", senha="senha-forte-1", nome="Ana"):
    return client.post(
        "/api/auth/register", json={"nome": nome, "email": email, "senha": senha}
    )


def test_register_creates_user_and_cookie(client):
    resp = _register(client)
    assert resp.status_code == 201
    body = resp.json()
    assert body["email"] == "ana@example.com"
    assert body["nome"] == "Ana"
    assert body["id"] >= 1
    assert "senha" not in body
    set_cookie = _set_cookie_header(resp)
    assert "session=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie
    assert client.cookies.get("session")


def test_me_without_cookie_401(client):
    assert client.get("/api/auth/me").status_code == 401


def test_me_with_cookie_returns_user(client):
    _register(client)
    resp = client.get("/api/auth/me")
    assert resp.status_code == 200
    assert resp.json()["email"] == "ana@example.com"


def test_login_wrong_password_401_generic(client):
    _register(client)
    client.post("/api/auth/logout")
    resp = client.post(
        "/api/auth/login",
        json={"email": "ana@example.com", "senha": "senha-errada-1"},
    )
    assert resp.status_code == 401
    detail_wrong_pw = resp.json()["detail"]


def test_login_wrong_email_401_same_message(client):
    _register(client)
    client.post("/api/auth/logout")
    r1 = client.post(
        "/api/auth/login",
        json={"email": "ana@example.com", "senha": "senha-errada-1"},
    )
    r2 = client.post(
        "/api/auth/login",
        json={"email": "ninguem@example.com", "senha": "senha-errada-1"},
    )
    assert r1.status_code == 401
    assert r2.status_code == 401
    # Generico: nunca revelar qual dos dois falhou.
    assert r1.json()["detail"] == r2.json()["detail"]


def test_login_unknown_email_still_verifies_password_once(client, monkeypatch):
    # Regressao timing: email inexistente roda 1 verify (dummy) = senha errada.
    _register(client)
    client.post("/api/auth/logout")
    calls = []
    original = auth.verify_password

    def spy(senha, stored):
        calls.append(stored)
        return original(senha, stored)

    monkeypatch.setattr(auth, "verify_password", spy)
    resp = client.post(
        "/api/auth/login",
        json={"email": "fantasma@example.com", "senha": "qualquer-senha"},
    )
    assert resp.status_code == 401
    assert len(calls) == 1
    assert calls[0] == auth._DUMMY_PASSWORD_HASH


def test_login_success(client):
    _register(client)
    client.post("/api/auth/logout")
    resp = client.post(
        "/api/auth/login",
        json={"email": "ana@example.com", "senha": "senha-forte-1"},
    )
    assert resp.status_code == 200
    assert resp.json()["email"] == "ana@example.com"
    assert client.get("/api/auth/me").status_code == 200


def test_logout_invalidates_session_server_side(client, db_file):
    _register(client)
    token_hash_before = hashlib.sha256(
        client.cookies.get("session").encode()
    ).hexdigest()
    conn = sqlite3.connect(str(db_file))
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE token_hash = ?",
            (token_hash_before,),
        ).fetchone()
        assert row[0] == 1
    finally:
        conn.close()

    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").status_code == 401

    conn = sqlite3.connect(str(db_file))
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE token_hash = ?",
            (token_hash_before,),
        ).fetchone()
        assert row[0] == 0  # linha apagada no servidor, nao so o cookie
    finally:
        conn.close()


def test_duplicate_email_409(client):
    assert _register(client).status_code == 201
    assert _register(client).status_code == 409
    # COLLATE NOCASE: duplicado com caixa diferente tambem e 409.
    assert _register(client, email="ANA@example.com").status_code == 409


def test_rate_limit_11th_wrong_login_429(client):
    _register(client)
    client.post("/api/auth/logout")
    for i in range(10):
        resp = client.post(
            "/api/auth/login",
            json={"email": "ana@example.com", "senha": "senha-errada-1"},
        )
        assert resp.status_code == 401, f"tentativa {i + 1}: {resp.status_code}"
    resp = client.post(
        "/api/auth/login",
        json={"email": "ana@example.com", "senha": "senha-errada-1"},
    )
    assert resp.status_code == 429


def test_allow_registration_zero_with_existing_user_403(client, monkeypatch):
    assert _register(client).status_code == 201
    monkeypatch.setenv("ALLOW_REGISTRATION", "0")
    resp = _register(client, email="bia@example.com")
    assert resp.status_code == 403
    # Todo 10: fechar registro NAO bloqueia login de usuario existente.
    client.post("/api/auth/logout")
    login = client.post(
        "/api/auth/login",
        json={"email": "ana@example.com", "senha": "senha-forte-1"},
    )
    assert login.status_code == 200, login.text
    assert login.json()["email"] == "ana@example.com"
    assert client.get("/api/auth/me").status_code == 200


def test_allow_registration_zero_bootstrap_allowed(client, monkeypatch):
    # users == 0: bootstrap permitido mesmo com ALLOW_REGISTRATION=0.
    monkeypatch.setenv("ALLOW_REGISTRATION", "0")
    assert _register(client).status_code == 201


def test_tampered_token_401(client):
    _register(client)
    token = client.cookies.get("session")
    tampered = ("A" if token[0] != "A" else "B") + token[1:]
    assert tampered != token
    # httpx 0.28: cookies.set SEM domain cria uma SEGUNDA cookie (domain="")
    # ao lado da original (domain do TestClient — "testserver.local" no
    # starlette 1.x do container, "testserver" no host); o header Cookie sai
    # duplicado e o servidor usa a valida -> 200 espurio (provado no
    # container do Todo 11: jar com 2 cookies "session"). Reaproveitar o
    # domain da cookie existente faz o set SUBSTITUIR a mesma cookie.
    existing = [ck for ck in client.cookies.jar if ck.name == "session"]
    domain = existing[0].domain if existing else "testserver"
    client.cookies.set("session", tampered, domain=domain)
    assert client.cookies.get("session") == tampered
    assert client.get("/api/auth/me").status_code == 401


def test_expired_session_401_and_row_deleted(client, db_file):
    _register(client)
    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    conn = sqlite3.connect(str(db_file))
    try:
        conn.execute("UPDATE sessions SET expira_em = ?", (past,))
        conn.commit()
    finally:
        conn.close()
    assert client.get("/api/auth/me").status_code == 401
    conn = sqlite3.connect(str(db_file))
    try:
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    finally:
        conn.close()


def test_raw_token_not_in_db_only_hash(client, db_file):
    _register(client)
    token = client.cookies.get("session")
    expected_hash = hashlib.sha256(token.encode()).hexdigest()
    conn = sqlite3.connect(str(db_file))
    try:
        rows = conn.execute("SELECT token_hash FROM sessions").fetchall()
    finally:
        conn.close()
    assert [r[0] for r in rows] == [expected_hash]
    assert token not in [r[0] for r in rows]
    assert token.encode() not in db_file.read_bytes()


def test_password_stored_hashed_not_plaintext(client, db_file):
    _register(client, senha="senha-super-secreta")
    conn = sqlite3.connect(str(db_file))
    try:
        stored = conn.execute("SELECT senha_hash FROM users").fetchone()[0]
    finally:
        conn.close()
    assert "senha-super-secreta" not in stored
    assert stored.startswith("pbkdf2_sha256$600000$")


def test_validation_422(client):
    # senha < 8 chars
    resp = client.post(
        "/api/auth/register",
        json={"nome": "Ana", "email": "ana@example.com", "senha": "curta"},
    )
    assert resp.status_code == 422
    # email sem @
    resp = client.post(
        "/api/auth/register",
        json={"nome": "Ana", "email": "ana-sem-arroba", "senha": "senha-forte-1"},
    )
    assert resp.status_code == 422


def test_sql_injection_email_no_500_no_leak(client):
    _register(client)
    client.post("/api/auth/logout")
    for email in ["' OR '1'='1", "ana@example.com' OR '1'='1' --", '" OR 1=1 --@x.com']:
        resp = client.post(
            "/api/auth/login",
            json={"email": email, "senha": "qualquer-senha"},
        )
        assert resp.status_code in (400, 401, 422), (email, resp.status_code)
        assert "ana@example.com" not in resp.text
    # Register com email em formato de injecao: parametrizado, sem 500.
    resp = client.post(
        "/api/auth/register",
        json={
            "nome": "Eve",
            "email": "eve'OR'1'='1@example.com",
            "senha": "senha-forte-1",
        },
    )
    assert resp.status_code in (201, 400, 422)
    assert client.get("/health").status_code == 200
