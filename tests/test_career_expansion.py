from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response
from fastapi.testclient import TestClient

from app import career, career_expansion, career_pilot, db
from app.auth import get_current_user


def setup_catalog(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "expansion.db"))
    db.init_db()
    with db.get_connection() as conn:
        conn.execute("INSERT INTO users VALUES (1,'a@example.com','A','x','now')")
        conn.execute("INSERT INTO users VALUES (2,'b@example.com','B','x','now')")
    assert career_pilot.seed_empty_catalog()
    assert career_pilot.install_next_levels()


def test_pacote_preserva_edicoes_progresso_sequencia_e_idempotencia(tmp_path, monkeypatch):
    setup_catalog(tmp_path, monkeypatch)
    app = FastAPI()
    app.include_router(career.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": 1}
    with TestClient(app) as client:
        client.post("/api/career/lessons/pilot-greetings/start")
        with db.get_connection() as conn:
            conn.execute("UPDATE career_lessons SET title='Título personalizado' WHERE id='pilot-greetings'")
            conn.execute("INSERT INTO career_levels(id,title,position) VALUES ('custom','Meu nível',100)")
            before = tuple(conn.execute("SELECT * FROM career_progress").fetchone())
        assert career_expansion.install()
        assert not career_expansion.install()
        lessons = client.get("/api/career").json()["lessons"]
        assert len(lessons) == 11
        assert lessons[0]["title"] == "Título personalizado"
        assert [l["level_title"] for l in lessons[-5:]] == ["A1", "A2", "B1", "B2", "C1"]
        assert all(l["status"] == "locked" for l in lessons[1:])
        assert client.post("/api/career/lessons/original-2-a1-lesson/start").status_code == 403
        with db.get_connection() as conn:
            assert tuple(conn.execute("SELECT * FROM career_progress").fetchone()) == before
            assert conn.execute("SELECT title FROM career_levels WHERE id='custom'").fetchone()[0] == "Meu nível"
            assert conn.execute("SELECT MIN(position) FROM career_levels WHERE id LIKE 'original-2-%'").fetchone()[0] > 100
            assert conn.execute("SELECT COUNT(*) FROM career_content_packs WHERE id='original-levels-2'").fetchone()[0] == 1


def test_pacote_completo_fala_escrita_e_desbloqueio(tmp_path, monkeypatch):
    setup_catalog(tmp_path, monkeypatch)
    assert career_expansion.install()
    with db.get_connection() as conn:
        for row in career._lessons(conn, 2)[:6]:
            conn.execute(
                "INSERT INTO career_progress(user_id,lesson_id,revision_id,cursor,completed_at) VALUES (2,?,?,4,'now')",
                (row["id"], row["published_revision_id"]),
            )
    app = FastAPI()
    app.include_router(career.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": 2}
    monkeypatch.setattr(career.stt, "stt_endpoint", lambda **kwargs: JSONResponse({"transcript": "A spoken response"}))
    monkeypatch.setattr(career.tts, "tts_endpoint", lambda *args: Response(b"audio", media_type="audio/mpeg"))
    with TestClient(app) as client:
        for lesson_index, (code, _, _, _, activities) in enumerate(career_expansion.LESSONS):
            url = f"/api/career/lessons/original-2-{code}-lesson"
            if lesson_index < 4:
                following = career_expansion.LESSONS[lesson_index + 1][0]
                assert client.post(f"/api/career/lessons/original-2-{following}-lesson/start").status_code == 403
            assert client.post(url + "/start").json()["total"] == 6
            for index, activity in enumerate(activities):
                if activity["type"] == "listen":
                    assert client.post(url + "/audio", json={"activity_index": index}).status_code == 200
                if activity["type"] == "speak":
                    response = client.post(url + "/speak", data={"activity_index": index},
                                           files={"file": ("voice.webm", b"audio", "audio/webm")})
                else:
                    answer = "My own response." if activity["type"] == "write" else activity["answers"][0]
                    response = client.post(url + "/answer", json={"activity_index": index, "answer": answer})
                assert response.status_code == 200, response.text
                if activity["type"] in ("speak", "write"):
                    assert response.json()["evaluation"] == "practice"
            assert response.json()["completed"]
        assert all(row["status"] == "completed" for row in client.get("/api/career").json()["lessons"])


def test_pacote_nao_inicia_em_catalogo_proprio_ou_colisao(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "collision.db"))
    db.init_db()
    assert not career_expansion.install()
    career_pilot.seed_empty_catalog()
    career_pilot.install_next_levels()
    with db.get_connection() as conn:
        conn.execute("INSERT INTO career_levels(id,title,position) VALUES ('original-2-b1','Editado',99)")
    assert not career_expansion.install()
    with db.get_connection() as conn:
        assert conn.execute("SELECT title FROM career_levels WHERE id='original-2-b1'").fetchone()[0] == "Editado"
        assert conn.execute("SELECT COUNT(*) FROM career_lessons WHERE id LIKE 'original-2-%'").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM career_content_packs WHERE id='original-levels-2'").fetchone()[0] == 0


def test_inicializacao_publica_pacotes_uma_vez(tmp_path, monkeypatch):
    from app import main

    monkeypatch.setenv("DB_PATH", str(tmp_path / "startup.db"))
    monkeypatch.setattr(main.tts, "cleanup_cache", lambda: None)
    monkeypatch.setattr(main, "spawn_llm_warmup", lambda: None)
    for _ in range(2):
        with TestClient(main.app):
            with db.get_connection() as conn:
                rows = career._lessons(conn, 1)
                assert len(rows) == 12
                assert sum(len(career._content(conn, row["published_revision_id"], row["id"]))
                           for row in rows) == 60
                assert conn.execute("SELECT COUNT(*) FROM career_content_packs").fetchone()[0] == 4
