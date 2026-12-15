"""Manual-QA do todo 9 — SEPARAÇÃO META vs OVERRIDE MANUAL — DE VERDADE.

Roda contra um DB TEMPORÁRIO (nunca o banco de produção) e prova, no
BANCO (por SELECT/PRAGMA próprios — nunca pelo texto da resposta):

(c0) `PATCH /api/learning/level {"meta_dia_min": 30}` → **200** (o
     modelo relaxa `nivel` para opcional — antes era 422 `missing
     body.nivel`), grava `meta_dia_min=30` e NÃO toca em `nivel`,
     `level_source`, `level_reason` nem `level_history_json`;
(d)  `PATCH /api/learning/meta {"meta_dia_min": 20}` → **200** (a rota
     NOVA — antes era 404), grava `meta_dia_min=20` e preserva
     `level_source`, `nivel`, `level_reason` e `level_history_json`;
(c)  `PATCH /api/learning/level {"nivel": "A2"}` → **200**, marca
     `level_source='manual'`, GRAVA `level_reason` (a pausa do motor
     adaptativo) e ACRESCENTA uma entrada em `level_history_json` com
     `reason='manual'` (a pausa NÃO apaga o histórico);
(e)  `GET /api/learning/level/insights` antes/depois: a leitura da
     faixa (espelho do estado) reflete a precedência escolhida —
     `source='manual'` + `reason` explicando a pausa.

Cada PATCH registra o ANTES e o DEPOIS de `meta_dia_min`, `nivel`,
`level_source`, `level_reason` e `level_history_json` (SELECT próprio).

Classes adversariais aplicadas:
- `malformed_input`: PATCH sem corpo, `meta_dia_min` nulo/zero/negativo/
  string/não-JSON, `nivel` vazio/inválido, cookie ausente → 401, e
  NUNCA 500;
- `stale_state`: PATCH de meta NÃO altera `nivel`/`level_source`/
  `level_history_json`; dois PATCHes de nível consecutivos acumulam 2
  entradas de histórico, não 1;
- `dirty_worktree`: a árvore está limpa no escopo deste todo;
- `misleading_success_output`: o estado é conferido por SELECT/PRAGMA
  próprios, não pelo texto da resposta;
- `flaky_tests`: 2 execuções do pytest.

Uso: python3 .omo/evidence/plano-estudo-real/qa_task9.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

TMP = tempfile.mkdtemp(prefix="qa-task9-")
os.environ["DB_PATH"] = os.path.join(TMP, "qa.db")
os.environ["ALLOW_REGISTRATION"] = "1"
os.environ["LLM_WARMUP"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from app import auth, curriculum, db, level  # noqa: E402
from app.main import app  # noqa: E402

T0 = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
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
# Leituras PRÓPRIAS do banco (a prova nunca é o texto da resposta)
# ---------------------------------------------------------------------------

CAMPOS_PERFIL = (
    "meta_dia_min",
    "nivel",
    "level_source",
    "level_reason",
    "level_history_json",
    "placement_taken_at",
)


def linha_perfil(user_id):
    """Linha CRUA de `user_learning` (SELECT próprio)."""
    conn = db.get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM user_learning WHERE user_id = ?", (int(user_id),)
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def retrato(user_id):
    """Retrato do estado que os PATCHs devem preservar/gravar."""
    linha = linha_perfil(user_id) or {}
    return {
        campo: linha.get(campo) for campo in CAMPOS_PERFIL
    } | {"linha_existe": bool(linha)}


def historico(user_id):
    """`level_history_json` parseado (lista vazia quando não há)."""
    bruto = (linha_perfil(user_id) or {}).get("level_history_json")
    if not bruto:
        return []
    dados = json.loads(bruto)
    return dados if isinstance(dados, list) else []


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


def imprimir_retrato(rotulo, estado):
    print(f"      {rotulo}: {json.dumps(estado, ensure_ascii=False, sort_keys=True)}")


# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------


def main():
    db.init_db()
    auth.reset_rate_limits()
    with TestClient(app) as client:
        # ------------------------------------------------------------------
        print("=== setup: aluno com faixa A1 (origem 'placement') ===")
        ana = registrar(client, "ana@example.com", "Ana")
        uid = ana["id"]
        conn = db.get_connection()
        try:
            with conn:
                conn.execute(
                    "INSERT INTO user_learning (user_id, nivel, criado_em, atualizado_em,"
                    " level_source, placement_taken_at, support_level)"
                    " VALUES (?, 'A1', ?, ?, 'placement', ?, 'scaffold_medio')",
                    (int(uid), iso(T0), iso(T0), iso(T0)),
                )
        finally:
            conn.close()
        antes_inicial = retrato(uid)
        imprimir_retrato("ANTES (inicial)", antes_inicial)
        check(
            "setup: perfil plantado com nivel=A1 e level_source='placement'",
            antes_inicial["nivel"] == "A1"
            and antes_inicial["level_source"] == "placement",
            str(antes_inicial),
        )

        # ==================================================================
        # (c0) PATCH /api/learning/level com SÓ `meta_dia_min`
        # ==================================================================
        print("\n=== (c0) PATCH /api/learning/level {'meta_dia_min': 30} ===")
        antes = retrato(uid)
        resp = client.patch("/api/learning/level", json={"meta_dia_min": 30})
        print(f"      status: {resp.status_code} | corpo: {resp.text[:200]}")
        check("(c0) o PATCH de meta-only NÃO é 422 (o modelo relaxou `nivel`)",
              resp.status_code == 200, str(resp.status_code))
        depois = retrato(uid)
        imprimir_retrato("DEPOIS", depois)
        check("(c0) meta_dia_min == 30 gravado",
              depois["meta_dia_min"] == 30, str(depois["meta_dia_min"]))
        check("(c0) nivel INALTERADO",
              depois["nivel"] == antes["nivel"],
              f"{antes['nivel']} -> {depois['nivel']}")
        check("(c0) level_source INALTERADO (não virou 'manual')",
              depois["level_source"] == antes["level_source"],
              f"{antes['level_source']} -> {depois['level_source']}")
        check("(c0) level_reason INALTERADO",
              depois["level_reason"] == antes["level_reason"],
              f"{antes['level_reason']} -> {depois['level_reason']}")
        check("(c0) level_history_json INALTERADO",
              depois["level_history_json"] == antes["level_history_json"],
              str(depois["level_history_json"]))
        check("(c0) placement_taken_at INALTERADO",
              depois["placement_taken_at"] == antes["placement_taken_at"],
              str(depois["placement_taken_at"]))

        # ==================================================================
        # (d) PATCH /api/learning/meta (rota NOVA)
        # ==================================================================
        print("\n=== (d) PATCH /api/learning/meta {'meta_dia_min': 20} ===")
        antes = retrato(uid)
        resp = client.patch("/api/learning/meta", json={"meta_dia_min": 20})
        print(f"      status: {resp.status_code} | corpo: {resp.text[:200]}")
        check("(d) a rota /api/learning/meta EXISTE (antes: 404)",
              resp.status_code == 200, str(resp.status_code))
        depois = retrato(uid)
        imprimir_retrato("DEPOIS", depois)
        check("(d) meta_dia_min == 20 gravado",
              depois["meta_dia_min"] == 20, str(depois["meta_dia_min"]))
        check("(d) nivel INALTERADO",
              depois["nivel"] == antes["nivel"],
              f"{antes['nivel']} -> {depois['nivel']}")
        check("(d) level_source INALTERADO (o aceite (4) do briefing)",
              depois["level_source"] == antes["level_source"],
              f"{antes['level_source']} -> {depois['level_source']}")
        check("(d) level_reason INALTERADO",
              depois["level_reason"] == antes["level_reason"],
              f"{antes['level_reason']} -> {depois['level_reason']}")
        check("(d) level_history_json INALTERADO",
              depois["level_history_json"] == antes["level_history_json"],
              str(depois["level_history_json"]))

        # ==================================================================
        # (e) GET insights: a faixa ainda é a persistida, motor ativo
        # ==================================================================
        print("\n=== (e) GET /api/learning/level/insights (antes do override) ===")
        resp = client.get("/api/learning/level/insights")
        check("(e) GET insights → 200", resp.status_code == 200, str(resp.status_code))
        corpo = resp.json()
        print(f"      nivel={corpo.get('nivel')} source={corpo.get('source')}")
        print(f"      reason={corpo.get('reason')}")
        check("(e) a faixa mostrada bate com o BANCO (SELECT próprio)",
              corpo.get("nivel") == (linha_perfil(uid) or {}).get("nivel"),
              f"resposta={corpo.get('nivel')} banco={(linha_perfil(uid) or {}).get('nivel')}")
        check("(e) source ainda é 'placement' (nenhum override happened)",
              corpo.get("source") == "placement", str(corpo.get("source")))

        # ==================================================================
        # (c) PATCH /api/learning/level com `nivel` → override MANUAL
        # ==================================================================
        print("\n=== (c) PATCH /api/learning/level {'nivel': 'A2'} ===")
        antes = retrato(uid)
        resp = client.patch("/api/learning/level", json={"nivel": "A2"})
        print(f"      status: {resp.status_code} | corpo: {resp.text[:200]}")
        check("(c) o PATCH com nivel → 200", resp.status_code == 200,
              str(resp.status_code))
        depois = retrato(uid)
        imprimir_retrato("DEPOIS", depois)
        check("(c) nivel gravado == 'A2'",
              depois["nivel"] == "A2", str(depois["nivel"]))
        check("(c) level_source == 'manual' (o motor adaptativo PAUSA)",
              depois["level_source"] == "manual", str(depois["level_source"]))
        check("(c) level_reason GRAVADO (antes era None)",
              bool(depois["level_reason"]), str(depois["level_reason"]))
        check("(c) level_reason nomeia o ajuste manual do aluno",
              "manual" in (depois["level_reason"] or "").lower()
              and "pausada" in (depois["level_reason"] or "").lower(),
              str(depois["level_reason"]))
        check("(c) placement_taken_at INALTERADO (o placement continua valendo)",
              depois["placement_taken_at"] == antes["placement_taken_at"],
              str(depois["placement_taken_at"]))
        hist = historico(uid)
        check("(c) level_history_json tem 1 entrada nova com reason='manual'",
              len(hist) == 1 and hist[0].get("reason") == "manual",
              json.dumps(hist, ensure_ascii=False)[:300])
        check("(c) a entrada manual tem o MESMO formato do motor adaptativo",
              hist and all(chave in hist[0] for chave in ("from", "to", "at", "reason", "evidence")),
              json.dumps(hist[0], ensure_ascii=False) if hist else "sem entrada")
        check("(c) a entrada manual vai de A1 para A2",
              hist and hist[0].get("from") == "A1" and hist[0].get("to") == "A2",
              json.dumps(hist[0], ensure_ascii=False) if hist else "sem entrada")

        # ------------------------------------------------------------------
        print("\n=== (e) GET insights DEPOIS do override: a pausa aparece ===")
        resp = client.get("/api/learning/level/insights")
        check("(e) GET insights → 200", resp.status_code == 200, str(resp.status_code))
        corpo = resp.json()
        print(f"      nivel={corpo.get('nivel')} source={corpo.get('source')}")
        print(f"      reason={corpo.get('reason')}")
        check("(e) source == 'manual' (a precedência escolhida)",
              corpo.get("source") == "manual", str(corpo.get("source")))
        check("(e) o reason explica a PAUSA do motor adaptativo",
              "pausada" in (corpo.get("reason") or ""), str(corpo.get("reason")))
        check("(e) a faixa mostrada bate com o BANCO",
              corpo.get("nivel") == (linha_perfil(uid) or {}).get("nivel"),
              f"resposta={corpo.get('nivel')} banco={(linha_perfil(uid) or {}).get('nivel')}")
        check("(e) o history devolvido tem a entrada manual",
              len(corpo.get("history") or []) == 1
              and corpo["history"][0].get("reason") == "manual",
              json.dumps(corpo.get("history"), ensure_ascii=False)[:300])

        # ==================================================================
        # `stale_state`: 2 PATCHes de nível consecutivos → 2 entradas
        # ==================================================================
        print("\n=== (stale_state) dois PATCHes de nível → 2 entradas de histórico ===")
        resp = client.patch("/api/learning/level", json={"nivel": "B1"})
        check("(stale_state) 2º PATCH com nivel → 200", resp.status_code == 200,
              str(resp.status_code))
        hist = historico(uid)
        check("(stale_state) o histórico acumula 2 entradas (append-only)",
              len(hist) == 2, str(len(hist)))
        check("(stale_state) as 2 entradas têm reason='manual'",
              [e.get("reason") for e in hist] == ["manual", "manual"],
              str([e.get("reason") for e in hist]))
        check("(stale_state) a 1ª entrada NÃO foi reescrita",
              hist[0].get("from") == "A1" and hist[0].get("to") == "A2",
              json.dumps(hist[0], ensure_ascii=False))
        check("(stale_state) a 2ª entrada vai de A2 para B1",
              hist[1].get("from") == "A2" and hist[1].get("to") == "B1",
              json.dumps(hist[1], ensure_ascii=False))

        # ==================================================================
        # `stale_state`: PATCH de meta NÃO desliga a pausa
        # ==================================================================
        print("\n=== (stale_state) PATCH de meta depois do override manual ===")
        antes = retrato(uid)
        resp = client.patch("/api/learning/meta", json={"meta_dia_min": 35})
        check("(stale_state) PATCH /api/learning/meta → 200", resp.status_code == 200,
              str(resp.status_code))
        depois = retrato(uid)
        check("(stale_state) meta_dia_min == 35",
              depois["meta_dia_min"] == 35, str(depois["meta_dia_min"]))
        check("(stale_state) nivel INALTERADO",
              depois["nivel"] == antes["nivel"],
              f"{antes['nivel']} -> {depois['nivel']}")
        check("(stale_state) level_source continua 'manual'",
              depois["level_source"] == "manual", str(depois["level_source"]))
        check("(stale_state) level_history_json INALTERADO",
              depois["level_history_json"] == antes["level_history_json"],
              str(depois["level_history_json"]))

        # ==================================================================
        # `malformed_input`: NUNCA 500
        # ==================================================================
        print("\n=== (malformed_input) payloads inválidos e autenticação ===")
        casos = [
            ("level", {}, 422),
            ("level", {"nivel": None}, 422),
            ("level", {"nivel": ""}, 422),
            ("level", {"nivel": "X9"}, 422),
            ("level", {"nivel": "a1"}, 422),
            ("level", {"meta_dia_min": None}, 422),
            ("level", {"meta_dia_min": 0}, 422),
            ("level", {"meta_dia_min": -1}, 422),
            ("level", {"meta_dia_min": "abc"}, 422),
            ("meta", {}, 422),
            ("meta", {"meta_dia_min": None}, 422),
            ("meta", {"meta_dia_min": 0}, 422),
            ("meta", {"meta_dia_min": -30}, 422),
            ("meta", {"meta_dia_min": "abc"}, 422),
            ("meta", {"study_time_min": 0}, 422),
        ]
        for rota, payload, esperado in casos:
            resp = client.patch(f"/api/learning/{rota}", json=payload)
            check(f"(malformed_input) PATCH /api/learning/{rota} {payload} → {esperado}",
                  resp.status_code == esperado,
                  f"got {resp.status_code}")
            check(f"(malformed_input) PATCH /api/learning/{rota} {payload} NUNCA 500",
                  resp.status_code < 500, str(resp.status_code))

        for rota in ("level", "meta"):
            resp = client.patch(f"/api/learning/{rota}")
            check(f"(malformed_input) PATCH /api/learning/{rota} SEM CORPO → 422",
                  resp.status_code == 422, str(resp.status_code))
            resp = client.patch(
                f"/api/learning/{rota}",
                content=b"isto-nao-e-json",
                headers={"Content-Type": "application/json"},
            )
            check(f"(malformed_input) PATCH /api/learning/{rota} corpo NÃO-JSON → 422",
                  resp.status_code == 422, str(resp.status_code))

        # Sem cookie → 401 (nunca 500).
        client.cookies.delete("session")
        for rota, payload in (
            ("level", {"nivel": "A2"}),
            ("level", {"meta_dia_min": 30}),
            ("meta", {"meta_dia_min": 20}),
        ):
            resp = client.patch(f"/api/learning/{rota}", json=payload)
            check(f"(malformed_input) PATCH /api/learning/{rota} sem cookie → 401",
                  resp.status_code == 401, str(resp.status_code))
        client.cookies.set("session", "token-invalido")
        for rota, payload in (
            ("level", {"nivel": "A2"}),
            ("meta", {"meta_dia_min": 20}),
        ):
            resp = client.patch(f"/api/learning/{rota}", json=payload)
            check(f"(malformed_input) PATCH /api/learning/{rota} cookie inválido → 401",
                  resp.status_code == 401, str(resp.status_code))
        # O cookie inválido é REMOVIDO antes do login (senão ele
        # sombrearia a sessão nova e as leituras seguintes seriam 401).
        client.cookies.delete("session")
        resp = client.post(
            "/api/auth/login",
            json={"email": "ana@example.com", "senha": "senha-forte-1"},
        )
        check("(malformed_input) login de volta → 200", resp.status_code == 200,
              str(resp.status_code))
        resp = client.get("/api/learning/level/insights")
        check("(malformed_input) a sessão nova funciona de novo → 200",
              resp.status_code == 200, str(resp.status_code))

        # ==================================================================
        # `misleading_success_output`: o banco é a fonte da verdade
        # ==================================================================
        print("\n=== (misleading_success_output) o estado conferido é o do BANCO ===")
        persistido = linha_perfil(uid)
        resp = client.get("/api/learning/level/insights")
        corpo = resp.json()
        check("(misleading) a faixa da resposta == a do banco",
              corpo.get("nivel") == persistido.get("nivel"),
              f"resposta={corpo.get('nivel')} banco={persistido.get('nivel')}")
        check("(misleading) o source da resposta == o do banco",
              corpo.get("source") == persistido.get("level_source"),
              f"resposta={corpo.get('source')} banco={persistido.get('level_source')}")
        check("(misleading) o history da resposta == o do banco",
              (corpo.get("history") or []) == historico(uid),
              json.dumps(corpo.get("history"), ensure_ascii=False)[:200])
        ok, fk, uv = integridade()
        check("(misleading) PRAGMA integrity_check = ok", ok == "ok", str(ok))
        check("(misleading) PRAGMA foreign_key_check sem linhas", fk == [], str(fk))
        check("(misleading) schema na v10", uv == db.SCHEMA_USER_VERSION, str(uv))

        # ==================================================================
        # `dirty_worktree`: o currículo real e o schema estão intactos
        # ==================================================================
        print("\n=== (dirty_worktree) o currículo real carrega e o schema está íntegro ===")
        check("(dirty_worktree) o currículo real carrega 34 unidades",
              len(curriculum.all_units()) == 34, str(len(curriculum.all_units())))
        proc = subprocess.run(
            ["git", "diff", "--stat", "--", "app/curriculum.json", "app/curriculum.py",
             "app/db.py", "app/scoring.py", "app/level.py", "app/plan.py", "app/errors.py"],
            cwd=str(RAIZ), capture_output=True, text=True, timeout=120,
        )
        check("(dirty_worktree) nenhum arquivo PROIBIDO foi alterado",
              proc.stdout.strip() == "", proc.stdout.strip() or "(vazio)")

        # ==================================================================
        # `flaky_tests`: 2 execuções do pytest do todo 9
        # ==================================================================
        print("\n=== (flaky_tests) 2 execuções do pytest do todo 9 ===")
        for tentativa in (1, 2):
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", "-q",
                 "tests/test_level_api.py", "tests/test_level_insights.py"],
                cwd=str(RAIZ), capture_output=True, text=True, timeout=900,
            )
            ultima = (proc.stdout.strip().splitlines() or [""])[-1]
            check(f"(flaky_tests) pytest tests/test_level_api.py + tests/test_level_insights.py"
                  f" (execução {tentativa})", proc.returncode == 0, ultima)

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
