"""Manual-QA do todo 11 — seeding curado do SRS e os DOIS canais de
revisao.

EXECUTA DE VERDADE contra um DB TEMPORARIO (nunca o banco real):
cria um arquivo SQLite novo em um diretorio temporario, roda o
seeding, exercita a rota HTTP de revisao (autoteste e auto-relato) e
confere o dado gravado por SELECT/PRAGMA PROPRIOS.

Nada aqui toca o banco de producao, o Docker, a stack ou as portas
3000/443/8000.
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone

RAIZ = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
sys.path.insert(0, RAIZ)

from fastapi.testclient import TestClient  # noqa: E402

TMP = tempfile.mkdtemp(prefix="qa-todo11-")
DB_PATH = os.path.join(TMP, "qa-srs.db")
os.environ["DB_PATH"] = DB_PATH
os.environ["ALLOW_REGISTRATION"] = "1"

from app import auth, db, scoring  # noqa: E402
from app.main import app  # noqa: E402

T0 = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)

RELATORIO = []


def linha(titulo=""):
    texto = f"{titulo}\n" if titulo else ""
    RELATORIO.append(texto)
    print(texto, end="")


def checar(condicao, descricao, detalhe=""):
    marca = "OK  " if condicao else "FALHA"
    RELATORIO.append(f"[{marca}] {descricao}" + (f" — {detalhe}" if detalhe else ""))
    print(f"[{marca}] {descricao}" + (f" — {detalhe}" if detalhe else ""))
    if not condicao:
        raise AssertionError(descricao)


def sql(query, params=()):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(query, params).fetchall()]
    finally:
        conn.close()


def main():
    linha("=== MANUAL-QA do todo 11: seeding curado + canais de revisao ===")
    linha(f"DB temporario: {DB_PATH}")

    # --- 1) Schema v10 pronto -------------------------------------------
    db.init_db()
    versao = sql("PRAGMA user_version")[0]["user_version"]
    checar(versao == 10, "PRAGMA user_version = 10", f"valor={versao}")
    colunas = {r["name"] for r in sql("PRAGMA table_info(vocab)")}
    checar("state" in colunas, "coluna `state` existe em `vocab`")
    checar("source" in colunas, "coluna `source` existe em `vocab`")
    checar("review_source" in colunas, "coluna `review_source` existe em `vocab`")

    user_id = db.create_user("Ana", "ana@example.com", auth.hash_password("senha-forte-1"))

    # --- 2) O seeding curado --------------------------------------------
    resultado = db.seed_unit_vocab(user_id, "A1-U1", now=T0)
    checar(resultado["itens"] == 12, "seed_unit_vocab cria 12 itens", str(resultado))
    checar(
        resultado["oportunidades"] == 12,
        "seed_unit_vocab cria 12 oportunidades",
        str(resultado),
    )
    vencimento = (T0 + timedelta(hours=24)).isoformat()
    itens = sql("SELECT * FROM vocab WHERE user_id = ? ORDER BY id", (user_id,))
    checar(
        all(i["source"] == "curated" for i in itens),
        "todos os itens com source='curated'",
    )
    checar(
        all(i["unit_id"] == "A1-U1" for i in itens),
        "todos os itens com unit_id='A1-U1'",
    )
    checar(
        all(i["first_seen_at"] for i in itens),
        "todos os itens com first_seen_at preenchido",
    )
    checar(
        all(i["repetitions"] == 0 for i in itens),
        "todos os itens com repetitions=0 (exposicao != recall)",
    )
    checar(
        all(i["due_at"] == vencimento for i in itens),
        "due_at da palavra = agora + 24h",
    )
    checar(
        all(i["state"] == "fresh" for i in itens),
        "todo item recem exposto nasce 'fresh'",
    )
    opps = sql("SELECT * FROM review_opportunities WHERE user_id = ? ORDER BY id", (user_id,))
    checar(
        all(o["source"] == "curated" for o in opps),
        "todas as oportunidades com source='curated'",
    )
    checar(
        all(o["unit_id"] == "A1-U1" for o in opps),
        "todas as oportunidades com unit_id da unidade",
    )
    checar(
        all(o["status"] == "pendente" for o in opps),
        "todas as oportunidades pendentes",
    )
    checar(
        all(o["review_due_at"] == vencimento for o in opps),
        "review_due_at = agora + 24h (vencimento PROPRIO da exposicao)",
    )
    checar(
        len({o["review_due_at"] for o in opps}) == 1,
        "o vencimento e o da exposicao, nao o `due_at` herdado da palavra",
    )

    # --- 3) Idempotencia e limite de lote -------------------------------
    antes = (len(sql("SELECT id FROM vocab WHERE user_id=?", (user_id,))), len(opps))
    db.seed_unit_vocab(user_id, "A1-U1", now=T0)
    depois = (
        len(sql("SELECT id FROM vocab WHERE user_id=?", (user_id,))),
        len(sql("SELECT id FROM review_opportunities WHERE user_id=?", (user_id,))),
    )
    checar(antes == depois, "re-semear nao duplica", f"{antes} -> {depois}")

    db.seed_unit_vocab(user_id, "B1-U1", limit=8, now=T0)
    checar(
        len(sql("SELECT id FROM vocab WHERE user_id=?", (user_id,))) == 20,
        "o limite de lote cria 8 por chamada",
    )

    # --- 4) A rota HTTP: os DOIS canais ---------------------------------
    with TestClient(app) as client:
        login = client.post(
            "/api/auth/login",
            json={"email": "ana@example.com", "senha": "senha-forte-1"},
        )
        checar(login.status_code == 200, "login do aluno", f"status={login.status_code}")

        hello = sql(
            "SELECT * FROM vocab WHERE user_id = ? AND en = 'hello'", (user_id,)
        )[0]
        op_hello = sql(
            "SELECT * FROM review_opportunities WHERE user_id = ? AND vocab_id = ?",
            (user_id, hello["id"]),
        )[0]

        # (e2) AUTO-RELATO: so a nota; nada de evidencia, nada de
        # oportunidade marcada.
        resp = client.post(f"/api/vocab/{hello['id']}/review", json={"grade": 4})
        checar(resp.status_code == 200, "auto-relato responde 200", resp.text)
        corpo = resp.json()
        checar(corpo.get("review_source") == "auto", "auto-relato grava review_source='auto'")
        checar(corpo.get("repetitions", 0) >= 1, "o SM-2 legado foi aplicado na palavra")
        linha_auto = sql(
            "SELECT * FROM attempts WHERE user_id = ?", (user_id,)
        )
        checar(
            len(linha_auto) == 0,
            "o auto-relato NAO grava evidencia `verificada`",
            f"attempts={len(linha_auto)}",
        )
        op_hello_depois = sql(
            "SELECT * FROM review_opportunities WHERE id = ?", (op_hello["id"],)
        )[0]
        checar(
            op_hello_depois["status"] == "pendente",
            "o auto-relato NAO marca a oportunidade",
        )

        # (e1) AUTOTESTE: resposta + opportunity_id -> evidencia verificada.
        # A oportunidade precisa estar VENCIDA (`review_due_at <= now`).
        vencida = datetime.now(timezone.utc) - timedelta(hours=1)
        db_op = db.get_connection()
        try:
            db_op.execute(
                "UPDATE review_opportunities SET review_due_at = ? WHERE id = ?",
                (vencida.isoformat(), op_hello["id"]),
            )
            db_op.commit()
        finally:
            db_op.close()

        resp = client.post(
            f"/api/vocab/{hello['id']}/review",
            json={"response": "olá", "opportunity_id": op_hello["id"]},
        )
        checar(resp.status_code == 200, "autoteste responde 200", resp.text)
        corpo = resp.json()
        checar(corpo.get("correct") is True, "o servidor compara com a traducao CURADA")
        checar(corpo.get("score") == 1.0, "o acerto vale 1.0")
        checar(corpo.get("review_source") == "revisado", "o autoteste grava review_source='revisado'")

        tentativas = sql("SELECT * FROM attempts WHERE user_id = ?", (user_id,))
        checar(len(tentativas) == 1, "o autoteste grava exatamente 1 evidencia", f"{len(tentativas)}")
        detalhes = json.loads(tentativas[0]["details_json"])
        checar(detalhes.get("channel") == "revisado", "details_json.channel == 'revisado'")
        checar(detalhes.get("source") == "curated", "details_json.source == 'curated'")
        checar(tentativas[0]["evidence_state"] == "verificada", "evidence_state == 'verificada'")

        respondida = sql(
            "SELECT * FROM review_opportunities WHERE id = ?", (op_hello["id"],)
        )[0]
        checar(respondida["status"] == "respondida", "a oportunidade fica 'respondida'")
        checar(respondida["attempt_id"] is not None, "a oportunidade guarda o attempt_id")
        sucessora = sql(
            "SELECT * FROM review_opportunities WHERE id = ?", (corpo["successor_id"],)
        )[0]
        checar(sucessora["status"] == "pendente", "a sucessora nasce pendente")
        checar(
            datetime.fromisoformat(sucessora["review_due_at"])
            > datetime.fromisoformat(respondida["review_due_at"]),
            "a sucessora nasce ESTRITAMENTE depois da respondida",
        )
        checar(
            len(sql("SELECT id FROM review_opportunities WHERE id = ?", (op_hello["id"],))) == 1,
            "a linha respondida NAO foi apagada",
        )

        # Sem `opportunity_id` -> 422 e nada gravado.
        antes_attempts = len(sql("SELECT id FROM attempts WHERE user_id = ?", (user_id,)))
        resp = client.post(f"/api/vocab/{hello['id']}/review", json={"response": "olá"})
        checar(resp.status_code == 422, "sem opportunity_id -> 422", resp.text)
        checar(
            len(sql("SELECT id FROM attempts WHERE user_id = ?", (user_id,)))
            == antes_attempts,
            "o 422 nao gravou evidencia",
        )

        # Sem NENHUM dos dois -> 422.
        resp = client.post(f"/api/vocab/{hello['id']}/review", json={})
        checar(resp.status_code == 422, "sem grade e sem autoteste -> 422", resp.text)

        # A lista do painel: SEM a traducao.
        resp = client.get("/api/learning/review/opportunities")
        checar(resp.status_code == 200, "GET /api/learning/review/opportunities -> 200")
        itens_lista = resp.json()
        checar(isinstance(itens_lista, list), "a lista e uma LISTA")
        checar(
            all("pt" not in i for i in itens_lista),
            "a lista NAO traz a traducao (regra 19)",
        )
        if itens_lista:
            chaves = set(itens_lista[0])
            checar(
                chaves
                == {"opportunity_id", "vocab_id", "en", "unit_id", "review_due_at"},
                "a lista traz o payload do contrato",
                str(sorted(chaves)),
            )

        # `/api/vocab/due` continua sendo uma LISTA (compat).
        resp = client.get("/api/vocab/due")
        checar(resp.status_code == 200, "GET /api/vocab/due -> 200")
        checar(isinstance(resp.json(), list), "o corpo do /api/vocab/due e uma LISTA")

    # --- 5) Retencao: a coorte conta as oportunidades -------------------
    ret = scoring.retention_7d(user_id, now=datetime.now(timezone.utc))
    linha(f"retencao: {ret}")
    checar(ret["n"] >= 12, "a coorte tem as oportunidades curadas", str(ret))

    # --- 6) Limpeza: o DB temporario some ------------------------------
    linha("")
    linha("--- cleanup ---")
    shutil.rmtree(TMP, ignore_errors=True)
    checar(not os.path.exists(TMP), "o diretorio temporario do QA foi removido", TMP)
    checar(not os.path.exists(DB_PATH), "o arquivo SQLite temporario foi removido", DB_PATH)

    linha("")
    linha("RESULTADO: todas as checagens do manual-QA passaram.")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
