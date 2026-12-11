"""Banco local: SQLite via sqlite3 da stdlib.

Escolha registrada (Todo 3): sqlite3 stdlib em vez de SQLAlchemy — nao
infla a imagem com ORM/dependencias e basta p/ SQLite em arquivo unico
na LAN. Todo 5 estende este modulo com as tabelas de aprendizado;
migrations futuras via PRAGMA user_version (hoje version=1).

Path vem da env DB_PATH (default /data/db/app.db, volume dados_db do
compose montado em /data/db). Todas as queries sao parametrizadas —
nenhum SQL montado por string com entrada do usuario.

Padrao de isolamento (Todo 5 aplica): toda query de tabela com dono
deve filtrar por user_id obtido da sessao (get_current_user em
app/auth.py), nunca de payload do cliente.
"""

import os
import sqlite3
from datetime import datetime, timezone

SCHEMA_USER_VERSION = 1


def db_path() -> str:
    return os.environ.get("DB_PATH", "/data/db/app.db")


def get_connection() -> sqlite3.Connection:
    path = db_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_expired(expira_em: str) -> bool:
    try:
        exp = datetime.fromisoformat(expira_em)
    except (TypeError, ValueError):
        return True
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    return exp <= datetime.now(timezone.utc)


def init_db() -> None:
    with get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                nome TEXT NOT NULL,
                senha_hash TEXT NOT NULL,
                criado_em TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                criado_em TEXT NOT NULL,
                expira_em TEXT NOT NULL
            )
            """
        )
        conn.execute(f"PRAGMA user_version = {SCHEMA_USER_VERSION}")


def count_users() -> int:
    with get_connection() as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()
        return int(row["n"])


def get_user_by_email(email: str):
    with get_connection() as conn:
        return conn.execute(
            "SELECT id, email, nome, senha_hash, criado_em FROM users WHERE email = ?",
            (email,),
        ).fetchone()


def get_user_by_id(user_id: int):
    with get_connection() as conn:
        return conn.execute(
            "SELECT id, email, nome, senha_hash, criado_em FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()


def create_user(nome: str, email: str, senha_hash: str) -> int:
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO users (email, nome, senha_hash, criado_em) VALUES (?, ?, ?, ?)",
            (email, nome, senha_hash, utcnow_iso()),
        )
        return int(cur.lastrowid)


def create_session(token_hash: str, user_id: int, expira_em: str) -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, criado_em, expira_em)"
            " VALUES (?, ?, ?, ?)",
            (token_hash, user_id, utcnow_iso(), expira_em),
        )


def get_session(token_hash: str):
    with get_connection() as conn:
        return conn.execute(
            "SELECT token_hash, user_id, criado_em, expira_em FROM sessions"
            " WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()


def delete_session(token_hash: str) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


def delete_expired_sessions(now_iso: str) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM sessions WHERE expira_em <= ?", (now_iso,))
