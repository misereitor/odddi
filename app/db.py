"""Banco local: SQLite via sqlite3 da stdlib.

Escolha registrada (Todo 3): sqlite3 stdlib em vez de SQLAlchemy — nao
infla a imagem com ORM/dependencias e basta p/ SQLite em arquivo unico
na LAN. Todo 5 estende este modulo com as tabelas de aprendizado
(conversations/messages/corrections/vocab_items, schema v2 + helpers
CRUD sempre filtrados por user_id); migrations futuras via
PRAGMA user_version (hoje version=2; v1 = users/sessions do Todo 3).

Path vem da env DB_PATH (default /data/db/app.db, volume dados_db do
compose montado em /data/db). Todas as queries sao parametrizadas —
nenhum SQL montado por string com entrada do usuario.

Padrao de isolamento (Todo 5 aplica): toda query de tabela com dono
deve filtrar por user_id obtido da sessao (get_current_user em
app/auth.py), nunca de payload do cliente.
"""

import os
import sqlite3
from datetime import datetime, timedelta, timezone

SCHEMA_USER_VERSION = 2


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


def _parse_iso(value) -> datetime:
    """ISO str/datetime -> datetime aware UTC (naive assume UTC)."""
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _now_arg(now=None) -> datetime:
    return _parse_iso(now) if now is not None else datetime.now(timezone.utc)


def init_db() -> None:
    """Migracao versionada idempotente (user_version 1 -> 2, Todo 5).

    CREATE TABLE/INDEX IF NOT EXISTS em todas as versoes: banco v1 so
    ganha as tabelas novas; users/sessions (Todo 3) ficam intocados.
    Sem framework de migracao, so sqlite3 stdlib.
    """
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
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                titulo TEXT,
                criado_em TEXT NOT NULL,
                atualizado_em TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY,
                conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content_en TEXT NOT NULL,
                criado_em TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS corrections (
                id INTEGER PRIMARY KEY,
                message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                original TEXT,
                corrected TEXT,
                explanation_pt TEXT,
                criado_em TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS vocab_items (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                word TEXT NOT NULL COLLATE NOCASE,
                translation_pt TEXT,
                example_en TEXT,
                ease REAL NOT NULL DEFAULT 2.5,
                interval_days INTEGER NOT NULL DEFAULT 0,
                repetitions INTEGER NOT NULL DEFAULT 0,
                due_at TEXT NOT NULL,
                criado_em TEXT NOT NULL,
                UNIQUE (user_id, word)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_conversations_user_atualizado"
            " ON conversations (user_id, atualizado_em DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_user_conversation"
            " ON messages (user_id, conversation_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_conversation"
            " ON messages (conversation_id, id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_corrections_user_message"
            " ON corrections (user_id, message_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_vocab_user_due"
            " ON vocab_items (user_id, due_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_vocab_due ON vocab_items (due_at)"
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


# ---------------------------------------------------------------------------
# Todo 5: aprendizado por usuario. TODA query filtra user_id (obtido da
# sessao em app/auth.py via get_current_user, nunca do payload).
# Anti-enumeracao: o router traduz LookupError/None aqui em 404, nunca
# 403, p/ nao vazar a existencia de conversa/vocab de outro usuario.
# ---------------------------------------------------------------------------


def create_conversation(user_id: int, titulo=None):
    now = utcnow_iso()
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO conversations (user_id, titulo, criado_em, atualizado_em)"
            " VALUES (?, ?, ?, ?)",
            (user_id, titulo, now, now),
        )
        return conn.execute(
            "SELECT id, user_id, titulo, criado_em, atualizado_em"
            " FROM conversations WHERE id = ?",
            (cur.lastrowid,),
        ).fetchone()


def list_conversations(user_id: int):
    with get_connection() as conn:
        return conn.execute(
            "SELECT id, user_id, titulo, criado_em, atualizado_em"
            " FROM conversations WHERE user_id = ?"
            " ORDER BY atualizado_em DESC, id DESC",
            (user_id,),
        ).fetchall()


def get_conversation(user_id: int, conversation_id: int):
    """Linha da conversa se ela e do user; None caso contrario (404 no router)."""
    with get_connection() as conn:
        return conn.execute(
            "SELECT id, user_id, titulo, criado_em, atualizado_em"
            " FROM conversations WHERE id = ? AND user_id = ?",
            (conversation_id, user_id),
        ).fetchone()


def _owned_conversation(conn, user_id: int, conversation_id: int):
    row = conn.execute(
        "SELECT id FROM conversations WHERE id = ? AND user_id = ?",
        (conversation_id, user_id),
    ).fetchone()
    if row is None:
        raise LookupError("conversa nao encontrada para este usuario")
    return row


def _add_message_in_conn(conn, user_id, conversation_id, role, content_en, now):
    cur = conn.execute(
        "INSERT INTO messages (conversation_id, user_id, role, content_en, criado_em)"
        " VALUES (?, ?, ?, ?, ?)",
        (conversation_id, user_id, role, content_en, now),
    )
    conn.execute(
        "UPDATE conversations SET atualizado_em = ? WHERE id = ? AND user_id = ?",
        (now, conversation_id, user_id),
    )
    return conn.execute(
        "SELECT id, conversation_id, user_id, role, content_en, criado_em"
        " FROM messages WHERE id = ?",
        (cur.lastrowid,),
    ).fetchone()


def add_message(user_id: int, conversation_id: int, role: str, content_en: str):
    """Insere mensagem (e toca atualizado_em). LookupError se conv nao e do user."""
    with get_connection() as conn:
        _owned_conversation(conn, user_id, conversation_id)
        return _add_message_in_conn(
            conn, user_id, conversation_id, role, content_en, utcnow_iso()
        )


def list_messages(user_id: int, conversation_id: int):
    """Mensagens em ordem cronologica. LookupError se conv nao e do user."""
    with get_connection() as conn:
        _owned_conversation(conn, user_id, conversation_id)
        return conn.execute(
            "SELECT id, conversation_id, user_id, role, content_en, criado_em"
            " FROM messages WHERE conversation_id = ? AND user_id = ?"
            " ORDER BY id ASC",
            (conversation_id, user_id),
        ).fetchall()


def list_corrections_for_messages(user_id: int, message_ids):
    """Correcoes do user p/ os message_ids dados (dict message_id -> [rows])."""
    grouped = {mid: [] for mid in message_ids}
    if not message_ids:
        return grouped
    placeholders = ", ".join("?" for _ in message_ids)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, message_id, user_id, original, corrected, explanation_pt,"
            f" criado_em FROM corrections WHERE user_id = ? AND message_id IN ({placeholders})"
            " ORDER BY id ASC",
            (user_id, *message_ids),
        ).fetchall()
    for row in rows:
        grouped.setdefault(row["message_id"], []).append(row)
    return grouped


def _add_correction_in_conn(conn, user_id, message_id, original, corrected, explanation_pt, now):
    cur = conn.execute(
        "INSERT INTO corrections (message_id, user_id, original, corrected,"
        " explanation_pt, criado_em) VALUES (?, ?, ?, ?, ?, ?)",
        (message_id, user_id, original, corrected, explanation_pt, now),
    )
    return conn.execute(
        "SELECT id, message_id, user_id, original, corrected, explanation_pt,"
        " criado_em FROM corrections WHERE id = ?",
        (cur.lastrowid,),
    ).fetchone()


def add_correction(user_id: int, message_id: int, original, corrected, explanation_pt):
    """Insere correcao se a mensagem e do user. LookupError caso contrario."""
    with get_connection() as conn:
        msg = conn.execute(
            "SELECT id FROM messages WHERE id = ? AND user_id = ?",
            (message_id, user_id),
        ).fetchone()
        if msg is None:
            raise LookupError("mensagem nao encontrada para este usuario")
        return _add_correction_in_conn(
            conn, user_id, message_id, original, corrected, explanation_pt, utcnow_iso()
        )


def _normalize_word(word: str) -> str:
    normalized = (word or "").strip().lower()
    if not normalized:
        raise ValueError("palavra vazia")
    return normalized


def _upsert_vocab_in_conn(conn, user_id, word, translation_pt, example_en, now):
    # Dedup por (user_id, word normalizada minusculas); duplicado atualiza
    # traducao/exemplo mas NAO reseta o estado SRS (ease/intervalo/reps/due).
    normalized = _normalize_word(word)
    conn.execute(
        "INSERT INTO vocab_items (user_id, word, translation_pt, example_en,"
        " ease, interval_days, repetitions, due_at, criado_em)"
        " VALUES (?, ?, ?, ?, 2.5, 0, 0, ?, ?)"
        " ON CONFLICT (user_id, word) DO UPDATE SET"
        " translation_pt = excluded.translation_pt,"
        " example_en = excluded.example_en",
        (user_id, normalized, translation_pt, example_en, now, now),
    )
    return conn.execute(
        "SELECT id, user_id, word, translation_pt, example_en, ease,"
        " interval_days, repetitions, due_at, criado_em FROM vocab_items"
        " WHERE user_id = ? AND word = ?",
        (user_id, normalized),
    ).fetchone()


def upsert_vocab(user_id: int, word: str, translation_pt=None, example_en=None, now=None):
    """Cria vocab novo (due_at=now, vencido ja) ou atualiza duplicado."""
    now_iso = _now_arg(now).isoformat() if now is not None else utcnow_iso()
    with get_connection() as conn:
        return _upsert_vocab_in_conn(
            conn, user_id, word, translation_pt, example_en, now_iso
        )


def get_due_vocab(user_id: int, limit: int = 20, now=None):
    now_iso = _now_arg(now).isoformat() if now is not None else utcnow_iso()
    with get_connection() as conn:
        return conn.execute(
            "SELECT id, user_id, word, translation_pt, example_en, ease,"
            " interval_days, repetitions, due_at, criado_em FROM vocab_items"
            " WHERE user_id = ? AND due_at <= ? ORDER BY due_at ASC, id ASC LIMIT ?",
            (user_id, now_iso, int(limit)),
        ).fetchall()


def review_vocab(user_id: int, vocab_id: int, grade: int, now=None):
    """SM-2 simplificado (grade 0..3); None se o item nao e do user.

    - grade < 2 (erro): repetitions=0, interval_days=0, due_at=now
      (re-vencimento imediato p/ relearn hoje), ease inalterado.
    - grade >= 2 (acerto): interval = 1 se repetitions==0, 6 se
      repetitions==1, senao round(interval_days * ease); repetitions+=1;
      ease += 0.1 (grade 3) ou -0.2 (grade 2), clamp minimo 1.3;
      due_at = now + interval_days.
    """
    if not isinstance(grade, int) or isinstance(grade, bool) or not 0 <= grade <= 3:
        raise ValueError("grade deve ser inteiro entre 0 e 3")
    now_dt = _now_arg(now)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, user_id, word, translation_pt, example_en, ease,"
            " interval_days, repetitions, due_at, criado_em FROM vocab_items"
            " WHERE id = ? AND user_id = ?",
            (vocab_id, user_id),
        ).fetchone()
        if row is None:
            return None
        if grade < 2:
            repetitions = 0
            interval_days = 0
            ease = float(row["ease"])
            due_at = now_dt
        else:
            repetitions = int(row["repetitions"])
            ease_old = float(row["ease"])
            if repetitions == 0:
                interval_days = 1
            elif repetitions == 1:
                interval_days = 6
            else:
                interval_days = round(int(row["interval_days"]) * ease_old)
            repetitions += 1
            ease = max(1.3, ease_old + (0.1 if grade == 3 else -0.2))
            due_at = now_dt + timedelta(days=interval_days)
        conn.execute(
            "UPDATE vocab_items SET ease = ?, interval_days = ?, repetitions = ?,"
            " due_at = ? WHERE id = ? AND user_id = ?",
            (ease, int(interval_days), int(repetitions), due_at.isoformat(), vocab_id, user_id),
        )
        return conn.execute(
            "SELECT id, user_id, word, translation_pt, example_en, ease,"
            " interval_days, repetitions, due_at, criado_em FROM vocab_items"
            " WHERE id = ? AND user_id = ?",
            (vocab_id, user_id),
        ).fetchone()


def get_progress(user_id: int, now=None) -> dict:
    now_dt = _now_arg(now)
    now_iso = now_dt.isoformat()
    since_7d = (now_dt - timedelta(days=7)).isoformat()
    with get_connection() as conn:

        def _count(sql, params):
            return int(conn.execute(sql, params).fetchone()["n"])

        return {
            "total_conversations": _count(
                "SELECT COUNT(*) AS n FROM conversations WHERE user_id = ?", (user_id,)
            ),
            "total_messages": _count(
                "SELECT COUNT(*) AS n FROM messages WHERE user_id = ?", (user_id,)
            ),
            "corrections_count": _count(
                "SELECT COUNT(*) AS n FROM corrections WHERE user_id = ?", (user_id,)
            ),
            "vocab_due": _count(
                "SELECT COUNT(*) AS n FROM vocab_items"
                " WHERE user_id = ? AND due_at <= ?",
                (user_id, now_iso),
            ),
            "vocab_total": _count(
                "SELECT COUNT(*) AS n FROM vocab_items WHERE user_id = ?", (user_id,)
            ),
            "messages_7d": _count(
                "SELECT COUNT(*) AS n FROM messages WHERE user_id = ? AND criado_em >= ?",
                (user_id, since_7d),
            ),
        }


def persist_message_exchange(
    user_id: int,
    conversation_id: int,
    content_en: str,
    reply_en=None,
    correction=None,
    new_vocab=None,
) -> dict:
    """TODO 4 hook (payload-driven, sem LLM): persiste na MESMA transacao
    a mensagem do aluno e, se reply_en presente, a do assistente; a
    correcao (se presente) e ligada a mensagem do assistente (ou a do
    aluno quando nao ha reply); new_vocab vira vocab_items via upsert.
    LookupError se a conversa nao e do user (router traduz em 404).
    correction: dict {original, corrected, explanation_pt} ou None.
    new_vocab: lista de dicts {word, translation_pt, example_en}.
    """
    now = utcnow_iso()
    with get_connection() as conn:
        _owned_conversation(conn, user_id, conversation_id)
        user_message = _add_message_in_conn(
            conn, user_id, conversation_id, "user", content_en, now
        )
        assistant_message = None
        if reply_en:
            assistant_message = _add_message_in_conn(
                conn, user_id, conversation_id, "assistant", reply_en, now
            )
        correction_row = None
        if correction:
            target_id = (
                assistant_message["id"] if assistant_message else user_message["id"]
            )
            correction_row = _add_correction_in_conn(
                conn,
                user_id,
                target_id,
                correction.get("original"),
                correction.get("corrected"),
                correction.get("explanation_pt"),
                now,
            )
        vocab_rows = []
        for item in new_vocab or []:
            vocab_rows.append(
                _upsert_vocab_in_conn(
                    conn,
                    user_id,
                    item.get("word"),
                    item.get("translation_pt"),
                    item.get("example_en"),
                    now,
                )
            )
        return {
            "user_message": user_message,
            "assistant_message": assistant_message,
            "correction": correction_row,
            "vocab_items": vocab_rows,
        }
