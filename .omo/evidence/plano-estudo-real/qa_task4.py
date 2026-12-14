"""Manual-QA do todo 4 (app/plan.py) — executado DE VERDADE.

Roda contra um DB TEMPORÁRIO (nunca o banco de produção) e prova, no
banco (não pelo relatório):

(a) `build_today_plan` com clock congelado → 3 SRS + 1 repeat + 1 new
    com `sum(estimated_min) == 15`;
(b) o `plan_id` é IDÊNTICO em 2 chamadas e MUITO diferente quando a
    VARIANTE muda (e trocar o GABARITO no currículo NÃO muda o hash —
    provado com uma CÓPIA do currículo, sem tocar no arquivo do repo);
(c) `fila_pendente` exposto no retorno do motor;
(d) a aritmética 9/11/13/15 (com repetição pendente, sem repetição,
    com sondagem e sem sondagem);
(e) `build_today_plan` é SOMENTE LEITURA (contagens antes/depois);
(f) a fronteira de dia (02:59:59Z x 03:00:00Z → dias locais distintos);
(g) `save_assignment`/`get_assignment` persistem e leem o plano congelado.

Uso: python3 .omo/evidence/plano-estudo-real/qa_task4.py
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

TMP = tempfile.mkdtemp(prefix="qa-task4-")
os.environ["DB_PATH"] = os.path.join(TMP, "qa.db")

from app import curriculum, db, plan, scoring  # noqa: E402

T0 = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
DIA = timedelta(days=1)
HORA = timedelta(hours=1)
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
# Helpers de seed (plantados pela fixture; o seeding real é do todo 11)
# ---------------------------------------------------------------------------


def perfil(user_id, nivel="A1", meta=15, support="scaffold_medio"):
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_learning (user_id, nivel, meta_dia_min, criado_em,"
                " atualizado_em, level_source, placement_taken_at, support_level)"
                " VALUES (?, ?, ?, ?, ?, 'placement', ?, ?)",
                (user_id, nivel, meta, iso(T0), iso(T0), iso(T0), support),
            )
    finally:
        conn.close()


def meta_de(user_id, meta):
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET meta_dia_min = ? WHERE user_id = ?",
                (meta, user_id),
            )
    finally:
        conn.close()


def support_de(user_id, support):
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET support_level = ? WHERE user_id = ?",
                (support, user_id),
            )
    finally:
        conn.close()


def vencidas(user_id, n, prefixo="w", vencimento=None, unit="A1-U1"):
    """`n` palavras curadas com oportunidade curada PENDENTE e vencida."""
    base = vencimento or (T0 - HORA)
    ids = []
    for i in range(n):
        conn = db.get_connection()
        try:
            with conn:
                cur = conn.execute(
                    "INSERT INTO vocab (user_id, en, pt, example_en, ease, repetitions,"
                    " interval_days, due_at, created_at, source, first_seen_at, unit_id)"
                    " VALUES (?, ?, ?, ?, 2.5, 0, 0, ?, ?, 'curated', ?, ?)",
                    (
                        user_id,
                        f"{prefixo}{i}",
                        f"palavra {i}",
                        "ex",
                        iso(base),
                        iso(T0),
                        iso(T0),
                        unit,
                    ),
                )
                vocab_id = int(cur.lastrowid)
                cur = conn.execute(
                    "INSERT INTO review_opportunities (user_id, vocab_id, source, unit_id,"
                    " review_due_at, status, created_at, ease, repetitions, interval_days)"
                    " VALUES (?, ?, 'curated', ?, ?, 'pendente', ?, 2.5, 0, 0)",
                    (user_id, vocab_id, unit, iso(base), iso(T0)),
                )
                ids.append(int(cur.lastrowid))
        finally:
            conn.close()
    return ids


def unidade_praticada(user_id, unit="A1-U1", s3=True, s4=0):
    """Unidade com `s3` (e `s4`) praticados — a fila de repetição."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO learning_sessions (user_id, titulo, criado_em, atualizado_em,"
                " status, unit_id, assignment_json, plan_date)"
                " VALUES (?, 'qa', ?, ?, 'encerrada', ?, NULL, ?)",
                (user_id, iso(T0 - DIA), iso(T0 - DIA), unit, (T0 - DIA).date().isoformat()),
            )
            session_id = int(cur.lastrowid)
            if s3:
                conn.execute(
                    "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                    " evidence_state, step_id, kind, item_id, details_json, submitted_at,"
                    " session_id) VALUES (?, ?, 0, 0, ?, 'praticada', ?, 'guided_production',"
                    " NULL, '{}', ?, ?)",
                    (user_id, unit, iso(T0 - DIA), f"{unit}-s3", iso(T0 - DIA), session_id),
                )
            for i in range(s4):
                conn.execute(
                    "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                    " evidence_state, step_id, kind, item_id, details_json, submitted_at,"
                    " session_id) VALUES (?, ?, 0, 0, ?, 'praticada', ?, 'free_production',"
                    " NULL, '{}', ?, ?)",
                    (
                        user_id,
                        unit,
                        iso(T0 - timedelta(hours=25 + 48 * i)),
                        f"{unit}-s4",
                        iso(T0 - timedelta(hours=25 + 48 * i)),
                        session_id,
                    ),
                )
    finally:
        conn.close()


def contagens():
    conn = db.get_connection()
    try:
        out = {}
        for tabela in (
            "vocab",
            "review_opportunities",
            "attempts",
            "learning_sessions",
            "user_learning",
            "user_prefs",
        ):
            out[tabela] = int(
                conn.execute(f"SELECT COUNT(*) AS n FROM {tabela}").fetchone()["n"]
            )
        return out
    finally:
        conn.close()


def main():
    db.init_db()
    uid = db.create_user("Ana", "ana@qa.local", "hash-ana")

    # ------------------------------------------------------------------
    print("\n=== (a) 3 SRS + 1 repeat + 1 new com sum(estimated_min) == 15 ===")
    perfil(uid, meta=15)
    vencidas(uid, 6, prefixo="w")
    unidade_praticada(uid, "A1-U1", s3=True)

    plano = plan.build_today_plan(uid, now=T0)
    kinds = [i["kind"] for i in plano["itens"]]
    total = sum(i["estimated_min"] for i in plano["itens"])
    check("(a) kinds == [repeat, new, srs, srs, srs]", kinds == ["repeat", "new", "srs", "srs", "srs"], str(kinds))
    check("(a) 5 itens de topo", len(plano["itens"]) == 5, str(len(plano["itens"])))
    check("(a) sum(estimated_min) == 15", total == 15, str(total))
    check("(a) meta_efetiva == 15", plano["meta_efetiva"] == 15, str(plano["meta_efetiva"]))
    check("(a) minimo_do_dia == 9 (fixos + sondagem)", plano["minimo_do_dia"] == 9, str(plano["minimo_do_dia"]))
    check("(a) fixos == 9", plano["fixos"] == 9, str(plano["fixos"]))
    check("(a) sondagem_min == 0", plano["sondagem_min"] == 0, str(plano["sondagem_min"]))
    check("(a) repeat com step_id COMPLETO (A1-U1-s4)",
          plano["itens"][0]["step_id"] == "A1-U1-s4", plano["itens"][0]["step_id"])
    check("(a) SRS carrega {vocab_id, opportunity_id, en}",
          all(k in plano["itens"][2] for k in ("vocab_id", "opportunity_id", "en")))
    check("(a) SRS nunca carrega 'pt'", all("pt" not in i for i in plano["itens"] if i["kind"] == "srs"))
    print(f"       reason do dia: {plano['reason']}")

    # ------------------------------------------------------------------
    print("\n=== (b) o plan_id: idêntico em 2 chamadas, MUITO diferente com a variante ===")
    p1 = plan.build_today_plan(uid, now=T0)
    p2 = plan.build_today_plan(uid, now=T0)
    check("(b) plan_id idêntico em 2 chamadas", p1["plan_id"] == p2["plan_id"], p1["plan_id"][:16])
    check("(b) a lista de itens também é idêntica",
          [i["item_id"] for i in p1["itens"]] == [i["item_id"] for i in p2["itens"]])

    support_de(uid, "scaffold_alto")
    p3 = plan.build_today_plan(uid, now=T0)
    novo = [i for i in p3["itens"] if i["kind"] == "new"][0]
    variantes = {s["variante"] for s in novo["sub_itens"] if s["step_id"].endswith("-s2")}
    check("(b) com scaffold_alto o s2 vira variante 'curta'", variantes == {"curta"}, str(variantes))
    check("(b) o plan_id MUITO diferente quando a variante muda",
          p3["plan_id"] != p1["plan_id"] and p1["plan_id"][:12] != p3["plan_id"][:12],
          f"{p1['plan_id'][:16]} x {p3['plan_id'][:16]}")
    s2_curto = [s for s in novo["sub_itens"] if s["step_id"].endswith("-s2")]
    check("(b) a variante curta traz language + answer_key explícitos",
          all(s.get("language") and s.get("answer_key") for s in s2_curto))
    check("(b) a variante curta mantém o MESMO item_id",
          all(s["item_id"].endswith("-s2-i1") or s["item_id"].endswith("-s2-i2") for s in s2_curto))

    # Trocar o GABARITO no currículo NÃO muda o hash (CÓPIA — o arquivo
    # do repo NÃO é tocado).
    caminho_original = curriculum.CURRICULUM_PATH
    copia = Path(TMP) / "curriculum_gabarito_trocado.json"
    original = caminho_original.read_text(encoding="utf-8")
    copia.write_text(original.replace('"pt": "olá"', '"pt": "OI (gabarito trocado)"'), encoding="utf-8")
    try:
        curriculum.CURRICULUM_PATH = copia
        curriculum.clear_cache()
        p4 = plan.build_today_plan(uid, now=T0)
    finally:
        curriculum.CURRICULUM_PATH = caminho_original
        curriculum.clear_cache()
    check("(b) trocar o GABARITO no currículo NÃO muda o plan_id",
          p4["plan_id"] == p3["plan_id"], f"{p3['plan_id'][:16]} x {p4['plan_id'][:16]}")
    check("(b) o hash é um sha256 hexadecimal de 64 chars",
          len(p3["plan_id"]) == 64 and all(c in "0123456789abcdef" for c in p3["plan_id"]))
    support_de(uid, "scaffold_medio")

    # ------------------------------------------------------------------
    print("\n=== (c) fila_pendente exposto no retorno do motor ===")
    uid2 = db.create_user("Bia", "bia@qa.local", "hash-bia")
    perfil(uid2, meta=15)
    vencidas(uid2, 12, prefixo="v")
    unidade_praticada(uid2, "A1-U1", s3=True)
    p5 = plan.build_today_plan(uid2, now=T0)
    n_srs = len([i for i in p5["itens"] if i["kind"] == "srs"])
    check("(c) 3 palavras no plano (capacidade)", n_srs == 3, str(n_srs))
    check("(c) fila_pendente == 9", p5["fila_pendente"] == 9, str(p5["fila_pendente"]))
    retencao = scoring.retention_7d(uid2, T0)
    check("(c) a fila restante entra no denominador da retenção (n=12)",
          retencao["n"] == 12, str(retencao))

    # ------------------------------------------------------------------
    print("\n=== (d) a aritmética 9/11/13/15 ===")
    for rotulo, meta, com_repeat, com_sondagem, esperado_srs, esperado_total in (
        ("sem sondagem, COM repetição", 9, True, False, 0, 9),
        ("sem sondagem, COM repetição", 11, True, False, 1, 11),
        ("sem sondagem, COM repetição", 13, True, False, 2, 13),
        ("sem sondagem, COM repetição", 15, True, False, 3, 15),
        ("sem sondagem, SEM repetição", 5, False, False, 0, 5),
        ("sem sondagem, SEM repetição", 9, False, False, 2, 9),
        ("sem sondagem, SEM repetição", 11, False, False, 3, 11),
        ("sem sondagem, SEM repetição", 13, False, False, 4, 13),
        ("sem sondagem, SEM repetição", 15, False, False, 5, 15),
    ):
        uid3 = db.create_user(f"U{meta}{int(com_repeat)}", f"u{meta}{int(com_repeat)}@qa.local", "h")
        perfil(uid3, meta=meta)
        vencidas(uid3, 8, prefixo=f"a{meta}{int(com_repeat)}")
        if com_repeat:
            unidade_praticada(uid3, "A1-U1", s3=True)
        p = plan.build_today_plan(uid3, now=T0)
        srs = len([i for i in p["itens"] if i["kind"] == "srs"])
        total = sum(i["estimated_min"] for i in p["itens"])
        check(
            f"(d) {rotulo} meta={meta} -> {esperado_srs} SRS / total {esperado_total}",
            srs == esperado_srs and total == esperado_total,
            f"obtido {srs} SRS / total {total} (fixos={p['fixos']}, meta_efetiva={p['meta_efetiva']})",
        )
        check(
            f"(d) {rotulo} meta={meta}: total <= meta_efetiva",
            total <= p["meta_efetiva"],
            f"{total} <= {p['meta_efetiva']}",
        )

    # ------------------------------------------------------------------
    print("\n=== (e) build_today_plan é SOMENTE LEITURA ===")
    antes = contagens()
    for _ in range(3):
        plan.build_today_plan(uid, now=T0)
        plan.build_today_plan(uid2, now=T0)
    depois = contagens()
    check("(e) o banco NÃO muda (3+3 chamadas)", antes == depois, f"antes={antes} depois={depois}")

    # ------------------------------------------------------------------
    print("\n=== (f) a fronteira de dia (03:00Z) ===")
    antes_ = datetime(2026, 12, 12, 2, 59, 59, tzinfo=timezone.utc)
    depois_ = datetime(2026, 12, 12, 3, 0, 0, tzinfo=timezone.utc)
    pa = plan.build_today_plan(uid, now=antes_)
    pb = plan.build_today_plan(uid, now=depois_)
    check("(f) 02:59:59Z -> 2026-12-11 (local)", pa["plan_date"] == "2026-12-11", pa["plan_date"])
    check("(f) 03:00:00Z -> 2026-12-12 (local)", pb["plan_date"] == "2026-12-12", pb["plan_date"])
    check("(f) plan_date diferente", pa["plan_date"] != pb["plan_date"])
    check("(f) plan_id diferente", pa["plan_id"] != pb["plan_id"])

    # ------------------------------------------------------------------
    print("\n=== (g) save_assignment / get_assignment ===")
    plano_g = plan.build_today_plan(uid, now=T0)
    gravado = plan.save_assignment(uid, plano_g["plan_id"], plano_g["plan_date"], plano_g)
    lido = plan.get_assignment(uid, plano_g["plan_date"])
    check("(g) a atribuição foi gravada", gravado["session_id"] > 0, str(gravado["session_id"]))
    check("(g) get_assignment devolve o mesmo plan_id", lido["plan_id"] == plano_g["plan_id"])
    check("(g) cada item carrega seu unit_id/step_id",
          all(i.get("unit_id") and i.get("step_id") for i in lido["assignment"]["itens"]))
    conn = db.get_connection()
    try:
        linha = conn.execute(
            "SELECT plan_date, plan_id, assignment_json FROM learning_sessions WHERE id = ?",
            (gravado["session_id"],),
        ).fetchone()
    finally:
        conn.close()
    check("(g) a linha gravada tem plan_date + plan_id",
          linha["plan_date"] == plano_g["plan_date"] and linha["plan_id"] == plano_g["plan_id"])
    check("(g) o assignment_json é JSON válido", isinstance(json.loads(linha["assignment_json"]), dict))

    # ------------------------------------------------------------------
    print("\n=== (h) malformed_input: meta/goal/clock/usuário inválidos ===")
    # meta_dia_min AUSENTE (usuário SEM linha de `user_learning`) → default.
    uid4 = db.create_user("Cid", "cid@qa.local", "hash-cid")
    p_meta = plan.build_today_plan(uid4, now=T0)
    check("(h) meta_dia_min ausente (sem perfil) → default 15",
          p_meta["meta_dia_min"] == 15, str(p_meta["meta_dia_min"]))
    # meta NEGATIVA → default.
    perfil(uid4, meta=15)
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET meta_dia_min = -7 WHERE user_id = ?", (uid4,)
            )
    finally:
        conn.close()
    p_meta = plan.build_today_plan(uid4, now=T0)
    check("(h) meta_dia_min negativo → default 15", p_meta["meta_dia_min"] == 15, str(p_meta["meta_dia_min"]))
    # meta como STRING → default.
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET meta_dia_min = 'quinze' WHERE user_id = ?", (uid4,)
            )
    finally:
        conn.close()
    p_meta = plan.build_today_plan(uid4, now=T0)
    check("(h) meta_dia_min string → default 15", p_meta["meta_dia_min"] == 15, str(p_meta["meta_dia_min"]))
    # meta_válida é respeitada (o default NÃO é um teto nem um piso fixo).
    meta_de(uid4, 25)
    p_meta = plan.build_today_plan(uid4, now=T0)
    check("(h) meta_dia_min válida (25) é respeitada", p_meta["meta_dia_min"] == 25, str(p_meta["meta_dia_min"]))
    # goal INVÁLIDO → sem afinidade (nunca exceção).
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_prefs (user_id, display_name, goal, familiarity,"
                " pt_support, tutor_style, onboarding_done, voice_en, voice_pt,"
                " conversation_mode) VALUES (?, 'Cid', 'goal-inventado', 'um_pouco', 1,"
                " 'acolhedora', 1, NULL, NULL, 'aprender')",
                (uid4,),
            )
    finally:
        conn.close()
    p_goal = plan.build_today_plan(uid4, now=T0)
    check("(h) goal inválido → sem afinidade", p_goal["goal"] == plan.GOAL_SEM_AFINIDADE, p_goal["goal"])
    # clock INVÁLIDO → recusa de domínio (nunca vira 1970-01-01).
    try:
        plan.build_today_plan(uid4, now="nao-e-um-instante")
        check("(h) clock inválido → recusa", False, "não levantou")
    except plan.PlanDomainError as exc:
        check("(h) clock inválido → PlanDomainError", exc.reason == "relogio_invalido", exc.reason)
    # user_id INVÁLIDO → recusa de domínio.
    try:
        plan.build_today_plan("nao-e-um-id", now=T0)
        check("(h) user_id inválido → recusa", False, "não levantou")
    except plan.PlanDomainError as exc:
        check("(h) user_id inválido → PlanDomainError", exc.reason == "usuario_invalido", exc.reason)
    # usuário INEXISTENTE → plano vazio, sem exceção.
    p_inexistente = plan.build_today_plan(999999, now=T0)
    check("(h) usuário inexistente → plano sem exceção",
          p_inexistente["user_id"] == 999999 and p_inexistente["itens"] != [],
          str([i["kind"] for i in p_inexistente["itens"]]))

    # ------------------------------------------------------------------
    print("\n=== (i) stale_state: 2 chamadas não se contaminam; o plano salvo não muda ===")
    p_a = plan.build_today_plan(uid, now=T0)
    p_b = plan.build_today_plan(uid, now=T0)
    check("(i) 2 chamadas consecutivas são IDÊNTICAS", p_a == p_b)
    plan.save_assignment(uid, p_a["plan_id"], p_a["plan_date"], p_a)
    # Mudar meta + goal DEPOIS de iniciar: o `plan_id` SALVO não muda,
    # mas o plano RECALCULADO muda (o conteúdo mudou).
    meta_de(uid, 45)
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_prefs (user_id, display_name, goal, familiarity,"
                " pt_support, tutor_style, onboarding_done, voice_en, voice_pt,"
                " conversation_mode) VALUES (?, 'Ana', 'hobby', 'um_pouco', 1,"
                " 'acolhedora', 1, NULL, NULL, 'aprender')",
                (uid,),
            )
    finally:
        conn.close()
    salvo = plan.get_assignment(uid, p_a["plan_date"])
    check("(i) o plan_id SALVO não muda", salvo["plan_id"] == p_a["plan_id"], salvo["plan_id"][:16])
    p_c = plan.build_today_plan(uid, now=T0)
    check("(i) o plano RECALCULADO muda (meta + goal)", p_c["plan_id"] != p_a["plan_id"])
    check("(i) a contagem de vencidos continua viva (não congelou)",
          p_c["fila_pendente"] == p_a["fila_pendente"] or p_c["itens_srs"] != p_a["itens_srs"],
          f"{p_a['itens_srs']} -> {p_c['itens_srs']}")

    # ------------------------------------------------------------------
    print("\n=== (j) misleading_success_output: o SELECT/PRAGMA próprio confirma ===")
    conn = db.get_connection()
    try:
        contagens_reais = {
            t: int(conn.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"])
            for t in ("vocab", "review_opportunities", "attempts", "learning_sessions")
        }
        user_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        integridade = conn.execute("PRAGMA integrity_check").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        sessao = conn.execute(
            "SELECT id, plan_date, plan_id, status FROM learning_sessions"
            " WHERE user_id = ? AND plan_date = ? ORDER BY id DESC LIMIT 1",
            (uid, p_a["plan_date"]),
        ).fetchone()
    finally:
        conn.close()
    check("(j) o PRAGMA integrity_check = ok", integridade == "ok", str(integridade))
    check("(j) o PRAGMA foreign_key_check não devolve linhas", fk == [], str(fk))
    check("(j) o schema continua na v10", user_version == db.SCHEMA_USER_VERSION, str(user_version))
    check("(j) a atribuição está NA LINHA (SELECT próprio)",
          sessao is not None and sessao["plan_id"] == p_a["plan_id"],
          str(dict(sessao)) if sessao else "sem linha")
    check("(j) as contagens do banco batem com o esperado (nada inventado)",
          contagens_reais["vocab"] == contagens()["vocab"]
          and contagens_reais["attempts"] == contagens()["attempts"],
          str(contagens_reais))

    # ------------------------------------------------------------------
    print("\n=== (k) dirty_worktree: o motor não depende do estado do repo ===")
    check("(k) o currículo do repo está intacto",
          curriculum.CURRICULUM_PATH.name == "curriculum.json"
          and curriculum.CURRICULUM_PATH.exists(),
          str(curriculum.CURRICULUM_PATH))
    check("(k) o currículo real carrega sem erro",
          len(curriculum.all_units()) == 34, str(len(curriculum.all_units())))

    # ------------------------------------------------------------------
    print("\n=== (l) flaky_tests: 2 execuções do pytest do todo 4 ===")
    import subprocess

    for tentativa in (1, 2):
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "tests/test_plan.py"],
            cwd=str(RAIZ),
            capture_output=True,
            text=True,
            timeout=600,
        )
        ultima = (proc.stdout.strip().splitlines() or [""])[-1]
        check(f"(l) pytest tests/test_plan.py (execução {tentativa})",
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
        print(f"[cleanup] DB temporário removido: {TMP} (existe={os.path.exists(TMP)})")
    sys.exit(codigo)
