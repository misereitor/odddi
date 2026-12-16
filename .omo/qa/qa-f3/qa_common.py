"""Helpers comuns do QA manual do F3 (Plano Estudo Real).

NAO mexe no produto: so executa o roteiro como USUARIO.
"""
import json
import os
import re
import time
import urllib.request
import urllib.error

BASE = os.environ.get("QA_BASE", "http://127.0.0.1:3100")
DB = os.environ.get("QA_DB", "/tmp/opencode/f3qa/app.db")

CONTADORES = {"telas": {}}


def log(msg):
    print(msg, flush=True)


def contar_tela(pagina, nome=None):
    nome = nome or pagina
    CONTADORES["telas"][nome] = CONTADORES["telas"].get(nome, 0) + 1
    return nome


def resumo_telas():
    return json.dumps(CONTADORES["telas"], ensure_ascii=False, sort_keys=True)


# ---------------------------------------------------------------- API crua


class Resp:
    def __init__(self, status, body, headers=None):
        self.status = status
        self.body = body
        self.headers = headers or {}

    @property
    def json(self):
        try:
            return json.loads(self.body)
        except Exception:
            return None

    def __repr__(self):
        return f"<Resp {self.status} {self.body[:200]}>"


def api(path, method="GET", data=None, cookie=None, raw_body=None, headers=None):
    url = BASE + path
    body = None
    hdrs = dict(headers or {})
    if raw_body is not None:
        body = raw_body if isinstance(raw_body, bytes) else raw_body.encode("utf-8")
    elif data is not None:
        body = json.dumps(data).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    if cookie:
        req.add_header("Cookie", cookie)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return Resp(resp.status, resp.read().decode("utf-8", "replace"),
                        dict(resp.headers))
    except urllib.error.HTTPError as exc:
        return Resp(exc.code, exc.read().decode("utf-8", "replace"), dict(exc.headers))


def cookie_from(resp):
    sc = ""
    for k, v in (resp.headers or {}).items():
        if k.lower() == "set-cookie":
            sc = v
            break
    m = re.search(r"([^;]+=[^;]*)", sc)
    return m.group(1) if m else ""


# ---------------------------------------------------------------- DB (leitura)


def db_q(sql, params=()):
    import sqlite3
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def attempts(user_id=1):
    return db_q(
        "SELECT id, unit_id, step_id, kind, item_id, evidence_state, acertos, total,"
        " details_json, session_id, occurrence_id, repair_of, criado_em, submission_id,"
        " stt_proof_id FROM attempts WHERE user_id=? ORDER BY id", (user_id,))


def sessions(user_id=1):
    return db_q(
        "SELECT id, status, unit_id, step_id, plan_date, plan_id, band_evaluated_at,"
        " criado_em FROM learning_sessions WHERE user_id=? ORDER BY id", (user_id,))


def user_learning(user_id=1):
    rows = db_q("SELECT * FROM user_learning WHERE user_id=?", (user_id,))
    return rows[0] if rows else {}


def opportunities(user_id=1):
    return db_q(
        "SELECT id, vocab_id, source, unit_id, review_due_at, status, attempt_id"
        " FROM review_opportunities WHERE user_id=? ORDER BY id", (user_id,))


def vocab_rows(user_id=1):
    return db_q("SELECT id, en, pt, source, unit_id, due_at, state FROM vocab"
                " WHERE user_id=? ORDER BY id", (user_id,))
