"""Manual-QA do todo 9 (`GET /api/learning/level/insights`) — DE VERDADE.

Roda contra um DB TEMPORÁRIO (nunca o banco de produção) e prova, no
BANCO (por SELECT/PRAGMA próprios — nunca pelo texto da resposta):

(a) aluno com faixa A1 e histórico → 200 com nível, razão e histórico;
(b) aluno SEM faixa avaliada → 200 com `reason` explicando (a faixa ainda
    não foi reavaliada);
(c) a rota NÃO ESCREVE: contagens/linhas do banco idênticas antes e
    depois de N chamadas (contagem por PRAGMA/SELECT próprio);
(d) a PRECEDÊNCIA: `level_source='manual'` → a rota mostra que o motor
    adaptativo está pausado (e o `reason` diz isso), sem reavaliar;
(e) `malformed_input`: sem sessão → 401/403 (nunca 500); cookie
    inválido → 401;
(f) `stale_state`: 2 chamadas idênticas; mudar `user_learning.nivel`
    muda a resposta;
(g) `misleading_success_output`: a faixa mostrada bate com o
    `user_learning.nivel` lido direto no banco (SELECT próprio) — o
    texto da resposta não é a prova;
(h) `dirty_worktree`: a rota funciona com o currículo real (34 unidades)
    e não depende de nenhum arquivo alterado;
(i) `flaky_tests`: 2 execuções do pytest do todo 9.

Uso: python3 .omo/evidence/plano-estudo-real/qa_task9.py
"""

import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(RAIZ))

TMP = tempfile.mkdtemp(prefix="qa-task9-")
os.environ["DB_PATH"] = os.path.join(TMP, "qa.db")
os.environ["ALLOW_REGISTRATION"] = "1"
os.environ["LLM_WARMUP"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from app import auth, curriculum, db, level, scoring  # noqa: E402
from app.main import app  # noqa: E402

T0 = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
DIA = timedelta(days=1)
FALHAS = []


def iso(m):
    return m.isoformat()


def check(rotulo, condicao, detalhe=""):
    marca = "OK  " if condicao else "FALHA"
    print(f"[{marca}] {rotulo}" + (f" — {detalhe}" if detalhe else ""))
    if not condicao:
        FALHAS.append(rotulo)
    return condicao


# ---------------------------------------------------------------------------
# Helpers de seed (plantados pela fixture; o produtor real é o todo 7/8)
# ---------------------------------------------------------------------------


def perfil(user_id, nivel="A1", level_source="placement", support="scaffold_medio"):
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
                    iso(T0),
                    iso(T0),
                    level_source,
                    iso(T0),
                    support,
                ),
            )
    finally:
        conn.close()


def sessao(user_id, quando, status="encerrada", unit_id="A1-U1"):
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
                    iso(quando),
                    iso(quando),
                    status,
                    unit_id,
                    quando.date().isoformat(),
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def evidencia(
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
    if evidence_state == "verificada":
        acertos, total = (1 if score >= scoring.STEP_COMPLETE_MIN_SCORE else 0), 1
    else:
        acertos, total = 0, 0
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " evidence_state, step_id, kind, item_id, details_json, submitted_at,"
                " session_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(user_id),
                    unit_id,
                    acertos,
                    total,
                    iso(quando),
                    evidence_state,
                    step_id or f"{unit_id}-s1",
                    kind,
                    item_id,
                    json.dumps({"score": score}),
                    iso(quando),
                    int(session_id),
                ),
            )
    finally:
        conn.close()


def bateria(user_id, session_id, unit_id, quando, n=3):
    for i in range(n):
        evidencia(
            user_id,
            session_id,
            unit_id,
            f"{unit_id}-s1-i{i + 1}",
            1.0,
            quando + timedelta(minutes=i),
            step_id=f"{unit_id}-s1",
        )


def sondagem(user_id, session_id, unit_id="A2-U1", score=1.0, quando=None):
    evidencia(
        user_id,
        session_id,
        unit_id,
        f"{unit_id}-s1-i1",
        score,
        quando or T0,
        step_id=f"{unit_id}-s1",
        kind="sondagem",
    )


def retencao_alta(user_id, n=4, prefixo="v"):
    base = T0 - timedelta(hours=1)
    for i in range(n):
        conn = db.get_connection()
        try:
            with conn:
                cur = conn.execute(
                    "INSERT INTO vocab (user_id, en, pt, example_en, ease, repetitions,"
                    " interval_days, due_at, created_at, source, first_seen_at, unit_id)"
                    " VALUES (?, ?, ?, ?, 2.5, 0, 0, ?, ?, 'curated', ?, ?)",
                    (
                        int(user_id),
                        f"{prefixo}{i}",
                        f"palavra {i}",
                        "ex",
                        iso(base),
                        iso(T0),
                        iso(T0),
                        "A1-U1",
                    ),
                )
                vocab_id = int(cur.lastrowid)
                attempt_id = None
                if i < n:
                    cur2 = conn.execute(
                        "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                        " evidence_state, step_id, kind, item_id, details_json, submitted_at)"
                        " VALUES (?, 'A1-U1', 1, 1, ?, 'verificada', 'srs',"
                        " 'srs_closed_item', NULL, ?, ?)",
                        (
                            int(user_id),
                            iso(base),
                            json.dumps({"score": 1.0}),
                            iso(base),
                        ),
                    )
                    attempt_id = int(cur2.lastrowid)
                conn.execute(
                    "INSERT INTO review_opportunities (user_id, vocab_id, source, unit_id,"
                    " review_due_at, status, created_at, ease, repetitions, interval_days,"
                    " attempt_id, responded_at)"
                    " VALUES (?, ?, 'curated', 'A1-U1', ?, 'respondida', ?, 2.5, 0, 0, ?, ?)",
                    (
                        int(user_id),
                        vocab_id,
                        iso(base - timedelta(hours=i)),
                        iso(T0),
                        attempt_id,
                        iso(T0),
                    ),
                )
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Leituras PRÓPRIAS do banco (a prova nunca é o texto da resposta)
# ---------------------------------------------------------------------------


def linha_perfil(user_id):
    conn = db.get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM user_learning WHERE user_id = ?", (int(user_id),)
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def contagens(user_id):
    conn = db.get_connection()
    try:
        return {
            "attempts": int(
                conn.execute(
                    "SELECT COUNT(*) FROM attempts WHERE user_id = ?", (int(user_id),)
                ).fetchone()[0]
            ),
            "learning_sessions": int(
                conn.execute(
                    "SELECT COUNT(*) FROM learning_sessions WHERE user_id = ?",
                    (int(user_id),),
                ).fetchone()[0]
            ),
            "review_opportunities": int(
                conn.execute(
                    "SELECT COUNT(*) FROM review_opportunities WHERE user_id = ?",
                    (int(user_id),),
                ).fetchone()[0]
            ),
            "vocab": int(
                conn.execute(
                    "SELECT COUNT(*) FROM vocab WHERE user_id = ?", (int(user_id),)
                ).fetchone()[0]
            ),
            "band_evaluated_at": int(
                conn.execute(
                    "SELECT COUNT(*) FROM learning_sessions"
                    " WHERE user_id = ? AND band_evaluated_at IS NOT NULL",
                    (int(user_id),),
                ).fetchone()[0]
            ),
        }
    finally:
        conn.close()


def integridade():
    conn = db.get_connection()
    try:
        ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        uv = conn.execute("PRAGMA user_version").fetchone()[0]
        return ok, [tuple(row) for row in fk], uv
    finally:
        conn.close()


def registrar(client, email, nome):
    resp = client.post(
        "/api/auth/register",
        json={"nome": nome, "email": email, "senha": "senha-forte-1"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def main():
    db.init_db()
    auth.reset_rate_limits()
    with TestClient(app) as client:
        # ------------------------------------------------------------------
        print("=== (e) malformed_input: autenticação ===")
        resp = client.get("/api/learning/level/insights")
        check("(e) sem sessão → 401/403 (nunca 500)",
              resp.status_code in (401, 403), str(resp.status_code))
        ana = registrar(client, "ana@example.com", "Ana")
        uid = ana["id"]
        client.cookies.set("session", "token-invalido")
        resp = client.get("/api/learning/level/insights")
        check("(e) cookie inválido → 401 (nunca 500)",
              resp.status_code in (401, 403), str(resp.status_code))
        # Volta a ser Ana (o cookie trocado invalidou a sessão).
        client.cookies.delete("session")
        resp = client.post(
            "/api/auth/login",
            json={"email": "ana@example.com", "senha": "senha-forte-1"},
        )
        check("(e) login novamente → 200", resp.status_code == 200, str(resp.status_code))
        resp = client.get("/api/learning/level/insights")
        check("(e) com sessão válida → 200", resp.status_code == 200, str(resp.status_code))
        # Sessão APONTANDO PARA UM USUÁRIO QUE NÃO EXISTE MAIS: o token
        # é válido no formato e o `user_id` existia, mas o usuário foi
        # removido → 401 (nunca 500, nunca vazamento de dados).
        orfa = registrar(client, "orfa@example.com", "Orfa")
        token_orfa = "token-de-usuario-removido"
        conn = db.get_connection()
        try:
            with conn:
                conn.execute(
                    "INSERT INTO sessions (token_hash, user_id, criado_em, expira_em)"
                    " VALUES (?, ?, ?, ?)",
                    (
                        auth._token_hash(token_orfa),
                        int(orfa["id"]),
                        iso(T0),
                        iso(T0 + timedelta(days=30)),
                    ),
                )
                conn.execute("DELETE FROM users WHERE id = ?", (int(orfa["id"]),))
        finally:
            conn.close()
        client.cookies.set("session", token_orfa)
        resp = client.get("/api/learning/level/insights")
        check("(e) sessão de usuário inexistente → 401 (nunca 500)",
              resp.status_code in (401, 403), str(resp.status_code))
        client.cookies.delete("session")
        resp = client.post(
            "/api/auth/login",
            json={"email": "ana@example.com", "senha": "senha-forte-1"},
        )
        check("(e) login de volta → 200", resp.status_code == 200, str(resp.status_code))

        # ------------------------------------------------------------------
        print("\n=== (a) aluno com faixa A1 e histórico → 200 com nível/razão/histórico ===")
        perfil(uid, nivel="A1", level_source="placement")
        retencao_alta(uid, prefixo="v")
        s_antiga = sessao(uid, T0)
        bateria(uid, s_antiga, "A1-U1", T0)
        s_nova = sessao(uid, T0 + DIA)
        bateria(uid, s_nova, "A1-U1", T0 + DIA)
        sondagem(uid, s_nova, "A2-U1", score=1.0, quando=T0 + DIA)
        # A faixa só muda pelo ÚNICO escritor (o predecessor, todo 5).
        resultado = level.evaluate_session(uid, s_nova, T0 + DIA)
        check("(a) o predecessor promoveu A1 → A2",
              resultado["decisao"] == "promover", str(resultado["decisao"]))

        resp = client.get("/api/learning/level/insights")
        check("(a) GET insights → 200", resp.status_code == 200, str(resp.status_code))
        corpo = resp.json()
        print("      corpo:", json.dumps(corpo, ensure_ascii=False)[:600])
        check("(a) nivel == 'A2'", corpo.get("nivel") == "A2", str(corpo.get("nivel")))
        check("(a) nivel_anterior == 'A1'",
              corpo.get("nivel_anterior") == "A1", str(corpo.get("nivel_anterior")))
        check("(a) source == 'adaptive'", corpo.get("source") == "adaptive",
              str(corpo.get("source")))
        check("(a) reason não vazio", bool(corpo.get("reason")), str(corpo.get("reason")))
        check("(a) history com 1 entrada", len(corpo.get("history") or []) == 1,
              json.dumps(corpo.get("history"), ensure_ascii=False)[:200])
        check("(a) evidence com sessões elegíveis",
              (corpo.get("evidence") or {}).get("sessions_elegiveis", 0) >= 2,
              str((corpo.get("evidence") or {}).get("sessions_elegiveis")))
        check("(a) evidence com retention_7d e retention_n",
              (corpo.get("evidence") or {}).get("retention_n") == 4
              and (corpo.get("evidence") or {}).get("retention_7d") == 1.0,
              json.dumps(
                  {
                      "n": (corpo.get("evidence") or {}).get("retention_n"),
                      "rate": (corpo.get("evidence") or {}).get("retention_7d"),
                  }
              ))

        # ------------------------------------------------------------------
        print("\n=== (g) misleading_success_output: a faixa mostrada bate com o banco ===")
        persistido = linha_perfil(uid)
        check("(g) user_learning.nivel lido direto == 'A2'",
              persistido and persistido.get("nivel") == "A2", str(persistido.get("nivel")))
        check("(g) a resposta mostra a MESMA faixa do banco",
              corpo.get("nivel") == persistido.get("nivel"),
              f"resposta={corpo.get('nivel')} banco={persistido.get('nivel')}")
        check("(g) o histórico do banco tem 1 entrada",
              persistido and len(json.loads(persistido["level_history_json"] or "[]")) == 1,
              str(persistido.get("level_history_json"))[:200])
        check("(g) level_source no banco == 'adaptive'",
              persistido and persistido.get("level_source") == "adaptive",
              str(persistido.get("level_source")))

        # ------------------------------------------------------------------
        print("\n=== (c) a rota NÃO escreve (contagens/linhas idênticas) ===")
        antes = contagens(uid)
        antes_perfil = linha_perfil(uid)
        for _ in range(5):
            client.get("/api/learning/level/insights")
        depois = contagens(uid)
        depois_perfil = linha_perfil(uid)
        check("(c) contagens idênticas antes/depois de 5 chamadas",
              antes == depois, f"antes={antes} depois={depois}")
        check("(c) a linha de user_learning é byte-a-byte igual",
              antes_perfil == depois_perfil,
              "mudou" if antes_perfil != depois_perfil else "inalterada")
        check("(c) o GET não Avalonou NENHUMA sessão (contagem inalterada)",
              depois["band_evaluated_at"] == antes["band_evaluated_at"],
              f"antes={antes['band_evaluated_at']} depois={depois['band_evaluated_at']}")
        check("(c) a sessão já avaliada NÃO gera a nota 'ainda não reavaliada'",
              "ainda não reavaliada" not in (corpo.get("reason") or ""),
              str(corpo.get("reason"))[:120])

        # ------------------------------------------------------------------
        print("\n=== (f) stale_state: 2 chamadas idênticas; mudar o nivel muda a resposta ===")
        p1 = client.get("/api/learning/level/insights").json()
        p2 = client.get("/api/learning/level/insights").json()
        check("(f) 2 chamadas devolve o MESMO corpo", p1 == p2, "idênticos" if p1 == p2 else "DIFEREM")
        conn = db.get_connection()
        try:
            with conn:
                conn.execute(
                    "UPDATE user_learning SET nivel = 'B1' WHERE user_id = ?", (uid,)
                )
        finally:
            conn.close()
        p3 = client.get("/api/learning/level/insights").json()
        check("(f) mudar user_learning.nivel muda a resposta",
              p3.get("nivel") == "B1", str(p3.get("nivel")))
        conn = db.get_connection()
        try:
            with conn:
                conn.execute(
                    "UPDATE user_learning SET nivel = 'A2' WHERE user_id = ?", (uid,)
                )
        finally:
            conn.close()

        # ------------------------------------------------------------------
        print("\n=== (b) aluno SEM faixa avaliada → 200 com reason explicando ===")
        client.post("/api/auth/logout")
        bia = registrar(client, "bia@example.com", "Bia")
        bid = bia["id"]
        perfil(bid, nivel="A1", level_source="placement")
        s_bia = sessao(bid, T0)
        bateria(bid, s_bia, "A1-U1", T0)
        resp = client.get("/api/learning/level/insights")
        check("(b) GET insights → 200", resp.status_code == 200, str(resp.status_code))
        corpo_b = resp.json()
        print("      reason:", corpo_b.get("reason"))
        check("(b) a faixa NÃO mudou (nível persistido)",
              corpo_b.get("nivel") == "A1", str(corpo_b.get("nivel")))
        check("(b) o reason explica que a faixa ainda não foi reavaliada",
              "ainda não reavaliada" in (corpo_b.get("reason") or ""),
              str(corpo_b.get("reason")))
        check("(b) a fonte continua 'placement' (não houve reavaliação)",
              corpo_b.get("source") == "placement", str(corpo_b.get("source")))
        check("(b) o banco não tem histórico de faixa",
              not (linha_perfil(bid).get("level_history_json") or "").strip("[]"),
              str(linha_perfil(bid).get("level_history_json")))

        # ------------------------------------------------------------------
        print("\n=== (d) precedência: level_source='manual' → motor pausado ===")
        client.post("/api/auth/logout")
        carol = registrar(client, "carol@example.com", "Carol")
        cid = carol["id"]
        perfil(cid, nivel="A1", level_source="manual")
        retencao_alta(cid, prefixo="m")
        s1 = sessao(cid, T0)
        bateria(cid, s1, "A1-U1", T0)
        s2 = sessao(cid, T0 + DIA)
        bateria(cid, s2, "A1-U1", T0 + DIA)
        sondagem(cid, s2, "A2-U1", score=1.0, quando=T0 + DIA)
        resp = client.get("/api/learning/level/insights")
        check("(d) GET insights → 200", resp.status_code == 200, str(resp.status_code))
        corpo_c = resp.json()
        print("      reason:", corpo_c.get("reason"))
        check("(d) source == 'manual'", corpo_c.get("source") == "manual",
              str(corpo_c.get("source")))
        check("(d) o reason diz que o motor adaptativo está pausado",
              "pausada" in (corpo_c.get("reason") or ""), str(corpo_c.get("reason")))
        check("(d) a faixa NÃO foi reavaliada (continua A1)",
              corpo_c.get("nivel") == "A1", str(corpo_c.get("nivel")))
        persistido_c = linha_perfil(cid)
        check("(d) o banco continua manual/A1 (SELECT próprio)",
              persistido_c.get("level_source") == "manual"
              and persistido_c.get("nivel") == "A1",
              f"{persistido_c.get('level_source')}/{persistido_c.get('nivel')}")
        check("(d) nenhum band_evaluated_at gravado",
              contagens(cid)["band_evaluated_at"] == 0,
              str(contagens(cid)["band_evaluated_at"]))

        # ------------------------------------------------------------------
        print("\n=== (h) dirty_worktree: o currículo real e o schema estão intactos ===")
        ok, fk, uv = integridade()
        check("(h) PRAGMA integrity_check = ok", ok == "ok", str(ok))
        check("(h) PRAGMA foreign_key_check sem linhas", fk == [], str(fk))
        check("(h) schema na v10", uv == db.SCHEMA_USER_VERSION, str(uv))
        check("(h) o currículo real carrega 34 unidades",
              len(curriculum.all_units()) == 34, str(len(curriculum.all_units())))

        # ------------------------------------------------------------------
        print("\n=== (i) flaky_tests: 2 execuções do pytest do todo 9 ===")
        import subprocess

        for tentativa in (1, 2):
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "tests/test_level_insights.py"],
                cwd=str(RAIZ),
                capture_output=True,
                text=True,
                timeout=600,
            )
            ultima = (proc.stdout.strip().splitlines() or [""])[-1]
            check(f"(i) pytest tests/test_level_insights.py (execução {tentativa})",
                  proc.returncode == 0, ultima)

    # ------------------------------------------------------------------
    print("\n=== RESULTADO ===")
    if FALHAS:
        print(f"FALHAS ({len(FALHAS)}):")
        for falha in FALHAS:
            print(f"  - {falha}")
        return 1
    print("TODAS AS VERIFICAÇÕES DO MANUAL-QA PASSARAM")
    return 0


if __name__ == "__main__":
    try:
        codigo = main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
        print(
            f"[cleanup] DB temporário removido: {TMP} "
            f"(existe={os.path.exists(TMP)})"
        )
    sys.exit(codigo)
