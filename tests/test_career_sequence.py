import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response
from fastapi.testclient import TestClient

from app import career, career_expansion, career_pilot, career_sequence, db
from app.auth import get_current_user


def prepare(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "sequence.db"))
    db.init_db()
    with db.get_connection() as conn:
        conn.executemany("INSERT INTO users VALUES (?,?,?,?,?)", [
            (1, "one@example.com", "One", "x", "now"),
            (2, "two@example.com", "Two", "x", "now"),
            (3, "new@example.com", "New", "x", "now"),
        ])
    career_pilot.seed_empty_catalog()
    career_pilot.install_next_levels()
    career_expansion.install()


def test_migracao_preserva_acesso_retomada_e_ordem_novos_alunos(tmp_path, monkeypatch):
    prepare(tmp_path, monkeypatch)
    app = FastAPI()
    app.include_router(career.router)
    user = {"id": 1}
    app.dependency_overrides[get_current_user] = lambda: user
    with db.get_connection() as conn:
        old = career._lessons(conn, 1)
        for row in old[:4]:
            conn.execute("INSERT INTO career_progress VALUES (?,?,?,?,?)",
                         (1, row["id"], row["published_revision_id"], 4, "now"))
        active = old[4]
        conn.execute("INSERT INTO career_progress VALUES (?,?,?,?,NULL)",
                     (1, active["id"], active["published_revision_id"], 1))
        # Um segundo aluno desbloqueou a mesma aula, mas ainda não a iniciou.
        for row in old[:4]:
            conn.execute("INSERT INTO career_progress VALUES (?,?,?,?,?)",
                         (2, row["id"], row["published_revision_id"], 4, "now"))
        conn.execute("UPDATE career_lessons SET title='Editado pelo professor' WHERE id=?", (active["id"],))
        before = [tuple(r) for r in conn.execute("SELECT * FROM career_progress ORDER BY user_id,lesson_id")]
    career_sequence.install()
    career_sequence.install()
    with TestClient(app) as client:
        lessons = client.get("/api/career").json()["lessons"]
        assert [l["level_title"] for l in lessons] == [
            "A1", "A1", "A1", "A2", "A2", "B1", "B1", "B2", "B2", "C1", "C1", "C2",
        ]
        assert next(l for l in lessons if l["id"] == active["id"])["status"] == "available"
        assert next(l for l in lessons if l["id"] == active["id"])["title"] == "Editado pelo professor"
        assert client.post(f"/api/career/lessons/{active['id']}/start").json()["activity_index"] == 1
        user["id"] = 2
        assert client.post(f"/api/career/lessons/{active['id']}/start").status_code == 200
        user["id"] = 3
        statuses = [l["status"] for l in client.get("/api/career").json()["lessons"]]
        assert statuses == ["available"] + ["locked"] * 11
        assert client.post(f"/api/career/lessons/{active['id']}/start").status_code == 403
    with db.get_connection() as conn:
        after = [tuple(r) for r in conn.execute("SELECT * FROM career_progress WHERE user_id=1 ORDER BY user_id,lesson_id")]
        assert after == [r for r in before if r[0] == 1]
        assert conn.execute("SELECT COUNT(*) FROM career_access_grants").fetchone()[0] == 2


def test_c2_atividades_e_desbloqueio(tmp_path, monkeypatch):
    prepare(tmp_path, monkeypatch)
    career_sequence.install()
    app = FastAPI()
    app.include_router(career.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": 1}
    monkeypatch.setattr(career.stt, "stt_endpoint", lambda **kwargs: JSONResponse({"transcript": "A response"}))
    monkeypatch.setattr(career.tts, "tts_endpoint", lambda *args: Response(b"audio"))
    with TestClient(app) as client:
        url = "/api/career/lessons/original-3-c2-lesson"
        assert client.post(url + "/start").status_code == 403
        with db.get_connection() as conn:
            for row in career._lessons(conn, 1)[:-1]:
                length = len(career._content(conn, row["published_revision_id"], row["id"]))
                conn.execute("INSERT INTO career_progress VALUES (?,?,?,?,?)",
                             (1, row["id"], row["published_revision_id"], length, "now"))
        assert client.post(url + "/start").json()["total"] == 6
        for index, activity in enumerate(career_sequence.C2_ACTIVITIES):
            if activity["type"] == "listen":
                assert client.post(url + "/audio", json={"activity_index": index}).status_code == 200
            if activity["type"] == "speak":
                response = client.post(url + "/speak", data={"activity_index": index},
                                       files={"file": ("voice.webm", b"audio", "audio/webm")})
            else:
                answer = "My own analysis." if activity["type"] == "write" else activity["answers"][0]
                response = client.post(url + "/answer", json={"activity_index": index, "answer": answer})
            assert response.status_code == 200
            if activity["type"] in ("speak", "write"):
                assert response.json()["evaluation"] == "practice"
        assert response.json()["completed"]


def test_posicoes_personalizadas_nao_sao_sobrescritas(tmp_path, monkeypatch):
    prepare(tmp_path, monkeypatch)
    with db.get_connection() as conn:
        conn.execute("UPDATE career_levels SET position=42 WHERE id='original-1-b1'")
        before = [tuple(r) for r in conn.execute("SELECT id,position FROM career_levels ORDER BY id")]
    career_sequence.install()
    with db.get_connection() as conn:
        after = [tuple(r) for r in conn.execute(
            "SELECT id,position FROM career_levels WHERE id != 'original-3-c2' ORDER BY id")]
        assert after == before
        assert conn.execute("SELECT 1 FROM career_content_packs WHERE id='original-order-1'").fetchone() is None
        assert conn.execute("SELECT position FROM career_levels WHERE id='original-3-c2'").fetchone()[0] == 43


def test_migracao_e_publicacao_sao_atomicas(tmp_path, monkeypatch):
    prepare(tmp_path, monkeypatch)
    with db.get_connection() as conn:
        before = [tuple(r) for r in conn.execute("SELECT id,position FROM career_levels ORDER BY id")]
    monkeypatch.setattr(career, "_content", lambda *args: (_ for _ in ()).throw(ValueError("test")))
    with pytest.raises(ValueError):
        career_sequence.install()
    with db.get_connection() as conn:
        assert [tuple(r) for r in conn.execute("SELECT id,position FROM career_levels ORDER BY id")] == before
        assert not conn.execute("SELECT 1 FROM career_content_packs WHERE id IN ('original-order-1','original-c2-1')").fetchone()
        assert not conn.execute("SELECT 1 FROM career_lessons WHERE id='original-3-c2-lesson'").fetchone()
